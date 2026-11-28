"""The assistant engine: one request at a time, from text to a spoken reply.

Voice, hotkey and typed input all end up in ``submit``. Stop never waits in the queue.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from assistant.actions.registry import ActionContext, Registry, build_registry
from assistant.brain import quick
from assistant.brain.quick import IntentSource
from assistant.brain.schemas import UNKNOWN, Answer, Intent, Simple
from assistant.config import (
    RATE_MAX,
    RATE_MIN,
    RATE_STEP,
    VOLUME_MAX,
    VOLUME_MIN,
    VOLUME_STEP,
    Config,
    Messages,
    load_config,
    read_yaml,
    save_user_setting,
)
from assistant.platform_adapter import Platform
from assistant.profile import Profile
from assistant.safety.audit import AuditLog
from assistant.safety.confirm import Confirmer, ConfirmResult, classify_answer, normalise
from assistant.safety.policy import RATE_LIMITED, Decision, Outcome, Policy
from assistant.state import InvalidTransition, State, StateMachine, Stopped

log = logging.getLogger(__name__)

# Below this transcription confidence, an action is read back before it runs.
LOW_CONFIDENCE = 0.6


class Speaker(Protocol):
    def speak(self, text: str, rate: float, volume: float, voice: str) -> None:
        """Speak and block until finished or cancelled."""

    def cancel(self) -> None: ...


class SilentSpeaker:
    def speak(self, text: str, rate: float, volume: float, voice: str) -> None:
        return None

    def cancel(self) -> None:
        return None


class ConfigStore:
    """The current configuration. Re-read when a file changes, so no restart is needed."""

    def __init__(self, directory: Path, user_settings: Path, profile: Profile) -> None:
        self._dir, self._user, self._profile = directory, user_settings, profile
        self._lock = threading.Lock()
        self._stamp: tuple[int, int] = (-1, -1)
        self._config = self._load()

    def _current_stamp(self) -> tuple[int, int]:
        def mtime(path: Path) -> int:
            try:
                return path.stat().st_mtime_ns
            except OSError:
                return 0

        return mtime(self._dir / "default.yaml"), mtime(self._user)

    def _load(self) -> Config:
        self._stamp = self._current_stamp()
        config = load_config(self._dir, self._user)
        if not self._user_has_rate():
            speech = config.speech_output.model_copy(
                update={"rate": self._profile.preferred_speech_rate}
            )
            config = config.model_copy(update={"speech_output": speech})
        return config

    def _user_has_rate(self) -> bool:
        try:
            section = read_yaml(self._user).get("speech_output") if self._user.is_file() else None
        except Exception:
            return False
        return isinstance(section, dict) and "rate" in section

    def get(self) -> Config:
        with self._lock:
            if self._current_stamp() != self._stamp:
                try:
                    self._config = self._load()
                except Exception:
                    log.exception("configuration reload failed; keeping the previous values")
            return self._config

    def save(self, section: str, key: str, value: object) -> None:
        with self._lock:
            save_user_setting(self._user, section, key, value)
            self._config = self._load()


@dataclass(frozen=True)
class Request:
    text: str
    source: str  # "wake", "hotkey" or "typed"
    confidence: float | None = None


class Assistant:
    def __init__(
        self,
        *,
        store: ConfigStore,
        messages: Messages,
        profile: Profile,
        policy: Policy,
        platform: Platform,
        audit: AuditLog,
        intents: IntentSource,
        speaker: Speaker | None = None,
        registry: Registry | None = None,
        now: Callable[[], datetime] = datetime.now,
    ) -> None:
        self.store, self.messages, self.profile = store, messages, profile
        self.policy, self.platform, self.audit = policy, platform, audit
        self.intents = intents
        self.speaker: Speaker = speaker or SilentSpeaker()
        self.registry = registry or build_registry()
        self.machine = StateMachine()
        self.confirmer = Confirmer(store.get().confirm.timeout_s, self.machine.stop_event)
        self._now = now
        self._last_reply = ""
        self._queue: queue.Queue[Request | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._busy = threading.Lock()
        self._speak_lock = threading.Lock()
        self._message_listeners: list[Callable[[str, str], None]] = []
        self._announcements: list[threading.Thread] = []

    # ---- observers -------------------------------------------------------------------------

    def on_message(self, listener: Callable[[str, str], None]) -> None:
        """Called with (role, text); role is 'you' or 'assistant'."""
        self._message_listeners.append(listener)

    def _show(self, role: str, text: str) -> None:
        for listener in list(self._message_listeners):
            listener(role, text)

    @property
    def state(self) -> State:
        return self.machine.state

    def state_label(self) -> str:
        return self.messages.get(f"state_{self.state.value.lower()}")

    def _hotkey_label(self) -> str:
        return self.store.get().activation.hotkey.replace("+", " ")

    # ---- speaking --------------------------------------------------------------------------

    def say(self, text: str, *, remember: bool = True) -> None:
        """Show and speak one message. Every result and every error passes through here (E2)."""
        if remember:
            self._last_reply = text
        self._show("assistant", text)
        speech = self.store.get().speech_output
        with self._speak_lock:
            try:
                self.speaker.speak(text, speech.rate, speech.volume, speech.voice)
            except Exception:
                log.exception("speech output failed")

    @property
    def is_speaking(self) -> bool:
        return self._speak_lock.locked()

    def announce(self, text: str) -> None:
        """Speak a notice from any thread without changing state."""
        self._say_async(text)

    def _say_async(self, text: str) -> None:
        thread = threading.Thread(target=self.say, args=(text,), daemon=True)
        self._announcements = [t for t in self._announcements if t.is_alive()] + [thread]
        thread.start()

    def greet(self) -> None:
        self.say(self.profile.greeting_text())

    def adjust_speech(self, change: str) -> str:
        speech = self.store.get().speech_output
        if change in ("slower", "faster"):
            key, old, step, low, high = "rate", speech.rate, RATE_STEP, RATE_MIN, RATE_MAX
            names = {
                "slower": ("rate_slower", "rate_slowest"),
                "faster": ("rate_faster", "rate_fastest"),
            }
            up = change == "faster"
        else:
            key, old, step, low, high = "volume", speech.volume, VOLUME_STEP, VOLUME_MIN, VOLUME_MAX
            names = {
                "louder": ("volume_up", "volume_highest"),
                "quieter": ("volume_down", "volume_lowest"),
            }
            up = change == "louder"
        new = round(min(high, max(low, old + (step if up else -step))), 2)
        if new == old:
            return self.messages.get(names[change][1])
        self.store.save("speech_output", key, new)
        return self.messages.get(names[change][0])

    # ---- control: stop, pause, start ---------------------------------------------------------

    def stop(self, source: str) -> None:
        """The kill switch. Safe to call from any thread, in any state."""
        was = self.state
        fresh = self.machine.stop()
        self.confirmer.answer(False)
        self.speaker.cancel()
        self.intents.cancel()
        self._drain()
        if fresh:
            self.audit.write(event="stop", state=was.value, source=source, result="stopped")
            self._say_async(self.messages.get("stopped", hotkey=self._hotkey_label()))

    def _drain(self) -> None:
        try:
            while True:
                item = self._queue.get_nowait()
                self._queue.task_done()
                if item is None:
                    self._queue.put(None)
                    return
        except queue.Empty:
            return

    def pause(self, source: str) -> None:
        if self.state in (State.PAUSED, State.STOPPED):
            return
        self.speaker.cancel()
        self.confirmer.answer(False)
        self.machine.force_pause()
        self.audit.write(event="pause", state=State.PAUSED.value, source=source, result="paused")
        self._say_async(self.messages.get("paused", hotkey=self._hotkey_label()))

    def resume(self, source: str) -> None:
        """Leave PAUSED or STOPPED."""
        was = self.state
        if was is State.STOPPED:
            self.machine.start_again()
            key = "started"
        elif was is State.PAUSED:
            self.machine.to(State.IDLE)
            key = "resumed"
        else:
            return
        self.audit.write(event="resume", state=was.value, source=source, result=key)
        self._say_async(self.messages.get(key))

    # ---- input -----------------------------------------------------------------------------

    def submit(self, text: str, source: str, confidence: float | None = None) -> None:
        """Accept a request from any thread without blocking."""
        text = text.strip()
        if not text:
            return
        if not self._preempt(text, source):
            self._queue.put(Request(text, source, confidence))

    def _preempt(self, text: str, source: str) -> bool:
        """Deal with anything that must not wait in the queue. True when dealt with."""
        if quick.is_stop(text):
            self._show("you", text)
            self.stop(source)
            return True
        if self.confirmer.pending:
            self._show("you", text)
            answer = classify_answer(text)
            if answer is not None:
                self.confirmer.answer(answer)
                self.speaker.cancel()
            else:
                self.audit.write(
                    state=self.state.value,
                    source=source,
                    transcript=text,
                    policy={"outcome": "deny", "reason": "confirm_pending"},
                    result="refused",
                )
                self._say_async(self.messages.get("confirm_pending"))
            return True
        if self.state in (State.PAUSED, State.STOPPED):
            self._show("you", text)
            if normalise(text) in quick.RESUME:
                self.resume(source)
            else:
                key = "still_paused" if self.state is State.PAUSED else "still_stopped"
                self._say_async(self.messages.get(key, hotkey=self._hotkey_label()))
            return True
        return False

    def start_worker(self) -> None:
        self._worker = threading.Thread(target=self._work, name="assistant-worker", daemon=True)
        self._worker.start()

    def shutdown(self) -> None:
        self.machine.stop()
        self.speaker.cancel()
        self.intents.cancel()
        self._queue.put(None)
        if self._worker:
            self._worker.join(timeout=2)
        self.audit.write(event="session_end", state=State.STOPPED.value)

    def _work(self) -> None:
        while (request := self._queue.get()) is not None:
            try:
                self.handle(request.text, request.source, request.confidence)
            finally:
                self._queue.task_done()

    def wait_idle(self) -> None:
        """Block until every queued request and announcement has finished."""
        self._queue.join()
        for thread in list(self._announcements):
            thread.join()

    # ---- the request path --------------------------------------------------------------------

    def handle(self, text: str, source: str = "typed", confidence: float | None = None) -> str:
        """Run one request to completion and return the reply. Never raises."""
        with self._busy:
            epoch = self.machine.epoch
            try:
                return self._handle(text, source, confidence, epoch)
            except Stopped:
                return ""
            except InvalidTransition:
                # Pause arrived in the middle of the request; the request is dropped.
                return ""
            except Exception as exc:
                log.exception("request failed")
                return self._fail(text, source, exc, epoch)

    def _fail(self, text: str, source: str, exc: Exception, epoch: int) -> str:
        reply = self.messages.get("handler_error")
        self.audit.write(
            state=self.state.value,
            source=source,
            transcript=text,
            result="error",
            error=f"{type(exc).__name__}: {exc}",
        )
        with contextlib.suppress(Stopped, InvalidTransition):
            self._reply(reply, epoch)
        return reply

    def _reply(self, text: str, epoch: int, *, remember: bool = True) -> None:
        self.machine.to(State.SPEAKING, epoch)
        self.say(text, remember=remember)
        if self.state is State.SPEAKING:
            self.machine.to(State.IDLE, epoch)

    def _understand(self, text: str) -> Intent:
        control = quick.control_intent(text)
        if control is not None:
            return control
        clock = quick.clock_question(text)
        if clock == "time":
            spoken = self._now().strftime("%I:%M %p").lstrip("0")
            return Answer(action="answer", text=self.messages.get("time_is", time=spoken))
        if clock == "date":
            now = self._now()
            spoken = f"{now:%A} {now.day} {now:%B %Y}"
            return Answer(action="answer", text=self.messages.get("date_is", date=spoken))
        try:
            return self.intents.parse(text)
        except Exception:
            log.exception("intent source failed")
            return UNKNOWN

    def _handle(self, text: str, source: str, confidence: float | None, epoch: int) -> str:
        self.machine.to(State.THINKING, epoch)
        self._show("you", text)
        intent = self._understand(text)
        self.machine.check_stop(epoch)

        if isinstance(intent, Simple) and intent.action == "stop":
            self.stop(source)
            return self.messages.get("stopped", hotkey=self._hotkey_label())
        if isinstance(intent, Simple) and intent.action == "pause":
            self.pause(source)
            return self.messages.get("paused", hotkey=self._hotkey_label())

        decision = self.policy.evaluate(intent)
        confirmation: str | None = None
        result, error = "", None

        if decision.denied:
            reply, result = self.messages.get(decision.message_key, **decision.values), "denied"
        else:
            confirmed = True
            prompt = self._confirm_prompt(decision, confidence)
            if prompt:
                outcome = self._confirm(prompt, epoch)
                confirmation = outcome.value
                confirmed = outcome is ConfirmResult.YES
            if not confirmed:
                key = "confirm_timeout" if confirmation == "timeout" else "confirm_cancelled"
                reply, result = self.messages.get(key), "cancelled"
            else:
                try:
                    self.machine.to(State.ACTING, epoch)
                    reply = self.registry.run(decision, self._context(epoch), confirmed=confirmed)
                    result = "ok"
                except (Stopped, InvalidTransition):
                    result, error = "cancelled", "stopped before the action ran"
                    reply = ""
                except Exception as exc:
                    log.exception("handler failed")
                    reply = self.messages.get("handler_error")
                    result, error = "error", f"{type(exc).__name__}: {exc}"

        self.audit.write(
            state=self.state.value,
            source=source,
            transcript=text,
            intent=intent.model_dump(),
            policy={
                "outcome": decision.outcome.value,
                "step": decision.step,
                "reason": decision.message_key,
            },
            confirmation=confirmation,
            result=result,
            error=error,
        )
        if reply:
            self._reply(reply, epoch)
        return reply

    def _context(self, epoch: int) -> ActionContext:
        return ActionContext(
            platform=self.platform,
            messages=self.messages,
            allowlist=self.policy.allowlist,
            profile=self.profile,
            check_stop=lambda: self.machine.check_stop(epoch),
            last_reply=lambda: self._last_reply,
            adjust_speech=self.adjust_speech,
        )

    # ---- confirmation ------------------------------------------------------------------------

    def _confirm_prompt(self, decision: Decision, confidence: float | None) -> str:
        """The question to ask before acting, or an empty string when none is needed."""
        action = decision.intent.action
        key = f"describe_{action}" if f"describe_{action}" in self.messages else "describe_other"
        described = self.messages.get(key, name=decision.display_name or action.replace("_", " "))
        name = self.profile.client_name
        if decision.outcome is Outcome.CONFIRM:
            consequence = self.messages.get("consequence_default")
            return self.messages.get(
                "confirm_prompt", client_name=name, action=described, consequence=consequence
            )
        if confidence is not None and confidence < LOW_CONFIDENCE and action in RATE_LIMITED:
            return self.messages.get("confirm_heard", client_name=name, action=described)
        return ""

    def _confirm(self, prompt: str, epoch: int) -> ConfirmResult:
        try:
            self.machine.to(State.CONFIRMING, epoch)
        except (Stopped, InvalidTransition):
            return ConfirmResult.STOPPED
        self.confirmer.begin()
        self.say(prompt)
        return self.confirmer.wait()
