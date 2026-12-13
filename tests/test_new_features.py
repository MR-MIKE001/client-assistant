"""Installed apps (D42), "did you mean" (D43), names (D44), wake by name (D45), follow-up (D46)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from assistant.app import Assistant
from assistant.app_catalog import AppCatalog, InstalledApp
from assistant.audio.input import FRAME
from assistant.audio.voice import VoiceLoop, name_heard
from assistant.brain.quick import RuleIntentSource, name_change, small_talk
from assistant.brain.schemas import OpenApp, OpenFolder, OpenUrl
from assistant.config import Allowlist, InstalledApps, load_allowlist
from assistant.platform_adapter import valid_app_id
from assistant.profile import Profile, load_profile
from assistant.safety.policy import Outcome, Policy
from assistant.state import State
from conftest import INSTALLED

REPO = Path(__file__).resolve().parents[1]
BLOCKED = load_allowlist(REPO / "config").installed_apps.blocked


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.005)


def make_catalog(enabled: bool = True) -> AppCatalog:
    catalog = AppCatalog(InstalledApps(enabled=enabled, blocked=BLOCKED))
    catalog.load(INSTALLED)
    return catalog


@pytest.fixture
def catalog() -> AppCatalog:
    return make_catalog()


@pytest.fixture
def apps_assistant(make_assistant: Any, allowlist: Allowlist, catalog: AppCatalog) -> Assistant:
    assistant: Assistant = make_assistant(
        policy=Policy(allowlist, catalog=catalog),
        intents=RuleIntentSource(allowlist, catalog),
        confirm_timeout=5,
    )
    assistant.start_worker()
    return assistant


# ---- D42: the catalog --------------------------------------------------------------------------


def test_documents_links_and_folders_are_not_apps(catalog: AppCatalog) -> None:
    names = {app.name for app in catalog.apps}
    assert {"Google Chrome", "WhatsApp", "Paint", "VLC media player"} <= names
    assert not names & {"Python Manuals", "OpenVPN Web Site", "OpenVPN Config", "Release Notes"}
    assert [app.name for app in catalog.apps].count("Microsoft Edge") == 1


@pytest.mark.parametrize(
    "name",
    ["Command Prompt", "Windows PowerShell", "Registry Editor", "Uninstall Zoom Workplace",
     "Quick Assist"],
)  # fmt: skip
def test_dangerous_tools_are_blocked(catalog: AppCatalog, name: str) -> None:
    assert name not in {app.name for app in catalog.apps}
    assert catalog.find(name) is None
    assert catalog.find_blocked(name) is not None


@pytest.mark.parametrize(
    ("said", "expected"),
    [("chrome", "Google Chrome"), ("google chrome", "Google Chrome"), ("edge", "Microsoft Edge"),
     ("the whatsapp app", "WhatsApp"), ("media player", "Media Player"),
     ("vlc", "VLC media player"), ("paint", "Paint")],
)  # fmt: skip
def test_find(catalog: AppCatalog, said: str, expected: str) -> None:
    found = catalog.find(said)
    assert found is not None and found.name == expected


@pytest.mark.parametrize("said", ["cmd", "regedit", "powershell"])
def test_blocked_programs_are_found_by_program_name(catalog: AppCatalog, said: str) -> None:
    assert catalog.find_blocked(said) is not None


def test_common_words_do_not_match_blocked_tools(catalog: AppCatalog) -> None:
    assert catalog.find_blocked("microsoft word") is None
    assert catalog.find_blocked("open my documents") is None


@pytest.mark.parametrize(
    ("said", "expected"),
    [("calculater", "Calculator"), ("crome", "Google Chrome"), ("whats app", "WhatsApp"),
     ("pant", "Paint")],
)  # fmt: skip
def test_closest(catalog: AppCatalog, said: str, expected: str) -> None:
    found = catalog.closest(said)
    assert found is not None and found.name == expected


def test_closest_ignores_nonsense(catalog: AppCatalog) -> None:
    assert catalog.closest("xyz") is None
    assert catalog.closest("hmm") is None
    assert catalog.closest("cmd") is None  # never suggests a blocked tool


def test_disabled_catalog_reads_nothing() -> None:
    catalog = AppCatalog(InstalledApps(enabled=False))
    called: list[bool] = []
    catalog.load_in_background(lambda: called.append(True) or [])  # type: ignore[func-returns-value]
    assert catalog.ready.wait(1)
    assert called == []


def test_background_failure_still_finishes() -> None:
    catalog = AppCatalog(InstalledApps(enabled=True))

    def broken() -> list[tuple[str, str]]:
        raise RuntimeError("PowerShell missing")

    catalog.load_in_background(broken)
    assert catalog.ready.wait(2)
    assert catalog.apps == []


@pytest.mark.parametrize(
    "app_id",
    ["Chrome", "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
     r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\charmap.exe"],
)  # fmt: skip
def test_valid_app_ids(app_id: str) -> None:
    assert valid_app_id(app_id)


@pytest.mark.parametrize(
    "app_id", ['x" & calc', r"..\x", "-x", "a;b", r"C:\x.exe", "https://evil", "a|b", ""]
)
def test_invalid_app_ids(app_id: str) -> None:
    assert not valid_app_id(app_id)


def test_shipped_blocklist_covers_shells_and_installers() -> None:
    for term in ("cmd", "powershell", "terminal", "regedit", "uninstall", "installer",
                 "quick assist", "control panel", "windows security"):  # fmt: skip
        assert term in BLOCKED


# ---- D42: policy and handler -------------------------------------------------------------------


def test_installed_app_is_allowed(allowlist: Allowlist, catalog: AppCatalog) -> None:
    decision = Policy(allowlist, catalog=catalog).evaluate(
        OpenApp(action="open_app", name="chrome")
    )
    assert decision.outcome is Outcome.ALLOW
    assert decision.target == InstalledApp("Google Chrome", "Chrome")
    assert decision.display_name == "Google Chrome"


def test_allowlisted_app_still_uses_its_fixed_path(
    allowlist: Allowlist, catalog: AppCatalog
) -> None:
    decision = Policy(allowlist, catalog=catalog).evaluate(
        OpenApp(action="open_app", name="calculator")
    )
    assert isinstance(decision.target, Path)


def test_blocked_app_is_refused_with_a_reason(allowlist: Allowlist, catalog: AppCatalog) -> None:
    decision = Policy(allowlist, catalog=catalog).evaluate(
        OpenApp(action="open_app", name="command prompt")
    )
    assert decision.denied and decision.message_key == "deny_app_blocked"


def test_without_catalog_only_listed_apps(allowlist: Allowlist) -> None:
    decision = Policy(allowlist).evaluate(OpenApp(action="open_app", name="chrome"))
    assert decision.denied and decision.message_key == "deny_app"


def test_open_installed_app(apps_assistant: Assistant, platform: Any) -> None:
    assert apps_assistant.handle("open chrome") == "Done. I have opened Google Chrome."
    assert platform.calls == [("launch_app_id", "Chrome")]


def test_open_blocked_app(apps_assistant: Assistant, platform: Any) -> None:
    reply = apps_assistant.handle("open command prompt")
    assert reply.startswith("I am not allowed to open Command Prompt.")
    assert platform.calls == []


def test_status_mentions_installed_apps(apps_assistant: Assistant) -> None:
    assert "any app on this computer" in apps_assistant.handle("what can you do")


# ---- D43: did you mean -------------------------------------------------------------------------


def test_misheard_app_is_asked_about_and_opened_on_yes(
    apps_assistant: Assistant, platform: Any, speaker: Any
) -> None:
    apps_assistant.submit("open calculater", "typed")
    wait_for(
        lambda: (
            apps_assistant.confirmer.pending
            and bool(speaker.spoken)
            and "yes" in speaker.spoken[-1]
        )
    )
    assert speaker.spoken[-1] == "Ada, did you mean: open the app Calculator? Say yes or no."
    assert platform.calls == []
    apps_assistant.submit("yes", "typed")
    apps_assistant.wait_idle()
    assert platform.calls == [("launch", r"C:\Windows\System32\calc.exe")]


def test_misheard_installed_app(apps_assistant: Assistant, platform: Any) -> None:
    apps_assistant.submit("open crome", "typed")
    wait_for(lambda: apps_assistant.confirmer.pending)
    apps_assistant.submit("yes", "typed")
    apps_assistant.wait_idle()
    assert platform.calls == [("launch_app_id", "Chrome")]


def test_no_opens_nothing(apps_assistant: Assistant, platform: Any, speaker: Any) -> None:
    apps_assistant.submit("open calculater", "typed")
    wait_for(lambda: apps_assistant.confirmer.pending)
    apps_assistant.submit("no", "typed")
    apps_assistant.wait_idle()
    assert platform.calls == []
    assert speaker.spoken[-1].startswith("All right, I did not open anything.")


def test_misheard_folder(home: Path, allowlist: Allowlist) -> None:
    policy = Policy(allowlist)
    intent = OpenFolder(action="open_folder", root="Documents", subpath="Invoises")
    assert policy.evaluate(intent).message_key == "folder_missing"
    guess = policy.suggest(intent)
    assert guess == OpenFolder(action="open_folder", root="Documents", subpath="Invoices")
    deep = policy.suggest(OpenFolder(action="open_folder", root="Documents", subpath="2062"))
    expected = OpenFolder(
        action="open_folder", root="Documents", subpath="Invoices" + "\\" + "2026"
    )
    assert deep == expected
    assert (
        policy.suggest(OpenFolder(action="open_folder", root="Documents", subpath="Zebra")) is None
    )


def test_misheard_root(allowlist: Allowlist) -> None:
    guess = Policy(allowlist).suggest(OpenFolder(action="open_folder", root="Downlods"))
    assert guess == OpenFolder(action="open_folder", root="Downloads", subpath="")


def test_misheard_site(allowlist: Allowlist) -> None:
    policy = Policy(allowlist)
    assert policy.suggest(OpenUrl(action="open_url", url="https://nimc.gov.mg")) == OpenUrl(
        action="open_url", url="https://nimc.gov.ng"
    )
    assert policy.suggest(OpenUrl(action="open_url", url="https://facebook.com")) is None


def test_model_near_miss_is_asked_not_dropped(
    make_assistant: Any, allowlist: Allowlist, platform: Any
) -> None:
    class Model:
        def parse(self, text: str) -> Any:
            return OpenApp(action="open_app", name="notepad")

        def cancel(self) -> None:
            return None

    assistant: Assistant = make_assistant(intents=Model(), confirm_timeout=5)
    assistant.start_worker()
    assistant.submit("open not pad", "typed")
    wait_for(lambda: assistant.confirmer.pending)
    assistant.submit("yes", "typed")
    assistant.wait_idle()
    assert platform.calls == [("launch", r"C:\Windows\System32\notepad.exe")]


# ---- D44: names --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [("call me Michael", ("client", "Michael")), ("My name is Ada Obi.", ("client", "Ada Obi")),
     ("please call me mike from now on", ("client", "Mike")),
     ("your name is Jarvis", ("assistant", "Jarvis")),
     ("I'll call you Ada", ("assistant", "Ada")),
     ("change your name to Friday", ("assistant", "Friday")),
     ("call me back later", None), ("call me a taxi", None), ("my name is", None),
     ("open my documents", None), ("call me 123", None)],
)  # fmt: skip
def test_name_change(text: str, expected: tuple[str, str] | None) -> None:
    assert name_change(text) == expected


def test_call_me_changes_and_saves_the_name(
    make_assistant: Any, tmp_path: Path, speaker: Any
) -> None:
    path = tmp_path / "profile.yaml"
    assistant: Assistant = make_assistant(profile_path=path)
    seen: list[Profile] = []
    assistant.on_profile(seen.append)
    assert assistant.handle("call me Michael") == "All right. I will call you Michael."
    assert assistant.profile.client_name == "Michael"
    assert load_profile(path).client_name == "Michael"
    assert seen[-1].client_name == "Michael"
    assistant.handle("what can you do")
    assert speaker.spoken[-1].startswith("Michael, I can open")


def test_assistant_name_is_saved(make_assistant: Any, tmp_path: Path) -> None:
    path = tmp_path / "profile.yaml"
    assistant: Assistant = make_assistant(profile_path=path)
    reply = assistant.handle("your name is Jarvis")
    assert reply == "All right. My name is now Jarvis. Say Jarvis when you want me."
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["assistant_name"] == "Jarvis"
    assert saved["client_name"] == "Ada"


def test_rename_is_audited(make_assistant: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.handle("call me Michael")
    entry = [e for e in assistant.audit.entries() if e["event"] == "profile"][-1]
    assert entry["result"] == "ok"


def test_invalid_name_is_refused(make_assistant: Any) -> None:
    assistant: Assistant = make_assistant()
    with pytest.raises(ValueError):
        assistant.set_names(assistant_name="x" * 40)
    assert assistant.profile.assistant_name == "Assistant"


def test_greeting_can_use_the_assistant_name() -> None:
    profile = Profile(client_name="Ada", assistant_name="Jarvis", greeting="Hi {client_name}, "
                      "{assistant_name} here.")  # fmt: skip
    assert profile.greeting_text() == "Hi Ada, Jarvis here."


# ---- D45: wake by name -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "heard", "rest"),
    [("Jarvis", True, ""), ("Jarvis, open Chrome.", True, "open Chrome."),
     ("Hey Jarvis open my documents", True, "open my documents"),
     ("Jarvas, what time is it", True, "what time is it"),
     ("I told Jarvis yesterday", False, ""), ("open chrome", False, ""), ("", False, "")],
)  # fmt: skip
def test_name_heard(text: str, heard: bool, rest: str) -> None:
    assert name_heard(text, "Jarvis") == (heard, rest)


def test_two_word_name() -> None:
    assert name_heard("Mama Ada, open paint", "Mama Ada") == (True, "open paint")


class Mic:
    def __init__(self) -> None:
        self.is_open = False
        self.pending: list[np.ndarray[Any, Any]] = []
        self.lock = threading.Lock()

    def open(self) -> None:
        self.is_open = True

    def close(self) -> None:
        self.is_open = False

    def clear(self) -> None:
        return None

    def say(self, seconds: float) -> None:
        t = np.arange(int(16000 * seconds)) / 16000
        samples = (8000 * np.sin(2 * np.pi * 300 * t)).astype(np.int16)
        silence = np.zeros(16000 * 2, dtype=np.int16)
        audio = np.concatenate([samples, silence])
        with self.lock:
            self.pending += [audio[i : i + FRAME] for i in range(0, len(audio) - FRAME + 1, FRAME)]

    def read(self, timeout: float = 0.2) -> np.ndarray[Any, Any] | None:
        time.sleep(0.002)
        with self.lock:
            if self.pending:
                return self.pending.pop(0)
        return np.zeros(FRAME, dtype=np.int16)


class Stt:
    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.calls = 0

    def transcribe(self, audio: Any) -> tuple[str, float]:
        self.calls += 1
        return (self.texts.pop(0) if self.texts else "", 0.9)


@pytest.fixture
def named(make_assistant: Any) -> Assistant:
    assistant: Assistant = make_assistant()
    assistant.set_names(assistant_name="Jarvis")
    assistant.start_worker()
    return assistant


def test_name_with_a_request_acts_at_once(named: Assistant, platform: Any, speaker: Any) -> None:
    mic, stt = Mic(), Stt("Jarvis, open Documents")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)  # listening for the name
        mic.say(1.0)
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
        entry = [e for e in named.audit.entries() if e["event"] == "decision"][-1]
        assert entry["source"] == "wake"
        assert entry["transcript"] == "open Documents"
    finally:
        loop.close()


def test_name_alone_starts_listening(named: Assistant, platform: Any, speaker: Any) -> None:
    mic, stt = Mic(), Stt("Jarvis.", "open Documents")
    cues: list[bool] = []
    loop = VoiceLoop(named, mic, stt, None, lambda: cues.append(True), name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        mic.say(0.6)
        wait_for(lambda: named.state is State.LISTENING)
        assert cues  # the tone says "speak now"
        mic.say(1.0)
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
    finally:
        loop.close()


def test_other_speech_is_ignored(named: Assistant, platform: Any, speaker: Any) -> None:
    mic, stt = Mic(), Stt("the news at nine", "open Documents")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        mic.say(1.0)
        wait_for(lambda: stt.calls == 1)
        time.sleep(0.3)
        assert platform.calls == [] and speaker.spoken == []
        assert named.state is State.IDLE
    finally:
        loop.close()


def test_name_wake_off_closes_the_microphone(named: Assistant) -> None:
    named.store.save("activation", "wake_enabled", False)
    mic = Mic()
    loop = VoiceLoop(named, mic, Stt(), None, name_wake=True)
    loop.start()
    try:
        time.sleep(0.3)
        assert not mic.is_open
    finally:
        loop.close()


def test_paused_closes_the_microphone(named: Assistant) -> None:
    mic = Mic()
    loop = VoiceLoop(named, mic, Stt(), None, name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        named.pause("typed")
        wait_for(lambda: not mic.is_open, timeout=1)
    finally:
        loop.close()


# ---- D46: follow-up ----------------------------------------------------------------------------


def test_follow_up_after_a_spoken_request(make_assistant: Any, platform: Any, speaker: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.start_worker()
    mic, stt = Mic(), Stt("open Documents", "open Downloads")
    loop = VoiceLoop(assistant, mic, stt)
    loop.start()
    try:
        mic.say(0.8)
        loop.push_to_talk("hotkey")
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
        wait_for(lambda: assistant.state is State.LISTENING)  # no hotkey needed
        mic.say(0.8)
        wait_for(lambda: "Done. I have opened the Downloads folder." in speaker.spoken)
        entry = [e for e in assistant.audit.entries() if e["event"] == "decision"][-1]
        assert entry["source"] == "follow_up"
    finally:
        loop.close()


def test_silence_ends_the_follow_up_quietly(
    make_assistant: Any, config_folder: Path, tmp_path: Path, speaker: Any
) -> None:
    assistant: Assistant = make_assistant()
    assistant.store.save("activation", "follow_up_s", 0.5)
    assistant.start_worker()
    mic = Mic()
    loop = VoiceLoop(assistant, mic, Stt("open Documents"))
    loop.start()
    try:
        mic.say(0.8)
        loop.push_to_talk("hotkey")
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
        wait_for(lambda: assistant.state is State.LISTENING)
        wait_for(lambda: assistant.state is State.IDLE)
        time.sleep(0.2)
        assert speaker.spoken == [
            "Done. I have opened the Documents folder."
        ]  # no "I did not hear anything"
        wait_for(lambda: not mic.is_open)
    finally:
        loop.close()


def test_thanks_ends_the_follow_up(make_assistant: Any, platform: Any, speaker: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.start_worker()
    mic = Mic()
    loop = VoiceLoop(assistant, mic, Stt("open Documents", "No, thank you."))
    loop.start()
    try:
        mic.say(0.8)
        loop.push_to_talk("hotkey")
        wait_for(lambda: assistant.state is State.LISTENING and len(speaker.spoken) == 1)
        mic.say(0.8)
        wait_for(lambda: speaker.spoken[-1] == "Okay.")
        assert len(platform.calls) == 1
    finally:
        loop.close()


def test_follow_up_can_be_turned_off(make_assistant: Any, speaker: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.store.save("activation", "follow_up_s", 0)
    assistant.start_worker()
    mic = Mic()
    loop = VoiceLoop(assistant, mic, Stt("open Documents"))
    loop.start()
    try:
        mic.say(0.8)
        loop.push_to_talk("hotkey")
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
        time.sleep(0.5)
        assert assistant.state is State.IDLE
        assert not mic.is_open
    finally:
        loop.close()


def test_typed_requests_get_no_follow_up(make_assistant: Any, speaker: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.start_worker()
    mic = Mic()
    loop = VoiceLoop(assistant, mic, Stt())
    loop.start()
    try:
        assistant.submit("open Documents", "typed")
        assistant.wait_idle()
        time.sleep(0.3)
        assert assistant.state is State.IDLE and not mic.is_open
    finally:
        loop.close()


# --- speech hint and the model's instructions ---


@pytest.mark.parametrize(
    ("heard", "fixed"),
    [
        ("OpenPaint", "Open Paint"),
        ("Please OpenChrome now", "Please Open Chrome now"),
        ("Open Paint", "Open Paint"),
        ("Openness", "Openness"),
        ("Opening the door", "Opening the door"),
    ],
)
def test_unglue(heard: str, fixed: str) -> None:
    from assistant.audio.stt import unglue

    assert unglue(heard) == fixed


def test_hint_puts_familiar_apps_first() -> None:
    from assistant.app_catalog import app_names_for_hint

    apps = [
        InstalledApp("Xbox Game Bar", "a"),
        InstalledApp("Paint", "b"),
        InstalledApp("WhatsApp", "c"),
        InstalledApp("Zed", "d"),
    ]
    assert app_names_for_hint(apps, limit=3) == ["WhatsApp", "Paint", "Zed"]


def test_prompt_mentions_installed_apps_only_when_enabled() -> None:
    from assistant.brain.prompts import build_system_prompt

    allowlist = load_allowlist(REPO / "config")
    on = allowlist.model_copy(update={"installed_apps": InstalledApps(enabled=True)})
    off = allowlist.model_copy(update={"installed_apps": InstalledApps(enabled=False)})
    assert "any other app installed" in build_system_prompt(on)
    assert "any other app installed" not in build_system_prompt(off)


@pytest.mark.parametrize(
    ("said", "reply_start"),
    [("What is your name?", "My name is Assistant."), ("Hey, who are you", "My name is Assistant."),
     ("what's my name", "Your name is Ada."), ("What do I call you?", "My name is Assistant.")],
)  # fmt: skip
def test_name_questions_are_answered(make_assistant: Any, said: str, reply_start: str) -> None:
    assistant: Assistant = make_assistant()
    assert assistant.handle(said).startswith(reply_start)


def test_name_question_follows_a_new_name(make_assistant: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.handle("your name is Jarvis")
    assert assistant.handle("what is your name").startswith("My name is Jarvis.")


# ---- D54: short names and small talk ------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "heard", "rest"),
    [("Bot.", True, ""), ("But, what can you do?", True, "what can you do?"),
     ("Bought, open Paint.", True, "open Paint."), ("Hey boat, what is your name?", True,
     "what is your name?"), ("But I think it is fine.", False, ""), ("Bat", True, ""),
     ("Pot, open Paint", False, ""), ("What is your name?", False, "")],
)  # fmt: skip
def test_short_name_sound_alikes(text: str, heard: bool, rest: str) -> None:
    assert name_heard(text, "bot") == (heard, rest)


def test_sound_alikes_only_for_short_names() -> None:
    assert name_heard("Jervis open paint", "Jarvis")[0]  # close spelling, as before
    assert not name_heard("Joreese open paint", "Jarvis")[0]


@pytest.mark.parametrize(
    ("said", "start"),
    [("hello", "Hello, Ada. I am Assistant."), ("Good morning", "Hello, Ada."),
     ("How are you?", "I am working well"), ("are you there", "I am working well"),
     ("Thank you.", "You are welcome, Ada."), ("what's your name", "My name is Assistant."),
     ("Can you hear me?", "Yes, Ada, I can hear you."), ("are you listening", "Yes, Ada")],
)  # fmt: skip
def test_small_talk(make_assistant: Any, said: str, start: str) -> None:
    assistant: Assistant = make_assistant()
    assert assistant.handle(said).startswith(start)


def test_short_name_gets_a_tip(make_assistant: Any) -> None:
    assistant: Assistant = make_assistant()
    assert "Tip:" in assistant.handle("your name is Bot")
    assert "Tip:" not in assistant.handle("your name is Jarvis")


@pytest.mark.parametrize(
    ("said", "start"),
    [("High bot.", "Hello, Ada. I am bot."), ("bot", "Hello, Ada."),
     ("Bot, how are you?", "I am working well"), ("but what is your name", "My name is bot."),
     ("hi bot what is my name", "Your name is Ada.")],
)  # fmt: skip
def test_small_talk_with_the_name(make_assistant: Any, said: str, start: str) -> None:
    assistant: Assistant = make_assistant()
    assistant.set_names(assistant_name="bot")
    assert assistant.handle(said).startswith(start)


def test_can_you_hear_me_with_a_misheard_name() -> None:
    """The client's check, "Bot, can you hear me?" heard as "But, ...", is answered at once."""
    assert small_talk("But, can you hear me?", "bot") == "hear_you_reply"
    assert small_talk("can you hear me now", "bot") == "hear_you_reply"
    assert small_talk("can you hear me open notepad", "bot") is None


