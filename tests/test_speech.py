"""Speech in and out (Phase 3)."""

from __future__ import annotations

import io
import json
import struct
import threading
import time
import wave
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from assistant.app import Assistant
from assistant.audio.input import FRAME, EndOfSpeech
from assistant.audio.tts import PiperSpeaker
from assistant.audio.voice import VoiceLoop
from assistant.config import Allowlist, load_config
from assistant.state import State

REPO = Path(__file__).resolve().parents[1]
AUDIO = REPO / "tests" / "fixtures" / "audio"
MODELS = REPO / "models"


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.005)


def load_wav(name: str) -> np.ndarray[Any, Any]:
    with wave.open(str(AUDIO / f"{name}.wav")) as handle:
        return np.frombuffer(handle.readframes(handle.getnframes()), dtype=np.int16)


def frames_of(samples: np.ndarray[Any, Any]) -> list[np.ndarray[Any, Any]]:
    padded = np.concatenate([samples, np.zeros(-len(samples) % FRAME, dtype=np.int16)])
    return list(padded.reshape(-1, FRAME))


def tone(seconds: float) -> np.ndarray[Any, Any]:
    t = np.arange(int(16000 * seconds)) / 16000
    return (8000 * np.sin(2 * np.pi * 300 * t)).astype(np.int16)


class FakeMic:
    """Plays queued audio in real time-ish, then silence. Records when it was open."""

    def __init__(self) -> None:
        self.is_open = False
        self.opened = 0
        self.pending: list[np.ndarray[Any, Any]] = []
        self.lock = threading.Lock()

    def open(self) -> None:
        self.is_open, self.opened = True, self.opened + 1

    def close(self) -> None:
        self.is_open = False

    def clear(self) -> None:
        return None

    def say(self, samples: np.ndarray[Any, Any]) -> None:
        with self.lock:
            self.pending += frames_of(samples)

    def read(self, timeout: float = 0.2) -> np.ndarray[Any, Any] | None:
        time.sleep(0.002)
        with self.lock:
            if self.pending:
                return self.pending.pop(0)
        return np.zeros(FRAME, dtype=np.int16)


class FakeStt:
    def __init__(self, text: str = "open Documents", confidence: float = 0.9) -> None:
        self.text, self.confidence, self.calls = text, confidence, 0

    def transcribe(self, audio: Any) -> tuple[str, float]:
        self.calls += 1
        return self.text, self.confidence


class FakeWake:
    def __init__(self) -> None:
        self.fire = threading.Event()

    def heard(self, frame: Any) -> bool:
        if self.fire.is_set():
            self.fire.clear()
            return True
        return False

    def reset(self) -> None:
        return None


@pytest.fixture
def voice(assistant: Assistant) -> VoiceLoop:
    assistant.start_worker()
    loop = VoiceLoop(assistant, FakeMic(), FakeStt())
    loop.start()
    yield loop
    loop.close()


# ---- end of speech ----


def test_silence_returns_nothing() -> None:
    frames = iter(frames_of(np.zeros(16000 * 3, dtype=np.int16)))
    assert EndOfSpeech(0.5, 1.0, 10).capture(lambda: next(frames), lambda: False) is None


def test_speech_ends_after_silence() -> None:
    audio = np.concatenate([np.zeros(8000, np.int16), tone(1.0), np.zeros(32000, np.int16)])
    frames = iter(frames_of(audio))
    captured = EndOfSpeech(0.5, 2.0, 10).capture(lambda: next(frames), lambda: False)
    assert captured is not None
    assert 1.0 <= len(captured) / 16000 <= 2.0


def test_one_click_is_not_speech() -> None:
    """D57: a click or the tone's echo (one 80 ms frame) does not start an utterance."""
    click = np.concatenate(
        [np.zeros(FRAME * 6, np.int16), tone(FRAME / 16000), np.zeros(32000, np.int16)]
    )
    frames = iter(frames_of(click))
    assert EndOfSpeech(0.5, 2.0, 10).capture(lambda: next(frames), lambda: False) is None


def test_long_speech_is_cut_at_the_maximum() -> None:
    frames = iter(frames_of(tone(30)))
    captured = EndOfSpeech(0.5, 2.0, 3).capture(lambda: next(frames), lambda: False)
    assert captured is not None and len(captured) / 16000 <= 3.5


