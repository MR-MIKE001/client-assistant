"""The assistant engine: one request at a time, from text to a spoken reply.

Voice, hotkey and typed input all end up in ``submit``. Stop never waits in the queue.
"""

from __future__ import annotations

import contextlib
import logging
import queue
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from assistant.actions.reading import Reader
from assistant.actions.registry import ActionContext, Registry, build_registry
from assistant.brain import quick
from assistant.brain.quick import IntentSource
from assistant.brain.schemas import (
    UNKNOWN,
    Answer,
    CreateFile,
    CreateFolder,
    Intent,
    OpenApp,
    OpenFile,
    ReadFile,
    ReadPage,
    Simple,
    TypeText,
    WriteText,
)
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
from assistant.profile import Profile, save_profile
from assistant.safety.audit import AuditLog
from assistant.safety.confirm import Confirmer, ConfirmResult, classify_answer, normalise
from assistant.safety.policy import RATE_LIMITED, Decision, Outcome, Policy
from assistant.state import InvalidTransition, State, StateMachine, Stopped

log = logging.getLogger(__name__)

# Actions whose target must have been said in the request (D36); D52 adds the ones that write.
_OPEN_ACTIONS = frozenset(
    {
        "open_folder",
        "open_url",
        "open_app",
        "open_file",
        "create_folder",
        "create_file",
        "add_text",
        "read_file",
        "read_page",
        "describe_page",
        "type_text",
        "write_text",
    }
)
_WRITE_MAX = 2000  # D61: characters of written text typed at most
# Below this transcription confidence, an action is read back before it runs.
LOW_CONFIDENCE = 0.6
# Where a request heard through the microphone comes from: what started the listening.
VOICE_SOURCES = frozenset({"hotkey", "wake", "window", "tray", "follow_up", "voice"})
LATE_ANSWER_S = 30.0  # D60: "yes" this soon after a question timed out asks it again
# "[insert current date]", "{name}" and the like: template text a model filled in literally.
_PLACEHOLDER = re.compile(r"\[[^\]]*\]|\{[^}]*\}|<[^>]*>")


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
        profile_path: Path | None = None,
    ) -> None:
        self.store, self.messages, self.profile = store, messages, profile
        self.policy, self.platform, self.audit = policy, platform, audit
        self.intents = intents
        self.speaker: Speaker = speaker or SilentSpeaker()
        self.registry = registry or build_registry()
        self.machine = StateMachine()
        self.listens_for_name = False  # set by the voice loop
        self._off_by_voice = False  # D69: a spoken stop or pause, not a key or button
        self.confirmer = Confirmer(store.get().confirm.timeout_s, self.machine.stop_event)
        self._now = now
        self._last_reply = ""
        self._queue: queue.Queue[Request | None] = queue.Queue()
        self._worker: threading.Thread | None = None
        self._busy = threading.Lock()
        self._speak_lock = threading.Lock()
        self.speaking_text = ""
        self._late: tuple[str, str, float] | None = None  # D60: a question that timed out
        self._message_listeners: list[Callable[[str, str], None]] = []
        self._announcements: list[threading.Thread] = []
        self._profile_path = profile_path  # None: name changes are not saved (tests)
        self._profile_listeners: list[Callable[[Profile], None]] = []
        self.reader = Reader()  # D56: which part of a document comes next on "read more"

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
        key = f"state_{self.state.value.lower()}"
        if self.name_wakes:
            return self.messages.get(f"{key}_by_voice", assistant_name=self.profile.assistant_name)
        return self.messages.get(key)

    @property
    def name_wakes(self) -> bool:
        """D69: stopped or paused by voice, so the name is still listened for."""
        return (
            self._off_by_voice
            and self.state in (State.PAUSED, State.STOPPED)
            and self.listens_for_name
            and self.store.get().activation.wake_enabled
        )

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
            self.speaking_text = text  # D59: to tell the assistant's own echo from "stop"
            try:
                self.speaker.speak(text, speech.rate, speech.volume, speech.voice)
            except Exception:
                log.exception("speech output failed")
            finally:
                self.speaking_text = ""

    @property
    def is_idle(self) -> bool:
        """No request is waiting or being handled."""
        return self._queue.unfinished_tasks == 0 and not self._busy.locked()

    @property
    def is_speaking(self) -> bool:
        return self._speak_lock.locked()

    def interrupt(self, source: str) -> None:
        """D59: "stop" said while the assistant talks: be quiet now, but stay on (not the kill
        switch). A pending question stays pending, so a yes or no can still follow."""
        self.speaker.cancel()
        self.audit.write(event="interrupt", state=self.state.value, source=source, result="quiet")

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

    def stop(self, source: str, spoken: bool = False) -> None:
        """The kill switch. Safe to call from any thread, in any state.

        D69: after a ``spoken`` stop the name still brings the assistant back. The stop key and
        the buttons end all listening, also when it was already stopped by voice."""
        was, listening = self.state, self.name_wakes
        self._off_by_voice = spoken
        fresh = self.machine.stop()
        self.confirmer.answer(False)
        self.speaker.cancel()
        self.intents.cancel()
        self._drain()
        if listening and not spoken:
            self.machine.refresh()
        if fresh or (listening and not spoken):
            self.audit.write(event="stop", state=was.value, source=source, result="stopped")
            self._say_async(self._off_message("stopped"))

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

    def pause(self, source: str, spoken: bool = False) -> None:
        if self.state in (State.PAUSED, State.STOPPED):
            return
        self.speaker.cancel()
        self.confirmer.answer(False)
        self._off_by_voice = spoken
        self.machine.force_pause()
        self.audit.write(event="pause", state=State.PAUSED.value, source=source, result="paused")
        self._say_async(self._off_message("paused"))

    def _off_message(self, key: str) -> str:
        """ "Stopped. Say bot when you want me again." when the name still wakes it (D69)."""
        if self.name_wakes:
            return self.messages.get(
                f"{key}_by_voice",
                hotkey=self._hotkey_label(),
                assistant_name=self.profile.assistant_name,
            )
        return self.messages.get(key, hotkey=self._hotkey_label())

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
        self._off_by_voice = False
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
            self.stop(source, spoken=source in VOICE_SOURCES)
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
        late, self._late = self._late, None
        if late and time.monotonic() - late[2] <= LATE_ANSWER_S and classify_answer(text):
            # D60: "yes" just after the question timed out. Ask the same question again; the
            # request is never done on a late answer alone.
            self._show("you", text)
            self._queue.put(Request(late[0], late[1], None))
            return True
        if self.state in (State.PAUSED, State.STOPPED):
            self._show("you", text)
            if normalise(text) in quick.RESUME:
                self.resume(source)
            else:
                key = "still_paused" if self.state is State.PAUSED else "still_stopped"
                self._say_async(self._off_message(key))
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
        site = quick.site_request(text)  # D67: "google mail", "mail.com": no model needed
        if site is not None and self.policy.allowlist.websites.enabled:
            return site
        clock = quick.clock_question(text)
        if clock == "time":
            spoken = self._now().strftime("%I:%M %p").lstrip("0")
            return Answer(action="answer", text=self.messages.get("time_is", time=spoken))
        if clock == "date":
            now = self._now()
            spoken = f"{now:%A} {now.day} {now:%B %Y}"
            return Answer(action="answer", text=self.messages.get("date_is", date=spoken))
        try:
            intent = self.intents.parse(text)
        except Exception:
            log.exception("intent source failed")
            return UNKNOWN
        if isinstance(intent, Answer) and _PLACEHOLDER.search(intent.text):
            # A template such as "Today's date is [insert current date]" is never said aloud.
            log.info("model answer had a placeholder: %s", intent.text)
            return UNKNOWN
        if isinstance(intent, Simple) and intent.action == "status" and not quick.asks_status(text):
            log.info("model gave status for: %s", text)  # D64
            return Answer(action="answer", text=self.messages.get("not_answered"))
        return intent

    def _without_name(self, text: str) -> str:
        """D64: "Bot, read the playbook" (often heard as "But, ...") is the request without the
        name. The name alone is kept: it is answered as a greeting."""
        from assistant.audio.voice import is_request, name_heard

        heard, rest = name_heard(text, self.profile.assistant_name)
        return rest if heard and is_request(rest) else text

    def _notes(self, text: str, intent: Intent) -> list[str]:
        """Sentences added after a successful action, about what was not done as asked."""
        notes: list[str] = []
        if intent.action in ("open_folder", "open_url", "open_app") and quick.mentions_reserved(
            text
        ):
            notes.append(self.messages.get("note_rest_ignored"))
        if intent.action == "open_url" and "http://" in text.casefold():
            notes.append(self.messages.get("note_https"))
        if intent.action == "open_url" and self.policy.allowlist.websites.read_pages:
            notes.append(self.messages.get("url_opened_read_tip"))  # D62
        return notes

    def _handle(self, text: str, source: str, confidence: float | None, epoch: int) -> str:
        self.machine.to(State.THINKING, epoch)
        self._show("you", text)
        text = self._without_name(text)
        renamed = quick.name_change(text)
        if renamed is not None:
            return self._rename(text, source, renamed[0], renamed[1], epoch)
        key = quick.small_talk(text, self.profile.assistant_name)  # answered, not guessed
        if key is not None:
            profile = self.profile
            reply = self.messages.get(
                key, assistant_name=profile.assistant_name, client_name=profile.client_name
            )
            intent: Intent = Answer(action="answer", text=reply)
        else:
            intent = self._place_said(quick.keep_said_words(self._understand(text), text), text)
        self.machine.check_stop(epoch)

        if isinstance(intent, Simple) and intent.action == "stop":
            self.stop(source, spoken=source in VOICE_SOURCES)
            return self._off_message("stopped")
        if isinstance(intent, Simple) and intent.action == "pause":
            self.pause(source, spoken=source in VOICE_SOURCES)
            return self._off_message("paused")

        # D36/D43: an open action must name its target. A near miss ("calculater") is asked about;
        # a target nobody mentioned is dropped.
        guess: Intent | None = None
        if intent.action in _OPEN_ACTIONS and not quick.grounded(intent, text):
            if quick.resembles(intent, text):
                guess = intent
            else:
                log.info("model named a target the request did not: %s", intent.model_dump())
                intent = UNKNOWN
        decision = self.policy.evaluate(intent if guess is None else UNKNOWN)
        if (
            guess is None
            and isinstance(intent, OpenApp)
            and decision.message_key == "deny_app"
            and self.policy.allowlist.files.enabled
        ):
            # D65: "open the Zara playbook" is a document, not an app. The rules (used while the
            # model loads) take any "open X" as an app; the policy checks the document as usual.
            wanted = OpenFile(action="open_file", name=intent.name)
            document = self.policy.evaluate(wanted)
            if not document.denied:
                intent, decision = document.intent, document
            else:  # D66: "the Zara AI Internet" for "Interview": asked about, never just opened
                guess = self.policy.suggest(wanted)
        if (
            isinstance(intent, ReadFile)
            and decision.message_key == "file_missing"
            and isinstance(self.policy.current, str)
            and quick.means_open_page(intent.name, self.policy.current)
        ):
            # D70: "read the Wikipedia page", or "read the beach" for "the page"
            intent = ReadPage(action="read_page")
            decision = self.policy.evaluate(intent)
        if guess is None and decision.denied and decision.message_key in Policy.SUGGEST_FOR:
            guess = self.policy.suggest(intent)
        confirmation: str | None = None
        result, error = "", None
        asked = False

        if guess is not None:
            guessed = self.policy.evaluate(guess)
            if not guessed.denied:
                outcome = self._confirm(
                    self.messages.get(
                        "did_you_mean",
                        client_name=self.profile.client_name,
                        action=self._describe(guessed),
                    ),
                    epoch,
                )
                confirmation = outcome.value
                if outcome is ConfirmResult.YES:
                    intent, decision, asked = guess, guessed, True
                else:
                    timed_out = outcome is ConfirmResult.TIMEOUT
                    if timed_out:
                        self._late = (text, source, time.monotonic())
                    key = "confirm_timeout" if timed_out else "guess_declined"
                    reply, result = self.messages.get(key), "cancelled"
                    self._audit_decision(text, source, guess, guessed, confirmation, result, None)
                    if reply:
                        self._reply(reply, epoch)
                    return reply
            elif decision.intent == UNKNOWN and not decision.denied:
                decision = guessed  # report why the near miss cannot be opened

        if decision.denied:
            values = dict(decision.values)
            if decision.message_key == "deny_reserved":
                values["thing"] = self.messages.get(f"reserved_{intent.action}")
            reply, result = self.messages.get(decision.message_key, **values), "denied"
        else:
            confirmed = True
            prompt = "" if asked else self._confirm_prompt(decision, confidence)
            if isinstance(intent, WriteText):
                written = self._write_for(intent, epoch)
                if isinstance(written, str):
                    self._audit_decision(text, source, intent, decision, None, "denied", None)
                    self._reply(written, epoch)
                    return written
                decision, prompt = written
            if prompt:
                outcome = self._confirm(prompt, epoch)
                confirmation = outcome.value
                confirmed = outcome is ConfirmResult.YES
            if not confirmed:
                if confirmation == "timeout":
                    self._late = (text, source, time.monotonic())
                key = "confirm_timeout" if confirmation == "timeout" else "confirm_cancelled"
                reply, result = self.messages.get(key), "cancelled"
            else:
                try:
                    self.machine.to(State.ACTING, epoch)
                    if intent.action in ("read_page", "describe_page") and isinstance(
                        decision.target, str
                    ):
                        self._say_while_fetching(decision.display_name)
                    reply = self.registry.run(decision, self._context(epoch), confirmed=confirmed)
                    result = "ok"
                    self._remember_place(decision)
                    reply = " ".join([reply, *self._notes(text, intent)]).strip()
                except (Stopped, InvalidTransition):
                    result, error = "cancelled", "stopped before the action ran"
                    reply = ""
                except Exception as exc:
                    log.exception("handler failed")
                    reply = self.messages.get("handler_error")
                    result, error = "error", f"{type(exc).__name__}: {exc}"

        self._audit_decision(text, source, intent, decision, confirmation, result, error)
        if reply:
            self._reply(reply, epoch)
        return reply

    # ---- D61: the open folder, and writing for the person ----------------------------------

    def _say_while_fetching(self, name: str) -> None:
        """D62: a page can take seconds to arrive; say so while it downloads. Returns once the
        words have started, so the answer is always spoken after them."""
        waiting = self.messages.get("page_fetching", name=name)
        thread = threading.Thread(
            target=self.say, args=(waiting,), kwargs={"remember": False}, daemon=True
        )
        thread.start()
        deadline = time.monotonic() + 2.0
        while self.speaking_text != waiting and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)

    def _place_said(self, intent: Intent, text: str) -> Intent:
        """A new folder or file goes where the person said. A root the model filled in by itself
        ("Documents") is dropped, so it goes to the folder opened last, as "here" means."""
        if not isinstance(intent, CreateFolder | CreateFile) or not intent.root:
            return intent
        if quick.says_here(text) or intent.root.casefold() not in text.casefold():
            return intent.model_copy(update={"root": ""})
        return intent

    def _remember_place(self, decision: Decision) -> None:
        """After a folder (or a file in one) is opened or made, "here" means that folder. After a
        site or document is opened, "read it" means that one (D62)."""
        from pathlib import Path

        target = decision.target
        action = decision.intent.action
        if action in ("open_url", "read_page", "describe_page", "open_file", "create_file"):
            if isinstance(target, str | Path):
                self.policy.current = target  # D62: what "read it" and "the page" mean
        elif action == "read_file" and isinstance(target, Path):
            self.policy.current = target
        if not isinstance(target, Path):
            return
        if action in ("open_folder", "create_folder"):
            self.policy.here = target
        elif action in ("open_file", "create_file"):
            self.policy.here = target.parent

    def _write_for(self, intent: WriteText, epoch: int) -> str | tuple[Decision, str]:
        """Write the text asked for, then return (what to type, the question to ask first), or a
        reply when there is nothing to type into or the text could not be written."""
        from assistant.actions.editor import find_editor, window_name

        window = find_editor(self._context(epoch))
        if window is None:
            return self.messages.get("no_editor")
        self.say(self.messages.get("writing_now"), remember=False)
        self.machine.check_stop(epoch)
        write = getattr(self.intents, "write", None)
        written = write(intent.topic) if write is not None else None
        self.machine.check_stop(epoch)
        text = _clean_written(written or "")
        if not text:
            return self.messages.get("write_failed")
        typed = TypeText(action="type_text", text=text)
        lines = [line for line in text.splitlines() if line.strip()]
        count = f"{len(lines)} lines" if len(lines) > 1 else f"{len(text.split())} words"
        start = " ".join(" ".join(lines[:3]).split()[:14])
        prompt = self.messages.get(
            "confirm_write",
            client_name=self.profile.client_name,
            lines=count,
            start=start,
            window=window_name(window),
        )
        return Decision(Outcome.CONFIRM, typed, 6, "confirm_write"), prompt

    def _audit_decision(
        self,
        text: str,
        source: str,
        intent: Intent,
        decision: Decision,
        confirmation: str | None,
        result: str,
        error: str | None,
    ) -> None:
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

    # ---- names (D44) -------------------------------------------------------------------------

    def on_profile(self, listener: Callable[[Profile], None]) -> None:
        """Called with the new profile after the client's or the assistant's name changes."""
        self._profile_listeners.append(listener)

    def set_names(self, client_name: str | None = None, assistant_name: str | None = None) -> None:
        """Change the names, save them to the user's profile file, and tell listeners."""
        data = self.profile.model_dump()
        if client_name:
            data["client_name"] = client_name.strip()
        if assistant_name:
            data["assistant_name"] = assistant_name.strip()
        profile = Profile.model_validate(data)
        if profile == self.profile:
            return
        self.profile = profile
        if self._profile_path is not None:
            save_profile(profile, self._profile_path)
        for listener in list(self._profile_listeners):
            listener(profile)

    def name_tip(self, name: str) -> str:
        """D54: a short, one-sound name ("bot") is easily misheard; say so, with a better kind."""
        sounds = re.findall(r"[aeiouy]+", name.casefold())
        if len(name.replace(" ", "")) <= 4 or len(sounds) < 2:
            return " " + self.messages.get("name_tip")
        return ""

    def _rename(self, text: str, source: str, who: str, name: str, epoch: int) -> str:
        if who == "client":
            self.set_names(client_name=name)
            reply = self.messages.get("renamed_client", name=name)
        else:
            self.set_names(assistant_name=name)
            reply = self.messages.get("renamed_assistant", name=name) + self.name_tip(name)
        self.audit.write(
            event="profile",
            state=self.state.value,
            source=source,
            transcript=text,
            result="ok",
            changed="client_name" if who == "client" else "assistant_name",
        )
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
            catalog=self.policy.catalog,
            reader=self.reader,
        )

    # ---- confirmation ------------------------------------------------------------------------

    def _describe(self, decision: Decision) -> str:
        action = decision.intent.action
        key = f"describe_{action}" if f"describe_{action}" in self.messages else "describe_other"
        if getattr(decision.intent, "text", "") and f"{key}_text" in self.messages:
            key = f"{key}_text"  # the words to be written are always read back (D52)
        return self.messages.get(
            key,
            name=decision.display_name or action.replace("_", " "),
            text=getattr(decision.intent, "text", ""),
        )

    def _confirm_prompt(self, decision: Decision, confidence: float | None) -> str:
        """The question to ask before acting, or an empty string when none is needed."""
        action = decision.intent.action
        described = self._describe(decision)
        name = self.profile.client_name
        if decision.outcome is Outcome.CONFIRM:
            own = f"consequence_{action}"
            consequence = self.messages.get(own if own in self.messages else "consequence_default")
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


def _clean_written(text: str) -> str:
    """Model text made safe to type: no control characters, no markdown marks, no blank runs."""
    lines: list[str] = []
    for raw in text.replace("\r", "").split("\n"):
        line = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", raw)
        line = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s+", "", line)  # bullets and numbers
        line = line.replace("**", "").replace("__", "").strip()
        if line or (lines and lines[-1]):
            lines.append(line)
    # "Here are the 36 states in Nigeria:" is the model talking, not the text asked for.
    while lines and re.match(r"^(?:here|sure|certainly|below|okay|ok)\b.*:$", lines[0], re.I):
        lines.pop(0)
    items = [i.strip().casefold() for i in re.split(r"[,\n]", "\n".join(lines)) if i.strip()]
    if len(items) >= 6 and max(items.count(i) for i in set(items)) > max(3, len(items) * 0.3):
        return ""  # it got stuck repeating itself ("Bida, Bida, Bida, ..."): nothing to type
    cleaned = "\n".join(lines).strip()
    if len(cleaned) > _WRITE_MAX:
        cleaned = cleaned[:_WRITE_MAX].rsplit("\n", 1)[0]
    return cleaned
