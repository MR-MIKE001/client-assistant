"""Configuration loading and validation.

Three layers exist:

* ``config/default.yaml``   - shipped defaults, in the installed folder.
* ``config/allowlist.yaml`` - the approved folders, sites and apps. Frozen after loading.
* ``settings.yaml``         - per-user comfort settings (speech, theme). It can only change the
  sections in ``USER_SECTIONS``; it can never change safety, confirmation or audit settings.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path, PureWindowsPath
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

RATE_MIN, RATE_MAX, RATE_STEP = 0.5, 2.0, 0.15
VOLUME_MIN, VOLUME_MAX, VOLUME_STEP = 0.2, 1.0, 0.15

_ENV_VAR = re.compile(r"%([A-Za-z_][A-Za-z0-9_()]*)%")

# The only keys a user settings file may override: section -> allowed keys.
USER_SECTIONS: dict[str, frozenset[str]] = {
    "app": frozenset({"start_with_login"}),
    "activation": frozenset({"wake_enabled", "follow_up_s"}),
    "speech_output": frozenset({"voice", "rate", "volume"}),
    "ui": frozenset({"large_text", "high_contrast"}),
}


class ConfigError(Exception):
    """A configuration file is missing or invalid."""


def expand_env(value: str) -> str:
    """Expand ``%NAME%`` references. An undefined variable is an error, never left in place."""

    def replace(match: re.Match[str]) -> str:
        found = os.environ.get(match.group(1))
        if not found:
            raise ValueError(f"environment variable {match.group(1)} is not set")
        return found

    return _ENV_VAR.sub(replace, value)


def app_root() -> Path:
    """The installed folder, or the repository root when running from source."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def models_dir() -> Path:
    """Models are never bundled. Installed: a shared folder all users can read and fill.
    From source: ``models/`` in the repository. CLIENT_ASSISTANT_MODELS overrides both (testing,
    or a models folder on another drive). Files are still checked against the manifest."""
    override = os.environ.get("CLIENT_ASSISTANT_MODELS")
    if override:
        return Path(override)
    if getattr(sys, "frozen", False):
        return Path(expand_env("%PROGRAMDATA%")) / "ClientAssistant" / "models"
    return app_root() / "models"


def resolve_model_path(value: str) -> Path:
    """'models/x' in config means x inside models_dir(). Absolute paths are kept."""
    path = Path(value)
    if path.is_absolute():
        return path
    if path.parts and path.parts[0] == "models":
        return models_dir().joinpath(*path.parts[1:])
    return app_root() / path


def config_dir() -> Path:
    return app_root() / "config"


def data_dir() -> Path:
    return Path(expand_env("%LOCALAPPDATA%")) / "ClientAssistant"


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AppSection(_Frozen):
    language: str = "en-GB"
    start_with_login: bool = False
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class ActivationSection(_Frozen):
    wake_phrase: str = "hey assistant"
    hotkey: str = "ctrl+alt+space"
    stop_hotkey: str = "ctrl+alt+s"
    wake_enabled: bool = True
    hotkey_enabled: bool = True
    wake_model: str = "models/wake/hey_assistant.onnx"
    # With no wake model, listen for the assistant's own name (profile.assistant_name) instead.
    wake_by_name: bool = True
    listening_tone: bool = True
    # After a spoken request is answered, listen this long for a follow-up. 0 turns it off.
    follow_up_s: float = Field(default=8, ge=0, le=30)


class SpeechInputSection(_Frozen):
    model: str = "base"
    device: str = "cpu"
    compute_type: str = "int8"
    silence_timeout_s: float = Field(default=1.2, gt=0, le=10)
    max_utterance_s: float = Field(default=15, gt=0, le=60)


class SpeechOutputSection(_Frozen):
    voice: str = Field(default="en_GB-alba-medium", pattern=r"^[A-Za-z0-9_\-]+$")
    rate: float = Field(default=1.0, ge=RATE_MIN, le=RATE_MAX)
    volume: float = Field(default=0.9, ge=VOLUME_MIN, le=VOLUME_MAX)


