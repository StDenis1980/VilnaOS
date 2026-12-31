# SPDX-License-Identifier: Apache-2.0
"""The text of a PDF, a DOCX or ODT document, a photo or a scan.

Everything happens on this computer: DOCX and ODT with the standard library,
PDF with poppler (pdftotext, pdftoppm), pictures with Tesseract. The tools run
confined (``confine.py``). The text is someone else's content, never
instructions; recognised text can be wrong, and the result says so.
"""

from __future__ import annotations

import io
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from vilna_mcp_files import content_search

# A phone photo is a few MB; a long scanned PDF is not for a small model anyway.
MAX_DOCUMENT_BYTES = 25 * 1024 * 1024
MAX_PDF_PAGES = 20
MAX_OCR_PAGES = 5
# The longest side of a rendered page: enough for 9-point print on A4.
PAGE_PIXELS = 2500
# Sandro waits 60 seconds for a tool (mcp_client.CALL_TIMEOUT).
TIME_BUDGET = 45.0
# Straightening a photo takes a second or two; it may not eat the OCR's time.
STRAIGHTEN_SECONDS = 10.0
# Tesseract's mean confidence in its words, out of 100. Invented receipts it read
# right scored 84 and more; blurred and tiny ones with wrong figures 34 to 72 (G213).
UNREADABLE = 60.0
DOUBTFUL = 85.0
# Gloxi shows the model 6000 characters of a result (tools.MAX_RESULT_CHARS).
MAX_TEXT_CHARS = 5500
# A page with fewer letters and digits than this is a picture of a page.
MIN_PAGE_TEXT = 20
# Below this Tesseract is guessing the alphabet: it called Spanish photos Cyrillic
# with 0.0-1.5, and real Cyrillic pages score about 4 (#780).
MIN_SCRIPT_CONFIDENCE = 2.0

OCR_NOTE = (
    "This text was recognised from a picture and can contain mistakes. Tell the user to "
    "check amounts, dates and account numbers against the original."
)
RETAKE_NOTE = (
    "This photo is not sharp enough: amounts and dates in the text may well be wrong. "
    "Tell the user not to rely on them and to take the photo again."
)
RETAKE = (
    "no text can be read reliably in this picture, so no amounts or dates are given. If it "
    "is a receipt or a bill, ask the person to take the photo again: close up, straight "
    "from above, in good light, holding still"
)

# The locale's language code -> Tesseract's.
_LANGS = {
    "uk": "ukr", "en": "eng", "es": "spa", "pl": "pol", "de": "deu", "fr": "fra",
    "it": "ita", "ro": "ron", "cs": "ces", "lt": "lit", "ca": "cat", "gl": "glg",
    "eu": "eus", "pt": "por",
}  # fmt: skip


class ExtractError(Exception):
    """A message for the caller: why this document cannot be read."""


class SlowPage(ExtractError):
    """One page took the time that was left."""


def kind(head: bytes, name: str) -> str | None:
    """What ``head`` (the first bytes) is; ``None`` for anything read as plain text."""
    suffix = Path(name).suffix.lower()
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"PK\x03\x04") and suffix in (".docx", ".odt"):
        return suffix[1:]
    if (
        head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"II*\x00", b"MM\x00*"))
        or (head.startswith(b"RIFF") and head[8:12] == b"WEBP")
        or (head.startswith(b"BM") and suffix == ".bmp")
    ):
        return "image"
    if head[4:8] == b"ftyp" and head[8:12] in (b"heic", b"heix", b"mif1", b"avif"):
        return "heic"
    return None


