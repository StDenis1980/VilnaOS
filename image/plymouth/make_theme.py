#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the images of the Vilna Plymouth theme.

    make_theme.py LOGO OUT [--blavet DIR] [--frames DIR] [--svg-only]

LOGO is the Vilna logo for dark backgrounds (docs/design/logo/
Vilna_logo_dark-bg.svg): one cream path for the brush circle and three
paths for the swallow. OUT gets the PNG files that vilna.script loads,
drawn by rsvg-convert from SVG made here (--svg-only keeps the SVG and
skips rsvg-convert). Only the three dots under the logo are drawn here.

The rest is Dmytro Sizmin's wave 4 (CC-BY-SA-4.0, LICENSING.md) and is
copied, not drawn. It can be swapped without touching the script:

- the Blavet layer (--blavet DIR): the background with the glow and the
  Petrykivka stems (back.png, 1920x1080), the two corner overlays with
  cornflowers (corner-bl.png, corner-tr.png, twice the size, cropped to
  their pixels; where they go is CORNER_* in vilna.script), the release
  sign with its name (label.png), the password field and its error
  state, a bullet and a caret (field.png, field-error.png, bullet.png,
  caret.png, all twice the size). The next release replaces these files
  and nothing else (release/README.md);
- designer frames (--frames DIR): PNG files numbered in their names
  (vilna-logo-01.png ... vilna-logo-60.png), copied in order as
  logo-0.png, logo-1.png ... When vilna.script finds logo-0.png it plays
  these frames for the logo instead of drawing the circle and the swallow.

Both default to what the package tarball carries next to this file
(blavet/, frames/) and, in a checkout, to docs/design/plymouth/.
--no-frames keeps the circle and the swallow drawn here.

