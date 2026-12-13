"""Policy checks, in the order given in brief section 10.1.

The policy is the only place that turns model text into a concrete target. Handlers receive the
approved target from the decision and never look at model text themselves.
"""

from __future__ import annotations

import difflib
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

from assistant.app_catalog import AppCatalog, InstalledApp
from assistant.brain.schemas import (
    KNOWN_ACTIONS,
    RESERVED_ACTIONS,
    UNKNOWN,
    AddText,
    CreateFile,
    CreateFolder,
    EditorKey,
    Intent,
    IntentAdapter,
    OpenApp,
    OpenFile,
    OpenFolder,
    OpenUrl,
    ReadFile,
    ReadPage,
    TypeText,
    WriteText,
)
from assistant.config import IMAGE_TYPES, READABLE_TYPES, WRITABLE_TYPES, Allowlist

RATE_LIMIT = 10
RATE_WINDOW_S = 60.0
# Only actions that change something on the computer are rate limited. Stop, repeat and the
# other speech-only intents must always work.
RATE_LIMITED = frozenset(
    {
        "open_folder",
        "open_url",
        "open_app",
        "open_file",
        "create_folder",
        "create_file",
        "add_text",
        "read_file",
        "read_page",
        "describe_page",
    }
)
# D52: actions that write. They are always read back and need a yes; fixed in code, so no
# configuration can turn the question off.
ALWAYS_CONFIRM = frozenset({"create_folder", "create_file", "add_text"})

# Spoken names of common sites whose address is not simply "<name>.com". Only ever offered as a
# "did you mean ...?" question, and still checked against the website rules.
WELL_KNOWN_SITES = {
    "youtube": "youtube.com", "google": "www.google.com", "facebook": "www.facebook.com",
    "instagram": "www.instagram.com", "twitter": "x.com", "linkedin": "www.linkedin.com",
    "amazon": "www.amazon.com", "netflix": "www.netflix.com", "tiktok": "www.tiktok.com",
    "spotify": "open.spotify.com", "chatgpt": "chatgpt.com",
    "bbc": "www.bbc.co.uk", "bbcnews": "www.bbc.co.uk/news", "gmail": "mail.google.com",
    "wikipedia": "www.wikipedia.org", "x": "x.com", "punch": "punchng.com",
    "nairaland": "www.nairaland.com", "jumia": "www.jumia.com.ng", "konga": "www.konga.com",
}  # fmt: skip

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
    target: Path | str | InstalledApp | None = None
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
    if not _HOST.match(host) or host_allowed(host, sites.blocked_domains):
        raise ValueError("host")
    if not (sites.allow_any and _public_name(host)) and not host_allowed(
        host, sites.allowed_domains
    ):
        raise ValueError("host")
    # Rebuild from the parsed parts, so what is opened is exactly what was checked.
    safe = "/%:=&?~+!$,;@()*[]-._"
    rebuilt = f"https://{host}{quote(parts.path, safe=safe)}"
    if parts.query:
        rebuilt += "?" + quote(parts.query, safe=safe)
    if parts.fragment:
        rebuilt += "#" + quote(parts.fragment, safe=safe)
    return rebuilt, host


