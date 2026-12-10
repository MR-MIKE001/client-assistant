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
from assistant.ui.theme import HIGH_CONTRAST_PALETTE, Theme, theme_for, windows_high_contrast
from assistant.ui.tray import Tray

log = logging.getLogger(__name__)


class MainWindow(wx.Frame):
    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self.assistant = runtime.assistant
        self.msg = self.assistant.messages.get
        super().__init__(None, title=self.msg("app_title"), size=self._fitting_size(700, 860))
        self.SetMinSize(wx.Size(520, 400))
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
        wx.CallAfter(self._to_top)

    def _to_top(self) -> None:
        """Open at the top, with the header in view (focusing the input may scroll down)."""
        if self:
            self.panel.Scroll(0, 0)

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

    # ---- layout (D58) ---------------------------------------------------------------------------
    # Native controls only, so screen readers read every name and role. The look comes from the
    # colours, spacing and fonts around them; decoration (cards, the status light) never takes
    # focus and is never the only way something is shown.

    def _role(self, window: Any, role: str) -> Any:
        window.ca_role = role  # read by apply_theme
        return window

    def _labelled(self, parent: Any, sizer: Any, label: str, make: Any) -> Any:
        """A visible label, then the control made by ``make``. The label is created first, so
        it is the control's previous sibling: Windows uses it as the accessible name."""
        text = self._role(wx.StaticText(parent, label=label), "label")
        sizer.Add(text, 0, wx.BOTTOM, 4)
        control = make()
        control.SetName(label)
        sizer.Add(control, 0, wx.EXPAND | wx.BOTTOM, GAP)
        return control

    def _button(self, parent: Any, sizer: Any, key: str, handler: Any, role: str = "") -> Any:
        button = wx.Button(parent, label=self.msg(key))
        button.SetName(self.msg(key))
        button.Bind(wx.EVT_BUTTON, handler)
        self._role(button, role or "button")
        sizer.Add(button, 0, wx.RIGHT, 8)
        return button

    def _card(self, parent: Any, outer: Any, heading: str) -> tuple[Any, Any]:
        """A white card with a heading; returns the card and the sizer for its contents."""
        card = Card(parent)
        inner = wx.BoxSizer(wx.VERTICAL)
        title = self._role(wx.StaticText(card, label=heading), "heading")
        inner.Add(title, 0, wx.BOTTOM, 10)
        padded = wx.BoxSizer(wx.VERTICAL)
        padded.Add(inner, 1, wx.EXPAND | wx.ALL, 16)
        card.SetSizer(padded)
        outer.Add(card, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 14)
        return card, inner

    def _build(self) -> None:
        panel = self.panel = ScrolledPanel(self)  # type: ignore[no-untyped-call]
        self._role(panel, "page")
        main = wx.BoxSizer(wx.VERTICAL)

        # The header: icon, title and the status line with its coloured light.
        header = self.header = self._role(wx.Panel(panel), "header")
        row = wx.BoxSizer(wx.HORIZONTAL)
        self.logo = wx.StaticBitmap(header, bitmap=_bitmap(app_icon(44)))
        row.Add(self.logo, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 12)
        titles = wx.BoxSizer(wx.VERTICAL)
        self.title = self._role(wx.StaticText(header, label=self.msg("app_title")), "title")
        titles.Add(self.title, 0, wx.BOTTOM, 2)
        status_row = wx.BoxSizer(wx.HORIZONTAL)
        self.light = wx.StaticBitmap(header, bitmap=wx.Bitmap(LIGHT, LIGHT))
        status_row.Add(self.light, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 6)
        self.status = wx.StaticText(header, label=status_text(self.assistant))
        self.status.SetName(self.msg("label_status"))
        status_row.Add(self.status, 1, wx.ALIGN_CENTER_VERTICAL)
        titles.Add(status_row, 0, wx.EXPAND)
        row.Add(titles, 1, wx.ALIGN_CENTER_VERTICAL)
        frame = wx.BoxSizer(wx.VERTICAL)
        frame.Add(row, 1, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP | wx.BOTTOM, 16)
        header.SetSizer(frame)
        main.Add(header, 0, wx.EXPAND | wx.BOTTOM, 14)

        # Asking: type or speak, and the yes/no answer when a question is pending.
        ask, inner = self._card(panel, main, self.msg("label_ask"))
        self.input = self._labelled(
            ask,
            inner,
            self.msg("label_input"),
            lambda: wx.TextCtrl(ask, style=wx.TE_PROCESS_ENTER),
        )
        self.input.Bind(wx.EVT_TEXT_ENTER, self._on_send)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self._button(ask, buttons, "label_send", self._on_send)
        self.speak_button = self._button(
            ask, buttons, "label_speak", lambda _: self.runtime.push_to_talk("window"), "primary"
        )
        self.pause_button = self._button(ask, buttons, "label_pause", self._on_pause)
        self.stop_button = self._button(ask, buttons, "label_stop", self._on_stop)
        inner.Add(buttons, 0)
        self.confirm_box = wx.BoxSizer(wx.HORIZONTAL)
        self.confirm_text = self._role(
            wx.StaticText(ask, label=self.msg("label_confirm_hint")), "label"
        )
        self.confirm_box.Add(self.confirm_text, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 10)
        self.yes = self._button(
            ask, self.confirm_box, "label_yes", lambda _: self._answer(True), "primary"
        )
        self.no = self._button(ask, self.confirm_box, "label_no", lambda _: self._answer(False))
        inner.Add(self.confirm_box, 0, wx.TOP, GAP)

        # The conversation, newest at the bottom.
        talk, inner = self._card(panel, main, self.msg("label_conversation"))
        # D59: read-only text that wraps, so long replies stay inside the window (a list box
        # cannot wrap). Screen readers read it line by line with the arrow keys.
        log_box = wx.TextCtrl(
            talk,
            size=(-1, 220),
            style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_WORDWRAP | wx.BORDER_NONE,
        )
        self.conversation = log_box
        log_box.SetName(self.msg("label_conversation"))
        inner.Add(log_box, 1, wx.EXPAND)

        # Settings. Names first: they are the settings people look for.
        card, inner = self._card(panel, main, self.msg("label_settings"))
        self.settings_box = card
        profile = self.assistant.profile
        names = wx.FlexGridSizer(cols=2, hgap=14, vgap=0)
        names.AddGrowableCol(0, 1)
        names.AddGrowableCol(1, 1)

        def name_field(key: str, value: str) -> Any:
            column = wx.BoxSizer(wx.VERTICAL)
            names.Add(column, 1, wx.EXPAND)
            return self._labelled(
                card, column, self.msg(key), lambda: wx.TextCtrl(card, value=value)
            )

        self.client_name = name_field("label_client_name", profile.client_name)
        self.assistant_name = name_field("label_assistant_name", profile.assistant_name)
        inner.Add(names, 0, wx.EXPAND)
        save = wx.BoxSizer(wx.HORIZONTAL)
        self._button(card, save, "label_save_names", self._on_save_names)
        inner.Add(save, 0, wx.BOTTOM, GAP + 4)
        checks = wx.FlexGridSizer(cols=2, hgap=14, vgap=10)
        checks.AddGrowableCol(0, 1)
        checks.AddGrowableCol(1, 1)
        self.large = self._check(checks, "label_large_text", ("ui", "large_text"))
        self.contrast = self._check(checks, "label_high_contrast", ("ui", "high_contrast"))
        self.wake = self._check(checks, "label_wake", ("activation", "wake_enabled"))
        self.login = self._check(checks, "label_login", ("app", "start_with_login"))
        inner.Add(checks, 0, wx.EXPAND | wx.BOTTOM, GAP + 4)
        spins = wx.FlexGridSizer(cols=2, hgap=14, vgap=0)
        spins.AddGrowableCol(0, 1)
        spins.AddGrowableCol(1, 1)
        self.rate = self._spin(spins, "label_rate", 50, 200, "rate")
        self.volume = self._spin(spins, "label_volume", 20, 100, "volume")
        inner.Add(spins, 0, wx.EXPAND)

        self.version = self._role(
            wx.StaticText(panel, label=f"{self.msg('app_title')} {__version__}"), "muted"
        )
        main.Add(self.version, 0, wx.LEFT | wx.BOTTOM, 16)
        panel.SetSizer(main)
        # Scrolls when the screen is shorter than the window (or text is large); the focused
        # control is scrolled into view as Tab moves through the window.
        panel.SetupScrolling(scroll_x=False, scrollToTop=False)  # type: ignore[no-untyped-call]
        self._show_confirm(False)
        self.input.SetFocus()

    def _check(self, grid: Any, key: str, setting: tuple[str, str]) -> Any:
        check = wx.CheckBox(self.settings_box, label=self.msg(key))
        check.SetName(self.msg(key))
        check.Bind(wx.EVT_CHECKBOX, lambda event: self._save(*setting, event.IsChecked()))
        grid.Add(check, 0, wx.EXPAND)
        return check

    def _spin(self, grid: Any, key: str, low: int, high: int, field: str) -> Any:
        column = wx.BoxSizer(wx.VERTICAL)
        spin = self._labelled(
            self.settings_box,
            column,
            self.msg(key),
            lambda: wx.SpinCtrl(self.settings_box, min=low, max=high, initial=100),
        )
        spin.Bind(
            wx.EVT_SPINCTRL,
            lambda event: self._save("speech_output", field, round(event.GetPosition() / 100, 2)),
        )
        grid.Add(column, 1, wx.EXPAND)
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
        theme = theme_for(config.ui.large_text, config.ui.high_contrast, windows_high_contrast())
        if theme != self._theme:
            self.apply_theme(theme)

    def apply_theme(self, theme: Theme) -> None:
        self._theme = theme
        points = theme.points
        body = wx.Font(wx.FontInfo(points).FaceName("Segoe UI"))
        fonts = {
            "title": wx.Font(wx.FontInfo(points + 6).FaceName("Segoe UI Semibold")),
            "heading": wx.Font(wx.FontInfo(points + 2).FaceName("Segoe UI Semibold")),
            "label": wx.Font(wx.FontInfo(points).FaceName("Segoe UI Semibold")),
            "primary": wx.Font(wx.FontInfo(points).FaceName("Segoe UI Semibold")),
        }
        palette = theme.palette
        button_height = round(theme.pixels * 2.3)

        def colours(role: str, inherited: str) -> tuple[Any, Any]:
            """(foreground, background) for a window, or Windows' own colours."""
            if palette is None:
                return wx.NullColour, wx.NullColour
            c = wx.Colour
            if role == "primary":
                return c(*palette.accent_text), c(*palette.accent)
            if role == "button":
                if palette is not HIGH_CONTRAST_PALETTE:
                    return wx.NullColour, wx.NullColour  # the native Windows button
                return c(*palette.text), c(*palette.card)
            if inherited == "header":
                return c(*palette.header_text), c(*palette.header)
            if role in ("page", "card"):
                return c(*palette.text), c(*palette.page)
            if role == "muted":
                return c(*palette.muted), c(*palette.page)
            return c(*palette.text), c(*palette.card)  # inside a card

        def paint(window: Any, inherited: str) -> None:
            role = getattr(window, "ca_role", "")
            area = "header" if role == "header" else inherited
            window.SetFont(fonts.get(role, body))
            fg, bg = colours(role, area)
            window.SetForegroundColour(fg)
            window.SetBackgroundColour(bg)
            if isinstance(window, Card):
                window.colours = (
                    None if palette is None else (palette.page, palette.card, palette.border)
                )
            if isinstance(window, wx.Button):
                window.SetMinSize(wx.Size(max(96, window.GetBestSize().width + 16), button_height))
            for child in window.GetChildren():
                paint(child, area)

        paint(self, "")
        self._show_light(self.assistant.state)
        self.panel.Layout()
        self.panel.FitInside()  # update the scroll range
        self.Refresh()

    def _show_light(self, state: State) -> None:
        """The coloured light beside the status text. The text says the same in words."""
        palette = self._theme.palette if self._theme else None
        back = palette.header if palette else wx.SystemSettings.GetColour(wx.SYS_COLOUR_BTNFACE)
        ring = palette.header_text if palette else (255, 255, 255)
        self.light.SetBitmap(_light(LIGHT_COLOURS.get(state, (150, 150, 150)), back, ring))

    def _on_state(self, state: State) -> None:
        if not self:  # the window was closed while the event was on its way
            return
        self.status.SetLabel(status_text(self.assistant))
        announce_change(self.status.GetHandle())
        self._show_light(state)
        self.header.Layout()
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
        line = conversation_line(self.assistant, role, text)
        box = self.conversation
        box.AppendText(("\n" if box.GetLastPosition() else "") + line)
        box.ShowPosition(box.GetLastPosition())  # newest at the bottom, in view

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


