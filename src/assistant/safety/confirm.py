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


# Spoken answers come through the recogniser as "Yes, please do." or "Okay." (D53).
_YES_START = frozenset({"yes", "yeah", "yep", "yup", "yea", "sure", "ok", "okay", "correct",
                        "confirm", "continue", "absolutely", "definitely", "alright"})  # fmt: skip
_YES_PHRASES = ("go ahead", "do it", "please do", "thats right", "that is right", "all right")
_NO_WORDS = frozenset({"no", "n", "nope", "nah", "cancel", "dont", "not", "never", "stop",
                       "wrong", "wait"})  # fmt: skip
_FILLER = frozenset({"uh", "um", "erm", "er", "oh", "well", "hmm", "mm"})


def classify_answer(text: str) -> bool | None:
    """True for yes, False for no, None for anything unclear.

    Any word of refusal ("no", "don't", "wait", "stop") means no, and a mix of yes and no is
    unclear, so a doubtful answer never counts as yes. Yes needs a short reply that starts
    with a yes word: "yes", "yes please do it", "okay", "yeah sure", "go ahead".
    """
    words = normalise(text).replace("do not", "dont").replace("don't", "dont")
    if words in YES:
        return True
    if words in NO:
        return False
    tokens = [t for t in words.split() if t not in _FILLER]
    # "I said yes", "I say yes please": the answer said again, not a new request (D60)
    while len(tokens) > 2 and tokens[0] == "i" and tokens[1] in ("said", "say"):
        tokens = tokens[2:]
    if not tokens:
        return None
    joined = " ".join(tokens)
    has_no = any(t in _NO_WORDS for t in tokens)
    starts_yes = tokens[0] in _YES_START or joined.startswith(_YES_PHRASES)
    has_yes = starts_yes or any(t in _YES_START for t in tokens)
    if has_no:
        return None if has_yes else False
    if starts_yes and len(tokens) <= 6:
        return True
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
