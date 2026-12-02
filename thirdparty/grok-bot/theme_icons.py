#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Grok Bot's icon for the Vilna icon themes (decision of Denys, 2.12.2026).

xAI's icon is a white ghost on a black square, which is lost on a dark dock
and heavy on a light one. Vilna keeps the vendor's ghost but drops the square:
the ghost is black in the themes for the light style (Vilna-Classic,
Vilna-Contrast) and white in those for the dark style (Vilna-Classic-Dark,
Vilna-Contrast-Dark). The Vilna extension switches the theme with the style,
so the dock shows the ghost that can be seen.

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
# theme -> colour of the ghost
THEMES = {
    "Vilna-Classic": 0,
    "Vilna-Contrast": 0,
    "Vilna-Classic-Dark": 255,
    "Vilna-Contrast-Dark": 255,
}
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


def ghost(rows: list[bytearray], ink: int) -> list[bytearray]:
    """Light pixels (the ghost) become ink, dark ones (the square, the eyes)
    see-through; the soft edges keep their softness as alpha."""
    out = []
    for row in rows:
        new = bytearray(len(row))
        for x in range(0, len(row), 4):
            r, g, b, a = row[x], row[x + 1], row[x + 2], row[x + 3]
            light = (2126 * r + 7152 * g + 722 * b) // 10000
            new[x:x + 4] = bytes((ink, ink, ink, light * a // 255))
        out.append(new)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 4:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        return 2
    icon, app_id, export = Path(argv[1]), argv[2], Path(argv[3])
    try:
        width, height, rows = read_png(icon.read_bytes())
    except (OSError, NotSupported, zlib.error, struct.error) as e:
        print(f"theme_icons: vendor icon kept as it is ({e})", file=sys.stderr)
        return 0
    for theme, ink in THEMES.items():
        # scalable/apps is a folder every Vilna theme lists (index.theme).
        out = export / theme / "scalable" / "apps" / f"{app_id}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(write_png(width, height, ghost(rows, ink)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
