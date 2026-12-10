"""The action registry: the only route from an approved decision to a handler."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from assistant.brain.schemas import KNOWN_ACTIONS, RESERVED_ACTIONS
from assistant.config import Allowlist, Messages
from assistant.platform_adapter import Platform
from assistant.profile import Profile
from assistant.safety.policy import Decision, Outcome

if TYPE_CHECKING:
    from assistant.actions.reading import Reader
    from assistant.app_catalog import AppCatalog


@dataclass
class ActionContext:
    """What handlers may use. ``speech`` and ``last_reply`` are supplied by the app."""

    platform: Platform
    messages: Messages
    allowlist: Allowlist
    profile: Profile
    check_stop: Callable[[], None]
    last_reply: Callable[[], str]
    adjust_speech: Callable[[str], str]
    catalog: AppCatalog | None = None
    reader: Reader | None = None  # D56: the document being read aloud


Handler = Callable[[Decision, ActionContext], str]


class NotApproved(Exception):
    pass


class Registry:
    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}

    def register(self, action: str, handler: Handler) -> None:
        if action not in KNOWN_ACTIONS or action in RESERVED_ACTIONS:
            raise ValueError(f"{action} cannot have a handler")
        if action in self._handlers:
            raise ValueError(f"{action} is already registered")
        self._handlers[action] = handler

    def actions(self) -> frozenset[str]:
        return frozenset(self._handlers)

    def run(self, decision: Decision, context: ActionContext, *, confirmed: bool = False) -> str:
        """Run the handler for an approved decision and return the reply text."""
        approved = decision.outcome is Outcome.ALLOW or (
            decision.outcome is Outcome.CONFIRM and confirmed
        )
        if not approved:
            raise NotApproved(decision.intent.action)
        context.check_stop()
        return self._handlers[decision.intent.action](decision, context)


def build_registry(**overrides: Any) -> Registry:
    from assistant.actions import apps, browser, editor, files, pages, system

    registry = Registry()
    handlers: dict[str, Handler] = {
        "open_folder": files.open_folder,
        "open_url": browser.open_url,
        "open_app": apps.open_app,
        "open_file": files.open_file,
        "create_folder": files.create_folder,
        "create_file": files.create_file,
        "add_text": files.add_text,
        "read_file": files.read_file,
        "read_more": system.read_more,
        "read_page": pages.read_page,
        "describe_page": pages.describe_page,
        "type_text": editor.type_text,
        "write_text": editor.type_text,  # becomes type_text once written (D61)
        "editor_key": editor.editor_key,
        "status": system.status,
        "repeat_last": system.repeat_last,
        "answer": system.answer,
        "unknown": system.unknown,
        "adjust_speech": system.adjust_speech,
        **overrides,
    }
    for action, handler in handlers.items():
        registry.register(action, handler)
    return registry
