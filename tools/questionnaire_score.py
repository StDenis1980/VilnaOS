#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Score SUS and UEQ-S questionnaires from an anonymised CSV (D286).

Reads a CSV of questionnaire answers that holds no personal data and reports,
for every respondent's questionnaire, the SUS score (0..100) or the UEQ-S
scale values (-3..+3), then summary statistics over the respondents: n, mean,
sample standard deviation (n-1), median, quartiles, IQR, minimum, maximum and
a two-sided confidence interval based on Student's t distribution. The t
critical value is computed in pure stdlib from the regularised incomplete
beta function (bisection on the inverse), so it is exact for every number of
degrees of freedom and every confidence level.

Scoring
-------
* SUS (Brooke, 1996): 10 items answered on a 1..5 scale. Odd items (positive
  statements) contribute x - 1, even items (negative statements) contribute
  5 - x. The sum of the ten contributions is multiplied by 2.5, which gives
  0..100.
* UEQ-S (Schrepp, Hinderks, Thomaschewski, 2017): 8 items answered on a 1..7
  scale, the negative term on the left, so the value x - 4 is in -3..+3.
  Items 1..4 form Pragmatic quality, items 5..8 Hedonic quality, and the
  overall value is the mean of all 8 items. The benchmark bands are those of
  the official Short_UEQ_Data_Analysis_Tool_V15 (sheet Benchmark): a band is
  chosen with strict ">" against the borders, as the tool does.

No personal data
----------------
Only questionnaire columns and a few anonymous tag columns (cohort, group,
session, session_tag, language, lang, wave) are accepted. A column whose name
looks personal (name, email, phone, ip, address, user_id ...), any other
unknown column, and any cell that looks like an e-mail address, a phone
number, an IP address or an IBAN make the tool refuse the whole file (exit
code 2). Tag columns are checked but never printed.

Honest "not enough data"
------------------------
* n = 0: no valid responses; nothing is computed.
* n = 1: the single value is shown; no standard deviation and no interval.
* 2 <= n < --min-n (default 5): descriptive statistics and the interval are
  shown, but the result is marked insufficient_data and the UEQ-S benchmark
  band is not given.
* The interval is reported raw and clamped to the scale ([0, 100] for SUS,
  [-3, +3] for UEQ-S).

The command line is behind an environment flag off by default:
    VILNA_QUESTIONNAIRE_SCORE=1 python3 tools/questionnaire_score.py answers.csv
    python3 tools/questionnaire_score.py --enable answers.csv

Exit codes:
    0  Scored, enough responses, no skipped rows.
    1  Not enough data (n < --min-n), some rows skipped as invalid, or
       --strict and a warning (for example a clamped interval).
    2  Feature flag disabled, bad arguments, personal data found, hostile or
       malformed CSV, or input/output error.
