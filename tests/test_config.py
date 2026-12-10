from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from assistant.config import (
    Allowlist,
    ConfigError,
    Messages,
    expand_env,
    load_allowlist,
    load_config,
    save_user_setting,
)
from assistant.profile import Profile, load_profile

REPO = Path(__file__).resolve().parents[1]


def test_shipped_files_load(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", "C:\\Local")
    monkeypatch.setenv("USERPROFILE", "C:\\Users\\ada")
    config = load_config(REPO / "config")
    assert config.audit.path == Path("C:/Local/ClientAssistant/audit.jsonl")
    allow = load_allowlist(REPO / "config")
    assert allow.folder_roots[0].path == Path("C:/Users/ada/Documents")
    assert allow.websites.allowed_domains == ("gov.ng", "*.gov.ng")
    assert load_profile(REPO / "config" / "profile.example.yaml").client_name == "Ada"


def test_undefined_variable_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOT_SET_ANYWHERE", raising=False)
    with pytest.raises(ValueError, match="NOT_SET_ANYWHERE"):
        expand_env("%NOT_SET_ANYWHERE%/x")


@pytest.mark.parametrize(
    "data",
    [
        {"apps": [{"name": "calculator", "executable": "calc.exe"}]},
        {"apps": [{"name": "x", "executable": "\\\\server\\x.exe"}]},
        {"folder_roots": [{"name": "x", "path": "Documents"}]},
        {"folder_roots": [{"name": "x", "path": "//server/share"}]},
        {"websites": {"allowed_schemes": ["http"]}},
        {"websites": {"allowed_domains": ["*"]}},
        {"websites": {"allowed_domains": ["*.ng"]}},
        {"websites": {"allowed_domains": ["https://gov.ng"]}},
        {"surprise": True},
    ],
)
def test_unsafe_allowlists_are_rejected(data: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Allowlist.model_validate(data)


def test_allowlist_is_read_only(allowlist: Allowlist) -> None:
    with pytest.raises(ValidationError):
        allowlist.apps = ()  # type: ignore[misc]
    with pytest.raises(AttributeError):
        allowlist.websites.allowed_domains.append("evil.example")  # type: ignore[attr-defined]


def test_user_settings_cannot_weaken_safety(config_folder: Path, tmp_path: Path) -> None:
    user = tmp_path / "settings.yaml"
    user.write_text(
        yaml.safe_dump(
            {
                "speech_output": {"rate": 1.3},
                "confirm": {"require_for": [], "timeout_s": 999},
                "audit": {"path": "C:/elsewhere.jsonl"},
                "activation": {"stop_hotkey": "", "wake_enabled": False},
            }
        )
    )
    config = load_config(config_folder, user)
    assert config.speech_output.rate == 1.3
    assert config.activation.wake_enabled is False
    assert config.confirm.timeout_s == 15
    assert "delete_path" in config.confirm.require_for
    assert config.activation.stop_hotkey == "ctrl+alt+s"
    assert config.audit.path.name == "audit.jsonl"


@pytest.mark.parametrize("text", ["speech_output: {rate: 99}", "::: not yaml [", "- a list"])
def test_broken_user_settings_fall_back(config_folder: Path, tmp_path: Path, text: str) -> None:
    user = tmp_path / "settings.yaml"
    user.write_text(text)
    assert load_config(config_folder, user).speech_output.rate == 1.0


def test_only_comfort_settings_can_be_saved(tmp_path: Path) -> None:
    user = tmp_path / "settings.yaml"
    save_user_setting(user, "ui", "large_text", True)
    assert yaml.safe_load(user.read_text()) == {"ui": {"large_text": True}}
    with pytest.raises(ConfigError):
        save_user_setting(user, "confirm", "timeout_s", 1)


def test_greeting_always_has_the_name() -> None:
    assert Profile(client_name="Ada").greeting_text() == "Hello, Ada. How can I help?"
    assert "Ada" in Profile(client_name="Ada", greeting="Hi.").greeting_text()


def test_message_values_are_not_templates(messages: Messages) -> None:
    assert (
        messages.get("folder_opened", name="{client_name}")
        == "Done. I have opened the {client_name} folder."
    )


def test_every_message_key_used_in_code_exists(messages: Messages) -> None:
    used: set[str] = set()
    for file in (REPO / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and "messages" in ast.unparse(node.func.value)
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                used.add(node.args[0].value)
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "_Deny":
                used.add(ast.literal_eval(node.args[1]))
    assert used
    assert used <= messages.keys()


def test_forbidden_calls_are_absent() -> None:
    """P2: no eval, no exec, no shell=True, no os.system anywhere in the source."""
    for file in (REPO / "src").rglob("*.py"):
        text = file.read_text(encoding="utf-8")
        for node in ast.walk(ast.parse(text)):
            if isinstance(node, ast.Call):
                assert ast.unparse(node.func) not in {"eval", "exec", "os.system", "os.popen"}
                for keyword in node.keywords:
                    if keyword.arg == "shell":
                        assert ast.unparse(keyword.value) == "False", file
        if file.name != "platform_adapter.py":
            assert not re.search(r"\b(subprocess|startfile|webbrowser|winreg)\b", text), file
            deletes = re.findall(r"\b(rmtree|unlink|os\.remove|rmdir)\b", text)
            # The model downloader may delete only its own failed ".part" download.
            if file.name == "models.py":
                assert deletes == ["unlink"] and "part.unlink(missing_ok=True)" in text
            else:
                assert not deletes, file