# ---- D59: "stop" while it talks --------------------------------------------------------------


@pytest.mark.parametrize(
    ("heard", "speaking", "wanted"),
    [("Stop.", "The weather today is sunny and warm.", ""),
     ("Jarvis, stop.", "The weather today is sunny and warm.", ""),
     ("Jarvis.", "The weather today is sunny and warm.", ""),
     ("be quiet", "Reading Letter.txt. Dear Sir,", ""),
     ("Stop talking please", "Hello there.", ""),
     ("the weather today is sunny", "The weather today is sunny and warm.", None),
     ("or stop.", "That was part 1 of 3. Say read more to go on, or stop.", None),
     ("Stop.", "That was part 1 of 3. Say read more to go on, or stop.", None),  # its own echo
     ("Jarvis stop", "That was part 1 of 3. Say read more to go on, or stop.", ""),
     ("Jarvis.", "Hello, I am Jarvis.", None),  # it said its own name
     ("open the documents folder now please", "Hello.", None),
     # D63: the microphone hears its own voice too, so the person's words come mixed in
     ("is sunny and warm Jarvis stop", "The weather today is sunny and warm.", ""),
     ("sunny and warm. Jarvis, open my documents", "The weather today is sunny and warm.",
      "open my documents"),
     ("Jarvas, what time is it", "The weather today is sunny and warm.", "what time is it"),
     ("today is sunny and warm stop", "The weather today is sunny and warm.", ""),
     ("Jarvis today is sunny and warm", "The weather today is sunny and warm.", ""),
     ("warm and sunny today the weather", "The weather today is sunny and warm.", None)],
)  # fmt: skip
def test_what_counts_as_stop(heard: str, speaking: str, wanted: str | None) -> None:
    from assistant.brain.quick import interruption

    assert interruption(heard, "Jarvis", speaking) == wanted


