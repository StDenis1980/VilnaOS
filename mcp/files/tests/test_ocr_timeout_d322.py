# SPDX-License-Identifier: Apache-2.0
"""OCR timeouts in mcp/files/extract.py keep the pages already read (D322, issue #827).

Issue #827 (fixed in #838) made a slow late page keep the pages read before it and
report how many scanned pages were *not* read. These tests check the rest of that
promise: the answer says how many pages OCR *did* read out of how many, and at
which page it stopped; pages read by OCR are kept even when their text is short;
a timeout while Tesseract lists its languages, or while a picture is recognised,
is an ``ExtractError`` with the same count, not a bare ``TimeoutExpired``; and
nothing of the page that ran out of time (partial output) reaches the answer.

No real Tesseract is needed: most tests replace ``_Ocr`` and ``_run`` with fakes,
and the process tests run stand-in shell scripts in place of the tools. No
network, no root, invented text only.

Where ``origin/main`` does not yet meet the wanted behaviour, the test asserts the
wanted behaviour and is marked ``xfail(strict=True)`` through ``NEEDS_CHANGE``, so
the proposed change in the delivery turns it into a pass. Such tests are not weakened.
"""

from __future__ import annotations

import contextlib
import inspect
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from vilna_mcp_files import extract
from vilna_mcp_files.files import Files, FilesError

# The proposed change adds the sentence "OCR read N of M ..."; main does not have it.
CHANGED = "OCR read" in inspect.getsource(extract)
NEEDS_CHANGE = pytest.mark.xfail(
    not CHANGED,
    strict=True,
    reason="extract.py on origin/main does not say how many pages OCR read (D322 proposal)",
)

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff" + b"\x00" * 16
TIFF_LE = b"II*\x00" + b"\x00" * 16
TIFF_BE = b"MM\x00*" + b"\x00" * 16
TEXT = "Text page with plenty of letters on it"
SLOW = extract.SlowPage("recognising this picture takes too long")
POPPLER = shutil.which("pdftotext", path="/usr/bin:/bin") is not None and (
    shutil.which("pdftoppm", path="/usr/bin:/bin") is not None
)
needs_poppler = pytest.mark.skipif(not POPPLER, reason="needs pdftotext and pdftoppm")


# -- fakes ------------------------------------------------------------------------


class FakeTools:
    """Stands in for pdftotext, pdftoppm and Tesseract.

    ``pages`` is what pdftotext writes, one string per page ("" for a scanned page).
    ``ocr`` is what each OCR call returns, or an exception it raises.
    ``ppm_fail`` maps a pdftoppm call number (from 1) to the exception it raises.
    ``langs_fail`` is raised by ``tesseract --list-langs`` when the real ``_Ocr`` is used.
    """

    def __init__(
        self,
        pages: list[str],
        ocr: list[object] | None = None,
        ppm_fail: dict[int, BaseException] | None = None,
        langs_fail: BaseException | None = None,
    ) -> None:
        self.pages = pages
        self.ocr = list(ocr or [])
        self.ppm_fail = ppm_fail or {}
        self.langs_fail = langs_fail
        self.ocr_calls = 0
        self.ppm_calls = 0
        self.real_ocr = extract._Ocr

    def install(self, monkeypatch: pytest.MonkeyPatch, *, real_ocr: bool = False) -> None:
        tools = self

        class Ocr:
            def __init__(self, tmp: str, deadline: float) -> None:
                pass

            def read(self, image: bytes) -> str:
                return tools.next_ocr()

        monkeypatch.setattr(extract, "_Ocr", tools.real_ocr if real_ocr else Ocr)
        monkeypatch.setattr(extract, "_run", self.run)
        monkeypatch.setattr(extract, "_program", lambda name, package: name)

    def next_ocr(self) -> str:
        result = self.ocr[self.ocr_calls]
        self.ocr_calls += 1
        if isinstance(result, BaseException):
            raise result
        assert isinstance(result, str)
        return result

    def run(self, command: list[str], tmp: str, deadline: float, stdin: bytes = b"") -> str:
        if "--list-langs" in command:
            if self.langs_fail is not None:
                raise self.langs_fail
            return "List of available languages (2):\neng\nukr\n"
        if command[0] == "pdftoppm":
            self.ppm_calls += 1
            if self.ppm_calls in self.ppm_fail:
                raise self.ppm_fail[self.ppm_calls]
            Path(tmp, "page.png").write_bytes(PNG)
            return ""
        if command[0] == "tesseract":
            if "--psm" in command and "0" in command:
                return "Script: Latin\nScript confidence: 5.0\n"
            return self.next_ocr()
        return "\f".join(self.pages) + "\f"


