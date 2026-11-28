"""Screen reader support. The window shows the same wording the voice speaks.

Every text comes from the messages file, through the assistant. This module adds the one thing
plain controls lack: telling the screen reader that the status line changed (a live region).
"""

from __future__ import annotations

import ctypes
import sys

from assistant.app import Assistant

EVENT_OBJECT_LIVEREGIONCHANGED = 0x8019
EVENT_OBJECT_NAMECHANGE = 0x800C
OBJID_CLIENT = -4
CHILDID_SELF = 0


def status_text(assistant: Assistant) -> str:
    label = assistant.messages.get("label_status")
    return f"{label}: {assistant.state_label()}"


def conversation_line(assistant: Assistant, role: str, text: str) -> str:
    key = "said_you" if role == "you" else "said_assistant"
    return assistant.messages.get(key, text=text)


def announce_change(hwnd: int) -> None:
    """Raise the live-region event for a control, so NVDA and JAWS read its new text."""
    if sys.platform != "win32" or not hwnd:
        return
    notify = ctypes.windll.user32.NotifyWinEvent
    notify(EVENT_OBJECT_NAMECHANGE, hwnd, OBJID_CLIENT, CHILDID_SELF)
    notify(EVENT_OBJECT_LIVEREGIONCHANGED, hwnd, OBJID_CLIENT, CHILDID_SELF)
