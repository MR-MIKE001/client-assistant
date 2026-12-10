"""open_folder handler. Version 1 has no code that deletes, moves or overwrites files."""

from __future__ import annotations

import os
from pathlib import Path

from assistant.actions.registry import ActionContext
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
    return context.messages.get("file_opened", name=decision.display_name)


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
    with open(real, "rb") as handle:  # does the file already end with a line break?
        handle.seek(0, os.SEEK_END)
        size = handle.tell()
        if size:
            handle.seek(size - 1)
        needs_break = size > 0 and handle.read(1) not in (b"\n", b"\r")
    with open(real, "a", encoding="utf-8", newline="\r\n") as handle:  # "a": only adds
        handle.write(("\n" if needs_break else "") + text + "\n")
    return context.messages.get("text_added", text=text, name=decision.display_name)
