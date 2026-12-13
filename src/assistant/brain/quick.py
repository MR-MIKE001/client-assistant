"""Fixed phrases that never need the language model.

``control_intent`` covers stop, pause, repeat and speech settings. Stop must work outside the
model (brief section 10.4), and the others should respond at once.

``RuleIntentSource`` is the Phase 1 stub intent source. It stays as the fallback for when the
model file is missing.
"""

from __future__ import annotations

import difflib
import re
from typing import TYPE_CHECKING, Protocol

from assistant.brain.schemas import (
    UNKNOWN,
    AddText,
    AdjustSpeech,
    CreateFile,
    CreateFolder,
    EditorKey,
    Intent,
    OpenApp,
    OpenFile,
    OpenFolder,
    OpenUrl,
    ReadFile,
    ReadPage,
    Reserved,
    Simple,
    TypeText,
    WriteText,
)
from assistant.config import Allowlist

if TYPE_CHECKING:
    from assistant.app_catalog import AppCatalog
from assistant.safety.confirm import normalise


class IntentSource(Protocol):
    def parse(self, text: str) -> Intent: ...
    def cancel(self) -> None: ...


_STOP = {"stop", "stop now", "stop listening", "please stop", "stop please", "assistant stop"}
_PAUSE = {"pause", "pause listening", "please pause"}
_REPEAT = {"repeat", "repeat that", "say that again", "say it again", "come again", "pardon"}
_STATUS = {"status", "help", "what can you do"}
# D56: carry on reading the document being read aloud
_READ_MORE = {
    "read more", "more", "continue", "continue reading", "carry on", "carry on reading",
    "keep reading", "keep going", "next part", "read the next part", "go on", "read on",
}  # fmt: skip
_SPEECH: dict[str, set[str]] = {
    "slower": {"speak slower", "slower", "slow down", "talk slower", "speak more slowly"},
    "faster": {"speak faster", "faster", "speed up", "talk faster", "speak more quickly"},
    "louder": {"speak louder", "louder", "speak up", "volume up"},
    "quieter": {"speak quieter", "quieter", "speak more quietly", "volume down", "softer"},
}
RESUME = {"resume", "start", "start again", "continue", "wake up"}
_TIME = {
    "what time is it",
    "what is the time",
    "whats the time",
    "tell me the time",
    "time",
    "the time",
    "what time",
}
_DATE = {
    "what is the date",
    "whats the date",
    "what day is it",
    "what is todays date",
    "whats todays date",
    "todays date",
    "the date",
    "date",
    "what date is it",
    "what is the day",
    "whats the day",
    "what day is today",
    "which day is today",
    "what is today",
    "whats today",
    "what day of the week is it",
}
# Polite or filler words around a clock question: "please can you tell me what is the date today".
_CLOCK_PREFIX = re.compile(
    r"^(?:(?:please|abeg|kindly|ehm|erm|so|ok|okay|hello|hi|assistant)\s+)*"
    r"(?:(?:can|could|will|would) you (?:please )?)?(?:(?:tell|give) me\s+)?"
)
_CLOCK_SUFFIX = re.compile(r"(?:\s+(?:today|now|right now|please|for me|abeg|again))+$")


def is_stop(text: str) -> bool:
    return normalise(text) in _STOP


def clock_question(text: str) -> str | None:
    """'time' or 'date' when the request is a clock question; a model cannot know the time."""
    words = normalise(text)
    core = _CLOCK_SUFFIX.sub("", _CLOCK_PREFIX.sub("", words)).strip()
    for candidate in (words, core):
        if candidate in _TIME:
            return "time"
        if candidate in _DATE:
            return "date"
    return None


# Words that mean the request also asked for something version 1 never does.
_RESERVED_MENTION = re.compile(
    r"\b(delete|del|remove|erase|format|move|rename|overwrite|install|uninstall)\b"
)


def mentions_reserved(text: str) -> bool:
    """True when a request names a reserved action, e.g. 'open notepad; del C:\\*'."""
    return bool(_RESERVED_MENTION.search(text.lower()))


def _spoken_form(text: str) -> str:
    """Lower case, with 'nimc dot gov dot ng' and 'gov . ng' written as 'nimc.gov.ng'."""
    lowered = text.casefold()
    return re.sub(r"\s*(?:\.|\bdot\b)\s*(?=[a-z0-9])", ".", lowered)