# ---- voice loop ----


@pytest.mark.parametrize("source", ["hotkey", "wake"])
def test_round_trip(assistant: Assistant, speaker: Any, platform: Any, source: str) -> None:
    assistant.start_worker()
    mic, wake = FakeMic(), FakeWake()
    loop = VoiceLoop(assistant, mic, FakeStt("open Documents"), wake)
    loop.start()
    try:
        mic.say(tone(0.8))
        if source == "hotkey":
            loop.push_to_talk("hotkey")
        else:
            wake.fire.set()
        wait_for(lambda: speaker.spoken == ["Done. I have opened the Documents folder."])
        assert len(platform.calls) == 1
        entry = [e for e in assistant.audit.entries() if e["event"] == "decision"][-1]
        assert entry["source"] == source
    finally:
        loop.close()


def test_nothing_heard_is_spoken(voice: VoiceLoop, speaker: Any) -> None:
    voice.push_to_talk()
    wait_for(lambda: "I did not hear anything." in speaker.spoken, timeout=10)


def test_stop_while_listening_within_one_second(voice: VoiceLoop) -> None:
    voice.push_to_talk()
    wait_for(lambda: voice.assistant.state is State.LISTENING)
    started = time.monotonic()
    voice.assistant.stop("hotkey")
    wait_for(lambda: not voice.mic.is_open)
    assert time.monotonic() - started < 1
    assert voice.stt.calls == 0  # type: ignore[attr-defined]


@pytest.mark.parametrize("command", ["stop", "pause"])
def test_spoken_stop_and_pause_close_the_microphone(assistant: Assistant, command: str) -> None:
    assistant.start_worker()
    mic = FakeMic()
    loop = VoiceLoop(assistant, mic, FakeStt(command), FakeWake())
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        loop.push_to_talk()
        mic.say(tone(0.5))
        wait_for(lambda: assistant.state in (State.STOPPED, State.PAUSED))
        wait_for(lambda: not mic.is_open, timeout=1)
        loop.push_to_talk()  # the hotkey resumes
        wait_for(lambda: assistant.state is State.IDLE)
        wait_for(lambda: mic.is_open)
    finally:
        loop.close()


def test_microphone_is_closed_when_wake_is_off(assistant: Assistant) -> None:
    mic = FakeMic()
    loop = VoiceLoop(assistant, mic, FakeStt(), wake=None)
    loop.start()
    try:
        time.sleep(0.3)
        assert not mic.is_open  # nothing is listening until the hotkey is pressed
        loop.push_to_talk()
        wait_for(lambda: mic.is_open)
    finally:
        loop.close()


def test_hotkey_interrupts_speech(assistant: Assistant, speaker: Any) -> None:
    speaker.block_s = 5
    assistant.start_worker()
    loop = VoiceLoop(assistant, FakeMic(), FakeStt())
    loop.start()
    try:
        assistant.submit("status", "typed")
        wait_for(lambda: assistant.state is State.SPEAKING)
        speaker.block_s = 0
        loop.push_to_talk()
        wait_for(lambda: assistant.state is State.LISTENING, timeout=1.5)
    finally:
        loop.close()


def test_spoken_confirmation(make_assistant: Any, allowlist: Allowlist, platform: Any) -> None:
    from assistant.safety.policy import Policy

    assistant = make_assistant(policy=Policy(allowlist, ("open_folder",)), confirm_timeout=5)
    assistant.start_worker()
    stt = AnswerStt("open Documents")
    mic = FakeMic()
    cues: list[float] = []
    loop = VoiceLoop(assistant, mic, stt, cue=lambda: cues.append(time.monotonic()))
    loop.start()
    try:
        loop.push_to_talk()
        mic.say(tone(0.5))
        wait_for(lambda: assistant.confirmer.pending)
        wait_for(lambda: len(cues) == 2)  # D53: a tone says "answer now", as for any request
        stt.text = "Yes, please do."
        mic.say(tone(0.4))
        wait_for(lambda: len(platform.calls) == 1)
        assert stt.answers == 1  # heard with the yes/no hint, not the names hint
    finally:
        loop.close()


class AnswerStt(FakeStt):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.answers = 0

    def transcribe_answer(self, audio: Any) -> tuple[str, float]:
        self.answers += 1
        return self.transcribe(audio)


