#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that the numbers on the site's measurements pages come from the measurement log.

The measurements pages of the site (site/public/measurements/index.html and
site/public/<lang>/measurements/index.html) publish results of the Gloxi
benchmarks. site/README.md says that these numbers come from docs/benchmarks.md:
first the log, then the page. This check reads the published pages and the log
and reports:

- unbacked-number: a number on a page is not in the measurement log, not even
  as a documented rounding (a log value rounded half-up to the digits the page
  shows, for example 9,72 written as 9.7, or 2,8 written as 3);
- unit-mismatch: the number is in the log, but only with another unit (for
  example the page says ms and the log says seconds);
- missing-date / invalid-date: a table row or list item with numbers has no
  date, neither in itself nor in the text above it in its section, or the date
  is not a real calendar date;
- date-not-in-log: the date of an entry is not a date of the log;
- missing-hardware: an entry has no hardware description (a processor,
  graphics, memory size or computer word) in itself or above it;
- hardware-not-in-log: a hardware name of the entry is not in the log;
- no-measurements / no-pages: a page or the log has no numbers.

Dates are read in the forms the site uses: ISO 2026-12-25, 25.12.2026,
25. 12. 2026, 25/12/2026, and ranges such as "2026-12-24 to 25" or
"24. na 25. 12. 2026". Decimal commas and decimal points are the same number.
Numbers inside names (Qwen3, i5-1340P, Q4_K_M, 714a2917) and the parts of
dates are not measurements. The "last updated" line above the first section is
not a measurement entry.

Only regular files inside the repository are read; a symbolic link, a folder,
a FIFO, a file that is not UTF-8, a file with NUL bytes, a file above the size
limit or HTML nested deeper than the depth limit cannot be checked (exit code
2). Nothing is written and nothing is read from the network.

The check is off unless VILNA_CHECK_SITE_NUMBERS=1 is set or --enable is
given; without it the exit code is 2.

Run: VILNA_CHECK_SITE_NUMBERS=1 python3 tools/check_site_numbers.py [--json]
Exit code: 0 all good, 1 problems found, 2 wrong call, switched off, or an
input that cannot be checked.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html.parser import HTMLParser
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_CHECK_SITE_NUMBERS"

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_PAGES = 64
MAX_DEPTH = 64
MAX_FINDINGS = 1000
MAX_TEXT = 200

DEFAULT_LOG = "docs/benchmarks.md"
SITE_DIR = ("site", "public")
PAGE_TAIL = ("measurements", "index.html")
LANG_RE = re.compile(r"^[a-z]{2,3}$")


class InputError(Exception):
    """The input cannot be checked (exit code 2)."""


class UsageError(Exception):
    """The call is wrong (exit code 2)."""


# ------------------------------------------------------------------------------ reading


def read_regular(root: Path, rel: str) -> str:
    """Read root/rel as UTF-8 without following symbolic links on the way."""
    parts = Path(rel).parts
    if Path(rel).is_absolute() or ".." in parts or not parts:
        raise InputError(f"{rel}: path must be relative and inside the repository")
    current = root
    for index, part in enumerate(parts):
        current = current / part
        try:
            info = os.lstat(current)
        except FileNotFoundError:
            raise InputError(f"{rel}: missing") from None
        except OSError as err:
            raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
        if stat.S_ISLNK(info.st_mode):
            raise InputError(f"{rel}: symbolic link, not followed")
        if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            raise InputError(f"{rel}: a parent is not a folder")
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{rel}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{rel}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(current, flags)
    except OSError as err:
        raise InputError(f"{rel}: cannot open ({err.strerror or err})") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(f"{rel}: not a regular file")
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise InputError(f"{rel}: larger than {MAX_FILE_BYTES} bytes")
            chunks.append(chunk)
    except OSError as err:
        raise InputError(f"{rel}: cannot read ({err.strerror or err})") from None
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    if b"\x00" in data:
        raise InputError(f"{rel}: NUL byte in the file")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{rel}:{line}: not valid UTF-8") from None


