"""D62: read a website aloud, or describe what is on it."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from assistant.actions.registry import ActionContext
from assistant.safety.policy import Decision, check_url
from assistant.webpage import PageError, PageInfo, parse_page

_MIN_WORDS = 20  # fewer words than this: the page shows its words only with scripts
_SUMMARY_CHARS = 320
_MAX_HEADINGS = 6
_MAX_PICTURES = 4


def _fetch(decision: Decision, context: ActionContext) -> tuple[PageInfo, str] | str:
    """(what is on the page, its name), or the reply when it cannot be fetched."""
    if not isinstance(decision.target, str):
        raise TypeError("a page action needs an approved address")

    def check(url: str) -> str:
        return check_url(url, context.allowlist)[0]

    name = decision.display_name
    try:
        final, page, plain = context.platform.fetch_page(decision.target, check)
    except PageError as exc:
        key = "page_blocked" if exc.kind == "blocked" else "page_failed"
        return context.messages.get(key, name=name)
    context.check_stop()
    info = parse_page(page, plain)
    host = (urlsplit(final).hostname or "").casefold()
    signing_in = re.search(r"(^|\.)(accounts|login|signin|auth)\.", host) or re.search(
        r"/(login|signin|sign-in|auth)\b", urlsplit(final).path, re.I
    )
    if signing_in or (info.passwords and len(info.text.split()) < 300):
        return context.messages.get("page_sign_in", name=name)  # D67
    return info, name


def read_page(decision: Decision, context: ActionContext) -> str:
    """The page's words, a part at a time; "read more" goes on. "read it" after opening a
    document reads the document."""
    if isinstance(decision.target, Path):
        from assistant.actions.files import read_file

        return read_file(decision, context)
    fetched = _fetch(decision, context)
    if isinstance(fetched, str):
        return fetched
    info, name = fetched
    if len(info.text.split()) < _MIN_WORDS or context.reader is None:
        return context.messages.get("page_empty", name=name)
    from assistant.actions.files import next_part

    context.reader.start(info.title or name, info.text)
    return next_part(context, first=True)


def describe_page(decision: Decision, context: ActionContext) -> str:
    """A short spoken overview: the title, what it is about, its headings, and what is on it."""
    fetched = _fetch(decision, context)
    if isinstance(fetched, str):
        return fetched
    info, name = fetched
    get = context.messages.get
    said = [get("page_title", title=info.title or name)]
    summary = _short(info.summary)
    if summary:
        said.append(get("page_about", summary=summary))
    if info.headings:
        headings = [h for h in info.headings if h.casefold() != info.title.casefold()]
        if headings:
            said.append(get("page_headings", headings="; ".join(headings[:_MAX_HEADINGS])))
    said.append(
        get(
            "page_counts",
            words=_count(len(info.text.split()), "word"),
            links=_count(info.links, "link"),
            pictures=_count(info.images, "picture"),
        )
    )
    if info.image_names:
        said.append(get("page_pictures", names="; ".join(info.image_names[:_MAX_PICTURES])))
    if info.forms or info.fields:
        said.append(
            get(
                "page_form",
                fields=_count(info.fields, "box"),
                buttons=_count(info.buttons, "button"),
            )
        )
    if len(info.text.split()) < _MIN_WORDS:
        said.append(get("page_scripted"))
    else:
        said.append(get("page_describe_tail"))
    return " ".join(said)


def _short(text: str) -> str:
    """At most about two sentences."""
    text = " ".join(text.split())
    if len(text) <= _SUMMARY_CHARS:
        return text
    cut = text[:_SUMMARY_CHARS]
    end = max(cut.rfind(". "), cut.rfind("? "), cut.rfind("! "))
    if end >= 80:
        return cut[: end + 1]
    return re.sub(r"\s+\S*$", "", cut) + "..."


def _count(number: int, thing: str) -> str:
    if number == 0:
        return f"no {thing}es" if thing.endswith("x") else f"no {thing}s"
    if number == 1:
        return f"1 {thing}"
    return f"{number} {thing}es" if thing.endswith("x") else f"{number} {thing}s"
