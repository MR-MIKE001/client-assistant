"""The voice loop: microphone, wake phrase or name, push-to-talk, follow-ups and yes/no answers."""

from __future__ import annotations

import difflib
import logging
import re
import threading
import time
from collections.abc import Callable
from typing import Protocol

import numpy as np
import numpy.typing as npt

from assistant.app import Assistant
from assistant.audio.input import EndOfSpeech, Frame, MicrophoneError
from assistant.brain.quick import RESUME, interruption, sounds_like
from assistant.safety.confirm import normalise
from assistant.state import InvalidTransition, State, Stopped

log = logging.getLogger(__name__)
START_TIMEOUT_S = 6.0  # how long to wait for speech to begin after the hotkey or wake phrase
CUE_S = 0.3  # the tone lasts 0.12 s; the rest lets its echo die away before listening
NAME_MAX_S = 8.0  # longest utterance checked for the assistant's name ("Jarvis, open Chrome")
INTERRUPT_MAX_S = 6.0  # D63: room for "bot, open my documents" over its own voice
NOISE_CAP = 500.0  # the learned room level never rises so high that a voice cannot pass it
# Said in a follow-up to end the conversation without a reply.
FOLLOW_UP_DONE = {
    "no", "no thanks", "no thank you", "thats all", "that is all", "thank you", "thanks",
    "nothing", "nothing else", "bye", "goodbye", "ok thanks", "okay thanks", "im done", "done",
}  # fmt: skip
_BEFORE_NAME = {"hey", "hi", "high", "hello", "ok", "okay", "oh", "excuse", "me", "please", "yo"}
VOICE_SOURCES = frozenset({"hotkey", "wake", "window", "tray", "follow_up", "voice"})


def name_heard(text: str, name: str) -> tuple[bool, str]:
    """Whether ``text`` starts with the name (after "hey" and the like), and what follows it.

    Whisper may spell an unusual name differently ("Jarvis", "Jarvas"), so a close match counts.
    """
    tokens = text.split()
    plain = [re.sub(r"[^a-z0-9]", "", token.casefold()) for token in tokens]
    target = re.sub(r"[^a-z0-9]", "", name.casefold())
    if not target:
        return False, ""
    width = max(1, len(name.split()))
    for start in range(min(3, len(plain))):
        if start and plain[start - 1] not in _BEFORE_NAME:
            break
        best, best_size = 0.0, 0
        for size in sorted({width, 1, 2}, reverse=True):
            said = "".join(plain[start : start + size])
            ratio = difflib.SequenceMatcher(None, said, target).ratio() if said else 0.0
            if ratio > best:
                best, best_size = ratio, size
        if best >= 0.7:
            return True, " ".join(tokens[start + best_size :]).lstrip(" ,.!?;:")
        # D54: a short name is often written as a sound-alike ("bot" as "but", "bought").
        # That counts only when it stands alone or a request follows, so "But I think..." in
        # ordinary talk does not wake the assistant.
        if len(target) <= 5 and len(plain) > start and sounds_like(plain[start], target):
            rest = " ".join(tokens[start + 1 :]).lstrip(" ,.!?;:")
            first = _normal(rest).split()[:1]
            if not rest or (first and first[0] in _REQUEST_START):
                return True, rest
    return False, ""


# Words a request or question to the assistant starts with (after its name).
_REQUEST_START = frozenset({
    "open", "go", "show", "start", "launch", "take", "bring", "play", "edit", "create", "make",
    "add", "write", "put", "read", "what", "whats", "who", "how", "when", "where", "which",
    "can", "could", "would", "will", "please", "tell", "call", "your", "my", "stop", "pause",
    "repeat", "help", "speak", "louder", "quieter", "slower", "faster", "are", "is", "do",
})  # fmt: skip


class Mic(Protocol):
    @property
    def is_open(self) -> bool: ...
    def open(self) -> None: ...
    def close(self) -> None: ...
    def clear(self) -> None: ...
    def read(self, timeout: float = 0.2) -> Frame | None: ...


