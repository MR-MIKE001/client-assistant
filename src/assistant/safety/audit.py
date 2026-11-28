"""Audit log: JSON Lines, no audio, short transcripts only (brief section 10.3)."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from assistant import __version__

MAX_TEXT = 200


def _utc_now() -> datetime:
    return datetime.now(UTC)


def truncate(value: Any) -> Any:
    """Shorten every string in a JSON-like value. Bytes (possible audio) are never written."""
    if isinstance(value, str):
        return value[:MAX_TEXT]
    if isinstance(value, dict):
        return {str(k)[:MAX_TEXT]: truncate(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [truncate(v) for v in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, bytes | bytearray | memoryview):
        return "[binary removed]"
    return str(value)[:MAX_TEXT]


class AuditLog:
    def __init__(
        self, path: Path, keep_days: int = 90, now: Callable[[], datetime] = _utc_now
    ) -> None:
        self.path = path
        self.session_id = uuid.uuid4().hex
        self._keep = timedelta(days=keep_days)
        self._now = now
        self._lock = threading.Lock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.prune()
        self.write(event="session_start", version=__version__)

    def write(
        self,
        *,
        event: str = "decision",
        state: str = "",
        source: str = "",
        transcript: str | None = None,
        intent: dict[str, Any] | None = None,
        policy: dict[str, Any] | None = None,
        confirmation: str | None = None,
        result: str | None = None,
        error: str | None = None,
        **extra: Any,
    ) -> None:
        entry = {
            "timestamp": self._now().isoformat(timespec="milliseconds"),
            "session_id": self.session_id,
            "event": event,
            "state": state,
            "source": source,
            "transcript": transcript,
            "intent": intent,
            "policy": policy,
            "confirmation": confirmation,
            "result": result,
            "error": error,
            **extra,
        }
        line = json.dumps(truncate(entry), ensure_ascii=False)
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")

    def prune(self) -> None:
        """Remove entries older than keep_days. Lines that cannot be read are removed too."""
        if not self.path.is_file():
            return
        cutoff = self._now() - self._keep
        with self._lock:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
            kept = [line for line in lines if self._is_recent(line, cutoff)]
            if len(kept) != len(lines):
                temp = self.path.with_suffix(".tmp")
                temp.write_text("".join(f"{line}\n" for line in kept), encoding="utf-8")
                temp.replace(self.path)

    @staticmethod
    def _is_recent(line: str, cutoff: datetime) -> bool:
        try:
            return datetime.fromisoformat(json.loads(line)["timestamp"]) >= cutoff
        except (ValueError, KeyError, TypeError):
            return False

    def entries(self) -> list[dict[str, Any]]:
        text = self.path.read_text(encoding="utf-8")
        return [json.loads(line) for line in text.splitlines() if line]
