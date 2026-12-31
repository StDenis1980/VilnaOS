# SPDX-License-Identifier: Apache-2.0
"""Photos of receipts: straightened before OCR, refused when unreadable (G213).

Everything shown is drawn here and invented.
"""

from __future__ import annotations

import shutil

import pytest

from vilna_mcp_files import extract

np = pytest.importorskip("numpy")
Image = pytest.importorskip("PIL.Image")
ImageDraw = pytest.importorskip("PIL.ImageDraw")
ImageFilter = pytest.importorskip("PIL.ImageFilter")

from vilna_mcp_files import straighten  # noqa: E402


def _sheet() -> Image.Image:
    """A light sheet with rows of dark "words"."""
    sheet = Image.new("L", (400, 500), 235)
    draw = ImageDraw.Draw(sheet)
    for row in range(14):
        x = 30
        for word in (60, 35, 80, 45, 50):
            if x + word < 370:
                for letter in range(x, x + word, 9):
                    draw.rectangle((letter, 40 + 30 * row, letter + 5, 52 + 30 * row), fill=30)
            x += word + 14
    return sheet


def _on_table(sheet: Image.Image, angle: float, table: int = 60) -> Image.Image:
    photo = Image.new("L", (700, 800), table)
    mask = Image.new("L", sheet.size, 255).rotate(angle, expand=True, fillcolor=0)
    turned = sheet.rotate(angle, Image.Resampling.BICUBIC, expand=True, fillcolor=0)
    photo.paste(turned, (100, 100), mask)
    return photo


def test_a_tilted_sheet_is_cut_out_and_levelled() -> None:
    result = straighten.straighten(_on_table(_sheet(), 14))
    assert result is not None
    # The table is gone, and nothing is left to turn.
    assert result.width < 480 and float(np.median(np.asarray(result))) > 200
    small, _ = straighten._small(result)
    assert straighten.skew(small) == 0.0


def test_tilted_lines_without_a_sheet_are_levelled() -> None:
    tilted = _sheet().rotate(-9, Image.Resampling.BICUBIC, expand=True, fillcolor=235)
    assert straighten.skew(straighten._small(tilted)[0]) == pytest.approx(9, abs=1)


def test_a_level_page_is_left_alone() -> None:
    assert straighten.straighten(_sheet()) is None
    assert straighten.straighten(_on_table(_sheet(), 0)) is None


def test_a_sheet_is_not_cut_along_a_shadow() -> None:
    # The right half lies in shadow: cutting to the lit half would lose the amounts.
    photo = np.asarray(_on_table(_sheet(), 0), dtype=float)
    photo[:, 300:] *= 0.3
    shaded = Image.fromarray(photo.astype(np.uint8))
    assert straighten.find_sheet(straighten._small(shaded)[0]) is None


class _Reader:
    """Stands in for Tesseract: how sure it is of the straight and the plain photo."""

    def __init__(self, straight: float, plain: float) -> None:
        self.scores = {b"straight": straight, b"plain": plain}

    def straighten(self, image: bytes) -> bytes:
        return b"straight"

    def read(self, image: bytes) -> str:
        self.seen = image
        return f"total 12,00 read from the {image.decode()} photo"

    def sureness(self) -> float:
        return self.scores[self.seen]


def _extract(monkeypatch, straight: float, plain: float) -> dict:
    monkeypatch.setattr(extract, "_Ocr", lambda tmp, deadline: _Reader(straight, plain))
    return extract.extract(b"plain", "image")


def test_an_unreadable_photo_gives_no_amounts(monkeypatch) -> None:
    with pytest.raises(extract.ExtractError, match="take the photo again") as refused:
        _extract(monkeypatch, 41.0, 30.0)
    assert "12,00" not in str(refused.value)


def test_a_doubtful_photo_is_marked(monkeypatch) -> None:
    assert extract.RETAKE_NOTE in _extract(monkeypatch, 75.0, 70.0)["note"]
    assert extract.RETAKE_NOTE not in _extract(monkeypatch, 95.0, 70.0)["note"]


def test_the_photo_as_taken_wins_when_it_reads_better(monkeypatch) -> None:
    assert "plain photo" in _extract(monkeypatch, 50.0, 92.0)["text"]


def test_a_blurred_photo_is_marked_however_sure_ocr_is(monkeypatch) -> None:
    class Blurred(_Reader):
        blurred = True

    monkeypatch.setattr(extract, "_Ocr", lambda tmp, deadline: Blurred(95.0, 95.0))
    assert extract.extract(b"plain", "image")["unclear"] is True


def test_a_photo_without_a_score_is_marked(monkeypatch) -> None:
    assert _extract(monkeypatch, None, None)["unclear"] is True


def test_a_failed_second_reading_keeps_the_first(monkeypatch) -> None:
    class Failing(_Reader):
        def read(self, image: bytes) -> str:
            if image == b"plain":
                raise extract.ExtractError("cannot be opened")
            return super().read(image)

    monkeypatch.setattr(extract, "_Ocr", lambda tmp, deadline: Failing(70.0, 0.0))
    assert "straight photo" in extract.extract(b"plain", "image")["text"]


def test_blur_lowers_the_measured_sharpness() -> None:
    sheet = _sheet()
    soft = sheet.filter(ImageFilter.GaussianBlur(2.5))
    assert straighten.sharpness(soft) < straighten.BLURRED < straighten.sharpness(sheet)


_TOOLS = shutil.which("tesseract", path="/usr/bin:/bin") is not None


@pytest.mark.skipif(not _TOOLS, reason="needs tesseract")
def test_the_straightening_process_reads_stdin_and_writes_the_picture(tmp_path) -> None:
    buffer = tmp_path / "in.png"
    _on_table(_sheet(), 14).save(buffer)
    got = extract._Ocr(str(tmp_path), extract.time.monotonic() + 30).straighten(buffer.read_bytes())
    assert got is not None and got.startswith(b"\x89PNG")
