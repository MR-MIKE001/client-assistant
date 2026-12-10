"""Every call into the operating system goes through this adapter (brief section 4.2).

Nothing here uses a shell, and nothing here decides what is allowed: the policy layer has
already approved the exact folder, URL or executable before a method is called.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import subprocess  # nosec
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

from assistant.editor_typing import EditorWindow


class Platform(Protocol):
    def open_folder(self, path: Path) -> None: ...
    def open_url(self, url: str) -> None: ...
    def launch(self, executable: Path) -> None: ...
    def open_text_file(self, path: Path) -> None: ...
    def open_document(self, path: Path) -> None: ...
    def set_start_with_login(self, enabled: bool, command: str) -> None: ...
    def spawn_pipe(self, command: list[str]) -> subprocess.Popen[bytes]: ...
    def list_apps(self) -> list[tuple[str, str]]: ...
    def launch_app_id(self, app_id: str) -> None: ...
    def editor_windows(self, editors: tuple[str, ...]) -> list[EditorWindow]: ...
    def type_into(self, window: EditorWindow, text: str, at_end: bool = False) -> None: ...
    def press_key(self, window: EditorWindow, key: str) -> None: ...
    def fetch_page(self, url: str, check: Callable[[str], str]) -> tuple[str, str, bool]: ...


# An app ID from Windows' app list: a package family name, a known-folder path or a name.
# No quotes, no command separators, no switches.
_APP_ID = re.compile(r"^[A-Za-z0-9{}][A-Za-z0-9 _.!{}\\\-()&+,'~]{0,259}$")


def valid_app_id(app_id: str) -> bool:
    return bool(_APP_ID.match(app_id)) and ".." not in app_id


class WindowsPlatform:
    _RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
    _RUN_NAME = "ClientAssistant"

    @staticmethod
    def _windows_dir() -> Path:
        return Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))

    def open_folder(self, path: Path) -> None:
        if not path.is_dir():
            raise NotADirectoryError(str(path))
        # The "explore" verb only exists for folders, so a file can never be run by this call.
        os.startfile(path, "explore")  # noqa: S606

    def open_url(self, url: str) -> None:
        if not url.startswith("https://"):
            raise ValueError("only https URLs can be opened")
        os.startfile(url)  # noqa: S606

    def open_document(self, path: Path) -> None:
        """Open a document in the program Windows uses for it. Never a program or script."""
        from assistant.config import NEVER_OPEN

        if not path.is_absolute() or not path.is_file() or path.suffix.lower() in NEVER_OPEN:
            raise ValueError("not a document")
        os.startfile(path, "open")  # noqa: S606

    def launch(self, executable: Path) -> None:
        if not executable.is_absolute() or not executable.is_file():
            raise FileNotFoundError(str(executable))
        subprocess.Popen([str(executable)], shell=False, close_fds=True)  # noqa: S603

    def open_text_file(self, path: Path) -> None:
        notepad = self._windows_dir() / "System32" / "notepad.exe"
        subprocess.Popen([str(notepad), str(path)], shell=False, close_fds=True)  # noqa: S603

    def spawn_pipe(self, command: list[str]) -> subprocess.Popen[bytes]:
        """Start a helper program (a fixed path, never model text) with piped input and output."""
        if not Path(command[0]).is_absolute():
            raise ValueError("helper path must be absolute")
        return subprocess.Popen(  # noqa: S603
            command,
            shell=False,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def list_apps(self) -> list[tuple[str, str]]:
        """(name, app ID) for every app in Windows' own app list, including Store apps."""
        powershell = self._windows_dir() / "System32" / "WindowsPowerShell" / "v1.0"
        result = subprocess.run(  # noqa: S603
            [
                str(powershell / "powershell.exe"),
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
                " Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
            ],
            shell=False,
            capture_output=True,
            timeout=30,
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        data = json.loads(result.stdout.decode("utf-8-sig") or "[]")
        rows = data if isinstance(data, list) else [data]
        return [
            (str(row["Name"]), str(row["AppID"]))
            for row in rows
            if isinstance(row, dict) and row.get("Name") and row.get("AppID")
        ]

    def launch_app_id(self, app_id: str) -> None:
        """Start an app from Windows' app list. Explorer resolves the ID; no shell is used."""
        if not valid_app_id(app_id):
            raise ValueError("not a valid app ID")
        explorer = self._windows_dir() / "explorer.exe"
        subprocess.Popen(  # noqa: S603
            [str(explorer), "shell:AppsFolder\\" + app_id], shell=False, close_fds=True
        )

    def set_start_with_login(self, enabled: bool, command: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self._RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, self._RUN_NAME, 0, winreg.REG_SZ, command)
            else:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(key, self._RUN_NAME)

    # ---- D61: typing into the open editor --------------------------------------------------

    def editor_windows(self, editors: tuple[str, ...]) -> list[EditorWindow]:
        from assistant.editor_typing import editor_windows

        return editor_windows(editors)

    def type_into(self, window: EditorWindow, text: str, at_end: bool = False) -> None:
        from assistant.editor_typing import type_into

        type_into(window, text, at_end)

    def press_key(self, window: EditorWindow, key: str) -> None:
        from assistant.editor_typing import press

        press(window, key)

    def fetch_page(self, url: str, check: Callable[[str], str]) -> tuple[str, str, bool]:
        """D62: download a page's text. ``check`` approves the address and every redirect."""
        from assistant.webpage import fetch_page

        return fetch_page(url, check)


def get_platform() -> Platform:
    if sys.platform == "win32":
        return WindowsPlatform()
    raise NotImplementedError("version 1 supports Windows only")
