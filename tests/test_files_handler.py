from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from assistant.actions.files import open_folder
from assistant.app import Assistant
from assistant.safety.policy import Policy

FOLDER_DENIED = "That folder is not on your approved list."


def test_open_invoices(assistant: Assistant, platform: Any, home: Path, speaker: Any) -> None:
    assert (
        assistant.handle("open Documents\\Invoices") == "Done. I have opened the Invoices folder."
    )
    assert platform.calls == [("open_folder", os.path.realpath(home / "Documents" / "Invoices"))]
    assert speaker.spoken == ["Done. I have opened the Invoices folder."]


def test_open_my_invoices_folder(assistant: Assistant, platform: Any) -> None:
    assert assistant.handle("Open my Invoices folder") == "Done. I have opened the Invoices folder."
    assert len(platform.calls) == 1


def test_parent_escape_opens_nothing(assistant: Assistant, platform: Any) -> None:
    assert assistant.handle("open Documents\\..\\..\\Windows") == FOLDER_DENIED
    assert platform.calls == []


def test_folder_swapped_for_a_link_after_the_check(
    assistant: Assistant, policy: Policy, platform: Any, home: Path
) -> None:
    import _winapi

    (home / "Documents" / "Swap").mkdir()
    decision = policy.evaluate({"action": "open_folder", "root": "Documents", "subpath": "Swap"})
    (home / "Documents" / "Swap").rmdir()
    _winapi.CreateJunction(str(home / "Private"), str(home / "Documents" / "Swap"))
    assert open_folder(decision, assistant._context(0)) == FOLDER_DENIED
    assert platform.calls == []
