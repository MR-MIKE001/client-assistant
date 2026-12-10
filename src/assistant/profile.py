"""The client's profile: their name and greeting."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from assistant.config import RATE_MAX, RATE_MIN, ConfigError, config_dir, data_dir, read_yaml


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    client_name: str = Field(min_length=1, max_length=64)
    # What the person calls the assistant. With no wake model, saying it starts listening.
    assistant_name: str = Field(default="Assistant", min_length=1, max_length=32)
    greeting: str = Field(default="Hello, {client_name}. How can I help?", max_length=300)
    preferred_speech_rate: float = Field(default=1.0, ge=RATE_MIN, le=RATE_MAX)
    language: str = "en-GB"

    def greeting_text(self) -> str:
        text = self.greeting.replace("{client_name}", self.client_name).replace(
            "{assistant_name}", self.assistant_name
        )
        # E8: the name must be in the greeting even if the template forgot it.
        return text if self.client_name in text else f"{self.client_name}. {text}"


def load_profile(path: Path | None = None) -> Profile:
    """Use the given file, else the user's own profile, else an installed one, else the example."""
    candidates = (
        [path]
        if path
        else [
            data_dir() / "profile.yaml",
            config_dir() / "profile.yaml",
            config_dir() / "profile.example.yaml",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            try:
                return Profile.model_validate(read_yaml(candidate))
            except ValueError as exc:
                raise ConfigError(f"{candidate} is invalid: {exc}") from exc
    raise ConfigError("no profile file was found")


def user_profile_path() -> Path:
    return data_dir() / "profile.yaml"


def save_profile(profile: Profile, path: Path | None = None) -> None:
    """Save to the user's own profile file, which load_profile reads first."""
    import yaml

    target = path or user_profile_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    data = profile.model_dump(exclude_defaults=False)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")
    tmp.replace(target)