def grounded(intent: Intent, text: str) -> bool:
    """Whether the request itself names what an open action would open.

    The language model can invent a target for a vague request ("erm, that one") from the
    examples it was given. An open action runs only when its site, app or folder was said.
    """
    said = _spoken_form(text)
    if isinstance(intent, ReadPage) and not intent.url:
        return True  # the page or document opened last; the policy checks it again
    if isinstance(intent, OpenUrl | ReadPage):
        if isinstance(intent, OpenUrl) and site_request(text) == intent:
            return True  # D67: "google mail" for Gmail
        if intent.url.casefold() in text.casefold():
            return True  # said exactly; the policy decides whether it may open
        host = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", intent.url.casefold())
        host = re.split(r"[/:?#]", host, maxsplit=1)[0].removeprefix("www.")
        return bool(host) and host in said
    if isinstance(intent, OpenApp):
        name = intent.name.casefold().strip()
        if not name:
            return False
        if name in said:
            return True
        # "calc" for calculator, "notepads" for notepad
        words = re.findall(r"[a-z0-9]{4,}", said)
        return any(name.startswith(word) or word.startswith(name) for word in words)
    if isinstance(intent, OpenFolder):
        names = [intent.root, *re.split(r"[\\/]", intent.subpath)]
        for name in (n.casefold().strip() for n in names):
            if name and (name in said or (len(name) > 3 and name.rstrip("s") in said)):
                return True
        return False
    if isinstance(intent, OpenFile | ReadFile):
        return _said_any(intent.name, said)
    # D52: what is written must have been said: the new name, and every word of added text.
    if isinstance(intent, CreateFolder):
        parts = [part for part in re.split(r"[\\/]", intent.subpath) if part.strip()]
        return bool(parts) and _said_any(parts[-1], said)
    if isinstance(intent, CreateFile):
        return _said_any(intent.name, said) and _said_all(intent.text, said)
    if isinstance(intent, AddText):
        return (
            _said_any(intent.name, said)
            and bool(intent.text.strip())
            and _said_all(intent.text, said)
        )
    if isinstance(intent, TypeText):  # D61: only the person's own words are typed
        return bool(intent.text.strip()) and _said_all(intent.text, said)
    if isinstance(intent, WriteText):
        return _said_any(intent.topic, said)
    return True


def _said_any(name: str, said: str) -> bool:
    words = [w for w in re.findall(r"[a-z0-9]+", name.casefold()) if len(w) >= 3]
    words = words or re.findall(r"[a-z0-9]+", name.casefold())
    return bool(words) and any(re.search(rf"\b{w}\b", said) for w in words)


def _said_all(text: str, said: str) -> bool:
    """Every word to be written was in the request, so the model cannot add words of its own."""
    heard = set(re.findall(r"[a-z0-9']+", said))
    return all(w in heard for w in re.findall(r"[a-z0-9']+", text.casefold()))


def keep_said_words(intent: Intent, text: str) -> Intent:
    """Words to be written are only the person's own (D52).

    The model sometimes adds a word ("put tomatoes on my list" -> "buy tomatoes") or repeats
    the file name as its contents. Words that were not said are dropped here, before the
    grounding check, so the read-back is exactly what was said.
    """
    if not isinstance(intent, AddText | CreateFile | TypeText) or not intent.text:
        return intent
    heard = set(re.findall(r"[a-z0-9']+", _spoken_form(text)))
    kept = [w for w in intent.text.split() if set(re.findall(r"[a-z0-9']+", w.casefold())) <= heard]
    words = " ".join(kept)
    if isinstance(intent, CreateFile) and _file_key(words) == _file_key(intent.name):
        words = ""  # "a file called groceries": the name, not the contents
    return intent.model_copy(update={"text": words})


