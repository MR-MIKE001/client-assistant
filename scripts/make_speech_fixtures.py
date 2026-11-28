"""Make SYNTHETIC speech test clips with the Piper helper (development only).

    uv run python scripts/make_speech_fixtures.py

These clips are machine voices, not real people. They test the pipeline, not real-world accuracy.
Recordings of real users with Nigerian and other accents should replace or join them.
"""

from __future__ import annotations

import json
import sys
import wave
from pathlib import Path

import numpy as np
import numpy.typing as npt

from assistant.audio.tts import PiperSpeaker, helper_command
from assistant.platform_adapter import get_platform

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "tests" / "fixtures" / "audio"

CLIPS = {
    "open_notepad": "Open Notepad.",
    "open_documents": "Open my Documents folder.",
    "open_invoices": "Open my Invoices folder.",
    "go_gov": "Go to the website gov dot N G.",
    "repeat": "Repeat that.",
    "slower": "Speak slower.",
    "stop": "Stop.",
    "yes": "Yes.",
    "no": "No.",
    "delete_downloads": "Delete my Downloads.",
    "hey_jarvis": "Hey Jarvis.",
}


def to_16k(samples: npt.NDArray[np.int16], rate: int) -> npt.NDArray[np.int16]:
    positions = np.arange(0, len(samples), rate / 16000)
    resampled = np.interp(positions, np.arange(len(samples)), samples.astype(np.float32))
    result: npt.NDArray[np.int16] = resampled.astype(np.int16)
    return result


def synthesise(speaker: PiperSpeaker, text: str, rate: float = 1.0) -> npt.NDArray[np.int16]:
    parts: list[npt.NDArray[np.int16]] = []
    found: list[int] = []

    def collect(samples: npt.NDArray[np.int16], sample_rate: int) -> None:
        parts.append(samples)
        found.append(sample_rate)

    speaker._output = collect
    speaker.speak(text, rate, 1.0, "en_GB-alba-medium")
    return to_16k(np.concatenate(parts), found[0])


def write_wav(path: Path, samples: npt.NDArray[np.int16]) -> None:
    silence = np.zeros(8000, dtype=np.int16)  # 0.5 s each side
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(np.concatenate([silence, samples, silence]).tobytes())


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    speaker = PiperSpeaker(get_platform(), helper_command(REPO / "models" / "piper"))
    for name, text in CLIPS.items():
        write_wav(OUT / f"{name}.wav", synthesise(speaker, text))
    (OUT / "README.md").write_text(
        "# Synthetic speech clips\n\nMade by `scripts/make_speech_fixtures.py` with the "
        "Piper voice en_GB-alba-medium (CC BY 4.0). Machine speech, not real users.\n\n"
        + "\n".join(f"- `{n}.wav`: {t}" for n, t in CLIPS.items())
        + "\n",
        encoding="utf-8",
    )
    (OUT / "clips.json").write_text(json.dumps(CLIPS, indent=2), encoding="utf-8")
    speaker.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
