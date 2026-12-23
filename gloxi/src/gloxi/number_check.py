# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-check numbers, monetary amounts, dates and percentages in an answer.

Deterministic, offline, stdlib-only check without a model. It extracts numeric
claims from an assistant's answer and verifies them against trusted sources
(the person's query and tool results from this turn), handling ''uk'', ''en'',
''es'' and ''de'' number and date formats.

New behaviour is gated behind :data:'FLAG_ENV' (''GLOXI_NUMBER_CHECK''), off by
default. The answer is never rewritten by a model; :func:'annotate' only appends
a short localized note listing ungrounded values.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import sys
import unicodedata
from bisect import bisect_left, insort
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

# Off by default; set GLOXI_NUMBER_CHECK=1 (or --enable on CLI) to activate.
FLAG_ENV = "GLOXI_NUMBER_CHECK"

# Safety limits on untrusted text and structured payloads.
MAX_ANSWER_CHARS = 200_000
MAX_SOURCE_CHARS = 500_000
MAX_TOKENS = 2_000
MAX_JSON_DEPTH = 32
MAX_CLI_INPUT_BYTES = 1_000_000

# Issue kinds (compatible with gloxi.answer_check.Issue conventions).
UNGROUNDED_NUMBER = "ungrounded_number"
UNGROUNDED_MONEY = "ungrounded_money"
UNGROUNDED_DATE = "ungrounded_date"
UNGROUNDED_PERCENT = "ungrounded_percent"

# Built-in localized warning templates (append-only, never rewrites the answer).
_NOTE_TEMPLATES: dict[str, str] = {
    "en": "Note: these values did not appear in the source data: {what}.",
    "uk": "Примітка: цих значень не було у вихідних даних: {what}.",
    "es": "Nota: estos valores no aparecían en los datos de origen: {what}.",
    "de": "Hinweis: Diese Werte kamen in den Quelldaten nicht vor: {what}.",
}

_TRUTHY = frozenset({"1", "true", "yes", "on"})

# Canonical currency codes mapped from symbols, abbreviations and ISO codes.
_CURRENCY_MAP: dict[str, str] = {
    "€": "EUR",
    "eur": "EUR",
    "$": "USD",
    "usd": "USD",
    "₴": "UAH",
    "uah": "UAH",
    "грн": "UAH",
    "грн.": "UAH",
    "£": "GBP",
    "gbp": "GBP",
    "zł": "PLN",
    "pln": "PLN",
    "chf": "CHF",
}

_ISO_CURRENCIES = frozenset({"EUR", "USD", "UAH", "GBP", "PLN", "CHF"})

# Localized month names and common abbreviations for uk, en, es, de.
_MONTH_NAMES: dict[str, int] = {
    # English
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
    # Ukrainian (nominative, genitive, common abbreviations)
    "січень": 1,
    "січня": 1,
    "січ": 1,
    "лютий": 2,
    "лютого": 2,
    "лют": 2,
    "березень": 3,
    "березня": 3,
    "бер": 3,
    "квітень": 4,
    "квітня": 4,
    "кві": 4,
    "квіт": 4,
    "травень": 5,
    "травня": 5,
    "тра": 5,
    "трав": 5,
    "червень": 6,
    "червня": 6,
    "чер": 6,
    "черв": 6,
    "липень": 7,
    "липня": 7,
    "лип": 7,
    "серпень": 8,
    "серпня": 8,
    "сер": 8,
    "серп": 8,
    "вересень": 9,
    "вересня": 9,
    "вер": 9,
    "жовтень": 10,
    "жовтня": 10,
    "жов": 10,
    "жовт": 10,
    "листопад": 11,
    "листопада": 11,
    "лис": 11,
    "лист": 11,
    "грудень": 12,
    "грудня": 12,
    "гру": 12,
    "груд": 12,
    # Spanish
    "enero": 1,
    "ene": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "abr": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "ago": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
    "dic": 12,
    # German
    "januar": 1,
    "jänner": 1,
    "februar": 2,
    "märz": 3,
    "mär": 3,
    "maerz": 3,
    "mai": 5,
    "juni": 6,
    "juli": 7,
    "oktober": 10,
    "okt": 10,
    "dezember": 12,
    "dez": 12,
}

# Pre-sorted longest-first alternation for month names (strictly literal, linear-time).
_MONTH_ALT = "|".join(re.escape(k) for k in sorted(_MONTH_NAMES, key=len, reverse=True))

# Non-factual regions to skip before extracting numbers.
_URL_RE = re.compile(r"https?://[^\s<>()\[\]{}\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,128}\.[A-Za-z]{2,24}"
)
_HYPHEN_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_\u0400-\u04FF])[A-Za-z\u0400-\u04FF]{1,20}-\d{1,6}(?![A-Za-z0-9_\u0400-\u04FF])"
)
_PLACEHOLDER_RE = re.compile(r"<[A-Z][A-Z0-9_]{1,30}>")
_LIST_INDEX_RE = re.compile(r"(?m)^[ \t]{0,8}(\d{1,3})[.)](?=[ \t]+\S)")

