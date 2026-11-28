"""Policy checks, in the order given in brief section 10.1.

The policy is the only place that turns model text into a concrete target. Handlers receive the
approved target from the decision and never look at model text themselves.
"""

from __future__ import annotations

import os
import re
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from assistant.brain.schemas import (
    KNOWN_ACTIONS,
    RESERVED_ACTIONS,
    UNKNOWN,
    Intent,
    IntentAdapter,
    OpenApp,
    OpenFolder,
    OpenUrl,
)
from assistant.config import Allowlist

RATE_LIMIT = 10
RATE_WINDOW_S = 60.0
# Only actions that change something on the computer are rate limited. Stop, repeat and the
# other speech-only intents must always work.
RATE_LIMITED = frozenset({"open_folder", "open_url", "open_app"})

_HOST = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}$")
_BAD_PATH_CHARS = re.compile(r'[\x00-\x1f<>:"|?*%~]')
_DEVICE_NAMES = re.compile(
    r"^(con|prn|aux|nul|com\d|lpt\d|conin\$|conout\$)(\..*)?$", re.IGNORECASE
)


class Outcome(str, Enum):  # noqa: UP042
    ALLOW = "allow"
    CONFIRM = "confirm"
    DENY = "deny"


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    intent: Intent
    step: int = 0
    message_key: str = ""
    values: Mapping[str, str] = field(default_factory=dict)
    target: Path | str | None = None
    display_name: str = ""

    @property
    def denied(self) -> bool:
        return self.outcome is Outcome.DENY


class _Deny(Exception):
    def __init__(self, step: int, message_key: str, **values: str) -> None:
        super().__init__(message_key)
        self.step, self.message_key, self.values = step, message_key, values


def is_inside(path: str | Path, root: str | Path) -> bool:
    """True when ``path`` is ``root`` or below it. Both must already be real paths."""
    path_n, root_n = os.path.normcase(str(path)), os.path.normcase(str(root))
    try:
        return os.path.commonpath([path_n, root_n]) == root_n
    except ValueError:  # different drives
        return False


def split_subpath(subpath: str) -> list[str]:
    """Split a relative subpath into safe parts, or raise ValueError."""
    if subpath.startswith(("/", "\\")):
        raise ValueError("absolute or UNC path")
    if _BAD_PATH_CHARS.search(subpath):
        raise ValueError("forbidden character")
    parts = [part for part in re.split(r"[\\/]+", subpath.strip()) if part]
    for part in parts:
        # Windows strips trailing dots and spaces, so "..." or ".. " could act as "..".
        if part.strip(" .") == "" or part != part.rstrip(" ."):
            raise ValueError("dot segment")
        if _DEVICE_NAMES.match(part):
            raise ValueError("device name")
    return parts


def check_url(url: str, allowlist: Allowlist) -> tuple[str, str]:
    """Return (safe URL, host), or raise ValueError."""
    sites = allowlist.websites
    if not sites.enabled:
        raise ValueError("websites are disabled")
    if re.search(r"[\x00-\x20\x7f\\<>\"'`{}|^]", url) or not url.isascii():
        raise ValueError("forbidden character")
    parts = urlsplit(url)
    if parts.scheme.lower() not in sites.allowed_schemes:
        raise ValueError("scheme")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise ValueError("credentials in URL")
    if parts.port not in (None, 443):
        raise ValueError("port")
    host = (parts.hostname or "").lower()
    if not _HOST.match(host) or not host_allowed(host, sites.allowed_domains):
        raise ValueError("host")
    # Rebuild from the parsed parts, so what is opened is exactly what was checked.
    safe = "/%:=&?~+!$,;@()*[]-._"
    rebuilt = f"https://{host}{quote(parts.path, safe=safe)}"
    if parts.query:
        rebuilt += "?" + quote(parts.query, safe=safe)
    if parts.fragment:
        rebuilt += "#" + quote(parts.fragment, safe=safe)
    return rebuilt, host


