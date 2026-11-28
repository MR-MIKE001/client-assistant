"""Fixed phrases that never need the language model.

``control_intent`` covers stop, pause, repeat and speech settings. Stop must work outside the
model (brief section 10.4), and the others should respond at once.

``RuleIntentSource`` is the Phase 1 stub intent source. It stays as the fallback for when the
model file is missing.
"""

from __future__ import annotations

import re
from typing import Protocol

from assistant.brain.schemas import (
    UNKNOWN,
    AdjustSpeech,
    Intent,
    OpenApp,
    OpenFolder,
    OpenUrl,
    Reserved,
    Simple,
)
from assistant.config import Allowlist
from assistant.safety.confirm import normalise


class IntentSource(Protocol):
    def parse(self, text: str) -> Intent: ...
    def cancel(self) -> None: ...


_STOP = {"stop", "stop now", "stop listening", "please stop", "stop please", "assistant stop"}
_PAUSE = {"pause", "pause listening", "please pause"}
_REPEAT = {"repeat", "repeat that", "say that again", "say it again", "come again", "pardon"}
_STATUS = {"status", "help", "what can you do"}
_SPEECH: dict[str, set[str]] = {
    "slower": {"speak slower", "slower", "slow down", "talk slower", "speak more slowly"},
    "faster": {"speak faster", "faster", "speed up", "talk faster", "speak more quickly"},
    "louder": {"speak louder", "louder", "speak up", "volume up"},
    "quieter": {"speak quieter", "quieter", "speak more quietly", "volume down", "softer"},
}
RESUME = {"resume", "start", "start again", "continue", "wake up"}
_TIME = {"what time is it", "what is the time", "whats the time", "tell me the time"}
_DATE = {"what is the date", "whats the date", "what day is it", "what is todays date"}


def is_stop(text: str) -> bool:
    return normalise(text) in _STOP


def clock_question(text: str) -> str | None:
    """'time' or 'date' when the request is a clock question; a model cannot know the time."""
    words = normalise(text)
    if words in _TIME:
        return "time"
    return "date" if words in _DATE else None


def control_intent(text: str) -> Intent | None:
    words = normalise(text)
    if words in _STOP:
        return Simple(action="stop")
    if words in _PAUSE:
        return Simple(action="pause")
    if words in _REPEAT:
        return Simple(action="repeat_last")
    if words in _STATUS:
        return Simple(action="status")
    for change, phrases in _SPEECH.items():
        if words in phrases:
            return AdjustSpeech.model_validate({"action": "adjust_speech", "change": change})
    return None


_RESERVED_WORDS: tuple[tuple[str, str], ...] = (
    (r"\b(delete|remove|erase|clear)\b", "delete_path"),
    (r"\b(move|rename)\b", "move_path"),
    (r"\b(overwrite|replace)\b", "overwrite_path"),
    (r"\b(install|uninstall)\b", "install_app"),
    (r"\b(change|set|turn (on|off))\b", "change_setting"),
)


class RuleIntentSource:
    def __init__(self, allowlist: Allowlist) -> None:
        self._allow = allowlist

    def cancel(self) -> None:
        return None

    def parse(self, text: str) -> Intent:
        try:
            return control_intent(text) or self._parse(text.strip().rstrip(".!?"))
        except ValueError:  # a field was too long for its schema
            return UNKNOWN

    def parse_exact(self, text: str) -> Intent | None:
        """An intent only when the request plainly names an approved app, root or site."""
        try:
            intent = control_intent(text) or self._parse(text.strip().rstrip(".!?"))
        except ValueError:
            return None
        if isinstance(intent, OpenApp):
            names = {app.name.casefold() for app in self._allow.apps}
            return intent if intent.name.casefold() in names else None
        if isinstance(intent, OpenFolder):
            roots = {root.name.casefold() for root in self._allow.folder_roots}
            plain = re.match(
                r"^(?:please )?open (?:my |the )?(\w+)(?: folder)?$", text.strip(" .!?"), re.I
            )
            return intent if plain and plain.group(1).casefold() in roots else None
        if isinstance(intent, Reserved | OpenUrl):
            return None
        return intent if intent.action != "unknown" else None

    def _parse(self, text: str) -> Intent:
        lowered = text.lower()
        for pattern, action in _RESERVED_WORDS:
            if re.search(pattern, lowered):
                return Reserved.model_validate({"action": action})
        match = re.match(
            r"^(?:please )?(?:open|show|go to|visit)(?: up)? (?:the |my )?(.+)$", text, re.I
        )
        if not match:
            return UNKNOWN
        thing = match.group(1).strip()
        if re.match(r"^[a-z][a-z0-9+.\-]*:", thing, re.I) and not re.match(r"^[a-z]:", thing, re.I):
            return OpenUrl(action="open_url", url=thing)
        if re.match(r"^[\w\-]+(\.[\w\-]+)+(/\S*)?$", thing):
            return OpenUrl(action="open_url", url=f"https://{thing}")
        for app in self._allow.apps:
            if thing.casefold() == app.name.casefold():
                return OpenApp(action="open_app", name=app.name)
        folder = re.sub(r"\s+(folder|directory)$", "", thing, flags=re.I)
        roots = {root.name.casefold(): root.name for root in self._allow.folder_roots}
        first, _, rest = folder.replace("/", "\\").partition("\\")
        if first.casefold() in roots:
            return OpenFolder(action="open_folder", root=roots[first.casefold()], subpath=rest)
        if folder != thing and roots:
            return OpenFolder(action="open_folder", root=next(iter(roots.values())), subpath=folder)
        return OpenApp(action="open_app", name=thing)