def _file_key(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", name.casefold()))


def control_intent(text: str) -> Intent | None:
    words = normalise(text)
    if words in _STOP:
        return Simple(action="stop")
    if words in _PAUSE:
        return Simple(action="pause")
    if words in _REPEAT:
        return Simple(action="repeat_last")
    if words in _READ_MORE:
        return Simple(action="read_more")
    if words in _STATUS:
        return Simple(action="status")
    for change, phrases in _SPEECH.items():
        if words in phrases:
            return AdjustSpeech.model_validate({"action": "adjust_speech", "change": change})
    return None


_RESERVED_WORDS: tuple[tuple[str, str], ...] = (
    (r"\b(delete|remove|erase|clear)\b", "delete_path"),
    (r"\b(move|rename)\b", "move_path"),
    (r"\b(overwrite|replace)\b", "overwrite_path"),
    (r"\b(install|uninstall)\b", "install_app"),
    (r"\b(change|set|turn (on|off))\b", "change_setting"),
)


# ---- D61: typing into the open editor ------------------------------------------------------
_EDITOR_KEYS: dict[str, set[str]] = {
    "new_line": {"new line", "next line", "press enter", "enter", "new paragraph", "line break"},
    "undo": {"undo", "undo that", "undo it", "undo the last change", "undo the change"},
    "redo": {"redo", "redo that", "redo it"},
    "save": {"save", "save it", "save this", "save that", "save the file", "save the document",
             "save my file", "save my document", "save the changes", "save changes",
             "save the work", "save my work"},
    "delete_word": {"delete the last word", "delete last word", "delete that word",
                    "delete the word", "remove the last word", "backspace", "delete word"},
}  # fmt: skip
_EDITOR_NAMES = r"notepad|note pad|wordpad|word pad|word|document|file|page|editor"
# "help me type the 26 states in Nigeria": the assistant writes it (asks before typing).
_WRITE_FOR_HELP = re.compile(
    r"^(?:please )?(?:can you |could you |would you )?(?:please )?help me (?:to )?"
    r"(?:type|write|draft|compose|list|make)(?: out| down| up)? (.+)$",
    re.I,
)
_WRITE_FOR = re.compile(
    r"^(?:please )?(?:can you |could you |would you )?(?:please )?"
    r"(?:write|draft|compose|type|make)(?: out| up)?(?: me| for me)? ((?:a|an) "
    r"(?:(?:short|long|little|small|nice|formal|simple|polite|brief|kind) )*"
    r"(?:letter|note|poem|story|list|message|email|e-mail|paragraph|essay|speech|prayer|"
    r"summary|report|reply|application|cv|recipe|plan|shopping list|to-do list|todo list|"
    r"invitation|announcement|thank you note|birthday message|card)\b.*)$",
    re.I,
)
_WRITE_LIST = re.compile(
    r"^(?:please )?(?:can you |could you )?(?:type|write|list)(?: out| down)?(?: for me)? "
    r"((?:all )?the \d+ .+|(?:a )?list of .+|all the .+)$",
    re.I,
)
# "type I am a boy", "in the notepad type, I am a boy", "write hello world"
_DICTATE = re.compile(
    rf"^(?:please )?(?:(?:in|into|on) (?:the |my |this )?(?P<where>{_EDITOR_NAMES})[ ,]+)?"
    r"(?:please )?(?:can you )?(?:type|write down|write|put down|enter|dictate)"
    rf"(?:(?: in| into| on) (?:the |my |this )?(?P<where2>{_EDITOR_NAMES}))?"
    r"(?: this| the following| that)?[ ,:]+(?!(?:in|into|on|inside)\b)(?P<text>.+)$",
    re.I,
)

# D48: "edit my shopping list", "open the budget document"
_EDIT = re.compile(r"^(?:please )?(?:edit|write in|type in|work on) (?:the |my )?(.+?)$", re.I)
_KIND_WORDS = r"(?:file|document|doc|picture|photo|image|pic|song|music|video|track|movie)"
_DOCUMENT = re.compile(
    rf"^(?:please )?(?:open|show)(?: up)?(?: me)? (?:the |my )?(.+?) {_KIND_WORDS}$", re.I
)
# D56: "open the picture of the beach", "show me the photo called Mum"
_KIND_FIRST = re.compile(
    rf"^(?:please )?(?:open|show)(?: up)?(?: me)? (?:the |my |a )?{_KIND_WORDS}"
    r"(?: of| called| named)? (.+)$",
    re.I,
)
# D57: "open the first image in my system", "play my latest video": the policy picks the file
_BY_ORDER = re.compile(
    r"^(?:please )?(?:can you )?(?:open|show|play)(?: up)?(?: me)? (?:the |my )?"
    r"((?:very |most )?(?:first|last|latest|newest|recent|new|oldest)(?: one)? "
    r"(?:pictures?|photos?|images?|pics?|songs?|music|track|audio|videos?|movie|clip)\b.*?)"
    r"(?: for me)?$",
    re.I,
)
# D56: "play my song Calm Down", "play the video of the wedding"
_PLAY = re.compile(
    rf"^(?:please )?(?:can you )?play(?: me)? (?:the |my |a )?(?:{_KIND_WORDS} )?"
    r"(?:of |called |named )?(.+?)(?: for me)?$",
    re.I,
)
# D56: "read my shopping list", "read the letter to the bank to me"
# D62: websites read aloud and described. "the page" is the one opened last.
_PAGE = r"(?:web ?page|web ?site|page|site|article)"
_POLITE = r"^(?:please )?(?:can you |could you |will you |would you )?"
_READ_PAGE = re.compile(
    _POLITE
    + r"read(?: out| me| to me)?(?: me| to me| out)?"
    # D67: "read out what is on the page", "read me everything on this site"
    + r"(?: (?:what(?: is|'s| it says)|everything|all|the words|the text|all the words) on)?"
    + r"(?: (?:the|this|that|my))? "
    + _PAGE
    + r"(?: (?:to me|for me|out loud|aloud|out|please|now))*$",
    re.I,
)
# D68: how speech recognition writes "PDF": "bitf", "BDF", "P.D.F."
SPOKEN_PDF = r"p\.? ?d\.? ?f\.?|pdfs|bdf|bitf|btf|pdef|pidf|bdef|pdf's"
# "read it", "read out the document", "read the PDF", or a cut-off "read out the": the page or
# document opened last (D62, D64).
_READ_IT = re.compile(
    _POLITE + r"read(?: it| this| that)?(?: out)?(?: (?:it|this|that|the|my))?"
    r"(?: (?:document|file|doc|one|" + SPOKEN_PDF + r"))?(?: out)?"
    r"(?: (?:to me|for me|out loud|aloud|loud|please|now|again))*$",
    re.I,
)
# D64: a capability question. The model sometimes gives "status" for any question it cannot
# answer ("why can't you connect?"); the long list is only given when it was asked for.
_ASKS_STATUS = re.compile(
    r"\b(help|what (?:can|do|else can) you|what are you able|can you do|are you able|"
    r"what do i say|what should i say|how do i use|how to use|features?|commands?|options|"
    r"status|are you (?:on|there|working|ready))\b",
    re.I,
)


# D67: how speech recognition writes "Gmail" / "Google Mail". Opened at once: fixed here, never
# guessed. Other bare names ("youtube") are still asked about first (D47).
_GMAIL = frozenset({
    "gmail", "googlemail", "gogomail", "geemail", "gemail", "gmails", "mygmail", "googlemails",
})  # fmt: skip
_OPEN_SITE = re.compile(
    r"^(?:please |now |ok |okay )?(?:(?:can you |could you )?(?:open|go to|visit|load|bring up"
    r"|take me to|show me)(?: up)?(?: the| my)?(?: (?:website|web site|site|page))? )?(.+?)"
    r"(?: (?:website|web site|site|page|for me|please|now))*$",
    re.I,
)


# D70: "openfacebook.com", two words run together. Only before these names, because openai.com
# and opentable.com are real sites.
_GLUED_OPEN = re.compile(
    r"^open(?=(?:www\.)?(?:facebook|youtube|google|gmail|wikipedia|bbc|instagram|whatsapp|twitter"
    r"|yahoo|amazon|netflix|linkedin|tiktok|punchng)\.)",
    re.I,
)


def site_request(text: str) -> OpenUrl | None:
    """ "Open google mail.com", "gogo.mail.com", "Mail.com": a site named in the last sentence,
    with or without "open". Only fixed names and plain addresses; the policy checks it."""
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s.strip()]
    if not sentences:
        return None
    last = _GLUED_OPEN.sub("open ", sentences[-1].strip(" .!?"))
    match = _OPEN_SITE.match(last)
    if not match:
        return None
    thing = match.group(1).strip(" .")
    key = re.sub(r"[^a-z0-9]", "", re.sub(r"\.(?:com|co\.uk|ng|org|net)\b", "", thing.casefold()))
    key = key.removeprefix("www").removeprefix("the")
    if key in _GMAIL:
        return OpenUrl(action="open_url", url="https://mail.google.com")
    if _is_file_name(thing):
        return None  # "open report.pdf" is a document, not a site
    if re.fullmatch(r"(?:www\.)?[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.[a-z]{2,}(?:/\S*)?", thing, re.I):
        return OpenUrl(action="open_url", url=f"https://{thing.casefold()}")
    return None


