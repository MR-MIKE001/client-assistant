"""Typed intents (brief section 9). The language model can only ever produce one of these."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

ReservedAction = Literal[
    "delete_path", "move_path", "overwrite_path", "install_app", "change_setting"
]
RESERVED_ACTIONS: frozenset[str] = frozenset(get_args(ReservedAction))


class _Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    # Kept from brief section 9.2. The model is not asked for it: handlers produce the reply, so
    # the model can never announce a success that did not happen.
    reply: str = Field(default="", max_length=300, json_schema_extra={"model_output": False})


class OpenFolder(_Intent):
    action: Literal["open_folder"]
    root: str = Field(min_length=1, max_length=64)
    subpath: str = Field(default="", max_length=256)


class OpenUrl(_Intent):
    action: Literal["open_url"]
    url: str = Field(max_length=2048)


class OpenApp(_Intent):
    action: Literal["open_app"]
    name: str = Field(max_length=64)


class OpenFile(_Intent):
    """D48: a document in an approved folder, opened in its own program to read or edit."""

    action: Literal["open_file"]
    name: str = Field(max_length=128)


class CreateFolder(_Intent):
    """D52: a new folder. The last part of subpath is the new folder; the rest must exist."""

    action: Literal["create_folder"]
    root: str = Field(default="", max_length=64)
    subpath: str = Field(max_length=256)


class CreateFile(_Intent):
    """D52: a new plain-text file, never replacing one, optionally with the person's words."""

    action: Literal["create_file"]
    root: str = Field(default="", max_length=64)
    subpath: str = Field(default="", max_length=256)
    name: str = Field(max_length=128)
    text: str = Field(default="", max_length=1000)


class AddText(_Intent):
    """D52: a line added to the end of an existing text file. Nothing is removed or replaced."""

    action: Literal["add_text"]
    name: str = Field(max_length=128)
    text: str = Field(max_length=1000)


class TypeText(_Intent):
    """D61: the person's own words, typed where the cursor is in the open editor (Notepad,
    WordPad or Word). ``name``: the document or editor they named, if any."""

    action: Literal["type_text"]
    name: str = Field(default="", max_length=128)
    text: str = Field(max_length=2000)


class WriteText(_Intent):
    """D61: "help me write a letter to my landlord": the assistant writes the text, reads the
    start back, and types it into the open editor after a yes."""

    action: Literal["write_text"]
    topic: str = Field(max_length=200)


class EditorKey(_Intent):
    """D61: a key in the open editor: a new line, undo, redo, save, or delete the last word."""

    action: Literal["editor_key"]
    key: Literal["new_line", "undo", "redo", "save", "delete_word"]


class ReadFile(_Intent):
    """D56: read a text or Word document aloud, a part at a time. Nothing is changed."""

    action: Literal["read_file"]
    name: str = Field(max_length=128)


class ReadPage(_Intent):
    """D62: read a website's words aloud, or describe what is on it. Nothing is clicked or sent.

    With no address, the page opened last (or, for read_page, the document opened last).
    """

    action: Literal["read_page", "describe_page"]
    url: str = Field(default="", max_length=2048)


class Simple(_Intent):
    action: Literal["status", "repeat_last", "stop", "pause", "read_more", "unknown"]


class AdjustSpeech(_Intent):
    """E4: rate and volume are adjustable by voice. This is the assistant's own voice only."""

    action: Literal["adjust_speech"]
    change: Literal["slower", "faster", "louder", "quieter"]


class Answer(_Intent):
    action: Literal["answer"]
    text: str = Field(max_length=300)


class Reserved(_Intent):
    """Recognised so they can be refused clearly. No handler exists for any of them."""

    action: ReservedAction


Intent = (
    OpenFolder
    | OpenUrl
    | OpenApp
    | OpenFile
    | CreateFolder
    | CreateFile
    | AddText
    | ReadFile
    | ReadPage
    | TypeText
    | WriteText
    | EditorKey
    | Simple
    | AdjustSpeech
    | Answer
    | Reserved
)
INTENT_MODELS: tuple[type[_Intent], ...] = get_args(Intent)
IntentAdapter: TypeAdapter[Intent] = TypeAdapter(Annotated[Intent, Field(discriminator="action")])

KNOWN_ACTIONS: frozenset[str] = frozenset(
    name for model in INTENT_MODELS for name in get_args(model.model_fields["action"].annotation)
)

UNKNOWN = Simple(action="unknown")


def parse_intent(raw: str | bytes | dict[str, Any]) -> Intent:
    """Turn model output into an intent. Anything malformed becomes ``unknown``; never raises."""
    try:
        data = raw if isinstance(raw, dict) else json.loads(raw)
        return IntentAdapter.validate_python(data)
    except (ValidationError, ValueError, TypeError, RecursionError):
        return UNKNOWN
