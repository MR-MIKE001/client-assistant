"""State machine definitions (brief section 5.1)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from enum import Enum


class State(str, Enum):  # noqa: UP042 - a str subclass keeps JSON output simple on 3.11
    IDLE = "IDLE"
    LISTENING = "LISTENING"
    THINKING = "THINKING"
    CONFIRMING = "CONFIRMING"
    ACTING = "ACTING"
    SPEAKING = "SPEAKING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"


_S = State
# STOPPED can be entered from every state, so it is not listed here.
TRANSITIONS: dict[State, frozenset[State]] = {
    _S.IDLE: frozenset({_S.LISTENING, _S.THINKING, _S.SPEAKING, _S.PAUSED}),
    _S.LISTENING: frozenset({_S.THINKING, _S.IDLE, _S.SPEAKING, _S.PAUSED, _S.CONFIRMING}),
    _S.THINKING: frozenset({_S.CONFIRMING, _S.ACTING, _S.SPEAKING, _S.IDLE, _S.PAUSED}),
    _S.CONFIRMING: frozenset({_S.ACTING, _S.SPEAKING, _S.IDLE, _S.LISTENING}),
    _S.ACTING: frozenset({_S.SPEAKING, _S.IDLE, _S.PAUSED}),
    _S.SPEAKING: frozenset({_S.IDLE, _S.CONFIRMING, _S.PAUSED, _S.LISTENING}),
    _S.PAUSED: frozenset({_S.IDLE, _S.SPEAKING}),
    _S.STOPPED: frozenset({_S.IDLE}),
}


class InvalidTransition(Exception):
    pass


class Stopped(Exception):
    """Raised when work must end because the user asked to stop."""


class StateMachine:
    """Holds the current state and the shared stop event (brief section 10.4)."""

    def __init__(self) -> None:
        self._state = State.IDLE
        self._lock = threading.RLock()
        self._listeners: list[Callable[[State], None]] = []
        self.stop_event = threading.Event()
        # Grows on every stop, so work begun before a stop can never continue after a restart.
        self.epoch = 0

    @property
    def state(self) -> State:
        return self._state

    def subscribe(self, listener: Callable[[State], None]) -> None:
        self._listeners.append(listener)

    def to(self, new: State, epoch: int | None = None) -> None:
        """Move to a new state. Every transition checks the stop event first."""
        with self._lock:
            self.check_stop(epoch)
            if new is self._state:
                return
            if new not in TRANSITIONS[self._state]:
                raise InvalidTransition(f"{self._state.value} -> {new.value}")
            self._state = new
        self._notify(new)

    def check_stop(self, epoch: int | None = None) -> None:
        if self.stop_event.is_set() or (epoch is not None and epoch != self.epoch):
            raise Stopped

    def stop(self) -> bool:
        """Set the stop event from any thread and any state. True if it was not already set."""
        with self._lock:
            fresh = not self.stop_event.is_set()
            self.stop_event.set()
            if fresh:
                self.epoch += 1
            self._state = State.STOPPED
        if fresh:
            self._notify(State.STOPPED)
        return fresh

    def refresh(self) -> None:
        """Tell the listeners again: what the state means has changed, not the state."""
        self._notify(self.state)

    def force_pause(self) -> None:
        """Pause from any state except STOPPED. Work in progress is abandoned."""
        with self._lock:
            self.check_stop()
            self.epoch += 1
            self._state = State.PAUSED
        self._notify(State.PAUSED)

    def start_again(self) -> None:
        with self._lock:
            if self._state is not State.STOPPED:
                return
            self.stop_event.clear()
            self._state = State.IDLE
        self._notify(State.IDLE)

    def _notify(self, state: State) -> None:
        for listener in list(self._listeners):
            listener(state)
