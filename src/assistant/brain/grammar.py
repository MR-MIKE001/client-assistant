"""Generate the GBNF grammar from the Pydantic intent models at start-up (brief section 9.3).

Nothing here is written by hand per intent, so the grammar and the schema cannot drift apart.
Fields marked ``model_output: False`` (the ``reply``) are left out: handlers produce the replies.
"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel

from assistant.brain.schemas import INTENT_MODELS

# llama.cpp gets slow with very large repeat counts, and max_tokens ends output long before this.
# Pydantic still enforces the schema's own limits afterwards.
MAX_GRAMMAR_STRING = 300

_COMMON = (
    'char ::= [^"\\\\\\x00-\\x1F\\x7F] | "\\\\" ["\\\\/]\n'
    'ws ::= " "?'
)  # fmt: skip


def _literal(text: str) -> str:
    """A GBNF literal that matches ``text`` exactly."""
    return json.dumps(text, ensure_ascii=True)


def _value_rule(name: str, schema: dict[str, Any]) -> str:
    if "const" in schema:
        return _literal(json.dumps(schema["const"]))
    if "enum" in schema:
        return "(" + " | ".join(_literal(json.dumps(item)) for item in schema["enum"]) + ")"
    if schema.get("type") == "string":
        low = int(schema.get("minLength", 0))
        if "maxLength" not in schema:
            raise ValueError(f"{name}: every string needs a maximum length")
        high = min(int(schema["maxLength"]), MAX_GRAMMAR_STRING)
        return f'"\\"" char{{{low},{high}}} "\\""'
    raise ValueError(f"{name}: unsupported field type {schema!r}")


def _object_rule(model: type[BaseModel]) -> str:
    properties: dict[str, dict[str, Any]] = model.model_json_schema()["properties"]
    parts: list[str] = []
    for name, schema in properties.items():
        if schema.get("model_output") is False:
            continue
        separator = '"{" ws' if not parts else '"," ws'
        rule = _value_rule(f"{model.__name__}.{name}", schema)
        parts.append(f'{separator} {_literal(json.dumps(name))} ":" ws {rule}')
    return " ".join(parts) + ' "}"'


def build_grammar(models: tuple[type[BaseModel], ...] = INTENT_MODELS) -> str:
    names = [model.__name__.lower() for model in models]
    lines = ["root ::= " + " | ".join(names)]
    lines += [
        f"{name} ::= {_object_rule(model)}" for name, model in zip(names, models, strict=True)
    ]
    lines.append(_COMMON)
    return "\n".join(lines) + "\n"
