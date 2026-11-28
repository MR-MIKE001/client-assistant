"""Speech output through the separate piper-helper program (GPL-3.0, kept out of this process)."""

from __future__ import annotations

import json
import logging
import struct
import threading
from pathlib import Path
from typing import IO, Any

import numpy as np

from assistant.config import app_root
from assistant.platform_adapter import Platform

log = logging.getLogger(__name__)
SLICE_S = 0.1  # audio is played in short slices, so cancel takes effect quickly


class SpeechUnavailable(Exception):
    pass


def helper_command(voices_dir: Path) -> list[str]:
    """The installed helper program, or the development copy."""
    root = app_root()
    installed = root / "piper-helper" / "piper-helper.exe"
    if installed.is_file():
        return [str(installed), str(voices_dir)]
    dev_python = root / "piper-helper" / ".venv" / "Scripts" / "python.exe"
    script = root / "piper-helper" / "piper_helper.py"
    if dev_python.is_file() and script.is_file():
        return [str(dev_python), str(script), str(voices_dir)]
    raise SpeechUnavailable("piper-helper not found")


class PiperSpeaker:
    def __init__(self, platform: Platform, command: list[str], output: Any = None) -> None:
        self._platform = platform
        self._command = command
        self._process: Any = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._output = output  # for tests: a callable (samples, sample_rate) -> None

    def _helper(self) -> Any:
        if self._process is None or self._process.poll() is not None:
            self._process = self._platform.spawn_pipe(self._command)
        return self._process

    def cancel(self) -> None:
        self._cancel.set()

    def close(self) -> None:
        if self._process is not None:
            self._process.kill()
            self._process = None

    def speak(self, text: str, rate: float, volume: float, voice: str) -> None:
        with self._lock:
            self._cancel.clear()
            process = self._helper()
            request = {"voice": voice, "text": text, "length_scale": round(1.0 / rate, 3)}
            try:
                process.stdin.write(json.dumps(request).encode() + b"\n")
                process.stdin.flush()
                header = json.loads(process.stdout.readline() or b"{}")
                if "sample_rate" not in header:
                    self._read_chunks(process.stdout, None)
                    raise SpeechUnavailable(header.get("error", "speech helper stopped"))
                self._play(process.stdout, int(header["sample_rate"]), volume)
            except (OSError, ValueError) as exc:
                self.close()
                raise SpeechUnavailable(str(exc)) from exc

    def _read_chunks(self, stream: IO[bytes], handle: Any) -> None:
        while True:
            size = struct.unpack("<I", stream.read(4))[0]
            if size == 0:
                return
            data = stream.read(size)
            if handle is not None and not self._cancel.is_set():
                handle(data)

    def _play(self, stream: IO[bytes], sample_rate: int, volume: float) -> None:
        def scaled(data: bytes) -> Any:
            samples = np.frombuffer(data, dtype=np.int16).astype(np.float32) * volume
            return np.clip(samples, -32768, 32767).astype(np.int16)

        if self._output is not None:
            self._read_chunks(stream, lambda data: self._output(scaled(data), sample_rate))
            return
        import sounddevice as sd

        step = int(sample_rate * SLICE_S)
        with sd.OutputStream(samplerate=sample_rate, channels=1, dtype="int16") as out:

            def play(data: bytes) -> None:
                samples = scaled(data)
                for start in range(0, len(samples), step):
                    if self._cancel.is_set():
                        out.abort()
                        return
                    out.write(samples[start : start + step])

            # Chunks still arriving after a cancel are read and dropped, to keep the pipe in step.
            self._read_chunks(stream, play)
