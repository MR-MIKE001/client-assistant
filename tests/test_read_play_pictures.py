"""D56: read documents aloud, play songs and videos, open pictures."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest

from assistant.actions.reading import Reader, extract_text, split_parts
from assistant.app import Assistant
from assistant.brain.prompts import build_system_prompt
from assistant.brain.quick import RuleIntentSource, grounded
from assistant.brain.schemas import OpenFile, ReadFile, Simple
from assistant.config import Allowlist, Files
from assistant.safety.policy import Policy


@pytest.fixture
def files_on(allowlist: Allowlist) -> Allowlist:
    return allowlist.model_copy(update={"files": Files(enabled=True)})


@pytest.fixture
def reader(make_assistant: Any, files_on: Allowlist) -> Assistant:
    assistant: Assistant = make_assistant(allowlist=files_on)
    return assistant


def make_docx(path: Path, paragraphs: list[str]) -> None:
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    xml = (
        '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/'
        f'wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", xml)


def make_pdf(path: Path, pages: list[list[str]]) -> None:
    """A small real PDF: one text line per entry, built by hand with a correct xref table."""
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", ""]
    kids = []
    for lines in pages:
        content = "BT /F1 12 Tf 72 720 Td 14 TL " + " ".join(f"({line}) '" for line in lines)
        content += " ET"
        objects.append(f"<< /Length {len(content)} >>\nstream\n{content}\nendstream")
        stream = len(objects)
        objects.append(
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            "/Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> "
            f">> >> /Contents {stream} 0 R >>"
        )
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF"
    out += trailer.encode()
    path.write_bytes(out)


@pytest.fixture
def library(home: Path) -> Path:
    docs = home / "Documents"
    (docs / "Shopping List.txt").write_text("eggs\nbread\nmilk")
    make_docx(
        docs / "Letter to Bank.docx", ["Dear Sir,", "I am writing about my account &amp; card."]
    )
    (docs / "Notes.rtf").write_text(
        r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 Hello \b world\b0\par Bye}"
    )
    (docs / "Unicode.txt").write_bytes("Café menu".encode("utf-16"))
    (docs / "Broken.pdf").write_bytes(b"%PDF-1.4")
    make_pdf(
        docs / "Report.pdf",
        [["Annual report", "Sales went up this year"], ["Page two", "thanks everyone"]],
    )
    (docs / "Budget.xlsx").write_bytes(b"PK")
    (docs / "Long.txt").write_text(" ".join(f"Sentence number {i}." for i in range(300)))
    (home / "Desktop" / "Beach.jpg").write_bytes(b"\xff\xd8")
    (home / "Downloads" / "Music").mkdir(exist_ok=True)
    (home / "Downloads" / "Music" / "Calm Down.mp3").write_bytes(b"ID3")
    return docs


# ---- the words of a document -------------------------------------------------------------------


def test_text_word_rtf_and_utf16_are_read(library: Path) -> None:
    assert extract_text(library / "Shopping List.txt") == "eggs\nbread\nmilk"
    assert extract_text(library / "Letter to Bank.docx") == (
        "Dear Sir,\nI am writing about my account & card."
    )
    assert extract_text(library / "Notes.rtf") == "Hello world\nBye"
    assert extract_text(library / "Unicode.txt") == "Café menu"


def test_parts_end_at_sentences() -> None:
    text = " ".join(f"Sentence number {i}." for i in range(300))
    parts = split_parts(text, size=200)
    assert len(parts) > 5
    assert all(part.endswith(".") for part in parts)
    assert " ".join(parts) == text


# ---- reading aloud -----------------------------------------------------------------------------


def test_short_document_is_read_whole(reader: Assistant, library: Path) -> None:
    reply = reader.handle("read my shopping list")
    assert (
        reply
        == "Reading Shopping List.txt. eggs\nbread\nmilk That is the end of Shopping List.txt."
    )


def test_word_letter_is_read(reader: Assistant, library: Path) -> None:
    assert "I am writing about my account & card." in reader.handle("read the letter to the bank")


def test_long_document_is_read_in_parts(reader: Assistant, library: Path) -> None:
    first = reader.handle("read long to me")
    assert first.startswith("Reading Long.txt. Sentence number 0.")
    assert "That was part 1 of" in first and "Say read more to go on" in first
    second = reader.handle("read more")
    assert second.startswith("Sentence number") and "That was part 2 of" in second
    for _ in range(20):
        last = reader.handle("carry on")
        if "That is the end of Long.txt." in last:
            break
    assert "Sentence number 299." in last
    assert reader.handle("read more") == "That is the end of Long.txt."


def test_read_more_with_nothing_open(reader: Assistant) -> None:
    assert reader.handle("read more").startswith("I am not reading a document now.")


def test_spreadsheet_is_not_read_but_can_be_opened(reader: Assistant, library: Path) -> None:
    assert reader.handle("read my budget").startswith("I cannot read Budget.xlsx aloud.")


def test_pdf_text_is_read(library: Path) -> None:
    text = extract_text(library / "Report.pdf")
    assert "Annual report" in text and "Sales went up this year" in text
    assert text.index("Annual report") < text.index("Page two")


def test_pdf_is_read_aloud(reader: Assistant, library: Path) -> None:
    reply = reader.handle("read my report")
    assert reply.startswith("Reading Report.pdf.") and "Sales went up this year" in reply


def test_damaged_pdf_is_reported(reader: Assistant, library: Path) -> None:
    assert reader.handle("read broken").startswith("Sorry, I could not read Broken.pdf.")


def test_pdf_without_words_is_explained(reader: Assistant, library: Path) -> None:
    make_pdf(library / "Scan.pdf", [[]])
    assert "pictures of pages" in reader.handle("read scan")


def test_reading_changes_nothing(reader: Assistant, library: Path) -> None:
    before = (library / "Shopping List.txt").read_bytes()
    reader.handle("read my shopping list")
    assert (library / "Shopping List.txt").read_bytes() == before


def test_reading_is_off_with_files_off(make_assistant: Any, library: Path) -> None:
    assistant: Assistant = make_assistant()
    assert not assistant.handle("read my shopping list").startswith("Reading")


def test_reader_parts_are_counted() -> None:
    reading = Reader()
    reading.start("x", "One. Two.")
    assert reading.take() == ("One. Two.", 1, 1)
    assert reading.take() is None


# ---- songs, videos and pictures ----------------------------------------------------------------


def test_song_is_played(reader: Assistant, library: Path, home: Path, platform: Any) -> None:
    reply = reader.handle("play my song calm down")
    assert reply == "Done. I am playing Calm Down.mp3 in your media player."
    assert platform.calls == [
        ("open_document", str(home / "Downloads" / "Music" / "Calm Down.mp3"))
    ]


def test_song_named_with_its_singer(reader: Assistant, library: Path, platform: Any) -> None:
    reply = reader.handle("play calm down by rema")
    assert reply == "Done. I am playing Calm Down.mp3 in your media player."


def test_picture_is_opened(reader: Assistant, library: Path, home: Path, platform: Any) -> None:
    reply = reader.handle("open the picture of the beach")
    assert reply == "Done. I have opened the picture Beach.jpg."
    assert platform.calls == [("open_document", str(home / "Desktop" / "Beach.jpg"))]


def test_show_photo(reader: Assistant, library: Path, platform: Any) -> None:
    reader.handle("show me the beach photo")
    assert platform.calls and platform.calls[0][1].endswith("Beach.jpg")


def test_first_image_is_the_newest(reader: Assistant, home: Path, platform: Any) -> None:
    """D57: "the first image" names no picture: the newest one opens, and its name is said."""
    import os

    pictures = home / "Desktop"
    (pictures / "Old.jpg").write_bytes(b"\xff\xd8")
    (pictures / "New.png").write_bytes(b"\x89PNG")
    os.utime(pictures / "Old.jpg", (1_000_000, 1_000_000))
    reply = reader.handle("Open the first image in my system.")
    assert reply == "Done. I have opened the picture New.png."
    assert reader.handle("open the oldest picture") == "Done. I have opened the picture Old.jpg."


def test_latest_video_and_song(reader: Assistant, library: Path, home: Path) -> None:
    (home / "Documents" / "Wedding.mp4").write_bytes(b"\x00")
    assert reader.handle("play the latest video") == (
        "Done. I am playing Wedding.mp4 in your media player."
    )
    assert reader.handle("play my last song") == (
        "Done. I am playing Calm Down.mp3 in your media player."
    )


def test_latest_with_a_name(reader: Assistant, library: Path, home: Path) -> None:
    (home / "Documents" / "Wedding.mp4").write_bytes(b"\x00")
    (home / "Documents" / "Holiday.mp4").write_bytes(b"\x00")
    assert "Wedding.mp4" in reader.handle("play the latest video of the wedding")


# ---- rules, grounding, prompt ------------------------------------------------------------------


def test_rules(files_on: Allowlist) -> None:
    rules = RuleIntentSource(files_on)
    assert rules.parse("Read my shopping list to me.") == ReadFile(
        action="read_file", name="shopping list"
    )
    assert rules.parse("read more") == Simple(action="read_more")
    assert rules.parse("continue reading") == Simple(action="read_more")
    assert rules.parse("play the song calm down") == OpenFile(action="open_file", name="calm down")
    assert rules.parse("open the photo of mum") == OpenFile(action="open_file", name="mum")
    assert rules.parse("Open the first image in my system.") == OpenFile(
        action="open_file", name="first image in my system"
    )
    assert rules.parse("play my latest video") == OpenFile(action="open_file", name="latest video")


def test_read_name_must_be_said() -> None:
    intent = ReadFile(action="read_file", name="shopping list")
    assert grounded(intent, "read my shopping list")
    assert not grounded(intent, "read that one")


def test_misheard_document_to_read(files_on: Allowlist, library: Path) -> None:
    policy = Policy(files_on)
    assert policy.suggest(ReadFile(action="read_file", name="shoping lest")) == ReadFile(
        action="read_file", name="Shopping List"
    )


def test_prompt_mentions_reading(allowlist: Allowlist, files_on: Allowlist) -> None:
    assert "read_file" not in build_system_prompt(allowlist)
    assert "read_file" in build_system_prompt(files_on)