# Date patterns (linear-time, bounded quantifiers, no nested repetition).
_ISO_DATE_RE = re.compile(r"(?<![A-Za-z0-9_])(\d{4})-(\d{2})-(\d{2})(?![A-Za-z0-9_])")
_DMY_DATE_RE = re.compile(r"(?<![A-Za-z0-9_])(\d{1,2})([./-])(\d{1,2})\2(\d{4})(?![A-Za-z0-9_])")
# Day + month [+ year]: "22 грудня 2026", "22. Dezember 2026", "22 de diciembre de 2026"
_DAY_MONTH_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(\d{{1,2}})\.?(?:\s+de)?\s+({_MONTH_ALT})\.?"
    r"(?:(?:\s+de|\s*,)?\s+(\d{4}))?(?![A-Za-z0-9_\u0400-\u04FF])",
    re.IGNORECASE,
)
# Month + day [, year]: "December 22, 2026", "Dec 22 2026", "December 22"
_MONTH_DAY_RE = re.compile(
    rf"(?<![A-Za-z0-9_\u0400-\u04FF])({_MONTH_ALT})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?"
    r"(?:(?:\s*,\s*|\s+)(\d{4}))?(?![A-Za-z0-9_])",
    re.IGNORECASE,
)

# Core numeric body: strictly linear, supports space/NBSP/dot/comma grouping & decimals.
# Bounded digit counts avoid pathological backtracking on adversarial inputs.
_NUM_BODY = (
    r"\d{1,15}"
    r"(?:"
    r"(?:[ \u00a0\u202f]\d{3}){1,5}(?:[.,]\d{1,10})?"
    r"|(?:[.,]\d{1,15}){1,5}"
    r")?"
)

# Currency prefix/suffix regexes.
_CURR_PREFIX_SYM = r"[€$₴£]"
_CURR_PREFIX_CODE = r"(?:EUR|USD|UAH|GBP|PLN|CHF)"
_CURR_SUFFIX = r"(?:[€$₴£]|zł|EUR|USD|UAH|GBP|PLN|CHF|грн\.?)"

_MONEY_PREFIX_RE = re.compile(
    rf"(?<![A-Za-z0-9_\u0400-\u04FF])"
    rf"(?P<sign1>[-−+])?"
    rf"(?:(?P<sym>{_CURR_PREFIX_SYM})[ \t\u00a0\u202f]{{0,2}}"
    rf"|(?P<code>{_CURR_PREFIX_CODE})[ \t\u00a0\u202f]{{1,2}})"
    rf"(?P<sign2>[-−+])?[ \t]?"
    rf"(?P<num>{_NUM_BODY})"
    rf"(?![A-Za-z0-9_\u0400-\u04FF])",
)

_MONEY_SUFFIX_RE = re.compile(
    rf"(?<![A-Za-z0-9_\u0400-\u04FF])"
    rf"(?P<sign>[-−+])?"
    rf"(?P<num>{_NUM_BODY})"
    rf"[ \t\u00a0\u202f]*"
    rf"(?P<curr>{_CURR_SUFFIX})"
    rf"(?![A-Za-z0-9_\u0400-\u04FF])",
)

_PERCENT_RE = re.compile(
    rf"(?<![A-Za-z0-9_\u0400-\u04FF])"
    rf"(?P<sign>[-−+])?"
    rf"(?P<num>{_NUM_BODY})"
    rf"[ \t\u00a0\u202f]*%",
)

_PLAIN_NUM_RE = re.compile(
    rf"(?<![A-Za-z0-9_\u0400-\u04FF])"
    rf"(?P<sign>[-−+])?"
    rf"(?P<num>{_NUM_BODY})"
    rf"(?P<ord>(?:st|nd|rd|th|[ºª]|-(?:й|ша|га|тє|та|тий|ма|ме|го|му))?)"
    rf"(?![A-Za-z0-9_\u0400-\u04FF])",
    re.IGNORECASE,
)

# Characters stripped when sanitizing untrusted strings for display or parsing.
_BIDI_AND_INVISIBLE = frozenset(
    "\u200b\u200c\u200d\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e"
    "\u2060\u2066\u2067\u2068\u2069"
    "\ufeff"
)


@dataclass(frozen=True)
class NumericToken:
    """One extracted numeric claim (date, money, percentage or plain number)."""

    kind: str  # "date" | "money" | "percent" | "number"
    raw: str
    canonical: str
    value: Decimal | None = None
    currency: str | None = None
    span: tuple[int, int] = (0, 0)
    alt_values: tuple[Decimal, ...] = ()
    alt_canonicals: tuple[str, ...] = ()


@dataclass(frozen=True)
class NumberFinding:
    """One ungrounded numeric claim found in an assistant answer."""

    kind: str  # UNGROUNDED_NUMBER | UNGROUNDED_MONEY | UNGROUNDED_DATE | UNGROUNDED_PERCENT
    raw: str
    canonical: str
    span: tuple[int, int]
    reason: str = "not_in_sources"