def _public_name(host: str) -> bool:
    """A name on the internet: not an IP address, not this computer, not a local network name."""
    labels = host.split(".")
    if len(labels) < 2 or labels[-1].isdigit() or not re.match(r"^[a-z]", labels[-1]):
        return False
    local = ("localhost", "local", "lan", "home", "internal", "intranet", "corp", "arpa")
    return labels[-1] not in local and labels[-2] != "localhost"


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
        catalog: AppCatalog | None = None,
    ) -> None:
        self._allowlist = allowlist
        self.catalog = catalog
        self._risky = (
            frozenset(allowlist.risky_actions) | frozenset(require_confirm) | ALWAYS_CONFIRM
        )
        self._clock = clock
        self._recent: deque[float] = deque()
        # D61: the folder opened or made last; new folders and files go here when no place is
        # said. Set by the assistant after it opens one; always checked against the roots again.
        self.here: Path | None = None
        # D62: the page or document opened last, for "read it" and "describe the page". Set by
        # the assistant after it opens one; checked again, like any address or file, every time.
        self.current: Path | str | None = None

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

    def _checks(self, intent: Intent) -> tuple[Path | str | InstalledApp | None, str]:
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
        if isinstance(intent, OpenFile):
            return self._step_file(intent)
        if isinstance(intent, CreateFolder):
            return self._step_new_folder(intent)
        if isinstance(intent, CreateFile):
            return self._step_new_file(intent)
        if isinstance(intent, AddText):
            return self._step_add_text(intent)
        if isinstance(intent, ReadFile):
            return self._step_read(intent)
        if isinstance(intent, ReadPage):
            return self._step_page(intent)
        if isinstance(intent, TypeText | WriteText | EditorKey):
            # D61: only into an allowed editor; which window is found when it is done.
            if not self._allowlist.typing.enabled:
                raise _Deny(3, "deny_typing")
            if isinstance(intent, TypeText) and (
                not intent.text.strip() or _TYPE_CONTROL.search(intent.text)
            ):
                raise _Deny(3, "deny_typing")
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

    def _step5_app(self, intent: OpenApp) -> tuple[Path | InstalledApp, str]:
        wanted = intent.name.strip().casefold()
        for app in self._allowlist.apps:
            if app.name.casefold() == wanted:
                return app.executable, app.name.capitalize()
        catalog = self.catalog
        if catalog is not None and catalog.enabled:
            catalog.ready.wait(10)  # the app list is read in the background at start-up
            blocked = catalog.find_blocked(intent.name)
            found = catalog.find(intent.name)
            # A blocked tool is refused even when its name also matches an allowed app.
            if blocked is not None and (found is None or len(blocked.name) <= len(found.name)):
                raise _Deny(5, "deny_app_blocked", name=blocked.name)
            if found is not None:
                return found, found.name
        raise _Deny(5, "deny_app")

    def _step_file(self, intent: OpenFile) -> tuple[Path, str]:
        if not self._allowlist.files.enabled:
            raise _Deny(3, "deny_file")
        return self._find_document(intent.name, self._documents())

    def _find_document(self, name: str, documents: list[Path]) -> tuple[Path, str]:
        wanted = _file_words(name)
        if not wanted:
            raise _Deny(3, "deny_file")
        by_order = _by_order(wanted, documents)
        if by_order is not None:
            return by_order, by_order.name
        exact = [
            d for d in documents if _file_words(d.stem) == wanted or d.name.casefold() == wanted
        ]
        # "letter to the bank" for "Letter to Bank", "budget spreadsheet" for "Budget.xlsx"
        words = _key_words(wanted)
        partial = [d for d in documents if words and words <= set(_file_words(d.stem).split())]
        for found in (exact, partial):
            if found:
                newest = max(found, key=_modified)  # "my letter": the one worked on last
                return newest, newest.name
        title, by, _singer = name.rpartition(" by ")
        if by and title.strip():  # "calm down by rema" for "Calm Down.mp3"
            try:
                return self._find_document(title, documents)
            except _Deny:
                pass
        raise _Deny(3, "file_missing", name=name.strip())

    # ---- D52: creating and adding text -------------------------------------------------------

    def _place(self, root_name: str, subpath: str) -> tuple[str, str, list[str]]:
        """(real root, root name, checked parts) for a new item. No root named: the first."""
        roots = self._allowlist.folder_roots
        if not roots:
            raise _Deny(3, "deny_folder")
        try:
            parts = split_subpath(subpath)
        except ValueError:
            raise _Deny(3, "deny_new_name") from None
        wanted = root_name.strip().casefold()
        named = [r for r in roots if r.name.casefold() == wanted]
        if not named and parts and any(r.name.casefold() == parts[0].casefold() for r in roots):
            # "Documents\\Receipts" said as one path
            named = [r for r in roots if r.name.casefold() == parts[0].casefold()]
            parts = parts[1:]
        if not named and wanted:
            raise _Deny(3, "deny_folder")
        if not named and self.here is not None:
            # D61: no place said: the folder opened last ("make a folder here").
            here = os.path.realpath(self.here)
            for root in roots:
                real = os.path.realpath(root.path)
                if is_inside(here, real) and os.path.isdir(here):
                    inside = Path(os.path.relpath(here, real)).parts
                    return real, root.name, [p for p in inside if p != "."] + parts
        root = (named or roots)[0]
        return os.path.realpath(root.path), root.name, parts

    def _step_new_folder(self, intent: CreateFolder) -> tuple[Path, str]:
        if not self._allowlist.files.create:
            raise _Deny(3, "deny_create")
        root_real, root_name, parts = self._place(intent.root, intent.subpath)
        if not parts:
            raise _Deny(3, "deny_new_name")
        _check_new_name(parts[-1])
        parent = os.path.realpath(os.path.join(root_real, *parts[:-1]))
        if not is_inside(parent, root_real):
            raise _Deny(3, "deny_folder")
        if not os.path.isdir(parent):
            raise _Deny(3, "folder_missing", name=parts[-2] if len(parts) > 1 else root_name)
        target = os.path.join(parent, parts[-1])
        if os.path.lexists(target):
            raise _Deny(3, "already_exists", name=parts[-1])
        where = Path(parent).name if len(parts) > 1 else root_name
        return Path(target), f"{parts[-1]} in {where}"

    def _step_new_file(self, intent: CreateFile) -> tuple[Path, str]:
        if not self._allowlist.files.create:
            raise _Deny(3, "deny_create")
        root_real, root_name, parts = self._place(intent.root, intent.subpath)
        parent = os.path.realpath(os.path.join(root_real, *parts))
        if not is_inside(parent, root_real):
            raise _Deny(3, "deny_folder")
        if not os.path.isdir(parent):
            raise _Deny(3, "folder_missing", name=parts[-1] if parts else root_name)
        name = _new_file_name(intent.name)
        target = os.path.join(parent, name)
        if os.path.lexists(target):
            raise _Deny(3, "already_exists", name=name)
        return Path(target), f"{name} in {Path(parent).name if parts else root_name}"

    def _step_add_text(self, intent: AddText) -> tuple[Path, str]:
        if not self._allowlist.files.add_text:
            raise _Deny(3, "deny_add_text")
        if not intent.text.strip() or _CONTROL.search(intent.text):
            raise _Deny(3, "deny_add_text")
        types = set(WRITABLE_TYPES)
        documents = [
            d for r in self._allowlist.folder_roots for d in _documents_in(r.path, types, 3, 3000)
        ]
        return self._find_document(intent.name, documents)

    def _step_read(self, intent: ReadFile) -> tuple[Path, str]:
        """D56: a document to read aloud. Found like open_file; only readable kinds pass."""
        if not self._allowlist.files.enabled:
            raise _Deny(3, "deny_file")
        current = self.current
        # D66: "read it" is never a file called "it"; D68: nor "the PDF" (or a misheard "bitf").
        if _file_words(intent.name) in _POINTING or not _file_words(intent.name):
            if isinstance(current, Path):
                found, _name = self._current_document(current)
                return found, found.name
            raise _Deny(3, "no_page")
        wanted = set(_file_words(intent.name).split())
        if (
            isinstance(current, Path)
            and wanted
            and wanted <= set(_file_words(current.stem).split())
        ):
            found, name = self._current_document(current)  # D64: "the playbook" just opened
            return found, Path(found).name
        found, name = self._find_document(intent.name, self._documents())
        if found.suffix.lower() not in READABLE_TYPES:
            raise _Deny(3, "deny_read", name=name)
        return found, name

    def _step_page(self, intent: ReadPage) -> tuple[Path | str, str]:
        """D62: the page to read or describe, or, for "read it", the document opened last."""
        current = self.current
        url = intent.url.strip() or (current if isinstance(current, str) else "")
        if not url:
            if isinstance(current, Path) and intent.action == "read_page":
                return self._current_document(current)
            raise _Deny(3, "no_page")
        if not self._allowlist.websites.read_pages:
            raise _Deny(4, "deny_read_page")
        try:
            return check_url(url, self._allowlist)
        except ValueError:
            raise _Deny(4, "deny_url") from None

    def _current_document(self, path: Path) -> tuple[Path, str]:
        real = os.path.realpath(path)
        roots = [os.path.realpath(root.path) for root in self._allowlist.folder_roots]
        if (
            not self._allowlist.files.enabled
            or not os.path.isfile(real)
            or not any(is_inside(real, root) for root in roots)
        ):
            raise _Deny(3, "no_page")
        if Path(real).suffix.lower() not in READABLE_TYPES:
            raise _Deny(3, "deny_read", name=Path(real).stem)
        return Path(real), Path(real).name

    def _documents(self) -> list[Path]:
        types = set(self._allowlist.files.types)
        found: list[Path] = []
        for root in self._allowlist.folder_roots:
            found += _documents_in(root.path, types, depth=3, limit=3000)
        return found

    # ---- suggestions for misheard names (D43) -------------------------------------------------

    # Refusals where a near miss may be what the person meant.
    SUGGEST_FOR = frozenset(
        {"deny_app", "deny_folder", "folder_missing", "deny_url", "file_missing"}
    )

    def suggest(self, intent: Intent) -> Intent | None:
        """The approved app, folder or site most like a name that was not found, or None.

        Only a suggestion: the app asks "did you mean ...?" and acts only on yes.
        """
        try:
            if isinstance(intent, OpenApp):
                return self._suggest_app(intent)
            if isinstance(intent, OpenFolder):
                return self._suggest_folder(intent)
            if isinstance(intent, OpenUrl):
                return self._suggest_url(intent)
            if isinstance(intent, OpenFile):
                return self._suggest_file(intent)
            if isinstance(intent, AddText):
                return self._suggest_add_text(intent)
            if isinstance(intent, ReadFile):
                close = self._suggest_file(OpenFile(action="open_file", name=intent.name))
                return (
                    ReadFile(action="read_file", name=close.name)
                    if isinstance(close, OpenFile)
                    else None
                )
        except (OSError, ValueError):
            return None
        return None

    def _suggest_app(self, intent: OpenApp) -> Intent | None:
        names = {app.name.casefold(): app.name for app in self._allowlist.apps}
        said = intent.name.strip().casefold()
        close = difflib.get_close_matches(said, list(names), n=1, cutoff=0.75)
        if close:
            return OpenApp(action="open_app", name=names[close[0]])
        if self.catalog is not None and self.catalog.enabled:
            found = self.catalog.closest(intent.name)
            if found is not None:
                return OpenApp(action="open_app", name=found.name)
        return self._app_as_website(said)

    def _app_as_website(self, said: str) -> Intent | None:
        """ "open youtube": no such app, but there is a website of that name (D47)."""
        key = re.sub(r"[^a-z0-9]", "", said.removesuffix(" website").removesuffix(" site"))
        # Only known names: guessing "<name>.com" for any unknown app could land on a look-alike.
        host = WELL_KNOWN_SITES.get(key)
        if host is None:
            return None
        try:
            check_url(f"https://{host}", self._allowlist)
        except ValueError:
            return None
        return OpenUrl(action="open_url", url=f"https://{host}")

    def _suggest_folder(self, intent: OpenFolder) -> Intent | None:
        parts = [p for p in re.split(r"[\\/]+", intent.subpath) if p]
        wanted = (parts[-1] if parts else intent.root).strip().casefold()
        candidates: dict[str, tuple[str, str]] = {}
        for root in self._allowlist.folder_roots:
            candidates.setdefault(root.name.casefold(), (root.name, ""))
            if parts:
                for relative in _subfolders(root.path, depth=2, limit=400):
                    candidates.setdefault(Path(relative).name.casefold(), (root.name, relative))
        close = difflib.get_close_matches(wanted, list(candidates), n=1, cutoff=0.75)
        if not close:
            return None
        root_name, relative = candidates[close[0]]
        return OpenFolder(action="open_folder", root=root_name, subpath=relative)

    def _suggest_file(self, intent: OpenFile) -> Intent | None:
        if not self._allowlist.files.enabled:
            return None
        stems = {_file_words(d.stem): d.stem for d in self._documents()}
        close = difflib.get_close_matches(_file_words(intent.name), list(stems), n=1, cutoff=0.7)
        if close:
            return OpenFile(action="open_file", name=stems[close[0]])
        best = _closest_by_words(_file_words(intent.name), list(stems))
        return OpenFile(action="open_file", name=stems[best]) if best else None

    def _suggest_add_text(self, intent: AddText) -> Intent | None:
        if not self._allowlist.files.add_text:
            return None
        types = set(WRITABLE_TYPES)
        documents = [
            d for r in self._allowlist.folder_roots for d in _documents_in(r.path, types, 3, 3000)
        ]
        stems = {_file_words(d.stem): d.stem for d in documents}
        close = difflib.get_close_matches(_file_words(intent.name), list(stems), n=1, cutoff=0.7)
        return AddText(action="add_text", name=stems[close[0]], text=intent.text) if close else None

    def _suggest_url(self, intent: OpenUrl) -> Intent | None:
        host = (
            urlsplit(intent.url if "//" in intent.url else f"https://{intent.url}").hostname or ""
        ).lower()
        if not host or not self._allowlist.websites.enabled:
            return None
        options: list[str] = []
        for entry in self._allowlist.websites.allowed_domains:
            if entry.startswith("*."):
                suffix = entry[2:]
                first, _, rest = host.partition(".")
                # "nimc.gov.mg" for "nimc.gov.ng": keep the first part, correct the rest.
                if rest and difflib.SequenceMatcher(None, rest, suffix).ratio() >= 0.75:
                    options.append(f"{first}.{suffix}")
            else:
                options.append(entry)
        close = difflib.get_close_matches(host, options, n=1, cutoff=0.75)
        if not close or close[0] == host:
            return None
        return OpenUrl(action="open_url", url=f"https://{close[0]}")

    def _step7_rate(self, intent: Intent) -> None:
        if intent.action not in RATE_LIMITED:
            return
        now = self._clock()
        while self._recent and now - self._recent[0] >= RATE_WINDOW_S:
            self._recent.popleft()
        if len(self._recent) >= RATE_LIMIT:
            raise _Deny(7, "deny_rate_limit")
        self._recent.append(now)


