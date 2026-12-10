"""Microphone input and end-of-speech detection. Audio stays in memory and is never saved."""

from __future__ import annotations

import contextlib
import queue
import threading
from collections.abc import Callable
from typing import Any

import numpy as np
import numpy.typing as npt

SAMPLE_RATE = 16000
FRAME = 1280  # 80 ms, the frame size openWakeWord expects
FRAME_S = FRAME / SAMPLE_RATE

Frame = npt.NDArray[np.int16]


class MicrophoneError(Exception):
    pass


class Microphone:
    """Opens the default input device only while the assistant may listen."""

    def __init__(self) -> None:
        self.frames: queue.Queue[Frame] = queue.Queue(maxsize=200)
        self._stream: Any = None
        self._lock = threading.Lock()

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def open(self) -> None:
        import sounddevice as sd

        with self._lock:
            if self._stream is not None:
                return
            try:
                stream = sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype="int16",
                    blocksize=FRAME,
                    callback=self._callback,
                )
                stream.start()
            except Exception as exc:
                raise MicrophoneError(str(exc)) from exc
            self._stream = stream

    def close(self) -> None:
        with self._lock:
            stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        self.clear()

    def clear(self) -> None:
        while True:
            try:
                self.frames.get_nowait()
            except queue.Empty:
                return

    def _callback(self, data: Any, frames: int, time: Any, status: Any) -> None:
        with contextlib.suppress(queue.Full):
            self.frames.put_nowait(data[:, 0].copy())

    def read(self, timeout: float = 0.2) -> Frame | None:
        try:
            return self.frames.get(timeout=timeout)
        except queue.Empty:
            return None


def rms(frame: Frame) -> float:
    return float(np.sqrt(np.mean(np.square(frame.astype(np.float32)))))


class EndOfSpeech:
    """Energy-based detector: speech starts above the noise floor, ends after a silence."""

    def __init__(self, silence_timeout_s: float, start_timeout_s: float, max_s: float) -> None:
        self.silence_frames = max(1, round(silence_timeout_s / FRAME_S))
        self.start_frames = max(1, round(start_timeout_s / FRAME_S))
        self.max_frames = max(1, round(max_s / FRAME_S))
        self.noise = 120.0

    def capture(
        self, read: Callable[[], Frame | None], abort: Callable[[], bool]
    ) -> npt.NDArray[np.float32] | None:
        """Collect one utterance. None when nothing was said or the capture was aborted."""
        frames: list[Frame] = []
        pre_roll: list[Frame] = []
        loud: list[bool] = []
        started = False
        quiet = waited = 0
        while not abort():
            frame = read()
            if frame is None:
                continue
            level = rms(frame)
            threshold = max(350.0, self.noise * 3.0)
            if not started:
                waited += 1
                pre_roll = [*pre_roll[-3:], frame]
                loud = [*loud[-2:], level > threshold]
                # Speech is loud for two of three frames; one click or the tone's echo is not.
                if sum(loud) >= 2:
                    started, frames = True, list(pre_roll)
                elif level > threshold:
                    pass  # maybe the first frame of a word: keep the noise floor as it is
                else:
                    self.noise = 0.95 * self.noise + 0.05 * level
                    if waited >= self.start_frames:
                        return None
                continue
            frames.append(frame)
            quiet = quiet + 1 if level < threshold else 0
            if quiet >= self.silence_frames or len(frames) >= self.max_frames:
                break
        if abort() or not frames:
            return None
        audio: npt.NDArray[np.float32] = np.concatenate(frames).astype(np.float32) / 32768.0
        return audio