@dataclass(frozen=True)
class NumberCheckResult:
    """Result of cross-checking numeric claims in an answer against sources."""

    findings: tuple[NumberFinding, ...]
    checked_count: int
    grounded_count: int
    truncated: bool = False
    annotated: str | None = None

    @property
    def ok(self) -> bool:
        return not self.findings

    @property
    def ungrounded(self) -> tuple[str, ...]:
        return tuple(f.raw for f in self.findings)


def enabled(env: Mapping[str, str] | None = None) -> bool:
    """Whether number checking is active (off by default)."""
    mapping = os.environ if env is None else env
    raw = mapping.get(FLAG_ENV)
    if not isinstance(raw, str):
        return False
    return raw.strip().casefold() in _TRUTHY


def _canonical_lang(lang: str) -> str:
    if not isinstance(lang, str) or not lang.strip():
        return "en"
    base = lang.strip().lower().split("@")[0].split(".")[0].split("_")[0].split("-")[0]
    return base if base in {"uk", "en", "es", "de"} else "en"


def sanitize_text(text: str) -> str:
    """Strip control and BiDi override characters while keeping normal whitespace."""
    if not isinstance(text, str):
        return ""
    out: list[str] = []
    for ch in text:
        if ch in _BIDI_AND_INVISIBLE:
            continue
        if ch in ("\n", "\r", "\t"):
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf"):
            continue
        out.append(ch)
    return "".join(out)


def _clean_for_extraction(text: str) -> tuple[str, bool]:
    """Normalize text for safe extraction, enforcing MAX_ANSWER_CHARS."""
    truncated = len(text) > MAX_ANSWER_CHARS
    chunk = text[:MAX_ANSWER_CHARS]
    return sanitize_text(chunk), truncated


def _overlaps(span: tuple[int, int], used: list[tuple[int, int]]) -> bool:
    start, end = span
    idx = bisect_left(used, (start, end))
    if idx > 0 and used[idx - 1][1] > start:
        return True
    return idx < len(used) and used[idx][0] < end


def _normalize_currency(raw: str) -> str | None:
    key = raw.strip().casefold()
    if key in _CURRENCY_MAP:
        return _CURRENCY_MAP[key]
    upper = raw.strip().upper()
    if upper in _ISO_CURRENCIES:
        return upper
    return None


def _is_valid_date(year: int, month: int, day: int) -> bool:
    try:
        datetime.date(year, month, day)
    except ValueError:
        return False
    return 1 <= year <= 9999


def _parse_number(raw_num: str, sign: str, lang: str) -> tuple[Decimal | None, tuple[Decimal, ...]]:
    """Parse a localized number string into a primary Decimal and optional alternates.

    Handles uk (space thousands, comma decimal), de/es (dot or space thousands,
    comma decimal) and en (comma thousands, dot decimal).
    """
    text = raw_num.strip()
    if not text:
        return None, ()

    neg = sign in ("-", "−")
    has_space_sep = any(c in text for c in (" ", "\u00a0", "\u202f"))
    compact = text.replace(" ", "").replace("\u00a0", "").replace("\u202f", "")

    dots = compact.count(".")
    commas = compact.count(",")
    alts: list[Decimal] = []

    def _to_dec(s: str) -> Decimal | None:
        try:
            d = Decimal(s)
        except InvalidOperation:
            return None
        if not d.is_finite():
            return None
        return -d if neg and d != 0 else (Decimal("0") if d == 0 else d)

    if dots == 0 and commas == 0:
        return _to_dec(compact), ()

    if dots > 0 and commas > 0:
        # Both separators present: whichever comes last is the decimal separator.
        if compact.rfind(",") > compact.rfind("."):
            parts = compact.split(",")
            if len(parts) != 2:
                return None, ()
            int_part = parts[0].replace(".", "")
            return _to_dec(f"{int_part}.{parts[1]}"), ()
        parts = compact.split(".")
        if len(parts) != 2:
            return None, ()
        int_part = parts[0].replace(",", "")
        return _to_dec(f"{int_part}.{parts[1]}"), ()

    sep = "." if dots > 0 else ","
    count = dots if dots > 0 else commas
    parts = compact.split(sep)

    if count > 1:
        # Multiple identical separators: valid only as thousands grouping (e.g. 1.234.567).
        if all(len(p) == 3 for p in parts[1:]) and 1 <= len(parts[0]) <= 3:
            return _to_dec("".join(parts)), ()
        return None, ()

    # Exactly one separator (either '.' or ',').
    left, right = parts[0], parts[1]
    if has_space_sep:
        return _to_dec(f"{left}.{right}"), ()

    if len(right) != 3 or len(left) > 3 or (len(left) > 1 and left.startswith("0")):
        return _to_dec(f"{left}.{right}"), ()

    # Ambiguous single separator with exactly 3 digits on the right (e.g. 1,200 or 1.200).
    if sep == ",":
        if lang == "en":
            primary = _to_dec(f"{left}{right}")
            alt = _to_dec(f"{left}.{right}")
        else:
            primary = _to_dec(f"{left}.{right}")
            alt = _to_dec(f"{left}{right}")
    else:  # sep == "."
        if lang in ("de", "es"):
            primary = _to_dec(f"{left}{right}")
            alt = _to_dec(f"{left}.{right}")
        else:
            primary = _to_dec(f"{left}.{right}")
            alt = _to_dec(f"{left}{right}")

    if alt is not None and alt != primary:
        alts.append(alt)
    return primary, tuple(alts)


