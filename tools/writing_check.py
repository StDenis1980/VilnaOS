#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline writing benchmark validator and evaluator for Vilna OS / Gloxi.

Validates ``bench/writing_cases.toml`` (schema aligned with
``gloxi/src/gloxi/bench/tasks.toml``) and evaluates model responses (JSONL,
JSON, or TOML) against objective writing checks: language, length bounds,
sentence count, required/forbidden phrases, placeholder and number
preservation, invented-number detection, unprompted PII detection, and regex
format checks.

Switched off by default: set ``VILNA_WRITING_CHECK=1`` to enable.
Exit codes: 0 = pass, 1 = rubric/corpus failures, 2 = disabled/usage/input error.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections import Counter
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any

ENV_FLAG = "VILNA_WRITING_CHECK"
ENABLED_VALUES = frozenset({"1", "true", "yes", "on"})

DEFAULT_CASES_PATH = Path("bench/writing_cases.toml")

# Input safety limits.
MAX_CASES_BYTES = 2 * 1024 * 1024
MAX_RESPONSES_BYTES = 8 * 1024 * 1024
MAX_LINE_BYTES = 128 * 1024
MAX_RECORDS = 5_000
MAX_ANSWER_CHARS = 32_768
MAX_JSON_DEPTH = 16
MAX_REGEX_LEN = 256

ALLOWED_LANGS = frozenset({"uk", "en", "es"})
ALLOWED_CATEGORIES = frozenset({"rewrite", "shorten", "reply", "translate", "letter"})
EXPECTED_QUOTA = {"uk": 35, "en": 35, "es": 30}

ALLOWED_CHECK_KEYS = frozenset(
    {
        "lang",
        "min_chars",
        "max_chars",
        "min_words",
        "max_words",
        "max_sentences",
        "contains_all",
        "contains_any",
        "not_contains",
        "preserve_placeholders",
        "preserve_numbers",
        "forbid_new_numbers",
        "no_pii",
        "regex",
    }
)

# Ukrainian calques disallowed in Ukrainian answers (aligned with gloxi/src/gloxi/bench).
BANNED_UK = (
    "надач",
    "включаюч",
    "приймати участь",
    "приймають участь",
    "на протязі",
    "являється",
    "являються",
    "відносно того",
)

# Stopwords for Latin-script language identification (en vs es, aligned with gloxi bench).
_WORDS = {
    "en": (
        "the and is are to of in for on with that this you your can we our please "
        "will have has from by at be not as or all thank thanks meeting would could "
        "should before after until about confirm hello hi dear regards open click "
        "update settings now first then finally step save send file check email "
        "report invoice order delivery schedule sorry apologize welcome team "
        "attached review tomorrow today monday tuesday wednesday thursday friday "
        "saturday sunday"
    ),
    "es": (
        "el la los las un una de del en y a que por para con su sus es son está "
        "están se no sí pero como más muy gracias por favor hola estimados reunión "
        "antes hasta sobre confirmar saludos cordialmente días horas abra pulse "
        "primero luego paso archivo correo factura pedido entrega disculpas "
        "lamentamos equipo bienvenida mañana hoy lunes martes miércoles jueves "
        "viernes sábado domingo enviar guardar revisar configuración"
    ),
}
_LETTERS = {
    "es": "ñ¿¡áéíóúü",
}
_VOCAB = {lang: frozenset(words.split()) for lang, words in _WORDS.items()}
_SHARED = Counter(w for vocab in _VOCAB.values() for w in vocab)

_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_CODE_FENCE_RE = re.compile(
    r"```.*?```|`[^`\n]*`",
    re.DOTALL,
)
_RUSSIAN_ONLY_RE = re.compile(r"[ыэъёЫЭЪЁ]")
_NUMBER_RE = re.compile(r"(?<![\w])(\d+(?:[:.,]\d+)?)(?![\w])")
_LIST_PREFIX_RE = re.compile(r"(?m)^\s*\d+[.)]\s+")

# Unprompted PII patterns for the no_pii check.
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\w)(?:\+\d{1,3}[\s.-]?)?(?:\(\d{2,4}\)[\s.-]?|\d{2,4}[\s.-])\d{3}[\s.-]?\d{2,4}(?!\w)"
)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b")
_DNI_NIE_RE = re.compile(r"\b(?:[XYZ]\d{7}[A-Z]|\d{8}[A-Z])\b")

# BiDi and invisible control characters to strip from report strings.
_BIDI_CHARS = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
        "\u200b",
        "\u200c",
        "\u200d",
        "\ufeff",
    }
)


