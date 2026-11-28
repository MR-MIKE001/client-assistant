"""open_app handler. Phase 1: a stub that opens nothing."""

from __future__ import annotations

from assistant.actions.registry import ActionContext
from assistant.safety.policy import Decision


def open_app(decision: Decision, context: ActionContext) -> str:
    return context.messages.get("app_not_ready")
