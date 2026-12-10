"""Writes packaging/ClientAssistant.ico.   uv run python packaging/make_icon.py"""

from __future__ import annotations

from pathlib import Path

from assistant.ui.icon import write_ico

if __name__ == "__main__":
    target = Path(__file__).resolve().parent / "ClientAssistant.ico"
    write_ico(target)
    print(target)