def pdf(monkeypatch: pytest.MonkeyPatch, tools: FakeTools, *, real_ocr: bool = False) -> dict:
    tools.install(monkeypatch, real_ocr=real_ocr)
    return extract.extract(b"%PDF-1.7 invented", "pdf")


def error_of(call, *args, **kwargs) -> BaseException:
    with pytest.raises(BaseException) as caught:  # noqa: B017, PT011 - the type is checked below
        call(*args, **kwargs)
    return caught.value


def scanned(count: int) -> list[str]:
    return [""] * count


def page(n: int) -> str:
    return f"Recognised scanned page number {n} with enough letters"


# -- timeout on the last, a middle and the first page -------------------------------


@NEEDS_CHANGE
def test_timeout_on_the_last_scanned_page_keeps_the_others_and_counts_them(monkeypatch) -> None:
    got = pdf(monkeypatch, FakeTools(scanned(3), [page(1), page(2), SLOW]))
    assert page(1) in got["text"] and page(2) in got["text"]
    assert got["unread_pages"] == 1
    assert "OCR read 2 of 3 scanned pages; stopped at page 3 (timeout)." in got["note"]
    assert "1 scanned pages were not read" in got["note"]


@NEEDS_CHANGE
def test_timeout_on_a_middle_page_keeps_the_pages_before_it(monkeypatch) -> None:
    tools = FakeTools(scanned(5), [page(1), page(2), SLOW, page(4), page(5)])
    got = pdf(monkeypatch, tools)
    assert page(1) in got["text"] and page(2) in got["text"]
    # Pages after the slow one are not tried.
    assert page(4) not in got["text"] and tools.ocr_calls == 3
    assert got["unread_pages"] == 3
    assert "OCR read 2 of 5 scanned pages; stopped at page 3 (timeout)." in got["note"]


@NEEDS_CHANGE
def test_timeout_on_the_first_page_of_a_scan_says_zero_pages_were_read(monkeypatch) -> None:
    error = error_of(pdf, monkeypatch, FakeTools(scanned(4), [SLOW]))
    assert isinstance(error, extract.ExtractError)
    assert "takes too long" in str(error)
    assert "OCR read 0 of 4 pages" in str(error)
    assert "stopped at page 1 (timeout)" in str(error)


@NEEDS_CHANGE
def test_timeout_on_the_first_scanned_page_keeps_text_pages_and_counts(monkeypatch) -> None:
    got = pdf(monkeypatch, FakeTools([TEXT, "", "", TEXT], [SLOW]))
    assert got["text"].count(TEXT) == 2
    assert got["unread_pages"] == 2
    assert "OCR read 0 of 2 scanned pages; stopped at page 2 (timeout)." in got["note"]


def test_existing_behaviour_late_page_keeps_earlier_recognised_pages(monkeypatch) -> None:
    # Already true on origin/main since #838.
    got = pdf(monkeypatch, FakeTools(scanned(3), [page(1), SLOW]))
    assert got["text"].startswith(page(1)) and got["unread_pages"] == 2
    assert "2 scanned pages were not read" in got["note"]


# -- the overall budget runs out ---------------------------------------------------