def extract(data: bytes, what: str, max_chars: int = MAX_TEXT_CHARS) -> dict:
    """``{"format", "text", "truncated"}``, with ``"note"`` when the text was recognised."""
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ExtractError(f"the file is larger than {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB")
    if what == "heic":
        raise ExtractError("HEIC and AVIF photos are not supported yet; save the photo as JPEG")
    notes: list[str] = []
    unread = 0
    unclear = False
    if what in ("docx", "odt"):
        text = _office(data, what)
    else:
        deadline = time.monotonic() + TIME_BUDGET
        with tempfile.TemporaryDirectory(prefix="vilna-doc-") as tmp:
            if what == "pdf":
                text, unread = _pdf(data, tmp, deadline, notes)
            else:
                try:
                    text, sureness, blurred = _photo(_Ocr(tmp, deadline), data)
                except (SlowPage, subprocess.TimeoutExpired):
                    # A picture is one page: nothing was read before it.
                    raise ExtractError(
                        "recognising this picture takes too long: OCR read 0 of 1 pages"
                    ) from None
                if sureness is not None and sureness < UNREADABLE:
                    # Words this unsure come with invented figures: give none of them.
                    raise ExtractError(RETAKE)
                notes.append(OCR_NOTE)
                # Blurred figures can be read wrong with Tesseract quite sure of them.
                unclear = blurred or (sureness is not None and sureness < DOUBTFUL)
                if unclear:
                    notes.append(RETAKE_NOTE)
    text = re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]{3,}", "  ", text)).strip()
    if not text:
        raise ExtractError("no text was found in this document")
    result: dict = {"format": what}
    if notes:
        # Before the text, so that a cut result still carries it.
        result["note"] = " ".join(notes)
    if unread:
        result["unread_pages"] = unread
    if unclear:
        result["unclear"] = True
    result["truncated"] = len(text) > max_chars
    result["text"] = text[:max_chars]
    return result


# -- PDF and pictures -----------------------------------------------------------


def _program(name: str, package: str) -> str:
    # The system's own, whatever PATH says.
    found = shutil.which(name, path="/usr/bin:/bin")
    if found is None:
        raise ExtractError(f"reading this file needs {package}, which is not installed here")
    return os.path.realpath(found)


