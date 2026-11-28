"""Speech to text with a local faster-whisper model."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from assistant.config import Allowlist, SpeechInputSection


class SpeechModelMissing(Exception):
    pass


def vocabulary_hint(allowlist: Allowlist, limit: int = 40) -> str:
    """Words the recogniser should expect: approved names and the folders inside each root."""
    words = [root.name for root in allowlist.folder_roots] + [app.name for app in allowlist.apps]
    words += [site.removeprefix("*.") for site in allowlist.websites.allowed_domains]
    for root in allowlist.folder_roots:
        try:
            words += sorted(
                entry.name
                for entry in root.path.iterdir()
                if entry.is_dir() and not entry.name.startswith((".", "$"))
            )[:limit]
        except OSError:
            continue
    return "Yes. No. Open " + ", ".join(dict.fromkeys(words[: limit * 2])) + "."


class Transcriber:
    def __init__(self, model_dir: Path, settings: SpeechInputSection, hint: str = "") -> None:
        if not (model_dir / "model.bin").is_file():
            raise SpeechModelMissing(str(model_dir))
        from faster_whisper import WhisperModel

        self._model: Any = WhisperModel(
            str(model_dir), device=settings.device, compute_type=settings.compute_type
        )
        self._hint = hint or None

    def transcribe(self, audio: npt.NDArray[np.float32]) -> tuple[str, float]:
        """Return the text and a confidence from 0 to 1."""
        segments, _ = self._model.transcribe(
            audio,
            language="en",
            beam_size=1,
            condition_on_previous_text=False,
            initial_prompt=self._hint,
            without_timestamps=True,
            vad_filter=False,
        )
        parts = [seg for seg in segments if seg.no_speech_prob < 0.8]
        if not parts:
            return "", 0.0
        text = " ".join(seg.text.strip() for seg in parts).strip()
        logprob = sum(seg.avg_logprob for seg in parts) / len(parts)
        return text, round(math.exp(logprob), 3)
