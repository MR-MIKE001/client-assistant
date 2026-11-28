"""Wake phrase detection with openWakeWord.

No wake model is shipped: the pretrained openWakeWord models are licensed for non-commercial use
only. The owner supplies a licensed model for the configured phrase. Until then, wake is off and
the hotkey is the way in.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from assistant.audio.input import Frame


class WakeUnavailable(Exception):
    pass


class WakeDetector:
    def __init__(self, model_path: Path, threshold: float = 0.5) -> None:
        folder = model_path.parent
        features = (folder / "melspectrogram.onnx", folder / "embedding_model.onnx")
        if not model_path.is_file() or not all(path.is_file() for path in features):
            raise WakeUnavailable(f"wake model files not found next to {model_path}")
        try:
            from openwakeword.model import Model

            self._model: Any = Model(
                wakeword_models=[str(model_path)],
                inference_framework="onnx",
                melspec_model_path=str(features[0]),
                embedding_model_path=str(features[1]),
            )
        except Exception as exc:
            raise WakeUnavailable(str(exc)) from exc
        self._threshold = threshold

    def heard(self, frame: Frame) -> bool:
        scores: dict[str, float] = self._model.predict(frame)
        if max(scores.values(), default=0.0) >= self._threshold:
            self._model.reset()
            return True
        return False

    def reset(self) -> None:
        self._model.reset()
