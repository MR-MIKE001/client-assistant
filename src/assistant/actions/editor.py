"""D61: typing into the open editor (Notepad, WordPad or Word), and a few editing keys.

The document on screen is the one that changes, so what the person sees is always what is in
it. Writing to the file behind an open editor's back would be lost when the editor saves.
"""

from __future__ import annotations

import re
from pathlib import Path

from assistant.actions.registry import ActionContext
from assistant.editor_typing import EditorLost, EditorWindow
from assistant.safety.policy import Decision

# Words that mean "the editor that is open" rather than a document's name.
_ANY = frozenset({
    "", "it", "this", "that", "here", "there", "the document", "document", "the file", "file",
    "the page", "page", "the editor", "editor", "the note", "note", "this file", "this document",
    "the open document", "the current document", "current document", "my document",
})  # fmt: skip
_PROGRAMS = {
    "notepad": "notepad.exe",
    "note pad": "notepad.exe",
    "wordpad": "wordpad.exe",
    "word pad": "wordpad.exe",
    "word": "winword.exe",
    "microsoft word": "winword.exe",
}


def _words(text: str) -> set[str]:
    return set(re.sub(r"[^a-z0-9]+", " ", text.casefold()).split())


def find_editor(context: ActionContext, name: str = "") -> EditorWindow | None:
    """The editor window meant: the one named, or else the one nearest the front."""
    windows = context.platform.editor_windows(context.allowlist.typing.editors)
    if not windows:
        return None
    wanted = re.sub(r"^(?:the|my|in|into)\s+", "", name.strip().casefold()).strip()
    if wanted in _ANY:
        return windows[0]
    program = _PROGRAMS.get(wanted)
    if program is not None:
        return next((w for w in windows if w.program == program), None)
    # A document's name: "shopping list" for "Shopping List.txt - Notepad".
    said = _words(Path(wanted).stem if "." in wanted else wanted) - {"the", "my", "a", "file"}
    for window in windows:
        title = window.title.rsplit(" - ", 1)[0] if " - " in window.title else window.title
        if said and said <= _words(title):
            return window
    return None


def window_name(window: EditorWindow) -> str:
    """ "Shopping List.txt - Notepad" is said as it is; "*Untitled - Notepad" as "Notepad"."""
    title = window.title.lstrip("*").strip()
    if title.casefold().startswith("untitled"):
        return title.rsplit(" - ", 1)[-1] if " - " in title else "the editor"
    return title


def type_text(decision: Decision, context: ActionContext) -> str:
    intent = decision.intent
    text = getattr(intent, "text", "").strip()
    if not context.allowlist.typing.enabled or not text:
        return context.messages.get("deny_typing")
    window = find_editor(context, getattr(intent, "name", ""))
    if window is None:
        return context.messages.get("no_editor")
    context.check_stop()
    try:
        context.platform.type_into(window, text)
    except EditorLost:
        return context.messages.get("editor_lost", window=window_name(window))
    return context.messages.get("typed", window=window_name(window))


def editor_key(decision: Decision, context: ActionContext) -> str:
    key = getattr(decision.intent, "key", "")
    if not context.allowlist.typing.enabled:
        return context.messages.get("deny_typing")
    window = find_editor(context)
    if window is None:
        return context.messages.get("no_editor")
    context.check_stop()
    try:
        context.platform.press_key(window, key)
    except EditorLost:
        return context.messages.get("editor_lost", window=window_name(window))
    return context.messages.get(f"key_{key}", window=window_name(window))


def open_in_editor(context: ActionContext, file_name: str) -> EditorWindow | None:
    """The editor window showing this file, if one is open ("Shopping List.txt - Notepad")."""
    if not context.allowlist.typing.enabled:
        return None
    wanted = file_name.casefold()
    for window in context.platform.editor_windows(context.allowlist.typing.editors):
        if window.title.lstrip("*").strip().casefold().startswith(wanted):
            return window
    return None
