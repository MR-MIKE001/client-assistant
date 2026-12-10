"""Every app installed on the computer, from Windows' own app list (D42).

The list includes Microsoft Store apps such as WhatsApp. It is read once in the background at
start-up. Entries that are documents, web links or folders are left out, and so is every app the
allowlist blocks (command shells, registry and admin tools, installers, remote-control tools).
"""

from __future__ import annotations

import difflib
import logging
import re
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from assistant.config import InstalledApps
from assistant.platform_adapter import valid_app_id

log = logging.getLogger(__name__)

# Words that say little about which app is meant.
_FILLER = {"the", "my", "app", "application", "program", "for", "and", "a", "an", "of", "on"}
_GENERIC = _FILLER | {"microsoft", "windows", "google", "x64", "x86", "64", "32", "bit"}
_DOCUMENT = re.compile(r"\.(htm|html|txt|chm|pdf|url|md|rtf|doc|docx|lnk|ico|ini)$", re.I)


@dataclass(frozen=True)
class InstalledApp:
    name: str
    app_id: str


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _is_app(name: str, app_id: str) -> bool:
    if not valid_app_id(app_id) or _DOCUMENT.search(app_id):
        return False
    # A known-folder path ("{GUID}\\VideoLAN\\VLC\\vlc.exe") must name a program, not a folder.
    return not (app_id.startswith("{") and not app_id.lower().endswith(".exe"))


class AppCatalog:
    def __init__(self, settings: InstalledApps) -> None:
        self._settings = settings
        self._apps: list[InstalledApp] = []
        self._blocked: list[InstalledApp] = []
        self.ready = threading.Event()

    # ---- loading ---------------------------------------------------------------------------

    def load(self, entries: Iterable[tuple[str, str]]) -> None:
        apps: list[InstalledApp] = []
        blocked: list[InstalledApp] = []
        seen: set[str] = set()
        for name, app_id in entries:
            name = " ".join(name.split())
            if not name or name.casefold() in seen or not _is_app(name, app_id):
                continue
            seen.add(name.casefold())
            (blocked if self.is_blocked(name, app_id) else apps).append(InstalledApp(name, app_id))
        self._apps, self._blocked = apps, blocked
        self.ready.set()

    def load_in_background(self, lister: Callable[[], list[tuple[str, str]]]) -> None:
        if not self._settings.enabled:
            self.ready.set()
            return

        def run() -> None:
            try:
                self.load(lister())
                log.info("%d installed apps, %d blocked", len(self._apps), len(self._blocked))
            except Exception:
                log.exception("could not read the installed apps")
                self.ready.set()

        threading.Thread(target=run, name="app-catalog", daemon=True).start()

    def is_blocked(self, name: str, app_id: str = "") -> bool:
        text = f"{name} {app_id}".casefold()
        for term in self._settings.blocked:
            if re.search(rf"(?<![a-z0-9]){re.escape(term.casefold())}(?![a-z0-9])", text):
                return True
        return False

    # ---- lookup ----------------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return self._settings.enabled

    @property
    def apps(self) -> list[InstalledApp]:
        return list(self._apps)

    def contains(self, app: InstalledApp) -> bool:
        return app in self._apps

    def _match(self, spoken: str, pool: list[InstalledApp]) -> InstalledApp | None:
        said = [w for w in words(spoken) if w not in _FILLER]
        if not said:
            return None
        joined = " ".join(said)
        exact = [app for app in pool if " ".join(words(app.name)) == joined]
        if exact:
            return exact[0]
        # "chrome" is Google Chrome, "media player" is Media Player before VLC media player.
        covering = [app for app in pool if set(said) <= set(words(app.name))]
        return min(covering, key=lambda app: len(app.name)) if covering else None

    def find(self, spoken: str) -> InstalledApp | None:
        """The installed app the person named, or None."""
        return self._match(spoken, self._apps)

    def find_blocked(self, spoken: str) -> InstalledApp | None:
        """A blocked app named by its title or its program ("regedit", "cmd")."""
        found = self._match(spoken, self._blocked)
        if found is not None:
            return found
        said = set(words(spoken)) - _GENERIC
        for app in self._blocked:
            program = re.split(r"[\\/]", app.app_id)[-1]
            if program.lower().endswith((".exe", ".msc")) and program[:-4].casefold() in said:
                return app
        return None

    def closest(self, spoken: str) -> InstalledApp | None:
        """The app most like a misheard or mispronounced name ("calculater", "crome")."""
        said = "".join(w for w in words(spoken) if w not in _FILLER)
        if len(said) < 3:
            return None
        keys: dict[str, InstalledApp] = {}
        for app in self._apps:
            keys.setdefault("".join(w for w in words(app.name) if w not in _FILLER), app)
            for word in words(app.name):
                if word not in _GENERIC and len(word) >= 4:
                    keys.setdefault(word, app)
        best = difflib.get_close_matches(said, list(keys), n=1, cutoff=0.7)
        return keys[best[0]] if best else None


# Familiar apps come first in the recogniser hint; Whisper reads only the first ~200 tokens.
FAMILIAR = (
    "WhatsApp", "Google Chrome", "Microsoft Edge", "Microsoft Word", "Microsoft Excel", "Zoom",
    "Calculator", "Notepad", "File Explorer", "Paint", "Camera", "Photos", "Media Player",
    "Settings", "Mail", "Calendar", "Clock", "Firefox",
)  # fmt: skip


def app_names_for_hint(apps: list[InstalledApp], limit: int = 30) -> list[str]:
    """Short, familiar app names first, for the speech recogniser's hint."""
    familiar = {name.casefold(): rank for rank, name in enumerate(FAMILIAR)}
    ordered = sorted(
        apps, key=lambda app: (familiar.get(app.name.casefold(), len(FAMILIAR)), len(app.name))
    )
    return [app.name for app in ordered[:limit]]
