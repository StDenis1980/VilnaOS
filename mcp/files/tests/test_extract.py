# SPDX-License-Identifier: Apache-2.0
"""files.read on documents, photos and scans (issue #780)."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from vilna_mcp_files import confine, extract
from vilna_mcp_files.files import Files, FilesError

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _docx(body: str, *, head: str = "") -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr(
            "word/document.xml",
            f'{head}<w:document xmlns:w="{_W}"><w:body>{body}</w:body></w:document>',
        )
    return out.getvalue()


def _p(text: str) -> str:
    return f"<w:p><w:r><w:t>{text}</w:t></w:r></w:p>"


@pytest.fixture
def files(tmp_path: Path) -> Files:
    root = tmp_path / "docs"
    root.mkdir()
    return Files([root], tmp_path / "backups")


def _read(files: Files, name: str, data: bytes) -> dict:
    path = files.roots[0] / name
    path.write_bytes(data)
    return files.read(str(path))


def test_docx_table_row_keeps_the_amount_with_its_label(files: Files) -> None:
    rows = "".join(
        f"<w:tr><w:tc>{_p(what)}</w:tc><w:tc>{_p(sum_)}</w:tc></w:tr>"
        for what, sum_ in (("Вода", "120,50"), ("Газ", "300"))
    )
    got = _read(files, "bill.docx", _docx(_p("Рахунок") + f"<w:tbl>{rows}</w:tbl>"))
    assert got["text"].splitlines() == ["Рахунок", "Вода | 120,50", "Газ | 300"]


def test_long_document_is_cut_and_says_so(files: Files) -> None:
    got = _read(files, "long.docx", _docx(_p("слово " * 3000)))
    assert got["truncated"] and len(got["text"]) <= extract.MAX_TEXT_CHARS


@pytest.mark.parametrize(
    "name, data",
    [
        ("a.docx", b"PK\x03\x04 not a zip"),
        ("b.docx", _docx(_p("x"), head='<!DOCTYPE w [<!ENTITY a "aaaa">]>')),
        ("c.docx", _docx("<w:p>" * 100_000 + "</w:p>" * 100_000)),
        ("d.pdf", b"%PDF-1.7\n garbage"),
        ("e.png", b"\x89PNG\r\n\x1a\n garbage"),
        ("f.jpg", b"\xff\xd8\xff" + b"\x00" * 100),
        ("g.heic", b"\x00\x00\x00\x18ftypheic" + b"\x00" * 100),
    ],
)
def test_damaged_and_hostile_documents_are_refused(files: Files, name: str, data: bytes) -> None:
    with pytest.raises(FilesError):
        _read(files, name, data)


def test_missing_ocr_is_named_not_passed_off_as_empty(files: Files, monkeypatch) -> None:
    monkeypatch.setattr(extract.shutil, "which", lambda *a, **k: None)
    with pytest.raises(FilesError, match="tesseract-ocr"):
        _read(files, "photo.jpg", b"\xff\xd8\xff" + b"\x00" * 10)


def test_recognition_language_follows_the_script_on_the_page() -> None:
    have = {"eng", "ukr", "osd", "script/Latin"}
    # A Spanish bill with a Ukrainian interface is still read as Latin.
    assert extract.languages(have, "Latin", "uk_UA.UTF-8") == "script/Latin"
    assert extract.languages(have, "Cyrillic", "es_ES.UTF-8") == "ukr+eng"
    assert extract.languages(have, None, "uk_UA.UTF-8") == "ukr+eng"
    assert extract.languages({"eng", "spa"}, "Latin", "es_ES.UTF-8") == "spa+eng"


def test_a_document_tool_cannot_read_the_persons_files(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("private")
    jail = tmp_path / "jail"
    jail.mkdir()
    probe = (
        "import sys; from vilna_mcp_files import confine\n"
        "if not confine.restrict(sys.argv[1]): sys.exit(77)\n"
        "try: open(sys.argv[2]).read()\n"
        "except PermissionError: sys.exit(0)\n"
        "sys.exit(1)"
    )
    env = {**os.environ, "PYTHONPATH": str(Path(confine.__file__).parents[1])}
    done = subprocess.run(
        [sys.executable, "-c", probe, str(jail), str(secret)], env=env, check=False
    )
    if done.returncode == 77:
        pytest.skip("this kernel has no Landlock")
    assert done.returncode == 0


_TOOLS = all(shutil.which(t, path="/usr/bin:/bin") for t in ("pdftotext", "pdftoppm", "tesseract"))


def _pdf(text: str) -> bytes:
    """A one-page PDF with ``text`` in Helvetica."""
    stream = f"BT /F1 24 Tf 72 700 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (n, body)
    table = b"".join(b"%010d 00000 n \n" % at for at in offsets)
    return (
        out
        + b"xref\n0 6\n0000000000 65535 f \n%strailer\n<< /Size 6 /Root 1 0 R >>\n" % (table)
        + b"startxref\n%d\n%%%%EOF\n" % len(out)
    )


@pytest.mark.skipif(not _TOOLS, reason="needs poppler and tesseract")
def test_text_pdf_and_a_picture_of_it(files: Files, tmp_path: Path) -> None:
    pdf = _pdf("Electricity bill, total to pay: 51.00 EUR")
    got = _read(files, "bill.pdf", pdf)
    assert "51.00" in got["text"] and "note" not in got
    subprocess.run(
        ["/usr/bin/pdftoppm", "-png", "-r", "150", "-singlefile", "-", str(tmp_path / "p")],
        input=pdf,
        check=True,
    )
    got = _read(files, "scan.png", (tmp_path / "p.png").read_bytes())
    assert "51.00" in got["text"] and got["note"] == extract.OCR_NOTE


def _tsv(words: list[tuple[int, int, int, int, int, str]]) -> str:
    """Tesseract's word table: (block, left, top, width, height, text)."""
    rows = ["level\tpage\tblock\tpar\tline\tword\tleft\ttop\twidth\theight\tconf\ttext"]
    rows += [f"5\t1\t{b}\t1\t1\t1\t{x}\t{y}\t{w}\t{h}\t90\t{t}" for b, x, y, w, h, t in words]
    return "\n".join(rows)