def host_allowed(host: str, domains: tuple[str, ...]) -> bool:
    for entry in domains:
        if entry.startswith("*."):
            suffix = entry[1:]  # ".example.com"
            if host.endswith(suffix) and len(host) > len(suffix):
                return True
        elif host == entry:
            return True
    return False


class Policy:
    def __init__(
        self,
        allowlist: Allowlist,
        require_confirm: tuple[str, ...] = (),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._allowlist = allowlist
        self._risky = frozenset(allowlist.risky_actions) | frozenset(require_confirm)
        self._clock = clock
        self._recent: deque[float] = deque()

    @property
    def allowlist(self) -> Allowlist:
        return self._allowlist

    def evaluate(self, candidate: Intent | Mapping[str, Any]) -> Decision:
        intent: Intent = UNKNOWN
        try:
            intent = self._step1_known(candidate)
            target, name = self._checks(intent)
            risky = intent.action in self._risky  # step 6
            self._step7_rate(intent)
        except _Deny as deny:
            return Decision(Outcome.DENY, intent, deny.step, deny.message_key, deny.values)
        if risky:
            return Decision(Outcome.CONFIRM, intent, 6, "confirm_prompt", {}, target, name)
        return Decision(Outcome.ALLOW, intent, 0, "", {}, target, name)

    @staticmethod
    def _step1_known(candidate: Intent | Mapping[str, Any]) -> Intent:
        if not isinstance(candidate, Mapping):
            return candidate
        if candidate.get("action") not in KNOWN_ACTIONS:
            raise _Deny(1, "deny_unknown_action")
        try:
            return IntentAdapter.validate_python(dict(candidate))
        except ValueError:
            raise _Deny(1, "deny_unknown_action") from None

    def _checks(self, intent: Intent) -> tuple[Path | str | None, str]:
        if intent.action in RESERVED_ACTIONS:  # step 2; fixed in code, not configurable
            raise _Deny(2, "deny_reserved")
        if isinstance(intent, OpenFolder):
            return self._step3_folder(intent)
        if isinstance(intent, OpenUrl):
            try:
                return check_url(intent.url, self._allowlist)
            except ValueError:
                raise _Deny(4, "deny_url") from None
        if isinstance(intent, OpenApp):
            return self._step5_app(intent)
        return None, ""

    def _step3_folder(self, intent: OpenFolder) -> tuple[Path, str]:
        wanted = intent.root.strip().casefold()
        named = [r for r in self._allowlist.folder_roots if r.name.casefold() == wanted]
        if not named:
            raise _Deny(3, "deny_folder")
        try:
            parts = split_subpath(intent.subpath)
        except ValueError:
            raise _Deny(3, "deny_folder") from None
        # People say "my Invoices folder" without naming a root. If it is not in the root the
        # model picked, the same subpath is tried in the other approved roots, with equal checks.
        others = [r for r in self._allowlist.folder_roots if r not in named]
        for root in named + (others if parts else []):
            root_real = os.path.realpath(root.path)
            real = os.path.realpath(os.path.join(root_real, *parts))
            if not is_inside(real, root_real):
                raise _Deny(3, "deny_folder")
            if os.path.isdir(real):
                return Path(real), (Path(real).name if parts else root.name)
        raise _Deny(3, "folder_missing", name=parts[-1] if parts else named[0].name)

    def _step5_app(self, intent: OpenApp) -> tuple[Path, str]:
        wanted = intent.name.strip().casefold()
        for app in self._allowlist.apps:
            if app.name.casefold() == wanted:
                return app.executable, app.name.capitalize()
        raise _Deny(5, "deny_app")

    def _step7_rate(self, intent: Intent) -> None:
        if intent.action not in RATE_LIMITED:
            return
        now = self._clock()
        while self._recent and now - self._recent[0] >= RATE_WINDOW_S:
            self._recent.popleft()
        if len(self._recent) >= RATE_LIMIT:
            raise _Deny(7, "deny_rate_limit")
        self._recent.append(now)
