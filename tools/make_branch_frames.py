#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw the temporary frames of the installer's growing branch (branch-NN.png).

Until the designer's animation arrives, the progress screen of the installer
shows these frames (``installer/src/vilna_installer/branch.py`` takes numbered
PNG frames from ``data/branch/light/`` and ``data/branch/dark/``). A stem in
Petrykivka strokes grows from the left; narrow leaves and cornflower buds
open along it, and three cornflowers bloom. There is no kingfisher: the
designer draws it later, and the release sign is still laid over the last
frame by the window.

The frames are 960 × 300 px (twice the 480 × 150 of the widget) on a
transparent ground, one set for the light and one for the dark style. Run
it again after changing the drawing; it writes the frames and nothing else:

    python3 tools/make_branch_frames.py [--frames 48] [--out installer/src/vilna_installer/data/branch]
"""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "installer" / "src" / "vilna_installer" / "data" / "branch"
WIDTH, HEIGHT = 960, 300
FRAMES = 48

# Palette (docs/design/brief.md, section 2)
GOLD = (0.961, 0.761, 0.290)
ORANGE = (0.941, 0.588, 0.227)
LEAF = (0.369, 0.612, 0.463)
LEAF_DARK = (0.475, 0.718, 0.565)
CREAM = (0.949, 0.910, 0.835)
NIGHT = (0.122, 0.204, 0.361)
CORNFLOWER = (0.176, 0.420, 1.0)
CORNFLOWER_DEEP = (0.106, 0.278, 0.788)
CORNFLOWER_DARK = (0.357, 0.549, 1.0)
CORNFLOWER_DARK_DEEP = (0.235, 0.420, 0.902)

# The stem: a cubic Bézier in a 1000 × 300 box, from bottom left to the right.
STEM = ((40.0, 250.0), (300.0, 290.0), (600.0, 60.0), (900.0, 120.0))
# Leaves (t, side, colour key): narrow, as cornflower leaves are.
LEAVES = (
    (0.08, 1, "leaf"),
    (0.15, -1, "gold"),
    (0.24, 1, "leaf"),
    (0.31, -1, "orange"),
    (0.45, 1, "gold"),
    (0.52, -1, "leaf"),
    (0.64, 1, "leaf"),
    (0.70, -1, "gold"),
    (0.86, 1, "orange"),
)
BUDS = ((0.20, -1), (0.56, 1), (0.92, -1))
FLOWERS = ((0.36, 1.0), (0.60, 0.85), (0.80, 1.1))  # t and size


def point(t: float) -> tuple[float, float]:
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = STEM
    u = 1 - t
    return (
        u**3 * x0 + 3 * u * u * t * x1 + 3 * u * t * t * x2 + t**3 * x3,
        u**3 * y0 + 3 * u * u * t * y1 + 3 * u * t * t * y2 + t**3 * y3,
    )


def angle(t: float) -> float:
    a, b = point(max(0.0, t - 0.01)), point(min(1.0, t + 0.01))
    return math.atan2(b[1] - a[1], b[0] - a[0])


def opened(at: float, grown: float, span: float = 0.06) -> float:
    """How open (0–1) something at ``at`` is when the stem reached ``grown``, eased."""
    u = min(1.0, max(0.0, (grown - at) / span))
    return 1 - (1 - u) ** 3


def colours(dark: bool) -> dict[str, tuple[float, float, float]]:
    return {
        "stem": CREAM if dark else NIGHT,
        "leaf": LEAF_DARK if dark else LEAF,
        "gold": GOLD,
        "orange": ORANGE,
        "petal": CORNFLOWER_DARK if dark else CORNFLOWER,
        "deep": CORNFLOWER_DARK_DEEP if dark else CORNFLOWER_DEEP,
    }


def stem(cr: cairo.Context, grown: float, colour) -> None:
    """The stem up to ``grown``, thinner towards the tip, as one filled stroke."""
    steps = max(2, int(120 * grown))
    left, right = [], []
    for i in range(steps + 1):
        t = grown * i / steps
        x, y = point(t)
        a = angle(t)
        half = (10 - 6 * t) / 2
        left.append((x - math.sin(a) * half, y + math.cos(a) * half))
        right.append((x + math.sin(a) * half, y - math.cos(a) * half))
    cr.move_to(*left[0])
    for p in left[1:]:
        cr.line_to(*p)
    tip = point(grown)
    cr.line_to(*tip)
    for p in reversed(right):
        cr.line_to(*p)
    cr.close_path()
    cr.set_source_rgb(*colour)
    cr.fill()
    cr.arc(*point(0.0), 5, 0, 2 * math.pi)
    cr.fill()


def leaf(cr: cairo.Context, at: float, side: int, colour, u: float) -> None:
    """A narrow grain-shaped leaf, a Petrykivka stroke with a fine vein."""
    if u <= 0:
        return
    x, y = point(at)
    length = 82 * u
    width = length * 0.16
    cr.save()
    cr.translate(x, y)
    cr.rotate(angle(at) - side * 0.75)
    cr.move_to(0, 0)
    cr.curve_to(length * 0.3, -width * 1.6, length * 0.75, -width * 1.2, length, 0)
    cr.curve_to(length * 0.75, width * 0.7, length * 0.3, width * 0.9, 0, 0)
    cr.set_source_rgb(*colour)
    cr.fill()
    cr.move_to(length * 0.08, 0)
    cr.curve_to(
        length * 0.4, -width * 0.35, length * 0.7, -width * 0.2, length * 0.92, 0
    )
    cr.set_line_width(1.2)
    cr.set_source_rgba(1, 1, 1, 0.35)
    cr.stroke()
    cr.restore()


def bud(cr: cairo.Context, at: float, side: int, c: dict, u: float) -> None:
    """A cornflower bud on a short stalk: a green cup with blue tips."""
    if u <= 0:
        return
    x, y = point(at)
    a = angle(at) - side * 1.1
    stalk = 26 * u
    bx, by = x + math.cos(a) * stalk, y + math.sin(a) * stalk
    cr.move_to(x, y)
    cr.line_to(bx, by)
    cr.set_line_width(3)
    cr.set_source_rgb(*c["stem"])
    cr.stroke()
    r = 12 * u
    cr.save()
    cr.translate(bx, by)
    cr.rotate(a + math.pi / 2)
    for i in (-1, 0, 1):
        cr.move_to(i * r * 0.45, -r * 0.6)
        cr.line_to(i * r * 0.55 - r * 0.22, -r * 1.45)
        cr.line_to(i * r * 0.55 + r * 0.22, -r * 1.45)
        cr.close_path()
    cr.set_source_rgb(*c["petal"])
    cr.fill()
    cr.move_to(-r * 0.75, -r * 0.6)
    cr.curve_to(-r * 0.9, r * 0.6, r * 0.9, r * 0.6, r * 0.75, -r * 0.6)
    cr.close_path()
    cr.set_source_rgb(*c["leaf"])
    cr.fill()
    cr.restore()


def petal(cr: cairo.Context, radius: float) -> None:
    """One cornflower floret: a funnel that opens into a ragged, toothed rim."""
    inner = radius * 0.28
    cr.move_to(inner, -radius * 0.05)
    cr.curve_to(
        radius * 0.55,
        -radius * 0.12,
        radius * 0.75,
        -radius * 0.3,
        radius * 0.86,
        -radius * 0.3,
    )
    teeth = 4
    for k in range(teeth + 1):
        s = -0.3 + 0.6 * k / teeth
        tip = radius * (1.0 if k % 2 == 0 else 0.9)
        cr.line_to(tip, radius * s)
        if k < teeth:
            mid = -0.3 + 0.6 * (k + 0.5) / teeth
            cr.line_to(radius * 0.84, radius * mid)
    cr.curve_to(
        radius * 0.75, radius * 0.3, radius * 0.55, radius * 0.12, inner, radius * 0.05
    )
    cr.close_path()


def flower(cr: cairo.Context, at: float, size: float, c: dict, u: float) -> None:
    """A cornflower facing us: two rings of toothed florets and a deep blue heart."""
    if u <= 0:
        return
    x, y = point(at)
    y -= 40 * u * size
    cr.move_to(*point(at))
    cr.line_to(x, y)
    cr.set_line_width(3)
    cr.set_source_rgb(*c["stem"])
    cr.stroke()
    radius = 34 * u * size
    cr.save()
    cr.translate(x, y)
    cr.rotate(at * 3)
    for ring, (count, scale, colour) in enumerate(
        ((9, 1.0, c["petal"]), (9, 0.72, c["deep"]))
    ):
        for i in range(count):
            cr.save()
            cr.rotate(i * 2 * math.pi / count + ring * math.pi / count)
            petal(cr, radius * scale)
            cr.set_source_rgb(*colour)
            cr.fill()
            cr.restore()
    cr.arc(0, 0, radius * 0.26, 0, 2 * math.pi)
    cr.set_source_rgb(*c["deep"])
    cr.fill()
    for i in range(7):
        a = i * 2 * math.pi / 7
        cr.arc(
            math.cos(a) * radius * 0.13,
            math.sin(a) * radius * 0.13,
            radius * 0.045,
            0,
            2 * math.pi,
        )
        cr.set_source_rgb(*c["gold"])
        cr.fill()
    cr.restore()


def frame(grown: float, dark: bool) -> cairo.ImageSurface:
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, WIDTH, HEIGHT)
    cr = cairo.Context(surface)
    cr.set_antialias(cairo.ANTIALIAS_BEST)
    scale = min(WIDTH / 1000, HEIGHT / 300)
    cr.translate((WIDTH - 1000 * scale) / 2, (HEIGHT - 300 * scale) / 2)
    cr.scale(scale, scale)
    c = colours(dark)
    if grown > 0:
        for at, side, key in LEAVES:
            leaf(cr, at, side, c[key], opened(at, grown))
        for at, side in BUDS:
            bud(cr, at, side, c, opened(at, grown, 0.05))
        stem(cr, grown, c["stem"])
        for at, size in FLOWERS:
            flower(cr, at, size, c, opened(at, grown, 0.09))
    surface.flush()
    return surface


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--frames", type=int, default=FRAMES)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args(argv)
    if not 2 <= args.frames <= 240:
        print(
            "--frames must be from 2 to 240 (branch.py reads at most 240).",
            file=sys.stderr,
        )
        return 2
    for style in ("light", "dark"):
        folder = args.out / style
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.glob("branch-*.png"):
            old.unlink()
        for k in range(args.frames):
            grown = k / (args.frames - 1)
            frame(grown, style == "dark").write_to_png(
                str(folder / f"branch-{k + 1:02d}.png")
            )
    print(f"{args.frames} frames × 2 styles in {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
