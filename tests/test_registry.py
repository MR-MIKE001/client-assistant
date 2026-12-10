from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assistant.actions.registry import NotApproved, Registry, build_registry
from assistant.app import Assistant
from assistant.brain.schemas import KNOWN_ACTIONS, RESERVED_ACTIONS
from assistant.config import Allowlist
from assistant.safety.policy import Policy


@pytest.mark.parametrize("action", [*sorted(RESERVED_ACTIONS), "run_shell"])
def test_reserved_and_unknown_actions_cannot_be_registered(action: str) -> None:
    with pytest.raises(ValueError):
        Registry().register(action, lambda d, c: "")


def test_every_usable_action_has_a_handler() -> None:
    handled_by_app = {"stop", "pause"}
    assert build_registry().actions() == KNOWN_ACTIONS - RESERVED_ACTIONS - handled_by_app


def test_denied_decision_cannot_run(assistant: Assistant, policy: Policy, platform: Any) -> None:
    decision = policy.evaluate({"action": "open_folder", "root": "Private"})
    with pytest.raises(NotApproved):
        build_registry().run(decision, assistant._context(0), confirmed=True)
    assert platform.calls == []


def test_unconfirmed_risky_decision_cannot_run(
    assistant: Assistant, allowlist: Allowlist, platform: Any
) -> None:
    decision = Policy(allowlist, ("open_folder",)).evaluate(
        {"action": "open_folder", "root": "Documents"}
    )
    with pytest.raises(NotApproved):
        build_registry().run(decision, assistant._context(0))
    assert platform.calls == []


def test_handler_crash_is_spoken_and_logged(make_assistant: Any, speaker: Any) -> None:
    def crash(decision: Any, context: Any) -> str:
        raise RuntimeError("boom")

    assistant = make_assistant(registry=build_registry(open_folder=crash))
    reply = assistant.handle("open Documents")
    assert reply.startswith("Sorry, something went wrong")
    assert speaker.spoken == [reply]
    entry = assistant.audit.entries()[-1]
    assert (entry["result"], entry["error"]) == ("error", "RuntimeError: boom")
    assert assistant.handle("status").startswith("Ada, I can open")


def test_open_app_launches_only_the_fixed_path(assistant: Assistant, platform: Any) -> None:
    assert assistant.handle("open notepad") == "Done. I have opened Notepad."
    assert platform.calls == [("launch", str(Path("C:/Windows/System32/notepad.exe")))]


def test_missing_app_is_reported(make_assistant: Any, allowlist: Allowlist, platform: Any) -> None:
    apps = ({"name": "ghost", "executable": "C:/Nowhere/ghost.exe"},)
    assistant = make_assistant(allowlist=allowlist.model_validate({"apps": apps}))
    assert assistant.handle("open ghost") == "Ghost is not installed on this computer."
    assert platform.calls == []