def _sign_is_attached_to_word(text: str, sign_pos: int) -> bool:
    """Return True if a '-' at sign_pos is a word hyphen or range dash, not a minus."""
    if sign_pos <= 0:
        return False
    return text[sign_pos - 1].isalnum()


def _format_decimal(value: Decimal) -> str:
    norm = value.normalize()
    text = format(norm, "f")
    return "0" if text == "-0" else text


def extract_tokens(
    text: str,
    *,
    lang: str = "en",
    max_tokens: int = MAX_TOKENS,
) -> tuple[list[NumericToken], bool]:
    """Extract normalized dates, monetary amounts, percentages and plain numbers.

    Returns (tokens, truncated) where truncated is True if the input exceeded
    MAX_ANSWER_CHARS or the token count hit max_tokens.
    """
    cleaned, truncated = _clean_for_extraction(text)
    locale = _canonical_lang(lang)
    used: list[tuple[int, int]] = []
    tokens: list[NumericToken] = []

    def _add(tok: NumericToken) -> bool:
        nonlocal truncated
        if len(tokens) >= max_tokens:
            truncated = True
            return False
        tokens.append(tok)
        insort(used, tok.span)
        return True

    # 1. Claim non-factual spans: URLs, emails, placeholders, hyphenated IDs, list indices.
    if "://" in cleaned:
        for m in _URL_RE.finditer(cleaned):
            insort(used, m.span())
    if "@" in cleaned:
        for m in _EMAIL_RE.finditer(cleaned):
            insort(used, m.span())
    if "<" in cleaned:
        for m in _PLACEHOLDER_RE.finditer(cleaned):
            insort(used, m.span())
    if "-" in cleaned:
        for m in _HYPHEN_ID_RE.finditer(cleaned):
            insort(used, m.span())
    for m in _LIST_INDEX_RE.finditer(cleaned):
        insort(used, m.span(1))

    # 2. ISO dates: YYYY-MM-DD.
    for m in _ISO_DATE_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if _is_valid_date(y, mo, d):
            canon = f"{y:04d}-{mo:02d}-{d:02d}"
            if not _add(NumericToken("date", m.group(0), canon, span=span)):
                return tokens, truncated

    # 3. Localized numeric dates: DD.MM.YYYY, DD/MM/YYYY, DD-MM-YYYY (and MM/DD/YYYY).
    for m in _DMY_DATE_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        a, sep, b, y = int(m.group(1)), m.group(2), int(m.group(3)), int(m.group(4))
        alts: list[str] = []
        canon: str | None = None
        if sep == "/" and locale == "en":
            if _is_valid_date(y, a, b):
                canon = f"{y:04d}-{a:02d}-{b:02d}"
                if a != b and _is_valid_date(y, b, a):
                    alts.append(f"{y:04d}-{b:02d}-{a:02d}")
            elif _is_valid_date(y, b, a):
                canon = f"{y:04d}-{b:02d}-{a:02d}"
        else:
            if _is_valid_date(y, b, a):
                canon = f"{y:04d}-{b:02d}-{a:02d}"
                if sep == "/" and a != b and _is_valid_date(y, a, b):
                    alts.append(f"{y:04d}-{a:02d}-{b:02d}")
            elif sep == "/" and _is_valid_date(y, a, b):
                canon = f"{y:04d}-{a:02d}-{b:02d}"
        if canon is not None and not _add(
            NumericToken("date", m.group(0), canon, span=span, alt_canonicals=tuple(alts))
        ):
            return tokens, truncated

    # 4. Month-name dates: "22 грудня 2026", "22. Dezember 2026", "22 de diciembre de 2026".
    for m in _DAY_MONTH_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        day = int(m.group(1))
        month = _MONTH_NAMES.get(m.group(2).casefold())
        year_s = m.group(3)
        if month is None:
            continue
        if year_s is not None:
            year = int(year_s)
            if not _is_valid_date(year, month, day):
                continue
            canon = f"{year:04d}-{month:02d}-{day:02d}"
        else:
            if not _is_valid_date(2024, month, day):
                continue
            canon = f"--{month:02d}-{day:02d}"
        if not _add(NumericToken("date", m.group(0), canon, span=span)):
            return tokens, truncated

    # 5. Month-first dates: "December 22, 2026", "Dec 22".
    for m in _MONTH_DAY_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        month = _MONTH_NAMES.get(m.group(1).casefold())
        day = int(m.group(2))
        year_s = m.group(3)
        if month is None:
            continue
        if year_s is not None:
            year = int(year_s)
            if not _is_valid_date(year, month, day):
                continue
            canon = f"{year:04d}-{month:02d}-{day:02d}"
        else:
            if not _is_valid_date(2024, month, day):
                continue
            canon = f"--{month:02d}-{day:02d}"
        if not _add(NumericToken("date", m.group(0), canon, span=span)):
            return tokens, truncated

    # 6. Monetary amounts (prefix symbol/code, then suffix symbol/code).
    for m in _MONEY_PREFIX_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        raw_curr = m.group("sym") or m.group("code") or ""
        curr = _normalize_currency(raw_curr)
        if curr is None:
            continue
        sign = m.group("sign1") or m.group("sign2") or ""
        if sign and m.group("sign1") and _sign_is_attached_to_word(cleaned, m.start("sign1")):
            sign = ""
        val, alts = _parse_number(m.group("num"), sign, locale)
        if val is None:
            continue
        canon = f"{_format_decimal(val)} {curr}"
        if not _add(
            NumericToken(
                "money",
                m.group(0).strip(),
                canon,
                value=val,
                currency=curr,
                span=span,
                alt_values=alts,
            )
        ):
            return tokens, truncated

    for m in _MONEY_SUFFIX_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        curr = _normalize_currency(m.group("curr"))
        if curr is None:
            continue
        sign = m.group("sign") or ""
        if sign and _sign_is_attached_to_word(cleaned, m.start("sign")):
            sign = ""
            span = (m.start("num"), m.end())
        val, alts = _parse_number(m.group("num"), sign, locale)
        if val is None:
            continue
        raw_tok = cleaned[span[0] : span[1]].strip()
        canon = f"{_format_decimal(val)} {curr}"
        if not _add(
            NumericToken(
                "money", raw_tok, canon, value=val, currency=curr, span=span, alt_values=alts
            )
        ):
            return tokens, truncated

    # 7. Percentages.
    for m in _PERCENT_RE.finditer(cleaned) if "%" in cleaned else ():
        span = m.span()
        if _overlaps(span, used):
            continue
        sign = m.group("sign") or ""
        if sign and _sign_is_attached_to_word(cleaned, m.start("sign")):
            sign = ""
            span = (m.start("num"), m.end())
        val, alts = _parse_number(m.group("num"), sign, locale)
        if val is None:
            continue
        raw_tok = cleaned[span[0] : span[1]].strip()
        canon = f"{_format_decimal(val)}%"
        if not _add(NumericToken("percent", raw_tok, canon, value=val, span=span, alt_values=alts)):
            return tokens, truncated

    # 8. Plain numbers (skipping ordinals and word-attached hyphens like UTF-8).
    for m in _PLAIN_NUM_RE.finditer(cleaned):
        span = m.span()
        if _overlaps(span, used):
            continue
        if m.group("ord"):
            insort(used, span)
            continue
        sign = m.group("sign") or ""
        if sign and _sign_is_attached_to_word(cleaned, m.start("sign")):
            prev_char = cleaned[m.start("sign") - 1]
            if prev_char.isalpha():
                used.append(span)
                continue
            sign = ""
            span = (m.start("num"), m.end())
        val, alts = _parse_number(m.group("num"), sign, locale)
        if val is None:
            continue
        raw_tok = cleaned[span[0] : span[1]].strip()
        canon = _format_decimal(val)
        if not _add(NumericToken("number", raw_tok, canon, value=val, span=span, alt_values=alts)):
            return tokens, truncated

    tokens.sort(key=lambda t: t.span[0])
    return tokens, truncated