def _is_file_name(thing: str) -> bool:
    from assistant.config import _DOCUMENT_TYPES, NEVER_OPEN, WRITABLE_TYPES

    suffix = "." + thing.rsplit(".", 1)[-1].casefold() if "." in thing else ""
    # ".com" is also an old kind of program, but said aloud it is a website.
    return suffix != ".com" and suffix in {*_DOCUMENT_TYPES, *NEVER_OPEN, *WRITABLE_TYPES}


# D70: "page" as speech recognition writes it
_HEARD_PAGE = frozenset({"beach", "peach", "paige", "pages"})


def means_open_page(name: str, url: str) -> bool:
    """ "Wikipedia page" while wikipedia.org is open, or "beach" for "page". Used only when no
    document has that name."""
    words = re.findall(r"[a-z0-9]+", name.casefold())
    words = [w for w in words if w not in ("the", "this", "that", "my")]
    if len(words) == 1 and words[0] in _HEARD_PAGE:
        return True
    said = " ".join(words)
    site = re.sub(rf" {_PAGE}$", "", said)
    host = re.sub(r"^[a-z]+://", "", url.casefold()).split("/")[0]
    return site != said and site.replace(" ", "") in re.split(r"[.\-]", host)


def asks_status(text: str) -> bool:
    return bool(_ASKS_STATUS.search(text))


def read_name(name: str) -> str:
    """ "playbook for me, read it out" -> "playbook": only the document's name."""
    # D68: "the PDF, Zara AI Interview Playbook": the kind first, then the name.
    name = re.sub(
        r"^(?:the |my |this )?(?:document|file|doc|" + SPOKEN_PDF + r")\s*[,;:]\s*(?=\S)",
        "",
        name.strip(),
        flags=re.I,
    )
    name = re.split(r"[,;]", name, maxsplit=1)[0].strip()
    tail = r"\s+(?:for me|to me|out loud|aloud|out|please|now|again)$"
    while re.search(tail, name, re.I):
        name = re.sub(tail, "", name, flags=re.I).strip()
    return name


