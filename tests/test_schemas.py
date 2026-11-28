from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from assistant.brain.schemas import KNOWN_ACTIONS, RESERVED_ACTIONS, OpenFolder, parse_intent


def test_valid_intent() -> None:
    intent = parse_intent('{"action":"open_folder","root":"Documents","subpath":"Invoices"}')
    assert intent == OpenFolder(action="open_folder", root="Documents", subpath="Invoices")


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not json",
        "{",
        "[]",
        "null",
        "42",
        '{"action":"run_shell","command":"dir"}',
        '{"action":"open_folder"}',
        '{"action":"open_folder","root":""}',
        '{"action":"open_folder","root":"Documents","extra":1}',
        '{"action":"open_folder","root":"' + "x" * 65 + '"}',
        '{"action":"open_url","url":"' + "x" * 2049 + '"}',
        '{"action":["open_app"],"name":"notepad"}',
        '{"action":"open_app","name":5}',
        "[" * 100000,
        b"\xff\xfe",
    ],
)
def test_malformed_output_becomes_unknown(raw: str | bytes) -> None:
    assert parse_intent(raw).action == "unknown"


@given(st.text())
def test_any_text_is_safe(raw: str) -> None:
    assert parse_intent(raw).action in KNOWN_ACTIONS


def test_reserved_actions_are_known() -> None:
    assert RESERVED_ACTIONS <= KNOWN_ACTIONS
    assert len(RESERVED_ACTIONS) == 5
