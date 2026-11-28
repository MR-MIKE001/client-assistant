"""Every call into the operating system goes through this adapter (brief section 4.2).

Nothing here uses a shell, and nothing here decides what is allowed: the policy layer has
already approved the exact folder, URL or executable before a method is called.
"""

from __future__ import annotations

import contextlib
import os
import subprocess  # nosec
import sys
from pathlib import Path
from typing import Protocol


class Platform(Protocol):
    def open_folder(self, path: Path) -> None: ...
    def open_url(self, url: str) -> None: ...
    def launch(self, executable: Path) -> None: ...
    def open_text_file(self, path: Path) -> None: ...
    def set_start_with_login(self, enabled: bool, command: str) -> None: ...
    def spawn_pipe(self, command: list[str]) -> subprocess.Popen[bytes]: ...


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

    def set_start_with_login(self, enabled: bool, command: str) -> None:
        import winreg

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self._RUN_KEY) as key:
            if enabled:
                winreg.SetValueEx(key, self._RUN_NAME, 0, winreg.REG_SZ, command)
            else:
                with contextlib.suppress(FileNotFoundError):
                    winreg.DeleteValue(key, self._RUN_NAME)


def get_platform() -> Platform:
    if sys.platform == "win32":
        return WindowsPlatform()
    raise NotImplementedError("version 1 supports Windows only")
