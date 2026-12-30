# SPDX-License-Identifier: Apache-2.0
"""Make a photo of a receipt or a bill straight before Tesseract reads it.

Run as ``python -m vilna_mcp_files.straighten TMPDIR OUT`` with the picture on
stdin. It confines itself (``confine.py``) once its libraries are loaded and
before it looks at the picture. Writes ``OUT`` (PNG) only when it changed it.

Two things are corrected: a sheet seen at an angle (its four corners on a darker
table) and lines of text that run askew. A picture turned by 90 degrees stays
turned: Tesseract's own orientation detection deals with that.
"""

from __future__ import annotations

import io
import sys

import numpy as np
import numpy.linalg  # noqa: F401  loaded now: the files close before they are used
import numpy.ma  # noqa: F401
import numpy.random  # noqa: F401
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from vilna_mcp_files import confine

# Enough to find a sheet and the direction of its lines; small enough to be quick.
LOOK_PIXELS = 600
# Sharpness of the edges, 0 to 1. Invented receipts blurred enough to give wrong
# totals in most cases scored 0.15 and less; dark but readable ones 0.19 and more (G213).
BLURRED = 0.17
# The share of the picture below which even a level sheet is cut out.
SMALL_SHEET = 0.3
# The pictures extract.py hands over; no other decoder is tried.
FORMATS = ("PNG", "JPEG", "TIFF", "WEBP", "BMP")
# Larger pictures are reduced first: Tesseract gains nothing from them.
MAX_PIXELS = 3500
# Below this Tesseract reads the lines as they are.
MIN_ANGLE = 1.0
MAX_INK_POINTS = 40_000


def _otsu(gray: np.ndarray) -> int:
    hist = np.bincount(gray.ravel(), minlength=256).astype(float)
    below = np.cumsum(hist)
    above = below[-1] - below
    total = np.cumsum(hist * np.arange(256))
    with np.errstate(divide="ignore", invalid="ignore"):
        spread = below * above * (total / below - (total[-1] - total) / above) ** 2
    return int(np.nanargmax(spread))


def _largest_region(mask: np.ndarray) -> np.ndarray:
    """The largest connected region of ``mask``, found row by row."""
    parent: list[int] = []

    def root(n: int) -> int:
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    runs: list[tuple[int, int, int]] = []  # row, start, end
    above: list[int] = []
    for y, row in enumerate(mask):
        edges = np.flatnonzero(np.diff(np.concatenate(([0], row.view(np.int8), [0]))))
        here = []
        for start, end in zip(edges[::2].tolist(), edges[1::2].tolist(), strict=True):
            n = len(runs)
            runs.append((y, start, end))
            parent.append(n)
            for other in above:
                if runs[other][1] < end and start < runs[other][2]:
                    parent[root(other)] = root(n)
            here.append(n)
        above = here
    region = np.zeros_like(mask)
    if not runs:
        return region
    sizes: dict[int, int] = {}
    for n, (_, start, end) in enumerate(runs):
        sizes[root(n)] = sizes.get(root(n), 0) + end - start
    best = max(sizes, key=sizes.__getitem__)
    for n, (y, start, end) in enumerate(runs):
        if root(n) == best:
            region[y, start:end] = True
    return region


def _area(corners: np.ndarray) -> float:
    x, y = corners[:, 0], corners[:, 1]
    return abs(float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))) / 2


def find_sheet(small: Image.Image) -> np.ndarray | None:
    """The corners (top left, then clockwise) of a light sheet on a darker ground."""
    smooth = np.asarray(small.filter(ImageFilter.MedianFilter(5)))
    mask = smooth > _otsu(smooth)
    region = _largest_region(mask)
    height, width = region.shape
    share = region.sum() / region.size
    if not 0.06 <= share <= 0.9:
        return None
    ys, xs = np.nonzero(region)
    total, diff = xs + ys, xs - ys
    picks = [np.argmin(total), np.argmax(diff), np.argmax(total), np.argmin(diff)]
    corners = np.array([(xs[i], ys[i]) for i in picks], dtype=float)
    # A sheet fills its four corners; a lamp, a window or a face does not. The
    # printed letters are holes in it.
    quad = _area(corners)
    if quad <= 0 or not 0.75 <= region.sum() / quad <= 1.08:
        return None
    inside, outside = smooth[region], smooth[~mask]
    if not outside.size or float(inside.mean()) - float(outside.mean()) < 40:
        return None
    # A level sheet that fills the picture needs nothing; a small one is cut out of
    # its wide dark surround, which Tesseract reads figures wrong next to.
    if (_level(corners) and quad > SMALL_SHEET * region.size) or _print_outside(smooth, corners):
        return None
    # Just inside the edge: a sliver of the table reads as a ruled frame.
    return corners + 0.012 * (corners.mean(axis=0) - corners)


