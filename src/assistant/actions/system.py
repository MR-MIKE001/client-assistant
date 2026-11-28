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
    return context.messages.get(
        "status",
        client_name=context.profile.client_name,
        roots=", ".join(root.name for root in allow.folder_roots) or none,
        apps=", ".join(app.name for app in allow.apps) or none,
        sites=", ".join(_site_label(site, context) for site in sites) or none,
    )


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
