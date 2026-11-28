from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from assistant import __version__
from assistant.app import Assistant
from assistant.safety.audit import AuditLog

FIELDS = {"timestamp", "session_id", "state", "intent", "policy", "confirmation", "result", "error"}


def test_header_has_the_version(tmp_path: Path) -> None:
    header = AuditLog(tmp_path / "a.jsonl").entries()[0]
    assert (header["event"], header["version"]) == ("session_start", __version__)


def test_one_entry_per_decision_with_all_fields(assistant: Assistant) -> None:
    requests = ["open Documents", "open Private folder", "delete my Downloads", "status", "blah"]
    for text in requests:
        assistant.handle(text)
    entries = [e for e in assistant.audit.entries() if e["event"] == "decision"]
    assert [e["transcript"] for e in entries] == requests
    assert all(set(e) >= FIELDS for e in entries)
    assert [e["policy"]["outcome"] for e in entries] == ["allow", "deny", "deny", "allow", "allow"]
    assert datetime.fromisoformat(entries[0]["timestamp"]).utcoffset() == timedelta(0)


def test_text_is_truncated_and_audio_is_never_written(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "a.jsonl")
    log.write(transcript="x" * 5000, intent={"url": "y" * 5000, "audio": b"\x00\x01"})
    entry = log.entries()[-1]
    assert len(entry["transcript"]) == 200
    assert len(entry["intent"]["url"]) == 200
    assert entry["intent"]["audio"] == "[binary removed]"


def test_newlines_cannot_forge_entries(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "a.jsonl")
    log.write(transcript='hi\n{"event":"decision"}')
    assert len((tmp_path / "a.jsonl").read_text().splitlines()) == 2


def test_old_entries_are_pruned(tmp_path: Path) -> None:
    path = tmp_path / "a.jsonl"
    now = datetime.now(UTC)
    old, recent = now - timedelta(days=91), now - timedelta(days=89)
    path.write_text(
        "".join(
            json.dumps({"timestamp": t.isoformat(), "event": "x"}) + "\n" for t in (old, recent)
        )
        + "broken line\n"
    )
    entries = AuditLog(path, keep_days=90).entries()
    assert [e["event"] for e in entries] == ["x", "session_start"]
    assert entries[0]["timestamp"] == recent.isoformat()
