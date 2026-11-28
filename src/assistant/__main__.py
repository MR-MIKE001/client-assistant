"""Entry point. Phase 1: a text console."""

from __future__ import annotations

import logging
import sys

from assistant.app import Assistant, ConfigStore
from assistant.brain.quick import RuleIntentSource
from assistant.config import Messages, config_dir, data_dir, load_allowlist
from assistant.platform_adapter import get_platform
from assistant.profile import load_profile
from assistant.safety.audit import AuditLog
from assistant.safety.policy import Policy


def build_assistant() -> Assistant:
    profile = load_profile()
    store = ConfigStore(config_dir(), data_dir() / "settings.yaml", profile)
    config = store.get()
    logging.basicConfig(level=config.app.log_level)
    allowlist = load_allowlist()
    return Assistant(
        store=store,
        messages=Messages.load(config.app.language),
        profile=profile,
        policy=Policy(allowlist, config.confirm.require_for),
        platform=get_platform(),
        audit=AuditLog(config.audit.path, config.audit.keep_days),
        intents=RuleIntentSource(allowlist),
    )


def run_console(assistant: Assistant) -> None:
    def show(role: str, text: str) -> None:
        if role == "assistant":
            print(text, flush=True)

    assistant.on_message(show)
    assistant.start_worker()
    assistant.greet()
    print(assistant.messages.get("console_intro"), flush=True)
    for line in sys.stdin:
        if line.strip().lower() in ("quit", "exit"):
            break
        assistant.submit(line, "typed")
    assistant.wait_idle()
    assistant.shutdown()


def main() -> int:
    run_console(build_assistant())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