def discover_pages(root: Path) -> list[str]:
    """The published measurements pages, as paths relative to root."""
    base = root.joinpath(*SITE_DIR)
    found: list[str] = []
    try:
        info = os.lstat(base)
    except OSError:
        return found
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise InputError("site/public: not a folder, or a symbolic link")
    candidates = [base]
    try:
        with os.scandir(base) as entries:
            for entry in entries:
                if LANG_RE.match(entry.name) and entry.is_dir(follow_symlinks=False):
                    candidates.append(Path(entry.path))
    except OSError as err:
        raise InputError(f"site/public: cannot list ({err.strerror or err})") from None
    for folder in candidates:
        page = folder.joinpath(*PAGE_TAIL)
        if os.path.lexists(page) or os.path.lexists(folder / PAGE_TAIL[0]):
            found.append(page.relative_to(root).as_posix())
    if len(found) > MAX_PAGES:
        raise InputError(f"more than {MAX_PAGES} measurements pages")
    return sorted(found)


# ------------------------------------------------------------------------------ HTML


VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)
SKIP_TAGS = frozenset({"script", "style", "head", "template", "noscript"})
BLOCK_TAGS = frozenset({"p", "li", "h1", "h2", "h3", "h4", "caption", "dt", "dd"})


@dataclass
class Block:
    kind: str  # "h1", "h2", ..., "p", "li", "tr"
    line: int
    text: str = ""
    cells: list[str] = field(default_factory=list)
    numeric_cells: list[str] = field(default_factory=list)


class PageParser(HTMLParser):
    """Collect the visible text blocks of a page, with a nesting limit."""

    def __init__(self, label: str) -> None:
        super().__init__(convert_charrefs=True)
        self.label = label
        self.stack: list[str] = []
        self.blocks: list[Block] = []
        self.current: Block | None = None
        self.cell: list[str] | None = None
        self.cell_numeric = False
        self.skip = 0

    def _close_block(self) -> None:
        if self.current is not None:
            self.blocks.append(self.current)
            self.current = None

    def _open_block(self, kind: str) -> None:
        self._close_block()
        self.current = Block(kind, self.getpos()[0])

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag not in VOID_TAGS:
            self.stack.append(tag)
            if len(self.stack) > MAX_DEPTH:
                raise InputError(
                    f"{self.label}:{self.getpos()[0]}: HTML nested deeper than {MAX_DEPTH} levels"
                )
        if tag in SKIP_TAGS:
            self.skip += 1
            return
        if self.skip:
            return
        if tag in BLOCK_TAGS:
            self._open_block(tag)
        elif tag == "tr":
            self._open_block("tr")
        elif tag in ("td", "th") and self.current is not None and self.current.kind == "tr":
            self.cell = []
            classes = ""
            for name, value in attrs:
                if name == "class" and value:
                    classes = value
            self.cell_numeric = "num" in classes.split()
        elif tag == "br":
            self._text(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and not self.skip:
            self._text(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.stack:
            while self.stack:
                if self.stack.pop() == tag:
                    break
        if tag in SKIP_TAGS:
            self.skip = max(0, self.skip - 1)
            return
        if self.skip:
            return
        if tag in ("td", "th") and self.cell is not None and self.current is not None:
            text = " ".join("".join(self.cell).split())
            self.current.cells.append(text)
            if self.cell_numeric:
                self.current.numeric_cells.append(text)
            self.cell = None
        if (tag in BLOCK_TAGS or tag == "tr") and self.current is not None:
            self._close_block()

    def _text(self, data: str) -> None:
        if self.current is None:
            return
        if self.cell is not None:
            self.cell.append(data)
        self.current.text += data

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self._text(data)

    def finish(self) -> list[Block]:
        self._close_block()
        for block in self.blocks:
            block.text = " ".join(block.text.split())
        return self.blocks


def parse_page(label: str, text: str) -> list[Block]:
    # Count nesting before parsing too, so that a pathological file is refused
    # even when the parser recovers from it.
    depth = 0
    deepest = 0
    for match in re.finditer(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)([^>]*)>", text):
        closing, name, rest = match.group(1), match.group(2).lower(), match.group(3)
        if name in VOID_TAGS or rest.rstrip().endswith("/"):
            continue
        if closing:
            depth = max(0, depth - 1)
        else:
            depth += 1
            deepest = max(deepest, depth)
            if deepest > MAX_DEPTH:
                raise InputError(f"{label}: HTML nested deeper than {MAX_DEPTH} levels")
    parser = PageParser(label)
    try:
        parser.feed(text)
        parser.close()
    except InputError:
        raise
    except Exception as err:  # noqa: BLE001 - html.parser errors are input errors
        raise InputError(f"{label}: cannot parse HTML ({err})") from None
    return parser.finish()


# ------------------------------------------------------------------------------ numbers and dates

MONTHS_UK = {
    "січня": 1,
    "лютого": 2,
    "березня": 3,
    "квітня": 4,
    "травня": 5,
    "червня": 6,
    "липня": 7,
    "серпня": 8,
    "вересня": 9,
    "жовтня": 10,
    "листопада": 11,
    "грудня": 12,
}
MONTHS_EN = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12,
}
MONTHS = {**MONTHS_UK, **MONTHS_EN}
MONTH_WORD = "(?i:" + "|".join(MONTHS) + ")"

ISO_DATE = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?!\d)")
DMY_DATE = re.compile(r"(?<![\d.,/])(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4})(?!\d)")
UK_RANGE = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:[–—-]|і|та)\s*(\d{1,2})\s+(" + MONTH_WORD + r")\s+(\d{4})"
)
UK_DATE = re.compile(r"(?<!\d)(\d{1,2})\s+(" + MONTH_WORD + r")\s+(\d{4})")
ISO_RANGE = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})\s*(?:to|į|–|—|-|into)\s*(\d{1,2})(?!\d)")
DMY_RANGE = re.compile(
    r"(?<![\d.,/])(\d{1,2})\.?\s*(?:[^\W\d]+\s+){0,3}?"
    r"(?:to|na|на|al|au|e|į|spre|auf den|–|—|-)\s*(?:[^\W\d]+\s+){0,2}?"
    r"(\d{1,2})\s*[./]\s*(\d{1,2})\s*[./]\s*(\d{4})(?!\d)"
)
# Day.month without a year, as the log writes it ("20.12:", "23→24.12"). The month
# has two digits, so a decimal such as 9.7 is not a date.
SHORT_DATE = re.compile(r"(?<![\d.,])(\d{1,2})(?:\s*[→–—-]\s*(\d{1,2}))?\.(\d{2})(?![\d.])")