_DESCRIBE_PAGE = re.compile(
    _POLITE + r"(?:(?:describe|summari[sz]e|explain)(?: (?:the|this|that|it))?(?: " + _PAGE + r")?"
    r"|tell me (?:about|what is on) (?:the|this|that|it)(?: " + _PAGE + r")?"
    r"|what(?: is|'s| are) (?:on|in) (?:the|this|that|it)(?: " + _PAGE + r")?"
    r"|what does (?:the|this|that|it)(?: " + _PAGE + r")? (?:say|show|have)"
    r"|what is (?:the|this|that) " + _PAGE + r" about)"
    r"(?: to me| for me)?$",
    re.I,
)
_SITE_ACTION = re.compile(
    _POLITE
    + r"(read|describe)(?: out| me| to me)?(?: the)?(?: (?:web ?site|web ?page|site|page))? "
    r"([a-z][a-z+.\-]*://\S+|[\w\-]+(?:\.[\w\-]+)+(?:/\S*)?)(?: to me| for me| out loud| aloud)?$",
    re.I,
)

_READ = re.compile(
    r"^(?:please )?(?:can you )?read(?: out| me| to me)? (?:the |my )?(.+?)"
    r"(?: (?:file|document|doc))?(?: to me| for me| out loud| aloud| out)?$",
    re.I,
)


# D52: "make a folder called Receipts in Documents", "create a file called shopping list
# saying eggs and bread", "add buy milk to my shopping list"
_NEW_FOLDER = re.compile(
    r"^(?:please )?(?:create|make)(?: me)?(?: a)?(?: new)? folder(?: called| named)? (.+?)"
    r"(?: (?:in|inside) (?:my |the )?(.+?)(?: folder)?)?$",
    re.I,
)
_NEW_FILE = re.compile(
    r"^(?:please )?(?:create|make|start)(?: me)?(?: a)?(?: new)? (?:text )?(?:file|document|note)"
    r"(?: called| named)? (.+?)(?: (?:in|inside) (?:my |the )?(\w+)(?: folder)?)?"
    r"(?:,? (?:saying|that says|with the words|with) (.+))?$",
    re.I,
)
_ADD_TEXT = re.compile(
    r"^(?:please )?(?:add|write|put) (.+?) (?:to|in|into|on|at the end of) (?:my |the )?(.+?)"
    r"(?: file| document)?$",
    re.I,
)


