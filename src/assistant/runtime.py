"""Builds the whole assistant from configuration and starts its parts.

Each part that can be missing (model, microphone, speech, wake phrase, hotkey) degrades to a spoken
notice. Typed input always works.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from assistant.app import Assistant, ConfigStore, Speaker
from assistant.app_catalog import AppCatalog, app_names_for_hint
from assistant.audio.hotkey import HotkeyError, Hotkeys
from assistant.brain.quick import IntentSource, RuleIntentSource
from assistant.brain.schemas import UNKNOWN, Answer, Intent
from assistant.config import (
    Allowlist,
    Messages,
    config_dir,
    data_dir,
    load_allowlist,
    models_dir,
    resolve_model_path,
)
from assistant.platform_adapter import Platform, get_platform
from assistant.profile import load_profile, user_profile_path
from assistant.safety.audit import AuditLog
from assistant.safety.policy import Policy

log = logging.getLogger(__name__)


class LoadingIntentSource:
    """Uses the simple rules until the language model has loaded in the background."""

    def __init__(self, fallback: IntentSource, loading_reply: str = "") -> None:
        self.fallback = fallback
        self.model: IntentSource | None = None
        self.ready = threading.Event()
        # Said when the rules cannot help and the model is still loading, instead of
        # "I did not understand", so the person knows to try again in a moment.
        self.loading_reply = loading_reply

    def parse(self, text: str) -> Intent:
        # Plain commands such as "open notepad" skip the model: on a 2-core laptop the model adds
        # about 3.5 s. Anything less clear-cut goes to the model.
        if self.model is not None and isinstance(self.fallback, RuleIntentSource):
            exact = self.fallback.parse_exact(text)
            if exact is not None:
                return exact
        if self.model is None:
            intent = self.fallback.parse(text)
            if intent == UNKNOWN and self.loading_reply and not self.ready.is_set():
                return Answer(action="answer", text=self.loading_reply)
            return intent
        # The engine checks that the target was named (quick.grounded), so a near miss can still
        # be asked about.
        return self.model.parse(text)

    def cancel(self) -> None:
        if self.model:
            self.model.cancel()

    def write(self, topic: str) -> str | None:
        """D61: text written by the model, or None while it is loading or if it cannot."""
        write = getattr(self.model, "write", None)
        return write(topic) if write is not None else None


def play_tone() -> None:
    """A short rising tone that means 'speak now'."""
    import numpy as np
    import sounddevice as sd

    rate = 22050
    t = np.linspace(0, 0.12, int(rate * 0.12), endpoint=False)
    tone = 0.25 * np.sin(2 * np.pi * (660 + 1500 * t) * t) * np.hanning(len(t))
    sd.play(tone.astype(np.float32), rate)


@dataclass
class Runtime:
    assistant: Assistant
    allowlist: Allowlist
    platform: Platform
    models: Path
    hotkeys: Hotkeys = field(default_factory=Hotkeys)
    voice: object | None = None
    intents: LoadingIntentSource | None = None
    notices: list[str] = field(default_factory=list)
    worker: Any = None
    speaker_factory: Any = None
    catalog: AppCatalog | None = None

    def start(self, *, with_audio: bool = True) -> None:
        from assistant.models import missing

        assistant = self.assistant
        assistant.start_worker()
        if with_audio:
            self._start_hotkeys()
        assistant.greet()
        if missing(self.models):
            assistant.announce(assistant.messages.get("first_run_download"))
            threading.Thread(
                target=self._download_then_start, args=(with_audio,), daemon=True
            ).start()
            return
        self._start_models(with_audio)

    def _start_models(self, with_audio: bool) -> None:
        if with_audio:
            self._start_voice()
        for notice in self.notices:
            self.assistant.announce(notice)
        threading.Thread(target=self._load_model, name="model-loader", daemon=True).start()

    def _download_then_start(self, with_audio: bool) -> None:
        from assistant.models import fetch_all

        try:
            fetch_all(self.models)
        except Exception as exc:
            log.exception("model download failed")
            self.assistant.audit.write(event="model_download", result="failed", error=str(exc))
            self.assistant.announce(self.assistant.messages.get("download_failed"))
            return
        self.assistant.audit.write(event="model_download", result="ok")
        self.assistant.announce(self.assistant.messages.get("download_done"))
        if self.speaker_factory is not None:
            self.assistant.speaker = self.speaker_factory()
        self._start_models(with_audio)

    def _load_model(self) -> None:
        """Start the model worker process and wait for it to load and warm up."""
        from assistant.brain.worker import WorkerIntentSource, worker_command

        config = self.assistant.store.get()
        assert self.intents is not None
        try:
            source = WorkerIntentSource(
                self.platform,
                worker_command(),
                config.llm.timeout_s,
                on_timeout=lambda text: self.assistant.audit.write(
                    event="llm_timeout", transcript=text, error="language model timed out"
                ),
            )
            source.ready.wait()
            if source.failed:
                raise RuntimeError(source.failed)
            self.intents.model = source
            self.worker = source
        except Exception as exc:
            log.warning("language model unavailable: %s", exc)
            self.assistant.audit.write(event="model_missing", error=str(exc))
            self.assistant.announce(self.assistant.messages.get("model_missing"))
        finally:
            self.intents.ready.set()

    def _start_voice(self) -> None:
        from assistant.audio.input import Microphone
        from assistant.audio.stt import SpeechModelMissing, Transcriber, vocabulary_hint
        from assistant.audio.voice import VoiceLoop
        from assistant.audio.wake import WakeDetector, WakeUnavailable

        config = self.assistant.store.get()
        messages = self.assistant.messages
        try:
            stt = Transcriber(
                self.models / f"faster-whisper-{config.speech_input.model}",
                config.speech_input,
                vocabulary_hint(self.allowlist),
                extra=self._recogniser_words,
            )
        except SpeechModelMissing:
            self.notices.append(messages.get("speech_input_missing"))
            return
        wake = None
        name_wake = False
        try:
            wake = WakeDetector(resolve_model_path(config.activation.wake_model))
        except WakeUnavailable as exc:
            # D45: no licensed wake model, so listen for the assistant's name instead.
            name_wake = config.activation.wake_by_name
            log.info("wake model off (%s); listening for the name: %s", exc, name_wake)
            if config.activation.wake_enabled and not name_wake:
                hotkey = config.activation.hotkey.replace("+", " ")
                self.notices.append(messages.get("wake_missing", hotkey=hotkey))
        cue = play_tone if config.activation.listening_tone else None
        voice = VoiceLoop(self.assistant, Microphone(), stt, wake, cue, name_wake=name_wake)
        voice.start()
        self.voice = voice

    def _recogniser_words(self) -> str:
        """The assistant's name and installed app names, so Whisper expects them ("Chrome")."""
        name = self.assistant.profile.assistant_name
        # The name twice and first: a long list of apps otherwise drowns it ("Bisi" -> "Bessie").
        words = [f"{name}. {name},"]
        if self.catalog is not None and self.catalog.ready.is_set():
            words.append(", ".join(app_names_for_hint(self.catalog.apps, limit=15)) + ".")
        return " ".join(words)

    def push_to_talk(self, source: str) -> None:
        from assistant.audio.voice import VoiceLoop

        if isinstance(self.voice, VoiceLoop):
            self.voice.push_to_talk(source)
        else:
            self.assistant.announce(self.assistant.messages.get("speech_input_missing"))

    def _start_hotkeys(self) -> None:
        activation = self.assistant.store.get().activation
        try:
            # The stop hotkey is registered even when the talk hotkey is turned off.
            self.hotkeys.add(activation.stop_hotkey, lambda: self.assistant.stop("hotkey"))
            if activation.hotkey_enabled:
                self.hotkeys.add(activation.hotkey, lambda: self.push_to_talk("hotkey"))
        except HotkeyError as exc:
            log.error("hotkey setup failed: %s", exc)
            self.notices.append(self.assistant.messages.get("hotkey_missing"))

    def close(self) -> None:
        from assistant.audio.voice import VoiceLoop

        self.hotkeys.remove_all()
        if isinstance(self.voice, VoiceLoop):
            self.voice.close()
        self.assistant.shutdown()
        if self.worker is not None:
            self.worker.close()
        close = getattr(self.assistant.speaker, "close", None)
        if close:
            close()


