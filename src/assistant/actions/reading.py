"""D56: the words of a document, read aloud a part at a time.

Only reads. Text files are decoded; Word (.docx) and OpenDocument (.odt) files are zip archives
whose text is taken from their XML; .rtf has its formatting codes removed; PDF text is taken
with pypdf (D62). Nothing is run and nothing is written.
"""

from __future__ import annotations

import html
import re
import threading
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

MAX_FILE_BYTES = 20 * 1024 * 1024  # larger files are not read aloud
MAX_TEXT_CHARS = 300_000  # about five hours of speech
PART_CHARS = 900  # about a minute of speech per part


class Unreadable(Exception):
    """The file cannot be read aloud (too big, damaged, or a kind not supported)."""


def extract_text(path: Path) -> str:
    """The plain words of a document, with paragraphs on their own lines."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise Unreadable("too big")
    suffix = path.suffix.lower()
    try:
        if suffix in (".txt", ".md", ".csv"):
            text = _decode(path.read_bytes())
            if suffix == ".md":
                text = re.sub(r"^\s{0,3}(#{1,6}|[-*+]|\d+\.)\s+", "", text, flags=re.M)
                text = re.sub(r"[*_`]{1,3}([^*_`]+)[*_`]{1,3}", r"\1", text)
            if suffix == ".csv":
                text = text.replace(",", ", ")
        elif suffix == ".docx":
            text = _xml_text(path, "word/document.xml", r"</w:p>|<w:br/>|<w:tab/>")
        elif suffix == ".odt":
            text = _xml_text(path, "content.xml", r"</text:p>|</text:h>|<text:line-break/>")
        elif suffix == ".rtf":
            text = _rtf_text(_decode(path.read_bytes()))
        elif suffix == ".pdf":
            text = _pdf_text(path)
        else:
            raise Unreadable(suffix)
    except (OSError, zipfile.BadZipFile, KeyError, UnicodeError) as exc:
        raise Unreadable(str(exc)) from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\u00a0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:MAX_TEXT_CHARS]


def _decode(data: bytes) -> str:
    """Text files from Notepad: UTF-16 with a byte-order mark, UTF-8, or the Windows code page."""
    encodings = ["utf-16"] if data[:2] in (b"\xff\xfe", b"\xfe\xff") else []
    for encoding in [*encodings, "utf-8-sig", "cp1252"]:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _xml_text(path: Path, member: str, breaks: str) -> str:
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(member)
        if info.file_size > MAX_FILE_BYTES * 5:  # a zip bomb is not unpacked
            raise Unreadable("too big")
        xml = archive.read(member).decode("utf-8", errors="replace")
    xml = re.sub(breaks, "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


MAX_PDF_PAGES = 300


def _pdf_text(path: Path) -> str:
    """D62: the text of a PDF, page by page. A scanned PDF (pictures of pages) has none."""
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted and not reader.decrypt(""):
            raise Unreadable("locked with a password")
        pages: list[str] = []
        size = 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            words = page.extract_text() or ""
            pages.append(words)
            size += len(words)
            if size > MAX_TEXT_CHARS:
                break
    except Unreadable:
        raise
    except Exception as exc:  # pypdf raises many kinds for damaged files
        raise Unreadable(str(exc)) from exc
    # PDF lines end at the page edge, not at the end of a sentence: join them back up.
    text = "\n".join(pages)
    return re.sub(r"(?<![.:;!?])\n(?=[a-z])", " ", text)


def _rtf_text(rtf: str) -> str:
    text = re.sub(r"\{\\\*[^{}]*\}", "", rtf)  # hidden groups
    text = re.sub(
        r"\{\\(?:fonttbl|colortbl|stylesheet|info)[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", "", text
    )
    text = re.sub(r"\\par[d]?\b ?", "\n", text)
    text = re.sub(r"\\'([0-9a-f]{2})", lambda m: bytes.fromhex(m.group(1)).decode("cp1252"), text)
    text = re.sub(r"\\[a-z]+-?\d* ?", "", text)
    return text.replace("{", "").replace("}", "").replace("\\", "")


def split_parts(text: str, size: int = PART_CHARS) -> list[str]:
    """Parts of about ``size`` characters, ending at a sentence or line where possible."""
    parts: list[str] = []
    rest = text.strip()
    while rest:
        if len(rest) <= size:
            parts.append(rest)
            break
        window = rest[: size + 1]
        cut = max(window.rfind(". "), window.rfind("\n"), window.rfind("? "), window.rfind("! "))
        if cut < size // 3:
            cut = window.rfind(" ")
        cut = cut + 1 if cut > 0 else size
        parts.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    return parts


@dataclass
class Reader:
    """Remembers which part of which document comes next, for "read more"."""

    name: str = ""
    parts: list[str] = field(default_factory=list)
    next_part: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def start(self, name: str, text: str) -> list[str]:
        with self._lock:
            self.name, self.parts, self.next_part = name, split_parts(text), 0
            return self.parts

    def take(self) -> tuple[str, int, int] | None:
        """(the next part, its number from 1, how many there are), or None at the end."""
        with self._lock:
            if self.next_part >= len(self.parts):
                return None
            self.next_part += 1
            return self.parts[self.next_part - 1], self.next_part, len(self.parts)
