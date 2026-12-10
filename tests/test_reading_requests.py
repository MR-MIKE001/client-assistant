"""D64: the client's own requests from a session: the name in front, untidy read requests, and
questions the model answered with the long "what I can do" list."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant
from assistant.brain.quick import asks_status, read_name
from assistant.brain.schemas import Simple
from assistant.config import Allowlist, Files
from test_read_play_pictures import make_pdf


@pytest.fixture
def bot(make_assistant: Any, allowlist: Allowlist, home: Path) -> Assistant:
    allow = allowlist.model_copy(update={"files": Files(enabled=True)})
    make_pdf(
        home / "Downloads" / "The Zara AI Interview Playbook.pdf",
        [["gic Guide for micro1 Content Writer", "The Zara Algorithm"]],
    )
    assistant: Assistant = make_assistant(allowlist=allow)
    assistant.set_names(assistant_name="bot")
    return assistant


def test_read_out_the_playbook(bot: Assistant) -> None:
    assert bot.handle("Read out the playbook for me.").startswith(
        "Reading The Zara AI Interview Playbook.pdf."
    )


@pytest.mark.parametrize(
    "said",
    [
        "But, read out the playbook for me.",  # the name "bot", heard as "But"
        "Bot, read out the playbook for me.",
        "Read out the playbook for me, read it out.",
    ],
)
def test_untidy_read_requests(bot: Assistant, said: str) -> None:
    assert bot.handle(said).startswith("Reading The Zara AI Interview Playbook.pdf.")


@pytest.mark.parametrize("said", ["Read out the", "read it out", "read the document", "read"])
def test_read_after_opening_reads_what_is_open(bot: Assistant, said: str) -> None:
    bot.handle("edit ZARA AI Interview Playbook")
    assert bot.handle(said).startswith("Reading The Zara AI Interview Playbook")


def test_read_the_playbook_after_opening_it(bot: Assistant, platform: Any) -> None:
    bot.handle("edit ZARA AI Interview Playbook")
    assert bot.handle("read the playbook").startswith("Reading The Zara AI Interview Playbook")


def test_the_name_alone_is_still_a_greeting(bot: Assistant) -> None:
    assert bot.handle("Bot.").startswith("Hello, Ada.")


@pytest.mark.parametrize(
    ("name", "clean"),
    [
        ("playbook for me, read it", "playbook"),
        ("playbook for me", "playbook"),
        ("shopping list out loud please", "shopping list"),
        ("letter to bank", "letter to bank"),
    ],
)
def test_read_names_are_cleaned(name: str, clean: str) -> None:
    assert read_name(name) == clean


class _StatusModel:
    """A model that answers "status" to everything, as the small model sometimes does."""

    def parse(self, text: str) -> Simple:
        return Simple(action="status")

    def cancel(self) -> None:
        return None


@pytest.mark.parametrize("said", ["Why can't you connect?", "Get the touch system network."])
def test_a_question_is_not_answered_with_the_long_list(make_assistant: Any, said: str) -> None:
    assistant: Assistant = make_assistant(intents=_StatusModel())
    assert assistant.handle(said) == (
        "Sorry, I cannot answer that. To hear what I can do, say: what can you do."
    )


@pytest.mark.parametrize("said", ["what can you do", "help me", "what do I say to you"])
def test_asking_what_it_can_do_still_gets_the_list(make_assistant: Any, said: str) -> None:
    assert asks_status(said)
    assistant: Assistant = make_assistant(intents=_StatusModel())
    assert "I can open folders" in assistant.handle(said)


def test_the_list_mentions_pdf_and_has_spaces(make_assistant: Any, allowlist: Allowlist) -> None:
    allow = allowlist.model_copy(update={"files": Files(enabled=True)})
    reply = make_assistant(allowlist=allow).handle("what can you do")
    assert "PDF" in reply and ".I" not in reply


# ---- D65: "open" a document while the model is still loading -----------------------------------


@pytest.mark.parametrize(
    "said",
    [
        "Open the ZARA AI Interview.",
        "But, Open the ZARA AI Interview Playbook.pdf for me.",
        "open the zara playbook",
    ],
)
def test_open_a_document_with_the_rules_alone(bot: Assistant, platform: Any, said: str) -> None:
    reply = bot.handle(said)
    assert reply.startswith("Done. I have opened The Zara AI Interview Playbook.pdf.")
    assert platform.calls[-1][0] == "open_document"


def test_an_app_is_still_an_app(bot: Assistant, platform: Any) -> None:
    assert bot.handle("open calculator").startswith("Done. I have opened Calculator")


def test_an_unknown_name_is_still_refused(bot: Assistant) -> None:
    assert bot.handle("open the flying saucer") == "I cannot open that app."
