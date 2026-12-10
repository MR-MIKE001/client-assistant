"""D61: find the open text editor and type into it, on Windows.

Only windows of the allowed editor programs (Notepad, WordPad, Word) are ever typed into. Before
every piece of text the window in front is checked again, so typing stops at once if another
window comes forward; and nothing is typed while a Ctrl, Alt or Windows key is held, so letters
can never become shortcuts.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

KEYS = ("new_line", "undo", "redo", "save", "delete_word")


@dataclass(frozen=True)
class EditorWindow:
    handle: int
    program: str  # "notepad.exe"
    title: str  # "Shopping List.txt - Notepad"


class EditorLost(Exception):
    """The editor window could not be brought forward, or another window came in front."""


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _KeyboardInput(ctypes.Structure):
        _fields_ = (
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        )

    class _MouseInput(ctypes.Structure):  # only here so the union has the right size
        _fields_ = (
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ctypes.c_size_t),
        )

    class _InputUnion(ctypes.Union):
        _fields_ = (("ki", _KeyboardInput), ("mi", _MouseInput))

    class _Input(ctypes.Structure):
        _fields_ = (("type", wintypes.DWORD), ("u", _InputUnion))

    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = (_WNDENUMPROC, wintypes.LPARAM)
    _user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    _user32.GetForegroundWindow.restype = wintypes.HWND
    for _name in (
        "IsWindowVisible",
        "GetWindowTextLengthW",
        "IsIconic",
        "BringWindowToTop",
        "SetForegroundWindow",
    ):
        getattr(_user32, _name).argtypes = (wintypes.HWND,)
    _user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    _user32.GetWindow.restype = wintypes.HWND
    _user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    _user32.AttachThreadInput.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    _user32.GetAsyncKeyState.argtypes = (ctypes.c_int,)
    _user32.GetAsyncKeyState.restype = ctypes.c_short
    _user32.OpenClipboard.argtypes = (wintypes.HWND,)
    _user32.GetClipboardData.argtypes = (wintypes.UINT,)
    _user32.GetClipboardData.restype = wintypes.HANDLE
    _user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
    _user32.SetClipboardData.restype = wintypes.HANDLE
    _user32.RegisterClipboardFormatW.argtypes = (wintypes.LPCWSTR,)
    _user32.RegisterClipboardFormatW.restype = wintypes.UINT
    _kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    _kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
    _user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_Input), ctypes.c_int)
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    )

_INPUT_KEYBOARD = 1
_KEYUP, _UNICODE, _EXTENDED = 0x0002, 0x0004, 0x0001
_VK_RETURN, _VK_BACK, _VK_CONTROL, _VK_END = 0x0D, 0x08, 0x11, 0x23
_HELD_KEYS = (0x10, 0x11, 0x12, 0x5B, 0x5C)  # Shift, Ctrl, Alt, left and right Windows key
_PASTE_WAIT_S = 0.8  # time for the editor to read the clipboard before it is put back
_CF_UNICODETEXT = 13
_SHORTCUTS = {
    "undo": (_VK_CONTROL, ord("Z")),
    "redo": (_VK_CONTROL, ord("Y")),
    "save": (_VK_CONTROL, ord("S")),
    "delete_word": (_VK_CONTROL, _VK_BACK),
    "new_line": (_VK_RETURN,),
}


def _process_of(handle: int) -> tuple[int, str]:
    pid = wintypes.DWORD()
    _user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
    name = ""
    process = _kernel32.OpenProcess(0x1000, False, pid.value)  # query limited information
    if process:
        try:
            size = wintypes.DWORD(1024)
            buffer = ctypes.create_unicode_buffer(size.value)
            if _kernel32.QueryFullProcessImageNameW(process, 0, buffer, ctypes.byref(size)):
                name = os.path.basename(buffer.value).lower()
        finally:
            _kernel32.CloseHandle(process)
    return pid.value, name


def editor_windows(editors: tuple[str, ...]) -> list[EditorWindow]:
    """Visible main windows of the allowed editors, the one in front first."""
    if sys.platform != "win32":
        return []
    found: list[EditorWindow] = []
    own = os.getpid()

    def visit(handle: int, _: int) -> bool:
        if not _user32.IsWindowVisible(handle) or _user32.GetWindow(handle, 4):  # owned: dialog
            return True
        length = _user32.GetWindowTextLengthW(handle)
        if not length:
            return True
        pid, program = _process_of(handle)
        if pid != own and program in editors:
            title = ctypes.create_unicode_buffer(length + 1)
            _user32.GetWindowTextW(handle, title, length + 1)
            found.append(EditorWindow(int(handle), program, title.value))
        return True

    _user32.EnumWindows(_WNDENUMPROC(visit), 0)  # top of the screen's order first
    return found


def _front_is(window: EditorWindow) -> bool:
    """The window in front belongs to the editor (its main window or its own Save dialog)."""
    front = _user32.GetForegroundWindow()
    if not front:
        return False
    pid, program = _process_of(front)
    return program == window.program and pid == _process_of(window.handle)[0]


def _bring_forward(window: EditorWindow) -> None:
    if _front_is(window):
        return
    if _user32.IsIconic(window.handle):
        _user32.ShowWindow(window.handle, 9)  # restore
    # Windows only lets the program in front give the focus away; joining its input queue for a
    # moment is the documented way for a helper to do it.
    front = _user32.GetForegroundWindow()
    ours = _kernel32.GetCurrentThreadId()
    theirs = _user32.GetWindowThreadProcessId(front, None) if front else 0
    joined = bool(theirs and theirs != ours and _user32.AttachThreadInput(ours, theirs, True))
    try:
        _user32.BringWindowToTop(window.handle)
        _user32.SetForegroundWindow(window.handle)
    finally:
        if joined:
            _user32.AttachThreadInput(ours, theirs, False)
    deadline = time.monotonic() + 1.5
    while not _front_is(window):
        if time.monotonic() > deadline:
            raise EditorLost(window.title)
        time.sleep(0.05)


def _wait_for_keys_up() -> None:
    """Typing while Ctrl or Alt is held would turn letters into shortcuts."""
    deadline = time.monotonic() + 3.0
    while any(_user32.GetAsyncKeyState(key) & 0x8000 for key in _HELD_KEYS):
        if time.monotonic() > deadline:
            raise EditorLost("a key is held down")
        time.sleep(0.05)


def _key(vk: int, up: bool = False, flags: int = 0) -> _Input:
    event = _Input(type=_INPUT_KEYBOARD)
    event.u.ki = _KeyboardInput(vk, 0, flags | (_KEYUP if up else 0), 0, 0)
    return event


def _send(events: list[_Input]) -> None:
    array = (_Input * len(events))(*events)
    _user32.SendInput(len(events), array, ctypes.sizeof(_Input))


def _open_clipboard() -> None:
    for _ in range(20):  # another program may hold it for a moment
        if _user32.OpenClipboard(None):
            return
        time.sleep(0.05)
    raise EditorLost("the clipboard is busy")


def _clipboard_text() -> str | None:
    if not _user32.IsClipboardFormatAvailable(_CF_UNICODETEXT):
        return None
    _open_clipboard()
    try:
        handle = _user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return None
        pointer = _kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(pointer) if pointer else None
        finally:
            _kernel32.GlobalUnlock(handle)
    finally:
        _user32.CloseClipboard()


def _global(data: bytes) -> int:
    handle = _kernel32.GlobalAlloc(0x0002, len(data))  # movable
    if not handle:
        raise EditorLost("out of memory")
    pointer = _kernel32.GlobalLock(handle)
    ctypes.memmove(pointer, data, len(data))
    _kernel32.GlobalUnlock(handle)
    return int(handle)


def _set_clipboard_text(text: str | None, private: bool) -> None:
    """Put text on the clipboard (or leave it empty). ``private``: not in clipboard history."""
    _open_clipboard()
    try:
        _user32.EmptyClipboard()
        if text is None:
            return
        _user32.SetClipboardData(_CF_UNICODETEXT, _global((text + "\0").encode("utf-16-le")))
        if private:
            for name in ("ExcludeClipboardContentFromMonitorProcessing",):
                _user32.SetClipboardData(_user32.RegisterClipboardFormatW(name), _global(b"\0"))
            for name in ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
                zero = (0).to_bytes(4, "little")
                _user32.SetClipboardData(_user32.RegisterClipboardFormatW(name), _global(zero))
    finally:
        _user32.CloseClipboard()


def type_into(window: EditorWindow, text: str, at_end: bool = False) -> None:
    """Put ``text`` where the cursor is, or on a new line at the end with ``at_end``.

    The text is pasted (Ctrl+V), not sent key by key: Windows 11 Notepad garbles simulated key
    presses after a line break, and a paste is one step for "undo". The person's own clipboard
    text is put back afterwards, and the pasted text is kept out of the clipboard history.
    """
    _bring_forward(window)
    _wait_for_keys_up()
    if at_end:
        _send([_key(_VK_CONTROL), _key(_VK_END, flags=_EXTENDED)])
        _send([_key(_VK_END, up=True, flags=_EXTENDED), _key(_VK_CONTROL, up=True)])
        text = "\n" + text
    saved = _clipboard_text()
    _set_clipboard_text(text.replace("\r\n", "\n").replace("\n", "\r\n"), private=True)
    try:
        if not _front_is(window):
            raise EditorLost(window.title)
        _send([_key(_VK_CONTROL), _key(ord("V"))])
        _send([_key(ord("V"), up=True), _key(_VK_CONTROL, up=True)])
        time.sleep(_PASTE_WAIT_S)  # the editor reads the clipboard after the key press
    finally:
        _set_clipboard_text(saved, private=False)


def press(window: EditorWindow, key: str) -> None:
    """One editing key: new_line, undo, redo, save or delete_word."""
    keys = _SHORTCUTS[key]
    _bring_forward(window)
    _wait_for_keys_up()
    _send([_key(vk) for vk in keys] + [_key(vk, up=True) for vk in reversed(keys)])