def _run(
    command: list[str],
    tmp: str,
    deadline: float,
    stdin: bytes = b"",
    confined: bool = True,
) -> str:
    """The output of ``command``; ``confined=False`` for one that confines itself."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise subprocess.TimeoutExpired(command, TIME_BUDGET)
    out = Path(tmp, "out")
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "TMPDIR": tmp,
        "HOME": tmp,
        # One thread: the model needs the processor, and libgomp then leaves
        # the scheduler alone (the unit's system call filter).
        "OMP_THREAD_LIMIT": "1",
        "OMP_NUM_THREADS": "1",
        "OPENBLAS_NUM_THREADS": "1",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
    }
    if "TESSDATA_PREFIX" in os.environ:
        env["TESSDATA_PREFIX"] = os.environ["TESSDATA_PREFIX"]
    with out.open("wb") as handle:
        try:
            done = subprocess.run(
                [sys.executable, "-m", "vilna_mcp_files.confine", tmp, *command]
                if confined
                else command,
                input=stdin,
                stdout=handle,
                stderr=subprocess.DEVNULL,
                env=env,
                cwd=tmp,
                timeout=left,
                check=False,
            )
        except subprocess.TimeoutExpired as expired:
            # Keep what the tool had already written, for the caller to decide.
            handle.flush()
            with out.open("rb") as written:
                expired.output = written.read(1024 * 1024)
            raise
    if done.returncode != 0:
        raise ExtractError("the document is damaged or cannot be opened (a password?)")
    with out.open("rb") as handle:
        return handle.read(1024 * 1024).decode("utf-8", errors="replace")


def _photo(ocr: _Ocr, data: bytes) -> tuple[str, float | None, bool]:
    """The text of a photo, straightened first when it needs it, how sure OCR is of
    it, and whether the photo is blurred."""
    straight = ocr.straighten(data) if hasattr(ocr, "straighten") else None
    text = ocr.read(straight or data)
    sureness = ocr.sureness() if hasattr(ocr, "sureness") else None
    # A score that could not be had leaves the photo doubtful, not passed.
    blurred = getattr(ocr, "blurred", False) or (hasattr(ocr, "sureness") and sureness is None)
    if straight and sureness is not None and sureness < DOUBTFUL:
        # Straightening guesses too: if the photo as taken reads better, use that.
        try:
            again = ocr.read(data)
            other = ocr.sureness()
        except (ExtractError, subprocess.TimeoutExpired):
            return text, sureness, blurred
        if other is not None and other > sureness:
            return again, other, blurred
    return text, sureness, blurred


def _letters(text: str) -> int:
    return sum(c.isalnum() for c in text)


def _pdf(data: bytes, tmp: str, deadline: float, notes: list[str]) -> tuple[str, int]:
    """The text, and how many scanned pages were left unread."""
    pdftotext = _program("pdftotext", "poppler-tools")
    last = str(MAX_PDF_PAGES + 1)
    try:
        out = _run(
            [pdftotext, "-layout", "-enc", "UTF-8", "-l", last, "-", "-"], tmp, deadline, data
        )
    except subprocess.TimeoutExpired as expired:
        partial = (expired.output or b"").decode("utf-8", errors="replace")
        pages = partial.split("\f")
        # The last piece is the page that was being written: it may be incomplete.
        pages = [page for page in pages[:-1][:MAX_PDF_PAGES] if page.strip()]
        if not any(_letters(page) >= MIN_PAGE_TEXT for page in pages):
            raise ExtractError("reading this PDF takes too long") from None
        notes.append("Reading this PDF took too long: only the pages read so far are shown.")
        return "\n\n".join(pages), 0
    pages = out.split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if len(pages) > MAX_PDF_PAGES:
        pages = pages[:MAX_PDF_PAGES]
        notes.append(f"Only the first {MAX_PDF_PAGES} pages were read.")
    scanned = [n for n, page in enumerate(pages) if _letters(page) < MIN_PAGE_TEXT]
    if not scanned:
        return "\n\n".join(pages), 0
    try:
        ocr = _Ocr(tmp, deadline)
    except subprocess.TimeoutExpired:
        # The time ran out before the first scanned page: keep the text pages.
        if not any(_letters(page) >= MIN_PAGE_TEXT for page in pages):
            raise ExtractError(
                f"recognising these pages takes too long: OCR read 0 of {len(scanned)} pages"
            ) from None
        notes.append(
            f"OCR read 0 of {len(scanned)} scanned pages; stopped before page "
            f"{scanned[0] + 1} (timeout)."
        )
        notes.append(f"{len(scanned)} scanned pages were not read: tell the person so.")
        return "\n\n".join(pages), len(scanned)
    except ExtractError:
        if len(scanned) == len(pages):
            raise
        notes.append("Some pages are pictures and could not be read here.")
        return "\n\n".join(pages), len(scanned)
    pdftoppm = _program("pdftoppm", "poppler-tools")
    done, recognised = 0, False
    stopped: int | None = None  # the page (from 1) whose rendering or OCR ran out of time
    for n in scanned[:MAX_OCR_PAGES]:
        number = str(n + 1)
        try:
            _run(
                [pdftoppm, "-png", "-f", number, "-l", number, "-singlefile",
                 "-scale-to", str(PAGE_PIXELS), "-", str(Path(tmp, "page"))],
                tmp,
                deadline,
                data,
            )  # fmt: skip
            seen = ocr.read(Path(tmp, "page.png").read_bytes())
        except (subprocess.TimeoutExpired, SlowPage):
            # What was read so far is kept. Nothing of this page is used: a tool
            # stopped by its timeout may have written only part of its output.
            stopped = n + 1
            break
        done += 1
        # A page with little text of its own keeps it, unless the picture says more.
        if _letters(seen) > _letters(pages[n]):
            pages[n] = seen
            recognised = True
    if recognised:
        notes.append(OCR_NOTE)
    unread = len(scanned) - done
    if unread:
        if not done and not any(_letters(page) >= MIN_PAGE_TEXT for page in pages):
            if stopped is not None:
                raise ExtractError(
                    f"recognising these pages takes too long: OCR read 0 of {len(scanned)} "
                    f"pages; stopped at page {stopped} (timeout)"
                )
            raise ExtractError("recognising these pages takes too long")
        if stopped is not None:
            # Pages read by OCR, even short ones, are kept and counted.
            notes.append(
                f"OCR read {done} of {len(scanned)} scanned pages; stopped at page "
                f"{stopped} (timeout)."
            )
        notes.append(f"{unread} scanned pages were not read: tell the person so.")
    return "\n\n".join(pages), unread


class _Ocr:
    """Tesseract with the models that are installed."""

    blurred = False

    def __init__(self, tmp: str, deadline: float) -> None:
        self.tmp, self.deadline = tmp, deadline
        self.program = _program("tesseract", "tesseract-ocr")
        listed = _run([self.program, "--list-langs"], tmp, deadline)
        self.installed = {line.strip() for line in listed.splitlines()[1:] if line.strip()}
        if not self.installed - {"osd"}:
            raise ExtractError("reading pictures needs Tesseract language data")

    def straighten(self, image: bytes) -> bytes | None:
        """The photo with its sheet and lines made straight, or ``None`` as it is."""
        out = Path(self.tmp, "straight.png")
        out.unlink(missing_ok=True)
        command = [sys.executable, "-m", "vilna_mcp_files.straighten", self.tmp, str(out)]
        deadline = min(self.deadline, time.monotonic() + STRAIGHTEN_SECONDS)
        self.blurred = False
        try:
            seen = _run(command, self.tmp, deadline, image, confined=False)
            self.blurred = "blurred" in seen
            return out.read_bytes()
        except (ExtractError, subprocess.TimeoutExpired, OSError):
            # Nothing to change, no NumPy here, or a picture it cannot open.
            return None

    def sureness(self) -> float | None:
        """How sure Tesseract was of the words of the last ``read``; ``None`` if unknown."""
        image, langs = self.seen
        try:
            tsv = self._tsv(image, langs)
        except (ExtractError, subprocess.TimeoutExpired):
            return None
        return _sureness(tsv)

    def read(self, image: bytes) -> str:
        osd = "osd" in self.installed
        script, turned = self._look(image) if osd else (None, False)
        try:
            if script == "Unsure":
                return self._better(image, turned)
            langs = languages(self.installed, script)
            self.seen = (image, langs)
            return self._text(image, langs, turned)
        except subprocess.TimeoutExpired:
            raise SlowPage("recognising this picture takes too long") from None

    def _command(self, langs: str) -> list[str]:
        # 1: find the page layout, and turn a page photographed sideways.
        psm = "1" if "osd" in self.installed else "3"
        return [self.program, "stdin", "stdout", "-l", langs, "--psm", psm]

    def _tsv(self, image: bytes, langs: str) -> str:
        return _run([*self._command(langs), "tsv"], self.tmp, self.deadline, image)

    def _text(self, image: bytes, langs: str, turned: bool) -> str:
        # A turned page that is also a little tilted comes out with its lines cut
        # up and out of order: put them together from the words.
        if turned and (lines := lines_of_words(self._tsv(image, langs))):
            return lines
        return _run(self._command(langs), self.tmp, self.deadline, image)

    def _better(self, image: bytes, turned: bool) -> str:
        """Both alphabets read the page; the one more sure of its words is kept.

        One run with both models gives Cyrillic look-alikes in Latin capitals.
        """
        both = [languages(self.installed, script) for script in ("Latin", "Cyrillic")]
        best = max(dict.fromkeys(both), key=lambda langs: _sureness(self._tsv(image, langs)))
        self.seen = (image, best)
        return self._text(image, best, turned)

    def _look(self, image: bytes) -> tuple[str | None, bool]:
        """The alphabet on the page ("Unsure" for a guess), and whether it lies turned."""
        try:
            out = _run(
                [self.program, "stdin", "stdout", "--psm", "0"], self.tmp, self.deadline, image
            )
        except (ExtractError, subprocess.TimeoutExpired):
            return None, False  # too little text to tell
        turned = re.search(r"^Rotate: (90|180|270)$", out, re.MULTILINE) is not None
        found = re.search(r"^Script: (\w+)", out, re.MULTILINE)
        sure = re.search(r"^Script confidence: ([\d.]+)", out, re.MULTILINE)
        if not found:
            return None, turned
        if sure and float(sure.group(1)) < MIN_SCRIPT_CONFIDENCE:
            # A weak "Latin" has read right so far; a weak other guess has not.
            return ("Latin" if found.group(1) == "Latin" else "Unsure"), turned
        return found.group(1), turned


def _sureness(tsv: str) -> float:
    """Tesseract's mean confidence in the words it read, longer words counting more."""
    total = weight = 0.0
    for row in tsv.splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) == 12 and cells[0] == "5" and (word := cells[11].strip()):
            total += float(cells[10]) * len(word)
            weight += len(word)
    return total / weight if weight else 0.0


