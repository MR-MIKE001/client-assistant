"""Themes: normal, large text and high contrast. Applied without a restart (E7)."""

from __future__ import annotations

from dataclasses import dataclass

# Large text body size. 18 px at 96 DPI is 13.5 pt; 14 pt gives 18.7 px.
LARGE_POINTS = 14
NORMAL_POINTS = 10


RGB = tuple[int, int, int]


@dataclass(frozen=True)
class Palette:
    """The window's colours (D58). Every text colour meets WCAG AA on its background."""

    page: RGB  # behind the cards
    card: RGB  # cards, text boxes and lists
    border: RGB  # card outlines (decoration only)
    text: RGB
    muted: RGB  # labels of lesser weight and the version line
    header: RGB  # the band at the top, in the icon's teal
    header_text: RGB
    accent: RGB  # the Speak button
    accent_text: RGB


NORMAL_PALETTE = Palette(
    page=(241, 245, 246),
    card=(255, 255, 255),
    border=(208, 219, 223),
    text=(28, 43, 51),
    muted=(78, 94, 102),
    header=(11, 85, 102),
    header_text=(255, 255, 255),
    accent=(11, 85, 102),
    accent_text=(255, 255, 255),
)
HIGH_CONTRAST_PALETTE = Palette(
    page=(0, 0, 0),
    card=(0, 0, 0),
    border=(255, 255, 255),
    text=(255, 255, 255),
    muted=(255, 255, 255),
    header=(0, 0, 0),
    header_text=(255, 255, 255),
    accent=(255, 255, 0),
    accent_text=(0, 0, 0),
)


@dataclass(frozen=True)
class Theme:
    name: str
    points: int
    foreground: RGB | None  # None means the Windows default
    background: RGB | None
    palette: Palette | None = None  # None: Windows' own colours (its high contrast mode is on)

    @property
    def pixels(self) -> float:
        return self.points * 96 / 72


def theme_for(large_text: bool, high_contrast: bool, system_contrast: bool = False) -> Theme:
    """``system_contrast``: Windows' high contrast mode is on, so its colours are kept."""
    points = LARGE_POINTS if large_text else NORMAL_POINTS
    if system_contrast:
        return Theme("windows high contrast", points, None, None, None)
    if high_contrast:
        return Theme("high contrast", points, (255, 255, 255), (0, 0, 0), HIGH_CONTRAST_PALETTE)
    name = "large text" if large_text else "normal"
    return Theme(name, points, NORMAL_PALETTE.text, NORMAL_PALETTE.card, NORMAL_PALETTE)


def windows_high_contrast() -> bool:
    """Whether Windows' own high contrast mode is on (Settings, Accessibility, Contrast themes)."""
    import ctypes
    import sys

    if sys.platform != "win32":
        return False

    class HighContrast(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_uint),
            ("dwFlags", ctypes.c_uint),
            ("lpszDefaultScheme", ctypes.c_wchar_p),
        ]

    info = HighContrast()
    info.cbSize = ctypes.sizeof(HighContrast)
    spi_gethighcontrast, hcf_highcontraston = 0x0042, 0x1
    ok = ctypes.windll.user32.SystemParametersInfoW(
        spi_gethighcontrast, info.cbSize, ctypes.byref(info), 0
    )
    return bool(ok and info.dwFlags & hcf_highcontraston)


def _luminance(rgb: tuple[int, int, int]) -> float:
    def channel(value: int) -> float:
        c = value / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    """WCAG 2 contrast ratio."""
    light, dark = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)