class LlmSection(_Frozen):
    model_path: str = "models/qwen2.5-1.5b-instruct-q4_k_m.gguf"
    n_ctx: int = Field(default=2048, ge=512)
    n_threads: int = Field(default=0, ge=0)

    def threads(self) -> int:
        """0 means one thread per physical core, estimated as half the logical processors."""
        return self.n_threads or max(1, (os.cpu_count() or 2) // 2)

    max_tokens: int = Field(default=160, ge=16)
    temperature: float = Field(default=0.1, ge=0, le=2)
    timeout_s: float = Field(default=12, gt=0)


class ConfirmSection(_Frozen):
    timeout_s: float = Field(default=15, gt=0)
    require_for: tuple[str, ...] = ()


class AuditSection(_Frozen):
    path: Path
    keep_days: int = Field(default=90, ge=1)

    @field_validator("path", mode="before")
    @classmethod
    def _expand(cls, value: Any) -> Any:
        return expand_env(value) if isinstance(value, str) else value


class UiSection(_Frozen):
    large_text: bool = False
    high_contrast: bool = False


class Config(_Frozen):
    app: AppSection = AppSection()
    activation: ActivationSection = ActivationSection()
    speech_input: SpeechInputSection = SpeechInputSection()
    speech_output: SpeechOutputSection = SpeechOutputSection()
    llm: LlmSection = LlmSection()
    confirm: ConfirmSection = ConfirmSection()
    audit: AuditSection
    ui: UiSection = UiSection()


def _absolute(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    expanded = expand_env(value)
    if expanded.startswith(("\\\\", "//")):
        raise ValueError("network paths are not allowed")
    if not PureWindowsPath(expanded).is_absolute():
        raise ValueError("path must be absolute")
    return expanded


class FolderRoot(_Frozen):
    name: str = Field(min_length=1, max_length=64)
    path: Path

    _check = field_validator("path", mode="before")(_absolute)


class Websites(_Frozen):
    enabled: bool = True
    allowed_schemes: tuple[Literal["https"], ...] = ("https",)
    allowed_domains: tuple[str, ...] = ()
    # D47: any https website, except those in blocked_domains. Same address checks as always.
    allow_any: bool = False
    blocked_domains: tuple[str, ...] = ()
    # D62: the assistant may download a page's text itself, to read it aloud or describe it.
    read_pages: bool = False

    @field_validator("allowed_domains", "blocked_domains")
    @classmethod
    def _domains(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        pattern = re.compile(r"^(\*\.)?([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$")
        cleaned = tuple(item.strip().lower() for item in value)
        for item in cleaned:
            if not pattern.match(item):
                raise ValueError(f"not a valid domain entry: {item!r}")
        return cleaned


class AllowedApp(_Frozen):
    name: str = Field(min_length=1, max_length=64)
    executable: Path

    _check = field_validator("executable", mode="before")(_absolute)


class InstalledApps(_Frozen):
    """Apps found in Windows' own app list (Start menu, including Store apps)."""

    enabled: bool = False
    # An app is blocked when its name or launch ID contains one of these (case-insensitive).
    blocked: tuple[str, ...] = ()


# D56: pictures open in the photo viewer; songs and videos play in the usual player.
IMAGE_TYPES = (".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".tif", ".tiff")
MEDIA_TYPES = (
    ".mp3", ".wav", ".m4a", ".wma", ".aac", ".flac", ".ogg", ".opus",
    ".mp4", ".m4v", ".avi", ".mkv", ".mov", ".wmv", ".webm", ".3gp",
)  # fmt: skip
# D56: documents whose words the assistant can read aloud itself.
READABLE_TYPES = (".txt", ".md", ".csv", ".docx", ".odt", ".rtf", ".pdf")
_DOCUMENT_TYPES = (
    ".txt", ".rtf", ".doc", ".docx", ".odt", ".xls", ".xlsx", ".ods", ".csv",
    ".ppt", ".pptx", ".odp", ".pdf", ".md", *IMAGE_TYPES, *MEDIA_TYPES,
)  # fmt: skip
# Files that run code when opened. They can never be opened as documents, whatever the config.
NEVER_OPEN = frozenset({
    ".exe", ".com", ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse", ".wsf",
    ".wsh", ".msi", ".msp", ".scr", ".pif", ".lnk", ".url", ".hta", ".cpl", ".msc", ".reg",
    ".jar", ".py", ".pyw", ".dll", ".sys", ".inf", ".docm", ".dotm", ".xlsm", ".xltm", ".xlam",
    ".pptm", ".potm", ".ppam", ".appref-ms", ".application", ".settingcontent-ms",
})  # fmt: skip


class Files(_Frozen):
    """D48: open a document from an approved folder in its own program, to read or edit it."""

    enabled: bool = False
    types: tuple[str, ...] = _DOCUMENT_TYPES
    # D52: create folders and plain-text files, and add lines to the end of a text file. Never
    # overwrites, removes text, renames, moves or deletes. Always asks first (fixed in code).
    create: bool = False
    add_text: bool = False

    @field_validator("types")
    @classmethod
    def _types(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple("." + item.strip().lower().lstrip(".") for item in value)
        for item in cleaned:
            if item in NEVER_OPEN or not re.match(r"^\.[a-z0-9]{1,8}$", item):
                raise ValueError(f"cannot allow files of type {item!r}")
        return cleaned


# The only files the assistant itself writes: plain text, so a line added can never break one.
WRITABLE_TYPES = (".txt", ".md", ".csv")


# D61: programs the assistant may type into. Only text editors: never a command prompt,
# PowerShell, terminal, browser or anything that runs what is typed.
_EDITORS = ("notepad.exe", "wordpad.exe", "winword.exe")
NEVER_TYPE_INTO = frozenset({
    "cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "wt.exe", "conhost.exe",
    "openconsole.exe", "regedit.exe", "mmc.exe", "explorer.exe", "taskmgr.exe", "wscript.exe",
    "cscript.exe", "mshta.exe", "rundll32.exe", "code.exe", "bash.exe", "wsl.exe",
})  # fmt: skip


class Typing(_Frozen):
    """D61: type the person's words (or text written for them, after a yes) into the editor that
    is open, and press a few editing keys (new line, undo, redo, save, delete last word)."""

    enabled: bool = False
    editors: tuple[str, ...] = _EDITORS

    @field_validator("editors")
    @classmethod
    def _editors(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(item.strip().lower() for item in value)
        for item in cleaned:
            if item in NEVER_TYPE_INTO or not re.match(r"^[a-z0-9_.-]{1,64}\.exe$", item):
                raise ValueError(f"cannot type into {item!r}")
        return cleaned


class Allowlist(_Frozen):
    folder_roots: tuple[FolderRoot, ...] = ()
    websites: Websites = Websites()
    apps: tuple[AllowedApp, ...] = ()
    installed_apps: InstalledApps = InstalledApps()
    files: Files = Files()
    typing: Typing = Typing()
    risky_actions: tuple[str, ...] = ()


def read_yaml(path: Path) -> dict[str, Any]:
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must contain a mapping")
    return data


def _merge_user(base: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    merged = {key: dict(val) if isinstance(val, dict) else val for key, val in base.items()}
    for section, allowed in USER_SECTIONS.items():
        values = user.get(section)
        if isinstance(values, dict):
            target = merged.setdefault(section, {})
            target.update({k: v for k, v in values.items() if k in allowed})
    return merged


def load_config(directory: Path | None = None, user_settings: Path | None = None) -> Config:
    """Load defaults, then overlay user settings. A broken user file falls back to defaults."""
    base = read_yaml((directory or config_dir()) / "default.yaml")
    try:
        defaults = Config.model_validate(base)
    except ValueError as exc:
        raise ConfigError(f"default.yaml is invalid: {exc}") from exc
    if user_settings is not None and user_settings.is_file():
        try:
            return Config.model_validate(_merge_user(base, read_yaml(user_settings)))
        except (ConfigError, ValueError):
            return defaults
    return defaults


def load_allowlist(directory: Path | None = None) -> Allowlist:
    try:
        return Allowlist.model_validate(read_yaml((directory or config_dir()) / "allowlist.yaml"))
    except ValueError as exc:
        raise ConfigError(f"allowlist.yaml is invalid: {exc}") from exc


def save_user_setting(user_settings: Path, section: str, key: str, value: Any) -> None:
    """Persist one comfort setting. Anything outside USER_SECTIONS is refused."""
    if key not in USER_SECTIONS.get(section, frozenset()):
        raise ConfigError(f"{section}.{key} cannot be changed at runtime")
    try:
        data = read_yaml(user_settings) if user_settings.is_file() else {}
    except ConfigError:
        data = {}
    if not isinstance(data.get(section), dict):
        data[section] = {}
    data[section][key] = value
    user_settings.parent.mkdir(parents=True, exist_ok=True)
    temp = user_settings.with_suffix(".tmp")
    temp.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8")
    temp.replace(user_settings)


class Messages:
    """All spoken and shown wording, loaded from ``messages.<language>.yaml``."""

    def __init__(self, table: dict[str, str]) -> None:
        self._table = table

    @classmethod
    def load(cls, language: str = "en-GB", directory: Path | None = None) -> Messages:
        raw = read_yaml((directory or config_dir()) / f"messages.{language}.yaml")
        return cls({str(key): str(value).strip() for key, value in raw.items()})

    def get(self, key: str, **values: object) -> str:
        template = self._table[key]
        # Plain replacement, not str.format: values must never be interpreted as templates.
        return re.sub(
            r"\{(\w+)\}",
            lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0),
            template,
        )

    def __contains__(self, key: str) -> bool:
        return key in self._table

    def keys(self) -> set[str]:
        return set(self._table)