Only the Python standard library is needed, so the RPM builds it with
python3 and rsvg-convert.
"""

from __future__ import annotations

import argparse
import math
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Palette (docs/design/brief.md, section 2)
GOLD = "#F5C24A"
CREAM = "#F2E8D5"

CIRCLE_FRAMES = 30  # the brush closes into a circle
LOGO_HEIGHT = 480  # px; vilna.script scales down (and up on very large screens)
CIRCLE_COLOR = CREAM.upper()


def logo_paths(svg: str) -> tuple[str, str, list[tuple[str, str]]]:
    """The viewBox, the circle path and the swallow paths (fill, d) of the logo."""
    view = re.search(r'viewBox="([^"]+)"', svg)
    if not view:
        raise SystemExit("logo: no viewBox")
    paths = re.findall(r'<path\s+fill="(#[0-9A-Fa-f]{6})"[^>]*?\sd="([^"]+)"', svg)
    circle = [d for fill, d in paths if fill.upper() == CIRCLE_COLOR]
    bird = [(fill, d) for fill, d in paths if fill.upper() != CIRCLE_COLOR]
    if len(circle) != 1 or not bird:
        raise SystemExit(
            f"logo: expected one {CIRCLE_COLOR} circle path and the swallow"
        )
    return view.group(1), circle[0], bird


def bbox(d: str) -> tuple[float, float, float, float]:
    """Bounding box of the points of an absolute path (good enough for a centre)."""
    pts = [
        (float(x), float(y))
        for x, y in re.findall(r"(-?\d+(?:\.\d+)?)[ ,](-?\d+(?:\.\d+)?)", d)
    ]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def ease_in_out(u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    return u * u * (3 - 2 * u)


def wedge(cx: float, cy: float, r: float, start: float, sweep: float) -> str:
    """A pie wedge from angle start (degrees, screen coordinates) turning
    anticlockwise on screen by sweep degrees, as the brush moves."""
    if sweep <= 0:
        return ""
    if sweep >= 360:
        return f"M{cx - r},{cy - r}h{2 * r}v{2 * r}h{-2 * r}Z"
    steps = max(2, int(sweep / 4) + 1)
    pts = [(cx, cy)]
    for i in range(steps + 1):
        a = math.radians(start - sweep * i / steps)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return "M" + "L".join(f"{x:.1f},{y:.1f}" for x, y in pts) + "Z"


def svg_doc(view: str, width: int, height: int, body: str) -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view}" '
        f'width="{width}" height="{height}">{body}</svg>\n'
    )


# The brush starts at the thin tail at the top right of the circle and
# runs anticlockwise (on screen) round the left and the bottom.
BRUSH_START = -72.0
BRUSH_SWEEP = 372.0


def circle_frames(view: str, circle: str) -> list[str]:
    vx, vy, vw, vh = (float(v) for v in view.split())
    x0, y0, x1, y1 = bbox(circle)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    r = max(vw, vh) * 1.5
    width = round(LOGO_HEIGHT * vw / vh)
    frames = []
    for i in range(CIRCLE_FRAMES):
        p = ease_in_out(i / (CIRCLE_FRAMES - 1))
        sweep = BRUSH_SWEEP * p
        # The head of the brush is soft: two thin wedges ahead of it,
        # fainter, as paint thinning at the end of a stroke.
        head = 16 * (1 - p)
        mask = "".join(
            f'<path d="{wedge(cx, cy, r, BRUSH_START, sweep + head * k / 6)}" '
            f'fill="#fff" fill-opacity="{0.16 if k else 1}"/>'
            for k in range(6, -1, -1)
            if sweep + head * k / 6 > 0
        )
        body = (
            f'<mask id="m" maskUnits="userSpaceOnUse" x="{vx}" y="{vy}" width="{vw}" height="{vh}">'
            f"{mask}</mask>"
            f'<path fill="{CREAM}" fill-rule="evenodd" mask="url(#m)" d="{circle}"/>'
        )
        frames.append(svg_doc(view, width, LOGO_HEIGHT, body))
    return frames


def swallow(view: str, bird: list[tuple[str, str]]) -> str:
    _, _, vw, vh = (float(v) for v in view.split())
    width = round(LOGO_HEIGHT * vw / vh)
    body = "".join(
        f'<path fill="{fill}" fill-rule="evenodd" d="{d}"/>' for fill, d in bird
    )
    return svg_doc(view, width, LOGO_HEIGHT, body)


def dot() -> str:
    """A gold node with a ring, as in the network of the Vilna artwork."""
    return svg_doc(
        "0 0 48 48",
        48,
        48,
        f'<circle cx="24" cy="24" r="17" fill="none" stroke="{GOLD}" stroke-opacity="0.55" stroke-width="3"/>'
        f'<circle cx="24" cy="24" r="9" fill="{GOLD}"/>',
    )


def write(out: Path, name: str, svg: str, svg_only: bool) -> None:
    src = out / f"{name}.svg"
    src.write_text(svg, encoding="utf-8")
    if svg_only:
        return
    subprocess.run(
        ["rsvg-convert", "-o", str(out / f"{name}.png"), str(src)], check=True
    )
    src.unlink()


# The texts of the disk prompt, one picture each (prompt-<code>-<kind>.png).
# The font plugin of Plymouth in the initrd shows non-ASCII letters as
# boxes, so the script shows these pictures and not text. Kinds: pass,
# key (password or recovery key), recovery (recovery key only), wrong.
PROMPTS = {
    "uk": (
        "Введіть пароль диска",
        "Введіть пароль диска або ключ відновлення",
        "Введіть ключ відновлення",
        "Пароль не підійшов. Спробуйте ще раз.",
    ),
    "en": (
        "Enter the disk password",
        "Enter the disk password or recovery key",
        "Enter the recovery key",
        "That password did not work. Try again.",
    ),
    "es": (
        "Introduce la contraseña del disco",
        "Introduce la contraseña del disco o la clave de recuperación",
        "Introduce la clave de recuperación",
        "La contraseña no es correcta. Inténtalo de nuevo.",
    ),
    "pl": (
        "Wpisz hasło dysku",
        "Wpisz hasło dysku lub klucz odzyskiwania",
        "Wpisz klucz odzyskiwania",
        "Hasło jest nieprawidłowe. Spróbuj ponownie.",
    ),
    "de": (
        "Passwort des Datenträgers eingeben",
        "Passwort des Datenträgers oder Wiederherstellungsschlüssel eingeben",
        "Wiederherstellungsschlüssel eingeben",
        "Das Passwort ist falsch. Versuche es noch einmal.",
    ),
    "fr": (
        "Saisissez le mot de passe du disque",
        "Saisissez le mot de passe du disque ou la clé de récupération",
        "Saisissez la clé de récupération",
        "Mot de passe incorrect. Réessayez.",
    ),
    "it": (
        "Inserisci la password del disco",
        "Inserisci la password del disco o la chiave di ripristino",
        "Inserisci la chiave di ripristino",
        "Password errata. Riprova.",
    ),
    "ro": (
        "Introdu parola discului",
        "Introdu parola discului sau cheia de recuperare",
        "Introdu cheia de recuperare",
        "Parola nu este corectă. Încearcă din nou.",
    ),
    "cs": (
        "Zadejte heslo disku",
        "Zadejte heslo disku nebo obnovovací klíč",
        "Zadejte obnovovací klíč",
        "Heslo není správné. Zkuste to znovu.",
    ),
    "lt": (
        "Įveskite disko slaptažodį",
        "Įveskite disko slaptažodį arba atkūrimo raktą",
        "Įveskite atkūrimo raktą",
        "Slaptažodis netinka. Bandykite dar kartą.",
    ),
    "ca": (
        "Introduïu la contrasenya del disc",
        "Introduïu la contrasenya del disc o la clau de recuperació",
        "Introduïu la clau de recuperació",
        "La contrasenya no és correcta. Torneu-ho a provar.",
    ),
    "gl": (
        "Introduce o contrasinal do disco",
        "Introduce o contrasinal do disco ou a chave de recuperación",
        "Introduce a chave de recuperación",
        "O contrasinal non é correcto. Téntao de novo.",
    ),
    "eu": (
        "Idatzi diskoaren pasahitza",
        "Idatzi diskoaren pasahitza edo berreskuratze-gakoa",
        "Idatzi berreskuratze-gakoa",
        "Pasahitza ez da zuzena. Saiatu berriro.",
    ),
    "pt": (
        "Introduza a palavra-passe do disco",
        "Introduza a palavra-passe do disco ou a chave de recuperação",
        "Introduza a chave de recuperação",
        "A palavra-passe não está correta. Tente novamente.",
    ),
}
PROMPT_KINDS = ("pass", "key", "recovery", "wrong")
PROMPT_COLOURS = {"wrong": "#FF9EA1"}  # the others are cream, as the old text
PROMPT_CREAM = "#F2E8D5"
PROMPT_SIZE = 38  # twice the 19 px of a 1080 line; the script scales it
PROMPT_W = 1800  # the text sits in the middle, so the margins are equal


def prompt_svg(text: str, colour: str) -> str:
    text = text.replace("&", "&amp;").replace("<", "&lt;")
    return svg_doc(
        f"0 0 {PROMPT_W} {PROMPT_SIZE * 2}",
        PROMPT_W,
        PROMPT_SIZE * 2,
        f'<text x="{PROMPT_W // 2}" y="{round(PROMPT_SIZE * 1.4)}" '
        f'text-anchor="middle" font-family="DejaVu Sans, Sans" '
        f'font-size="{PROMPT_SIZE}" fill="{colour}">{text}</text>',
    )


HERE = Path(__file__).resolve().parent
REPO_BLAVET = HERE.parents[1] / "docs/design/plymouth/blavet"
REPO_FRAMES = HERE.parents[1] / "docs/design/plymouth/logo@2x"


def first_existing(*paths: Path) -> Path | None:
    return next((p for p in paths if p.exists()), None)


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_FRAMES = 240  # vilna.script stops looking after this many


def numbered_frames(folder: Path) -> list[Path]:
    """PNG files of FOLDER in the order of the number in their names."""

    def number(path: Path) -> int:
        found = re.findall(r"\d+", path.stem)
        if not found:
            raise SystemExit(f"frames: no number in {path.name}")
        return int(found[-1])

    frames = sorted(folder.glob("*.png"), key=number)
    if not frames:
        raise SystemExit(f"frames: no PNG files in {folder}")
    if len(frames) > MAX_FRAMES:
        raise SystemExit(f"frames: {len(frames)} files, at most {MAX_FRAMES}")
    numbers = [number(f) for f in frames]
    if len(set(numbers)) != len(numbers):
        raise SystemExit("frames: two files have the same number")
    for f in frames:
        with f.open("rb") as fh:
            if fh.read(8) != PNG_SIGNATURE:
                raise SystemExit(f"frames: {f.name} is not a PNG file")
    return frames


def copy_frames(folder: Path, out: Path) -> int:
    frames = numbered_frames(folder)
    for i, f in enumerate(frames):
        shutil.copyfile(f, out / f"logo-{i}.png")
    return len(frames)


# What --blavet DIR must hold, and the name each file has in the theme.
BLAVET_FILES = {
    "background-1920x1080.png": "back.png",
    "corner-bl.png": "corner-bl.png",
    "corner-tr.png": "corner-tr.png",
    "label.png": "label.png",
    "field.png": "field.png",
    "field-error.png": "field-error.png",
    "bullet.png": "bullet.png",
    "caret.png": "caret.png",
}


def copy_blavet(folder: Path, out: Path) -> None:
    for name, target in BLAVET_FILES.items():
        src = folder / name
        if not src.is_file():
            raise SystemExit(f"blavet: {src} is missing")
        with src.open("rb") as fh:
            if fh.read(8) != PNG_SIGNATURE:
                raise SystemExit(f"blavet: {name} is not a PNG file")
        shutil.copyfile(src, out / target)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("logo", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument(
        "--blavet",
        type=Path,
        default=first_existing(HERE / "blavet", REPO_BLAVET),
        help="background, corners, release label and password field (PNG)",
    )
    ap.add_argument(
        "--frames",
        type=Path,
        default=first_existing(HERE / "frames", REPO_FRAMES),
        help="numbered PNG frames of the logo animation",
    )
    ap.add_argument(
        "--no-frames", action="store_true", help="draw the circle and the swallow"
    )
    ap.add_argument("--svg-only", action="store_true")
    args = ap.parse_args(argv)
    if not args.svg_only and not shutil.which("rsvg-convert"):
        print("rsvg-convert not found", file=sys.stderr)
        return 1
    view, circle, bird = logo_paths(args.logo.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)
    designer = bool(args.frames) and not args.no_frames
    if designer:
        copy_frames(args.frames, args.out)
    else:  # the circle and the swallow drawn here
        for i, frame in enumerate(circle_frames(view, circle)):
            write(args.out, f"circle-{i}", frame, args.svg_only)
        write(args.out, "swallow", swallow(view, bird), args.svg_only)
    write(args.out, "dot", dot(), args.svg_only)
    for code, texts in PROMPTS.items():
        for kind, text in zip(PROMPT_KINDS, texts):
            colour = PROMPT_COLOURS.get(kind, PROMPT_CREAM)
            write(
                args.out,
                f"prompt-{code}-{kind}",
                prompt_svg(text, colour),
                args.svg_only,
            )
    if not args.blavet:
        print("blavet: no folder with the Blavet layer", file=sys.stderr)
        return 1
    copy_blavet(args.blavet, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
