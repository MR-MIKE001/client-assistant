"""The voice loop: microphone, wake phrase, push-to-talk and spoken yes/no answers."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Protocol

import numpy as np
import numpy.typing as npt

from assistant.app import Assistant
from assistant.audio.input import EndOfSpeech, Frame, MicrophoneError
from assistant.state import InvalidTransition, State, Stopped

log = logging.getLogger(__name__)
START_TIMEOUT_S = 6.0  # how long to wait for speech to begin after the hotkey or wake phrase


class Mic(Protocol):
    @property
    def is_open(self) -> bool: ...
    def open(self) -> None: ...
    def close(self) -> None: ...
    def clear(self) -> None: ...
    def read(self, timeout: float = 0.2) -> Frame | None: ...


class SpeechToText(Protocol):
    def transcribe(self, audio: npt.NDArray[np.float32]) -> tuple[str, float]: ...


class Wake(Protocol):
    def heard(self, frame: Frame) -> bool: ...
    def reset(self) -> None: ...


class VoiceLoop:
    def __init__(
        self,
        assistant: Assistant,
        mic: Mic,
        stt: SpeechToText,
        wake: Wake | None = None,
        cue: Callable[[], None] | None = None,
    ) -> None:
        self.assistant = assistant
        self.mic, self.stt, self.wake = mic, stt, wake
        self._cue = cue or (lambda: None)
        self._request: str | None = None
        self._cancel_capture = threading.Event()
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None
        self.mic_failed = False

    # ---- called from hotkey, tray and window threads ----------------------------------------

    def push_to_talk(self, source: str = "hotkey") -> None:
        state = self.assistant.state
        if state in (State.PAUSED, State.STOPPED):
            self.assistant.resume(source)
        elif state is State.LISTENING:
            self._cancel_capture.set()  # pressing again cancels listening
        elif state in (State.IDLE, State.SPEAKING):
            self.assistant.speaker.cancel()
            self._request = source

    # ---- the loop -----------------------------------------------------------------------------

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name="voice", daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._closed.set()
        self._cancel_capture.set()
        if self._thread:
            self._thread.join(timeout=2)
        self.mic.close()

    def _wake_enabled(self) -> bool:
        return self.wake is not None and self.assistant.store.get().activation.wake_enabled

    def _sync_microphone(self) -> bool:
        """Open the microphone only while listening is allowed. True when it is open."""
        allowed = self.assistant.state not in (State.PAUSED, State.STOPPED) and (
            self._wake_enabled() or self._request is not None or self.assistant.confirmer.pending
        )
        if allowed and not self.mic.is_open:
            try:
                self.mic.open()
                self.mic_failed = False
            except MicrophoneError:
                if not self.mic_failed:
                    self.mic_failed = True
                    self._request = None
                    self.assistant.announce(self.assistant.messages.get("microphone_missing"))
                return False
        elif not allowed and self.mic.is_open:
            self.mic.close()
        return self.mic.is_open

    def _run(self) -> None:
        while not self._closed.is_set():
            try:
                self._step()
            except Exception:
                log.exception("voice loop error")
                time.sleep(0.5)

    def _step(self) -> None:
        if not self._sync_microphone():
            time.sleep(0.1)
            return
        assistant = self.assistant
        if (
            assistant.confirmer.pending
            and assistant.state is State.CONFIRMING
            and not assistant.is_speaking
        ):
            self._listen_for_answer()
            return
        if self._request is not None:
            source, self._request = self._request, None
            self.mic.clear()
            self._listen(source)
            return
        frame = self.mic.read(0.1)
        if frame is None or self.wake is None or not self._wake_enabled():
            return
        if assistant.state in (State.IDLE, State.SPEAKING) and self.wake.heard(frame):
            assistant.speaker.cancel()
            self._listen("wake")

    def _settings(self) -> EndOfSpeech:
        speech = self.assistant.store.get().speech_input
        return EndOfSpeech(speech.silence_timeout_s, START_TIMEOUT_S, speech.max_utterance_s)

    def _listen(self, source: str) -> None:
        machine = self.assistant.machine
        deadline = time.monotonic() + 1.0
        while machine.state is State.SPEAKING and time.monotonic() < deadline:
            time.sleep(0.01)
        try:
            machine.to(State.LISTENING)
        except (Stopped, InvalidTransition):
            return
        self._cancel_capture.clear()
        self._cue()
        audio = self._settings().capture(
            lambda: self.mic.read(0.1),
            lambda: (
                self._closed.is_set()
                or self._cancel_capture.is_set()
                or machine.state is not State.LISTENING
            ),
        )
        if machine.state is not State.LISTENING:
            return
        text, confidence = self.stt.transcribe(audio) if audio is not None else ("", 0.0)
        if machine.state is not State.LISTENING:
            return  # stopped or paused while transcribing
        if not text:
            machine.to(State.IDLE)
            if not self._cancel_capture.is_set():
                self.assistant.announce(self.assistant.messages.get("nothing_heard"))
            return
        machine.to(State.THINKING)
        self.assistant.submit(text, source, confidence)

    def _listen_for_answer(self) -> None:
        confirmer = self.assistant.confirmer
        speech = self.assistant.store.get().speech_input
        catcher = EndOfSpeech(speech.silence_timeout_s, confirmer.timeout_s, 4.0)
        audio = catcher.capture(
            lambda: self.mic.read(0.1),
            lambda: self._closed.is_set() or not confirmer.pending,
        )
        if audio is None or not confirmer.pending:
            return
        text, _ = self.stt.transcribe(audio)
        if text and confirmer.pending:
            self.assistant.submit(text, "voice")