@dataclass(frozen=True)
class DateHit:
    start: int
    end: int
    dates: tuple[datetime.date | None, ...]  # None marks an impossible date
    text: str


def _date(year: int, month: int, day: int) -> datetime.date | None:
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def find_dates(text: str, short_year: int | None = None) -> list[DateHit]:
    """All dates in text. short_year allows 20.12 (day.month) in the log."""
    hits: list[DateHit] = []
    taken: list[tuple[int, int]] = []

    def add(start: int, end: int, dates: tuple[datetime.date | None, ...]) -> None:
        if all(end <= a or start >= b for a, b in taken):
            hits.append(DateHit(start, end, dates, text[start:end]))
            taken.append((start, end))

    for match in ISO_RANGE.finditer(text):
        y, m, d1, d2 = (int(g) for g in match.groups())
        add(match.start(), match.end(), (_date(y, m, d1), _date(y, m, d2)))
    for match in DMY_RANGE.finditer(text):
        d1, d2, m, y = (int(g) for g in match.groups())
        add(match.start(), match.end(), (_date(y, m, d1), _date(y, m, d2)))
    for match in ISO_DATE.finditer(text):
        y, m, d = (int(g) for g in match.groups())
        add(match.start(), match.end(), (_date(y, m, d),))
    for match in DMY_DATE.finditer(text):
        d, m, y = (int(g) for g in match.groups())
        add(match.start(), match.end(), (_date(y, m, d),))
    for match in UK_RANGE.finditer(text):
        d1, d2 = int(match.group(1)), int(match.group(2))
        m, y = MONTHS[match.group(3).lower()], int(match.group(4))
        add(match.start(), match.end(), (_date(y, m, d1), _date(y, m, d2)))
    for match in UK_DATE.finditer(text):
        d = int(match.group(1))
        m, y = MONTHS[match.group(2).lower()], int(match.group(3))
        add(match.start(), match.end(), (_date(y, m, d),))
    if short_year is not None:
        for match in SHORT_DATE.finditer(text):
            d1 = int(match.group(1))
            m = int(match.group(3))
            if not 1 <= m <= 12:
                continue
            found = [_date(short_year, m, d1)]
            if match.group(2):
                found.append(_date(short_year, m, int(match.group(2))))
            add(match.start(), match.end(), tuple(found))
    hits.sort(key=lambda h: h.start)
    return hits