def build_runtime(
    *, directory: Path | None = None, speaker: Speaker | None = None, with_speech: bool = True
) -> Runtime:
    directory = directory or config_dir()
    profile = load_profile()
    store = ConfigStore(directory, data_dir() / "settings.yaml", profile)
    config = store.get()
    logging.basicConfig(level=config.app.log_level)
    allowlist = load_allowlist(directory)
    platform = get_platform()
    catalog = AppCatalog(allowlist.installed_apps)
    catalog.load_in_background(platform.list_apps)
    messages = Messages.load(config.app.language, directory)
    models = models_dir()
    notices: list[str] = []
    speaker_factory = None
    if speaker is None and with_speech:
        from assistant.audio.tts import PiperSpeaker, SpeechUnavailable, helper_command

        def speaker_factory() -> Speaker | None:
            try:
                return PiperSpeaker(platform, helper_command(models / "piper"))
            except SpeechUnavailable as exc:
                log.error("speech output unavailable: %s", exc)
                return None

        speaker = speaker_factory()
    intents = LoadingIntentSource(
        RuleIntentSource(allowlist, catalog), messages.get("still_loading")
    )
    assistant = Assistant(
        store=store,
        messages=messages,
        profile=profile,
        profile_path=user_profile_path(),
        policy=Policy(allowlist, config.confirm.require_for, catalog=catalog),
        platform=platform,
        audit=AuditLog(config.audit.path, config.audit.keep_days),
        intents=intents,
        speaker=speaker,
    )
    runtime = Runtime(
        assistant, allowlist, platform, models, intents=intents, notices=notices, catalog=catalog
    )
    runtime.speaker_factory = speaker_factory
    return runtime
