"""The system prompt. It is built once from the allowlist, so its tokens can stay cached."""

from __future__ import annotations

import json

from assistant.config import Allowlist


def _example(request: str, **intent: str) -> str:
    return f"{request} => {json.dumps(intent, separators=(',', ':'))}"


def build_system_prompt(allowlist: Allowlist) -> str:
    roots = [root.name for root in allowlist.folder_roots] or ["Documents"]
    apps = [app.name for app in allowlist.apps]
    sites = [site.removeprefix("*.") for site in allowlist.websites.allowed_domains]
    sites = list(dict.fromkeys(sites))
    first = roots[0]
    last = roots[-1]
    any_site = (
        ", or any other website (use its usual address)" if allowlist.websites.allow_any else ""
    )
    files = (
        "To read or edit a document, use open_file with the document name as said.\n"
        if allowlist.files.enabled
        else ""
    )
    any_app = (
        ", and any other app installed on this computer (put the app name as said)"
        if allowlist.installed_apps.enabled
        else ""
    )
    examples = [
        _example(f"open my {first}", action="open_folder", root=first, subpath=""),
        _example("open the Photos folder", action="open_folder", root=first, subpath="Photos"),
        _example(
            f"abeg show me Letters inside {last}",
            action="open_folder",
            root=last,
            subpath="Letters",
        ),
        _example("go to example.com", action="open_url", url="https://example.com"),
        _example("open the site news.example.org", action="open_url", url="https://news.example.org"),
        _example("start word", action="open_app", name="word"),
        _example("I want to edit my shopping list", action="open_file", name="shopping list"),
        _example("can you bring out whatsapp for me", action="open_app", name="whatsapp"),
        _example("what can you help me with", action="status"),
        _example("I no hear you, talk am again", action="repeat_last"),
        _example("you are talking too fast", action="adjust_speech", change="slower"),
        _example("I can't hear you well", action="adjust_speech", change="louder"),
        _example("that is enough, stop", action="stop"),
        _example("wait small", action="pause"),
        _example("delete my photos", action="delete_path"),
        _example("move the letter to Desktop", action="move_path"),
        _example("replace my old file with this one", action="overwrite_path"),
        _example("download and install zoom", action="install_app"),
        _example("turn on bluetooth", action="change_setting"),
        _example("how many days are in a week", action="answer", text="There are seven days in a week."),
        _example("hmm the thing for there", action="unknown"),
    ]  # fmt: skip
    if allowlist.files.enabled:
        files += (
            "To read a document aloud, use read_file. To play a song or video, or show a "
            "picture, use open_file with its name.\n"
        )
        examples += [
            _example("can you read my shopping list to me", action="read_file",
                     name="shopping list"),
            _example("play the song calm down", action="open_file", name="calm down"),
            _example("show me the picture of the beach", action="open_file", name="beach"),
        ]  # fmt: skip
    if allowlist.files.create:
        files += (
            "To make a new folder use create_folder (the new folder name goes last in subpath); "
            "to make a new text file use create_file, with the person's own words in text.\n"
        )
        examples += [
            _example(f"make a new folder called Receipts in {first}", action="create_folder",
                     root=first, subpath="Receipts"),
            _example("create a file called ideas saying call mum tomorrow", action="create_file",
                     root=first, subpath="", name="ideas", text="call mum tomorrow"),
        ]  # fmt: skip
    if allowlist.files.add_text:
        files += "To add words to the end of a text file, use add_text.\n"
        examples.append(
            _example("add buy milk to my shopping list", action="add_text",
                     name="shopping list", text="buy milk")
        )  # fmt: skip
    if allowlist.typing.enabled:
        files += (
            "Typing goes into the document that is open (Notepad, WordPad or Word), never a new "
            "file: use type_text with the person's own words in text; use write_text with the "
            "topic when they ask you to write or list something for them; use editor_key for "
            "new_line, undo, redo, save or delete_word.\n"
        )
        examples += [
            _example("in the notepad type I am a boy", action="type_text", name="notepad",
                     text="I am a boy"),
            _example("put down dear sir comma", action="type_text", name="", text="dear sir,"),
            _example("help me type the 36 states in Nigeria", action="write_text",
                     topic="the 36 states in Nigeria"),
            _example("can you write a short letter to my landlord about the rent",
                     action="write_text", topic="a short letter to my landlord about the rent"),
            _example("go to the next line", action="editor_key", key="new_line"),
            _example("save what I typed", action="editor_key", key="save"),
        ]  # fmt: skip
    if allowlist.websites.enabled and allowlist.websites.read_pages:
        files += (
            "To read a website's words aloud use read_page; to say what is on it use "
            "describe_page. Leave url empty for the page opened last.\n"
        )
        examples += [
            _example("read the page out loud", action="read_page", url=""),
            _example("what is on this website", action="describe_page", url=""),
            _example("read me the news on example.com", action="read_page",
                     url="https://example.com"),
        ]  # fmt: skip
    for app in apps[:2]:
        examples.append(_example(f"please open {app} for me", action="open_app", name=app))
    for site in sites[:1]:
        examples.append(_example(f"take me to {site}", action="open_url", url=f"https://{site}"))
    return (
        "You turn one spoken request into one JSON object. You never do the action yourself.\n"
        f"Folder roots: {', '.join(roots)}. If no root is named, use {first}.\n"
        f"Apps: {', '.join(apps) or 'none'}{any_app}.\n"
        f"Websites: {', '.join(sites) or 'none'}{any_site}.\n"
        f"{files}"
        "A named folder goes in subpath. Use action answer only for general knowledge questions, "
        "in one short sentence. If the request is unclear, use unknown.\n"
        "Examples:\n" + "\n".join(examples)
    )


WRITE_SYSTEM = (
    "You write text that a person will put in their document. Write only what they ask for, in "
    "plain British English. No title unless asked, no introduction, no notes, no markdown, no "
    "asterisks. For a list, put one item on each line, without numbers or bullets. Keep it "
    "under 250 words. Be accurate; if you are not sure of a fact, leave it out."
)


def build_write_prompt(topic: str) -> str:
    """D61: ChatML asking for plain text, for example "a short letter to my landlord"."""
    clean = " ".join(topic.replace("<|", "").replace("|>", "").split())[:200]
    return (
        f"<|im_start|>system\n{WRITE_SYSTEM}<|im_end|>\n"
        f"<|im_start|>user\nWrite {clean}.<|im_end|>\n"
        "<|im_start|>assistant\n"
    )


def build_prompt(system: str, request: str) -> str:
    """ChatML for Qwen2.5. Special markers in the request are removed, so it stays one user turn."""
    clean = " ".join(request.replace("<|", "").replace("|>", "").split())[:300]
    return (
        f"<|im_start|>system\n{system}<|im_end|>\n"
        f"<|im_start|>user\n{clean}<|im_end|>\n"
        "<|im_start|>assistant\n"
    )
