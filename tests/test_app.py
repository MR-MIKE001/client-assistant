from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
import yaml

from assistant.app import Assistant

ALL_INTENTS = {
    "open Documents": "Done. I have opened the Documents folder.",
    "go to gov.ng": "Done. I have opened gov.ng in your browser.",
    "open notepad": "Done. I have opened Notepad.",
    "status": "Ada, I can open folders in Documents, Downloads, Desktop.",
    "repeat that": "I have not said anything yet.",
    "what time is it?": "It is 3:05 PM.",
    "gibberish words": "Sorry, I did not understand.",
    "delete my files": "I cannot delete files or folders yet.",
    "speak slower": "I will speak slower.",
    "pause": "Paused.",
    "stop": "Stopped.",
}


@pytest.mark.parametrize("source", ["wake", "hotkey", "typed"])
@pytest.mark.parametrize("text", list(ALL_INTENTS))
def test_every_intent_by_every_method_is_spoken(
    make_assistant: Any, speaker: Any, source: str, text: str
) -> None:
    """E1 and E2."""
    assistant = make_assistant(now=lambda: datetime(2026, 11, 28, 15, 5))
    assistant.start_worker()
    assistant.submit(text, source)
    assistant.wait_idle()
    assert len(speaker.spoken) == 1
    assert speaker.spoken[0].startswith(ALL_INTENTS[text])


def test_greeting_uses_the_name(assistant: Assistant, speaker: Any) -> None:
    assistant.greet()
    assert "Ada" in speaker.spoken[0]


def test_repeat_that(assistant: Assistant, speaker: Any) -> None:
    assistant.handle("open Documents")
    assistant.handle("repeat that")
    assistant.handle("say that again")
    assert speaker.spoken == ["Done. I have opened the Documents folder."] * 3


def test_speak_slower_is_applied_and_persisted(
    assistant: Assistant, speaker: Any, tmp_path: Path
) -> None:
    assistant.handle("status")
    assistant.handle("speak slower")
    assert speaker.settings[1][0] < speaker.settings[0][0]
    saved = yaml.safe_load((tmp_path / "settings.yaml").read_text())
    assert saved["speech_output"]["rate"] == speaker.settings[1][0]


def test_rate_and_volume_stop_at_their_limits(assistant: Assistant, speaker: Any) -> None:
    for _ in range(12):
        assistant.handle("speak slower")
        assistant.handle("louder")
    assert speaker.spoken[-2:] == [
        "This is the slowest I can speak.",
        "This is the loudest I can speak.",
    ]


def test_config_edit_applies_without_restart(
    assistant: Assistant, speaker: Any, config_folder: Path, tmp_path: Path
) -> None:
    assistant.handle("status")
    (tmp_path / "settings.yaml").write_text("speech_output: {rate: 1.5, voice: en_GB-other-low}")
    assistant.handle("status")
    assert speaker.settings[-1][0] == 1.5
    assert speaker.settings[-1][2] == "en_GB-other-low"


def test_broken_intent_source_does_not_crash(make_assistant: Any) -> None:
    class Broken:
        def parse(self, text: str) -> Any:
            raise RuntimeError("model crashed")

        def cancel(self) -> None: ...

    assert (
        make_assistant(intents=Broken())
        .handle("find my old photos please")
        .startswith("Sorry, I did not")
    )