@dataclass
class _SourceIndex:
    """Normalized lookup index of all numbers, amounts, percentages and dates in sources."""

    numbers: set[Decimal]
    percents: set[Decimal]
    money: dict[str, set[Decimal]]
    dates: set[str]
    month_days: set[str]
    currencies_seen: set[str]
    raw_money_values: set[Decimal]

    @classmethod
    def empty(cls) -> _SourceIndex:
        return cls(
            numbers=set(),
            percents=set(),
            money={},
            dates=set(),
            month_days=set(),
            currencies_seen=set(),
            raw_money_values=set(),
        )

    def add_number(self, val: Decimal) -> None:
        self.numbers.add(val)

    def add_percent(self, val: Decimal) -> None:
        self.percents.add(val)
        self.numbers.add(val)

    def add_money(self, val: Decimal, currency: str) -> None:
        self.money.setdefault(currency, set()).add(val)
        self.currencies_seen.add(currency)
        self.raw_money_values.add(val)

    def add_date(self, canon: str) -> None:
        self.dates.add(canon)
        if len(canon) == 10 and canon[4] == "-" and canon[7] == "-":
            self.month_days.add(f"--{canon[5:10]}")
        elif canon.startswith("--"):
            self.month_days.add(canon)

    def ingest_tokens(self, tokens: Sequence[NumericToken]) -> None:
        for tok in tokens:
            if tok.kind == "date":
                self.add_date(tok.canonical)
                for alt in tok.alt_canonicals:
                    self.add_date(alt)
            elif tok.kind == "money" and tok.value is not None and tok.currency:
                self.add_money(tok.value, tok.currency)
                for alt in tok.alt_values:
                    self.add_money(alt, tok.currency)
            elif tok.kind == "percent" and tok.value is not None:
                self.add_percent(tok.value)
                for alt in tok.alt_values:
                    self.add_percent(alt)
            elif tok.kind == "number" and tok.value is not None:
                self.add_number(tok.value)
                for alt in tok.alt_values:
                    self.add_number(alt)