GAP = 12  # space between groups of controls
LIGHT = 14  # status light size in pixels
LIGHT_COLOURS: dict[State, tuple[int, int, int]] = {
    State.IDLE: (76, 200, 120),  # ready: green
    State.LISTENING: (255, 92, 92),  # listening: red, like a recording light
    State.THINKING: (255, 193, 7),
    State.CONFIRMING: (255, 193, 7),
    State.ACTING: (255, 193, 7),
    State.SPEAKING: (110, 190, 255),
    State.PAUSED: (170, 170, 170),
    State.STOPPED: (120, 120, 120),
}


class Card(wx.Panel):
    """A panel drawn as a rounded white card on the page colour. Decoration only."""

    def __init__(self, parent: Any) -> None:
        super().__init__(parent)
        self.ca_role = "card"
        self.colours: tuple[Any, Any, Any] | None = None  # page, card, border
        self.Bind(wx.EVT_PAINT, self._on_paint)
        self.Bind(wx.EVT_SIZE, self._on_size)

    def _on_size(self, event: Any) -> None:
        self.Refresh()
        event.Skip()

    def _on_paint(self, _: Any) -> None:
        dc = wx.PaintDC(self)
        if self.colours is None:
            return
        page, card, border = self.colours
        dc.SetBackground(wx.Brush(wx.Colour(*page)))
        dc.Clear()
        gc = wx.GraphicsContext.Create(dc)
        size = self.GetClientSize()
        width, height = size.width, size.height
        gc.SetBrush(wx.Brush(wx.Colour(*card)))
        gc.SetPen(wx.Pen(wx.Colour(*border), 1))
        gc.DrawRoundedRectangle(0.5, 0.5, width - 1, height - 1, 10)


def _bitmap(image: Any) -> Any:
    """A wx bitmap from a Pillow RGBA image."""
    return wx.Bitmap.FromBufferRGBA(image.width, image.height, image.tobytes())


def _light(colour: tuple[int, int, int], back: Any, ring: Any) -> Any:
    from PIL import Image, ImageDraw

    scale = 4
    size = LIGHT * scale
    background = tuple(back[:3]) if not isinstance(back, wx.Colour) else back.Get()[:3]
    image = Image.new("RGBA", (size, size), (*background, 255))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, size - 1, size - 1), fill=(*tuple(ring[:3]), 255))
    draw.ellipse((scale * 2, scale * 2, size - 1 - scale * 2, size - 1 - scale * 2), fill=colour)
    return _bitmap(image.resize((LIGHT, LIGHT), Image.Resampling.LANCZOS))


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