@pytest.mark.parametrize(
    ("heard", "speaking", "wanted"),
    [("But, stop.", "Here is the weather.", ""),
     ("bought open notepad", "Here is the weather.", "open notepad"),
     ("Bot.", "Here is the weather.", ""),
     ("but", "I can open it, but not now.", None)],  # "but" is in its own words
)  # fmt: skip
def test_a_short_name_stops_it_too(heard: str, speaking: str, wanted: str | None) -> None:
    from assistant.brain.quick import interruption

    assert interruption(heard, "bot", speaking) == wanted


def test_name_and_a_request_while_talking(named: Assistant, speaker: Any) -> None:
    """D63: "Jarvis, open Documents" said over a long answer stops it and does the request."""
    speaker.block_s = 20
    mic, stt = Mic(), Stt("and on. Jarvis, open Documents")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        named.announce("Here is a very long answer that goes on and on.")
        wait_for(lambda: named.is_speaking)
        mic.say(1.5)
        wait_for(lambda: speaker.cancelled.is_set(), timeout=5)
        speaker.block_s = 0
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
    finally:
        loop.close()


def test_stop_while_talking_then_listens(named: Assistant, platform: Any, speaker: Any) -> None:
    """D59: said while it talks, "stop" ends the speech at once and it listens; it is not the
    kill switch, so the request that follows is done."""
    speaker.block_s = 20  # a long answer
    mic, stt = Mic(), Stt("Stop.", "open Documents")
    cues: list[bool] = []
    loop = VoiceLoop(named, mic, stt, None, lambda: cues.append(True), name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        named.announce("Here is a very long answer that goes on and on.")
        wait_for(lambda: named.is_speaking)
        mic.say(0.6)
        wait_for(lambda: named.state is State.LISTENING, timeout=5)
        assert speaker.cancelled.is_set() and cues
        speaker.block_s = 0
        mic.say(1.0)
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
        assert any(e["event"] == "interrupt" for e in named.audit.entries())
    finally:
        loop.close()


def test_other_speech_while_talking_is_ignored(named: Assistant, speaker: Any) -> None:
    speaker.block_s = 3
    mic, stt = Mic(), Stt("a very long answer")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        named.announce("Here is a very long answer that goes on and on.")
        wait_for(lambda: named.is_speaking)
        mic.say(0.6)
        wait_for(lambda: stt.calls == 1, timeout=5)
        time.sleep(0.2)
        assert named.is_speaking and not speaker.cancelled.is_set()
    finally:
        speaker.cancel()
        loop.close()


# ---- D69: after a spoken "stop", the name brings it back ---------------------------------------


def test_spoken_stop_says_the_name_brings_it_back(named: Assistant) -> None:
    named.listens_for_name = True
    reply = named.handle("stop", source="follow_up")
    assert named.state_label() == "Stopped, listening only for Jarvis"
    assert named.state is State.STOPPED and named.name_wakes
    assert "Say Jarvis" in reply


def test_hotkey_stop_turns_listening_off(named: Assistant) -> None:
    named.stop("hotkey")
    assert named.state is State.STOPPED and not named.name_wakes


def test_name_after_spoken_stop_starts_again(named: Assistant, speaker: Any) -> None:
    mic, stt = Mic(), Stt("Jarvis.", "open Documents")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    named.submit("Stop.", "follow_up")
    wait_for(lambda: named.state is State.STOPPED)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)  # still listening, for the name only
        wait_for(lambda: not named.is_speaking)
        mic.say(0.6)
        wait_for(lambda: named.state is not State.STOPPED, timeout=5)
        assert not named.name_wakes
        wait_for(lambda: not named.is_speaking and named.state is State.IDLE)
        mic.say(1.0)
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
    finally:
        loop.close()


