#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""The banner card of the store «Крамниця» and its three labels (ADR 0037,
stage 4б; Denys, 2026-12-04: the graphics we make ourselves).

    python3 docs/design/store/make_banner.py docs/design/store

writes banner-light.svg, banner-dark.svg and labels.svg: the template the
GNOME Software patch of the banners follows. The numbers in LAYOUT are the
template; the patch takes them from here, not from the picture.

The banner is the section's cover (vilna-store-content/covers.py) with, on
its calm left third, the app's own icon as it is, its name, one sentence and
the «Встановити» button, and the carousel's dots under them. The labels
differ in shape and sign, not only in colour:

* «Рекомендує Вільна» — filled chip with the spark of the store;
* «Невільна програма» — outlined chip with closed brackets;
* «Реклама» — dashed chip with an «i», and the link «Чому я це бачу?».
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "obs/packages/vilna-store-content"))
import covers  # noqa: E402  the covers and the colour helpers

W, H = covers.W, covers.H
LAYOUT = {
    "radius": 16,          # corners of the card
    "pad": 56,             # left margin of everything on the calm third
    "label_y": 40,         # top of the label chip
    "icon": (56, 92, 96),  # x, y, size of the app's icon
    "name_y": 232,         # baseline of the name, 32 px bold
    "sentence_y": 266,     # baseline of the sentence, 17 px, at most 2 lines
    "button": (56, 300, 150, 44),
    "dots_y": 372,
}
FONT = "Cantarell, 'Noto Sans', sans-serif"

TOKENS = {
    False: {"text": "#13213A", "muted": "#3D4A63", "button": "#2D6BFF", "button_text": "#FFFFFF",
            "dot": "#13213A", "chip_fill": "#2D6BFF", "chip_text": "#FFFFFF", "line": "#3D4A63",
            "link": "#1F4FC2", "card": "#FFFFFF"},
    True: {"text": "#FFFFFF", "muted": "#D5DCEA", "button": "#9DBBFF", "button_text": "#0B1020",
           "dot": "#FFFFFF", "chip_fill": "#9DBBFF", "chip_text": "#0B1020", "line": "#D5DCEA",
           "link": "#BFD2FF", "card": "#0B1020"},
}


def chip(x: float, y: float, kind: str, dark: bool) -> tuple[str, float]:
    """A label chip at (x, y); returns the SVG and its width."""
    t = TOKENS[dark]
    text = {"pick": "Рекомендує Вільна", "nonfree": "Невільна програма", "ad": "Реклама"}[kind]
    w = 34 + 8.4 * len(text) + 16
    h = 30
    sign_x, sign_y = x + 20, y + h / 2
    if kind == "pick":
        box = f'<rect x="{x}" y="{y}" width="{w:.0f}" height="{h}" rx="15" fill="{t["chip_fill"]}"/>'
        sign = f'<path d="{covers.sparkle(sign_x, sign_y, 8)}" fill="{t["chip_text"]}"/>'
        colour = t["chip_text"]
    elif kind == "nonfree":
        box = (f'<rect x="{x + 0.75}" y="{y + 0.75}" width="{w - 1.5:.0f}" height="{h - 1.5}" rx="14.25" '
               f'fill="none" stroke="{t["line"]}" stroke-width="1.5"/>')
        sign = (f'<path d="M{sign_x - 3} {sign_y - 7} L{sign_x - 8} {sign_y} L{sign_x - 3} {sign_y + 7} '
                f'M{sign_x + 3} {sign_y - 7} L{sign_x + 8} {sign_y} L{sign_x + 3} {sign_y + 7}" fill="none" '
                f'stroke="{t["muted"]}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
                f'<rect x="{sign_x - 1.5}" y="{sign_y - 2}" width="3" height="4" rx="0.5" fill="{t["muted"]}"/>')
        colour = t["muted"]
    else:
        box = (f'<rect x="{x + 0.75}" y="{y + 0.75}" width="{w - 1.5:.0f}" height="{h - 1.5}" rx="14.25" '
               f'fill="none" stroke="{t["line"]}" stroke-width="1.5" stroke-dasharray="4 3"/>')
        sign = (f'<circle cx="{sign_x}" cy="{sign_y}" r="7.5" fill="none" stroke="{t["muted"]}" stroke-width="1.5"/>'
                f'<rect x="{sign_x - 1}" y="{sign_y - 1}" width="2" height="5.5" rx="1" fill="{t["muted"]}"/>'
                f'<circle cx="{sign_x}" cy="{sign_y - 3.8}" r="1.2" fill="{t["muted"]}"/>')
        colour = t["muted"]
    label = (f'<text x="{x + 34}" y="{y + 20}" font-family="{FONT}" font-size="14" font-weight="700" '
             f'fill="{colour}">{text}</text>')
    out = box + sign + label
    if kind == "ad":
        out += (f'<text x="{x + w + 12}" y="{y + 20}" font-family="{FONT}" font-size="14" fill="{t["link"]}" '
                f'text-decoration="underline">Чому я це бачу?</text>')
    return out, w