def _level(corners: np.ndarray) -> bool:
    """Already seen straight on: every side is within a degree of the picture's."""
    sides = np.roll(corners, -1, axis=0) - corners
    across = [np.minimum(np.abs(dx), np.abs(dy)) for dx, dy in sides]
    long = np.linalg.norm(sides, axis=1)
    return bool(np.all(np.array(across) <= 0.017 * long + 1.0))


def _print_outside(smooth: np.ndarray, corners: np.ndarray) -> bool:
    """Is there writing beyond the corners? A shadow can cut a sheet in two, and
    cropping to the lit part would lose the amounts on the other."""
    image = Image.fromarray(smooth)
    ink = _ink(image, 25.0)
    mask = Image.new("1", image.size, 0)
    centre = corners.mean(axis=0)
    # Larger than the sheet by more than the blur's reach, so its own edge does not count.
    away = corners - centre
    grown = corners + 16.0 * away / np.linalg.norm(away, axis=1, keepdims=True)
    ImageDraw.Draw(mask).polygon([(float(x), float(y)) for x, y in grown], fill=1)
    beyond = ink & ~np.asarray(mask)
    return int(beyond.sum()) > 0.03 * int(ink.sum())


def _ink(image: Image.Image, least: float) -> np.ndarray:
    """Pixels that stand out from what is around them: letters, on any ground."""
    gray = np.asarray(image, dtype=float)
    around = np.asarray(image.filter(ImageFilter.BoxBlur(8)), dtype=float)
    ink = np.abs(gray - around) > max(least, 0.6 * float(np.std(gray - around)))
    # The edge of the picture is not text.
    ink[:4] = ink[-4:] = ink[:, :4] = ink[:, -4:] = False
    return ink