def test_name_and_request_after_spoken_stop(named: Assistant, speaker: Any) -> None:
    mic, stt = Mic(), Stt("Jarvis, open Documents")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    named.submit("Stop.", "follow_up")
    wait_for(lambda: named.state is State.STOPPED)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        wait_for(lambda: not named.is_speaking)
        mic.say(1.0)
        wait_for(lambda: "Done. I have opened the Documents folder." in speaker.spoken)
    finally:
        loop.close()


def test_other_speech_while_stopped_is_ignored(named: Assistant, speaker: Any) -> None:
    mic, stt = Mic(), Stt("open Documents")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    named.submit("Stop.", "follow_up")
    wait_for(lambda: named.state is State.STOPPED)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        wait_for(lambda: not named.is_speaking)
        mic.say(1.0)
        wait_for(lambda: stt.calls == 1, timeout=5)
        time.sleep(0.3)
        assert named.state is State.STOPPED
        assert "Done. I have opened the Documents folder." not in speaker.spoken
    finally:
        loop.close()


def test_hotkey_stop_closes_the_microphone(named: Assistant) -> None:
    mic = Mic()
    loop = VoiceLoop(named, mic, Stt(), None, name_wake=True)
    loop.start()
    try:
        wait_for(lambda: mic.is_open)
        named.stop("hotkey")
        wait_for(lambda: not mic.is_open)
    finally:
        loop.close()