class RuleIntentSource:
    def __init__(self, allowlist: Allowlist, catalog: AppCatalog | None = None) -> None:
        self._allow = allowlist
        self._catalog = catalog

    def cancel(self) -> None:
        return None

    def parse(self, text: str) -> Intent:
        try:
            return control_intent(text) or self._parse(text.strip().rstrip(".!?"))
        except ValueError:  # a field was too long for its schema
            return UNKNOWN

    def parse_exact(self, text: str) -> Intent | None:
        """An intent only when the request plainly names an approved app, root or site."""
        try:
            intent = control_intent(text) or self._parse(text.strip().rstrip(".!?"))
        except ValueError:
            return None
        if isinstance(intent, OpenApp):
            names = {app.name.casefold() for app in self._allow.apps}
            if intent.name.casefold() in names:
                return intent
            catalog = self._catalog
            # "open chrome": an installed (or blocked) app, named plainly. The policy decides.
            if (
                catalog is not None
                and catalog.enabled
                and catalog.ready.is_set()
                and (catalog.find(intent.name) or catalog.find_blocked(intent.name))
            ):
                return intent
            return None
        if isinstance(intent, OpenFolder):
            roots = {root.name.casefold() for root in self._allow.folder_roots}
            plain = re.match(
                r"^(?:please )?open (?:my |the )?(\w+)(?: folder)?$", text.strip(" .!?"), re.I
            )
            return intent if plain and plain.group(1).casefold() in roots else None
        if isinstance(
            intent,
            OpenFile
            | CreateFolder
            | CreateFile
            | AddText
            | ReadFile
            | TypeText
            | WriteText
            | EditorKey,
        ):
            return intent  # the policy checks the place and the name; writing asks first
        if isinstance(intent, Reserved | OpenUrl):
            return None
        return intent if intent.action != "unknown" else None

    def _page(self, text: str) -> ReadPage | None:
        """D62: "read the page", "describe this site", "read bbc.co.uk", "read it"."""
        if not self._allow.websites.enabled and not self._allow.files.enabled:
            return None
        if _READ_PAGE.match(text) or _READ_IT.match(text):
            return ReadPage(action="read_page")
        if _DESCRIBE_PAGE.match(text):
            return ReadPage(action="describe_page")
        site = _SITE_ACTION.match(text)
        if site:
            url = site.group(2)
            if not re.match(r"^[a-z][a-z0-9+.\-]*:", url, re.I):
                url = f"https://{url}"
            action = "read_page" if site.group(1).casefold() == "read" else "describe_page"
            return ReadPage.model_validate({"action": action, "url": url})
        return None

    def _root(self, where: str) -> str:
        """ "in Documents" names a root; "in Invoices" is a folder inside the first root."""
        roots = {root.name.casefold(): root.name for root in self._allow.folder_roots}
        first = where.replace("/", "\\").split("\\")[0].casefold()
        return roots.get(first, "")

    def _inside(self, where: str, name: str) -> str:
        parts = [p for p in where.replace("/", "\\").split("\\") if p]
        if parts and self._root(where):
            parts = parts[1:]
        return "\\".join([*parts, name] if name else parts)

    def _typing(self, text: str) -> Intent | None:
        """D61: editing keys, writing for the person, and their words typed into the editor."""
        if not self._allow.typing.enabled:
            return None
        words = normalise(text)
        for key, phrases in _EDITOR_KEYS.items():
            if words in phrases:
                return EditorKey.model_validate({"action": "editor_key", "key": key})
        wanted = _WRITE_FOR_HELP.match(text) or _WRITE_FOR.match(text) or _WRITE_LIST.match(text)
        if wanted:
            return WriteText(action="write_text", topic=wanted.group(1).strip())
        if _ADD_TEXT.match(text):
            return None  # "put tomatoes on my shopping list": a line added to that file
        said = _DICTATE.match(text)
        if said:
            where = (said.group("where") or said.group("where2") or "").strip()
            return TypeText(action="type_text", name=where, text=said.group("text").strip())
        return None

    def _parse(self, text: str) -> Intent:
        typed = self._typing(text)
        if typed is not None:
            return typed
        lowered = text.lower()
        for pattern, action in _RESERVED_WORDS:
            if re.search(pattern, lowered):
                return Reserved.model_validate({"action": action})
        files = self._allow.files
        made = _NEW_FOLDER.match(without_here(text))
        if made and files.create:
            name, where = made.group(1).strip(), (made.group(2) or "").strip()
            return CreateFolder(
                action="create_folder", root=self._root(where), subpath=self._inside(where, name)
            )
        made = _NEW_FILE.match(without_here(text))
        if made and files.create:
            name, where = made.group(1).strip(), (made.group(2) or "").strip()
            words = (made.group(3) or "").strip()
            return CreateFile(
                action="create_file",
                root=self._root(where),
                subpath=self._inside(where, ""),
                name=name,
                text=words,
            )
        added = _ADD_TEXT.match(text)
        if added and files.add_text:
            return AddText(
                action="add_text", name=added.group(2).strip(), text=added.group(1).strip()
            )
        page = self._page(text)
        if page is not None:
            return page
        reading = _READ.match(text)
        if reading and files.enabled and normalise(text) not in _READ_MORE:
            return ReadFile(action="read_file", name=read_name(reading.group(1)))
        document = (
            _BY_ORDER.match(text)
            or _EDIT.match(text)
            or _DOCUMENT.match(text)
            or _KIND_FIRST.match(text)
            or _PLAY.match(text)
        )
        if document and self._allow.files.enabled:
            return OpenFile(action="open_file", name=document.group(1).strip())
        match = re.match(
            r"^(?:please )?(?:open|show|go to|visit)(?: up)? (?:the |my )?(.+)$", text, re.I
        )
        if not match:
            return UNKNOWN
        thing = match.group(1).strip()
        if re.match(r"^[a-z][a-z0-9+.\-]*:", thing, re.I) and not re.match(r"^[a-z]:", thing, re.I):
            return OpenUrl(action="open_url", url=thing)
        if re.match(r"^[\w\-]+(\.[\w\-]+)+(/\S*)?$", thing):
            return OpenUrl(action="open_url", url=f"https://{thing}")
        for app in self._allow.apps:
            if thing.casefold() == app.name.casefold():
                return OpenApp(action="open_app", name=app.name)
        folder = re.sub(r"\s+(folder|directory)$", "", thing, flags=re.I)
        roots = {root.name.casefold(): root.name for root in self._allow.folder_roots}
        first, _, rest = folder.replace("/", "\\").partition("\\")
        if first.casefold() in roots:
            return OpenFolder(action="open_folder", root=roots[first.casefold()], subpath=rest)
        if folder != thing and roots:
            return OpenFolder(action="open_folder", root=next(iter(roots.values())), subpath=folder)
        return OpenApp(action="open_app", name=thing)


