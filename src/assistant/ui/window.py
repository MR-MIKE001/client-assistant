"""The accessible window (Phase 5) and the app's main loop.

Native Win32 controls through wxPython, so NVDA and JAWS read names and roles without extra work.
Every control is reachable with Tab, has a visible label and uses the messages file wording.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import wx
from wx.lib.scrolledpanel import ScrolledPanel

from assistant import __version__
from assistant.runtime import Runtime
from assistant.state import State
from assistant.ui.accessibility import announce_change, conversation_line, status_text
from assistant.ui.icon import app_icon
from assistant.ui.theme import Theme, theme_for
from assistant.ui.tray import Tray

log = logging.getLogger(__name__)


class MainWindow(wx.Frame):
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.assistant = runtime.assistant
        self.msg = self.assistant.messages.get
        super().__init__(None, title=self.msg("app_title"), size=self._fitting_size(660, 780))
        self._set_icon()
        self._theme: Theme | None = None
        self._closing = False
        self._building = True
        self._build()
        self.CentreOnScreen()
        self._building = False
        self.assistant.machine.subscribe(lambda state: wx.CallAfter(self._on_state, state))
        self.assistant.on_message(lambda role, text: wx.CallAfter(self._on_message, role, text))
        self.assistant.on_profile(lambda _: wx.CallAfter(self._sync_names))
        self.Bind(wx.EVT_CLOSE, self._on_close)
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self._timer = wx.Timer(self)
        self.Bind(wx.EVT_TIMER, lambda _: self._sync_settings(), self._timer)
        self._timer.Start(500)  # settings changed by voice or by file show up within a second
        self._sync_settings()
        self._on_state(self.assistant.state)

    @staticmethod
    def _fitting_size(width: int, height: int) -> tuple[int, int]:
        """The wanted size, made smaller where the screen (less the taskbar) is smaller."""
        area = wx.Display(0).GetClientArea()
        return min(width, area.width), min(height, area.height)

    def _set_icon(self) -> None:
        """The app icon in the title bar, taskbar and Alt+Tab (not the default Python one)."""
        bundle = wx.IconBundle()
        for size in (16, 24, 32, 48, 64, 256):
            image = app_icon(size)
            bitmap = wx.Bitmap.FromBufferRGBA(size, size, image.tobytes())
            icon = wx.Icon()
            icon.CopyFromBitmap(bitmap)
            bundle.AddIcon(icon)
        self.SetIcons(bundle)

    # ---- layout --------------------------------------------------------------------------------

    def _labelled(self, parent: Any, sizer: Any, label: str, control: Any) -> Any:
        """A visible label just before the control: Windows uses it as the accessible name."""
        sizer.Add(wx.StaticText(parent, label=label), 0, wx.TOP | wx.LEFT | wx.RIGHT, 6)
        control.SetName(label)
        sizer.Add(control, 0, wx.EXPAND | wx.ALL, 6)
        return control

    def _button(self, parent: Any, sizer: Any, key: str, handler: Any) -> Any:
        button = wx.Button(parent, label=self.msg(key))
        button.SetName(self.msg(key))
        button.Bind(wx.EVT_BUTTON, handler)
        sizer.Add(button, 0, wx.ALL, 6)
        return button

    def _build(self) -> None:
        panel = self.panel = ScrolledPanel(self)  # type: ignore[no-untyped-call]
        main = wx.BoxSizer(wx.VERTICAL)

        self.status = wx.StaticText(panel, label=status_text(self.assistant))
        self.status.SetName(self.msg("label_status"))
        main.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)

        self.input = self._labelled(
            panel, main, self.msg("label_input"), wx.TextCtrl(panel, style=wx.TE_PROCESS_ENTER)
        )
        self.input.Bind(wx.EVT_TEXT_ENTER, self._on_send)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._button(panel, buttons, "label_send", self._on_send)
        self._button(panel, buttons, "label_speak", lambda _: self.runtime.push_to_talk("window"))
        self.pause_button = self._button(panel, buttons, "label_pause", self._on_pause)
        self.stop_button = self._button(panel, buttons, "label_stop", self._on_stop)
        main.Add(buttons, 0)

        self.confirm_box = wx.BoxSizer(wx.HORIZONTAL)
        self.yes = self._button(panel, self.confirm_box, "label_yes", lambda _: self._answer(True))
        self.no = self._button(panel, self.confirm_box, "label_no", lambda _: self._answer(False))
        main.Add(self.confirm_box, 0)

        self.conversation = self._labelled(
            panel, main, self.msg("label_conversation"), wx.ListBox(panel, size=(-1, 180))
        )

        box = wx.StaticBoxSizer(wx.VERTICAL, panel, self.msg("label_settings"))
        self.settings_box = box.GetStaticBox()
        # Names first: they are the settings people look for, so they are never at the bottom.
        profile = self.assistant.profile
        self.client_name = self._labelled(
            self.settings_box,
            box,
            self.msg("label_client_name"),
            wx.TextCtrl(self.settings_box, value=profile.client_name),
        )
        self.assistant_name = self._labelled(
            self.settings_box,
            box,
            self.msg("label_assistant_name"),
            wx.TextCtrl(self.settings_box, value=profile.assistant_name),
        )
        self._button(self.settings_box, box, "label_save_names", self._on_save_names)
        self.large = self._check(box, "label_large_text", ("ui", "large_text"))
        self.contrast = self._check(box, "label_high_contrast", ("ui", "high_contrast"))
        self.wake = self._check(box, "label_wake", ("activation", "wake_enabled"))
        self.login = self._check(box, "label_login", ("app", "start_with_login"))
        self.rate = self._spin(box, "label_rate", 50, 200, "rate")
        self.volume = self._spin(box, "label_volume", 20, 100, "volume")
        main.Add(box, 0, wx.EXPAND | wx.ALL, 8)

        self.version = wx.StaticText(panel, label=f"{self.msg('app_title')} {__version__}")
        main.Add(self.version, 0, wx.ALL, 8)
        panel.SetSizer(main)
        # Scrolls when the screen is shorter than the window (or text is large); the focused
        # control is scrolled into view as Tab moves through the window.
        panel.SetupScrolling(scroll_x=False, scrollToTop=False)  # type: ignore[no-untyped-call]
        self._show_confirm(False)
        self.input.SetFocus()

    def _check(self, box: Any, key: str, setting: tuple[str, str]) -> Any:
        check = wx.CheckBox(self.settings_box, label=self.msg(key))
        check.SetName(self.msg(key))
        check.Bind(wx.EVT_CHECKBOX, lambda event: self._save(*setting, event.IsChecked()))
        box.Add(check, 0, wx.ALL, 6)
        return check

    def _spin(self, box: Any, key: str, low: int, high: int, field: str) -> Any:
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(
            wx.StaticText(self.settings_box, label=self.msg(key)), 0, wx.ALIGN_CENTER | wx.ALL, 6
        )
        spin = wx.SpinCtrl(self.settings_box, min=low, max=high, initial=100)
        spin.SetName(self.msg(key))
        spin.Bind(
            wx.EVT_SPINCTRL,
            lambda event: self._save("speech_output", field, round(event.GetPosition() / 100, 2)),
        )
        row.Add(spin, 0, wx.ALL, 6)
        box.Add(row, 0)
        return spin

    # ---- events --------------------------------------------------------------------------------

    def _save(self, section: str, key: str, value: object) -> None:
        if self._building:
            return
        try:
            self.runtime.assistant.store.save(section, key, value)
            if (section, key) == ("app", "start_with_login"):
                self.runtime.platform.set_start_with_login(bool(value), login_command())
        except Exception:
            log.exception("saving %s.%s failed", section, key)
        self._sync_settings()

    def _sync_settings(self) -> None:
        config = self.assistant.store.get()
        self._building = True
        try:
            self.large.SetValue(config.ui.large_text)
            self.contrast.SetValue(config.ui.high_contrast)
            self.wake.SetValue(config.activation.wake_enabled)
            self.login.SetValue(config.app.start_with_login)
            if not self.rate.HasFocus():
                self.rate.SetValue(round(config.speech_output.rate * 100))
            if not self.volume.HasFocus():
                self.volume.SetValue(round(config.speech_output.volume * 100))
        finally:
            self._building = False
        theme = theme_for(config.ui.large_text, config.ui.high_contrast)
        if theme != self._theme:
            self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        font = wx.Font(wx.FontInfo(theme.points).FaceName("Segoe UI"))
        fg = wx.Colour(*theme.foreground) if theme.foreground else wx.NullColour
        bg = wx.Colour(*theme.background) if theme.background else wx.NullColour

        def paint(window: Any) -> None:
            window.SetFont(font)
            window.SetForegroundColour(fg)
            window.SetBackgroundColour(bg)
            for child in window.GetChildren():
                paint(child)

        paint(self)
        self.panel.Layout()
        self.panel.FitInside()  # update the scroll range
        self.Refresh()

    def _on_state(self, state: State) -> None:
        if not self:  # the window was closed while the event was on its way
            return
        self.status.SetLabel(status_text(self.assistant))
        announce_change(self.status.GetHandle())
        self.pause_button.SetLabel(
            self.msg("label_resume" if state is State.PAUSED else "label_pause")
        )
        self.stop_button.SetLabel(
            self.msg("label_start" if state is State.STOPPED else "label_stop")
        )
        self._show_confirm(state is State.CONFIRMING)
        if self.tray:
            self.tray.show_state(state)

    tray: Tray | None = None

    def _show_confirm(self, pending: bool) -> None:
        self.confirm_box.ShowItems(pending)
        self.panel.Layout()
        self.panel.FitInside()  # update the scroll range
        if pending and self.IsActive():
            self.no.SetFocus()  # the safe answer has focus

    def _on_message(self, role: str, text: str) -> None:
        if not self:
            return
        self.conversation.Append(conversation_line(self.assistant, role, text))
        self.conversation.EnsureVisible(self.conversation.GetCount() - 1)

    def _on_send(self, _: Any) -> None:
        text = self.input.GetValue().strip()
        if text:
            self.input.SetValue("")
            self.assistant.submit(text, "typed")

    def _on_save_names(self, _: Any) -> None:
        client = self.client_name.GetValue().strip()
        helper = self.assistant_name.GetValue().strip()
        try:
            self.assistant.set_names(client_name=client, assistant_name=helper)
        except ValueError:
            self.assistant.announce(self.msg("names_invalid"))
            self._sync_names()
            return
        profile = self.assistant.profile
        self.assistant.announce(
            self.msg(
                "names_saved",
                client_name=profile.client_name,
                assistant_name=profile.assistant_name,
            )
            + self.assistant.name_tip(profile.assistant_name)
        )

    def _sync_names(self) -> None:
        if not self:
            return
        profile = self.assistant.profile
        if not self.client_name.HasFocus():
            self.client_name.SetValue(profile.client_name)
        if not self.assistant_name.HasFocus():
            self.assistant_name.SetValue(profile.assistant_name)

    def _on_pause(self, _: Any) -> None:
        if self.assistant.state is State.PAUSED:
            self.assistant.resume("window")
        else:
            self.assistant.pause("window")

    def _on_stop(self, _: Any) -> None:
        if self.assistant.state is State.STOPPED:
            self.assistant.resume("window")
        else:
            self.assistant.stop("window")

    def _answer(self, yes: bool) -> None:
        self.assistant.submit("yes" if yes else "no", "typed")

    def _on_key(self, event: Any) -> None:
        if self.assistant.confirmer.pending and self.FindFocus() is not self.input:
            key = chr(event.GetUnicodeKey()).lower() if event.GetUnicodeKey() else ""
            if key in ("y", "n"):
                self._answer(key == "y")
                return
        event.Skip()

    def show_settings(self) -> None:
        self.show_window()
        self.large.SetFocus()

    def show_window(self) -> None:
        self.Show()
        self.Iconize(False)
        self.Raise()

    def _on_close(self, event: Any) -> None:
        # D51 (replaces D30): the close button, Alt+F4 and the tray's Quit all end the program.
        # Minimise keeps it running.
        self.quit()

    def quit(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._timer.Stop()
        if self.tray:
            self.tray.stop()
        self.Destroy()
        wx.GetApp().ExitMainLoop()


def login_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    return f'"{sys.executable}" -m assistant'


def run_window(runtime: Runtime) -> int:
    app = wx.App(False)  # type: ignore[no-untyped-call]
    checker = wx.SingleInstanceChecker("ClientAssistant-" + wx.GetUserId())
    if checker.IsAnotherRunning():
        return 1
    window = MainWindow(runtime)
    assistant = runtime.assistant
    actions = {
        "show": lambda: wx.CallAfter(window.show_window),
        "status": lambda: assistant.submit("status", "tray"),
        "pause": lambda: wx.CallAfter(window._on_pause, None),
        "stop": lambda: wx.CallAfter(window._on_stop, None),
        "open_log": lambda: runtime.platform.open_text_file(assistant.audit.path),
        "settings": lambda: wx.CallAfter(window.show_settings),
        "quit": lambda: wx.CallAfter(window.quit),
    }
    window.tray = Tray(
        assistant.messages.get("app_title"),
        assistant.messages.get,
        assistant.state_label,
        actions,
        lambda: assistant.state is State.PAUSED,
        lambda: assistant.state is State.STOPPED,
    )
    window.tray.start()
    window.Show()
    runtime.start()
    app.MainLoop()  # type: ignore[no-untyped-call]
    runtime.close()
    del checker
    return 0
