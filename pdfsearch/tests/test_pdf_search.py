# SPDX-License-Identifier: GPL-3.0-or-later
"""The whole action on invented pages: needs tesseract and ghostscript."""

import hashlib
import os
import shutil
from pathlib import Path

import pikepdf
import pytest
from pdfminer.high_level import extract_text
from PIL import Image, ImageDraw, ImageFont

from vilna_pdf_search import cli, core

pytestmark = pytest.mark.skipif(
    not all(shutil.which(p) for p in ("tesseract", "gs"))
    and not os.environ.get("VILNA_OCR_REQUIRED"),
    reason="tesseract or ghostscript is not installed",
)


def page(path: Path, words: str, **save) -> Path:
    image = Image.new("RGB", (1240, 1754), "white")
    if words:
        ImageDraw.Draw(image).text((100, 200), words, "black", ImageFont.load_default(60))
    image.save(path, **save)
    return path


def text(path: Path) -> str:
    return extract_text(path)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture(autouse=True)
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))


def test_photos_become_one_searchable_pdf_without_their_location(tmp_path):
    exif = Image.Exif()
    exif[0x010E] = "SECRET-PLACE"
    second = page(tmp_path / "scan 10.png", "SECOND ELEPHANT")
    first = page(tmp_path / "scan 2.jpg", "FIRST GIRAFFE", exif=exif)
    before = digest(first), digest(second)

    [files] = core.documents([second, first])
    result = core.Job(files, "en").run()

    assert result.pages == 2 and result.blank == 0 and result.warning() == ""
    words = text(result.path).upper()
    assert 0 <= words.find("GIRAFFE") < words.find("ELEPHANT")
    assert (digest(first), digest(second)) == before
    with pikepdf.open(result.path) as pdf:
        streams = [o for o in pdf.objects if isinstance(o, pikepdf.Stream)]
        assert not any(b"SECRET-PLACE" in s.read_raw_bytes() for s in streams)
    assert list((tmp_path / "cache").iterdir()) == []  # the copies are gone


def test_a_phone_photo_with_a_second_frame_is_one_upright_page(tmp_path):
    exif = Image.Exif()
    exif[0x0112] = 6  # turned: the stored picture lies on its side
    upright = Image.open(page(tmp_path / "upright.png", "UPRIGHT PHOTO"))
    stored = upright.rotate(90, expand=True)
    source = tmp_path / "phone.jpg"
    stored.save(source, "MPO", save_all=True, append_images=[stored.copy()], exif=exif)
    with Image.open(source) as made:
        assert made.format == "MPO" and made.n_frames == 2

    result = core.Job([source], "en").run()

    assert result.pages == 1
    assert "UPRIGHT" in text(result.path).upper()
    with pikepdf.open(result.path) as pdf:
        box = pdf.pages[0].mediabox
        turned = pdf.pages[0].obj.get("/Rotate", 0) % 180 != 0
        assert (float(box[2]) > float(box[3])) == turned  # seen as portrait


def test_a_second_run_does_not_overwrite_the_first(tmp_path):
    source = page(tmp_path / "letter.png", "HELLO WORLD")
    first = core.Job([source], "en").run().path
    kept = digest(first)
    second = core.Job([source], "en").run().path
    assert first != second and digest(first) == kept


def test_a_page_with_no_text_is_not_called_a_success(tmp_path, capsys):
    source = page(tmp_path / "blank.png", "")
    assert cli.main(["--lang", "en", str(source)]) == 0
    assert "search will not work" in capsys.readouterr().err


def test_a_damaged_file_is_refused_and_nothing_is_written(tmp_path):
    for name in ("broken.pdf", "broken.jpg"):
        source = tmp_path / name
        source.write_bytes(b"\xff\xd8 not a document")
        with pytest.raises(core.Failed):
            core.Job([source], "en").run()
    assert sorted(p.name for p in tmp_path.glob("*.pdf")) == ["broken.pdf"]


def test_a_protected_pdf_is_refused(tmp_path):
    source = tmp_path / "locked.pdf"
    pdf = pikepdf.new()
    pdf.add_blank_page()
    pdf.save(source, encryption=pikepdf.Encryption(owner="o", user="secret"))
    with pytest.raises(core.Failed) as failed:
        core.Job([source], "en").run()
    assert failed.value.code == "encrypted"
