"""open_folder handler. Version 1 has no code that deletes, moves or overwrites files."""

from __future__ import annotations

import os
from pathlib import Path

from assistant.actions.registry import ActionContext
from assistant.safety.policy import Decision, is_inside


def open_folder(decision: Decision, context: ActionContext) -> str:
    target = decision.target
    if not isinstance(target, Path):
        raise TypeError("open_folder needs an approved path")
    # Check again just before opening, in case the folder was swapped for a link meanwhile.
    real = os.path.realpath(target)
    roots = [os.path.realpath(root.path) for root in context.allowlist.folder_roots]
    if os.path.normcase(real) != os.path.normcase(str(target)) or not any(
        is_inside(real, root) for root in roots
    ):
        return context.messages.get("deny_folder")
    context.platform.open_folder(Path(real))
    return context.messages.get("folder_opened", name=decision.display_name)
