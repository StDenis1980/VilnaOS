#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make vilna-login.jpg, the background of the login screen (GDM), from Сонце dark.

Сонце dark (Dmytro Sizmin, CC-BY-SA-4.0) is scaled to 1920 × 1080 and blurred,
as in vilna-backgrounds 0.2. Darkening its gold sun with brightness 0.55 made
a muddy brown glow behind the password field (VM check, 2026-11-24), so the
blurred picture is now mapped by its lightness onto a ramp of night blues:
the sun's ring becomes a calm cornflower dusk, the colour of the focused
field. White text in the middle keeps a contrast of at least 6.9:1 (checked
here; the script fails otherwise). GNOME Shell always draws the login screen
dark, so there is one picture, not a light and a dark one.

    python3 tools/make_login_background.py [--src ...] [--out ...]

Needs Pillow.
"""

from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

PACKAGE = (
    Path(__file__).resolve().parent.parent / "obs" / "packages" / "vilna-backgrounds"
)
SIZE = (1920, 1080)
BLUR = 56
# Lightness of the blurred picture (0 darkest … 1 lightest) → colour.
RAMP = (
    (0.0, (0x0B, 0x15, 0x26)),
    (0.45, (0x16, 0x26, 0x4A)),
    (0.8, (0x28, 0x3D, 0x7A)),
    (1.0, (0x3A, 0x51, 0x9A)),
)
MIN_CONTRAST = 6.9
# Where white text and the field sit: the middle of the screen.
MIDDLE = (560, 240, 1360, 840)


def lut(low: int, high: int) -> list[int]:
    out = []
    for channel in range(3):
        for value in range(256):
            t = min(1.0, max(0.0, (value - low) / max(1, high - low)))
            for (a, ca), (b, cb) in itertools.pairwise(RAMP):
                if a <= t <= b:
                    u = (t - a) / (b - a)
                    out.append(round(ca[channel] + (cb[channel] - ca[channel]) * u))
                    break
    return out


def contrast_with_white(image: Image.Image) -> float:
    def linear(c: int) -> float:
        v = c / 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4

    worst = 21.0
    x0, y0, x1, y1 = MIDDLE
    for y in range(y0, y1, 4):
        for x in range(x0, x1, 4):
            r, g, b = image.getpixel((x, y))
            lum = 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)
            worst = min(worst, 1.05 / (lum + 0.05))
    return worst


def make(src: Path) -> Image.Image:
    picture = Image.open(src).convert("RGB").resize(SIZE, Image.LANCZOS)
    lightness = ImageOps.grayscale(picture.filter(ImageFilter.GaussianBlur(BLUR)))
    low, high = lightness.getextrema()
    return Image.merge("RGB", [lightness] * 3).point(lut(low, high))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--src", type=Path, default=PACKAGE / "vilna-sonce-dark.jpg")
    parser.add_argument("--out", type=Path, default=PACKAGE / "vilna-login.jpg")
    args = parser.parse_args(argv)
    image = make(args.src)
    contrast = contrast_with_white(image)
    if contrast < MIN_CONTRAST:
        print(
            f"white text would have {contrast:.2f}:1, less than {MIN_CONTRAST}:1",
            file=sys.stderr,
        )
        return 1
    image.save(args.out, quality=88)
    print(f"{args.out}: white text in the middle at least {contrast:.2f}:1")
    return 0


if __name__ == "__main__":
    sys.exit(main())