NUMBER = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)(?!\w)(?![.,]\d)")
IDENT_BEFORE = re.compile(r"[^\W\d_][\w]*[-–]?$")
IDENT_AFTER = re.compile(r"^[-–]?[^\W\d_]")

UNIT_WORDS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^\s*(?:ms|мс)\b", re.I), "ms"),
    (re.compile(r"^\s*(?:tok/s|tokens?/s|ток/с)\b", re.I), "tok/s"),
    (
        re.compile(
            r"^\s*(?:s|sec|seconds?|с|сек|секунд\w*|sekund\w*|segundos?|secondes?|secondi|"
            r"sekundi\w*|sekundes)\b",
            re.I,
        ),
        "s",
    ),
    (re.compile(r"^\s*(?:MiB|MB|МБ)\b"), "MB"),
    (re.compile(r"^\s*(?:GiB|GB|ГБ|Go)\b"), "GB"),
    (re.compile(r"^\s*%"), "%"),
]


@dataclass(frozen=True)
class Number:
    value: Decimal
    places: int
    unit: str | None
    text: str


def unit_after(text: str, end: int) -> str | None:
    tail = text[end : end + 16]
    for pattern, unit in UNIT_WORDS:
        if pattern.match(tail):
            return unit
    return None


def numbers_in(text: str, dates: Sequence[DateHit]) -> list[Number]:
    """Measurement numbers of text: not dates, not parts of names."""
    spans = [(h.start, h.end) for h in dates]
    found: list[Number] = []
    for match in NUMBER.finditer(text):
        start, end = match.span(1)
        if any(start < b and end > a for a, b in spans):
            continue
        before = text[max(0, start - 24) : start]
        after = text[end : end + 8]
        if IDENT_BEFORE.search(before) or IDENT_AFTER.search(after):
            continue
        raw = match.group(1)
        places = len(re.split(r"[.,]", raw)[1]) if re.search(r"[.,]", raw) else 0
        try:
            value = Decimal(raw.replace(",", "."))
        except InvalidOperation:
            continue
        found.append(Number(value, places, unit_after(text, end), raw))
    return found


# ------------------------------------------------------------------------------ hardware

HARDWARE_WORDS = re.compile(
    r"\b(?:laptops?|desktops?|notebooks?|processors?|cpu|gpu|graphics|cores?|"
    r"portátil\w*|sobremesa|procesador\w*|gráfic\w*|núcleos?|"
    r"prozessor\w*|kerne?|"
    r"ordinateur|fixe|processeur\w*|graphique\w*|cœurs?|"
    r"portatile|fisso|processore|grafica|"
    r"nešiojam\w*|stalin\w*|procesorius|grafika|branduol\w*|"
    r"stacjonarn\w*|procesor\w*|rdzeni\w*|"
    r"stolní|jád\w*|"
    r"ноутбук\w*|настільн\w*|процесор\w*|графік\w*|яд\w*)\b",
    re.I,
)
HARDWARE_IDS = re.compile(
    r"\b(?:(?:Intel\s+)?(?:Core\s+)?i[3579]-\d{3,5}[A-Z]{0,2}|"
    r"Ryzen\s*\d?\s*\d{3,4}[A-Z]{0,2}|Xeon\s+[A-Z]?-?\d{3,5}\w*|"
    r"RTX\s*\d{3,4}(?:\s*Ti)?|GTX\s*\d{3,4}|RX\s*\d{3,4}\w*|"
    r"Iris\s+Xe|Arc\s+[AB]\d{3}|[A-Za-z][A-Za-z0-9]*Board-[\w-]+|"
    r"\d+\s*(?:GB|ГБ|Go|GiB))\b"
)


def hardware_ids(text: str) -> list[str]:
    return [" ".join(m.group(0).split()) for m in HARDWARE_IDS.finditer(text)]


def has_hardware(text: str) -> bool:
    return bool(HARDWARE_WORDS.search(text) or HARDWARE_IDS.search(text))


def norm_id(value: str) -> str:
    value = value.lower().replace("intel", "").replace("core", "")
    value = re.sub(r"\s+", " ", value).strip()
    value = re.sub(r"(\d+)\s*(гб|go|gib)", r"\1 gb", value)
    return value