def resembles(intent: Intent, text: str) -> bool:
    """Whether the request sounds like the target: "calculater" for calculator.

    Used when ``grounded`` fails, so a near miss is asked about ("Did you mean ...?") instead of
    being dropped, while a target nobody mentioned at all is still dropped.
    """
    import difflib

    if isinstance(intent, OpenUrl):
        host = re.sub(r"^[a-z][a-z0-9+.\-]*://", "", intent.url.casefold())
        host = re.split(r"[/:?#]", host, maxsplit=1)[0].removeprefix("www.")
        targets = [host.replace(".", ""), host.split(".")[0]]
    elif isinstance(intent, OpenApp | OpenFile | AddText | ReadFile):
        targets = [intent.name, *intent.name.split()]
    elif isinstance(intent, OpenFolder):
        targets = [intent.root, *re.split(r"[\\/]", intent.subpath)]
    else:
        return False
    keys = [re.sub(r"[^a-z0-9]", "", t.casefold()) for t in targets]
    keys = [k for k in keys if len(k) >= 3]
    said = re.findall(r"[a-z0-9]+", _spoken_form(text))
    pieces = {"".join(said[i : i + n]) for n in (1, 2, 3) for i in range(len(said) - n + 1)}
    return any(
        difflib.SequenceMatcher(None, key, piece).ratio() >= 0.75
        for key in keys
        for piece in pieces
        if len(piece) >= 3
    )


# ---- names (D44) ---------------------------------------------------------------------------

_CALL_ME = re.compile(
    r"^(?:please |ok |okay |so )*(?:from now on )?(?:you can |please )?"
    r"(?:call me|my name is|i am called|im called|address me as) (?P<name>.+)$"
)
_CALL_YOU = re.compile(
    r"^(?:please |ok |okay |so )*(?:from now on )?"
    r"(?:(?:i will|ill|i want to|i would like to|let me|i am going to|im going to) "
    r"(?:call|name) you|your name is|your new name is|change your name to|i name you) "
    r"(?P<name>.+)$"
)
_NOT_A_NAME = {
    "a", "an", "the", "back", "later", "now", "when", "if", "please", "again", "tomorrow",
    "soon", "later on", "on", "at", "me", "you", "it", "that", "this", "what", "nothing",
}  # fmt: skip
_TRAILING = re.compile(r"(?:\s+(?:please|now|from now on|thank you|thanks))+$")


_ASK_YOUR_NAME = re.compile(
    r"^(?:(?:and|so|ok|okay|hey|hi|hello|please|tell me)\s+)*"
    r"(?:what(?:'s| is) your name|who are you|what (?:do i|should i) call you"
    r"|what are you called)\b"
)
_ASK_MY_NAME = re.compile(
    r"^(?:(?:and|so|ok|okay|hey|hi|hello|please|tell me)\s+)*"
    r"(?:what(?:'s| is) my name|who am i|what do you call me)\b"
)


_HELLO = re.compile(
    r"^(?:hi|high|hello|hey|good (?:morning|afternoon|evening)|greetings)"
    r"(?: there| assistant| friend)?$"
)
_HOW_ARE_YOU = re.compile(
    r"^(?:(?:hi|hello|hey) )?(?:how are you(?: doing| today)?|how is it going|how do you do"
    r"|are you (?:ok|okay|there|working|awake))$"
)
# "can you hear me", "are you listening": answered at once, even while the model loads
_HEAR_ME = re.compile(
    r"^(?:(?:hi|hello|hey) )?(?:can|do|did) you (?:hear|understand) me(?: now| ok| okay)?$"
    r"|^are you (?:listening|hearing me)(?: to me)?$"
)
_THANKS = re.compile(r"^(?:thank you|thanks|thank you very much|thanks a lot|well done)$")


def _sound_key(word: str) -> str:
    """A rough spoken form: silent letters dropped, vowels merged ("bought" -> "bat")."""
    key = word.casefold()
    for written, spoken in (("gh", ""), ("ph", "f"), ("ck", "k"), ("q", "k"), ("c", "k"),
                            ("z", "s"), ("wh", "w")):  # fmt: skip
        key = key.replace(written, spoken)
    if len(key) > 3 and key.endswith("e"):
        key = key[:-1]
    key = re.sub(r"[aeiouy]+", "a", key) if len(key) > 1 else key
    return re.sub(r"(.)\1+", r"\1", key)


def sounds_like(said: str, name: str) -> bool:
    return bool(said) and _sound_key(said) == _sound_key(name)


# D59: said while the assistant is talking, these make it stop and listen.
_QUIET = frozenset({
    "stop", "stop it", "stop now", "stop talking", "please stop", "stop please", "ok stop",
    "okay stop", "be quiet", "quiet", "shut up", "enough", "that's enough", "thats enough",
    "wait", "hold on", "cancel", "stop stop",
})  # fmt: skip


# D63: these words stop it even inside other words the microphone heard (usually its own voice).
_STOP_WORDS = ("stop", "be quiet", "shut up", "quiet")


def _plain_words(text: str) -> list[str]:
    return re.sub(r"[^a-z' ]", " ", text.casefold()).split()