def _walk_structured(
    value: Any,
    index: _SourceIndex,
    *,
    lang: str,
    budget: list[int],
    depth: int = 0,
) -> None:
    """Recursively harvest numbers, dates and currencies from JSON/dict/list data."""
    if depth > MAX_JSON_DEPTH or budget[0] <= 0:
        return
    if isinstance(value, bool) or value is None:
        return
    if isinstance(value, int):
        index.add_number(Decimal(value))
        return
    if isinstance(value, float):
        if math.isfinite(value):
            index.add_number(Decimal(str(value)))
        return
    if isinstance(value, Decimal):
        if value.is_finite():
            index.add_number(value)
        return
    if isinstance(value, str):
        take = min(len(value), budget[0])
        if take <= 0:
            return
        chunk = value[:take]
        budget[0] -= take
        norm_curr = _normalize_currency(chunk.strip())
        if norm_curr is not None:
            index.currencies_seen.add(norm_curr)
        toks, _ = extract_tokens(chunk, lang=lang)
        index.ingest_tokens(toks)
        if _canonical_lang(lang) != "en":
            en_toks, _ = extract_tokens(chunk, lang="en")
            index.ingest_tokens(en_toks)
        return
    if isinstance(value, Mapping):
        sibling_currency: str | None = None
        for k, v in value.items():
            if (
                isinstance(k, str)
                and k.casefold() in {"currency", "curr", "ccy"}
                and isinstance(v, str)
            ):
                sibling_currency = _normalize_currency(v)
                if sibling_currency:
                    index.currencies_seen.add(sibling_currency)
        for v in value.values():
            if (
                sibling_currency
                and isinstance(v, (int, float, Decimal))
                and not isinstance(v, bool)
            ):
                dec = Decimal(str(v)) if not isinstance(v, Decimal) else v
                if dec.is_finite():
                    index.add_money(dec, sibling_currency)
            _walk_structured(v, index, lang=lang, budget=budget, depth=depth + 1)
        return
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _walk_structured(item, index, lang=lang, budget=budget, depth=depth + 1)


def _ingest_text_or_json(
    raw: str,
    index: _SourceIndex,
    *,
    lang: str,
    budget: list[int],
) -> None:
    if not isinstance(raw, str) or not raw or budget[0] <= 0:
        return
    stripped = raw.strip()
    if stripped.startswith(("{", "[")):
        try:
            parsed = json.loads(stripped[: budget[0]])
        except (json.JSONDecodeError, ValueError):
            parsed = None
        if parsed is not None:
            _walk_structured(parsed, index, lang=lang, budget=budget, depth=0)
            return
    _walk_structured(raw, index, lang=lang, budget=budget, depth=0)


def _build_source_index(
    user_text: str,
    outcomes: Sequence[Any] | None,
    extra_sources: Sequence[Any] | None,
    *,
    lang: str,
) -> _SourceIndex:
    index = _SourceIndex.empty()
    budget = [MAX_SOURCE_CHARS]

    if isinstance(user_text, str) and user_text:
        _walk_structured(user_text, index, lang=lang, budget=budget)

    for outcome in outcomes or ():
        if budget[0] <= 0:
            break
        if isinstance(outcome, (str, Mapping, list, tuple, int, float, Decimal)):
            if isinstance(outcome, str):
                _ingest_text_or_json(outcome, index, lang=lang, budget=budget)
            else:
                _walk_structured(outcome, index, lang=lang, budget=budget)
            continue
        res = getattr(outcome, "result", None)
        if res is not None:
            _walk_structured(res, index, lang=lang, budget=budget)
        for_model = getattr(outcome, "for_model", None)
        if isinstance(for_model, str) and for_model:
            _ingest_text_or_json(for_model, index, lang=lang, budget=budget)
        message = getattr(outcome, "message", None)
        if isinstance(message, str) and message:
            _walk_structured(message, index, lang=lang, budget=budget)
        arguments = getattr(outcome, "arguments", None)
        if arguments is not None:
            _walk_structured(arguments, index, lang=lang, budget=budget)

    for src in extra_sources or ():
        if budget[0] <= 0:
            break
        if isinstance(src, str):
            _ingest_text_or_json(src, index, lang=lang, budget=budget)
        else:
            _walk_structured(src, index, lang=lang, budget=budget)

    return index