@NEEDS_CHANGE
def test_budget_gone_before_rendering_a_later_page_keeps_earlier_pages(monkeypatch) -> None:
    # _run raises TimeoutExpired at once when no time is left: the budget is spent.
    gone = subprocess.TimeoutExpired(["pdftoppm"], extract.TIME_BUDGET)
    got = pdf(monkeypatch, FakeTools(scanned(4), [page(1), page(2)], ppm_fail={3: gone}))
    assert page(1) in got["text"] and page(2) in got["text"]
    assert got["unread_pages"] == 2
    assert "OCR read 2 of 4 scanned pages; stopped at page 3 (timeout)." in got["note"]


@NEEDS_CHANGE
def test_budget_gone_while_tesseract_lists_languages_keeps_text_pages(monkeypatch) -> None:
    gone = subprocess.TimeoutExpired(["tesseract", "--list-langs"], extract.TIME_BUDGET)
    tools = FakeTools([TEXT, "", ""], langs_fail=gone)
    got = pdf(monkeypatch, tools, real_ocr=True)
    assert TEXT in got["text"]
    assert got["unread_pages"] == 2
    assert "OCR read 0 of 2 scanned pages; stopped before page 2 (timeout)." in got["note"]


@NEEDS_CHANGE
def test_budget_gone_while_listing_languages_of_a_scan_is_an_extract_error(monkeypatch) -> None:
    gone = subprocess.TimeoutExpired(["tesseract", "--list-langs"], extract.TIME_BUDGET)
    error = error_of(pdf, monkeypatch, FakeTools(scanned(3), langs_fail=gone), real_ocr=True)
    assert isinstance(error, extract.ExtractError), type(error).__name__
    assert "OCR read 0 of 3 pages" in str(error)


@NEEDS_CHANGE
@pytest.mark.parametrize(
    "image", [PNG, JPEG, TIFF_LE, TIFF_BE], ids=["png", "jpeg", "tiff-le", "tiff-be"]
)
@pytest.mark.parametrize("failure", ["slow", "timeout"])
def test_picture_timeout_says_no_page_was_read(monkeypatch, image: bytes, failure: str) -> None:
    # A picture (PNG, JPEG, TIFF) is read as one image; extract.py has no page loop for it.
    problem: BaseException = SLOW if failure == "slow" else subprocess.TimeoutExpired("t", 1)
    tools = FakeTools([], langs_fail=problem if failure == "timeout" else None)
    tools.install(monkeypatch, real_ocr=failure == "timeout")
    if failure == "slow":

        class Ocr:
            def __init__(self, tmp: str, deadline: float) -> None:
                pass

            def read(self, data: bytes) -> str:
                raise SLOW

        monkeypatch.setattr(extract, "_Ocr", Ocr)
    error = error_of(extract.extract, image, "image")
    assert isinstance(error, extract.ExtractError), type(error).__name__
    assert "takes too long" in str(error)
    assert "OCR read 0 of 1 pages" in str(error)


# -- pages already read are kept even when short -----------------------------------


@NEEDS_CHANGE
def test_short_recognised_pages_are_not_lost_when_a_later_page_times_out(monkeypatch) -> None:
    # "Total 12 EUR" has fewer letters than MIN_PAGE_TEXT, but it was read.
    got = pdf(monkeypatch, FakeTools(scanned(3), ["Total 12 EUR", SLOW]))
    assert "Total 12 EUR" in got["text"]
    assert got["unread_pages"] == 2
    assert "OCR read 1 of 3 scanned pages; stopped at page 2 (timeout)." in got["note"]


# -- all pages read: unchanged -----------------------------------------------------


def test_all_scanned_pages_read_gives_the_same_answer_as_before(monkeypatch) -> None:
    got = pdf(monkeypatch, FakeTools(scanned(3), [page(1), page(2), page(3)]))
    assert got == {
        "format": "pdf",
        "note": extract.OCR_NOTE,
        "truncated": False,
        "text": "\n\n".join([page(1), page(2), page(3)]),
    }


