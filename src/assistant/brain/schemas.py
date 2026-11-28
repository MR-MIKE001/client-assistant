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


class OpenFolder(_Intent):
    action: Literal["open_folder"]
    root: str = Field(min_length=1, max_length=64)
    subpath: str = Field(default="", max_length=256)
    reply: str = Field(default="", max_length=300)


class OpenUrl(_Intent):
    action: Literal["open_url"]
    url: str = Field(max_length=2048)
    reply: str = Field(default="", max_length=300)


class OpenApp(_Intent):
    action: Literal["open_app"]
    name: str = Field(max_length=64)
    reply: str = Field(default="", max_length=300)


class Simple(_Intent):
    action: Literal["status", "repeat_last", "stop", "pause", "unknown"]
    reply: str = Field(default="", max_length=300)


class AdjustSpeech(_Intent):
    """E4: rate and volume are adjustable by voice. This is the assistant's own voice only."""

    action: Literal["adjust_speech"]
    change: Literal["slower", "faster", "louder", "quieter"]
    reply: str = Field(default="", max_length=300)


class Answer(_Intent):
    action: Literal["answer"]
    text: str = Field(max_length=300)
    reply: str = Field(default="", max_length=300)


class Reserved(_Intent):
    """Recognised so they can be refused clearly. No handler exists for any of them."""

    action: ReservedAction
    reply: str = Field(default="", max_length=300)


Intent = OpenFolder | OpenUrl | OpenApp | Simple | AdjustSpeech | Answer | Reserved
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
