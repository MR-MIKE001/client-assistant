"""open_url handler."""

from __future__ import annotations

from assistant.actions.registry import ActionContext
from assistant.safety.policy import Decision, check_url


def open_url(decision: Decision, context: ActionContext) -> str:
    if not isinstance(decision.target, str):
        raise TypeError("open_url needs an approved URL")
    try:
        url, host = check_url(decision.target, context.allowlist)
    except ValueError:
        return context.messages.get("deny_url")
    context.platform.open_url(url)
    return context.messages.get("url_opened", name=host)
