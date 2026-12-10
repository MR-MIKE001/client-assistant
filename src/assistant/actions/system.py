"""Handlers that only speak: status, repeat, answer, unknown and speech settings."""

from __future__ import annotations

from assistant.actions.registry import ActionContext
from assistant.brain.schemas import AdjustSpeech, Answer
from assistant.safety.policy import Decision


def _site_label(entry: str, context: ActionContext) -> str:
    if entry.startswith("*."):
        return context.messages.get("and_subdomains", name=entry[2:])
    return entry


def status(decision: Decision, context: ActionContext) -> str:
    none = context.messages.get("none_listed")
    allow = context.allowlist
    sites = allow.websites.allowed_domains if allow.websites.enabled else ()
    apps = context.messages.get(
        "status_listed_apps", apps=", ".join(app.name for app in allow.apps) or none
    )
    catalog = context.catalog
    if catalog is not None and catalog.enabled and catalog.apps:
        examples = [app.name for app in catalog.apps if app.name in _WELL_KNOWN][:4]
        apps = context.messages.get(
            "status_installed_apps", examples=", ".join(examples or [a.name for a in allow.apps])
        )
    return context.messages.get(
        "status",
        client_name=context.profile.client_name,
        roots=", ".join(root.name for root in allow.folder_roots) or none,
        apps=apps,
        sites=context.messages.get("status_any_site")
        if allow.websites.enabled and allow.websites.allow_any
        else context.messages.get(
            "status_listed_sites",
            sites=", ".join(_site_label(site, context) for site in sites) or none,
        ),
        files=" ".join(
            part.strip()
            for part, wanted in (
                (context.messages.get("status_files"), allow.files.enabled),
                (context.messages.get("status_reading"), allow.files.enabled),
                (context.messages.get("status_pages"), allow.websites.read_pages),
                (
                    context.messages.get("status_writing"),
                    allow.files.create or allow.files.add_text,
                ),
            )
            if wanted
        ),
    )


# Familiar apps named as examples when every installed app may be opened.
_WELL_KNOWN = (
    "WhatsApp",
    "Microsoft Word",
    "Word",
    "Google Chrome",
    "Microsoft Edge",
    "Calculator",
    "Notepad",
    "File Explorer",
    "Paint",
    "Camera",
    "Photos",
    "Media Player",
)


def read_more(decision: Decision, context: ActionContext) -> str:
    """D56: "read more" continues the document being read aloud."""
    from assistant.actions.files import next_part

    return next_part(context)


def repeat_last(decision: Decision, context: ActionContext) -> str:
    return context.last_reply() or context.messages.get("nothing_to_repeat")


def answer(decision: Decision, context: ActionContext) -> str:
    text = decision.intent.text.strip() if isinstance(decision.intent, Answer) else ""
    return text or context.messages.get("empty_answer")


def unknown(decision: Decision, context: ActionContext) -> str:
    return context.messages.get("not_understood")


def adjust_speech(decision: Decision, context: ActionContext) -> str:
    if not isinstance(decision.intent, AdjustSpeech):
        raise TypeError("adjust_speech needs an AdjustSpeech intent")
    return context.adjust_speech(decision.intent.change)
