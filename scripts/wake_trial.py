"""Wake phrase trial with SYNTHETIC speech (development only).

    uv run python -m scripts.wake_trial [--minutes 20]

1. Detection: the phrase spoken 10 times at different speeds, with light background noise.
2. False triggers: about 20 minutes of ordinary synthetic speech that never says the phrase.
Uses the non-commercial "hey jarvis" test model, because no "hey assistant" model exists yet.
A real trial with people in a quiet room is still required (brief Phase 3).
"""

from __future__ import annotations

import argparse
import itertools
import time
from pathlib import Path

import numpy as np

from assistant.audio.input import FRAME
from assistant.audio.tts import PiperSpeaker, helper_command
from assistant.audio.wake import WakeDetector
from assistant.platform_adapter import get_platform
from scripts.make_speech_fixtures import synthesise

REPO = Path(__file__).resolve().parents[1]
MODEL = REPO / "models" / "wake" / "hey_jarvis_v0.1.onnx"

SENTENCES = [
    "Good morning, how was your night?",
    "Please remember to buy bread and tomatoes from the market.",
    "The meeting at church starts at ten o'clock on Sunday.",
    "My brother called from Lagos yesterday evening.",
    "I need to pay the electricity bill before Friday.",
    "Can you read the letter from the bank to me?",
    "The weather is very hot today, so drink plenty of water.",
    "Jane and Harvey went to the shop with their grandmother.",
    "Hey, are you coming to the party this weekend?",
    "Jarring noises from the street kept me awake all night.",
    "He said hey to the driver and then sat at the back.",
    "Open the window, it is getting warm in here.",
    "The children are playing football outside the house.",
    "We will travel to Abuja for the wedding next month.",
    "Assistant teachers are needed at the primary school.",
    "Did you hear what the news said about the elections?",
]


def frames(samples: np.ndarray, noise: float, rng: np.random.Generator) -> list[np.ndarray]:
    padded = np.concatenate([np.zeros(8000, np.int16), samples, np.zeros(8000, np.int16)])
    padded = np.concatenate([padded, np.zeros(-len(padded) % FRAME, np.int16)])
    noisy = padded.astype(np.float32) + rng.normal(0, noise, len(padded))
    return list(np.clip(noisy, -32768, 32767).astype(np.int16).reshape(-1, FRAME))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=20)
    args = parser.parse_args()
    rng = np.random.default_rng(7)
    speaker = PiperSpeaker(get_platform(), helper_command(REPO / "models" / "piper"))

    hits = 0
    for rate in (0.8, 0.85, 0.9, 0.95, 1.0, 1.0, 1.05, 1.1, 1.15, 1.2):
        detector = WakeDetector(MODEL)
        clip = synthesise(speaker, "Hey Jarvis.", rate)
        hits += any(detector.heard(f) for f in frames(clip, 150, rng))
    print(f"detection: {hits}/10")

    detector = WakeDetector(MODEL)
    heard_s, false_triggers, started = 0.0, 0, time.perf_counter()
    for sentence, rate in zip(itertools.cycle(SENTENCES), itertools.cycle((0.9, 1.0, 1.1))):
        if heard_s >= args.minutes * 60:
            break
        clip = synthesise(speaker, sentence, rate)
        heard_s += len(clip) / 16000
        triggered = sum(detector.heard(f) for f in frames(clip, 150, rng))
        if triggered:
            false_triggers += triggered
            print(f"  false trigger on: {sentence!r}")
    print(
        f"false triggers: {false_triggers} in {heard_s / 60:.1f} minutes of speech "
        f"(trial took {time.perf_counter() - started:.0f} s)"
    )
    speaker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