def _subfolders(root: Path, depth: int, limit: int) -> list[str]:
    """Relative paths of folders under ``root``, breadth first, skipping hidden and system ones."""
    found: list[str] = []
    level = [("", root)]
    for _ in range(depth):
        next_level: list[tuple[str, Path]] = []
        for relative, folder in level:
            try:
                entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith((".", "$")) or not entry.is_dir(follow_symlinks=False):
                    continue
                path = f"{relative}\\{entry.name}" if relative else entry.name
                found.append(path)
                next_level.append((path, Path(entry.path)))
                if len(found) >= limit:
                    return found
        level = next_level
    return found


def _file_words(name: str) -> str:
    """ "my Shopping_List file" -> "shopping list"."""
    words = re.sub(r"[^a-z0-9]+", " ", name.casefold()).split()
    start = {"my", "the", "a", "file", "document", "called", "named", *_HEARD_PDF}
    while words and words[0] in start:
        words.pop(0)
    # D65: "the Playbook.pdf for me" -> "playbook": a spoken file type and "for me" are not
    # part of the name.
    ending = {"file", "document", "doc", "please", "now", "docx", "txt", "rtf", "odt", *_HEARD_PDF}
    while words:
        if words[-1] in ending:
            words.pop()
        elif len(words) > 2 and words[-2] in ("for", "to") and words[-1] == "me":
            del words[-2:]
        else:
            break
    return " ".join(words)


