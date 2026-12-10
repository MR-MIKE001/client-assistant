"""Any website (D47), documents opened to read or edit (D48), and saying what was done."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant
from assistant.brain.prompts import build_system_prompt
from assistant.brain.quick import RuleIntentSource, grounded
from assistant.brain.schemas import OpenFile, OpenUrl
from assistant.config import Allowlist, Files, Websites
from assistant.safety.policy import Outcome, Policy, check_url


def wait_for(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "condition was not met in time"
        time.sleep(0.005)


def with_sites(allowlist: Allowlist, **values: Any) -> Allowlist:
    sites = allowlist.websites.model_dump() | values
    return allowlist.model_copy(update={"websites": Websites.model_validate(sites)})


# ---- D47: any website --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    ["https://youtube.com", "https://www.bbc.co.uk/news", "https://en.wikipedia.org/wiki/Lagos"],
)
def test_any_site_opens_when_allowed(allowlist: Allowlist, url: str) -> None:
    safe, _ = check_url(url, with_sites(allowlist, allow_any=True))
    assert safe == url


def test_any_site_is_off_by_default(allowlist: Allowlist) -> None:
    with pytest.raises(ValueError):
        check_url("https://youtube.com", allowlist)


@pytest.mark.parametrize(
    "url",
    [
        "http://youtube.com",  # not https
        "https://user:pw@youtube.com",  # credentials
        "https://192.168.1.1",  # an IP address
        "https://127.0.0.1",
        "https://localhost",
        "https://printer.local",
        "https://router.home",
        "https://intranet",  # one-label local name
        "https://youtube.com:8080",  # odd port
        "file:///C:/Windows",
        "javascript:alert(1)",
    ],
)
def test_any_site_keeps_the_address_checks(allowlist: Allowlist, url: str) -> None:
    with pytest.raises(ValueError):
        check_url(url, with_sites(allowlist, allow_any=True))


def test_blocked_domains_win(allowlist: Allowlist) -> None:
    sites = with_sites(
        allowlist, allow_any=True, blocked_domains=["casino.example", "*.casino.example"]
    )
    for url in ("https://casino.example", "https://www.casino.example"):
        with pytest.raises(ValueError):
            check_url(url, sites)
    # A blocked domain wins over the approved list too.
    listed = with_sites(allowlist, blocked_domains=["bank.example"])
    with pytest.raises(ValueError):
        check_url("https://bank.example", listed)


def test_websites_off_still_means_none(allowlist: Allowlist) -> None:
    with pytest.raises(ValueError):
        check_url("https://youtube.com", with_sites(allowlist, allow_any=True, enabled=False))


def test_any_site_by_voice(make_assistant: Any, allowlist: Allowlist, platform: Any) -> None:
    assistant: Assistant = make_assistant(allowlist=with_sites(allowlist, allow_any=True))
    reply = assistant.handle("go to youtube.com")
    assert reply == "Done. I have opened youtube.com in your browser."
    assert platform.calls == [("open_url", "https://youtube.com")]


def test_site_named_without_its_ending_is_asked_about(
    make_assistant: Any, allowlist: Allowlist, platform: Any, speaker: Any
) -> None:
    """The model may fill in ".com"; a guessed address is checked with the person first."""

    class Model:
        def parse(self, text: str) -> OpenUrl:
            return OpenUrl(action="open_url", url="https://youtube.com")

        def cancel(self) -> None:
            return None

    assistant: Assistant = make_assistant(
        allowlist=with_sites(allowlist, allow_any=True), intents=Model(), confirm_timeout=5
    )
    assistant.start_worker()
    assistant.submit("open youtube", "typed")
    wait_for(
        lambda: assistant.confirmer.pending and bool(speaker.spoken) and "yes" in speaker.spoken[-1]
    )
    assert "did you mean: open the website youtube.com?" in speaker.spoken[-1]
    assistant.submit("yes", "typed")
    assistant.wait_idle()
    assert platform.calls == [("open_url", "https://youtube.com")]
    assert speaker.spoken[-1] == "Done. I have opened youtube.com in your browser."


def test_prompt_mentions_any_site_only_when_allowed(allowlist: Allowlist) -> None:
    assert "any other website" not in build_system_prompt(allowlist)
    assert "any other website" in build_system_prompt(with_sites(allowlist, allow_any=True))


# ---- D48: documents ----------------------------------------------------------------------------


@pytest.fixture
def documents(home: Path) -> Path:
    docs = home / "Documents"
    (docs / "Shopping List.txt").write_text("eggs")
    (docs / "Letters").mkdir()
    old = docs / "Letters" / "Letter to Bisi.docx"
    old.write_bytes(b"old")
    os.utime(old, (1_000_000, 1_000_000))
    (docs / "Letters" / "Letter to Bank.docx").write_bytes(b"new")
    (docs / "Budget.xlsm").write_bytes(b"macro")  # runs code: never opened
    (docs / "Tool.exe").write_bytes(b"MZ")
    (home / "Desktop" / "Recipes.rtf").write_text("{}")
    return docs


@pytest.fixture
def files_allowlist(allowlist: Allowlist) -> Allowlist:
    return allowlist.model_copy(update={"files": Files(enabled=True)})


@pytest.fixture
def files_assistant(make_assistant: Any, files_allowlist: Allowlist) -> Assistant:
    assistant: Assistant = make_assistant(allowlist=files_allowlist, confirm_timeout=5)
    assistant.start_worker()
    return assistant


def test_edit_opens_the_document(
    files_assistant: Assistant, documents: Path, platform: Any, speaker: Any
) -> None:
    reply = files_assistant.handle("edit my shopping list")
    assert reply.startswith("Done. I have opened Shopping List.txt. You can read or edit it")
    assert platform.calls == [("open_document", str(documents / "Shopping List.txt"))]


@pytest.mark.parametrize(
    ("said", "file"),
    [
        ("open the recipes document", "Desktop/Recipes.rtf"),
        ("edit letter to bisi", "Documents/Letters/Letter to Bisi.docx"),
        ("edit my letter", "Documents/Letters/Letter to Bank.docx"),  # the newest one
    ],
)
def test_documents_are_found_by_name(
    files_assistant: Assistant, documents: Path, home: Path, platform: Any, said: str, file: str
) -> None:
    files_assistant.handle(said)
    assert platform.calls == [("open_document", os.path.realpath(home / file))]


@pytest.mark.parametrize("said", ["edit budget", "edit tool", "open the tool file"])
def test_programs_and_macro_files_never_open(
    files_assistant: Assistant, documents: Path, platform: Any, said: str
) -> None:
    reply = files_assistant.handle(said)
    assert platform.calls == []
    assert "could not find a document" in reply


def test_misheard_document_is_asked_about(
    files_assistant: Assistant, documents: Path, platform: Any, speaker: Any
) -> None:
    files_assistant.submit("edit my shoping lest", "typed")
    wait_for(
        lambda: (
            files_assistant.confirmer.pending
            and bool(speaker.spoken)
            and "yes" in speaker.spoken[-1]
        )
    )
    assert "did you mean: open the document Shopping List.txt?" in speaker.spoken[-1]
    files_assistant.submit("yes", "typed")
    files_assistant.wait_idle()
    assert platform.calls == [("open_document", str(documents / "Shopping List.txt"))]
    assert speaker.spoken[-1].startswith("Done. I have opened Shopping List.txt.")


def test_files_off_opens_nothing(make_assistant: Any, documents: Path, platform: Any) -> None:
    assistant: Assistant = make_assistant()
    assistant.handle("edit my shopping list")
    assert platform.calls == []
    decision = Policy(assistant.policy.allowlist).evaluate(
        OpenFile(action="open_file", name="shopping list")
    )
    assert decision.outcome is Outcome.DENY and decision.message_key == "deny_file"


def test_a_file_outside_the_folders_is_never_found(
    files_allowlist: Allowlist, home: Path, documents: Path
) -> None:
    (home / "Private" / "Secret.txt").write_text("x")
    decision = Policy(files_allowlist).evaluate(OpenFile(action="open_file", name="secret"))
    assert decision.denied


def test_editing_never_deletes(files_assistant: Assistant, documents: Path, platform: Any) -> None:
    reply = files_assistant.handle("edit and delete my shopping list")
    assert platform.calls == []
    assert "delete" in reply


def test_macro_and_program_types_cannot_be_allowed() -> None:
    for kind in (".exe", ".docm", ".bat", "lnk"):
        with pytest.raises(ValueError):
            Files(enabled=True, types=(kind,))


def test_document_names_must_be_said(files_allowlist: Allowlist) -> None:
    intent = OpenFile(action="open_file", name="Letter to Bank")
    assert grounded(intent, "edit my letter to the bank")
    assert not grounded(intent, "erm, that one")


def test_rules_read_edit_requests(files_allowlist: Allowlist) -> None:
    rules = RuleIntentSource(files_allowlist)
    assert rules.parse("Edit my shopping list.") == OpenFile(
        action="open_file", name="shopping list"
    )
    assert rules.parse("open the budget document") == OpenFile(action="open_file", name="budget")
    assert rules.parse_exact("edit my letter") == OpenFile(action="open_file", name="letter")


def test_prompt_mentions_files_only_when_allowed(
    allowlist: Allowlist, files_allowlist: Allowlist
) -> None:
    assert "open_file" not in build_system_prompt(allowlist).split("Examples:")[0]
    assert "open_file" in build_system_prompt(files_allowlist).split("Examples:")[0]


# ---- every action says what it did -------------------------------------------------------------


def test_every_action_says_it_was_done(
    files_assistant: Assistant, documents: Path, messages: Any
) -> None:
    assert files_assistant.handle("open Documents") == "Done. I have opened the Documents folder."
    assert files_assistant.handle("open notepad") == "Done. I have opened Notepad."
    assert files_assistant.handle("go to gov.ng") == "Done. I have opened gov.ng in your browser."
    assert files_assistant.handle("edit shopping list").startswith("Done. I have opened")


def test_spoken_document_names_match_loosely(files_allowlist: Allowlist, documents: Path) -> None:
    (documents / "Budget.xlsx").write_bytes(b"x")
    policy = Policy(files_allowlist)
    for said, name in [
        ("letter to the bank", "Letter to Bank.docx"),
        ("budget spreadsheet", "Budget.xlsx"),
    ]:
        decision = policy.evaluate(OpenFile(action="open_file", name=said))
        assert decision.display_name == name, said


@pytest.mark.parametrize(
    ("said", "url"),
    [("youtube", "https://youtube.com"), ("bbc", "https://www.bbc.co.uk"),
     ("gmail", "https://mail.google.com")],
)  # fmt: skip
def test_an_app_that_is_a_website_is_offered_as_one(
    allowlist: Allowlist, said: str, url: str
) -> None:
    from assistant.brain.schemas import OpenApp

    policy = Policy(with_sites(allowlist, allow_any=True))
    intent = OpenApp(action="open_app", name=said)
    assert policy.evaluate(intent).message_key == "deny_app"
    assert policy.suggest(intent) == OpenUrl(action="open_url", url=url)
    # Without "any website", nothing is offered.
    assert Policy(allowlist).suggest(intent) is None


def test_an_unknown_app_is_never_guessed_as_a_website(allowlist: Allowlist) -> None:
    from assistant.brain.schemas import OpenApp

    policy = Policy(with_sites(allowlist, allow_any=True))
    assert policy.suggest(OpenApp(action="open_app", name="speling helper")) is None