def _is_name(word: str, name: str) -> bool:
    if not name or not word:
        return False
    if word == name or (len(name) <= 5 and sounds_like(word, name)):
        return True
    return len(name) > 5 and difflib.SequenceMatcher(None, word, name).ratio() >= 0.75


def interruption(text: str, assistant_name: str, speaking: str) -> str | None:
    """What ``text``, heard while the assistant says ``speaking``, asks for.

    None: nothing for the assistant (usually its own voice from the speakers). "": stop talking
    and listen. Any other text: stop talking and do this request.

    The name anywhere in what was heard stops it (D63): the microphone hears the assistant's own
    voice too, so "bot, stop" may arrive as "...sunny and warm bot stop". Words after the name
    are the request. Without the name, a stop phrase counts. Words the assistant is saying right
    now are never taken as the person's: "say read more to go on, or stop" does not stop it, and
    it saying its own name does not either.
    """
    tokens = text.split()
    words = [re.sub(r"[^a-z']", "", token.casefold()) for token in tokens]
    if not any(words):
        return None
    said_words = set(_plain_words(speaking))
    said = " ".join(_plain_words(speaking))
    name_words = _plain_words(assistant_name)
    name = "".join(name_words)
    width = max(1, len(name_words))
    for start in range(len(words)):
        heard = "".join(words[start : start + width])
        if not _is_name(heard, name) or heard in said_words or (width > 1 and name in said):
            continue
        rest = " ".join(tokens[start + width :]).strip(" ,.!?;:")
        rest_words = _plain_words(rest)
        phrase = " ".join(rest_words)
        if not rest_words or phrase in _QUIET or rest_words[0] in ("stop", "wait", "quiet"):
            return ""
        echoed = sum(word in said_words for word in rest_words)
        if echoed >= max(2, len(rest_words) * 0.7):
            return ""  # the rest is the assistant's own voice: stop and listen
        return rest
    phrase = " ".join(w for w in words if w)
    if len(words) <= 4 and phrase in _QUIET and not re.search(rf"\b{re.escape(phrase)}\b", said):
        return ""
    for stop in _STOP_WORDS:
        pattern = rf"\b{re.escape(stop)}\b"
        if re.search(pattern, phrase) and not re.search(pattern, said):
            return ""
    return None


def small_talk(text: str, assistant_name: str = "") -> str | None:
    """The message key for a question about the assistant itself, or None (D44, D54).

    "what is your name", "what is my name", "hello", "how are you", "thank you" are answered
    from the messages file at once, never sent to the language model.
    """
    lowered = re.sub(r"[^a-z' ]", "", text.casefold()).strip()
    lowered = re.sub(r"\s+", " ", lowered)
    if assistant_name:  # "hi bot", "bot, how are you": the name is not part of the question
        name = re.sub(r"[^a-z' ]", "", assistant_name.casefold()).split()
        words = lowered.split()
        if len(name) == 1:
            short = len(name[0]) <= 5
            words = [w for w in words if w != name[0] and not (short and sounds_like(w, name[0]))]
        lowered = " ".join(words).replace(" ".join(name), "").strip()
        lowered = re.sub(r"\s+", " ", lowered)
        if not lowered:
            return "hello_reply"  # just the name
    if _ASK_YOUR_NAME.match(lowered):
        return "my_name"
    if _ASK_MY_NAME.match(lowered):
        return "your_name"
    if _HEAR_ME.match(lowered):
        return "hear_you_reply"
    if _HOW_ARE_YOU.match(lowered):
        return "how_are_you_reply"
    if _HELLO.match(lowered):
        return "hello_reply"
    if _THANKS.match(lowered):
        return "thanks_reply"
    return None


def name_change(text: str) -> tuple[str, str] | None:
    """('client', name) for "call me Michael", ('assistant', name) for "your name is Jarvis"."""
    words = normalise(text)
    for who, pattern in (("client", _CALL_ME), ("assistant", _CALL_YOU)):
        match = pattern.match(words)
        if not match:
            continue
        name = _TRAILING.sub("", match.group("name")).strip()
        parts = name.split()
        if not 1 <= len(parts) <= 3 or parts[0] in _NOT_A_NAME or name in _NOT_A_NAME:
            return None
        if not re.fullmatch(r"[a-z][a-z' -]{0,31}", name):
            return None
        return who, " ".join(part.capitalize() for part in parts)
    return None


# D61: "make a folder called receipts here": the place is the folder opened last.
_HERE = re.compile(
    r"[ ,]+(?:here|(?:in|inside|into) (?:here|this folder|the folder|that folder|it|there"
    r"|the open folder))$",
    re.I,
)


def says_here(text: str) -> bool:
    return bool(_HERE.search(text.strip().rstrip(".!?")))


def without_here(text: str) -> str:
    return _HERE.sub("", text.strip().rstrip(".!?"))