# D68: "PDF" as speech recognition writes it; never part of a document's name.
_HEARD_PDF = frozenset({"pdf", "pdfs", "bdf", "bitf", "btf", "pdef", "pidf", "bdef"})

_FILLER = frozenset({"the", "a", "an", "of", "for", "to", "and", "in", "on", "with", "from"})
_KINDS = frozenset({
    "spreadsheet", "sheet", "document", "doc", "file", "presentation", "slides", "slideshow",
    "pdf", "text", "word", "excel", "powerpoint", "note", "notes",
    "picture", "photo", "image", "pic", "song", "music", "video", "track", "audio", "movie", "clip",
})  # fmt: skip


_AUDIO_TYPES = (".mp3", ".wav", ".m4a", ".wma", ".aac", ".flac", ".ogg", ".opus")
_VIDEO_TYPES = (".mp4", ".m4v", ".avi", ".mkv", ".mov", ".wmv", ".webm", ".3gp")
_ORDER_KINDS: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        ("picture", "pictures", "photo", "photos", "image", "images", "pic", "pics"), IMAGE_TYPES
    ),
    **dict.fromkeys(("song", "songs", "music", "track", "audio"), _AUDIO_TYPES),
    **dict.fromkeys(("video", "videos", "movie", "clip"), _VIDEO_TYPES),
}
# D57: "the first image in my system", "my latest video", "the last song on my computer"
_ORDER = re.compile(
    r"^(?:very |most )?(first|last|latest|newest|recent|new|oldest)(?: one)? "
    rf"({'|'.join(_ORDER_KINDS)})(?: (.*))?$"
)
# Where the person says it is; these do not pick a file.
_PLACE = frozenset({
    "in", "on", "from", "my", "the", "this", "system", "computer", "laptop", "pc", "phone",
    "folder", "folders", "gallery", "here", "there", "please", "of", "that", "i", "have",
})  # fmt: skip