def test_a_turned_and_tilted_page_is_put_back_into_lines() -> None:
    # A page lying on its side: words run upwards, the next line is to the right,
    # and a tilt moves x along the line. The first line is cut between two blocks,
    # inside a word.
    words = [
        (1, 200, 900, 20, 100, "Total"),
        (1, 196, 850, 20, 40, "a"),
        (1, 192, 760, 20, 80, "paga"),
        (2, 190, 746, 20, 14, "r:"),
        (2, 184, 600, 20, 60, "30,00"),
        (3, 260, 900, 20, 100, "Fecha"),
        (3, 256, 830, 20, 60, "limite"),
    ]
    assert extract.lines_of_words(_tsv(words)).splitlines() == [
        "Total a pagar:  30,00",
        "Fecha limite",
    ]


def test_a_slow_late_page_keeps_the_pages_already_read(monkeypatch) -> None:
    read: list[int] = []

    class Ocr:
        def __init__(self, tmp: str, deadline: float) -> None:
            pass

        def read(self, image: bytes) -> str:
            if read:
                raise extract.SlowPage("too long")
            read.append(1)
            return "The first page, long enough to count as text."

    def run(command: list[str], tmp: str, deadline: float, stdin: bytes = b"") -> str:
        if command[0] == "pdftoppm":
            Path(tmp, "page.png").write_bytes(b"png")
            return ""
        return "\f\f\f"  # three pages without text of their own

    monkeypatch.setattr(extract, "_Ocr", Ocr)
    monkeypatch.setattr(extract, "_run", run)
    monkeypatch.setattr(extract, "_program", lambda name, package: name)
    got = extract.extract(b"%PDF-1.7", "pdf")
    assert got["text"].startswith("The first page") and got["unread_pages"] == 2
    assert "2 scanned pages were not read" in got["note"]