def _matches_with_rounding(candidate: Decimal, pool: set[Decimal]) -> bool:
    """True if candidate equals a value in pool or is a valid rounding of one.

    Rounding is allowed only when the source has strictly more decimal places
    than the answer (e.g. source 12.3456 rounded to 12.35 or 12.3).
    Integer-to-integer changes (e.g. 12 -> 13) are never allowed.
    """
    if candidate in pool:
        return True
    exp = candidate.as_tuple().exponent
    if not isinstance(exp, int) or exp > 0:
        return False
    quant = Decimal(1).scaleb(exp)
    for src in pool:
        src_exp = src.as_tuple().exponent
        if not isinstance(src_exp, int) or src_exp >= exp:
            continue
        try:
            r_up = src.quantize(quant, rounding=ROUND_HALF_UP)
            r_even = src.quantize(quant, rounding=ROUND_HALF_EVEN)
        except InvalidOperation:
            continue
        if candidate in (r_up, r_even):
            return True
    return False


def _token_is_grounded(tok: NumericToken, index: _SourceIndex) -> tuple[bool, str]:
    """Return (grounded, reason) for one token against index."""
    if tok.kind == "date":
        if tok.canonical in index.dates or tok.canonical in index.month_days:
            return True, ""
        for alt in tok.alt_canonicals:
            if alt in index.dates or alt in index.month_days:
                return True, ""
        return False, "not_in_sources"

    if tok.kind == "money" and tok.value is not None and tok.currency:
        values = (tok.value, *tok.alt_values)
        curr_pool = index.money.get(tok.currency, set())
        if any(_matches_with_rounding(v, curr_pool) for v in values):
            return True, ""
        if any(_matches_with_rounding(v, index.numbers) for v in values):
            return True, ""
        if any(_matches_with_rounding(v, index.raw_money_values) for v in values):
            return False, "currency_mismatch"
        return False, "not_in_sources"

    if tok.kind == "percent" and tok.value is not None:
        values = (tok.value, *tok.alt_values)
        if any(_matches_with_rounding(v, index.percents) for v in values):
            return True, ""
        if any(_matches_with_rounding(v, index.numbers) for v in values):
            return True, ""
        scaled = {s * Decimal("100") for s in index.numbers if abs(s) <= Decimal("10")}
        if any(_matches_with_rounding(v, scaled) for v in values):
            return True, ""
        return False, "not_in_sources"

    if tok.kind == "number" and tok.value is not None:
        values = (tok.value, *tok.alt_values)
        if any(_matches_with_rounding(v, index.numbers) for v in values):
            return True, ""
        if any(_matches_with_rounding(v, index.raw_money_values) for v in values):
            return True, ""
        return False, "not_in_sources"

    return True, ""


def _finding_kind(token_kind: str) -> str:
    return {
        "money": UNGROUNDED_MONEY,
        "date": UNGROUNDED_DATE,
        "percent": UNGROUNDED_PERCENT,
    }.get(token_kind, UNGROUNDED_NUMBER)


def annotate(
    answer: str,
    findings: Sequence[NumberFinding],
    *,
    lang: str = "en",
) -> str:
    """Append a localized non-destructive note listing ungrounded values."""
    if not findings:
        return answer
    seen: list[str] = []
    seen_cf: set[str] = set()
    for f in findings:
        label = sanitize_text(f.raw).strip() or f.canonical
        key = label.casefold()
        if key not in seen_cf:
            seen_cf.add(key)
            seen.append(label)
    template = _NOTE_TEMPLATES.get(_canonical_lang(lang), _NOTE_TEMPLATES["en"])
    note = template.format(what=", ".join(seen))
    base = sanitize_text(answer).rstrip()
    return f"{base}\n\n{note}" if base else note


def mark_inline(
    answer: str,
    findings: Sequence[NumberFinding],
    *,
    marker: str = "[?]",
) -> str:
    """Insert a non-destructive inline marker right after each ungrounded span."""
    if not findings:
        return answer
    cleaned, _ = _clean_for_extraction(answer)
    ordered = sorted(findings, key=lambda f: f.span[1], reverse=True)
    out = cleaned
    for f in ordered:
        end = f.span[1]
        if 0 <= end <= len(out):
            out = f"{out[:end]} {marker}{out[end:]}"
    return out


def check_numbers(
    answer: str,
    *,
    user_text: str = "",
    outcomes: Sequence[Any] | None = None,
    extra_sources: Sequence[Any] | None = None,
    lang: str = "en",
) -> NumberCheckResult:
    """Cross-check all numeric claims in answer against trusted sources.

    Does not inspect FLAG_ENV itself so callers and tests can invoke it
    directly; use enabled() or check_if_enabled() for gated runs.
    """
    text = answer if isinstance(answer, str) else ""
    tokens, truncated = extract_tokens(text, lang=lang)
    if not tokens:
        return NumberCheckResult((), checked_count=0, grounded_count=0, truncated=truncated)

    index = _build_source_index(user_text, outcomes, extra_sources, lang=lang)
    findings: list[NumberFinding] = []
    grounded = 0

    for tok in tokens:
        ok, reason = _token_is_grounded(tok, index)
        if ok:
            grounded += 1
        else:
            findings.append(
                NumberFinding(
                    kind=_finding_kind(tok.kind),
                    raw=tok.raw,
                    canonical=tok.canonical,
                    span=tok.span,
                    reason=reason,
                )
            )

    annotated = annotate(text, findings, lang=lang) if findings else None
    return NumberCheckResult(
        findings=tuple(findings),
        checked_count=len(tokens),
        grounded_count=grounded,
        truncated=truncated,
        annotated=annotated,
    )


