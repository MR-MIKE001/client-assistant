"""Accessible window, themes and tray (Phases 4 and 5). Screen reader checks are manual."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from assistant.app import Assistant
from assistant.runtime import Runtime
from assistant.state import State
from assistant.ui.theme import contrast_ratio, theme_for
from assistant.ui.tray import icon_image

wx = pytest.importorskip("wx")


def test_large_text_is_at_least_18_px() -> None:
    assert theme_for(large_text=True, high_contrast=False).pixels >= 18
    assert theme_for(large_text=True, high_contrast=True).pixels >= 18


def test_high_contrast_is_at_least_7_to_1() -> None:
    theme = theme_for(large_text=False, high_contrast=True)
    assert theme.foreground and theme.background
    assert contrast_ratio(theme.foreground, theme.background) >= 7


def test_every_text_colour_is_readable() -> None:
    """D58: each text colour meets WCAG AA (4.5:1) on its background; 7:1 in high contrast."""
    from assistant.ui.theme import HIGH_CONTRAST_PALETTE, NORMAL_PALETTE

    for palette, least in ((NORMAL_PALETTE, 4.5), (HIGH_CONTRAST_PALETTE, 7.0)):
        pairs = [
            (palette.text, palette.card),
            (palette.text, palette.page),
            (palette.muted, palette.card),
            (palette.muted, palette.page),
            (palette.header_text, palette.header),
            (palette.accent_text, palette.accent),
        ]
        for text, back in pairs:
            assert contrast_ratio(text, back) >= least, (text, back)


def test_windows_high_contrast_keeps_its_colours() -> None:
    theme = theme_for(large_text=True, high_contrast=False, system_contrast=True)
    assert theme.palette is None and theme.foreground is None and theme.pixels >= 18


def test_contrast_formula() -> None:
    assert round(contrast_ratio((255, 255, 255), (0, 0, 0)), 1) == 21.0
    assert round(contrast_ratio((119, 119, 119), (255, 255, 255)), 2) == 4.48


def test_every_state_has_its_own_icon_shape() -> None:
    images = {state: icon_image(state).tobytes() for state in State}
    distinct = {State.IDLE, State.LISTENING, State.PAUSED, State.STOPPED, State.SPEAKING}
    assert len({images[s] for s in distinct}) == len(distinct)
    # Shapes are white on dark only: no state depends on colour.
    for state in State:
        colours = {pixel[:3] for pixel in icon_image(state).get_flattened_data() if pixel[3]}
        assert colours <= {(255, 255, 255), (20, 20, 20)} | {
            c for c in colours if c[0] == c[1] == c[2]
        }


def test_every_state_has_a_text_label(assistant: Assistant) -> None:
    for state in State:
        assert assistant.messages.get(f"state_{state.value.lower()}")


# ---- the window ------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def app() -> Iterator[Any]:
    application = wx.App(False)
    yield application


def pump(condition: Callable[[], bool] = lambda: False, timeout: float = 1.0) -> None:
    """Run a real event loop (timers included) until the condition holds or time runs out."""
    loop = wx.GUIEventLoop()
    previous = wx.EventLoop.GetActive()
    wx.EventLoop.SetActive(loop)
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            while loop.Pending():
                loop.Dispatch()
            wx.GetApp().ProcessPendingEvents()
            loop.ProcessIdle()
            if condition():
                return
            time.sleep(0.01)
    finally:
        wx.EventLoop.SetActive(previous)


@pytest.fixture
def window(app: Any, assistant: Assistant, allowlist: Any, platform: Any) -> Iterator[Any]:
    from assistant.ui.window import MainWindow

    assistant.start_worker()
    frame = MainWindow(Runtime(assistant, allowlist, platform, Path("models")))
    frame.Show()
    pump()
    yield frame
    frame._timer.Stop()
    frame.Destroy()
    pump()


def interactive(frame: Any) -> list[Any]:
    found: list[Any] = []

    def walk(widget: Any) -> None:
        for child in widget.GetChildren():
            if isinstance(child, wx.Control) and not isinstance(
                child,
                wx.StaticText | wx.StaticBox | wx.StaticBitmap,  # decoration
            ):
                found.append(child)
            walk(child)

    walk(frame)
    return found


def test_every_control_has_a_name_and_takes_focus(window: Any) -> None:
    controls = [c for c in interactive(window) if c.IsShown()]
    assert len(controls) >= 12
    for control in controls:
        assert control.GetName().strip() and control.GetName() not in ("button", "text", "listBox")
        assert control.AcceptsFocus(), control.GetName()


def test_tab_reaches_every_control(window: Any) -> None:
    expected = {c.GetName() for c in interactive(window) if c.IsShown()}
    window.input.SetFocus()
    pump()
    seen: set[str] = set()
    for _ in range(len(expected) * 3):
        focused = window.FindFocus()
        if focused is None:
            # Another program took the foreground (e.g. the editor running the tests).
            # Get focus back and carry on, rather than crashing on None.
            window.Raise()
            window.input.SetFocus()
            pump()
            continue
        name = focused.GetName()
        parent = focused.GetParent()
        seen.add(name if name in expected else parent.GetName())
        focused.Navigate(wx.NavigationKeyEvent.IsForward)
        pump()
    assert expected <= seen


def test_typed_request_and_reply_are_shown(window: Any, speaker: Any) -> None:
    window.input.SetValue("open Documents")
    window._on_send(None)
    pump(lambda: len(window.conversation.GetValue().splitlines()) == 2, timeout=3)
    assert window.conversation.GetValue().splitlines() == [
        "You: open Documents",
        "Assistant: Done. I have opened the Documents folder.",
    ]
    assert speaker.spoken == [
        "Done. I have opened the Documents folder."
    ]  # the same wording is spoken


def test_long_replies_wrap_inside_the_window(window: Any) -> None:
    """D59: a long reply wraps onto more lines instead of running past the window's edge."""
    long_reply = "I can open your folders, websites, apps, documents, songs and pictures. " * 4
    window._on_message("assistant", long_reply.strip())
    pump()
    box = window.conversation
    assert box.GetValue().count("\n") == 0  # one message is one line of text...
    assert box.GetNumberOfLines() > 1  # ...shown on several lines
    assert box.GetBestSize().width <= window.GetClientSize().width