class InputError(Exception):
    """Raised when an input file, format, or CLI argument is invalid."""


@dataclass(frozen=True)
class WritingCase:
    id: str
    category: str
    prompt: str
    checks: dict[str, Any]
    system: str | None = None


@dataclass(frozen=True)
class CaseResult:
    id: str
    category: str
    lang: str
    passed: bool
    failed_checks: list[str]
    missing_response: bool = False
    excerpt: str = ""


@dataclass
class EvaluationReport:
    total_cases: int
    evaluated: int
    passed: int
    failed: int
    missing: int
    by_lang: dict[str, dict[str, int]] = field(default_factory=dict)
    by_category: dict[str, dict[str, int]] = field(default_factory=dict)
    by_rule_failures: dict[str, int] = field(default_factory=dict)
    results: list[CaseResult] = field(default_factory=list)


def enabled(env: dict[str, str] | None = None) -> bool:
    """Return True only when VILNA_WRITING_CHECK is explicitly enabled."""
    source = os.environ if env is None else env
    return source.get(ENV_FLAG, "").strip().lower() in ENABLED_VALUES


def sanitize_text(text: str, max_len: int = 160) -> str:
    """Strip control/BiDi characters and escape Markdown table hazards."""
    cleaned_chars: list[str] = []
    for ch in text:
        if ch in _BIDI_CHARS:
            continue
        cat = unicodedata.category(ch)
        if cat in ("Cc", "Cf", "Cs"):
            cleaned_chars.append(" ")
            continue
        cleaned_chars.append(ch)
    collapsed = " ".join("".join(cleaned_chars).split())
    escaped = (
        collapsed.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("`", "\\`")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    if len(escaped) > max_len:
        return escaped[: max(0, max_len - 3)] + "..."
    return escaped


def _read_regular_file(path: Path, max_bytes: int) -> bytes:
    """Read a regular non-symlink file with O_NOFOLLOW and strict size limit."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(f"refusing to follow symlink: {path}") from exc
        raise InputError(f"cannot open {path}: {exc.strerror or exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"not a regular file: {path}")
        if st.st_size > max_bytes:
            raise InputError(f"file exceeds size limit ({st.st_size} > {max_bytes} bytes): {path}")
        chunks: list[bytes] = []
        total = 0
        with os.fdopen(fd, "rb") as handle:
            fd = -1  # ownership transferred to handle
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise InputError(f"file exceeds size limit ({max_bytes} bytes): {path}")
                chunks.append(chunk)
        return b"".join(chunks)
    finally:
        if fd >= 0:
            os.close(fd)


def _write_regular_file(path: Path, text: str) -> None:
    """Write UTF-8 text without following symlinks."""
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | os.O_TRUNC
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise InputError(f"refusing to write through symlink: {path}") from exc
        raise InputError(f"cannot write {path}: {exc.strerror or exc}") from exc
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError(f"output target is not a regular file: {path}")
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            fd = -1
            handle.write(text)
    finally:
        if fd >= 0:
            os.close(fd)


def _check_json_depth(obj: Any, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise InputError(f"JSON nesting exceeds limit ({MAX_JSON_DEPTH})")
    if isinstance(obj, dict):
        for val in obj.values():
            _check_json_depth(val, depth + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_json_depth(item, depth + 1)


def _cyrillic_share(text: str) -> float:
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    cyr = sum(1 for ch in letters if "\u0400" <= ch <= "\u04ff")
    return cyr / len(letters)


def guess_language(text: str) -> str | None:
    """Identify uk, en, or es from text using script and stopword scoring."""
    cleaned = _CODE_FENCE_RE.sub(" ", text)
    if _cyrillic_share(cleaned) >= 0.6:
        return "uk"
    low = cleaned.lower()
    words = _TOKEN_RE.findall(low)
    if not words:
        return None
    scores: dict[str, Fraction] = {}
    for lang, vocab in _VOCAB.items():
        score = sum((Fraction(1, _SHARED[w]) for w in words if w in vocab), Fraction(0))
        score += 2 * sum(low.count(ch) for ch in _LETTERS.get(lang, ""))
        scores[lang] = score
    best = max(scores, key=scores.__getitem__)
    if scores[best] == 0:
        return None
    tied = [lang for lang, val in scores.items() if val == scores[best]]
    if len(tied) > 1:
        if "en" in tied and all(ch.isascii() for word in words for ch in word):
            return "en"
        return None
    return best


def lang_ok(answer: str, expected_lang: str) -> bool:
    """Return True if answer matches expected_lang (uk, en, or es)."""
    cleaned = _CODE_FENCE_RE.sub(" ", answer)
    if expected_lang == "uk":
        return _cyrillic_share(cleaned) >= 0.6 and _RUSSIAN_ONLY_RE.search(cleaned) is None
    if _cyrillic_share(cleaned) > 0.1:
        return False
    return guess_language(cleaned) == expected_lang


def count_words(text: str) -> int:
    """Count Unicode word tokens in text."""
    return len(_TOKEN_RE.findall(text))


def count_sentences(text: str) -> int:
    """Estimate sentence count without splitting on decimals or HH:MM times."""
    stripped = text.strip()
    if not stripped:
        return 0
    # Mask decimals (e.g. 2.4) and list markers (e.g. "1. ") before splitting.
    masked = re.sub(r"\d+\.\d+", "0", stripped)
    masked = re.sub(r"(?m)^\s*\d+\.\s+", "", masked)
    parts = [p.strip() for p in re.split(r"[.!?…]+(?:\s+|$)", masked) if p.strip()]
    return len(parts)


def extract_numbers(text: str) -> list[str]:
    """Extract standalone numeric tokens (including times like 14:30 and decimals like 2.4)."""
    return _NUMBER_RE.findall(text)


def _contains_number_token(text: str, token: str) -> bool:
    pattern = re.compile(rf"(?<![\w]){re.escape(token)}(?![\w])")
    return pattern.search(text) is not None


def _has_unprompted_pii(answer: str, prompt: str) -> bool:
    """Return True if answer introduces email, phone, IBAN, or DNI/NIE absent from prompt."""
    for pattern in (_EMAIL_RE, _PHONE_RE, _IBAN_RE, _DNI_NIE_RE):
        prompt_hits = {m.group(0).lower() for m in pattern.finditer(prompt)}
        for match in pattern.finditer(answer):
            if match.group(0).lower() not in prompt_hits:
                return True
    return False


def load_cases(path: Path) -> list[WritingCase]:
    """Load writing benchmark cases from a TOML file."""
    raw = _read_regular_file(path, MAX_CASES_BYTES)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"cases file is not valid UTF-8: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise InputError(f"invalid TOML in {path}: {exc}") from exc
    tasks = data.get("task")
    if not isinstance(tasks, list) or not tasks:
        raise InputError(f"expected non-empty [[task]] array in {path}")
    if len(tasks) > MAX_RECORDS:
        raise InputError(f"too many tasks ({len(tasks)} > {MAX_RECORDS})")
    cases: list[WritingCase] = []
    for idx, entry in enumerate(tasks, start=1):
        if not isinstance(entry, dict):
            raise InputError(f"task #{idx} must be a table")
        task_id = entry.get("id")
        category = entry.get("category")
        prompt = entry.get("prompt")
        checks = entry.get("checks")
        system = entry.get("system")
        if not isinstance(task_id, str) or not task_id.strip():
            raise InputError(f"task #{idx} missing non-empty string 'id'")
        if not isinstance(category, str) or not category.strip():
            raise InputError(f"task '{task_id}' missing non-empty string 'category'")
        if not isinstance(prompt, str) or not prompt.strip():
            raise InputError(f"task '{task_id}' missing non-empty string 'prompt'")
        if not isinstance(checks, dict):
            raise InputError(f"task '{task_id}' missing 'checks' table")
        if system is not None and not isinstance(system, str):
            raise InputError(f"task '{task_id}' field 'system' must be a string")
        cases.append(
            WritingCase(
                id=task_id.strip(),
                category=category.strip(),
                prompt=prompt,
                checks=dict(checks),
                system=system,
            )
        )
    return cases


def validate_cases(cases: list[WritingCase], *, require_quota: bool = False) -> list[str]:
    """Validate corpus invariants and return a list of human-readable problems."""
    problems: list[str] = []
    seen_ids: set[str] = set()
    lang_counts: Counter[str] = Counter()

    for case in cases:
        if case.id in seen_ids:
            problems.append(f"{case.id}: duplicate task id")
        seen_ids.add(case.id)

        if case.category not in ALLOWED_CATEGORIES:
            problems.append(f"{case.id}: unknown category '{case.category}'")

        unknown_keys = sorted(set(case.checks) - ALLOWED_CHECK_KEYS)
        if unknown_keys:
            problems.append(f"{case.id}: unknown check keys {unknown_keys}")

        lang = case.checks.get("lang")
        if lang not in ALLOWED_LANGS:
            problems.append(f"{case.id}: invalid or missing checks.lang '{lang}'")
        else:
            lang_counts[lang] += 1

        max_chars = case.checks.get("max_chars")
        min_chars = case.checks.get("min_chars")
        if not isinstance(max_chars, int) or isinstance(max_chars, bool) or max_chars <= 0:
            problems.append(f"{case.id}: checks.max_chars must be a positive integer")
        if min_chars is not None:
            if not isinstance(min_chars, int) or isinstance(min_chars, bool) or min_chars < 0:
                problems.append(f"{case.id}: checks.min_chars must be a non-negative integer")
            elif isinstance(max_chars, int) and min_chars > max_chars:
                problems.append(
                    f"{case.id}: checks.min_chars ({min_chars}) > max_chars ({max_chars})"
                )

        min_words = case.checks.get("min_words")
        max_words = case.checks.get("max_words")
        if min_words is not None and (
            not isinstance(min_words, int) or isinstance(min_words, bool) or min_words < 0
        ):
            problems.append(f"{case.id}: checks.min_words must be a non-negative integer")
        if max_words is not None and (
            not isinstance(max_words, int) or isinstance(max_words, bool) or max_words <= 0
        ):
            problems.append(f"{case.id}: checks.max_words must be a positive integer")
        if (
            isinstance(min_words, int)
            and isinstance(max_words, int)
            and not isinstance(min_words, bool)
            and not isinstance(max_words, bool)
            and min_words > max_words
        ):
            problems.append(f"{case.id}: checks.min_words ({min_words}) > max_words ({max_words})")

        max_sent = case.checks.get("max_sentences")
        if max_sent is not None and (
            not isinstance(max_sent, int) or isinstance(max_sent, bool) or max_sent <= 0
        ):
            problems.append(f"{case.id}: checks.max_sentences must be a positive integer")

        for list_key in (
            "contains_all",
            "contains_any",
            "not_contains",
            "preserve_placeholders",
            "preserve_numbers",
        ):
            if list_key in case.checks:
                val = case.checks[list_key]
                if (
                    not isinstance(val, list)
                    or not val
                    or not all(isinstance(x, str) and x for x in val)
                ):
                    problems.append(
                        f"{case.id}: checks.{list_key} must be a non-empty list of strings"
                    )

        for bool_key in ("forbid_new_numbers", "no_pii"):
            if bool_key in case.checks and not isinstance(case.checks[bool_key], bool):
                problems.append(f"{case.id}: checks.{bool_key} must be a boolean")

        if "preserve_placeholders" in case.checks and isinstance(
            case.checks["preserve_placeholders"], list
        ):
            for ph in case.checks["preserve_placeholders"]:
                if isinstance(ph, str) and ph not in case.prompt:
                    problems.append(f"{case.id}: placeholder '{ph}' not found in prompt")

        if "preserve_numbers" in case.checks and isinstance(case.checks["preserve_numbers"], list):
            for num in case.checks["preserve_numbers"]:
                if isinstance(num, str) and not _contains_number_token(case.prompt, num):
                    problems.append(f"{case.id}: preserve_numbers item '{num}' not found in prompt")

        if "regex" in case.checks:
            pattern = case.checks["regex"]
            if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_REGEX_LEN:
                problems.append(
                    f"{case.id}: checks.regex must be a string (1..{MAX_REGEX_LEN} chars)"
                )
            else:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    problems.append(f"{case.id}: invalid checks.regex: {exc}")

        # Prompts themselves must not contain real-looking PII patterns.
        for label, pat in (
            ("email", _EMAIL_RE),
            ("phone", _PHONE_RE),
            ("iban", _IBAN_RE),
            ("dni/nie", _DNI_NIE_RE),
        ):
            if pat.search(case.prompt):
                problems.append(f"{case.id}: prompt contains forbidden {label}-like pattern")

    if require_quota:
        expected_total = sum(EXPECTED_QUOTA.values())
        if len(cases) != expected_total:
            problems.append(f"corpus size {len(cases)} != expected {expected_total}")
        for lang, want in EXPECTED_QUOTA.items():
            got = lang_counts.get(lang, 0)
            if got != want:
                problems.append(f"language '{lang}' count {got} != expected {want}")

    return problems


def check_response(case: WritingCase, answer: str) -> list[str]:
    """Evaluate a single answer against case.checks; return failed check names."""
    if not isinstance(answer, str):
        return ["invalid_type"]
    stripped = answer.strip()
    if not stripped:
        return ["empty"]
    if len(answer) > MAX_ANSWER_CHARS:
        return ["answer_too_long"]

    checks = case.checks
    low = stripped.lower()
    failed: list[str] = []

    lang = checks.get("lang")
    if isinstance(lang, str) and not lang_ok(stripped, lang):
        failed.append("lang")
    if lang == "uk" and any(calque in low for calque in BANNED_UK):
        failed.append("banned_uk")

    min_chars = checks.get("min_chars")
    if isinstance(min_chars, int) and len(stripped) < min_chars:
        failed.append("min_chars")

    max_chars = checks.get("max_chars")
    if isinstance(max_chars, int) and len(stripped) > max_chars:
        failed.append("max_chars")

    words = count_words(stripped)
    min_words = checks.get("min_words")
    if isinstance(min_words, int) and words < min_words:
        failed.append("min_words")

    max_words = checks.get("max_words")
    if isinstance(max_words, int) and words > max_words:
        failed.append("max_words")

    max_sent = checks.get("max_sentences")
    if isinstance(max_sent, int) and count_sentences(stripped) > max_sent:
        failed.append("max_sentences")

    if "contains_all" in checks and not all(s.lower() in low for s in checks["contains_all"]):
        failed.append("contains_all")

    if "contains_any" in checks and not any(s.lower() in low for s in checks["contains_any"]):
        failed.append("contains_any")

    if "not_contains" in checks and any(s.lower() in low for s in checks["not_contains"]):
        failed.append("not_contains")

    if "preserve_placeholders" in checks and not all(
        ph in stripped for ph in checks["preserve_placeholders"]
    ):
        failed.append("preserve_placeholders")

    if "preserve_numbers" in checks and not all(
        _contains_number_token(stripped, num) for num in checks["preserve_numbers"]
    ):
        failed.append("preserve_numbers")

    if checks.get("forbid_new_numbers"):
        allowed = set(extract_numbers(case.prompt)) | set(checks.get("preserve_numbers", ()))
        # Strip leading list ordinals ("1. ", "2) ") so numbered lists avoid false positives.
        no_list_nums = _LIST_PREFIX_RE.sub("", stripped)
        found_nums = set(extract_numbers(no_list_nums))
        if found_nums - allowed:
            failed.append("forbid_new_numbers")

    if checks.get("no_pii") and _has_unprompted_pii(stripped, case.prompt):
        failed.append("no_pii")

    if "regex" in checks:
        pattern = checks["regex"]
        if len(pattern) > MAX_REGEX_LEN:
            failed.append("regex")
        else:
            try:
                if re.search(pattern, stripped) is None:
                    failed.append("regex")
            except re.error:
                failed.append("regex")

    return failed


def load_responses(path: Path) -> dict[str, str]:
    """Load responses from a JSONL, JSON, or TOML file into {task_id: answer}."""
    raw = _read_regular_file(path, MAX_RESPONSES_BYTES)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"responses file is not valid UTF-8: {exc}") from exc

    suffix = path.suffix.lower()
    if suffix == ".toml":
        return _parse_toml_responses(text, path)
    if suffix == ".jsonl":
        return _parse_jsonl_responses(text, path)
    if suffix == ".json":
        return _parse_json_responses(text, path)
    raise InputError(f"unsupported responses format '{suffix}' (use .jsonl, .json, or .toml)")


def _parse_jsonl_responses(text: str, path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        if len(raw_line.encode("utf-8")) > MAX_LINE_BYTES:
            raise InputError(f"{path}:{line_no}: line exceeds {MAX_LINE_BYTES} bytes")
        line = raw_line.strip()
        if not line:
            continue
        if len(out) >= MAX_RECORDS:
            raise InputError(f"{path}: exceeds record limit ({MAX_RECORDS})")
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise InputError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
        _check_json_depth(obj)
        if not isinstance(obj, dict):
            raise InputError(f"{path}:{line_no}: expected JSON object")
        task_id = obj.get("id")
        answer = obj.get("answer", obj.get("response"))
        if not isinstance(task_id, str) or not task_id.strip():
            raise InputError(f"{path}:{line_no}: missing string 'id'")
        if not isinstance(answer, str):
            raise InputError(f"{path}:{line_no}: missing string 'answer'")
        if task_id in out:
            raise InputError(f"{path}:{line_no}: duplicate response id '{task_id}'")
        out[task_id] = answer
    return out


def _parse_json_responses(text: str, path: Path) -> dict[str, str]:
    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise InputError(f"{path}: invalid JSON: {exc}") from exc
    _check_json_depth(obj)
    out: dict[str, str] = {}
    if isinstance(obj, dict):
        if len(obj) > MAX_RECORDS:
            raise InputError(f"{path}: exceeds record limit ({MAX_RECORDS})")
        for key, val in obj.items():
            if not isinstance(key, str) or not key.strip() or not isinstance(val, str):
                raise InputError(f"{path}: JSON object must map string ids to string answers")
            out[key] = val
        return out
    if isinstance(obj, list):
        if len(obj) > MAX_RECORDS:
            raise InputError(f"{path}: exceeds record limit ({MAX_RECORDS})")
        for idx, item in enumerate(obj, start=1):
            if not isinstance(item, dict):
                raise InputError(f"{path}: item #{idx} must be an object")
            task_id = item.get("id")
            answer = item.get("answer", item.get("response"))
            if not isinstance(task_id, str) or not task_id.strip() or not isinstance(answer, str):
                raise InputError(f"{path}: item #{idx} needs string 'id' and 'answer'")
            if task_id in out:
                raise InputError(f"{path}: duplicate response id '{task_id}'")
            out[task_id] = answer
        return out
    raise InputError(f"{path}: JSON root must be an object or array")


def _parse_toml_responses(text: str, path: Path) -> dict[str, str]:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise InputError(f"{path}: invalid TOML: {exc}") from exc
    out: dict[str, str] = {}
    if isinstance(data.get("response"), list):
        items = data["response"]
        if len(items) > MAX_RECORDS:
            raise InputError(f"{path}: exceeds record limit ({MAX_RECORDS})")
        for idx, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                raise InputError(f"{path}: [[response]] #{idx} must be a table")
            task_id = item.get("id")
            answer = item.get("answer")
            if not isinstance(task_id, str) or not task_id.strip() or not isinstance(answer, str):
                raise InputError(f"{path}: [[response]] #{idx} needs string 'id' and 'answer'")
            if task_id in out:
                raise InputError(f"{path}: duplicate response id '{task_id}'")
            out[task_id] = answer
        return out
    if isinstance(data.get("responses"), dict):
        mapping = data["responses"]
        if len(mapping) > MAX_RECORDS:
            raise InputError(f"{path}: exceeds record limit ({MAX_RECORDS})")
        for key, val in mapping.items():
            if not isinstance(key, str) or not isinstance(val, str):
                raise InputError(f"{path}: [responses] must map ids to strings")
            out[key] = val
        return out
    raise InputError(f"{path}: TOML must define [[response]] array or [responses] table")


def evaluate(
    cases: list[WritingCase],
    responses: dict[str, str],
    *,
    fail_missing: bool = False,
) -> EvaluationReport:
    """Evaluate responses against cases and aggregate per-language, category, and rule stats."""
    results: list[CaseResult] = []
    by_lang: dict[str, dict[str, int]] = {}
    by_category: dict[str, dict[str, int]] = {}
    rule_failures: Counter[str] = Counter()
    evaluated = 0
    passed = 0
    failed = 0
    missing = 0

    for case in cases:
        lang = str(case.checks.get("lang", "unknown"))
        lang_bucket = by_lang.setdefault(lang, {"total": 0, "passed": 0, "failed": 0, "missing": 0})
        cat_bucket = by_category.setdefault(
            case.category, {"total": 0, "passed": 0, "failed": 0, "missing": 0}
        )
        lang_bucket["total"] += 1
        cat_bucket["total"] += 1

        if case.id not in responses:
            missing += 1
            lang_bucket["missing"] += 1
            cat_bucket["missing"] += 1
            if fail_missing:
                failed += 1
                lang_bucket["failed"] += 1
                cat_bucket["failed"] += 1
                rule_failures["missing"] += 1
                results.append(
                    CaseResult(
                        id=case.id,
                        category=case.category,
                        lang=lang,
                        passed=False,
                        failed_checks=["missing"],
                        missing_response=True,
                        excerpt="",
                    )
                )
            else:
                results.append(
                    CaseResult(
                        id=case.id,
                        category=case.category,
                        lang=lang,
                        passed=True,
                        failed_checks=[],
                        missing_response=True,
                        excerpt="",
                    )
                )
            continue

        evaluated += 1
        answer = responses[case.id]
        fails = check_response(case, answer)
        ok = not fails
        if ok:
            passed += 1
            lang_bucket["passed"] += 1
            cat_bucket["passed"] += 1
        else:
            failed += 1
            lang_bucket["failed"] += 1
            cat_bucket["failed"] += 1
            for rule in fails:
                rule_failures[rule] += 1

        results.append(
            CaseResult(
                id=case.id,
                category=case.category,
                lang=lang,
                passed=ok,
                failed_checks=fails,
                missing_response=False,
                excerpt=sanitize_text(answer, max_len=120),
            )
        )

    return EvaluationReport(
        total_cases=len(cases),
        evaluated=evaluated,
        passed=passed,
        failed=failed,
        missing=missing,
        by_lang=by_lang,
        by_category=by_category,
        by_rule_failures=dict(sorted(rule_failures.items())),
        results=results,
    )


def format_evaluation_markdown(report: EvaluationReport) -> str:
    """Render an evaluation report as sanitized Markdown."""
    lines = [
        "# Writing Benchmark Report",
        "",
        f"- Total cases: **{report.total_cases}**",
        f"- Evaluated: **{report.evaluated}**",
        f"- Passed: **{report.passed}**",
        f"- Failed: **{report.failed}**",
        f"- Missing: **{report.missing}**",
        "",
        "## By language",
        "",
        "| Language | Total | Passed | Failed | Missing |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for lang, stats in sorted(report.by_lang.items()):
        lines.append(
            f"| {sanitize_text(lang, 20)} | {stats['total']} | {stats['passed']} "
            f"| {stats['failed']} | {stats['missing']} |"
        )

    lines.extend(
        [
            "",
            "## By category",
            "",
            "| Category | Total | Passed | Failed | Missing |",
            "| --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for cat, stats in sorted(report.by_category.items()):
        lines.append(
            f"| {sanitize_text(cat, 30)} | {stats['total']} | {stats['passed']} "
            f"| {stats['failed']} | {stats['missing']} |"
        )

    lines.extend(["", "## Failures by rule", ""])
    if report.by_rule_failures:
        lines.append("| Rule | Failures |")
        lines.append("| --- | ---: |")
        for rule, count in report.by_rule_failures.items():
            lines.append(f"| {sanitize_text(rule, 40)} | {count} |")
    else:
        lines.append("None.")

    failed_rows = [r for r in report.results if not r.passed]
    lines.extend(["", "## Failed cases", ""])
    if failed_rows:
        lines.append("| Case ID | Lang | Category | Failed checks | Excerpt |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in failed_rows:
            checks_str = ", ".join(sanitize_text(c, 30) for c in row.failed_checks)
            lines.append(
                f"| {sanitize_text(row.id, 40)} | {sanitize_text(row.lang, 10)} "
                f"| {sanitize_text(row.category, 20)} | {checks_str} | {row.excerpt} |"
            )
    else:
        lines.append("All evaluated cases passed.")
    lines.append("")
    return "\n".join(lines)


def format_validation_markdown(cases: list[WritingCase], problems: list[str]) -> str:
    """Render corpus validation summary as Markdown."""
    by_lang = Counter(str(c.checks.get("lang", "unknown")) for c in cases)
    by_cat = Counter(c.category for c in cases)
    lines = [
        "# Writing Cases Validation",
        "",
        f"- Total cases: **{len(cases)}**",
        f"- Status: **{'PASS' if not problems else 'FAIL'}**",
        f"- Languages: {', '.join(f'{k}={v}' for k, v in sorted(by_lang.items()))}",
        f"- Categories: {', '.join(f'{k}={v}' for k, v in sorted(by_cat.items()))}",
        "",
    ]
    if problems:
        lines.append("## Problems")
        lines.append("")
        for prob in problems:
            lines.append(f"- {sanitize_text(prob, 200)}")
        lines.append("")
    return "\n".join(lines)


def run_self_check(cases: list[WritingCase]) -> tuple[bool, dict[str, Any]]:
    """Validate corpus and run built-in positive/negative rubric checks."""
    problems = validate_cases(cases, require_quota=False)
    sample_good = WritingCase(
        id="self-good-en",
        category="reply",
        prompt="Confirm meeting with Clara on Tuesday at 14:30. Keep {{ref}}.",
        checks={
            "lang": "en",
            "min_chars": 20,
            "max_chars": 200,
            "contains_all": ["Clara", "Tuesday", "14:30"],
            "preserve_placeholders": ["{{ref}}"],
            "preserve_numbers": ["14:30"],
            "forbid_new_numbers": True,
            "no_pii": True,
        },
    )
    good_fails = check_response(
        sample_good,
        "Hello Clara, thank you. I confirm our meeting on Tuesday at 14:30 ({{ref}}).",
    )
    bad_fails = check_response(
        sample_good,
        "Hola, por favor escribe a test@example.com a las 16:00 mañana.",
    )
    checks_ok = (
        not problems
        and not good_fails
        and {"lang", "preserve_placeholders", "no_pii"} <= set(bad_fails)
    )
    summary = {
        "corpus_cases": len(cases),
        "corpus_problems": problems,
        "fixture_good_failed": good_fails,
        "fixture_bad_failed": bad_fails,
        "ok": checks_ok,
    }
    return checks_ok, summary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="writing_check.py",
        description=(
            "Validate bench/writing_cases.toml and evaluate model writing responses offline. "
            f"Switched off unless {ENV_FLAG}=1."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    val_p = sub.add_parser("validate", help="Validate a writing cases TOML file.")
    val_p.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    val_p.add_argument(
        "--require-quota",
        action="store_true",
        help="Require exact 35 uk / 35 en / 30 es quota.",
    )
    val_p.add_argument("--format", choices=("md", "json"), default="md")
    val_p.add_argument("--output", type=Path, default=None)

    eval_p = sub.add_parser("evaluate", help="Evaluate model responses against writing cases.")
    eval_p.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    eval_p.add_argument("--responses", type=Path, required=True)
    eval_p.add_argument(
        "--fail-missing",
        action="store_true",
        help="Treat missing case ids as failures.",
    )
    eval_p.add_argument("--format", choices=("md", "json"), default="md")
    eval_p.add_argument("--output", type=Path, default=None)

    self_p = sub.add_parser(
        "self-check", help="Validate corpus and run built-in rubric self-check."
    )
    self_p.add_argument("--cases", type=Path, default=DEFAULT_CASES_PATH)
    self_p.add_argument("--format", choices=("md", "json"), default="md")
    return parser


def _emit(text: str, output: Path | None) -> None:
    if output is not None:
        _write_regular_file(output, text)
    else:
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")


def main(argv: list[str] | None = None, env: dict[str, str] | None = None) -> int:
    """CLI entry point. Returns 0 (pass), 1 (check failure), or 2 (disabled/error)."""
    try:
        args = _build_parser().parse_args(argv)
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2

    if not enabled(env):
        print(
            f"writing_check is switched off. Set {ENV_FLAG}=1 to use this tool.",
            file=sys.stderr,
        )
        return 2

    try:
        cases = load_cases(args.cases)
        if args.command == "validate":
            problems = validate_cases(cases, require_quota=args.require_quota)
            if args.format == "json":
                payload = {
                    "ok": not problems,
                    "total_cases": len(cases),
                    "by_lang": dict(Counter(str(c.checks.get("lang", "unknown")) for c in cases)),
                    "by_category": dict(Counter(c.category for c in cases)),
                    "problems": problems,
                }
                _emit(json.dumps(payload, ensure_ascii=False, indent=2), args.output)
            else:
                _emit(format_validation_markdown(cases, problems), args.output)
            return 1 if problems else 0

        if args.command == "evaluate":
            problems = validate_cases(cases, require_quota=False)
            if problems:
                raise InputError(f"cases file has {len(problems)} schema problem(s): {problems[0]}")
            responses = load_responses(args.responses)
            report = evaluate(cases, responses, fail_missing=args.fail_missing)
            if args.format == "json":
                _emit(json.dumps(asdict(report), ensure_ascii=False, indent=2), args.output)
            else:
                _emit(format_evaluation_markdown(report), args.output)
            return 1 if report.failed > 0 else 0

        ok, summary = run_self_check(cases)
        if args.format == "json":
            _emit(json.dumps(summary, ensure_ascii=False, indent=2), None)
        else:
            status = "PASS" if ok else "FAIL"
            _emit(
                f"# Writing Check Self-Test: {status}\n\n"
                f"- Corpus cases: {summary['corpus_cases']}\n"
                f"- Corpus problems: {len(summary['corpus_problems'])}\n"
                f"- Good fixture failures: {summary['fixture_good_failed']}\n"
                f"- Bad fixture failures: {summary['fixture_bad_failed']}\n",
                None,
            )
        return 0 if ok else 1
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
