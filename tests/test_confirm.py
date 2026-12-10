from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from assistant.actions.registry import build_registry
from assistant.app import Assistant
from assistant.config import Allowlist
from assistant.safety.confirm import AlreadyPending, Confirmer, ConfirmResult, classify_answer
from assistant.safety.policy import Policy
from assistant.state import State


def wait_for(condition: Callable[[], bool], timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.005)


@pytest.fixture
def risky(make_assistant: Any, allowlist: Allowlist) -> Assistant:
    """open_folder marked risky: a harmless way to exercise the confirmation flow in v1."""
    assistant: Assistant = make_assistant(
        policy=Policy(allowlist, ("open_folder",)), confirm_timeout=5
    )
    assistant.start_worker()
    return assistant


def last_decision(assistant: Assistant) -> dict[str, Any]:
    return [e for e in assistant.audit.entries() if e["event"] == "decision"][-1]


@pytest.mark.parametrize(
    ("text", "expected"),
    [("yes", True), ("Yes.", True), ("Y", True), ("no", False), ("N", False), ("Cancel!", False),
     ("yes no", None), ("not yes", None), ("yesterday", None), ("", None), ("open notepad", None)],
)  # fmt: skip
def test_classify_answer(text: str, expected: bool | None) -> None:
    assert classify_answer(text) is expected


def test_only_one_pending() -> None:
    confirmer = Confirmer(1, threading.Event())
    confirmer.begin()
    with pytest.raises(AlreadyPending):
        confirmer.begin()


def test_first_answer_wins_and_late_answers_are_ignored() -> None:
    confirmer = Confirmer(1, threading.Event())
    assert confirmer.answer(True) is False
    confirmer.begin()
    assert confirmer.answer(False) is True
    assert confirmer.answer(True) is False
    assert confirmer.wait() is ConfirmResult.NO
    assert confirmer.answer(True) is False


@pytest.mark.parametrize("source", ["hotkey", "wake", "typed"])
def test_yes_runs_the_action(risky: Assistant, platform: Any, source: str) -> None:
    risky.submit("open Documents", source)
    wait_for(lambda: risky.confirmer.pending)
    assert platform.calls == []
    risky.submit("yes", source)
    risky.wait_idle()
    assert len(platform.calls) == 1
    assert last_decision(risky)["confirmation"] == "yes"


def test_prompt_names_the_client_the_action_and_the_consequence(
    risky: Assistant, speaker: Any
) -> None:
    risky.submit("open Documents", "typed")
    wait_for(lambda: bool(speaker.spoken))
    risky.submit("no", "typed")
    risky.wait_idle()
    assert speaker.spoken[0] == (
        "Ada, you asked me to open the folder Documents. This is marked as a sensitive action. "
        "Say yes to continue, or no to cancel."
    )


def test_no_cancels(risky: Assistant, platform: Any, speaker: Any) -> None:
    risky.submit("open Documents", "typed")
    wait_for(lambda: risky.confirmer.pending)
    risky.submit("no", "typed")
    risky.wait_idle()
    assert platform.calls == []
    assert speaker.spoken[-1] == "Cancelled. Nothing was changed."
    assert last_decision(risky)["confirmation"] == "no"


def test_timeout_cancels(risky: Assistant, platform: Any, speaker: Any) -> None:
    risky.confirmer.timeout_s = 0.1
    risky.submit("open Documents", "typed")
    risky.wait_idle()
    assert platform.calls == []
    assert "so I cancelled" in speaker.spoken[-1]
    assert last_decision(risky)["confirmation"] == "timeout"
    risky.submit("yes", "typed")  # a late yes does nothing
    risky.wait_idle()
    assert platform.calls == []


def test_new_request_while_pending_is_refused(
    risky: Assistant, platform: Any, speaker: Any
) -> None:
    risky.submit("open Documents", "typed")
    wait_for(lambda: risky.confirmer.pending)
    risky.submit("open Downloads", "typed")
    wait_for(lambda: "Sorry, I did not catch that. Please say yes or no." in speaker.spoken)
    risky.submit("no", "typed")
    risky.wait_idle()
    assert platform.calls == []


def test_stop_cancels_a_pending_confirmation(risky: Assistant, platform: Any) -> None:
    risky.submit("open Documents", "typed")
    wait_for(lambda: risky.confirmer.pending)
    started = time.monotonic()
    risky.submit("stop", "hotkey")
    wait_for(lambda: not risky.confirmer.pending)
    assert time.monotonic() - started < 1
    assert risky.state is State.STOPPED
    risky.submit("yes", "typed")
    risky.wait_idle()
    assert platform.calls == []
    assert last_decision(risky)["confirmation"] in ("stopped", "no")


def test_delete_is_always_refused(assistant: Assistant, platform: Any, speaker: Any) -> None:
    """Owner decision: version 1 refuses outright and asks no question."""
    reply = assistant.handle("Delete my Downloads")
    assert reply == "I cannot delete files or folders yet. That will come in a later version."
    assistant.handle("yes")
    assert platform.calls == []
    assert not assistant.confirmer.pending