def test_status_line_follows_the_state(window: Any, assistant: Assistant) -> None:
    assistant.pause("window")
    pump(lambda: "Paused" in window.status.GetLabel())
    assert window.status.GetLabel() == "Status: Paused, not listening"
    assert window.pause_button.GetLabel() == "Resume"
    window._on_pause(None)
    pump(lambda: window.status.GetLabel() == "Status: Ready")
    assistant.stop("window")
    pump(lambda: window.stop_button.GetLabel() == "Start")
    window._on_stop(None)
    pump(lambda: assistant.state is State.IDLE)


def test_theme_applies_within_one_second(window: Any, tmp_path: Path) -> None:
    started = time.monotonic()
    window.large.SetValue(True)
    window._save("ui", "large_text", True)
    window._save("ui", "high_contrast", True)
    pump(lambda: window.input.GetFont().GetPointSize() >= 14)
    assert time.monotonic() - started < 1
    assert window.input.GetForegroundColour() == wx.Colour(255, 255, 255)
    assert window.panel.GetBackgroundColour() == wx.Colour(0, 0, 0)
    # A change made outside the window (by voice, or in the file) is picked up too.
    (tmp_path / "settings.yaml").write_text("ui: {large_text: false, high_contrast: false}")
    pump(lambda: window.input.GetFont().GetPointSize() < 14, timeout=1.5)
    assert window.input.GetFont().GetPointSize() < 14


def test_confirmation_buttons(app: Any, make_assistant: Any, allowlist: Any, platform: Any) -> None:
    from assistant.safety.policy import Policy
    from assistant.ui.window import MainWindow

    assistant = make_assistant(policy=Policy(allowlist, ("open_folder",)), confirm_timeout=5)
    assistant.start_worker()
    frame = MainWindow(Runtime(assistant, allowlist, platform, Path("models")))
    frame.Show()
    try:
        assert not frame.yes.IsShown()
        assistant.submit("open Documents", "typed")
        pump(lambda: frame.yes.IsShown(), timeout=3)
        assert frame.no.IsShown()
        frame._answer(True)
        pump(lambda: len(platform.calls) == 1, timeout=3)
        pump(lambda: not frame.yes.IsShown(), timeout=3)
        assert not frame.yes.IsShown()
    finally:
        frame._timer.Stop()
        frame.Destroy()
        pump()


def test_rate_spin_saves_the_setting(window: Any, assistant: Assistant) -> None:
    window._save("speech_output", "rate", 1.3)
    pump(lambda: window.rate.GetValue() == 130)
    assert assistant.store.get().speech_output.rate == 1.3


def test_window_fits_the_screen_and_scrolls(window: Any) -> None:
    """On a short screen (this laptop: 672 px) every control must still be reachable."""
    area = wx.Display(0).GetClientArea()
    width, height = window.GetSize()
    assert width <= area.width and height <= area.height
    window.SetSize(660, 300)  # much shorter than the contents
    pump()
    window.volume.SetFocus()  # the last control in Settings
    pump()
    top = window.panel.GetScreenRect().GetTop()
    bottom = window.panel.GetScreenRect().GetBottom()
    rect = window.volume.GetScreenRect()
    assert top <= rect.GetTop() and rect.GetBottom() <= bottom + 1


def test_name_fields_come_first_in_settings(window: Any) -> None:
    order = [c.GetName() for c in interactive(window)]
    messages = window.assistant.messages
    assert order.index(messages.get("label_client_name")) < order.index(
        messages.get("label_large_text")
    )
    assert order.index(messages.get("label_save_names")) < order.index(
        messages.get("label_large_text")
    )


def test_close_button_ends_the_program(
    app: Any, assistant: Assistant, allowlist: Any, platform: Any
) -> None:
    """D51: the close button (and Alt+F4) quit, like Quit in the tray."""
    from assistant.ui.window import MainWindow

    class Tray:
        stopped = 0

        def stop(self) -> None:
            Tray.stopped += 1

        def show_state(self, state: Any) -> None:
            return None

    frame = MainWindow(Runtime(assistant, allowlist, platform, Path("models")))
    frame.tray = Tray()  # type: ignore[assignment]
    frame.Show()
    pump()
    frame.Close()
    pump(lambda: not frame)
    assert not frame  # destroyed, not hidden
    assert Tray.stopped == 1
