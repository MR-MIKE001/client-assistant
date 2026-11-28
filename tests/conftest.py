from __future__ import annotations

import shutil
import socket
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant, ConfigStore
from assistant.brain.quick import RuleIntentSource
from assistant.config import Allowlist, Messages
from assistant.profile import Profile
from assistant.safety.audit import AuditLog
from assistant.safety.policy import Policy

REPO = Path(__file__).resolve().parents[1]


class FakePlatform:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def open_folder(self, path: Path) -> None:
        self.calls.append(("open_folder", str(path)))

    def open_url(self, url: str) -> None:
        self.calls.append(("open_url", url))

    def launch(self, executable: Path) -> None:
        self.calls.append(("launch", str(executable)))

    def open_text_file(self, path: Path) -> None:
        self.calls.append(("open_text_file", str(path)))

    def set_start_with_login(self, enabled: bool, command: str) -> None:
        self.calls.append(("login", str(enabled)))


class FakeSpeaker:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.settings: list[tuple[float, float, str]] = []
        self.cancelled = threading.Event()
        self.block_s = 0.0

    def speak(self, text: str, rate: float, volume: float, voice: str) -> None:
        self.cancelled.clear()
        self.spoken.append(text)
        self.settings.append((rate, volume, voice))
        if self.block_s:
            self.cancelled.wait(self.block_s)

    def cancel(self) -> None:
        self.cancelled.set()


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """A test run must not depend on the network (brief section 12)."""

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    for name in ("Documents/Invoices/2026", "Downloads/Music", "Desktop", "Private"):
        (tmp_path / "home" / name).mkdir(parents=True)
    (tmp_path / "home" / "Documents" / "note.txt").write_text("hello")
    return tmp_path / "home"


@pytest.fixture
def allowlist(home: Path) -> Allowlist:
    return Allowlist.model_validate(
        {
            "folder_roots": [
                {"name": n, "path": str(home / n)} for n in ("Documents", "Downloads", "Desktop")
            ],
            "websites": {"allowed_domains": ["gov.ng", "*.gov.ng", "bank.example"]},
            "apps": [
                {"name": "notepad", "executable": "C:/Windows/System32/notepad.exe"},
                {"name": "calculator", "executable": "C:/Windows/System32/calc.exe"},
            ],
            "risky_actions": ["delete_path", "move_path"],
        }
    )


@pytest.fixture
def policy(allowlist: Allowlist) -> Policy:
    return Policy(allowlist)


@pytest.fixture
def messages() -> Messages:
    return Messages.load("en-GB", REPO / "config")


@pytest.fixture
def platform() -> FakePlatform:
    return FakePlatform()


@pytest.fixture
def speaker() -> FakeSpeaker:
    return FakeSpeaker()


@pytest.fixture
def config_folder(tmp_path: Path) -> Path:
    folder = tmp_path / "config"
    shutil.copytree(REPO / "config", folder)
    return folder


@pytest.fixture
def make_assistant(
    tmp_path: Path,
    allowlist: Allowlist,
    messages: Messages,
    platform: FakePlatform,
    speaker: FakeSpeaker,
    config_folder: Path,
) -> Callable[..., Assistant]:
    def build(**overrides: Any) -> Assistant:
        profile = Profile(client_name="Ada")
        allow = overrides.pop("allowlist", allowlist)
        timeout = overrides.pop("confirm_timeout", 0.3)
        values: dict[str, Any] = {
            "store": ConfigStore(config_folder, tmp_path / "settings.yaml", profile),
            "messages": messages,
            "profile": profile,
            "policy": Policy(allow),
            "platform": platform,
            "audit": AuditLog(tmp_path / "audit.jsonl"),
            "intents": RuleIntentSource(allow),
            "speaker": speaker,
            **overrides,
        }
        assistant = Assistant(**values)
        assistant.confirmer.timeout_s = timeout
        return assistant

    return build


@pytest.fixture
def assistant(make_assistant: Callable[..., Assistant]) -> Assistant:
    return make_assistant()