# ------------------------------------------------------------------------------ the log


@dataclass
class Log:
    numbers: list[Number]
    dates: set[datetime.date]
    ids: set[str]
    has_hardware: bool
    # Numbers of the log grouped by the dates of their section (a Markdown
    # heading and the text under it). A page entry is compared with the
    # sections of its own date, so a number from another measurement does not
    # back it. Sections without a date, and JSON logs, go to "any".
    by_date: dict[datetime.date, list[Number]] = field(default_factory=dict)
    undated: list[Number] = field(default_factory=list)


def _json_depth(value: object, depth: int = 0) -> int:
    if depth > MAX_DEPTH:
        return depth
    if isinstance(value, dict):
        return max((_json_depth(v, depth + 1) for v in value.values()), default=depth)
    if isinstance(value, list):
        return max((_json_depth(v, depth + 1) for v in value), default=depth)
    return depth


def json_to_text(label: str, text: str) -> str:
    """Turn a JSON measurement file (for example gloxi-bench results) into lines."""
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError) as err:
        raise InputError(f"{label}: invalid JSON ({err})") from None
    if _json_depth(doc) > MAX_DEPTH:
        raise InputError(f"{label}: JSON nested deeper than {MAX_DEPTH} levels")
    pieces: list[str] = []

    def walk(value: object, key: str = "") -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, str(k))
        elif isinstance(value, list):
            for v in value:
                walk(v)
        elif isinstance(value, bool) or value is None:
            return
        elif isinstance(value, (int, float, str)):
            pieces.append(f"{key}: {value}")

    walk(doc)
    return "\n".join(pieces)


def parse_log(label: str, text: str) -> Log:
    if label.endswith(".json") or text.lstrip().startswith(("{", "[")):
        text = json_to_text(label, text)
    year_match = re.search(r"(?<!\d)(20\d{2})(?!\d)", text)
    current_year = int(year_match.group(1)) if year_match else None
    dates: set[datetime.date] = set()
    numbers: list[Number] = []
    sections: list[tuple[set[datetime.date], list[Number]]] = [(set(), [])]
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        elif not in_fence and re.match(r"#{1,6}\s", line):
            sections.append((set(), []))
        hits = find_dates(line, current_year)
        for hit in hits:
            for d in hit.dates:
                if d is not None:
                    dates.add(d)
                    sections[-1][0].add(d)
                    current_year = d.year
        found = numbers_in(line, hits)
        numbers.extend(found)
        sections[-1][1].extend(found)
    by_date: dict[datetime.date, list[Number]] = {}
    undated: list[Number] = []
    for section_dates, section_numbers in sections:
        if not section_dates:
            undated.extend(section_numbers)
        for d in section_dates:
            by_date.setdefault(d, []).extend(section_numbers)
    ids = {norm_id(i) for i in hardware_ids(text)}
    return Log(numbers, dates, ids, has_hardware(text), by_date, undated)


def rounded_equal(page: Number, source: Number) -> bool:
    """The page shows the source value, or the source rounded half-up to fewer digits."""
    if page.value == source.value:
        return True
    exponent = source.value.as_tuple().exponent
    source_places = -exponent if isinstance(exponent, int) else 0
    if source_places <= page.places:
        return False
    quantum = Decimal(1).scaleb(-page.places)
    try:
        return source.value.quantize(quantum, rounding=ROUND_HALF_UP) == page.value
    except InvalidOperation:
        return False


def units_agree(page: str | None, source: str | None) -> bool:
    if page is None or source is None:
        return True
    return page == source


# ------------------------------------------------------------------------------ checking pages


@dataclass
class Finding:
    path: str
    line: int
    rule: str
    message: str

    def render(self) -> str:
        return f"{self.path}:{self.line}: error: {self.rule}: {self.message}"


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_TEXT else text[: MAX_TEXT - 3] + "..."


