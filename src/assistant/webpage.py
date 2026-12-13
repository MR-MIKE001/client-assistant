"""D62: a website's words, to read aloud or describe. Only reads.

The page is downloaded once with a plain GET: no cookies, no sign-in, no scripts run, nothing on
it is clicked or sent. Every address, including each redirect, passes the same check as opening a
site, and the name must not lead to this computer or the local network.
"""

from __future__ import annotations

import html
import ipaddress
import re
import socket
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlsplit

MAX_PAGE_BYTES = 2 * 1024 * 1024
FETCH_TIMEOUT_S = 15.0
MAX_REDIRECTS = 5
# A plain browser name: nothing about the person or this program is sent.
_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
_PAGE_TYPES = ("text/html", "application/xhtml+xml", "text/plain")


class PageError(Exception):
    """The page could not be fetched. ``kind``: blocked, unreachable, not_page."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind


# ---- fetching ----------------------------------------------------------------------------------


def _public_address(host: str) -> None:
    """Refuse a name that leads to this computer or the local network."""
    try:
        found = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise PageError("unreachable", str(exc)) from exc
    for *_, address in found:
        ip = ipaddress.ip_address(str(address[0]).split("%")[0])
        if not ip.is_global:
            raise PageError("blocked", f"{host} is not on the internet")


class _Redirects(urllib.request.HTTPRedirectHandler):
    max_redirections = MAX_REDIRECTS

    def __init__(self, check: Callable[[str], str]) -> None:
        super().__init__()
        self._check = check

    def redirect_request(
        self, req: urllib.request.Request, fp: Any, code: int, msg: str, headers: Any, newurl: str
    ) -> urllib.request.Request | None:
        safe = _checked(newurl, self._check)
        return super().redirect_request(req, fp, code, msg, headers, safe)


def _checked(url: str, check: Callable[[str], str]) -> str:
    try:
        safe = check(url)
    except ValueError as exc:
        raise PageError("blocked", str(exc)) from exc
    _public_address(urlsplit(safe).hostname or "")
    return safe


def fetch_page(url: str, check: Callable[[str], str]) -> tuple[str, str, bool]:
    """(final address, the page's text, whether it is plain text rather than HTML)."""
    safe = _checked(url, check)
    opener = urllib.request.build_opener(_Redirects(check))
    request = urllib.request.Request(  # noqa: S310 - https only, checked above
        safe,
        headers={
            "User-Agent": _USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
            "Accept-Language": "en-GB,en;q=0.8",
        },
    )
    try:
        with opener.open(request, timeout=FETCH_TIMEOUT_S) as response:
            final = response.geturl()
            kind = response.headers.get_content_type()
            if kind not in _PAGE_TYPES:
                raise PageError("not_page", kind)
            data = response.read(MAX_PAGE_BYTES)
            charset = response.headers.get_content_charset()
    except PageError:
        raise
    except urllib.error.HTTPError as exc:
        raise PageError("unreachable", f"HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, PageError):
            raise reason from exc
        raise PageError("unreachable", str(reason)) from exc
    return final, _decode(data, charset), kind == "text/plain"


def _decode(data: bytes, charset: str | None) -> str:
    if not charset:
        meta = re.search(rb"""<meta[^>]+charset=["']?([A-Za-z0-9_\-]+)""", data[:4096], re.I)
        charset = meta.group(1).decode("ascii") if meta else "utf-8"
    try:
        return data.decode(charset, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


# ---- understanding the page --------------------------------------------------------------------


@dataclass
class PageInfo:
    title: str = ""
    description: str = ""
    headings: list[str] = field(default_factory=list)
    text: str = ""
    links: int = 0
    images: int = 0
    image_names: list[str] = field(default_factory=list)  # the alt text of described pictures
    forms: int = 0
    fields: int = 0
    buttons: int = 0
    passwords: int = 0  # D67: a password box means a sign-in page

    @property
    def summary(self) -> str:
        """The page's own description, or its first real paragraph."""
        if len(self.description) >= 30:
            return self.description
        for line in self.text.splitlines():
            if len(line) >= 80 and line.count(" ") >= 10:
                return line
        return self.description


_SKIP = {"script", "style", "noscript", "template", "svg", "iframe", "object", "select"}
# Menus and page edges. Kept when inside the main part, where a header is the article's own.
_CHROME = {"nav", "header", "footer", "aside", "dialog"}
_BLOCKS = {
    "p", "div", "li", "ul", "ol", "br", "tr", "table", "section", "article", "main", "blockquote",
    "pre", "dd", "dt", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "address",
}  # fmt: skip
_VOID = {
    "br",
    "hr",
    "img",
    "input",
    "meta",
    "link",
    "area",
    "base",
    "col",
    "embed",
    "source",
    "wbr",
}
_FIELD_TYPES = {"hidden", "submit", "button", "reset", "image"}
# Parts of a page that are not its content: menus, contents lists, cookie notices, share buttons.
_HIDE_ROLES = {"navigation", "banner", "contentinfo", "complementary", "search", "dialog", "menu"}
_HIDE_NAMES = frozenset(
    [
        "nav",
        "navbar",
        "navigation",
        "menu",
        "dropdown",
        "toc",
        "sidebar",
        "cookie",
        "cookies",
        "consent",
        "breadcrumb",
        "breadcrumbs",
        "share",
        "social",
        "advert",
        "adverts",
        "advertisement",
        "ads",
        "banner",
        "popup",
        "modal",
        "hatnote",
        "noprint",
        "editsection",
        "langlinks",
        "interlanguage",
        "newsletter",
        "skiplink",
        "infobox",
        "navbox",
        "appearance",
        "pinnable",
    ]
)
_UI_PICTURE = re.compile(r"\b(?:icon|logo|button|spacer|avatar|arrow|loading)\b", re.I)


class _Region:
    """An element and everything inside it, followed through nested elements of the same tag."""

    def __init__(self) -> None:
        self.tag = ""
        self.depth = 0

    @property
    def active(self) -> bool:
        return bool(self.tag)

    def begin(self, tag: str) -> None:
        if not self.tag:
            self.tag, self.depth = tag, 1

    def opened(self, tag: str) -> None:
        if self.tag == tag:
            self.depth += 1

    def closed(self, tag: str) -> None:
        if self.tag == tag:
            self.depth -= 1
            if self.depth <= 0:
                self.tag = ""


class _Parser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.info = PageInfo()
        self._skip = 0
        self._chrome = 0
        self._main = 0
        self._hidden = _Region()
        self._role_main = _Region()
        self._in_title = False
        self._title: list[str] = []
        self._heading: list[str] | None = None
        self._all: list[str] = []
        self._main_text: list[str] = []
        self._og_title = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = {name: (value or "") for name, value in attrs}
        if tag == "title":  # the page's own; a logo (svg) may have a title too
            self._in_title = not self._title and not self._skip
            return
        if tag == "meta":
            key = (attr.get("name") or attr.get("property") or "").casefold()
            if key in ("description", "og:description") and not self.info.description:
                self.info.description = _clean(attr.get("content", ""))
            elif key == "og:title":
                self._og_title = _clean(attr.get("content", ""))
            return
        if tag in _SKIP:
            self._skip += tag not in _VOID
            return
        if tag not in _VOID:
            self._hidden.opened(tag)
            self._role_main.opened(tag)
            if not self._hidden.active and tag not in ("html", "body", "main") and _hides(attr):
                self._hidden.begin(tag)
            if attr.get("role") == "main":
                self._role_main.begin(tag)
        if tag == "a" and attr.get("href"):
            self.info.links += 1
        elif tag == "img":
            self.info.images += 1
            alt = _clean(attr.get("alt", ""))
            if (
                alt
                and self._visible
                and alt not in self.info.image_names
                and not _UI_PICTURE.search(alt)
                and len(self.info.image_names) < 20
            ):
                self.info.image_names.append(alt)
        elif tag == "form":
            self.info.forms += 1
        elif tag in ("input", "textarea") and attr.get("type", "").casefold() not in _FIELD_TYPES:
            self.info.fields += 1
            if attr.get("type", "").casefold() == "password":
                self.info.passwords += 1
        elif tag == "button" or (tag == "input" and attr.get("type", "").casefold() == "submit"):
            self.info.buttons += 1
        if tag in _VOID:
            if tag in _BLOCKS:
                self._add("\n")
            return
        if tag in _CHROME:
            self._chrome += 1
        if tag in ("main", "article"):
            self._main += 1
        if tag in ("h1", "h2", "h3") and self._visible and self._heading is None:
            self._heading = []
        if tag in _BLOCKS:
            self._add("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            return
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if tag in _CHROME:
            self._chrome = max(0, self._chrome - 1)
        if tag in ("main", "article"):
            self._main = max(0, self._main - 1)
        self._hidden.closed(tag)
        self._role_main.closed(tag)
        if tag in ("h1", "h2", "h3") and self._heading is not None:
            heading = _clean("".join(self._heading))
            if heading and heading not in self.info.headings and len(self.info.headings) < 30:
                self.info.headings.append(heading)
            self._heading = None
        if tag in _BLOCKS:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title.append(data)
            return
        if self._skip:
            return
        if not self._visible:
            return
        if self._heading is not None:
            self._heading.append(data)
        self._add(data)

    @property
    def _in_main(self) -> bool:
        return bool(self._main) or self._role_main.active

    @property
    def _visible(self) -> bool:
        return not self._hidden.active and (not self._chrome or self._in_main)

    def _add(self, text: str) -> None:
        self._all.append(text)
        if self._in_main:
            self._main_text.append(text)

    def result(self) -> PageInfo:
        info = self.info
        info.title = _clean("".join(self._title)) or self._og_title
        keep = set(info.headings)
        main = _lines("".join(self._main_text), keep)
        everything = _lines("".join(self._all), keep)
        info.text = main if len(main) >= 200 else everything
        return info


def _hides(attr: dict[str, str]) -> bool:
    """Hidden from everyone, or a menu or notice rather than the page's content."""
    if "hidden" in attr or attr.get("aria-hidden", "").casefold() == "true":
        return True
    if re.search(r"display\s*:\s*none", attr.get("style", ""), re.I):
        return True
    if attr.get("role", "").casefold() in _HIDE_ROLES:
        return True
    return any(_menu_name(name) for name in f"{attr.get('class', '')} {attr.get('id', '')}".split())


def _menu_name(name: str) -> bool:
    """ "site-nav", "cookie-banner", "share-buttons", "toc": a menu or notice. A long page-wide
    name such as "vector-feature-main-menu-pinned" is not."""
    parts = [part for part in re.split(r"[-_]+", name.casefold()) if part]
    if not parts:
        return False
    return parts[-1] in _HIDE_NAMES or (parts[0] in _HIDE_NAMES and len(parts) <= 2)


def _clean(text: str) -> str:
    return " ".join(html.unescape(text).split())[:300]


def _lines(text: str, headings: set[str] | None = None) -> str:
    """One line per paragraph, without repeats. On a web page, a lone word that is not a heading
    ("Posted", "hide", "Share") is a label or button, so it is left out."""
    lines: list[str] = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line or (lines and lines[-1] == line):
            continue
        if headings is not None and " " not in line and line not in headings:
            continue
        lines.append(line)
    return "\n".join(lines)


def parse_page(page: str, plain: bool = False) -> PageInfo:
    if plain:
        return PageInfo(text=_lines(page))
    parser = _Parser()
    try:
        parser.feed(page)
        parser.close()
    except (AssertionError, ValueError):  # badly broken HTML: keep what was understood
        pass
    return parser.result()
