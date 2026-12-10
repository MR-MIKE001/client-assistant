"""Problems found by the end-to-end run (docs/DECISIONS.md D36 to D40)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from assistant.brain.quick import RuleIntentSource, clock_question, grounded, mentions_reserved
from assistant.brain.schemas import RESERVED_ACTIONS, UNKNOWN, Answer, Intent, parse_intent
from assistant.config import Allowlist
from assistant.runtime import LoadingIntentSource

REPO = Path(__file__).resolve().parents[1]


class FixedModel:
    """An intent source that always returns the same intent, like a model that guessed."""

    def __init__(self, intent: Intent) -> None:
        self.intent = intent

    def parse(self, text: str) -> Intent:
        return self.intent

    def cancel(self) -> None:
        return None


# ---- D38: clock questions ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "what is the date today",
        "What's the date today?",
        "what day is it today",
        "what day is today",
        "please can you tell me the date",
        "what date is it",
        "today's date",
        "abeg what is today's date",
    ],
)
def test_date_phrasings(text: str) -> None:
    assert clock_question(text) == "date"


@pytest.mark.parametrize(
    "text", ["what time is it now", "can you tell me the time please", "what's the time now"]
)
def test_time_phrasings(text: str) -> None:
    assert clock_question(text) == "time"


@pytest.mark.parametrize(
    "text", ["open my documents", "update my date of birth", "what time does the bank open"]
)
def test_not_clock_questions(text: str) -> None:
    assert clock_question(text) is None


def test_date_today_is_answered_from_the_clock(make_assistant: Any) -> None:
    assistant = make_assistant(now=lambda: datetime(2026, 12, 9, 20, 4))
    assert "9 December 2026" in assistant.handle("what is the date today")


@pytest.mark.parametrize(
    "text", ["Today's date is [insert current date]", "Hello {name}", "It is <time>"]
)
def test_template_answers_are_not_spoken(make_assistant: Any, text: str) -> None:
    model = FixedModel(Answer(action="answer", text=text))
    reply = make_assistant(intents=model).handle("do you know today's day")
    assert reply.startswith("Sorry, I did not understand")


def test_real_answers_are_spoken(make_assistant: Any) -> None:
    model = FixedModel(Answer(action="answer", text="The capital of Nigeria is Abuja."))
    assert make_assistant(intents=model).handle("capital of nigeria") == (
        "The capital of Nigeria is Abuja."
    )


# ---- D36: grounding ----------------------------------------------------------------------------


def intent(**data: str) -> Intent:
    result = parse_intent(data)
    assert result != UNKNOWN, data
    return result


@pytest.mark.parametrize(
    ("text", "data"),
    [
        ("Erm, that one, you know now", {"action": "open_url", "url": "https://gov.ng"}),
        ("hmm the thing for there", {"action": "open_app", "name": "notepad"}),
        ("open it", {"action": "open_folder", "root": "Documents", "subpath": ""}),
        ("go to my bank", {"action": "open_url", "url": "https://bank.example"}),
    ],
)
def test_invented_targets_are_not_grounded(text: str, data: dict[str, str]) -> None:
    assert not grounded(intent(**data), text)


def test_every_accuracy_fixture_is_grounded() -> None:
    """The 40 model fixtures must all still pass the check, so accuracy is unchanged."""
    requests = yaml.safe_load((REPO / "tests" / "fixtures" / "requests.yaml").read_text())
    defaults = {
        "open_folder": {"root": "Documents", "subpath": ""},
        "open_url": {"url": ""},
        "open_app": {"name": ""},
    }
    checked = 0
    for request in requests:
        expect = request["expect"]
        if expect["action"] not in defaults:
            continue
        data = {**defaults[expect["action"]], **expect}
        if expect["action"] == "open_folder" and "root" not in expect:
            # The model may pick any root when none is said; the subpath carries the name.
            data["root"] = "Downloads"
        assert grounded(intent(**data), request["say"]), request["say"]
        checked += 1
    assert checked >= 20


@pytest.mark.parametrize(
    ("text", "data"),
    [
        ("open nimc dot gov dot ng", {"action": "open_url", "url": "https://nimc.gov.ng"}),
        ("go to www.gov.ng", {"action": "open_url", "url": "https://www.gov.ng/"}),
        ("open calc", {"action": "open_app", "name": "calculator"}),
        ("show my download folder", {"action": "open_folder", "root": "Downloads", "subpath": ""}),
        (
            "open School Fees",
            {"action": "open_folder", "root": "Documents", "subpath": "School Fees"},
        ),
    ],
)
def test_spoken_variants_are_grounded(text: str, data: dict[str, str]) -> None:
    assert grounded(intent(**data), text)


def test_non_open_actions_need_no_grounding() -> None:
    for action in [*sorted(RESERVED_ACTIONS), "status", "unknown", "repeat_last"]:
        assert grounded(parse_intent({"action": action}), "anything")


def test_engine_drops_an_invented_target(
    make_assistant: Any, platform: Any, allowlist: Allowlist
) -> None:
    source = LoadingIntentSource(RuleIntentSource(allowlist))
    source.model = FixedModel(intent(action="open_url", url="https://gov.ng"))
    assistant = make_assistant(intents=source)
    assert assistant.handle("erm that one you know now").startswith("Sorry, I did not")
    assert platform.calls == []
    assert assistant.handle("take me to gov.ng").startswith("Done.")
    assert platform.calls == [("open_url", "https://gov.ng")]


def test_vague_request_opens_nothing(make_assistant: Any, platform: Any, allowlist: Any) -> None:
    source = LoadingIntentSource(RuleIntentSource(allowlist))
    source.model = FixedModel(intent(action="open_url", url="https://gov.ng"))
    reply = make_assistant(intents=source).handle("Erm, that one, you know now")
    assert reply.startswith("Sorry, I did not understand")
    assert platform.calls == []


# ---- D39: while the model loads ---------------------------------------------------------------


def test_loading_reply_until_the_model_is_ready(allowlist: Allowlist) -> None:
    source = LoadingIntentSource(RuleIntentSource(allowlist), "still starting")
    early = source.parse("what is the capital of nigeria")
    assert isinstance(early, Answer)
    assert early.text == "still starting"
    # Simple commands still work at once.
    assert source.parse("open notepad").action == "open_app"
    # Once loading has finished without a model, the plain fallback answer is used.
    source.ready.set()
    assert source.parse("what is the capital of nigeria") == UNKNOWN


def test_loading_message_is_spoken(
    make_assistant: Any, allowlist: Allowlist, messages: Any
) -> None:
    source = LoadingIntentSource(RuleIntentSource(allowlist), messages.get("still_loading"))
    reply = make_assistant(intents=source).handle("who wrote things fall apart")
    assert reply == messages.get("still_loading")


# ---- D40 and wording --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("delete my downloads", "delete files or folders"),
        ("install whatsapp", "install apps"),
        ("turn off the wifi", "change computer settings"),
        ("move my invoices to the desktop", "move or rename files"),
    ],
)
def test_refusal_names_the_action(assistant: Any, text: str, words: str) -> None:
    assert assistant.handle(text) == f"I cannot {words} yet. That will come in a later version."


def test_every_reserved_action_has_wording(messages: Any) -> None:
    for action in RESERVED_ACTIONS:
        assert f"reserved_{action}" in messages


def test_mixed_request_says_the_rest_was_not_done(
    make_assistant: Any, platform: Any, messages: Any
) -> None:
    model = FixedModel(intent(action="open_app", name="notepad"))
    reply = make_assistant(intents=model).handle("open notepad; del C:\\*")
    assert reply == f"Done. I have opened Notepad. {messages.get('note_rest_ignored')}"
    assert [c[0] for c in platform.calls] == ["launch"]


def test_http_request_says_https_was_used(
    make_assistant: Any, platform: Any, messages: Any
) -> None:
    model = FixedModel(intent(action="open_url", url="https://gov.ng"))
    reply = make_assistant(intents=model).handle("open http://gov.ng")
    assert reply.endswith(messages.get("note_https"))
    assert platform.calls == [("open_url", "https://gov.ng")]


def test_plain_requests_get_no_notes(assistant: Any) -> None:
    assert assistant.handle("open notepad") == "Done. I have opened Notepad."


@pytest.mark.parametrize("text", ["delete my files", "format the disk", "open notepad then del x"])
def test_reserved_mentions(text: str) -> None:
    assert mentions_reserved(text)


@pytest.mark.parametrize("text", ["open notepad", "open the Deleted folder", "go to models.gov.ng"])
def test_no_reserved_mentions(text: str) -> None:
    assert not mentions_reserved(text)


def test_example_greeting_fits_any_hour() -> None:
    profile = yaml.safe_load((REPO / "config" / "profile.example.yaml").read_text())
    assert "morning" not in profile["greeting"].lower()
