"""The application icon (replaces PyInstaller's default Python icon)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image

from assistant.ui.icon import ICO_SIZES, TEAL, WHITE, app_icon, write_ico

REPO = Path(__file__).resolve().parents[1]
ICO = REPO / "packaging" / "ClientAssistant.ico"


def test_every_size_is_drawn_at_that_size() -> None:
    for size in ICO_SIZES:
        image = app_icon(size)
        assert image.size == (size, size)
        assert image.mode == "RGBA"


def test_icon_is_teal_with_a_white_bubble() -> None:
    image = app_icon(64)
    colours = {pixel[:3] for pixel in image.getdata() if pixel[3] == 255}
    assert TEAL[:3] in colours
    assert WHITE[:3] in colours


def test_written_ico_has_every_size(tmp_path: Path) -> None:
    target = tmp_path / "app.ico"
    write_ico(target)
    with Image.open(target) as ico:
        assert set(ico.info["sizes"]) == {(s, s) for s in ICO_SIZES}


def test_build_uses_the_icon() -> None:
    assert ICO.is_file(), "run: uv run python packaging/make_icon.py"
    with Image.open(ICO) as ico:
        assert (256, 256) in ico.info["sizes"]
        assert (16, 16) in ico.info["sizes"]
    assert "ClientAssistant.ico" in (REPO / "packaging" / "assistant.spec").read_text()
    assert "SetupIconFile=ClientAssistant.ico" in (REPO / "packaging" / "installer.iss").read_text()
