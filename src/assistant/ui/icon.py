"""The application icon: a white speech bubble with three sound bars on a teal tile.

Drawn in code, so the program, the window and the installer always share one design and no
binary has to be edited by hand. ``packaging/make_icon.py`` writes the .ico used by the build.
High contrast (white on #0B5566 is about 8:1), and bold enough to read at 16 x 16 pixels.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

TEAL = (11, 85, 102, 255)
WHITE = (255, 255, 255, 255)
ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)
_SCALE = 8  # drawn larger, then reduced, for smooth edges


def app_icon(size: int) -> Image.Image:
    """The icon at ``size`` x ``size`` pixels, with a transparent background."""
    big = size * _SCALE
    image = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    def box(x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        return (round(x0 * big), round(y0 * big), round(x1 * big), round(y1 * big))

    small = size <= 24
    # Tile: fills more of the square at small sizes, where every pixel counts.
    inset = 0.0 if small else 0.03
    draw.rounded_rectangle(
        box(inset, inset, 1 - inset, 1 - inset), radius=round(big * 0.22), fill=TEAL
    )

    # Speech bubble with a tail at the lower left.
    bubble = box(0.17, 0.2, 0.83, 0.7) if not small else box(0.12, 0.16, 0.88, 0.72)
    draw.rounded_rectangle(bubble, radius=round(big * (0.16 if not small else 0.14)), fill=WHITE)
    tail = (
        [(0.27, 0.62), (0.47, 0.66), (0.24, 0.84)]
        if not small
        else [(0.2, 0.62), (0.44, 0.68), (0.16, 0.9)]
    )
    draw.polygon([(round(x * big), round(y * big)) for x, y in tail], fill=WHITE)

    # Three sound bars inside the bubble, tallest in the middle.
    centre_y = (bubble[1] + bubble[3]) / 2 / big
    width = 0.085 if not small else 0.12
    gap = 0.17 if not small else 0.22
    heights = (0.16, 0.28, 0.16) if not small else (0.2, 0.34, 0.2)
    for index, height in enumerate(heights):
        x = 0.5 + (index - 1) * gap
        draw.rounded_rectangle(
            box(x - width / 2, centre_y - height / 2, x + width / 2, centre_y + height / 2),
            radius=round(big * width / 2),
            fill=TEAL,
        )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def write_ico(path: Path) -> None:
    """Write a Windows .ico with every size Windows asks for, each drawn for its own size."""
    images = [app_icon(size) for size in ICO_SIZES]
    path.parent.mkdir(parents=True, exist_ok=True)
    images[-1].save(
        path,
        format="ICO",
        sizes=[(size, size) for size in ICO_SIZES],
        append_images=images[:-1],
    )
