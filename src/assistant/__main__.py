"""Entry point.

client-assistant            the window and tray (Phase 5)
client-assistant --console  a text console, with voice and hotkeys
client-assistant --console --no-audio   text only
"""

from __future__ import annotations

import argparse
import sys

from assistant.runtime import Runtime, build_runtime


def run_console(runtime: Runtime, with_audio: bool) -> None:
    assistant = runtime.assistant

    def show(role: str, text: str) -> None:
        if role == "assistant":
            print(text, flush=True)

    assistant.on_message(show)
    runtime.start(with_audio=with_audio)
    print(assistant.messages.get("console_intro"), flush=True)
    try:
        for line in sys.stdin:
            if line.strip().lower() in ("quit", "exit"):
                break
            assistant.submit(line, "typed")
            assistant.wait_idle()
    except KeyboardInterrupt:
        pass
    runtime.close()


def refuse_without_consent() -> int:
    import ctypes

    from assistant.config import Messages

    messages = Messages.load()
    ctypes.windll.user32.MessageBoxW(
        None, messages.get("consent_missing"), messages.get("app_title"), 0x10
    )
    return 2


def main(argv: list[str] | None = None) -> int:
    if (argv if argv is not None else sys.argv[1:])[:1] == ["--llm-worker"]:
        from assistant.brain import worker

        return worker.main()
    parser = argparse.ArgumentParser(prog="client-assistant")
    parser.add_argument("--console", action="store_true", help="use a text console, not a window")
    parser.add_argument("--no-audio", action="store_true", help="no microphone, speech or hotkeys")
    args = parser.parse_args(argv)
    from assistant import consent

    record = consent.read_consent()
    if consent.required() and record is None:
        return refuse_without_consent()
    runtime = build_runtime(with_speech=not args.no_audio)
    first_start = record is not None and consent.record_in_audit(runtime.assistant.audit, record)
    if first_start and record is not None and record.get("start_with_login"):
        # The installer's "start when I sign in" choice, applied for this user.
        from assistant.ui.window import login_command

        runtime.assistant.store.save("app", "start_with_login", True)
        runtime.platform.set_start_with_login(True, login_command())
    if args.console:
        run_console(runtime, with_audio=not args.no_audio)
        return 0
    from assistant.ui.window import run_window  # type: ignore[import-untyped,unused-ignore]

    return int(run_window(runtime))


if __name__ == "__main__":
    raise SystemExit(main())
