"""D52: create folders and text files, and add words to a text file. Always asked first."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant
from assistant.brain.prompts import build_system_prompt
from assistant.brain.quick import RuleIntentSource, grounded
from assistant.brain.schemas import AddText, CreateFile, CreateFolder
from assistant.config import Allowlist, Files
from assistant.safety.policy import Outcome, Policy


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.005)


@pytest.fixture
def writing(allowlist: Allowlist) -> Allowlist:
    return allowlist.model_copy(update={"files": Files(enabled=True, create=True, add_text=True)})


@pytest.fixture
def writer(make_assistant: Any, writing: Allowlist) -> Assistant:
    assistant: Assistant = make_assistant(allowlist=writing, confirm_timeout=5)
    assistant.start_worker()
    return assistant


def ask_and_answer(assistant: Assistant, request: str, answer: str) -> None:
    assistant.submit(request, "typed")
    wait_for(lambda: assistant.confirmer.pending)
    assistant.submit(answer, "typed")
    assistant.wait_idle()


# ---- create a folder ---------------------------------------------------------------------------


def test_folder_is_created_after_yes(writer: Assistant, home: Path, speaker: Any) -> None:
    writer.submit("make a folder called Receipts in Documents", "typed")
    wait_for(
        lambda: writer.confirmer.pending and bool(speaker.spoken) and "yes" in speaker.spoken[-1]
    )
    assert speaker.spoken[-1] == (
        "Ada, you asked me to create a new folder called Receipts in Documents. Nothing that is "
        "already there will be changed. Say yes to continue, or no to cancel."
    )
    assert not (home / "Documents" / "Receipts").exists()
    writer.submit("yes", "typed")
    writer.wait_idle()
    assert (home / "Documents" / "Receipts").is_dir()
    assert speaker.spoken[-1] == "Done. I have created the folder Receipts in Documents."


def test_no_creates_nothing(writer: Assistant, home: Path) -> None:
    ask_and_answer(writer, "create a new folder called Receipts", "no")
    assert not (home / "Documents" / "Receipts").exists()


def test_folder_inside_a_folder(writer: Assistant, home: Path) -> None:
    ask_and_answer(writer, "create a folder called 2027 inside Invoices", "yes")
    assert (home / "Documents" / "Invoices" / "2027").is_dir()


def test_folder_in_another_root(writer: Assistant, home: Path) -> None:
    ask_and_answer(writer, "make a folder called Songs in my Downloads", "yes")
    assert (home / "Downloads" / "Songs").is_dir()


def test_existing_folder_is_left_alone(writer: Assistant, home: Path) -> None:
    reply = writer.handle("make a folder called Invoices")
    assert (
        reply == "There is already something called Invoices there, so I did not change anything."
    )


@pytest.mark.parametrize(
    "subpath",
    ["..\\Private\\x", "a:b", "CON", "x" * 81, "Receipts.", "~temp", "a?b", "..", "%TEMP%"],
)
def test_bad_folder_names_are_refused(writing: Allowlist, home: Path, subpath: str) -> None:
    decision = Policy(writing).evaluate(
        CreateFolder(action="create_folder", root="Documents", subpath=subpath)
    )
    assert decision.denied
    assert not (home / "Private" / "x").exists()


def test_parent_folder_must_exist(writing: Allowlist) -> None:
    decision = Policy(writing).evaluate(
        CreateFolder(action="create_folder", root="Documents", subpath="Nowhere\\New")
    )
    assert decision.message_key == "folder_missing"


# ---- create a file -----------------------------------------------------------------------------


def test_file_is_created_with_words_and_opened(
    writer: Assistant, home: Path, platform: Any, speaker: Any
) -> None:
    writer.submit("create a file called shopping list saying eggs and bread", "typed")
    wait_for(
        lambda: writer.confirmer.pending and bool(speaker.spoken) and "yes" in speaker.spoken[-1]
    )
    assert (
        "create a new file called Shopping List.txt in Documents, with the words: eggs and bread"
        in speaker.spoken[-1]
    )
    writer.submit("yes", "typed")
    writer.wait_idle()
    made = home / "Documents" / "Shopping List.txt"
    assert made.read_bytes() == b"eggs and bread\r\n"
    assert platform.calls == [("open_document", str(made))]
    assert speaker.spoken[-1].startswith("Done. I have created Shopping List.txt in Documents")


def test_empty_file_on_the_desktop(writer: Assistant, home: Path) -> None:
    ask_and_answer(writer, "make a new note called ideas in Desktop", "yes")
    assert (home / "Desktop" / "Ideas.txt").read_bytes() == b""


def test_a_file_is_never_replaced(writer: Assistant, home: Path) -> None:
    (home / "Documents" / "Shopping List.txt").write_text("keep me")
    reply = writer.handle("create a file called shopping list saying eggs")
    assert "already something called Shopping List.txt" in reply
    assert (home / "Documents" / "Shopping List.txt").read_text() == "keep me"


@pytest.mark.parametrize("name", ["run.bat", "evil.exe", "a\\b", "x.docm", "notes.txt:secret"])
def test_files_are_always_plain_text(writing: Allowlist, name: str) -> None:
    decision = Policy(writing).evaluate(CreateFile(action="create_file", name=name))
    target = decision.target
    assert decision.denied or (isinstance(target, Path) and target.suffix == ".txt")


# ---- add words to a file -----------------------------------------------------------------------


@pytest.fixture
def shopping(home: Path) -> Path:
    path = home / "Documents" / "Shopping List.txt"
    path.write_bytes(b"eggs\r\nbread")  # no line break at the end
    return path


def test_words_are_added_at_the_end(writer: Assistant, shopping: Path, speaker: Any) -> None:
    writer.submit("add buy milk to my shopping list", "typed")
    wait_for(
        lambda: writer.confirmer.pending and bool(speaker.spoken) and "yes" in speaker.spoken[-1]
    )
    assert "add the words: buy milk, to the end of Shopping List.txt" in speaker.spoken[-1]
    assert "Nothing already in the file will be changed." in speaker.spoken[-1]
    writer.submit("yes", "typed")
    writer.wait_idle()
    assert shopping.read_bytes() == b"eggs\r\nbread\r\nbuy milk\r\n"
    assert speaker.spoken[-1] == "Done. I have added buy milk to the end of Shopping List.txt."


def test_misheard_file_name_is_asked_about(writer: Assistant, shopping: Path, speaker: Any) -> None:
    writer.submit("add buy milk to my shoping lest", "typed")
    wait_for(
        lambda: writer.confirmer.pending and bool(speaker.spoken) and "yes" in speaker.spoken[-1]
    )
    assert (
        "did you mean: add the words: buy milk, to the end of Shopping List.txt?"
        in speaker.spoken[-1]
    )
    writer.submit("yes", "typed")
    writer.wait_idle()
    assert shopping.read_bytes().endswith(b"buy milk\r\n")


def test_only_text_files_get_words(writing: Allowlist, home: Path) -> None:
    (home / "Documents" / "Letter.docx").write_bytes(b"PK")
    decision = Policy(writing).evaluate(AddText(action="add_text", name="letter", text="hi"))
    assert decision.denied
    assert (home / "Documents" / "Letter.docx").read_bytes() == b"PK"


@pytest.mark.parametrize("text", ["", "   ", "line one\nline two", "bell\x07"])
def test_odd_text_is_refused(writing: Allowlist, shopping: Path, text: str) -> None:
    decision = Policy(writing).evaluate(AddText(action="add_text", name="shopping list", text=text))
    assert decision.denied


# ---- always asked, never invented ----------------------------------------------------------------


def test_writing_always_needs_a_yes(writing: Allowlist, shopping: Path) -> None:
    policy = Policy(writing)  # risky_actions in the file do not list them
    for intent in (
        CreateFolder(action="create_folder", subpath="New"),
        CreateFile(action="create_file", name="new"),
        AddText(action="add_text", name="shopping list", text="tea"),
    ):
        assert policy.evaluate(intent).outcome is Outcome.CONFIRM


def test_off_by_default(allowlist: Allowlist, shopping: Path) -> None:
    policy = Policy(allowlist)
    assert policy.evaluate(CreateFolder(action="create_folder", subpath="New")).denied
    assert policy.evaluate(CreateFile(action="create_file", name="new")).denied
    assert policy.evaluate(AddText(action="add_text", name="shopping list", text="x")).denied


def test_words_must_have_been_said() -> None:
    said = "add buy milk to my shopping list"
    assert grounded(AddText(action="add_text", name="shopping list", text="buy milk"), said)
    # The model cannot slip in words of its own.
    assert not grounded(
        AddText(action="add_text", name="shopping list", text="buy milk and delete"), said
    )
    assert not grounded(CreateFolder(action="create_folder", subpath="Secrets"), "make a folder")


def test_rules(writing: Allowlist) -> None:
    rules = RuleIntentSource(writing)
    assert rules.parse("make a folder called Receipts in Documents") == CreateFolder(
        action="create_folder", root="Documents", subpath="Receipts"
    )
    assert rules.parse("create a folder called 2027 inside Invoices") == CreateFolder(
        action="create_folder", root="", subpath="Invoices\\2027"
    )
    assert rules.parse("create a file called ideas saying call mum") == CreateFile(
        action="create_file", name="ideas", text="call mum"
    )
    assert rules.parse("add tea to my shopping list") == AddText(
        action="add_text", name="shopping list", text="tea"
    )


def test_deleting_is_still_refused(writer: Assistant, shopping: Path) -> None:
    reply = writer.handle("delete my shopping list")
    assert shopping.exists()
    assert "cannot" in reply.casefold()


def test_prompt_mentions_writing_only_when_on(allowlist: Allowlist, writing: Allowlist) -> None:
    assert "create_folder" not in build_system_prompt(allowlist)
    assert "create_folder" in build_system_prompt(writing)
    assert "add_text" in build_system_prompt(writing)


class Model:
    """Stands in for the language model, returning a fixed reply."""

    def __init__(self, intent: Any) -> None:
        self.intent = intent

    def parse(self, text: str) -> Any:
        return self.intent

    def cancel(self) -> None:
        return None


def test_words_the_model_added_are_dropped(
    make_assistant: Any, writing: Allowlist, shopping: Path, speaker: Any
) -> None:
    invented = AddText(action="add_text", name="shopping list", text="buy tomatoes")
    assistant: Assistant = make_assistant(
        allowlist=writing, intents=Model(invented), confirm_timeout=5
    )
    assistant.start_worker()
    ask_and_answer(assistant, "put tomatoes on my shopping list", "yes")
    assert shopping.read_bytes().endswith(b"bread\r\ntomatoes\r\n")


def test_file_name_is_not_written_as_its_contents(
    make_assistant: Any, writing: Allowlist, home: Path
) -> None:
    echoed = CreateFile(action="create_file", root="Documents", name="groceries", text="groceries")
    assistant: Assistant = make_assistant(
        allowlist=writing, intents=Model(echoed), confirm_timeout=5
    )
    assistant.start_worker()
    ask_and_answer(assistant, "I want to create a new text file called groceries", "yes")
    assert (home / "Documents" / "Groceries.txt").read_bytes() == b""