def test_text_pdf_without_scans_is_unchanged(monkeypatch) -> None:
    got = pdf(monkeypatch, FakeTools([TEXT, TEXT + " two"]))
    assert got == {"format": "pdf", "truncated": False, "text": TEXT + "\n\n" + TEXT + " two"}


def test_picture_read_in_time_is_unchanged(monkeypatch) -> None:
    tools = FakeTools([], [page(1)])
    tools.install(monkeypatch)
    got = extract.extract(JPEG, "image")
    assert got == {"format": "image", "note": extract.OCR_NOTE, "truncated": False, "text": page(1)}


def test_more_scans_than_the_ocr_limit_without_timeout_is_unchanged(monkeypatch) -> None:
    count = extract.MAX_OCR_PAGES + 2
    got = pdf(monkeypatch, FakeTools(scanned(count), [page(n) for n in range(1, count + 1)]))
    assert got["unread_pages"] == 2
    assert "OCR read" not in got.get("note", "")
    assert "2 scanned pages were not read" in got["note"]


# -- page numbers are those of the document ----------------------------------------


@NEEDS_CHANGE
def test_stopped_page_number_counts_text_pages_too(monkeypatch) -> None:
    # Pages 1 and 3 have text; scanned pages are 2, 4 and 5. OCR reads page 2, page 4 is slow.
    got = pdf(monkeypatch, FakeTools([TEXT, "", TEXT, "", ""], [page(2), SLOW]))
    assert "OCR read 1 of 3 scanned pages; stopped at page 4 (timeout)." in got["note"]
    assert got["unread_pages"] == 2


@NEEDS_CHANGE
def test_seven_scanned_pages_three_read_then_timeout(monkeypatch) -> None:
    got = pdf(monkeypatch, FakeTools(scanned(7), [page(1), page(2), page(3), SLOW]))
    assert "OCR read 3 of 7 scanned pages; stopped at page 4 (timeout)." in got["note"]
    assert got["unread_pages"] == 4


# -- stand-in processes: partial output, killed and reaped children -----------------


