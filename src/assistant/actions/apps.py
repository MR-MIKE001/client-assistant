"""open_app handler.

An allowlisted app runs its fixed executable path, with no arguments. An installed app (D42) is
started by its Windows app ID, and only if the catalog still lists it as allowed.
"""

from __future__ import annotations

from pathlib import Path

from assistant.actions.registry import ActionContext
from assistant.app_catalog import InstalledApp
from assistant.safety.policy import Decision


def open_app(decision: Decision, context: ActionContext) -> str:
    target = decision.target
    if isinstance(target, InstalledApp):
        catalog = context.catalog
        if catalog is None or not catalog.contains(target):
            return context.messages.get("deny_app")
        context.platform.launch_app_id(target.app_id)
        return context.messages.get("app_opened", name=decision.display_name)
    if not isinstance(target, Path):
        raise TypeError("open_app needs an approved executable")
    approved = {app.executable for app in context.allowlist.apps}
    if target not in approved:
        return context.messages.get("deny_app")
    if not target.is_file():
        return context.messages.get("app_missing", name=decision.display_name)
    context.platform.launch(target)
    return context.messages.get("app_opened", name=decision.display_name)