def _by_order(wanted: str, documents: list[Path]) -> Path | None:
    """The newest (or oldest) picture, song or video, when the person names none (D57).
    "First" counts as newest, like the top of a phone's gallery. None when not asked that way."""
    match = _ORDER.match(wanted)
    if match is None:
        return None
    order, kind, rest = match.groups()
    types = _ORDER_KINDS[kind]
    named = {w for w in (rest or "").split() if w not in _PLACE}
    found = [
        d
        for d in documents
        if d.suffix.lower() in types and named <= set(_file_words(d.stem).split())
    ]
    if not found:
        return None
    return (min if order == "oldest" else max)(found, key=_modified)


# D66: words that point at what is open; never the name of a file.
_POINTING = frozenset({"it", "this", "that", "them", "this one", "that one", "this document"})


def _closest_by_words(said: str, names: list[str]) -> str | None:
    """ "zara ai internet" -> "the zara ai interview playbook": most of the words said are in the
    name, each the same or nearly ("internet" for "interview"). At least two must match."""
    words = sorted(_key_words(said))
    if len(words) < 2:
        return None
    best, best_count = None, 0
    for name in names:
        own = name.split()
        count = sum(
            any(w == o or difflib.SequenceMatcher(None, w, o).ratio() >= 0.7 for o in own)
            for w in words
        )
        if count >= 2 and count * 3 >= len(words) * 2 and count > best_count:
            best, best_count = name, count
    return best


