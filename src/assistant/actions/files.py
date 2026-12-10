"""open_folder handler. Version 1 has no code that deletes, moves or overwrites files."""

from __future__ import annotations

import os
from pathlib import Path

from assistant.actions.reading import Unreadable, extract_text
from assistant.actions.registry import ActionContext
from assistant.config import IMAGE_TYPES, MEDIA_TYPES, READABLE_TYPES
from assistant.safety.policy import Decision, is_inside


def open_folder(decision: Decision, context: ActionContext) -> str:
    target = decision.target
    if not isinstance(target, Path):
        raise TypeError("open_folder needs an approved path")
    # Check again just before opening, in case the folder was swapped for a link meanwhile.
    real = os.path.realpath(target)
    roots = [os.path.realpath(root.path) for root in context.allowlist.folder_roots]
    if os.path.normcase(real) != os.path.normcase(str(target)) or not any(
        is_inside(real, root) for root in roots
    ):
        return context.messages.get("deny_folder")
    context.platform.open_folder(Path(real))
    return context.messages.get("folder_opened", name=decision.display_name)


def open_file(decision: Decision, context: ActionContext) -> str:
    """D48: open an approved document in its own program (Word, Notepad...) to read or edit."""
    target = decision.target
    if not isinstance(target, Path):
        raise TypeError("open_file needs an approved path")
    real = os.path.realpath(target)
    roots = [os.path.realpath(root.path) for root in context.allowlist.folder_roots]
    files = context.allowlist.files
    if (
        not files.enabled
        or not os.path.isfile(real)
        or Path(real).suffix.lower() not in files.types
        or not any(is_inside(real, root) for root in roots)
    ):
        return context.messages.get("deny_file")
    context.platform.open_document(Path(real))
    suffix = Path(real).suffix.lower()
    key = (
        "picture_opened"
        if suffix in IMAGE_TYPES
        else "media_playing"
        if suffix in MEDIA_TYPES
        else "file_opened"
    )
    return context.messages.get(key, name=decision.display_name)


def read_file(decision: Decision, context: ActionContext) -> str:
    """D56: read a document aloud, a part at a time. The file is only read."""
    target = decision.target
    if not isinstance(target, Path) or context.reader is None:
        return context.messages.get("deny_file")
    real = os.path.realpath(target)
    if (
        not context.allowlist.files.enabled
        or not os.path.isfile(real)
        or Path(real).suffix.lower() not in READABLE_TYPES
        or not _inside_roots(real, context)
    ):
        return context.messages.get("deny_read", name=decision.display_name)
    try:
        text = extract_text(Path(real))
    except Unreadable:
        return context.messages.get("read_failed", name=decision.display_name)
    if not text:
        return context.messages.get("read_empty", name=decision.display_name)
    context.reader.start(decision.display_name, text)
    return next_part(context, first=True)


def next_part(context: ActionContext, first: bool = False) -> str:
    """The next part of the document being read, with what to say to hear more."""
    reader = context.reader
    taken = reader.take() if reader is not None else None
    if reader is None or taken is None:
        if reader is not None and reader.parts:
            return context.messages.get("read_end", name=reader.name)
        return context.messages.get("nothing_to_read")
    part, number, total = taken
    lead = context.messages.get("read_start", name=reader.name, parts=total) if first else ""
    if number < total:
        tail = context.messages.get("read_more_tail", number=number, parts=total)
    else:
        tail = context.messages.get("read_end", name=reader.name)
    return " ".join(piece for piece in (lead, part, tail) if piece)


def _inside_roots(path: str, context: ActionContext) -> bool:
    roots = [os.path.realpath(root.path) for root in context.allowlist.folder_roots]
    return any(is_inside(path, root) for root in roots)


def create_folder(decision: Decision, context: ActionContext) -> str:
    """D52: make one new folder. Never replaces anything; the parent must already exist."""
    target = decision.target
    if not isinstance(target, Path) or not context.allowlist.files.create:
        return context.messages.get("deny_create")
    parent = os.path.realpath(target.parent)
    if not _inside_roots(parent, context) or not os.path.isdir(parent):
        return context.messages.get("deny_folder")
    try:
        os.mkdir(os.path.join(parent, target.name))  # fails if anything already has the name
    except FileExistsError:
        return context.messages.get("already_exists", name=target.name)
    return context.messages.get("folder_created", name=decision.display_name)


def create_file(decision: Decision, context: ActionContext) -> str:
    """D52: make one new text file with the person's words, then open it to keep editing."""
    target = decision.target
    intent = decision.intent
    if not isinstance(target, Path) or not context.allowlist.files.create:
        return context.messages.get("deny_create")
    parent = os.path.realpath(target.parent)
    if not _inside_roots(parent, context) or not os.path.isdir(parent):
        return context.messages.get("deny_folder")
    path = Path(parent) / target.name
    text = getattr(intent, "text", "").strip()
    try:
        with open(path, "x", encoding="utf-8", newline="\r\n") as handle:  # "x": never replaces
            if text:
                handle.write(text + "\n")
    except FileExistsError:
        return context.messages.get("already_exists", name=target.name)
    context.platform.open_document(path)
    key = "file_created_with_text" if text else "file_created"
    return context.messages.get(key, name=decision.display_name)


def add_text(decision: Decision, context: ActionContext) -> str:
    """D52: add one line to the end of a text file. Nothing already there is changed."""
    from assistant.config import WRITABLE_TYPES

    target = decision.target
    text = getattr(decision.intent, "text", "").strip()
    if not isinstance(target, Path) or not context.allowlist.files.add_text or not text:
        return context.messages.get("deny_add_text")
    real = os.path.realpath(target)
    if (
        not _inside_roots(real, context)
        or not os.path.isfile(real)
        or Path(real).suffix.lower() not in WRITABLE_TYPES
        or any(ch in text for ch in "\r\n")
    ):
        return context.messages.get("deny_add_text")
    # D61: the file is open in Notepad: add the line there, at the end, so the window shows it
    # and saving it later does not lose it.
    from assistant.actions.editor import open_in_editor, window_name
    from assistant.editor_typing import EditorLost

    window = open_in_editor(context, Path(real).name)
    if window is not None:
        context.check_stop()
        try:
            context.platform.type_into(window, text, at_end=True)
        except EditorLost:
            return context.messages.get("editor_lost", window=window_name(window))
        return context.messages.get(
            "text_added_in_editor",
            text=text,
            name=decision.display_name,
            window=window_name(window),
        )
    with open(real, "rb") as handle:  # does the file already end with a line break?
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if size:
            handle.seek(size - 1)
        needs_break = size > 0 and handle.read(1) not in (b"\n", b"\r")
    with open(real, "a", encoding="utf-8", newline="\r\n") as handle:  # "a": only adds
        handle.write(("\n" if needs_break else "") + text + "\n")
    return context.messages.get("text_added", text=text, name=decision.display_name)