class Checker:
    def __init__(self, log: Log) -> None:
        self.log = log
        self.findings: list[Finding] = []
        self.entries = 0

    def add(self, path: str, line: int, rule: str, message: str) -> None:
        if len(self.findings) < MAX_FINDINGS:
            self.findings.append(Finding(path, line, rule, message))

    def sources_for(self, dates: set[datetime.date]) -> list[Number]:
        """Log numbers of the sections dated like the entry (all, if no date)."""
        known = [d for d in dates if d in self.log.by_date]
        if not known:
            return self.log.numbers
        pool = list(self.log.undated)
        for d in known:
            pool.extend(self.log.by_date[d])
        return pool

    def check_number(
        self, path: str, line: int, number: Number, pool: list[Number] | None = None
    ) -> None:
        pool = self.log.numbers if pool is None else pool
        same_value = [s for s in pool if rounded_equal(number, s)]
        if (
            not same_value
            and pool is not self.log.numbers
            and any(rounded_equal(number, s) for s in self.log.numbers)
        ):
            self.add(
                path,
                line,
                "unbacked-number",
                f"{number.text} is in the measurement log, but not for the date of this entry",
            )
            return
        if not same_value:
            self.add(path, line, "unbacked-number", f"{number.text} is not in the measurement log")
            return
        if not any(units_agree(number.unit, s.unit) for s in same_value):
            units = sorted({s.unit or "none" for s in same_value})
            self.add(
                path,
                line,
                "unit-mismatch",
                f"{number.text} {number.unit} is in the log only with unit {', '.join(units)}",
            )

    def check_page(self, path: str, blocks: list[Block]) -> None:
        started = False
        # Texts above the entry, nearest last. Dates and hardware carry over from
        # earlier sections of the same page, because later sections often say
        # "the same laptop" or "the same model".
        context: list[str] = []
        # Dates written later in the same section, for an entry that has no
        # date of its own and comes before the dated entries (a section lead).
        later: list[set[datetime.date]] = self._later_dates(blocks)
        index = -1
        for block in blocks:
            index += 1
            if block.kind == "h1":
                continue
            if block.kind == "h2":
                started = True
                continue
            if not started:
                continue
            if block.kind == "tr":
                if not block.numeric_cells:
                    continue  # a header row
                label = " ".join(c for c in block.cells if c not in block.numeric_cells)
                measured = " ".join(block.numeric_cells)
                own = " ".join(block.cells)
            else:
                label = block.text
                measured = block.text
                own = block.text
            numbers = numbers_in(measured, find_dates(measured))
            if numbers:
                self.entries += 1
                entry_dates = self.entry_dates(label, context)
                if not find_dates(label) and later[index]:
                    entry_dates = entry_dates | later[index]
                pool = self.sources_for(entry_dates)
                for number in numbers:
                    self.check_number(path, block.line, number, pool)
                self.check_date(path, block.line, label, context)
                self.check_hardware(path, block.line, label, context)
            context.append(own)

    @staticmethod
    def _later_dates(blocks: list[Block]) -> list[set[datetime.date]]:
        result: list[set[datetime.date]] = [set() for _ in blocks]
        seen: set[datetime.date] = set()
        for i in range(len(blocks) - 1, -1, -1):
            block = blocks[i]
            if block.kind == "h2":
                seen = set()
                continue
            result[i] = set(seen)
            text = " ".join(block.cells) if block.kind == "tr" else block.text
            for hit in find_dates(text):
                seen.update(d for d in hit.dates if d is not None)
        return result

    def date_hits(self, own: str, context: list[str]) -> list[DateHit]:
        hits = find_dates(own)
        if not hits:
            for text in reversed(context):
                hits = find_dates(text)
                if hits:
                    break
        return hits

    def entry_dates(self, own: str, context: list[str]) -> set[datetime.date]:
        return {d for hit in self.date_hits(own, context) for d in hit.dates if d is not None}

    def check_date(self, path: str, line: int, own: str, context: list[str]) -> None:
        hits = self.date_hits(own, context)
        if not hits:
            self.add(path, line, "missing-date", "no date for this measurement")
            return
        for hit in hits:
            for d in hit.dates:
                if d is None:
                    self.add(path, line, "invalid-date", f"{short(hit.text)} is not a real date")
                elif d not in self.log.dates:
                    self.add(
                        path,
                        line,
                        "date-not-in-log",
                        f"{d.isoformat()} is not a date of the measurement log",
                    )

    def check_hardware(self, path: str, line: int, own: str, context: list[str]) -> None:
        text: str | None = own if has_hardware(own) else None
        if text is None:
            for candidate in reversed(context):
                if has_hardware(candidate):
                    text = candidate
                    break
        if text is None:
            self.add(path, line, "missing-hardware", "no hardware for this measurement")
            return
        if not self.log.has_hardware:
            self.add(path, line, "hardware-not-in-log", "the measurement log names no hardware")
            return
        for ident in hardware_ids(text):
            if norm_id(ident) not in self.log.ids:
                self.add(
                    path,
                    line,
                    "hardware-not-in-log",
                    f"hardware {ident} is not in the measurement log",
                )