def test_unclear_answer_asks_again_and_keeps_listening(
    make_assistant: Any, allowlist: Allowlist, platform: Any, speaker: Any
) -> None:
    from assistant.safety.policy import Policy

    assistant = make_assistant(policy=Policy(allowlist, ("open_folder",)), confirm_timeout=8)
    assistant.start_worker()
    stt = AnswerStt("open Documents")
    mic = FakeMic()
    cues: list[float] = []
    loop = VoiceLoop(assistant, mic, stt, cue=lambda: cues.append(time.monotonic()))
    loop.start()
    try:
        loop.push_to_talk()
        mic.say(tone(0.5))
        wait_for(lambda: len(cues) == 2)
        stt.text = "the weather is nice"
        mic.say(tone(0.4))
        wait_for(lambda: "Sorry, I did not catch that. Please say yes or no." in speaker.spoken)
        wait_for(lambda: len(cues) == 3)  # listening again, with a tone
        stt.text = "okay"
        mic.say(tone(0.4))
        wait_for(lambda: len(platform.calls) == 1)
    finally:
        loop.close()


# ---- speech output ----


class FakeHelper:
    """Stands in for the piper-helper process."""

    def __init__(self, seconds: float = 1.0) -> None:
        self.stdin = io.BytesIO()
        audio = (np.ones(int(22050 * seconds), dtype=np.int16) * 1000).tobytes()
        body = b"".join(
            struct.pack("<I", len(audio[i : i + 4410])) + audio[i : i + 4410]
            for i in range(0, len(audio), 4410)
        )
        self.stdout = io.BytesIO(
            json.dumps({"sample_rate": 22050}).encode() + b"\n" + body + b"\0" * 4
        )

    def poll(self) -> None:
        return None

    def kill(self) -> None:
        return None


class HelperPlatform:
    def __init__(self, helper: FakeHelper) -> None:
        self.helper = helper

    def spawn_pipe(self, command: list[str]) -> FakeHelper:
        return self.helper


def test_speaker_sends_rate_and_applies_volume() -> None:
    played: list[Any] = []
    helper = FakeHelper()
    platform: Any = HelperPlatform(helper)
    speaker = PiperSpeaker(platform, ["x"], output=lambda s, r: played.append(s))
    speaker.speak("Hello Ada", rate=1.25, volume=0.5, voice="en_GB-alba-medium")
    request = json.loads(helper.stdin.getvalue())
    assert request == {"voice": "en_GB-alba-medium", "text": "Hello Ada", "length_scale": 0.8}
    assert int(np.concatenate(played).max()) == 500


def test_cancel_drops_the_rest_and_keeps_the_pipe_in_step() -> None:
    helper = FakeHelper(seconds=2)
    played: list[Any] = []

    def output(samples: Any, rate: int) -> None:
        played.append(samples)
        speaker.cancel()

    speaker = PiperSpeaker(HelperPlatform(helper), ["x"], output=output)  # type: ignore[arg-type]
    speaker.speak("long text", 1.0, 1.0, "v")
    assert len(played) == 1
    assert helper.stdout.read() == b""


# ---- real models (skipped when absent) ----

needs_whisper = pytest.mark.skipif(
    not (MODELS / "faster-whisper-base" / "model.bin").is_file(), reason="Whisper not downloaded"
)


@pytest.fixture(scope="module")
def transcriber() -> Any:
    from assistant.audio.stt import Transcriber, vocabulary_hint
    from assistant.config import load_allowlist

    config = load_config(REPO / "config")
    return Transcriber(
        MODELS / "faster-whisper-base",
        config.speech_input,
        vocabulary_hint(load_allowlist(REPO / "config")),
    )


@pytest.mark.model
@needs_whisper
@pytest.mark.parametrize(
    ("clip", "expected"),
    [("open_notepad", "open notepad"), ("open_documents", "open my documents folder"),
     ("repeat", "repeat that"), ("slower", "speak slower"), ("stop", "stop"), ("yes", "yes"),
     ("delete_downloads", "delete my downloads"), ("go_gov", "gov.ng")],
)  # fmt: skip
def test_clips_transcribe(transcriber: Any, clip: str, expected: str) -> None:
    text, confidence = transcriber.transcribe(load_wav(clip).astype(np.float32) / 32768)
    assert expected in text.lower().rstrip(".")
    assert 0 < confidence <= 1


