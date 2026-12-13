"""D62: websites read aloud and described, PDFs read aloud, and "read it"."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant
from assistant.brain.prompts import build_system_prompt
from assistant.brain.quick import RuleIntentSource, grounded
from assistant.brain.schemas import ReadPage
from assistant.config import Allowlist, Files, Websites
from assistant.safety.policy import Policy, check_url
from assistant.webpage import PageError, _public_address, _Redirects, fetch_page, parse_page

NEWS = """<!DOCTYPE html><html lang="en"><head>
<title>Lagos News Today</title>
<meta name="description" content="The latest news from Lagos, for everyone in the city.">
<script>var tracking = "do not read this";</script><style>body { color: red }</style>
</head><body>
<header><nav><a href="/">Home</a> <a href="/sport">Sport</a>
<a href="/about">About us</a></nav></header>
<main>
<h1>Lagos News Today</h1>
<h2>Market prices fall</h2>
<p>Prices at the main market fell this week, traders said on Monday morning, as new supplies of
rice and beans arrived from the north and the rains made the roads easier to travel again.</p>
<img src="a.jpg" alt="Traders at Balogun market"><img src="b.jpg" alt="">
<h2>New bus routes</h2>
<p>Three new bus routes start next month, linking Ikeja, Yaba and Lekki every half hour.</p>
<p>Tickets cost the same as before &amp; can be bought at every stop.</p>
</main>
<aside>Advertisement: buy now</aside>
<footer><form><input type="text" name="email"><input type="hidden" name="t">
<button>Subscribe</button></form></footer>
</body></html>"""

SCRIPTED = (
    "<html><head><title>App</title></head>"
    "<body><div id='root'></div><script>x()</script></body></html>"
)


@pytest.fixture
def web(allowlist: Allowlist, home: Path) -> Allowlist:
    sites = allowlist.websites.model_copy(update={"read_pages": True})
    return allowlist.model_copy(update={"websites": sites, "files": Files(enabled=True)})


@pytest.fixture
def pages(platform: Any) -> dict[str, tuple[str, str]]:
    platform.pages = {
        "https://news.gov.ng": ("https://news.gov.ng/", NEWS),
        "https://app.gov.ng": ("https://app.gov.ng/", SCRIPTED),
    }
    return platform.pages


@pytest.fixture
def browser(make_assistant: Any, web: Allowlist, pages: Any) -> Assistant:
    assistant: Assistant = make_assistant(allowlist=web)
    return assistant


# ---- understanding a page ----------------------------------------------------------------------


def test_page_parts_are_found() -> None:
    info = parse_page(NEWS)
    assert info.title == "Lagos News Today"
    assert info.description.startswith("The latest news from Lagos")
    assert info.headings == ["Lagos News Today", "Market prices fall", "New bus routes"]
    assert (info.links, info.images, info.forms, info.fields, info.buttons) == (3, 2, 1, 1, 1)
    assert info.image_names == ["Traders at Balogun market"]


def test_page_text_is_the_main_part_without_scripts_or_menus() -> None:
    text = parse_page(NEWS).text
    assert "Prices at the main market fell" in text
    assert "Tickets cost the same as before & can be bought" in text
    for hidden in ("do not read this", "color: red", "Sport", "Advertisement", "Subscribe"):
        assert hidden not in text


def test_a_page_inside_one_big_form_is_still_read() -> None:
    page = "<html><body><form><p>" + "Welcome to the council website. " * 10 + "</p></form></body>"
    assert "Welcome to the council website." in parse_page(page).text


def test_menus_hidden_parts_and_icons_are_left_out() -> None:
    page = (
        "<html><body><div role='main'>"
        "<div class='vector-dropdown'><ul><li>Afrikaans</li><li>Hausa</li></ul></div>"
        "<div id='toc'>Contents</div><span aria-hidden='true'>9h</span>"
        "<p hidden>Secret</p><p style='display: none'>Gone</p>"
        "<div class='menu'><div>Inner</div><div>Inner two</div></div>"
        "<p>" + "Braille is a writing system read by touch. " * 6 + "</p>"
        "<img alt='search icon'><img alt='A child reading braille'>"
        "<img alt='A child reading braille'></div>"
        "<p>After the main part</p></body></html>"
    )
    info = parse_page(page)
    assert info.text.startswith("Braille is a writing system")
    for hidden in ("Afrikaans", "Contents", "9h", "Secret", "Gone", "Inner", "After the main"):
        assert hidden not in info.text
    assert info.image_names == ["A child reading braille"]


def test_a_page_without_a_closing_head_is_read() -> None:
    page = "<html><head><title>T</title><body><p>" + "Words to read here. " * 20
    assert "Words to read here." in parse_page(page).text


def test_broken_html_does_not_fail() -> None:
    info = parse_page("<html><body><p>Hello <b>there<p>my friend</div></span><h2>The End")
    assert "Hello there" in info.text and "my friend" in info.text


# ---- reading and describing --------------------------------------------------------------------


def test_opening_a_site_says_how_to_hear_it(browser: Assistant) -> None:
    reply = browser.handle("open news.gov.ng")
    assert reply.startswith("Done. I have opened news.gov.ng")
    assert "Say read the page" in reply and "describe the page" in reply


def test_read_the_page_after_opening_it(browser: Assistant, platform: Any) -> None:
    browser.handle("open news.gov.ng")
    reply = browser.handle("read the page out loud")
    assert reply.startswith("Reading Lagos News Today.")
    assert "Prices at the main market fell" in reply
    assert ("fetch", "https://news.gov.ng") in platform.calls


def test_it_says_it_is_getting_the_page(browser: Assistant, speaker: Any) -> None:
    reply = browser.handle("describe news.gov.ng")
    spoken = list(speaker.spoken)
    waiting = [i for i, said in enumerate(spoken) if "getting the page from news.gov.ng" in said]
    assert waiting and waiting[0] < spoken.index(reply)  # said first, never after the answer


def test_lone_labels_are_left_out_but_headings_stay() -> None:
    page = "<main><h2>History</h2><p>Posted</p><p>" + "Real words in a sentence. " * 12 + "</p>"
    text = parse_page(page + "<p>Share</p></main>").text
    assert text.startswith("History\nReal words") and "Posted" not in text and "Share" not in text


def test_read_it_after_opening_a_site(browser: Assistant) -> None:
    browser.handle("open news.gov.ng")
    assert browser.handle("read it to me").startswith("Reading Lagos News Today.")


def test_long_pages_are_read_a_part_at_a_time(browser: Assistant, pages: Any) -> None:
    long = "<html><body><main>" + "".join(
        f"<p>Sentence {i} about the city.</p>" for i in range(300)
    )
    pages["https://long.gov.ng"] = ("https://long.gov.ng/", long + "</main></body></html>")
    first = browser.handle("read long.gov.ng")
    assert "Say read more to go on" in first
    assert "part 2 of" in browser.handle("read more")


def test_describe_the_page(browser: Assistant) -> None:
    browser.handle("open news.gov.ng")
    reply = browser.handle("what is on this page")
    assert "This page is called: Lagos News Today." in reply
    assert "It says: The latest news from Lagos" in reply
    assert "Its main headings are: Market prices fall; New bus routes." in reply
    assert "3 links and 2 pictures" in reply
    assert "Traders at Balogun market" in reply
    assert "a form to fill in, with 1 box and 1 button" in reply
    assert reply.endswith("Say read the page to hear all its words.")


def test_describe_a_named_site(browser: Assistant) -> None:
    assert "Lagos News Today" in browser.handle("describe news.gov.ng")


def test_a_page_that_needs_the_browser_is_explained(browser: Assistant) -> None:
    browser.handle("open app.gov.ng")
    assert "could not find words to read" in browser.handle("read the page")
    assert "only show in the browser" in browser.handle("describe the page")


def test_nothing_opened_yet(browser: Assistant) -> None:
    assert browser.handle("read the page").startswith("I have not opened a website")
    assert browser.handle("describe this website").startswith("I have not opened a website")


def test_site_down(browser: Assistant) -> None:
    reply = browser.handle("read down.gov.ng")
    assert reply.startswith("Sorry, I could not get the page from down.gov.ng.")


def test_sites_not_allowed_are_not_fetched(browser: Assistant, platform: Any) -> None:
    assert browser.handle("read evil.example") == "That website is not on your approved list."
    assert not [call for call in platform.calls if call[0] == "fetch"]


def test_reading_pages_can_be_turned_off(make_assistant: Any, allowlist: Allowlist) -> None:
    assistant: Assistant = make_assistant(allowlist=allowlist)  # read_pages is off by default
    assistant.handle("open news.gov.ng")
    assert assistant.handle("read the page").startswith("Reading websites aloud is turned off.")
    assert "read the page" not in assistant.handle("open news.gov.ng")


def test_read_it_after_opening_a_document(browser: Assistant, home: Path) -> None:
    (home / "Documents" / "Shopping List.txt").write_text("eggs and bread and milk")
    browser.handle("edit my shopping list")
    reply = browser.handle("read it")
    assert reply.startswith("Reading Shopping List") and "eggs and bread" in reply


def test_describe_after_a_document_asks_for_a_site(browser: Assistant, home: Path) -> None:
    (home / "Documents" / "Shopping List.txt").write_text("eggs")
    browser.handle("edit my shopping list")
    assert browser.handle("describe it").startswith("I have not opened a website")


def test_reading_changes_nothing(browser: Assistant, platform: Any) -> None:
    browser.handle("open news.gov.ng")
    browser.handle("read the page")
    browser.handle("describe the page")
    kinds = {call[0] for call in platform.calls}
    assert kinds <= {"open_url", "fetch"}


# ---- understanding the request -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("said", "action", "url"),
    [
        ("read the page", "read_page", ""),
        ("can you read this website to me", "read_page", ""),
        ("please read the web page aloud", "read_page", ""),
        ("read it out loud", "read_page", ""),
        ("read that", "read_page", ""),
        ("describe the page", "describe_page", ""),
        ("what is on this page", "describe_page", ""),
        ("what's on the website", "describe_page", ""),
        ("tell me about this site", "describe_page", ""),
        ("what does the page say", "describe_page", ""),
        ("what is this page about", "describe_page", ""),
        ("summarise it", "describe_page", ""),
        ("read bbc.co.uk", "read_page", "https://bbc.co.uk"),
        ("describe the site news.gov.ng", "describe_page", "https://news.gov.ng"),
    ],
)
def test_page_requests(web: Allowlist, said: str, action: str, url: str) -> None:
    intent = RuleIntentSource(web).parse(said)
    assert isinstance(intent, ReadPage)
    assert (intent.action, intent.url) == (action, url)


def test_documents_are_still_read_by_name(web: Allowlist) -> None:
    intent = RuleIntentSource(web).parse("read my shopping list")
    assert intent.action == "read_file"


def test_an_address_the_person_did_not_say_is_dropped() -> None:
    invented = ReadPage(action="read_page", url="https://evil.example")
    assert not grounded(invented, "read the page")
    assert grounded(ReadPage(action="read_page"), "read the page")
    assert grounded(
        ReadPage(action="describe_page", url="https://news.gov.ng"), "describe news.gov.ng"
    )


def test_the_model_is_told_about_pages(web: Allowlist, allowlist: Allowlist) -> None:
    assert "read_page" in build_system_prompt(web)
    assert "read_page" not in build_system_prompt(allowlist)


def test_page_actions_are_rate_limited(web: Allowlist, pages: Any) -> None:
    clock = [0.0]
    policy = Policy(web, clock=lambda: clock[0])
    policy.current = "https://news.gov.ng"
    for _ in range(10):
        assert not policy.evaluate(ReadPage(action="read_page")).denied
    assert policy.evaluate(ReadPage(action="read_page")).message_key == "deny_rate_limit"


def test_the_policy_checks_the_remembered_page_again(web: Allowlist) -> None:
    policy = Policy(web)
    policy.current = "https://evil.example"
    assert policy.evaluate(ReadPage(action="read_page")).message_key == "deny_url"


# ---- fetching safely ---------------------------------------------------------------------------


def _check(web: Allowlist) -> Any:
    return lambda url: check_url(url, web)[0]


def test_a_refused_address_is_never_fetched(web: Allowlist) -> None:
    with pytest.raises(PageError) as raised:
        fetch_page("https://evil.example/", _check(web))
    assert raised.value.kind == "blocked"


def test_a_redirect_to_a_refused_address_is_stopped(web: Allowlist) -> None:
    handler = _Redirects(_check(web))
    with pytest.raises(PageError) as raised:
        handler.redirect_request(None, None, 302, "Found", {}, "http://news.gov.ng/")  # type: ignore[arg-type]
    assert raised.value.kind == "blocked"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "192.168.0.10", "169.254.1.1", "::1"])
def test_names_that_lead_to_this_computer_or_the_local_network_are_refused(
    monkeypatch: pytest.MonkeyPatch, address: str
) -> None:
    def resolve(*_: Any, **__: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    with pytest.raises(PageError) as raised:
        _public_address("sneaky.gov.ng")
    assert raised.value.kind == "blocked"


def test_public_addresses_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    def resolve(*_: Any, **__: Any) -> list[Any]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("102.89.1.1", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    _public_address("news.gov.ng")


def test_read_pages_is_off_unless_set() -> None:
    assert Websites().read_pages is False


# ---- D67: spoken site names, and "read out what is on the page" --------------------------------


@pytest.mark.parametrize(
    ("said", "url"),
    [
        ("Open the website gogo.mail.com", "https://mail.google.com"),
        ("This is not your website actually to open. Open google mail.com.",
         "https://mail.google.com"),
        ("open gmail", "https://mail.google.com"),
        ("Mail.com", "https://mail.com"),
        ("open youtube.com for me", "https://youtube.com"),
        ("go to punchng.com", "https://punchng.com"),
    ],
)  # fmt: skip
def test_spoken_site_names(said: str, url: str) -> None:
    from assistant.brain.quick import site_request

    found = site_request(said)
    assert found is not None and found.url == url


@pytest.mark.parametrize(
    "said",
    ["open report.pdf", "open notepad", "open youtube", "what time is it", "read it"],
)
def test_not_sites(said: str) -> None:
    from assistant.brain.quick import site_request

    assert site_request(said) is None


def test_google_mail_opens_gmail(make_assistant: Any, allowlist: Allowlist, platform: Any) -> None:
    sites = allowlist.websites.model_copy(update={"allow_any": True})
    assistant: Assistant = make_assistant(
        allowlist=allowlist.model_copy(update={"websites": sites})
    )
    reply = assistant.handle("This is not your website actually to open. Open google mail.com.")
    assert reply.startswith("Done. I have opened mail.google.com")
    assert ("open_url", "https://mail.google.com") in platform.calls


@pytest.mark.parametrize(
    "said",
    [
        "Read out what is on the page.",
        "read me everything on this site",
        "read out the words on the page please",
        "read what it says on the website",
    ],
)
def test_read_out_what_is_on_the_page(browser: Assistant, said: str) -> None:
    browser.handle("open news.gov.ng")
    assert browser.handle(said).startswith("Reading Lagos News Today.")


def test_a_sign_in_page_is_said_to_need_a_sign_in(browser: Assistant, pages: Any) -> None:
    pages["https://mail.gov.ng"] = (
        "https://accounts.gov.ng/v3/signin/identifier",
        "<html><title>Gmail</title><body><form><input type='email'></form></body></html>",
    )
    pages["https://bank.gov.ng"] = (
        "https://bank.gov.ng/",
        "<html><body><p>Welcome back</p><form><input type='password'></form></body></html>",
    )
    for site in ("mail.gov.ng", "bank.gov.ng"):
        reply = browser.handle(f"describe {site}")
        assert "asks you to sign in first" in reply and "screen reader" in reply


# ---- D70: "openfacebook.com", "read the Wikipedia page", "read the beach" ----------------------


@pytest.mark.parametrize(
    ("said", "url"),
    [
        ("openfacebook.com", "https://facebook.com"),
        ("Openyoutube.com.", "https://youtube.com"),
        ("openai.com", "https://openai.com"),  # a real site, left as it is
        ("open opentable.com", "https://opentable.com"),
    ],
)
def test_open_run_together_with_the_site(said: str, url: str) -> None:
    from assistant.brain.quick import site_request

    found = site_request(said)
    assert found is not None and found.url == url


def test_the_name_before_one_run_together_word(
    make_assistant: Any, allowlist: Allowlist, platform: Any
) -> None:
    sites = allowlist.websites.model_copy(update={"allow_any": True})
    assistant: Assistant = make_assistant(
        allowlist=allowlist.model_copy(update={"websites": sites})
    )
    assistant.set_names(assistant_name="bot")
    assistant.handle("But openfacebook.com.")
    assert ("open_url", "https://facebook.com") in platform.calls


@pytest.mark.parametrize(
    ("name", "means"),
    [
        ("Wikipedia page", True),
        ("the wikipedia website", True),
        ("beach", True),
        ("Facebook page", False),  # another site
        ("wikipedia", False),
        ("page", False),
        ("shopping list", False),
        ("beach holiday", False),
    ],
)
def test_names_that_mean_the_open_page(name: str, means: bool) -> None:
    from assistant.brain.quick import means_open_page

    assert means_open_page(name, "https://en.wikipedia.org/wiki/Lagos") is means


def test_read_the_beach_reads_the_open_page(browser: Assistant) -> None:
    browser.policy.current = "https://news.gov.ng"
    expected = browser.handle("read the page")
    assert "Lagos News Today" in expected
    assert browser.handle("Read the beach.") == expected
    assert browser.handle("Read the News page.") == expected


def test_a_document_called_beach_is_still_read(browser: Assistant, home: Path) -> None:
    (home / "Documents" / "beach.txt").write_text("Sand and sea.", encoding="utf-8")
    browser.policy.current = "https://news.gov.ng"
    assert "Sand and sea." in browser.handle("read the beach")


def test_logo_titles_are_not_part_of_the_page_title() -> None:
    page = (
        "<html><head><title>BBC News</title></head><body><svg><title>Logo</title></svg>"
        "<p>" + "News to read here. " * 20 + "</p><svg><title>Logo</title></svg></body></html>"
    )
    info = parse_page(page)
    assert info.title == "BBC News"
    assert "Logo" not in info.text
