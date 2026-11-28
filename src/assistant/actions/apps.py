"""open_app handler. Runs only the fixed executable path from the allowlist, with no arguments."""

from __future__ import annotations

from pathlib import Path

from assistant.actions.registry import ActionContext
from assistant.safety.policy import Decision


def open_app(decision: Decision, context: ActionContext) -> str:
    target = decision.target
    if not isinstance(target, Path):
        raise TypeError("open_app needs an approved executable")
    approved = {app.executable for app in context.allowlist.apps}
    if target not in approved:
        return context.messages.get("deny_app")
    if not target.is_file():
        return context.messages.get("app_missing", name=decision.display_name)
    context.platform.launch(target)
    return context.messages.get("app_opened", name=decision.display_name)