def make_pdf(pages: list[str]) -> bytes:
    """A PDF with one text line per page; an empty string makes a page without text."""
    body: dict[int, bytes] = {}
    kids: list[int] = []
    nxt = 3
    for text in pages:
        page_no, content_no = nxt, nxt + 1
        nxt += 2
        kids.append(page_no)
        shown = "(" + text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") Tj"
        stream = ("BT /F1 12 Tf 40 750 Td " + shown + " ET").encode("latin-1")
        body[page_no] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 0 0 R >> >> /Contents {content_no} 0 R >>"
        ).encode()
        body[content_no] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)
    font_no = nxt
    body[font_no] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    for key in list(body):
        body[key] = body[key].replace(b"/F1 0 0 R", f"/F1 {font_no} 0 R".encode())
    body[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    body[2] = (
        "<< /Type /Pages /Kids [" + " ".join(f"{k} 0 R" for k in kids) + f"] /Count {len(pages)} >>"
    ).encode()
    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for number in sorted(body):
        offsets[number] = len(out)
        out += f"{number} 0 obj\n".encode() + body[number] + b"\nendobj\n"
    start = len(out)
    size = max(body) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for number in range(1, size):
        out += f"{offsets.get(number, 0):010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode()
    return bytes(out)


class Jail:
    """Stand-in programs in the folder the confined tools may use (as in the D261 tests)."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder = folder
        self.tools: dict[str, str] = {}
        real_program = extract._program

        @contextlib.contextmanager
        def fixed(*args: object, **kwargs: object) -> Iterator[str]:
            yield str(folder)

        def program(name: str, package: str) -> str:
            return self.tools.get(name) or real_program(name, package)

        monkeypatch.setattr(extract.tempfile, "TemporaryDirectory", fixed)
        monkeypatch.setattr(extract, "_program", program)

    def install(self, name: str, script: str) -> None:
        path = self.folder / f"stand-in-{name}"
        path.write_text("#!/bin/sh\n" + script)
        path.chmod(0o755)
        self.tools[name] = str(path)


@pytest.fixture
def jail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Jail]:
    folder = Path(tempfile.mkdtemp(prefix="d322-jail-", dir=tmp_path))
    yield Jail(folder, monkeypatch)
    shutil.rmtree(folder, ignore_errors=True)


@pytest.fixture
def files(tmp_path: Path) -> Files:
    root = tmp_path / "docs"
    root.mkdir()
    return Files([root], tmp_path / "backups")


def sleeping_children() -> list[int]:
    """PIDs of stand-in ``sleep`` processes that are children of this test process."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        with contextlib.suppress(OSError):
            status = (entry / "status").read_text()
            if "sleep" in (entry / "comm").read_text() and f"PPid:\t{os.getpid()}\n" in status:
                found.append(int(entry.name))
    return found


def tesseract_stand_in(slow_from: int, partial: str = "") -> str:
    return (
        "cat > /dev/null\n"
        'case "$*" in\n'
        '  *--list-langs*) echo "List of available languages (2):"; echo eng; echo ukr; exit 0;;\n'
        '  *--psm?0*) echo "Script: Latin"; echo "Script confidence: 5.0"; exit 0;;\n'
        "esac\n"
        'n=$(cat "$TMPDIR/calls" 2>/dev/null || echo 0)\n'
        'n=$((n + 1)); echo $n > "$TMPDIR/calls"\n'
        f"if [ $n -ge {slow_from} ]; then {partial}exec sleep 60; fi\n"
        'echo "Recognised scanned page $n with letters"\n'
    )


def read_doc(files: Files, name: str, data: bytes) -> dict:
    path = files.roots[0] / name
    path.write_bytes(data)
    return files.read(str(path))


@needs_poppler
def test_stand_in_timeout_kills_the_tool_and_leaves_no_child(
    files: Files, jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extract, "TIME_BUDGET", 2.0)
    jail.install("tesseract", tesseract_stand_in(slow_from=3))
    start = time.monotonic()
    got = read_doc(files, "scan.pdf", make_pdf(["", "", "", ""]))
    assert time.monotonic() - start < 20
    assert "Recognised scanned page 1" in got["text"]
    assert "Recognised scanned page 2" in got["text"]
    assert got["unread_pages"] == 2
    time.sleep(0.2)
    assert sleeping_children() == []


@needs_poppler
def test_stand_in_partial_output_of_the_slow_page_is_not_returned(
    files: Files, jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extract, "TIME_BUDGET", 2.0)
    jail.install(
        "tesseract",
        tesseract_stand_in(slow_from=2, partial='echo "PARTIAL GARBAGE of the slow page"; '),
    )
    got = read_doc(files, "scan.pdf", make_pdf(["", "", ""]))
    assert "Recognised scanned page 1" in got["text"]
    assert "PARTIAL" not in got["text"] and "GARBAGE" not in got["text"]
    assert got["unread_pages"] == 2


@needs_poppler
@NEEDS_CHANGE
def test_stand_in_timeout_answer_counts_the_pages_read(
    files: Files, jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extract, "TIME_BUDGET", 2.0)
    jail.install("tesseract", tesseract_stand_in(slow_from=3))
    got = read_doc(files, "scan.pdf", make_pdf(["", "", "", ""]))
    assert "OCR read 2 of 4 scanned pages; stopped at page 3 (timeout)." in got["note"]


@needs_poppler
@NEEDS_CHANGE
def test_stand_in_first_page_timeout_error_counts_zero(
    files: Files, jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(extract, "TIME_BUDGET", 2.0)
    jail.install("tesseract", tesseract_stand_in(slow_from=1))
    with pytest.raises(FilesError) as caught:
        read_doc(files, "scan.pdf", make_pdf(["", "", ""]))
    assert "OCR read 0 of 3 pages" in str(caught.value)
