"""The installer's consent record (brief Phase 6 and section 14).

The installer writes ``consent.json`` only after the person accepts the consent text. The installed
app will not run without it. On each user's first start, the acceptance, its time and the version
are written to that user's audit log.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from assistant.config import data_dir, expand_env


def consent_file() -> Path:
    return Path(expand_env("%PROGRAMDATA%")) / "ClientAssistant" / "consent.json"


def read_consent(path: Path | None = None) -> dict[str, Any] | None:
    try:
        record = json.loads((path or consent_file()).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(record, dict) or record.get("accepted") is not True:
        return None
    return record


def required() -> bool:
    """Only the installed build needs the record; running from source is development."""
    return bool(getattr(sys, "frozen", False))


def record_in_audit(audit: Any, record: dict[str, Any], marker: Path | None = None) -> bool:
    """Write the acceptance to this user's audit log once. True if it was written now."""
    marker = marker or data_dir() / "consent-recorded.txt"
    stamp = str(record.get("time", ""))
    try:
        if marker.read_text(encoding="utf-8") == stamp:
            return False
    except OSError:
        pass
    audit.write(
        event="consent",
        result="accepted",
        accepted_at=stamp,
        installed_version=str(record.get("version", "")),
        start_with_login=bool(record.get("start_with_login", False)),
    )
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(stamp, encoding="utf-8")
    return True
