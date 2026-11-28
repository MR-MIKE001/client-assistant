"""Phase 6: consent record, first-run model check and packaging files."""

from __future__ import annotations

import json
import re
from pathlib import Path

from assistant import consent
from assistant.models import load_manifest, missing
from assistant.safety.audit import AuditLog

REPO = Path(__file__).resolve().parents[1]


def test_consent_must_say_accepted(tmp_path: Path) -> None:
    path = tmp_path / "consent.json"
    assert consent.read_consent(path) is None
    path.write_text('{"accepted": false}')
    assert consent.read_consent(path) is None
    path.write_text("not json")
    assert consent.read_consent(path) is None
    path.write_text(
        '﻿{"accepted": true, "time": "2026-11-28T10:00:00Z", "version": "0.1.0"}', encoding="utf-8"
    )
    assert consent.read_consent(path) is not None


def test_consent_is_written_to_the_audit_log_once(tmp_path: Path) -> None:
    audit = AuditLog(tmp_path / "audit.jsonl")
    record = {"accepted": True, "time": "2026-11-28T10:00:00Z", "version": "0.1.0"}
    marker = tmp_path / "marker.txt"
    assert consent.record_in_audit(audit, record, marker) is True
    assert consent.record_in_audit(audit, record, marker) is False
    entries = [e for e in audit.entries() if e["event"] == "consent"]
    assert len(entries) == 1
    assert entries[0]["accepted_at"] == "2026-11-28T10:00:00Z"
    assert entries[0]["installed_version"] == "0.1.0"


def test_source_runs_do_not_need_consent() -> None:
    assert consent.required() is False


def test_missing_lists_absent_model_files(tmp_path: Path) -> None:
    needed = [e["dest"] for e in load_manifest() if e["group"] in ("llm", "stt", "tts")]
    assert missing(tmp_path) == needed
    assert not any("wake" in name for name in needed)  # non-commercial models never fetched


def test_installer_cannot_skip_consent() -> None:
    script = (REPO / "packaging" / "installer.iss").read_text(encoding="utf-8")
    assert re.search(r"^LicenseFile=.*CONSENT", script, re.M)
    assert "WizardSilent" in script  # silent installs, which skip pages, are refused
    assert "consent.json" in script
    assert re.search(r"ssPostInstall", script)
    assert "models" in script and "audit" in script.lower()  # uninstall asks about both


def test_bundle_excludes_models_and_network_backends() -> None:
    spec = (REPO / "packaging" / "assistant.spec").read_text(encoding="utf-8")
    assert "models" not in re.findall(r"datas\s*=\s*\[(.*?)\]", spec, re.S)[0]
    assert "llama_cpp" in spec and "exclude" in spec.lower()


def test_version_matches_everywhere() -> None:
    from assistant import __version__

    pyproject = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    assert f'version = "{__version__}"' in pyproject
    assert f'#define AppVersion "{__version__}"' in (
        REPO / "packaging" / "installer.iss"
    ).read_text(encoding="utf-8")


def test_manifest_has_no_network_backend() -> None:
    for entry in load_manifest():
        assert not any("rpc" in pattern for pattern in entry.get("extract", []))
    assert json.loads((REPO / "config" / "models.manifest.json").read_text())["files"]
