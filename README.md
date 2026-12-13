# Client Assistant

A voice-first desktop assistant for blind and disabled users, for Windows 10 and 11. It listens
when you press a hotkey (or say a wake phrase), turns the request into a structured intent with a
local language model, checks it against an approved list, and reports the result aloud and on
screen. Everything runs on the computer. No audio is stored and no cloud service is used.

Start with the build brief, then [docs/DECISIONS.md](docs/DECISIONS.md) for every decision and open question.

## What it can do (version 1)

Open approved folders, websites and apps. Say the time and date, answer short questions, repeat
the last reply, and change speech rate and volume. Pause, stop, and show status. Deleting, moving,
overwriting, installing and changing settings are always refused in version 1.

## Run from source

Needs [uv](https://docs.astral.sh/uv/) on Windows. Python 3.12 is installed by uv.

    uv sync
    uv sync --project piper-helper                 # the separate GPL speech helper
    uv run python scripts/fetch_models.py          # ~1.5 GB, pinned and SHA-256 checked
    uv run client-assistant                        # window and tray
    uv run client-assistant --console              # text console, with voice and hotkeys
    uv run client-assistant --console --no-audio   # text only

Hotkeys: **Ctrl+Alt+Space** talk (press again to cancel), **Ctrl+Alt+S** stop. Typing works at
any time. Your profile (name and greeting) goes in `%LOCALAPPDATA%\ClientAssistant\profile.yaml`
(copy `config/profile.example.yaml`). Approved folders, sites and apps are in `config/allowlist.yaml`.

## Test

    uv run pytest -m "not slow"     # ~3 minutes; model tests skip if models are absent
    uv run pytest                   # also the 40-request model accuracy test (~5 minutes)
    uv run ruff check . ; uv run mypy
    uv run python scripts/evaluate_llm.py         # accuracy and timing report
    uv run python -m scripts.wake_trial           # synthetic wake phrase trial

Tests never use the network. The manual screen reader checklist is in
[docs/ACCESSIBILITY.md](docs/ACCESSIBILITY.md).

## Build the installer

    winget install JRSoftware.InnoSetup
    powershell -ExecutionPolicy Bypass -File packaging\build.ps1

Output, in `packaging\output`:

- `ClientAssistant-Full-Setup-0.1.0.exe` (about 1.5 GB): everything inside, nothing to download. Give
  this one to users: it can speak from its first start.
- `ClientAssistant-Setup-0.1.0.exe` (about 140 MB): the app downloads and verifies its models on
  first start, into `%PROGRAMDATA%\ClientAssistant\models`, and is silent until then.

Both put an icon on the desktop. They are too large for the repository; attach them to a GitHub
release.

### Signing

Not done. A placeholder is left in `packaging/build.ps1` and `packaging/installer.iss`. The owner
must supply a code-signing certificate (brief Q7). Do not sign a release with a test certificate.
Unsigned builds may trigger SmartScreen and antivirus warnings.

## How it is put together

    hotkey / wake phrase -> microphone -> Whisper (in app)
      -> fixed phrases (stop, pause, repeat, ...) or language model (separate process)
      -> intent (Pydantic) -> policy (allowlist, reserved, rate limit) -> [yes/no if risky]
      -> handler (through platform_adapter.py) -> audit log -> reply -> Piper (separate process)

Two parts run as separate processes. The **language model** runs separately because llama.cpp and
CTranslate2 bring clashing OpenMP runtimes. The **Piper speech helper** runs separately because it
is GPL-3.0. Neither can act: the model only returns text, which the app validates.

## Folder guide

| Path | What |
|---|---|
| `src/assistant/app.py` | The engine: one request at a time, from text to a spoken reply |
| `src/assistant/safety/` | Policy checks, confirmation, audit log |
| `src/assistant/brain/` | Intents, grammar, prompt, model worker, fixed phrases |
| `src/assistant/audio/` | Microphone, Whisper, wake phrase, hotkeys, speech output, voice loop |
| `src/assistant/ui/` | Window, tray, themes, screen reader support |
| `config/` | Defaults, allowlist, all wording (`messages.en-GB.yaml`), model manifest |
| `piper-helper/` | The GPL-3.0 speech helper (separate program) |
| `packaging/` | PyInstaller specs, Inno Setup script, build script |
