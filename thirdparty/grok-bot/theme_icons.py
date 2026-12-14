#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grok Bot's icon for the Vilna icon themes (decision of Denys, 2.12.2026).

xAI's icon is a white ghost on a black square that fills the whole canvas, so in
the dock it looks far bigger than its neighbours. Vilna keeps the vendor's
picture (the ghost, cropped by its square) unchanged, only scaled and
recoloured, and sets it on a rounded tile with the margin and corner radius of
the other app icons (Denys, 14.12.2026;
before that, 2.12.2026, the square was dropped). The tile is black with a white
ghost in Vilna-Classic and Vilna-Contrast, near-black with a thin rim in
Vilna-Classic-Dark, white with a black ghost in Vilna-Contrast-Dark. The Vilna
extension switches the theme with the style.

The logo is xAI's and is not in Vilna's repository or packages. This runs on
the person's computer, inside the sandbox, when Flatpak installs or updates
Grok Bot (apply_extra, after it has taken the icon from xAI's .deb), and
writes the two recoloured copies under /app/extra/export/share/icons, which
Flatpak exports. Plain Python (zlib only), because the runtime has no image
tools. Any problem leaves the vendor's icon as it is and exits 0.

    python3 theme_icons.py ICON.png APP_ID EXPORT_ICONS_DIR
"""
import struct
import sys
import zlib
from pathlib import Path

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
# theme -> (tile, ghost, rim); rim is a thin edge so a dark tile shows on a dark dock
THEMES = {
    "Vilna-Classic": ((0, 0, 0), (255, 255, 255), None),
    "Vilna-Contrast": ((0, 0, 0), (255, 255, 255), None),
    "Vilna-Classic-Dark": ((23, 23, 26), (255, 255, 255), (72, 72, 78)),
    "Vilna-Contrast-Dark": ((255, 255, 255), (0, 0, 0), None),
}
# Tile geometry as in the other app icons of the dock (fractions of the canvas).
TILE_MARGIN = 0.06   # empty edge around the tile
TILE_RADIUS = 0.22   # corner radius, as a fraction of the tile side
ART_SIZE = 1.0       # the vendor picture (a ghost cropped by its square) as a fraction of the tile side
FLOOR = 24           # luminance below this is the vendor's square
RIM_WIDTH = 0.012    # rim thickness, as a fraction of the canvas
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
MAX_SIDE = 2048  # vendor icons are 512 px or less; refuse anything absurd


class NotSupported(Exception):
    pass


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(data: bytes) -> tuple[int, int, list[bytearray]]:
    """Width, height and RGBA rows of an 8-bit, non-interlaced PNG."""
    if not data.startswith(PNG_MAGIC):
        raise NotSupported("not a PNG")
    pos, idat, palette, trns = 8, bytearray(), None, None
    width = height = colour = None
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
            if depth != 8 or colour not in CHANNELS or interlace:
                raise NotSupported(f"depth {depth}, colour type {colour}, interlace {interlace}")
            if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE):
                raise NotSupported(f"size {width}x{height}")
        elif kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
    if width is None:
        raise NotSupported("no IHDR")
    n = CHANNELS[colour]
    stride = width * n
    raw = zlib.decompress(bytes(idat))
    if len(raw) < height * (stride + 1):
        raise NotSupported("truncated image data")
    rows, prev = [], bytearray(stride)
    for y in range(height):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - n] if i >= n else 0
            b = prev[i]
            c = prev[i - n] if i >= n else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + ((a + b) >> 1)) & 255
            elif f == 4:
                line[i] = (line[i] + _paeth(a, b, c)) & 255
            elif f != 0:
                raise NotSupported(f"filter {f}")
        prev = line
        rgba = bytearray(width * 4)
        for x in range(width):
            if colour == 6:
                rgba[x * 4:x * 4 + 4] = line[x * 4:x * 4 + 4]
            elif colour == 2:
                rgba[x * 4:x * 4 + 3] = line[x * 3:x * 3 + 3]
                rgba[x * 4 + 3] = 255
            elif colour == 4:
                g = line[x * 2]
                rgba[x * 4:x * 4 + 4] = bytes((g, g, g, line[x * 2 + 1]))
            elif colour == 0:
                g = line[x]
                rgba[x * 4:x * 4 + 4] = bytes((g, g, g, 255))
            else:  # palette
                k = line[x]
                if palette is None or 3 * k + 3 > len(palette):
                    raise NotSupported("bad palette")
                rgba[x * 4:x * 4 + 3] = palette[3 * k:3 * k + 3]
                rgba[x * 4 + 3] = trns[k] if trns and k < len(trns) else 255
        rows.append(rgba)
    return width, height, rows


def write_png(width: int, height: int, rows: list[bytearray]) -> bytes:
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    raw = b"".join(b"\x00" + bytes(r) for r in rows)
    return (PNG_MAGIC + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def ghost_mask(rows: list[bytearray]) -> tuple[list[list[int]], int, int, int, int]:
    """Light pixels (the ghost) as 0..255 coverage, dark ones (the square, the
    eyes) as 0, and the box around the ghost: left, top, right, bottom."""
    mask, box = [], [10 ** 9, 10 ** 9, -1, -1]
    for y, row in enumerate(rows):
        line = []
        for x in range(0, len(row), 4):
            r, g, b, a = row[x], row[x + 1], row[x + 2], row[x + 3]
            light = (2126 * r + 7152 * g + 722 * b) // 10000 * a // 255
            light = max(0, light - FLOOR) * 255 // (255 - FLOOR)  # a not quite black square is not ghost
            line.append(light)
            if light > 40:
                box = [min(box[0], x // 4), min(box[1], y), max(box[2], x // 4), max(box[3], y)]
        mask.append(line)
    # The vendor's picture ends in rounded bottom corners; on the tile they
    # would be a dark rim under the ghost. Below a column's lowest ghost pixel
    # the ghost continues to the edge (the eyes are above it).
    for x in range(len(mask[0]) if mask else 0):
        low = max((y for y in range(len(mask)) if mask[y][x] > 128), default=None)
        if low is not None:
            for y in range(low + 1, len(mask)):
                mask[y][x] = 255
    return (mask, *box)


def _lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def tile(width: int, height: int, rows: list[bytearray], colours) -> list[bytearray]:
    """The vendor picture, scaled down onto a rounded tile with an even margin;
    the tile clips it and the soft edges stay soft."""
    mask, bx0, by0, bx1, by1 = ghost_mask(rows)
    if bx1 < bx0 or by1 < by0:
        raise NotSupported("no ghost in the icon")
    # The vendor's ghost is cropped by its canvas, so the whole picture goes on
    # the tile, not a box around the ghost.
    x0, y0, x1, y1 = 0, 0, width - 1, height - 1
    tile_c, ink, rim = colours
    side = min(width, height)
    t = side * (1 - 2 * TILE_MARGIN)           # tile side
    radius = t * TILE_RADIUS
    cx, cy = width / 2, height / 2
    gw, gh = x1 - x0 + 1, y1 - y0 + 1
    scale = t * ART_SIZE / max(gw, gh)        # output px per source px
    rim_w = side * RIM_WIDTH
    out = []
    for y in range(height):
        new = bytearray(width * 4)
        for x in range(width):
            # signed distance to the rounded tile: < 0 inside
            qx = abs(x + 0.5 - cx) - (t / 2 - radius)
            qy = abs(y + 0.5 - cy) - (t / 2 - radius)
            d = (max(qx, 0) ** 2 + max(qy, 0) ** 2) ** 0.5 + min(max(qx, qy), 0) - radius
            cover = min(1.0, max(0.0, 0.5 - d))
            if cover == 0:
                continue
            colour = tile_c
            if rim and d > -rim_w:
                colour = _lerp(tile_c, rim, min(1.0, (d + rim_w) / 1.0))
            sx = x0 + gw / 2 + (x + 0.5 - cx) / scale - 0.5
            sy = y0 + gh / 2 + (y + 0.5 - cy) / scale - 0.5
            # bilinear sample, averaged over the shrink so edges stay clean
            span = max(1.0, 1 / scale)
            acc = n = 0
            steps = 2 if span > 1 else 1
            for j in range(steps):
                for i in range(steps):
                    fx = sx + ((i + 0.5) / steps - 0.5) * span
                    fy = sy + ((j + 0.5) / steps - 0.5) * span
                    ix, iy = int(fx // 1), int(fy // 1)
                    ux, uy = fx - ix, fy - iy
                    v = 0.0
                    for dy, wy in ((0, 1 - uy), (1, uy)):
                        for dx, wx in ((0, 1 - ux), (1, ux)):
                            px = min(max(ix + dx, x0), x1)
                            py = min(max(iy + dy, y0), y1)
                            v += mask[py][px] * wx * wy
                    acc += v
                    n += 1
            colour = _lerp(colour, ink, min(1.0, acc / n / 255))
            new[x * 4:x * 4 + 4] = bytes((*colour, round(cover * 255)))
        out.append(new)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    icon, app_id, export = Path(argv[1]), argv[2], Path(argv[3])
    try:
        width, height, rows = read_png(icon.read_bytes())
        icons = {theme: write_png(width, height, tile(width, height, rows, colours))
                 for theme, colours in THEMES.items()}
    except (OSError, NotSupported, zlib.error, struct.error) as e:
        print(f"theme_icons: vendor icon kept as it is ({e})", file=sys.stderr)
        return 0
    for theme, data in icons.items():
        # scalable/apps is a folder every Vilna theme lists (index.theme).
        out = export / theme / "scalable" / "apps" / f"{app_id}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