def check_if_enabled(
    answer: str,
    *,
    user_text: str = "",
    outcomes: Sequence[Any] | None = None,
    extra_sources: Sequence[Any] | None = None,
    lang: str = "en",
    env: Mapping[str, str] | None = None,
) -> NumberCheckResult:
    """Run check_numbers() only when FLAG_ENV is enabled."""
    if not enabled(env):
        return NumberCheckResult((), checked_count=0, grounded_count=0)
    return check_numbers(
        answer,
        user_text=user_text,
        outcomes=outcomes,
        extra_sources=extra_sources,
        lang=lang,
    )


def _read_bounded_file(path: str, max_bytes: int = MAX_CLI_INPUT_BYTES) -> str:
    """Read a UTF-8 text file safely without following symlinks, enforcing size limit."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            raise ValueError(f"input file exceeds {max_bytes} bytes: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"input file exceeds {max_bytes} bytes: {path}")
            chunks.append(chunk)
        return b"".join(chunks).decode("utf-8")
    finally:
        os.close(fd)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m gloxi.number_check",
        description="Cross-check numbers, amounts, dates and percentages in an answer.",
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable check even when {FLAG_ENV} is not set.",
    )
    parser.add_argument("--answer", help="Answer text to inspect.")
    parser.add_argument("--answer-file", help="Path to UTF-8 file with answer text.")
    parser.add_argument("--user", default="", help="User query text.")
    parser.add_argument("--user-file", help="Path to UTF-8 file with user query.")
    parser.add_argument(
        "--source",
        action="append",
        default=[],
        help="Trusted source text or JSON string (repeatable).",
    )
    parser.add_argument(
        "--source-file",
        action="append",
        default=[],
        help="Path to UTF-8 file with trusted source text or JSON (repeatable).",
    )
    parser.add_argument(
        "--lang",
        default="en",
        choices=("uk", "en", "es", "de"),
        help="Locale for number and date parsing (default: en).",
    )
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print JSON output.")
    parser.add_argument("--annotate", action="store_true", help="Print annotated answer.")
    return parser


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    """CLI entrypoint. Exit codes: 0 ok, 1 ungrounded values found, 2 usage/disabled/error."""
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if not args.enable and not enabled(env):
        print(
            f"number_check is disabled by default; set {FLAG_ENV}=1 or pass --enable.",
            file=sys.stderr,
        )
        return 2

    if args.answer is not None and args.answer_file is not None:
        print("Pass either --answer or --answer-file, not both.", file=sys.stderr)
        return 2
    if args.answer is None and args.answer_file is None:
        print("Either --answer or --answer-file is required.", file=sys.stderr)
        return 2

    try:
        answer = (
            _read_bounded_file(args.answer_file) if args.answer_file is not None else args.answer
        )
        if len(answer.encode("utf-8")) > MAX_CLI_INPUT_BYTES:
            raise ValueError(f"answer exceeds {MAX_CLI_INPUT_BYTES} bytes")
        user_text = _read_bounded_file(args.user_file) if args.user_file is not None else args.user
        sources: list[str] = list(args.source)
        for path in args.source_file:
            sources.append(_read_bounded_file(path))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print(f"Input error: {exc}", file=sys.stderr)
        return 2

    result = check_numbers(answer, user_text=user_text, extra_sources=sources, lang=args.lang)

    if args.as_json:
        payload = {
            "ok": result.ok,
            "checked_count": result.checked_count,
            "grounded_count": result.grounded_count,
            "truncated": result.truncated,
            "findings": [
                {
                    "kind": f.kind,
                    "raw": f.raw,
                    "canonical": f.canonical,
                    "span": list(f.span),
                    "reason": f.reason,
                }
                for f in result.findings
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif args.annotate:
        print(result.annotated if result.annotated is not None else answer)
    elif result.findings:
        for f in result.findings:
            print(f"{f.kind}: {f.raw} ({f.canonical}) [{f.reason}]")
    else:
        print(f"OK ({result.grounded_count}/{result.checked_count} grounded)")

    return 0 if result.ok else 1


__all__ = [
    "FLAG_ENV",
    "MAX_ANSWER_CHARS",
    "MAX_CLI_INPUT_BYTES",
    "MAX_JSON_DEPTH",
    "MAX_SOURCE_CHARS",
    "MAX_TOKENS",
    "UNGROUNDED_DATE",
    "UNGROUNDED_MONEY",
    "UNGROUNDED_NUMBER",
    "UNGROUNDED_PERCENT",
    "NumberCheckResult",
    "NumberFinding",
    "NumericToken",
    "annotate",
    "check_if_enabled",
    "check_numbers",
    "enabled",
    "extract_tokens",
    "main",
    "mark_inline",
    "sanitize_text",
]


if __name__ == "__main__":
    raise SystemExit(main())