# Pause after a question is spoken before listening for the answer (speaker echo dies away).
ANSWER_GAP_S = 0.35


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
        name_wake: bool = False,
    ) -> None:
        self.assistant = assistant
        self.mic, self.stt, self.wake = mic, stt, wake
        # D45: with no wake model, listen for the assistant's name with the speech recogniser.
        self.name_wake = name_wake and wake is None
        self._follow_up = False  # D46: listen once more after a spoken request is answered
        self._heard_self = False  # D69: it spoke while stopped; its own words are dropped
        self._noise = 120.0  # D57: background level of the room, kept between captures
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
        return (self.wake is not None or self.name_wake) and (
            self.assistant.store.get().activation.wake_enabled
        )

    def _sync_microphone(self) -> bool:
        """Open the microphone only while listening is allowed. True when it is open."""
        allowed = (
            self.assistant.state not in (State.PAUSED, State.STOPPED) or self._wakes_off()
        ) and (
            self._wake_enabled()
            or self._request is not None
            or self._follow_up
            or self.assistant.confirmer.pending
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

    def _wakes_off(self) -> bool:
        """D69: stopped or paused by voice; only the name is listened for."""
        assistant = self.assistant
        return (
            assistant.state in (State.PAUSED, State.STOPPED)
            and assistant.name_wakes
            and self._wake_enabled()
        )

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
        if assistant.state in (State.PAUSED, State.STOPPED):
            self._follow_up = False
            self._listen_while_off()
            return
        if (
            assistant.confirmer.pending
            and assistant.state is State.CONFIRMING
            and not assistant.is_speaking
        ):
            self._listen_for_answer()
            return
        if self._request is not None:
            source, self._request = self._request, None
            self._follow_up = False
            self.mic.clear()
            self._listen(source)
            return
        if (
            assistant.is_speaking
            and assistant.state not in (State.PAUSED, State.STOPPED)
            and (self.wake is None or self.name_wake)
        ):
            self._listen_while_speaking()
            return
        if self._follow_up and self._follow_up_due():
            self._follow_up = False
            self.mic.clear()
            self._listen("follow_up")
            return
        if self.name_wake and self._wake_enabled():
            if assistant.state is State.IDLE and not assistant.is_speaking and not self._follow_up:
                self._listen_for_name()
            else:
                self.mic.read(0.1)  # keep the queue short while busy
            return
        frame = self.mic.read(0.1)
        if frame is None or self.wake is None or not self._wake_enabled():
            return
        if assistant.state in (State.IDLE, State.SPEAKING) and self.wake.heard(frame):
            assistant.speaker.cancel()
            self._listen("wake")

    def _settings(self, start_timeout_s: float = START_TIMEOUT_S) -> EndOfSpeech:
        speech = self.assistant.store.get().speech_input
        return EndOfSpeech(speech.silence_timeout_s, start_timeout_s, speech.max_utterance_s)

    def _follow_up_due(self) -> bool:
        """True once the answer to the last spoken request has been given and spoken."""
        assistant = self.assistant
        if assistant.state in (State.PAUSED, State.STOPPED):
            self._follow_up = False
            return False
        return assistant.state is State.IDLE and not assistant.is_speaking and assistant.is_idle

    def _listen_for_name(self) -> None:
        """Catch one short utterance and check it for the assistant's name. Nothing is kept."""
        assistant = self.assistant
        speech = assistant.store.get().speech_input
        catcher = EndOfSpeech(min(speech.silence_timeout_s, 0.8), 1.0, NAME_MAX_S)
        catcher.noise = self._noise  # the room's level, learned over many checks (D57)
        audio = catcher.capture(
            lambda: self.mic.read(0.1),
            lambda: (
                self._closed.is_set()
                or self._request is not None
                or assistant.confirmer.pending
                or assistant.state is not State.IDLE
                or assistant.is_speaking  # D59: then "stop" is listened for instead
            ),
        )
        self._noise = min(catcher.noise, NOISE_CAP)
        if audio is None or assistant.state is not State.IDLE or self._request is not None:
            return
        text, confidence = self.stt.transcribe(audio)
        heard, rest = name_heard(text, assistant.profile.assistant_name)
        if not heard or assistant.state is not State.IDLE:
            return
        log.info("name heard")
        if len(rest.split()) >= 2:  # "Jarvis, open Chrome": act on the rest at once
            try:
                assistant.machine.to(State.LISTENING)
                assistant.machine.to(State.THINKING)
            except (Stopped, InvalidTransition):
                return
            self._submit(rest, "wake", confidence)
            return
        assistant.speaker.cancel()
        self._listen("wake")

    def _listen_while_off(self) -> None:
        """D69: after a spoken "stop" or "pause", the name (alone or with a request) starts the
        assistant again. Nothing else is acted on, and nothing heard is kept."""
        assistant = self.assistant
        if self.wake is not None and not self.name_wake:
            frame = self.mic.read(0.1)
            if frame is not None and self._wakes_off() and self.wake.heard(frame):
                assistant.resume("wake")
                self._follow_up = True
            return
        if assistant.is_speaking:  # "Stopped. Say bot..." must not wake it
            self.mic.read(0.1)
            self._heard_self = True
            return
        if self._heard_self:
            self._heard_self = False
            self.mic.clear()
        speech = assistant.store.get().speech_input
        catcher = EndOfSpeech(min(speech.silence_timeout_s, 0.8), 1.0, INTERRUPT_MAX_S)
        catcher.noise = self._noise
        audio = catcher.capture(
            lambda: self.mic.read(0.1),
            lambda: (
                self._closed.is_set()
                or self._request is not None
                or not self._wakes_off()
                or assistant.is_speaking
            ),
        )
        self._noise = min(catcher.noise, NOISE_CAP)
        if (
            audio is None
            or self._request is not None
            or not self._wakes_off()
            or assistant.is_speaking
        ):
            return
        text, confidence = self.stt.transcribe(audio)
        heard, rest = name_heard(text, assistant.profile.assistant_name)
        if not heard or not self._wakes_off() or assistant.is_speaking:
            return
        log.info("name heard while stopped")
        assistant.resume("wake")
        rest = rest.strip(" .,!?")
        if len(rest.split()) >= 2 and normalise(rest) not in RESUME:
            # "Bot, read the playbook": back on, and the request is done
            deadline = time.monotonic() + 5.0
            while assistant.is_speaking and time.monotonic() < deadline:
                time.sleep(0.05)
            self._submit(rest, "wake", confidence)
            return
        self._follow_up = True  # "Bot" alone: back on, then listen for what is wanted

    def _listen_while_speaking(self) -> None:
        """D59: "stop" (or the name) said while the assistant talks makes it stop talking at
        once and listen for what the person wants. Its own voice from the speakers is ignored."""
        assistant = self.assistant
        spoken = assistant.speaking_text
        catcher = EndOfSpeech(0.5, 1.0, INTERRUPT_MAX_S)
        catcher.noise = self._noise
        audio = catcher.capture(
            lambda: self.mic.read(0.1),
            lambda: self._closed.is_set() or self._request is not None or not assistant.is_speaking,
        )
        if audio is None or self._request is not None:
            return
        spoken = f"{spoken} {assistant.speaking_text}"
        text, confidence = self.stt.transcribe(audio)
        wanted = interruption(text, assistant.profile.assistant_name, spoken)
        if wanted is None:
            return
        log.info("stop heard while speaking")
        assistant.interrupt("voice")
        if assistant.confirmer.pending:
            return  # the question was cut short; the yes/no listening follows as usual
        self._follow_up = False
        deadline = time.monotonic() + 1.0
        while assistant.is_speaking and time.monotonic() < deadline:
            time.sleep(0.02)
        self.mic.clear()
        if len(wanted.split()) >= 2:  # D63: "bot, open my documents" said over its voice
            while assistant.state is State.SPEAKING and time.monotonic() < deadline + 1.0:
                time.sleep(0.01)
            try:
                assistant.machine.to(State.LISTENING)
                assistant.machine.to(State.THINKING)
            except (Stopped, InvalidTransition):
                return
            self._submit(wanted, "wake", confidence)
            return
        self._listen("wake")

    def _cue_and_clear(self) -> None:
        """Play the "speak now" tone, let it finish, then drop what the microphone heard so
        far (D55). Otherwise the tone from the speakers counts as the start of speech, and a
        person who waits a moment after the tone gets "I did not hear anything"."""
        self._cue()
        time.sleep(CUE_S)
        self.mic.clear()

    def _submit(self, text: str, source: str, confidence: float) -> None:
        if source in VOICE_SOURCES and self.assistant.store.get().activation.follow_up_s > 0:
            self._follow_up = True
        self.assistant.submit(text, source, confidence)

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
        self._cue_and_clear()
        follow_up = source == "follow_up"
        start = self.assistant.store.get().activation.follow_up_s if follow_up else START_TIMEOUT_S
        deadline = time.monotonic() + start
        while True:
            catcher = self._settings(max(deadline - time.monotonic(), 0.1))
            catcher.noise = self._noise
            audio = catcher.capture(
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
            # A cough, a click or the tone's echo gives no words: keep waiting for the person
            # until the time is up, rather than "I did not hear anything" as they start (D57).
            if text or audio is None or time.monotonic() >= deadline - 0.5:
                break
        if not text:
            machine.to(State.IDLE)
            # Silence after a follow-up tone just ends the conversation.
            if not self._cancel_capture.is_set() and not follow_up:
                self.assistant.announce(self.assistant.messages.get("nothing_heard"))
            return
        if follow_up and _normal(text) in FOLLOW_UP_DONE:
            machine.to(State.IDLE)
            self.assistant.announce(self.assistant.messages.get("follow_up_done"))
            return
        machine.to(State.THINKING)
        self._submit(text, source, confidence)

    def _listen_for_answer(self) -> None:
        """Hear "yes" or "no" for a pending question, with the same tone as any other request."""
        confirmer = self.assistant.confirmer
        # Let the end of the question die away, then drop what the microphone heard of it, so
        # the assistant never answers its own "say yes or no".
        time.sleep(ANSWER_GAP_S)
        if not confirmer.pending or self.assistant.is_speaking:
            return
        self._cue_and_clear()
        speech = self.assistant.store.get().speech_input
        catcher = EndOfSpeech(speech.silence_timeout_s, confirmer.timeout_s, 4.0)
        audio = catcher.capture(
            lambda: self.mic.read(0.1),
            lambda: self._closed.is_set() or not confirmer.pending or self.assistant.is_speaking,
        )
        if audio is None or not confirmer.pending:
            return
        answer = getattr(self.stt, "transcribe_answer", self.stt.transcribe)
        text, _ = answer(audio)
        if text and confirmer.pending:
            self.assistant.submit(text, "voice")


def _normal(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", text.casefold())).strip()