@pytest.mark.model
@needs_whisper
def test_spoken_round_trip_with_real_recogniser(
    assistant: Assistant, transcriber: Any, speaker: Any, platform: Any
) -> None:
    assistant.start_worker()
    mic = FakeMic()
    loop = VoiceLoop(assistant, mic, transcriber)
    loop.start()
    try:
        loop.push_to_talk("hotkey")
        mic.say(load_wav("open_documents"))
        wait_for(lambda: bool(speaker.spoken), timeout=30)
        assert speaker.spoken == ["Done. I have opened the Documents folder."]
    finally:
        loop.close()


@pytest.mark.model
@pytest.mark.skipif(
    not (MODELS / "wake" / "hey_jarvis_v0.1.onnx").is_file(), reason="wake test model absent"
)
def test_wake_model_fires_on_the_phrase_only() -> None:
    """Uses the non-commercial 'hey jarvis' test model. The shipped phrase has no model yet."""
    from assistant.audio.wake import WakeDetector

    def fired(samples: np.ndarray[Any, Any]) -> bool:
        detector = WakeDetector(MODELS / "wake" / "hey_jarvis_v0.1.onnx")
        return any(detector.heard(frame) for frame in frames_of(samples))

    assert fired(load_wav("hey_jarvis"))
    for other in ("open_notepad", "open_documents", "repeat", "stop", "delete_downloads"):
        assert not fired(load_wav(other)), other


class EchoMic(FakeMic):
    """Hears the assistant's own tone, as a laptop microphone does; clear() really clears."""

    def clear(self) -> None:
        with self.lock:
            self.pending.clear()

    def read(self, timeout: float = 0.2) -> np.ndarray[Any, Any] | None:
        time.sleep(FRAME / 16000)  # one frame of real time, so timeouts behave as on a real mic
        with self.lock:
            if self.pending:
                return self.pending.pop(0)
        return np.zeros(FRAME, dtype=np.int16)


class SpeechOnlyStt(FakeStt):
    """Returns the text only when real speech (not just a short beep) was captured."""

    def transcribe(self, audio: Any) -> tuple[str, float]:
        self.calls += 1
        loud = sum(
            1 for i in range(0, len(audio), FRAME) if abs(audio[i : i + FRAME]).mean() > 0.05
        )
        return (self.text, self.confidence) if loud >= 4 else ("", 0.0)


def test_own_tone_does_not_end_listening(assistant: Assistant, platform: Any) -> None:
    """D55: after the tone, a person who waits a moment before speaking is still heard."""
    assistant.start_worker()
    mic = EchoMic()
    stt = SpeechOnlyStt("open Documents")
    loop = VoiceLoop(assistant, mic, stt, cue=lambda: mic.say(tone(0.12)))
    loop.start()
    try:
        loop.push_to_talk()
        wait_for(lambda: assistant.state is State.LISTENING)
        time.sleep(1.6)  # longer than the 1.2 s silence that ends an utterance
        mic.say(tone(0.5))
        wait_for(lambda: len(platform.calls) == 1, timeout=5)
        assert stt.calls == 1
    finally:
        loop.close()


def test_late_echo_then_speech_is_still_heard(assistant: Assistant, platform: Any) -> None:
    """D57: the tone reaches the microphone after the queue was cleared (slow speakers), so a
    short sound is caught first. It has no words, so listening goes on and the request is heard
    instead of "I did not hear anything"."""
    assistant.start_worker()
    mic = EchoMic()
    stt = SpeechOnlyStt("open Documents")
    late = lambda: threading.Timer(0.5, lambda: mic.say(tone(0.24))).start()  # noqa: E731
    loop = VoiceLoop(assistant, mic, stt, cue=late)
    loop.start()
    try:
        loop.push_to_talk()
        wait_for(lambda: assistant.state is State.LISTENING)
        time.sleep(2.4)  # the echo, its 1.2 s of silence, then the person speaks
        mic.say(tone(0.6))
        wait_for(lambda: len(platform.calls) == 1, timeout=6)
        assert stt.calls == 2
        assert not any("did not hear" in said for said in assistant.speaker.spoken)
    finally:
        loop.close()