"""

from __future__ import annotations

import argparse
import csv
import gettext
import io
import json
import math
import os
import re
import stat
import statistics
import sys
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field

DOMAIN = "vilna-questionnaire-score"
ENV_FLAG = "VILNA_QUESTIONNAIRE_SCORE"

DEFAULT_MAX_BYTES = 5 * 1024 * 1024
HARD_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_ROWS = 100_000
HARD_MAX_ROWS = 1_000_000
MAX_COLUMNS = 64
MAX_FIELD_CHARS = 256
MAX_HEADER_CHARS = 64
DEFAULT_MIN_N = 5
DEFAULT_CONFIDENCE = 0.95
MIN_CONFIDENCE = 0.5
MAX_CONFIDENCE = 0.9999

EXIT_OK = 0
EXIT_ATTENTION = 1
EXIT_ERROR = 2

MODES = ("sus", "ueq-s", "auto")

SUS_ITEMS = 10
UEQ_ITEMS = 8
SUS_RANGE = (0.0, 100.0)
UEQ_RANGE = (-3.0, 3.0)

# UEQ-S benchmark borders from Short_UEQ_Data_Analysis_Tool_V15, sheet
# "Benchmark", rows 32..34: (below average, above average, good, excellent).
# Band = excellent if mean > b4, good if > b3, above average if > b2,
# below average if > b1, else bad (strict ">", as in the spreadsheet).
UEQS_BENCHMARK: dict[str, tuple[float, float, float, float]] = {
    "pragmatic": (0.72, 1.17, 1.55, 1.74),
    "hedonic": (0.35, 0.85, 1.20, 1.59),
    "overall": (0.59, 0.98, 1.31, 1.58),
}
BENCHMARK_BANDS = ("bad", "below average", "above average", "good", "excellent")

# Two-sided 95 % Student t critical values for df 1..100, rounded to 3
# decimals (standard textbook table). Used only to cross-check the computed
# values in the tests; the tool itself always computes the exact value.
T95_TABLE: tuple[float, ...] = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
    2.040, 2.037, 2.035, 2.032, 2.030, 2.028, 2.026, 2.024, 2.023, 2.021,
    2.020, 2.018, 2.017, 2.015, 2.014, 2.013, 2.012, 2.011, 2.010, 2.009,
    2.008, 2.007, 2.006, 2.005, 2.004, 2.003, 2.002, 2.002, 2.001, 2.000,
    2.000, 1.999, 1.998, 1.998, 1.997, 1.997, 1.996, 1.995, 1.995, 1.994,
    1.994, 1.993, 1.993, 1.993, 1.992, 1.992, 1.991, 1.991, 1.990, 1.990,
    1.990, 1.989, 1.989, 1.989, 1.988, 1.988, 1.988, 1.987, 1.987, 1.987,
    1.986, 1.986, 1.986, 1.986, 1.985, 1.985, 1.985, 1.984, 1.984, 1.984,
)  # fmt: skip

ANON_TAG_COLUMNS = frozenset(
    {"cohort", "group", "session", "session_tag", "language", "lang", "wave"}
)

# Column names that point at a person. Compared with the normalised header
# (lower case, separators turned into "_") and with its "_"-separated parts.
PII_HEADER_WORDS = frozenset(
    {
        "name", "names", "firstname", "lastname", "surname", "fullname", "nickname",
        "email", "mail", "e_mail", "phone", "telephone", "tel", "mobile", "cell",
        "ip", "ip_address", "ipaddress", "address", "street", "city", "postcode",
        "zip", "zipcode", "user", "user_id", "userid", "username", "login",
        "participant", "participant_id", "respondent", "respondent_id", "person",
        "person_id", "subject_id", "tester", "tester_id", "contact", "telegram",
        "whatsapp", "skype", "birthday", "birthdate", "birth_date", "dob",
        "passport", "dni", "nie", "iban", "account", "device_id", "mac",
        "hostname", "location", "gps", "latitude", "longitude", "comment",
        "comments", "notes", "feedback", "free_text", "signature", "gender",
        "age", "company", "employer", "school",
    }
)  # fmt: skip

_EMAIL_RE = re.compile(r"[^\s@]+@[^\s@]+")
_PHONE_RE = re.compile(r"(?:\+|\b00)\s?\d[\d\s().-]{6,}\d|\(\d{3}\)\s*\d{3}-\d{4}")
_IPV4_RE = re.compile(r"(?<![\d.])\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}(?![\d.])")
_IPV6_RE = re.compile(r"(?<![\w:])(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}(?![\w:])", re.I)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){2,8}(?:\s?[A-Z0-9]{1,4})?\b")
_INT_RE = re.compile(r"^[+-]?\d{1,3}(?:[.,]0+)?$")
_SUS_HEADER_RE = re.compile(r"^(?:sus_?|q|question_?|sus_q)(\d{1,2})$")
_UEQ_HEADER_RE = re.compile(r"^(?:ueq_?s?_?|ueqs_?|short_ueq_?)(\d{1,2})$")
_ITEM_HEADER_RE = re.compile(r"^item_?(\d{1,2})$")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
_FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")


class ToolError(Exception):
    """An error that ends the run with exit code 2."""


def _translator() -> gettext.NullTranslations:
    try:
        return gettext.translation(DOMAIN, fallback=True)
    except Exception:  # pragma: no cover - defensive
        return gettext.NullTranslations()


_ = _translator().gettext


# ------------------------------------------------------------------ safe reading


def read_input(path: str, max_bytes: int) -> bytes:
    """Read a regular file (or stdin for "-") without following symlinks."""
    if path == "-":
        data = sys.stdin.buffer.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ToolError(_("input is larger than {limit} bytes").format(limit=max_bytes))
        return data
    try:
        lst = os.lstat(path)
    except OSError as exc:
        raise ToolError(
            _("cannot read {path}: {reason}").format(path=_safe(path), reason=exc.strerror)
        ) from None
    if stat.S_ISLNK(lst.st_mode):
        raise ToolError(_("refusing symbolic link: {path}").format(path=_safe(path)))
    if not stat.S_ISREG(lst.st_mode):
        raise ToolError(_("not a regular file: {path}").format(path=_safe(path)))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise ToolError(
            _("cannot read {path}: {reason}").format(path=_safe(path), reason=exc.strerror)
        ) from None
    try:
        fst = os.fstat(fd)
        if not stat.S_ISREG(fst.st_mode):
            raise ToolError(_("not a regular file: {path}").format(path=_safe(path)))
        if fst.st_size > max_bytes:
            raise ToolError(_("input is larger than {limit} bytes").format(limit=max_bytes))
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, min(1 << 16, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > max_bytes:
                raise ToolError(_("input is larger than {limit} bytes").format(limit=max_bytes))
        return b"".join(chunks)
    except OSError as exc:
        raise ToolError(
            _("cannot read {path}: {reason}").format(path=_safe(path), reason=exc.strerror)
        ) from None
    finally:
        os.close(fd)


def decode_input(data: bytes) -> str:
    """Decode UTF-8 (a leading BOM is allowed); refuse NUL bytes and bad UTF-8."""
    if b"\x00" in data:
        raise ToolError(_("input contains NUL bytes"))
    if data.startswith((b"\xff\xfe", b"\xfe\xff", b"\x00\x00\xfe\xff")):
        raise ToolError(_("input is not UTF-8 (UTF-16/UTF-32 byte order mark)"))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ToolError(
            _("input is not valid UTF-8 (byte {offset})").format(offset=exc.start)
        ) from None
    if _CONTROL_RE.search(text):
        raise ToolError(_("input contains control characters"))
    return text


# ------------------------------------------------------------------ sanitising


def _safe(value: str, limit: int = 60) -> str:
    """Make text safe to print: no controls, no BiDi/invisible marks, no formula lead."""
    cleaned = []
    for ch in value:
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") and ch != " ":
            cleaned.append("?")
        else:
            cleaned.append(ch)
    out = "".join(cleaned)
    if len(out) > limit:
        out = out[:limit] + "..."
    if out.startswith(_FORMULA_LEAD):
        out = "'" + out
    return out


def normalise_header(name: str) -> str:
    """Lower-case a header and turn spaces, hyphens and dots into underscores."""
    text = unicodedata.normalize("NFKC", name)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    text = text.strip().lower()
    text = re.sub(r"[\s.\-]+", "_", text)
    return text.strip("_")


# ------------------------------------------------------------------ CSV parsing


def detect_delimiter(header_line: str) -> str:
    """Pick the delimiter (comma, semicolon or tab) that splits the header most."""
    best = ","
    best_count = 0
    for delim in (",", ";", "\t"):
        try:
            row = next(csv.reader([header_line], delimiter=delim))
        except csv.Error:
            continue
        count = len(row) - 1
        if count > best_count:
            best, best_count = delim, count
    return best


def parse_csv(text: str, max_rows: int) -> tuple[list[str], list[tuple[int, list[str]]], str]:
    """Return the header, the data rows with line numbers, and the delimiter."""
    if not text.strip():
        raise ToolError(_("input is empty"))
    first_line = text.splitlines()[0]
    delim = detect_delimiter(first_line)
    csv.field_size_limit(max(MAX_FIELD_CHARS * 4, 131072))
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delim, strict=True)
    rows: list[tuple[int, list[str]]] = []
    header: list[str] | None = None
    prev_line = 0
    try:
        for row in reader:
            line = prev_line + 1
            prev_line = reader.line_num
            if not row or all(not cell.strip() for cell in row):
                continue
            for cell in row:
                if len(cell) > MAX_FIELD_CHARS:
                    raise ToolError(
                        _("line {line}: a field is longer than {limit} characters").format(
                            line=line, limit=MAX_FIELD_CHARS
                        )
                    )
            if header is None:
                header = row
                if len(header) > MAX_COLUMNS:
                    raise ToolError(_("more than {limit} columns").format(limit=MAX_COLUMNS))
                continue
            if len(row) > MAX_COLUMNS:
                raise ToolError(
                    _("line {line}: more than {limit} columns").format(line=line, limit=MAX_COLUMNS)
                )
            rows.append((line, row))
            if len(rows) > max_rows:
                raise ToolError(_("more than {limit} data rows").format(limit=max_rows))
    except csv.Error as exc:
        raise ToolError(
            _("malformed CSV near line {line}: {reason}").format(
                line=reader.line_num, reason=_safe(str(exc))
            )
        ) from None
    if header is None:
        raise ToolError(_("input has no header row"))
    return header, rows, delim


# ------------------------------------------------------------------ columns


@dataclass
class Columns:
    sus: dict[int, int] = field(default_factory=dict)
    ueq: dict[int, int] = field(default_factory=dict)
    generic: dict[int, int] = field(default_factory=dict)
    tags: dict[str, int] = field(default_factory=dict)


def looks_like_pii_header(norm: str) -> bool:
    if norm in PII_HEADER_WORDS:
        return True
    parts = set(norm.split("_"))
    return bool(parts & PII_HEADER_WORDS)


def _item_number(norm: str, regex: re.Pattern[str]) -> int | None:
    m = regex.match(norm)
    return int(m.group(1)) if m else None


def classify_columns(header: Sequence[str], mode: str) -> tuple[Columns, list[str]]:
    """Map header cells to questionnaire items; refuse personal or unknown columns."""
    cols = Columns()
    names = [normalise_header(h) for h in header]
    if any(not n for n in names):
        raise ToolError(_("the header has an empty column name"))
    if any(len(h) > MAX_HEADER_CHARS for h in header):
        raise ToolError(
            _("a column name is longer than {limit} characters").format(limit=MAX_HEADER_CHARS)
        )
    seen: set[str] = set()
    for raw, norm in zip(header, names, strict=True):
        if norm in seen:
            raise ToolError(_("duplicate column name: {name}").format(name=_safe(raw)))
        seen.add(norm)
    for pos, (raw, norm) in enumerate(zip(header, names, strict=True)):
        if norm in ANON_TAG_COLUMNS:
            cols.tags[norm] = pos
            continue
        idx = _item_number(norm, _SUS_HEADER_RE)
        if idx is not None:
            if not 1 <= idx <= SUS_ITEMS or idx in cols.sus:
                raise ToolError(_("unknown or duplicate column: {name}").format(name=_safe(raw)))
            cols.sus[idx] = pos
            continue
        idx = _item_number(norm, _UEQ_HEADER_RE)
        if idx is not None:
            if not 1 <= idx <= UEQ_ITEMS or idx in cols.ueq:
                raise ToolError(_("unknown or duplicate column: {name}").format(name=_safe(raw)))
            cols.ueq[idx] = pos
            continue
        idx = _item_number(norm, _ITEM_HEADER_RE)
        if idx is not None:
            if not 1 <= idx <= SUS_ITEMS or idx in cols.generic:
                raise ToolError(_("unknown or duplicate column: {name}").format(name=_safe(raw)))
            cols.generic[idx] = pos
            continue
        if looks_like_pii_header(norm) or _pii_kind(raw):
            raise ToolError(
                _("refusing personal data: column {name} looks personal").format(name=_safe(raw))
            )
        raise ToolError(
            _(
                "unknown column: {name}; only questionnaire items and anonymous "
                "tags ({tags}) are allowed"
            ).format(name=_safe(raw), tags=", ".join(sorted(ANON_TAG_COLUMNS)))
        )
    questionnaires = _assign_generic(cols, mode)
    return cols, questionnaires


def _assign_generic(cols: Columns, mode: str) -> list[str]:
    """Decide which questionnaires are present and check that items are complete."""
    have_sus = bool(cols.sus)
    have_ueq = bool(cols.ueq)
    generic = set(cols.generic)
    if generic:
        if have_sus and have_ueq:
            raise ToolError(_("generic item columns next to both SUS and UEQ-S columns"))
        if mode == "sus" or (mode == "auto" and not have_sus and (have_ueq or max(generic) > 8)):
            if have_sus:
                raise ToolError(_("generic item columns mixed with SUS columns"))
            cols.sus, have_sus = dict(cols.generic), True
        elif mode == "ueq-s" or (
            mode == "auto" and not have_ueq and (have_sus or len(generic) == 8)
        ):
            if have_ueq:
                raise ToolError(_("generic item columns mixed with UEQ-S columns"))
            cols.ueq, have_ueq = dict(cols.generic), True
        else:
            raise ToolError(_("cannot tell whether the item columns are SUS or UEQ-S; use --mode"))
        cols.generic = {}
    if mode == "sus":
        if not have_sus:
            raise ToolError(_("no SUS columns found"))
        wanted = ["sus"]
    elif mode == "ueq-s":
        if not have_ueq:
            raise ToolError(_("no UEQ-S columns found"))
        wanted = ["ueq-s"]
    else:
        wanted = [q for q, have in (("sus", have_sus), ("ueq-s", have_ueq)) if have]
        if not wanted:
            raise ToolError(_("no questionnaire columns found"))
    if "sus" in wanted and set(cols.sus) != set(range(1, SUS_ITEMS + 1)):
        missing = sorted(set(range(1, SUS_ITEMS + 1)) - set(cols.sus))
        raise ToolError(
            _("SUS needs items 1..10; missing: {items}").format(
                items=", ".join(str(i) for i in missing)
            )
        )
    if "ueq-s" in wanted and set(cols.ueq) != set(range(1, UEQ_ITEMS + 1)):
        missing = sorted(set(range(1, UEQ_ITEMS + 1)) - set(cols.ueq))
        raise ToolError(
            _("UEQ-S needs items 1..8; missing: {items}").format(
                items=", ".join(str(i) for i in missing)
            )
        )
    return wanted


# ------------------------------------------------------------------ personal data in values


def _pii_kind(value: str) -> str | None:
    text = unicodedata.normalize("NFKC", value)
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    if "@" in text and _EMAIL_RE.search(text):
        return "e-mail address"
    if _PHONE_RE.search(text):
        return "phone number"
    if _IPV4_RE.search(text) or (":" in text and _IPV6_RE.search(text)):
        return "IP address"
    if _IBAN_RE.search(text.upper()):
        return "IBAN"
    return None


def check_values_for_pii(rows: Sequence[tuple[int, list[str]]], item_positions: set[int]) -> None:
    """Refuse the file if any cell outside the answers looks like personal data."""
    for line, row in rows:
        for pos, cell in enumerate(row):
            value = cell.strip()
            if not value:
                continue
            if pos in item_positions and _INT_RE.match(value):
                continue
            kind = _pii_kind(value)
            if kind:
                raise ToolError(
                    _(
                        "refusing personal data: line {line} contains what looks like a {kind}"
                    ).format(line=line, kind=_(kind))
                )


# ------------------------------------------------------------------ answers


def parse_answer(cell: str, low: int, high: int) -> tuple[int | None, str | None]:
    value = cell.strip()
    if not value:
        return None, "missing answer"
    lowered = value.lower()
    if lowered in {"nan", "+nan", "-nan", "inf", "+inf", "-inf", "infinity", "-infinity"}:
        return None, "not a number on the scale"
    if not _INT_RE.match(value):
        return None, "not an integer"
    digits = re.split(r"[.,]", value.lstrip("+-"))[0]
    number = int(digits)
    if value.startswith("-"):
        number = -number
    if number < low or number > high:
        return None, "outside the scale"
    return number, None


def sus_score(answers: Sequence[int]) -> float:
    total = 0
    for i, x in enumerate(answers, start=1):
        total += (x - 1) if i % 2 == 1 else (5 - x)
    return total * 2.5


def ueqs_scores(answers: Sequence[int]) -> tuple[float, float, float]:
    shifted = [x - 4 for x in answers]
    pragmatic = sum(shifted[:4]) / 4
    hedonic = sum(shifted[4:]) / 4
    overall = sum(shifted) / 8
    return pragmatic, hedonic, overall


def benchmark_band(scale: str, mean: float) -> str:
    borders = UEQS_BENCHMARK[scale]
    band = BENCHMARK_BANDS[0]
    for border, name in zip(borders, BENCHMARK_BANDS[1:], strict=True):
        if mean > border:
            band = name
    return band


# ------------------------------------------------------------------ statistics


def _betacf(a: float, b: float, x: float) -> float:
    max_iter = 500
    eps = 3e-16
    fpmin = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            return h
    raise ToolError(_("internal error: incomplete beta did not converge"))


def regularised_beta(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    ln_bt = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    )
    bt = math.exp(ln_bt)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def student_t_critical(df: int, confidence: float) -> float:
    """Two-sided critical value t such that P(|T| > t) = 1 - confidence."""
    if df < 1:
        raise ValueError("df must be >= 1")
    alpha = 1.0 - confidence
    a, b = df / 2.0, 0.5
    lo, hi = 0.0, 1.0
    for _step in range(200):
        mid = (lo + hi) / 2.0
        if regularised_beta(a, b, mid) < alpha:
            lo = mid
        else:
            hi = mid
    x = (lo + hi) / 2.0
    return math.sqrt(df * (1.0 - x) / x)


def summarise(
    values: Sequence[float],
    confidence: float,
    min_n: int,
    scale: tuple[float, float],
) -> dict[str, object]:
    n = len(values)
    low, high = scale
    out: dict[str, object] = {
        "n": n,
        "mean": None,
        "sd": None,
        "median": None,
        "q1": None,
        "q3": None,
        "iqr": None,
        "min": None,
        "max": None,
        "confidence": confidence,
        "t_critical": None,
        "df": None,
        "ci_low": None,
        "ci_high": None,
        "ci_low_clamped": None,
        "ci_high_clamped": None,
        "ci_clamped": False,
        "insufficient_data": True,
        "note": None,
    }
    if n == 0:
        out["note"] = _("no valid responses")
        return out
    ordered = sorted(values)
    out["mean"] = statistics.fmean(values)
    out["median"] = statistics.median(values)
    out["min"] = ordered[0]
    out["max"] = ordered[-1]
    if n == 1:
        out["note"] = _("too few responses: one response, no standard deviation or interval")
        return out
    q1, _q2, q3 = statistics.quantiles(values, n=4, method="inclusive")
    out["q1"], out["q3"], out["iqr"] = q1, q3, q3 - q1
    sd = statistics.stdev(values)
    out["sd"] = sd
    df = n - 1
    tcrit = student_t_critical(df, confidence)
    half = tcrit * sd / math.sqrt(n)
    mean = float(out["mean"])  # type: ignore[arg-type]
    ci_low, ci_high = mean - half, mean + half
    out["df"] = df
    out["t_critical"] = tcrit
    out["ci_low"], out["ci_high"] = ci_low, ci_high
    clamped_low, clamped_high = max(ci_low, low), min(ci_high, high)
    out["ci_low_clamped"], out["ci_high_clamped"] = clamped_low, clamped_high
    out["ci_clamped"] = clamped_low != ci_low or clamped_high != ci_high
    if n < min_n:
        out["note"] = _(
            "not enough data: {n} responses, fewer than --min-n {min_n}; "
            "do not draw conclusions from this sample"
        ).format(n=n, min_n=min_n)
        return out
    out["insufficient_data"] = False
    return out


# ------------------------------------------------------------------ scoring a file


@dataclass
class Options:
    mode: str = "auto"
    min_n: int = DEFAULT_MIN_N
    confidence: float = DEFAULT_CONFIDENCE
    max_rows: int = DEFAULT_MAX_ROWS


def score_text(text: str, opts: Options) -> dict[str, object]:
    header, rows, delim = parse_csv(text, opts.max_rows)
    cols, questionnaires = classify_columns(header, opts.mode)
    item_positions = set(cols.sus.values()) | set(cols.ueq.values())
    check_values_for_pii(rows, item_positions)

    skipped: list[dict[str, object]] = []
    sus_values: list[float] = []
    ueq_values: dict[str, list[float]] = {"pragmatic": [], "hedonic": [], "overall": []}
    width = len(header)
    for line, row in rows:
        if len(row) != width:
            skipped.append({"line": line, "reason": _("wrong number of fields")})
            continue
        reasons: list[str] = []
        sus_answers: list[int] = []
        ueq_answers: list[int] = []
        if "sus" in questionnaires:
            for idx in range(1, SUS_ITEMS + 1):
                val, why = parse_answer(row[cols.sus[idx]], 1, 5)
                if val is None:
                    reasons.append(_("SUS item {item}: {why}").format(item=idx, why=_(why or "")))
                else:
                    sus_answers.append(val)
        if "ueq-s" in questionnaires:
            for idx in range(1, UEQ_ITEMS + 1):
                val, why = parse_answer(row[cols.ueq[idx]], 1, 7)
                if val is None:
                    reasons.append(_("UEQ-S item {item}: {why}").format(item=idx, why=_(why or "")))
                else:
                    ueq_answers.append(val)
        if reasons:
            skipped.append({"line": line, "reason": "; ".join(reasons)})
            continue
        if "sus" in questionnaires:
            sus_values.append(sus_score(sus_answers))
        if "ueq-s" in questionnaires:
            p, h, o = ueqs_scores(ueq_answers)
            ueq_values["pragmatic"].append(p)
            ueq_values["hedonic"].append(h)
            ueq_values["overall"].append(o)

    warnings: list[str] = []
    result: dict[str, object] = {
        "delimiter": {"\t": "tab"}.get(delim, delim),
        "rows_read": len(rows),
        "rows_skipped": len(skipped),
        "skipped": skipped,
        "min_n": opts.min_n,
        "confidence": opts.confidence,
        "questionnaires": {},
        "warnings": warnings,
    }
    q_out: dict[str, object] = {}
    insufficient = False
    if "sus" in questionnaires:
        stats = summarise(sus_values, opts.confidence, opts.min_n, SUS_RANGE)
        insufficient |= bool(stats["insufficient_data"])
        if stats["ci_clamped"]:
            warnings.append(_("SUS: the confidence interval extends outside 0..100 and is clamped"))
        q_out["sus"] = {"scale": [0, 100], "score": stats}
    if "ueq-s" in questionnaires:
        scales: dict[str, object] = {}
        for name in ("pragmatic", "hedonic", "overall"):
            stats = summarise(ueq_values[name], opts.confidence, opts.min_n, UEQ_RANGE)
            insufficient |= bool(stats["insufficient_data"])
            if stats["ci_clamped"]:
                warnings.append(
                    _(
                        "UEQ-S {scale}: the confidence interval extends outside -3..+3 "
                        "and is clamped"
                    ).format(scale=name)
                )
            band = None
            if not stats["insufficient_data"]:
                band = benchmark_band(name, float(stats["mean"]))  # type: ignore[arg-type]
            scales[name] = {"stats": stats, "benchmark": band}
        q_out["ueq-s"] = {
            "scale": [-3, 3],
            "scales": scales,
            "benchmark_source": "Short_UEQ_Data_Analysis_Tool_V15, sheet Benchmark",
        }
    result["questionnaires"] = q_out
    result["insufficient_data"] = insufficient
    return result


# ------------------------------------------------------------------ output


def _fmt(value: object, digits: int = 3) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _stats_lines(label: str, s: dict[str, object], confidence: float) -> list[str]:
    pct = f"{confidence * 100:g}%"
    keys = ("mean", "sd", "median", "q1", "q3", "iqr", "min", "max")
    lines = [f"{label}: n={s['n']}"]
    lines.append(
        "  mean={mean}  sd={sd}  median={median}  q1={q1}  q3={q3}  iqr={iqr}  "
        "min={min}  max={max}".format(**{k: _fmt(s[k]) for k in keys})
    )
    if s["ci_low"] is not None:
        line = (
            f"  {pct} CI: [{_fmt(s['ci_low'])}, {_fmt(s['ci_high'])}]"
            f"  (t={_fmt(s['t_critical'])}, df={s['df']})"
        )
        if s["ci_clamped"]:
            line += (
                f"  clamped to scale: [{_fmt(s['ci_low_clamped'])}, {_fmt(s['ci_high_clamped'])}]"
            )
        lines.append(line)
    if s["note"]:
        lines.append(f"  note: {s['note']}")
    return lines


def render_text(result: dict[str, object]) -> str:
    lines = [
        _("Questionnaire scores (rows read: {read}, skipped: {skipped})").format(
            read=result["rows_read"], skipped=result["rows_skipped"]
        )
    ]
    qs = result["questionnaires"]
    assert isinstance(qs, dict)
    conf = float(result["confidence"])  # type: ignore[arg-type]
    if "sus" in qs:
        lines.extend(_stats_lines("SUS (0..100)", qs["sus"]["score"], conf))
    if "ueq-s" in qs:
        for name, entry in qs["ueq-s"]["scales"].items():
            lines.extend(_stats_lines(f"UEQ-S {name} (-3..+3)", entry["stats"], conf))
            if entry["benchmark"]:
                lines.append(f"  benchmark: {entry['benchmark']}")
            elif entry["stats"]["n"]:
                lines.append("  benchmark: not given (not enough data)")
    skipped = result["skipped"]
    assert isinstance(skipped, list)
    for item in skipped[:50]:
        lines.append(
            _("skipped line {line}: {reason}").format(
                line=item["line"], reason=_safe(str(item["reason"]), 200)
            )
        )
    if len(skipped) > 50:
        lines.append(_("... and {more} more skipped lines").format(more=len(skipped) - 50))
    for warning in result["warnings"]:  # type: ignore[union-attr]
        lines.append(_("warning: {text}").format(text=warning))
    if result["insufficient_data"]:
        lines.append(_("result: not enough data"))
    return "\n".join(lines) + "\n"


def _round_json(obj: object) -> object:
    if isinstance(obj, float):
        return round(obj, 6)
    if isinstance(obj, dict):
        return {k: _round_json(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round_json(v) for v in obj]
    return obj


# ------------------------------------------------------------------ CLI


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {_safe(message, 200)}", file=sys.stderr)
        raise SystemExit(EXIT_ERROR)


def build_parser() -> Parser:
    p = Parser(
        prog="questionnaire_score.py",
        description=_(
            "Score SUS and UEQ-S questionnaires from an anonymised CSV without personal data."
        ),
    )
    p.add_argument("csv", nargs="?", help=_("CSV file with the answers, or - for stdin"))
    p.add_argument("--enable", action="store_true", help=_("enable the tool (or set the flag)"))
    p.add_argument("--mode", choices=MODES, default="auto", help=_("which questionnaire to score"))
    p.add_argument("--json", action="store_true", help=_("print a JSON report"))
    p.add_argument(
        "--min-n",
        type=int,
        default=DEFAULT_MIN_N,
        help=_("fewer valid responses than this means 'not enough data' (default 5)"),
    )
    p.add_argument(
        "--confidence",
        type=float,
        default=DEFAULT_CONFIDENCE,
        help=_("confidence level, 0.5..0.9999 or 50..99.99 (default 0.95)"),
    )
    p.add_argument("--strict", action="store_true", help=_("exit 1 on warnings too"))
    p.add_argument(
        "--max-bytes",
        type=int,
        default=DEFAULT_MAX_BYTES,
        help=_("largest input size in bytes (default 5242880)"),
    )
    p.add_argument(
        "--max-rows",
        type=int,
        default=DEFAULT_MAX_ROWS,
        help=_("largest number of data rows (default 100000)"),
    )
    return p


def _enabled(args: argparse.Namespace) -> bool:
    return bool(args.enable) or os.environ.get(ENV_FLAG, "") == "1"


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not _enabled(args):
        print(
            _("questionnaire_score is disabled; set {flag}=1 or pass --enable").format(
                flag=ENV_FLAG
            ),
            file=sys.stderr,
        )
        return EXIT_ERROR
    try:
        if args.csv is None:
            raise ToolError(_("no input file given"))
        if args.min_n < 1:
            raise ToolError(_("--min-n must be at least 1"))
        conf = args.confidence
        if 1.0 < conf < 100.0:
            conf = conf / 100.0
        if not (MIN_CONFIDENCE <= conf <= MAX_CONFIDENCE) or math.isnan(conf):
            raise ToolError(_("--confidence must be between 0.5 and 0.9999 (or 50 and 99.99)"))
        if not (1 <= args.max_bytes <= HARD_MAX_BYTES):
            raise ToolError(
                _("--max-bytes must be between 1 and {limit}").format(limit=HARD_MAX_BYTES)
            )
        if not (1 <= args.max_rows <= HARD_MAX_ROWS):
            raise ToolError(
                _("--max-rows must be between 1 and {limit}").format(limit=HARD_MAX_ROWS)
            )
        data = read_input(args.csv, args.max_bytes)
        text = decode_input(data)
        opts = Options(mode=args.mode, min_n=args.min_n, confidence=conf, max_rows=args.max_rows)
        result = score_text(text, opts)
    except ToolError as exc:
        print(_("error: {message}").format(message=str(exc)), file=sys.stderr)
        return EXIT_ERROR
    except BrokenPipeError:  # pragma: no cover
        return EXIT_ERROR

    if args.json:
        sys.stdout.write(
            json.dumps(_round_json(result), indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        )
    else:
        sys.stdout.write(render_text(result))
    attention = bool(result["insufficient_data"]) or bool(result["rows_skipped"])
    if args.strict and result["warnings"]:
        attention = True
    return EXIT_ATTENTION if attention else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
