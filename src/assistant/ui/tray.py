"""Tray icon. It is always shown while the assistant runs (brief section 14), and shows the state
by shape and by tooltip text, never by colour alone (E5)."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from PIL import Image, ImageDraw

from assistant import __version__
from assistant.state import State

log = logging.getLogger(__name__)
SIZE = 64


def icon_image(state: State) -> Image.Image:
    """A distinct shape per state: ring (ready), filled dot (listening), bars (paused), square."""
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    ink, paper = (255, 255, 255, 255), (20, 20, 20, 255)
    draw.ellipse((2, 2, SIZE - 2, SIZE - 2), fill=paper, outline=ink, width=4)
    if state is State.LISTENING:
        draw.ellipse((16, 16, SIZE - 16, SIZE - 16), fill=ink)
    elif state is State.PAUSED:
        draw.rectangle((20, 16, 28, SIZE - 16), fill=ink)
        draw.rectangle((36, 16, 44, SIZE - 16), fill=ink)
    elif state is State.STOPPED:
        draw.rectangle((18, 18, SIZE - 18, SIZE - 18), fill=ink)
    elif state in (State.THINKING, State.ACTING, State.CONFIRMING):
        for x in (18, 30, 42):
            draw.ellipse((x - 4, 28, x + 4, 36), fill=ink)
    elif state is State.SPEAKING:
        draw.polygon([(18, 24), (28, 24), (40, 14), (40, 50), (28, 40), (18, 40)], fill=ink)
    else:  # IDLE / ready
        draw.ellipse((22, 22, SIZE - 22, SIZE - 22), outline=ink, width=4)
    return image


class Tray:
    def __init__(
        self,
        title: str,
        labels: Callable[[str], str],
        state_label: Callable[[], str],
        actions: dict[str, Callable[[], None]],
        is_paused: Callable[[], bool],
        is_stopped: Callable[[], bool],
    ) -> None:
        import pystray

        self._title = title
        self._labels = labels
        self._state_label = state_label
        item, menu = pystray.MenuItem, pystray.Menu

        def run(name: str) -> Callable[..., None]:
            def handler(*_: Any) -> None:
                try:
                    actions[name]()
                except Exception:
                    log.exception("tray action %s failed", name)

            return handler

        self._icon = pystray.Icon(
            "ClientAssistant",
            icon_image(State.IDLE),
            self._tooltip(),
            menu(
                item(labels("label_show_window"), run("show"), default=True),
                item(labels("label_status"), run("status")),
                item(
                    lambda _: labels("label_resume" if is_paused() else "label_pause"),
                    run("pause"),
                ),
                item(
                    lambda _: labels("label_start" if is_stopped() else "label_stop"), run("stop")
                ),
                item(labels("label_open_log"), run("open_log")),
                item(labels("label_settings"), run("settings")),
                item(labels("label_quit"), run("quit")),
            ),
        )

    def _tooltip(self) -> str:
        text = self._labels("tray_tooltip")
        text = text.replace("{title}", self._title).replace("{version}", __version__)
        return text.replace("{state}", self._state_label())[:127]

    def start(self) -> None:
        threading.Thread(target=self._icon.run, name="tray", daemon=True).start()

    def show_state(self, state: State) -> None:
        self._icon.icon = icon_image(state)
        self._icon.title = self._tooltip()
        self._icon.update_menu()

    def stop(self) -> None:
        self._icon.stop()