# ------------------------------------------------------------------------------ CLI


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise UsageError(message)


def build_parser() -> Parser:
    parser = Parser(
        prog="check_site_numbers.py",
        description="Check the numbers on the site's measurements pages against the log.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument("--root", metavar="DIR", help="repository root (default: parent of tools/)")
    parser.add_argument(
        "--measurements",
        metavar="FILE",
        action="append",
        help=f"measurement log relative to the root (default: {DEFAULT_LOG})",
    )
    parser.add_argument(
        "--page", metavar="FILE", action="append", help="measurements page relative to the root"
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    return parser


def emit(code: int, findings: list[Finding], summary: str, as_json: bool, error: str = "") -> int:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": code == 0,
                    "exit_code": code,
                    "error": error,
                    "summary": summary,
                    "findings": [
                        {"path": f.path, "line": f.line, "rule": f.rule, "message": f.message}
                        for f in findings
                    ],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        for finding in findings:
            print(finding.render(), file=sys.stderr)
        if error:
            print(f"cannot check: {error}", file=sys.stderr)
        if summary:
            print(summary)
    return code


def run(args: argparse.Namespace) -> int:
    root = Path(args.root) if args.root else ROOT
    if not root.is_dir():
        raise UsageError(f"--root {root}: not a folder")
    logs = args.measurements or [DEFAULT_LOG]
    pages = args.page if args.page else discover_pages(root)
    if len(pages) > MAX_PAGES or len(logs) > MAX_PAGES:
        raise InputError(f"more than {MAX_PAGES} pages or measurement files")
    # Read the pages first, then the log; a missing log is reported afterwards.
    page_texts: dict[str, str] = {}
    page_errors: list[InputError] = []
    for rel in pages:
        try:
            page_texts[rel] = read_regular(root, rel)
        except InputError as err:
            page_errors.append(err)
    merged: Log | None = None
    for rel in logs:
        log = parse_log(rel, read_regular(root, rel))
        if merged is None:
            merged = log
        else:
            merged.numbers.extend(log.numbers)
            merged.dates |= log.dates
            merged.ids |= log.ids
            for d, nums in log.by_date.items():
                merged.by_date.setdefault(d, []).extend(nums)
            merged.undated.extend(log.undated)
            merged.has_hardware = merged.has_hardware or log.has_hardware
    assert merged is not None
    checker = Checker(merged)
    if not pages:
        checker.add("site/public", 0, "no-pages", "no measurements page found")
    if not merged.numbers:
        checker.add(logs[0], 0, "no-measurements", "the measurement log has no numbers")
    checked = 0
    if page_errors:
        raise page_errors[0]
    for rel in pages:
        blocks = parse_page(rel, page_texts[rel])
        before = checker.entries
        checker.check_page(rel, blocks)
        if checker.entries == before:
            checker.add(rel, 0, "no-measurements", "the page has no measurement entries")
        checked += 1
    findings = sorted(checker.findings, key=lambda f: (f.path, f.line, f.rule, f.message))
    code = 1 if findings else 0
    summary = (
        f"{checked} measurements pages checked against {', '.join(logs)}: "
        f"{checker.entries} entries, {len(findings)} errors"
    )
    return emit(code, findings, summary, args.json)


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    try:
        args = build_parser().parse_args(argv)
    except UsageError:
        return 2
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    as_json = args.json
    if not (args.enable or os.environ.get(ENABLE_ENV) == "1"):
        return emit(
            2,
            [],
            "",
            as_json,
            f"check_site_numbers is off: set {ENABLE_ENV}=1 or pass --enable",
        )
    try:
        return run(args)
    except (InputError, UsageError) as err:
        return emit(2, [], "", as_json, str(err))
    except RecursionError:
        return emit(2, [], "", as_json, "input nested too deeply")
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