def _key_words(name: str) -> set[str]:
    """The words that pick out a document: no "the" or "to", and no "spreadsheet" unless alone."""
    words = [w for w in name.split() if w not in _FILLER]
    named = [w for w in words if w not in _KINDS]
    return set(named or words)


def _modified(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _documents_in(root: Path, types: set[str], depth: int, limit: int) -> list[Path]:
    """Documents of the approved types under ``root``. Links, hidden and system items skipped."""
    found: list[Path] = []
    level = [root]
    for _ in range(depth):
        next_level: list[Path] = []
        for folder in level:
            try:
                entries = sorted(os.scandir(folder), key=lambda e: e.name.casefold())
            except OSError:
                continue
            for entry in entries:
                if entry.name.startswith((".", "$", "~")):
                    continue
                if entry.is_dir(follow_symlinks=False):
                    next_level.append(Path(entry.path))
                elif (
                    entry.is_file(follow_symlinks=False)
                    and Path(entry.name).suffix.lower() in types
                ):
                    found.append(Path(entry.path))
                    if len(found) >= limit:
                        return found
        level = next_level
    return found


# Line breaks and other control characters are never written into a file.
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_TYPE_CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f]")  # typed text may have line breaks only


def _check_new_name(name: str) -> None:
    """A name Windows accepts and people can say: no path characters, not too long."""
    if (
        not name.strip()
        or len(name) > 80
        or _CONTROL.search(name)
        or re.search(r'[<>:"/\\|?*]', name)
    ):
        raise _Deny(3, "deny_new_name")
    if _DEVICE_NAMES.match(name) or name != name.strip(" .") or name.startswith("~"):
        raise _Deny(3, "deny_new_name")


def _new_file_name(said: str) -> str:
    """ "shopping list" -> "Shopping List.txt"; "notes.md" stays "notes.md"."""
    name = re.sub(r"\s+", " ", said).strip(" .")
    name = re.sub(r"^(?:a |an |the |my |new )+", "", name, flags=re.I)
    name = re.sub(r" (?:file|document|text file|note)$", "", name, flags=re.I)
    suffix = Path(name).suffix.lower()
    if suffix not in WRITABLE_TYPES:
        if name.islower():  # speech comes in lower case: "Shopping List" reads better
            name = " ".join(w[:1].upper() + w[1:] for w in name.split(" "))
        name += ".txt"
    _check_new_name(name)
    return name
