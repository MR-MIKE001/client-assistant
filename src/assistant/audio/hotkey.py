"""Global hotkeys, which work without the window having focus (library: keyboard)."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from typing import Any

log = logging.getLogger(__name__)


class HotkeyError(Exception):
    pass


class Hotkeys:
    def __init__(self) -> None:
        self._handles: list[Any] = []

    def add(self, combination: str, callback: Callable[[], None]) -> None:
        import keyboard

        def safe() -> None:
            try:
                callback()
            except Exception:
                log.exception("hotkey handler failed")

        try:
            # suppress=False: the keys still reach other programs such as the screen reader.
            self._handles.append(keyboard.add_hotkey(combination, safe, suppress=False))
        except Exception as exc:
            raise HotkeyError(f"{combination}: {exc}") from exc

    def remove_all(self) -> None:
        import keyboard

        for handle in self._handles:
            with contextlib.suppress(KeyError, ValueError):
                keyboard.remove_hotkey(handle)
        self._handles.clear()
