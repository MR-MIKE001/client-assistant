"""Yes/no confirmation with a timeout; one pending at a time (brief section 10.2)."""

from __future__ import annotations

import re
import threading
import time
from enum import Enum

YES = frozenset({"yes", "y", "yes please", "yeah", "yep", "confirm", "continue", "go ahead"})
NO = frozenset({"no", "n", "no thanks", "nope", "cancel", "do not", "dont", "never mind"})


class ConfirmResult(str, Enum):  # noqa: UP042
    YES = "yes"
    NO = "no"
    TIMEOUT = "timeout"
    STOPPED = "stopped"


def normalise(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", "", text.lower())).strip()


def classify_answer(text: str) -> bool | None:
    """True for yes, False for no, None for anything else. Only exact phrases count as yes."""
    words = normalise(text)
    if words in YES:
        return True
    if words in NO:
        return False
    return None


class AlreadyPending(Exception):
    pass


class Confirmer:
    def __init__(self, timeout_s: float, stop_event: threading.Event) -> None:
        self.timeout_s = timeout_s
        self._stop = stop_event
        self._lock = threading.Lock()
        self._pending = False
        self._answered = threading.Event()
        self._answer: bool | None = None

    @property
    def pending(self) -> bool:
        return self._pending

    def begin(self) -> None:
        with self._lock:
            if self._pending:
                raise AlreadyPending
            self._pending = True
            self._answer = None
            self._answered.clear()

    def answer(self, yes: bool) -> bool:
        """Give an answer from any thread. The first answer wins. False if nothing is pending."""
        with self._lock:
            if not self._pending or self._answered.is_set():
                return False
            self._answer = yes
            self._answered.set()
            return True

    def wait(self) -> ConfirmResult:
        """Block until answered, stopped or timed out. Anything but an explicit yes cancels."""
        deadline = time.monotonic() + self.timeout_s
        try:
            while True:
                if self._stop.is_set():
                    return ConfirmResult.STOPPED
                if self._answered.wait(0.05):
                    if self._stop.is_set():
                        return ConfirmResult.STOPPED
                    return ConfirmResult.YES if self._answer is True else ConfirmResult.NO
                if time.monotonic() >= deadline:
                    return ConfirmResult.TIMEOUT
        finally:
            with self._lock:
                self._pending = False