def _coefficients(target: np.ndarray, source: np.ndarray) -> np.ndarray:
    """Pillow's eight numbers: where each point of the result comes from."""
    rows, values = [], []
    for (x, y), (u, v) in zip(target, source, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        values += [u, v]
    return np.linalg.solve(np.array(rows, float), np.array(values, float))


def flatten(image: Image.Image, corners: np.ndarray) -> Image.Image:
    """The sheet between ``corners`` seen from straight above."""
    edges = [float(np.linalg.norm(corners[(i + 1) % 4] - corners[i])) for i in range(4)]
    width = int(round(max(edges[0], edges[2])))
    height = int(round(max(edges[1], edges[3])))
    if min(width, height) < 50 or max(width, height) > 2 * MAX_PIXELS:
        return image
    target = np.array([(0, 0), (width, 0), (width, height), (0, height)], float)
    numbers = _coefficients(target, corners)
    flat = image.transform(
        (width, height),
        Image.Transform.PERSPECTIVE,
        tuple(numbers),
        Image.Resampling.BICUBIC,
    )
    flat = even_light(flat)
    # A margin of paper: Tesseract reads words that touch the edge badly.
    paper = int(np.percentile(np.asarray(flat), 80))
    return ImageOps.expand(flat, border=max(10, width // 40), fill=paper)


def even_light(image: Image.Image) -> Image.Image:
    """The same picture with its paper one shade of white: a shadow across a sheet
    hides figures from Tesseract once the sheet fills the picture."""
    small = image.copy()
    small.thumbnail((200, 200))
    ground = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.GaussianBlur(6))
    ground = np.asarray(ground.resize(image.size, Image.Resampling.BILINEAR), dtype=np.float32)
    even = np.asarray(image, dtype=np.float32) * (240.0 / np.maximum(ground, 40.0))
    return Image.fromarray(np.clip(even, 0, 255).astype(np.uint8))


def skew(small: Image.Image) -> float:
    """By how many degrees the lines run askew (clockwise positive), 0 when unsure.

    Ink is dropped onto a line at each angle: along the lines of text the rows of
    letters and the gaps between them are the sharpest. Lines of a page lying on
    its side count too.
    """
    ys, xs = np.nonzero(_ink(small, 12.0))
    if len(ys) < 200:
        return 0.0
    step = max(1, len(ys) // MAX_INK_POINTS)
    # Spread within the pixel: whole-number points line up by themselves at 45 degrees.
    spread = np.random.default_rng(0).random((2, len(ys[::step])))
    ys, xs = ys[::step] + spread[0], xs[::step] + spread[1]

    def sharpness(degrees: float) -> float:
        angle = np.radians(degrees)
        cos, sin = np.cos(angle), np.sin(angle)
        best = 0.0
        for across in (ys * cos - xs * sin, xs * cos + ys * sin):
            counts = np.bincount((across - across.min()).astype(int))
            best = max(best, float(np.sum(np.diff(counts.astype(float)) ** 2)))
        return best

    coarse = max(np.arange(-45.0, 45.0, 1.0), key=sharpness)
    fine = max(np.arange(coarse - 1.0, coarse + 1.01, 0.2), key=sharpness)
    if abs(fine) < MIN_ANGLE or sharpness(fine) < 1.15 * sharpness(0.0):
        return 0.0
    return float(fine)


def sharpness(image: Image.Image) -> float | None:
    """How steep the steepest edges are next to the picture's contrast."""
    small = image.copy()
    small.thumbnail((1500, 1500))
    gray = np.asarray(small.filter(ImageFilter.MedianFilter(3)), dtype=float)
    step = np.maximum(np.abs(np.diff(gray, axis=1))[:-1], np.abs(np.diff(gray, axis=0))[:, :-1])
    low, high = np.percentile(gray, [2, 90])
    edges = step[step > 0.08 * (high - low)]
    if edges.size < 50:
        return None
    return float(np.percentile(edges, 90) / (high - low))


def _small(image: Image.Image) -> tuple[Image.Image, float]:
    small = image.copy()
    small.thumbnail((LOOK_PIXELS, LOOK_PIXELS))
    return small, image.width / small.width


def _gray(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
        # What shows through is white to Tesseract, not black.
        image = image.convert("RGBA")
        image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
    image = image.convert("L")
    image.thumbnail((MAX_PIXELS, MAX_PIXELS))
    return image


def straighten(image: Image.Image) -> Image.Image | None:
    """The straightened picture, or ``None`` when nothing needed to change."""
    image = _gray(image)
    small, scale = _small(image)
    changed = False
    corners = find_sheet(small)
    if corners is not None:
        flat = flatten(image, corners * scale)
        if flat is not image:
            image, changed = flat, True
            small, _ = _small(image)
    angle = skew(small)
    if angle:
        paper = int(np.percentile(np.asarray(small), 80))
        image = image.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=paper)
        changed = True
    return image if changed else None


def main(argv: list[str]) -> None:
    tmp, out = argv
    Image.init()  # every decoder is loaded while the files can still be read
    confine.limit(tmp)
    with Image.open(io.BytesIO(sys.stdin.buffer.read()), formats=FORMATS) as picture:
        # Tesseract reads every page of a many-page TIFF; one picture would lose them.
        # Nor are 16-bit and other deep pictures turned into 8 bits here: they clip.
        if getattr(picture, "n_frames", 1) > 1 or picture.mode.startswith(("I", "F")):
            return
        result = straighten(picture)
        steep = sharpness(result if result is not None else _gray(picture))
    if steep is not None and steep < BLURRED:
        print("blurred")
    if result is not None:
        result.save(out, "PNG", compress_level=1)


if __name__ == "__main__":
    main(sys.argv[1:])