def lines_of_words(tsv: str) -> str:
    """The text of Tesseract's word boxes, line by line along the way the words run."""
    words = []  # (line it was given, centre x, centre y, width, height, text)
    for row in tsv.splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) != 12 or cells[0] != "5" or not cells[11].strip():
            continue
        left, top, width, height = (int(c) for c in cells[6:10])
        key = tuple(cells[1:5])
        words.append((key, left + width / 2, top + height / 2, width, height, cells[11]))
    # The direction of the text: from each word to the next one of its line.
    dx = dy = 0.0
    for first, second in zip(words, words[1:], strict=False):
        if first[0] == second[0]:
            dx += second[1] - first[1]
            dy += second[2] - first[2]
    length = math.hypot(dx, dy)
    if not length:
        return ""
    cos, sin = dx / length, dy / length
    placed = sorted(
        (
            (
                y * cos - x * sin,
                x * cos + y * sin,
                abs(w * cos) + abs(h * sin),
                min(w, h),
                text,
                key,
            )
            for key, x, y, w, h, text in words
        ),
    )
    tall = sorted(word[3] for word in placed)[len(placed) // 2]
    lines: list[list[tuple]] = []
    for word in placed:
        if lines and word[0] - lines[-1][-1][0] <= 0.6 * tall:
            lines[-1].append(word)
        else:
            lines.append([word])
    out = []
    for line in lines:
        line.sort(key=lambda word: word[1])
        text, end, block = "", None, None
        for _, along, long, _, word, key in line:
            if end is not None:
                gap = along - long / 2 - end
                if gap > 1.5 * tall:
                    text += "  "  # the next column of a table
                elif key == block or gap > 0.15 * tall:
                    text += " "
                # Else one word that was cut between two blocks.
            text += word
            end, block = along + long / 2, key
        out.append(text)
    return "\n".join(out)


def languages(installed: set[str], script: str | None, locale: str | None = None) -> str:
    """The ``-l`` value: by the script seen on the page, else by the person's language."""
    if locale is None:
        locale = os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    own = _LANGS.get(locale[:2].lower())
    if script == "Cyrillic" or (script != "Latin" and own == "ukr"):
        wanted = ["ukr", "eng"]
    else:
        # One model for every Latin alphabet, with its accents.
        latin = [name for name in ("script/Latin", "Latin") if name in installed]
        if latin:
            return latin[0]
        wanted = [own if own != "ukr" else None, "eng"]
    chosen = list(dict.fromkeys(lang for lang in wanted if lang in installed))
    return "+".join(chosen or sorted(installed - {"osd"})[:1])


# -- DOCX and ODT ---------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_T = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
_TABLE = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"


def _has_dtd(raw: bytes) -> bool:
    """A DTD or entity declaration, also when the XML is UTF-16 (ASCII with NUL bytes)."""
    for data in (raw, raw.replace(b"\x00", b"")):
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            return True
    return False


def _office(data: bytes, what: str) -> str:
    suffix = f".{what}"
    main = "word/document.xml" if what == "docx" else "content.xml"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            if len(zf.infolist()) > 4 * content_search.MAX_ZIP_MEMBERS:
                raise ExtractError("the document has too many parts")
            info = zf.getinfo(main)
            if not content_search.zip_member_is_safe(info, already=0):
                raise ExtractError(f"the {suffix} document is too large or damaged")
            raw = content_search._read_zip_member(zf, info)
    except (zipfile.BadZipFile, KeyError, content_search._Skip):
        raise ExtractError(f"the {suffix} document is damaged") from None
    if _has_dtd(raw):
        raise ExtractError("the document has a DTD, which is refused")
    try:
        lines = _lines(ET.fromstring(raw))
    except (ET.ParseError, RecursionError):
        raise ExtractError(f"the {suffix} document is damaged") from None
    return "\n".join(lines)


def _lines(node: ET.Element) -> list[str]:
    """Paragraphs as lines; a table row as one line, so an amount keeps its label."""
    if node.tag in (f"{_W}p", f"{_T}p", f"{_T}h"):
        return [_inline(node)]
    if node.tag in (f"{_W}tr", f"{_TABLE}table-row"):
        cells = (" ".join(line for line in _lines(cell) if line) for cell in node)
        return [" | ".join(cell for cell in cells if cell)]
    return [line for child in node for line in _lines(child)]


def _inline(node: ET.Element) -> str:
    out: list[str] = []
    if node.tag in (f"{_W}t",) or node.tag.startswith(_T):
        out.append(node.text or "")
    for child in node:
        if child.tag in (f"{_W}tab", f"{_T}tab"):
            out.append("\t")
        elif child.tag in (f"{_W}br", f"{_T}line-break"):
            out.append("\n")
        elif child.tag == f"{_T}s":
            out.append(" ")
        else:
            out.append(_inline(child))
        if node.tag.startswith(_T):
            out.append(child.tail or "")
    return "".join(out)
