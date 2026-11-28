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
    for app in apps[:2]:
        examples.append(_example(f"please open {app} for me", action="open_app", name=app))
    for site in sites[:1]:
        examples.append(_example(f"take me to {site}", action="open_url", url=f"https://{site}"))
    return (
        "You turn one spoken request into one JSON object. You never do the action yourself.\n"
        f"Folder roots: {', '.join(roots)}. If no root is named, use {first}.\n"
        f"Apps: {', '.join(apps) or 'none'}.\n"
        f"Websites: {', '.join(sites) or 'none'}.\n"
        "A named folder goes in subpath. Use action answer only for general knowledge questions, "
        "in one short sentence. If the request is unclear, use unknown.\n"
        "Examples:\n" + "\n".join(examples)
    )


def build_prompt(system: str, request: str) -> str:
    """ChatML for Qwen2.5. Special markers in the request are removed, so it stays one user turn."""
    clean = " ".join(request.replace("<|", "").replace("|>", "").split())[:300]
    return (
        f"<|im_start|>system\n{system}<|im_end|>\n"
        f"<|im_start|>user\n{clean}<|im_end|>\n"
        "<|im_start|>assistant\n"
    )
