#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Temporary covers of the store's sections (ADR 0037, stage 4б; Denys,
2026-12-04: «спочатку робимо те, що можемо самі»).

Each section of sections.toml gets a cover of 1200×400, light and dark: one
Petrykivka-style motif that hints at the section, drawn in the section's two
colours on the right two thirds, and a calm left third where the store lays
the app's icon, name, sentence and button. The motifs are generated from a
few brush strokes of the style (the seed stroke, the comb of seeds, the
tapered branch, the berry), so the eleven covers read as one series. The
designer's final covers replace them later (wave 4, section 4).

    python3 covers.py sections.toml OUT_DIR

writes OUT_DIR/<id>-light.svg and OUT_DIR/<id>-dark.svg. Deterministic: the
same sections give the same files.
"""

from __future__ import annotations

import math
import sys
import tomllib
from pathlib import Path

W, H = 1200, 400
CALM = W / 3          # the left third stays free of the motif
CX, CY = 840, 200     # centre of the motif

LIGHT_TEXT = "#13213A"
DARK_TEXT = "#FFFFFF"
MIN_CONTRAST = 4.5


# ---------------------------------------------------------------- colours

def rgb(c: str) -> tuple[int, int, int]:
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


def hexc(r: float, g: float, b: float) -> str:
    return "#" + "".join(f"{max(0, min(255, round(v))):02X}" for v in (r, g, b))


def mix(a: str, b: str, t: float) -> str:
    """``a`` moved ``t`` of the way to ``b``."""
    ra, rb = rgb(a), rgb(b)
    return hexc(*(x + (y - x) * t for x, y in zip(ra, rb)))


def luminance(c: str) -> float:
    def ch(v: int) -> float:
        s = v / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    r, g, b = rgb(c)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def palette(colors: list[str], dark: bool) -> dict[str, str]:
    """Background (two stops), the motif's main, second and accent colours
    and the text colour of the calm third."""
    c1, c2 = colors
    if dark:
        bg0 = mix(c1, "#0B1020", 0.82)
        bg1 = mix(c1, "#0B1020", 0.68)
        main = mix(c2, "#FFFFFF", 0.15)
        second = mix(c1, "#FFFFFF", 0.35)
        accent = "#F5C24A"
        text = DARK_TEXT
    else:
        bg0 = mix(c2, "#FFFFFF", 0.90)
        bg1 = mix(c2, "#FFFFFF", 0.74)
        main = c1
        second = mix(c2, c1, 0.25)
        accent = "#F0963A"
        text = LIGHT_TEXT
    return {"bg0": bg0, "bg1": bg1, "main": main, "second": second, "accent": accent, "text": text}


# ---------------------------------------------------------------- strokes

def f(v: float) -> str:
    return f"{v:.1f}".rstrip("0").rstrip(".")


def seed(x: float, y: float, angle: float, length: float, head: float,
         bend: float = 0.0) -> str:
    """The seed stroke (зернятко): a round head at (x, y) and a tail of
    ``length`` towards ``angle`` (degrees), bent sideways by ``bend``."""
    a = math.radians(angle)
    ux, uy = math.cos(a), math.sin(a)         # along the tail
    nx, ny = -uy, ux                           # sideways
    tx, ty = x + ux * length + nx * bend, y + uy * length + ny * bend
    # the head's two sides and a control point per side
    lx, ly = x + nx * head, y + ny * head
    rx, ry = x - nx * head, y - ny * head
    c1x, c1y = x + ux * length * 0.45 + nx * (head * 0.7 + bend * 0.5), y + uy * length * 0.45 + ny * (head * 0.7 + bend * 0.5)
    c2x, c2y = x + ux * length * 0.45 - nx * (head * 0.7 - bend * 0.5), y + uy * length * 0.45 - ny * (head * 0.7 - bend * 0.5)
    # back round the head: from the right side behind it to the left side
    return (f"M{f(lx)} {f(ly)} Q{f(c1x)} {f(c1y)} {f(tx)} {f(ty)} Q{f(c2x)} {f(c2y)} {f(rx)} {f(ry)} "
            f"A{f(head)} {f(head)} 0 0 0 {f(lx)} {f(ly)}Z")


def bezier(p0, p1, p2, p3, t):
    u = 1 - t
    return (u**3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t**3 * p3[1])


def curve_points(p0, p1, p2, p3, n: int = 48):
    pts = [bezier(p0, p1, p2, p3, i / n) for i in range(n + 1)]
    out = []
    for i, (x, y) in enumerate(pts):
        a = pts[max(i - 1, 0)]
        b = pts[min(i + 1, n)]
        ang = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        out.append((x, y, ang))
    return out


def branch(p0, p1, p2, p3, w0: float, w1: float) -> str:
    """A tapered brush line from width ``w0`` to ``w1``."""
    pts = curve_points(p0, p1, p2, p3)
    left, right = [], []
    n = len(pts) - 1
    for i, (x, y, ang) in enumerate(pts):
        w = (w0 + (w1 - w0) * i / n) / 2
        a = math.radians(ang + 90)
        left.append((x + math.cos(a) * w, y + math.sin(a) * w))
        right.append((x - math.cos(a) * w, y - math.sin(a) * w))
    path = "M" + " L".join(f"{f(x)} {f(y)}" for x, y in left)
    path += " L" + " L".join(f"{f(x)} {f(y)}" for x, y in reversed(right)) + "Z"
    return path


def comb(p0, p1, p2, p3, count: int, size: float, side: int, spread: float = 55,
         shrink: float = 0.55, start: float = 0.12) -> list[str]:
    """The comb (гребінчик): seeds along a curve on one side (``side`` ±1),
    getting smaller towards its end."""
    out = []
    for i in range(count):
        t = start + (1 - start) * i / max(count - 1, 1) * 0.92
        x, y = bezier(p0, p1, p2, p3, t)
        x2, y2 = bezier(p0, p1, p2, p3, min(t + 0.01, 1))
        ang = math.degrees(math.atan2(y2 - y, x2 - x))
        s = size * (1 - shrink * i / max(count - 1, 1))
        a = math.radians(ang + 90 * side)
        hx, hy = x + math.cos(a) * s * 2.4, y + math.sin(a) * s * 2.4
        out.append(seed(hx, hy, ang + 180 - side * spread, s * 3.2, s * 0.62, bend=-side * s * 0.6))
    return out


def flower(cx: float, cy: float, radius: float, petals: int, head: float,
           turn: float = 0.0) -> list[str]:
    """A ring of seed strokes, heads outside, tails to the centre."""
    out = []
    for i in range(petals):
        ang = turn + 360 * i / petals
        a = math.radians(ang)
        x, y = cx + math.cos(a) * radius, cy + math.sin(a) * radius
        out.append(seed(x, y, ang + 180, radius * 0.72, head, bend=head * 0.5))
    return out


def circle(cx: float, cy: float, r: float) -> str:
    return f"M{f(cx - r)} {f(cy)} A{f(r)} {f(r)} 0 1 0 {f(cx + r)} {f(cy)} A{f(r)} {f(r)} 0 1 0 {f(cx - r)} {f(cy)}Z"


def sparkle(cx: float, cy: float, r: float, waist: float = 0.14) -> str:
    w = r * waist
    return (f"M{f(cx)} {f(cy - r)} Q{f(cx + w)} {f(cy - w)} {f(cx + r)} {f(cy)} Q{f(cx + w)} {f(cy + w)} {f(cx)} {f(cy + r)} "
            f"Q{f(cx - w)} {f(cy + w)} {f(cx - r)} {f(cy)} Q{f(cx - w)} {f(cy - w)} {f(cx)} {f(cy - r)}Z")


def leaf(x: float, y: float, angle: float, length: float, width: float) -> str:
    """A pointed leaf from its stalk at (x, y)."""
    a = math.radians(angle)
    ux, uy = math.cos(a), math.sin(a)
    nx, ny = -uy, ux
    tx, ty = x + ux * length, y + uy * length
    m1 = (x + ux * length * 0.45 + nx * width, y + uy * length * 0.45 + ny * width)
    m2 = (x + ux * length * 0.45 - nx * width, y + uy * length * 0.45 - ny * width)
    return (f"M{f(x)} {f(y)} Q{f(m1[0])} {f(m1[1])} {f(tx)} {f(ty)} "
            f"Q{f(m2[0])} {f(m2[1])} {f(x)} {f(y)}Z")


def berries(points: list[tuple[float, float, float]]) -> list[str]:
    return [circle(x, y, r) for x, y, r in points]


# ---------------------------------------------------------------- motifs
# Each returns layers: list of (colour key, [path, ...]).

def motif_work():
    # A quill (перо): a long bent stroke with combs on both sides.
    p = ((640, 340), (720, 260), (860, 120), (1010, 70))
    return [("second", comb(*p, 11, 13, 1) + comb(*p, 11, 13, -1)),
            ("main", [branch(*p, 14, 2)]),
            ("accent", [seed(630, 352, 135, 26, 6)])]


def motif_ai():
    # A flower whose heart is the store's spark.
    return [("second", flower(CX, CY, 150, 12, 15, turn=15)),
            ("main", flower(CX, CY, 96, 8, 17)),
            ("accent", [sparkle(CX, CY, 58), sparkle(CX + 150, CY - 125, 20), sparkle(CX - 140, CY + 130, 14)])]


def motif_development():
    # Two curls turned to each other, like braces around a small flower.
    left = ((760, 330), (640, 300), (640, 100), (760, 70))
    right = ((920, 70), (1040, 100), (1040, 300), (920, 330))
    return [("second", comb(*left, 9, 12, 1) + comb(*right, 9, 12, 1)),
            ("main", [branch(*left, 13, 3), branch(*right, 13, 3)]),
            ("main", flower(CX, CY, 46, 8, 10)),
            ("accent", berries([(CX, CY, 12)]))]


def motif_internet():
    # Two flowers on branches that reach for each other.
    a = ((620, 360), (660, 260), (700, 200), (760, 170))
    b = ((1080, 40), (1040, 120), (990, 190), (930, 230))
    return [("second", comb(*a, 6, 11, -1) + comb(*b, 6, 11, -1)),
            ("main", [branch(*a, 12, 4), branch(*b, 12, 4)] + flower(780, 160, 55, 7, 11) + flower(910, 240, 55, 7, 11, turn=25)),
            ("accent", berries([(780, 160, 13), (910, 240, 13)]))]


def motif_creativity():
    # The great kalyna flower of two rings, with leaves.
    return [("second", [leaf(CX - 40, CY + 60, 150, 170, 48), leaf(CX + 40, CY + 60, 30, 170, 48)]
             + flower(CX, CY - 10, 140, 14, 16, turn=8)),
            ("main", flower(CX, CY - 10, 85, 9, 18)),
            ("accent", berries([(CX, CY - 10, 26)]))]


def motif_music():
    # A note drawn with the brush: a stem, a head of berries and a comb flag.
    stem = ((880, 310), (885, 230), (880, 140), (890, 60))
    flag = ((890, 60), (960, 80), (1010, 140), (990, 220))
    return [("second", comb(*flag, 8, 12, 1)),
            ("main", [branch(*stem, 16, 9), branch(*flag, 10, 3)]
             + berries([(835, 318, 42)])),
            ("accent", berries([(835, 318, 14), (775, 250, 9), (745, 300, 7)]))]


def motif_games():
    # A playful bunch of kalyna berries under two leaves.
    pts = [(CX + dx, CY + dy, r) for dx, dy, r in (
        (0, 20, 34), (-62, 52, 28), (60, 56, 29), (-28, 108, 26), (36, 116, 25),
        (-96, 6, 22), (98, 12, 22), (4, 160, 20))]
    return [("second", [leaf(CX, CY - 20, 200, 180, 50), leaf(CX, CY - 20, -20, 180, 50)]),
            ("main", berries(pts)),
            ("accent", berries([(x - r * 0.35, y - r * 0.35, r * 0.22) for x, y, r in pts]))]


def motif_learning():
    # Two leaves opening like a book, seeds along their middles, a bud between.
    return [("second", [leaf(CX - 10, CY + 140, 205, 230, 70), leaf(CX + 10, CY + 140, -25, 230, 70)]),
            ("main", comb((CX - 10, CY + 140), (CX - 80, CY + 90), (CX - 160, CY + 60), (CX - 210, CY + 40), 7, 8, -1)
             + comb((CX + 10, CY + 140), (CX + 80, CY + 90), (CX + 160, CY + 60), (CX + 210, CY + 40), 7, 8, 1)
             + [seed(CX, CY - 40, 90, 150, 22)]),
            ("accent", [sparkle(CX, CY - 70, 18)])]


def motif_privacy():
    # A closed tulip bud held by two leaves: what is inside stays inside.
    return [("second", [leaf(CX, CY + 170, 230, 220, 46), leaf(CX, CY + 170, -50, 220, 46)]),
            ("main", [seed(CX, CY - 60, 90, 170, 52, bend=0), seed(CX - 34, CY - 30, 70, 150, 34, bend=-12),
                      seed(CX + 34, CY - 30, 110, 150, 34, bend=12)]),
            ("accent", [branch((CX, CY + 175), (CX, CY + 140), (CX, CY + 120), (CX, CY + 95), 10, 6)])]


def motif_system():
    # A sunflower: many short petals around a disk of seeds, like a gear.
    seeds_ = [(CX + math.cos(math.radians(a)) * r, CY + math.sin(math.radians(a)) * r, 6)
              for r, step in ((22, 60), (44, 30)) for a in range(0, 360, step)]
    return [("second", flower(CX, CY, 160, 22, 13)),
            ("main", [circle(CX, CY, 78)]),
            ("accent", berries(seeds_ + [(CX, CY, 7)]))]


def motif_other():
    # Three small sprigs, each a different stroke of the style.
    return [("second", comb((660, 320), (690, 250), (720, 200), (760, 160), 5, 9, 1)
             + flower(1010, 150, 48, 7, 10)),
            ("main", [branch((660, 320), (690, 250), (720, 200), (760, 160), 9, 2),
                      seed(860, 250, 90, 90, 24)]),
            ("accent", berries([(1010, 150, 12)]))]


MOTIFS = {
    "work": motif_work, "ai": motif_ai, "development": motif_development,
    "internet": motif_internet, "creativity": motif_creativity, "music": motif_music,
    "games": motif_games, "learning": motif_learning, "privacy": motif_privacy,
    "system": motif_system, "other": motif_other,
}


# ---------------------------------------------------------------- the cover

def cover(section: dict, dark: bool) -> str:
    p = palette(section["colors"], dark)
    layers = MOTIFS[section["id"]]()
    body = []
    for key, paths in layers:
        body.append(f'<path fill="{p[key]}" d="{" ".join(paths)}"/>')
    title = section["title"]["en"].replace("&", "&amp;")
    mode = "dark" if dark else "light"
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">'
        '\n<!-- SPDX-License-Identifier: GPL-3.0-or-later -->\n'
        f'<title>{title} ({mode}), temporary cover of the Vilna store</title>'
        '<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">'
        f'<stop offset="0" stop-color="{p["bg0"]}"/><stop offset="1" stop-color="{p["bg1"]}"/>'
        '</linearGradient></defs>'
        f'<rect width="{W}" height="{H}" fill="url(#bg)"/>'
        + "".join(body) + "</svg>\n"
    )


def check(sections: list[dict]) -> list[str]:
    """Problems: a section without a motif, or text on the calm third that
    would read below MIN_CONTRAST:1 on either stop of the background."""
    errors = []
    for s in sections:
        if s["id"] not in MOTIFS:
            errors.append(f"{s['id']}: no motif")
        for dark in (False, True):
            p = palette(s["colors"], dark)
            for stop in ("bg0", "bg1"):
                r = contrast(p["text"], p[stop])
                if r < MIN_CONTRAST:
                    errors.append(f"{s['id']} ({'dark' if dark else 'light'}): text {r:.2f}:1 on {p[stop]}")
    return errors


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__.split("\n\n")[-2], file=sys.stderr)
        return 2
    sections = tomllib.loads(Path(argv[1]).read_text(encoding="utf-8"))["section"]
    errors = check(sections)
    if errors:
        for e in errors:
            print(f"covers: {e}", file=sys.stderr)
        return 1
    out = Path(argv[2])
    out.mkdir(parents=True, exist_ok=True)
    for s in sections:
        for dark in (False, True):
            (out / f"{s['id']}-{'dark' if dark else 'light'}.svg").write_text(cover(s, dark), encoding="utf-8")
    print(f"covers: {len(sections) * 2} covers in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
