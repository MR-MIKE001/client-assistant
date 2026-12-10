"""D61: editing the document that is open: typing, writing for the person, editing keys, and
new folders and files going into the folder that is open."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant, _clean_written
from assistant.brain.prompts import build_system_prompt
from assistant.brain.quick import RuleIntentSource
from assistant.brain.schemas import Intent, TypeText, WriteText
from assistant.config import Allowlist, Files, Typing
from assistant.editor_typing import EditorWindow
from assistant.safety.policy import Policy

NOTEPAD = EditorWindow(1, "notepad.exe", "Untitled - Notepad")
LIST_OPEN = EditorWindow(2, "notepad.exe", "Shopping List.txt - Notepad")
WORD = EditorWindow(3, "winword.exe", "Letter.docx - Word")


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.01)


@pytest.fixture
def typing_on(allowlist: Allowlist) -> Allowlist:
    return allowlist.model_copy(
        update={
            "typing": Typing(enabled=True),
            "files": Files(enabled=True, create=True, add_text=True),
        }
    )


@pytest.fixture
def typist(make_assistant: Any, typing_on: Allowlist, platform: Any) -> Assistant:
    platform.editors = [NOTEPAD]
    assistant: Assistant = make_assistant(allowlist=typing_on, confirm_timeout=5)
    assistant.start_worker()
    return assistant


def answer_yes(assistant: Assistant, request: str, speaker: Any) -> None:
    assistant.submit(request, "voice")
    wait_for(lambda: assistant.confirmer.pending and bool(speaker.spoken))
    assistant.submit("yes", "voice")
    assistant.wait_idle()


# ---- typing the person's words into the open editor ---------------------------------------------


def test_types_into_the_open_notepad(typist: Assistant, platform: Any) -> None:
    reply = typist.handle("In the notepad type, I am a boy.")
    assert platform.calls == [("type", "Untitled - Notepad|I am a boy")]
    assert reply.startswith("Done. I have typed it into Notepad.")


def test_typing_never_makes_a_new_file(typist: Assistant, platform: Any, home: Path) -> None:
    before = sorted(p.name for p in (home / "Documents").iterdir())
    typist.handle("type I am a boy")
    assert sorted(p.name for p in (home / "Documents").iterdir()) == before


def test_no_editor_open(typist: Assistant, platform: Any) -> None:
    platform.editors = []
    assert typist.handle("type I am a boy").startswith("There is no Notepad, WordPad or Word")
    assert platform.calls == []


def test_typing_is_off_unless_allowed(make_assistant: Any, platform: Any) -> None:
    platform.editors = [NOTEPAD]
    assistant: Assistant = make_assistant()
    assistant.handle("type I am a boy")
    assert not any(call[0] == "type" for call in platform.calls)


def test_named_editor_is_used(typist: Assistant, platform: Any) -> None:
    platform.editors = [WORD, NOTEPAD]  # Word is in front
    typist.handle("in the notepad type hello")
    assert platform.calls == [("type", "Untitled - Notepad|hello")]
    typist.handle("type good morning")
    assert platform.calls[-1] == ("type", "Letter.docx - Word|good morning")


class AddsWords:
    """A model that adds a word the person never said."""

    def parse(self, text: str) -> Intent:
        return TypeText(action="type_text", text="I am a good boy")

    def cancel(self) -> None:
        return None


def test_only_said_words_are_typed(
    make_assistant: Any, typing_on: Allowlist, platform: Any
) -> None:
    platform.editors = [NOTEPAD]
    assistant: Assistant = make_assistant(allowlist=typing_on, intents=AddsWords())
    assistant.handle("please put I am a boy there")
    assert platform.calls == [("type", "Untitled - Notepad|I am a boy")]


def test_typing_stops_when_another_window_comes_forward(typist: Assistant, platform: Any) -> None:
    platform.lost = True
    assert typist.handle("type hello").startswith("I stopped typing")


@pytest.mark.parametrize(
    ("said", "key", "reply"),
    [("new line", "new_line", "Done. New line."),
     ("undo", "undo", "Done. I have undone the last change in Notepad."),
     ("save it", "save", "Done. I have pressed save in Notepad."),
     ("delete the last word", "delete_word", "Done. I have deleted the last word.")],
)  # fmt: skip
def test_editing_keys(typist: Assistant, platform: Any, said: str, key: str, reply: str) -> None:
    assert typist.handle(said).startswith(reply)
    assert platform.calls == [("press", f"Untitled - Notepad|{key}")]


# ---- writing for the person -------------------------------------------------------------------


class Writer:
    def __init__(self, written: str | None) -> None:
        self.written, self.topics = written, []  # type: ignore[var-annotated]

    def parse(self, text: str) -> Intent:
        return RuleIntentSource(TYPING_ALLOW[0]).parse(text)

    def write(self, topic: str) -> str | None:
        self.topics.append(topic)
        return self.written

    def cancel(self) -> None:
        return None


TYPING_ALLOW: list[Allowlist] = []


@pytest.fixture
def writer_for(make_assistant: Any, typing_on: Allowlist, platform: Any) -> Callable[..., Any]:
    TYPING_ALLOW[:] = [typing_on]
    platform.editors = [NOTEPAD]

    def build(written: str | None) -> tuple[Assistant, Writer]:
        writer = Writer(written)
        assistant: Assistant = make_assistant(
            allowlist=typing_on, intents=writer, confirm_timeout=5
        )
        assistant.start_worker()
        return assistant, writer

    return build


def test_written_text_is_read_back_then_typed(
    writer_for: Callable[..., Any], platform: Any, speaker: Any
) -> None:
    assistant, writer = writer_for("1. Abia\n2. Adamawa\n3. Akwa Ibom\n4. Anambra")
    answer_yes(assistant, "Help me type the 36 states in Nigeria.", speaker)
    assert writer.topics == ["the 36 states in Nigeria"]
    question = next(s for s in speaker.spoken if "Say yes" in s)
    assert "4 lines, starting with: Abia Adamawa Akwa Ibom" in question
    assert platform.calls == [("type", "Untitled - Notepad|Abia\nAdamawa\nAkwa Ibom\nAnambra")]


def test_written_text_declined_is_not_typed(
    writer_for: Callable[..., Any], platform: Any, speaker: Any
) -> None:
    assistant, _ = writer_for("Dear landlord, the rent is late.")
    assistant.submit("write a short letter to my landlord", "voice")
    wait_for(lambda: assistant.confirmer.pending and bool(speaker.spoken))
    assistant.submit("no", "voice")
    assistant.wait_idle()
    assert platform.calls == []


def test_nothing_is_written_without_an_editor(
    writer_for: Callable[..., Any], platform: Any
) -> None:
    assistant, writer = writer_for("Abia")
    platform.editors = []
    assert assistant.handle("help me type the states in Nigeria").startswith("There is no")
    assert writer.topics == []


def test_writing_failed(writer_for: Callable[..., Any], platform: Any) -> None:
    assistant, _ = writer_for(None)
    assert assistant.handle("help me type the states in Nigeria").startswith("Sorry, I could not")
    assert platform.calls == []


def test_model_chatter_and_loops_are_not_typed() -> None:
    assert _clean_written("Here are the 36 states in Nigeria:\n1. Abia\n2. Adamawa") == (
        "Abia\nAdamawa"
    )
    assert _clean_written("Abuja, Benin, " + "Bida, " * 40) == ""


def test_written_text_is_cleaned() -> None:
    assert _clean_written("**Dear Sir,**\n\n\n- one\n* two\n3) three\x07") == (
        "Dear Sir,\n\none\ntwo\nthree"
    )


# ---- the document open in Notepad is the one changed -------------------------------------------


def test_adding_to_an_open_file_types_into_it(
    typist: Assistant, platform: Any, speaker: Any, home: Path
) -> None:
    shopping = home / "Documents" / "Shopping List.txt"
    shopping.write_text("eggs\n")
    platform.editors = [LIST_OPEN]
    answer_yes(typist, "add buy milk to my shopping list", speaker)
    assert platform.calls == [("type_end", "Shopping List.txt - Notepad|buy milk")]
    assert shopping.read_text() == "eggs\n"  # Notepad has it; saving there keeps both
    assert "in Shopping List.txt - Notepad" in speaker.spoken[-1]


def test_adding_to_a_closed_file_writes_it(
    typist: Assistant, platform: Any, speaker: Any, home: Path
) -> None:
    shopping = home / "Documents" / "Shopping List.txt"
    shopping.write_text("eggs\n")
    platform.editors = []
    answer_yes(typist, "add buy milk to my shopping list", speaker)
    assert shopping.read_text().splitlines() == ["eggs", "buy milk"]


# ---- the folder that is open ----------------------------------------------------------------


def test_new_folder_goes_in_the_open_folder(
    typist: Assistant, platform: Any, speaker: Any, home: Path
) -> None:
    typist.handle("open my Invoices folder")
    answer_yes(typist, "make a folder called receipts here", speaker)
    assert (home / "Documents" / "Invoices" / "receipts").is_dir()


def test_new_file_goes_in_the_open_folder(
    typist: Assistant, platform: Any, speaker: Any, home: Path
) -> None:
    typist.handle("open Downloads")
    answer_yes(typist, "create a file called notes", speaker)
    assert (home / "Downloads" / "Notes.txt").is_file()


def test_a_named_place_still_wins(
    typist: Assistant, platform: Any, speaker: Any, home: Path
) -> None:
    typist.handle("open Downloads")
    answer_yes(typist, "make a folder called receipts in Desktop", speaker)
    assert (home / "Desktop" / "receipts").is_dir()


def test_the_open_folder_is_checked_again(typing_on: Allowlist, home: Path) -> None:
    policy = Policy(typing_on)
    policy.here = home / "Private"  # not an approved folder
    from assistant.brain.schemas import CreateFolder

    decision = policy.evaluate(CreateFolder(action="create_folder", subpath="x"))
    assert "Private" not in str(decision.target)


# ---- settings and prompt ------------------------------------------------------------------------


def test_never_types_into_a_command_prompt() -> None:
    with pytest.raises(ValueError):
        Typing(editors=("cmd.exe",))
    with pytest.raises(ValueError):
        Typing(editors=("powershell.exe",))


def test_prompt_mentions_typing(allowlist: Allowlist, typing_on: Allowlist) -> None:
    assert "type_text" not in build_system_prompt(allowlist)
    assert "type_text" in build_system_prompt(typing_on)


def test_rules(typing_on: Allowlist) -> None:
    rules = RuleIntentSource(typing_on)
    assert rules.parse("Help me type the 26 states in Nigeria.") == WriteText(
        action="write_text", topic="the 26 states in Nigeria"
    )
    assert rules.parse("type in my shopping list").action == "open_file"
    assert rules.parse("put tomatoes on my shopping list").action == "add_text"
    assert rules.parse("can you write down my name is mike") == TypeText(
        action="type_text", text="my name is mike"
    )