def placeholder_icon(x: float, y: float, s: float) -> str:
    """Where the app's own icon goes, unchanged. Our own neutral drawing:
    a rounded tile with a seed stroke, never another product's logo."""
    return (f'<rect x="{x}" y="{y}" width="{s}" height="{s}" rx="{s * 0.22}" fill="#FFFFFF"/>'
            f'<rect x="{x + 0.5}" y="{y + 0.5}" width="{s - 1}" height="{s - 1}" rx="{s * 0.22}" fill="none" stroke="#13213A" stroke-opacity=".12"/>'
            f'<path d="{covers.seed(x + s * 0.62, y + s * 0.34, 135, s * 0.5, s * 0.16, bend=s * 0.05)}" fill="#6D4AFF"/>'
            f'<path d="{covers.sparkle(x + s * 0.66, y + s * 0.32, s * 0.09)}" fill="#F5C24A"/>')


def banner(section: dict, dark: bool, label: str) -> str:
    t = TOKENS[dark]
    L = LAYOUT
    cover = covers.cover(section, dark)
    inner = cover[cover.index("<defs>"):cover.rindex("</svg>")]
    ix, iy, isz = L["icon"]
    bx, by, bw, bh = L["button"]
    chip_svg, _ = chip(L["pad"], L["label_y"], label, dark)
    dots = []
    for i in range(5):
        if i == 0:
            dots.append(f'<rect x="{L["pad"]}" y="{L["dots_y"] - 4}" width="24" height="8" rx="4" fill="{t["dot"]}"/>')
        else:
            dots.append(f'<circle cx="{L["pad"] + 24 + 4 + 16 * i - 4}" cy="{L["dots_y"]}" r="4" fill="{t["dot"]}" fill-opacity=".45"/>')
    mode = "dark" if dark else "light"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
        '\n<!-- SPDX-License-Identifier: GPL-3.0-or-later -->\n'
        f'<title>Banner of the Vilna store, {mode}: template</title>'
        f'<clipPath id="card"><rect width="{W}" height="{H}" rx="{L["radius"]}"/></clipPath>'
        f'<g clip-path="url(#card)">{inner}</g>'
        + chip_svg + placeholder_icon(ix, iy, isz)
        + f'<text x="{L["pad"]}" y="{L["name_y"]}" font-family="{FONT}" font-size="32" font-weight="700" fill="{t["text"]}">Назва програми</text>'
        + f'<text x="{L["pad"]}" y="{L["sentence_y"]}" font-family="{FONT}" font-size="17" fill="{t["text"]}">Одне речення про те, що програма робить.</text>'
        + f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="{bh / 2}" fill="{t["button"]}"/>'
        + f'<text x="{bx + bw / 2}" y="{by + 28}" text-anchor="middle" font-family="{FONT}" font-size="16" font-weight="700" fill="{t["button_text"]}">Встановити</text>'
        + "".join(dots) + "</svg>\n"
    )


def labels() -> str:
    rows = []
    for dark in (False, True):
        y0 = 0 if not dark else 140
        t = TOKENS[dark]
        rows.append(f'<rect x="0" y="{y0}" width="760" height="140" fill="{t["card"]}"/>')
        x = 32
        for kind in ("pick", "nonfree", "ad"):
            svg, w = chip(x, y0 + 55, kind, dark)
            rows.append(svg)
            x += w + 28
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="760" height="280" viewBox="0 0 760 280">'
            '\n<!-- SPDX-License-Identifier: GPL-3.0-or-later -->\n'
            '<title>Labels of the Vilna store: light and dark</title>' + "".join(rows) + "</svg>\n")


def check() -> list[str]:
    """Text of the template against what it lies on, at 4.5:1."""
    errors = []
    sections = covers.tomllib.loads((ROOT / "obs/packages/vilna-store-content/sections.toml")
                                    .read_text(encoding="utf-8"))["section"]
    for dark in (False, True):
        t = TOKENS[dark]
        pairs = [("chip_text", "chip_fill"), ("button_text", "button"), ("muted", "card"),
                 ("link", "card"), ("text", "card")]
        for a, b in pairs:
            if covers.contrast(t[a], t[b]) < covers.MIN_CONTRAST:
                errors.append(f"{'dark' if dark else 'light'}: {a} on {b}")
        for s in sections:
            p = covers.palette(s["colors"], dark)
            for stop in ("bg0", "bg1"):
                for key in ("text", "muted", "link"):
                    if covers.contrast(t[key], p[stop]) < covers.MIN_CONTRAST:
                        errors.append(f"{s['id']} {'dark' if dark else 'light'}: {key} on the cover")
    return errors


def main(argv: list[str]) -> int:
    out = Path(argv[1]) if len(argv) > 1 else Path(__file__).parent
    errors = check()
    for e in errors:
        print(f"make_banner: {e}", file=sys.stderr)
    if errors:
        return 1
    sections = {s["id"]: s for s in covers.tomllib.loads(
        (ROOT / "obs/packages/vilna-store-content/sections.toml").read_text(encoding="utf-8"))["section"]}
    (out / "banner-light.svg").write_text(banner(sections["ai"], False, "pick"), encoding="utf-8")
    (out / "banner-dark.svg").write_text(banner(sections["ai"], True, "ad"), encoding="utf-8")
    (out / "labels.svg").write_text(labels(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
