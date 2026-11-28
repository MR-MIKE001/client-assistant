"""Themes: normal, large text and high contrast. Applied without a restart (E7)."""

from __future__ import annotations

from dataclasses import dataclass

# Large text body size. 18 px at 96 DPI is 13.5 pt; 14 pt gives 18.7 px.
LARGE_POINTS = 14
NORMAL_POINTS = 10


@dataclass(frozen=True)
class Theme:
    name: str
    points: int
    foreground: tuple[int, int, int] | None  # None means the Windows default
    background: tuple[int, int, int] | None

    @property
    def pixels(self) -> float:
        return self.points * 96 / 72


def theme_for(large_text: bool, high_contrast: bool) -> Theme:
    points = LARGE_POINTS if large_text else NORMAL_POINTS
    if high_contrast:
        return Theme("high contrast", points, (255, 255, 255), (0, 0, 0))
    return Theme("large text" if large_text else "normal", points, None, None)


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