def test_stop_said_after_the_talk_key_is_a_spoken_stop(named: Assistant) -> None:
    named.listens_for_name = True
    named.submit("Stop.", "hotkey", 0.9)  # the key started the listening
    assert named.state is State.STOPPED and named.name_wakes


def test_typed_stop_turns_listening_off(named: Assistant) -> None:
    named.listens_for_name = True
    named.submit("stop", "typed")
    assert named.state is State.STOPPED and not named.name_wakes


def test_stop_key_after_a_spoken_stop_ends_listening_and_says_so(
    named: Assistant, speaker: Any
) -> None:
    named.listens_for_name = True
    labels: list[str] = []
    named.machine.subscribe(lambda _: labels.append(named.state_label()))
    named.submit("Stop.", "follow_up")
    wait_for(lambda: any("Say Jarvis" in s for s in speaker.spoken))
    named.stop("hotkey")
    assert not named.name_wakes
    wait_for(lambda: any("I am not listening" in s for s in speaker.spoken))
    assert labels == ["Stopped, listening only for Jarvis", "Stopped, not listening"]


def test_the_name_is_not_promised_when_it_is_not_listened_for(named: Assistant) -> None:
    named.listens_for_name = True
    named.store.save("activation", "wake_enabled", False)
    assert "Say Jarvis" not in named.handle("stop", source="follow_up")


def test_name_and_stop_while_stopped_stays_stopped(named: Assistant) -> None:
    mic, stt = Mic(), Stt("Jarvis, stop.")
    loop = VoiceLoop(named, mic, stt, None, name_wake=True)
    named.submit("Stop.", "follow_up")
    loop.start()
    try:
        wait_for(lambda: mic.is_open and not named.is_speaking)
        time.sleep(0.2)
        mic.say(1.0)
        wait_for(lambda: stt.calls == 1, timeout=5)
        time.sleep(0.3)
        assert named.state is State.STOPPED
    finally:
        loop.close()