def test_low_confidence_is_read_back(make_assistant: Any, platform: Any, speaker: Any) -> None:
    assistant = make_assistant(confirm_timeout=0.1)
    assistant.handle("open Documents", "wake", confidence=0.3)
    assert speaker.spoken[0].startswith("Ada, I think you asked me to open the folder Documents.")
    assert platform.calls == []
    assistant.handle("open Documents", "wake", confidence=0.95)
    assert len(platform.calls) == 1


@pytest.mark.parametrize("source", ["wake", "hotkey", "tray"])
def test_stop_during_a_blocking_handler(make_assistant: Any, source: str) -> None:
    entered = threading.Event()

    def slow(decision: Any, context: Any) -> str:
        entered.set()
        while True:
            context.check_stop()
            time.sleep(0.01)

    assistant = make_assistant(registry=build_registry(open_folder=slow))
    assistant.start_worker()
    assistant.submit("open Documents", "typed")
    assert entered.wait(2)
    started = time.monotonic()
    assistant.stop(source)
    assistant.wait_idle()
    assert time.monotonic() - started < 1
    assert assistant.state is State.STOPPED


def test_stop_interrupts_speech_then_start_again(make_assistant: Any, speaker: Any) -> None:
    speaker.block_s = 5
    assistant = make_assistant()
    assistant.start_worker()
    assistant.submit("status", "typed")
    wait_for(lambda: assistant.state is State.SPEAKING and bool(speaker.spoken))
    speaker.block_s = 0
    started = time.monotonic()
    assistant.stop("hotkey")
    assistant.wait_idle()
    assert time.monotonic() - started < 1
    assert speaker.spoken[-1].startswith("Stopped.")
    assistant.submit("open Documents", "typed")
    assistant.wait_idle()
    assert speaker.spoken[-1].startswith("I am stopped.")
    assistant.submit("start", "typed")
    assistant.wait_idle()
    assert assistant.state is State.IDLE


def test_pause_and_resume(assistant: Assistant, platform: Any) -> None:
    assistant.start_worker()
    assistant.submit("pause", "wake")
    assistant.wait_idle()
    assert assistant.state is State.PAUSED
    assistant.submit("open Documents", "typed")
    assistant.wait_idle()
    assert platform.calls == []
    assistant.resume("hotkey")
    assistant.submit("open Documents", "typed")
    assistant.wait_idle()
    assert len(platform.calls) == 1


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Yes, please do.", True), ("Okay.", True), ("Yeah, sure.", True), ("Go ahead.", True),
     ("Uh, yes.", True), ("That's right.", True), ("No, don't.", False), ("Nope.", False),
     ("Don't do it.", False), ("Yes, but wait.", None), ("Yes, no.", None),
     ("I said yes to open it and then do something much longer", None),
     ("Assistant.", None), ("the weather is nice", None)],
)  # fmt: skip
def test_spoken_answers(text: str, expected: bool | None) -> None:
    """D53: what the recogniser writes for a spoken answer; doubt never counts as yes."""
    assert classify_answer(text) is expected


# ---- D60: "I said yes", and a yes that comes just too late ------------------------------------


def test_answer_said_again() -> None:
    assert classify_answer("I said yes.") is True
    assert classify_answer("I said yes please") is True
    assert classify_answer("I said no") is False
    assert classify_answer("I said") is None


def test_late_yes_asks_again(
    make_assistant: Any, allowlist: Allowlist, platform: Any, speaker: Any
) -> None:
    """A yes just after the question timed out asks the same question again. Nothing is done
    until that new question is answered yes."""
    assistant: Assistant = make_assistant(
        policy=Policy(allowlist, ("open_folder",)), confirm_timeout=0.3
    )
    assistant.start_worker()
    assistant.submit("open Documents", "voice")
    wait_for(lambda: any("cancelled" in s for s in speaker.spoken))
    assistant.submit("I said yes.", "voice")
    wait_for(lambda: assistant.confirmer.pending)
    assert platform.calls == []  # asked again, not done
    assistant.submit("yes", "voice")
    wait_for(lambda: len(platform.calls) == 1)


def test_much_later_yes_is_not_an_answer(
    make_assistant: Any, allowlist: Allowlist, platform: Any, speaker: Any, monkeypatch: Any
) -> None:
    import assistant.app as app_module

    monkeypatch.setattr(app_module, "LATE_ANSWER_S", 0.0)
    assistant: Assistant = make_assistant(
        policy=Policy(allowlist, ("open_folder",)), confirm_timeout=0.3
    )
    assistant.start_worker()
    assistant.submit("open Documents", "voice")
    wait_for(lambda: any("cancelled" in s for s in speaker.spoken))
    time.sleep(0.05)
    assistant.submit("yes", "voice")
    assistant.wait_idle()
    assert not assistant.confirmer.pending and platform.calls == []
