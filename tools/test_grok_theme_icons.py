#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for thirdparty/grok-bot/theme_icons.py (Grok Bot's ghost recoloured
for the light and dark Vilna icon themes on the person's computer).

The vendor icon is not in the repo, so the tests draw a stand-in: a light
disc with two dark eyes on a dark square, big enough that
the tile and the ghost's size can be told apart.

Run: python3 tools/test_grok_theme_icons.py
"""

from __future__ import annotations

import importlib.util
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("theme_icons", ROOT / "thirdparty/grok-bot/theme_icons.py")
ti = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ti)

SIZE = 32


def stand_in() -> list[bytearray]:
    """RGB rows: dark square, light disc, two dark eyes."""
    rows = []
    for y in range(SIZE):
        row = bytearray()
        for x in range(SIZE):
            disc = (x - 16) ** 2 + (y - 16) ** 2 < 12 ** 2
            eye = (x - 12) ** 2 + (y - 14) ** 2 < 4 or (x - 20) ** 2 + (y - 14) ** 2 < 4
            v = 250 if disc and not eye else 5
            row += bytes((v, v, v))
        rows.append(row)
    return rows


def encode(rows: list[bytearray], colour: int, n: int, filters=(0, 1, 2, 3, 4)) -> bytes:
    """A PNG whose rows use each filter in turn, as real encoders do."""
    raw, prev = bytearray(), bytearray(len(rows[0]))
    for y, line in enumerate(rows):
        f = filters[y % len(filters)]
        out = bytearray(len(line))
        for i, v in enumerate(line):
            a = line[i - n] if i >= n else 0
            b = prev[i]
            c = prev[i - n] if i >= n else 0
            pred = {0: 0, 1: a, 2: b, 3: (a + b) >> 1, 4: ti._paeth(a, b, c)}[f]
            out[i] = (v - pred) & 255
        raw += bytes((f,)) + out
        prev = line

    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    width = len(rows[0]) // n
    return (ti.PNG_MAGIC + chunk(b"IHDR", struct.pack(">IIBBBBB", width, len(rows), 8, colour, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


def pixel(rows, x, y):
    return tuple(rows[y][x * 4:x * 4 + 4])


class GhostTest(unittest.TestCase):
    def test_every_png_filter_decodes_to_the_same_picture(self):
        rgb = stand_in()
        _, _, plain = ti.read_png(encode(rgb, 2, 3, filters=(0,)))
        _, _, filtered = ti.read_png(encode(rgb, 2, 3))
        self.assertEqual(plain, filtered)

    def test_the_ghost_sits_small_and_centred_on_a_rounded_tile(self):
        _, _, rows = ti.read_png(encode(stand_in(), 2, 3))
        for colours in ti.THEMES.values():
            tile_c, ink, _ = colours
            out = ti.tile(SIZE, SIZE, rows, colours)
            corner, edge, body = pixel(out, 0, 0), pixel(out, 3, 16), pixel(out, 16, 22)
            self.assertLess(corner[3], 10, "the canvas corner stays see-through")
            self.assertGreater(edge[3], 240, "the tile reaches near the canvas edge")
            self.assertEqual(edge[:3], tile_c, "the tile has its own colour")
            self.assertEqual(pixel(out, 16, 16)[3], 255)
            # the ghost is smaller than the vendor's, which filled the canvas
            near = lambda c, want: max(abs(a - b) for a, b in zip(c, want)) <= 8  # the stand-in is 250, not 255
            ghost_cols = [x for x in range(SIZE) if pixel(out, x, 16)[3] > 200 and near(pixel(out, x, 16)[:3], ink)]
            self.assertTrue(ghost_cols)
            self.assertGreater(min(ghost_cols), 6)
            self.assertLess(max(ghost_cols), SIZE - 7)
            self.assertTrue(near(body[:3], ink))

    def test_writes_a_copy_for_each_vilna_theme(self):
        with tempfile.TemporaryDirectory() as tmp:
            icon = Path(tmp, "vendor.png")
            icon.write_bytes(encode(stand_in(), 2, 3))
            self.assertEqual(ti.main(["x", str(icon), "io.example.App", str(Path(tmp, "icons"))]), 0)
            for theme in ti.THEMES:
                out = Path(tmp, "icons", theme, "scalable", "apps", "io.example.App.png")
                width, height, _ = ti.read_png(out.read_bytes())
                self.assertEqual((width, height), (SIZE, SIZE))
            # the light and dark styles differ
            self.assertNotEqual(ti.THEMES["Vilna-Classic-Dark"], ti.THEMES["Vilna-Classic"])

    def test_an_icon_it_cannot_read_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            icon = Path(tmp, "vendor.png")
            for data in (b"not a png", encode(stand_in(), 2, 3)[:60]):
                icon.write_bytes(data)
                self.assertEqual(ti.main(["x", str(icon), "io.example.App", str(Path(tmp, "icons"))]), 0)
            self.assertFalse(Path(tmp, "icons").exists())


if __name__ == "__main__":
    unittest.main()
