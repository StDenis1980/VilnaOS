#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Interactive alpha-tester self-check built from docs/alpha-tester-guide.md (D216).

Reads the checklist items from docs/alpha-tester-guide.md, asks the tester to answer
yes / no / skip (plus an optional short note) for each item, produces an anonymized
report with personal data and secrets scrubbed, and shows the complete anonymized
report for the tester to review before saving. Strictly offline: no network calls.

The command line is behind an environment flag off by default:
    VILNA_TESTER_SELFCHECK=1 python3 tools/tester_selfcheck.py
    python3 tools/tester_selfcheck.py --enable

Exit codes:
    0  Checklist finished with no "no" answers (and saved if --output was confirmed),
       or --list succeeded.
    1  Checklist finished with at least one "no" answer, or the tester declined saving
       after reviewing the report.
    2  Bad arguments, feature flag disabled, unreadable/invalid input, or unsafe path.
"""

from __future__ import annotations

import argparse
import datetime as dt
import errno
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_GUIDE = ROOT / "docs" / "alpha-tester-guide.md"

DOMAIN = "vilna-tester-selfcheck"
ENV_FLAG = "VILNA_TESTER_SELFCHECK"

MAX_GUIDE_BYTES = 256 * 1024
MAX_GUIDE_LINES = 5000
MAX_ANSWERS_BYTES = 256 * 1024
MAX_JSON_DEPTH = 10
MAX_ITEMS = 200
MAX_ITEM_CHARS = 1000
MAX_NOTE_CHARS = 500
MAX_INVALID_ATTEMPTS = 5
MAX_REDACT_TERMS = 50

VALID_ANSWERS = ("yes", "no", "skip")

_YES_TOKENS = frozenset({"y", "yes", "1", "ok", "pass", "так", "т", "si", "sí"})
_NO_TOKENS = frozenset({"n", "no", "0", "fail", "ні", "н"})
_SKIP_TOKENS = frozenset({"s", "skip", "-", "пропустити", "п", "saltar"})
_QUIT_TOKENS = frozenset({"q", "quit", "exit", "вийти", "вихід", "salir"})

# Invisible, zero-width, soft-hyphen, and bidi override characters.
_INVISIBLE_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]"
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
_H1_RE = re.compile(r"^#\s+(.+?)\s*$")
_H2_RE = re.compile(r"^##\s+(.+?)\s*$")
_ITEM_RE = re.compile(r"^(?:[-*+]\s+|(?:\d{1,3})[.)]\s+)(.+?)\s*$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Anonymization patterns (applied in order from most specific to most general).
_PEM_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]+-----.*?-----END [A-Z0-9 ]+-----",
    re.DOTALL,
)
_KNOWN_TOKEN_RE = re.compile(
    r"\b(?:"
    r"gh[pousr]_[A-Za-z0-9_]{16,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|glpat-[A-Za-z0-9_-]{16,}"
    r"|xox[baprs]-[A-Za-z0-9-]{12,}"
    r"|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}"
    r"|(?:pk|sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"
    r")\b"
)
_AUTH_HEADER_RE = re.compile(r"\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE)
_SECRET_ASSIGN_RE = re.compile(
    r"\b(?:password|passwd|pwd|token|secret|api[_-]?key|access[_-]?key"
    r"|private[_-]?key|recovery[_-]?key|invite[_-]?code)\s*[:=]\s*\S+",
    re.IGNORECASE,
)
_RECOVERY_KEY_RE = re.compile(r"\b[A-Za-z0-9]{4,8}(?:-[A-Za-z0-9]{4,8}){4,}\b")
_MAILTO_RE = re.compile(r"\bmailto:[^\s<>\"']+", re.IGNORECASE)
_URL_RE = re.compile(r"\b(?:https?|ftp|ssh|sftp|file)://[^\s<>\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(
    r'(?:"[^"\n]{1,64}"|[A-Za-z0-9._%+\-]+)(?:@|%40)[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*',
    re.IGNORECASE,
)
_HOME_PATH_RE = re.compile(
    r"(?:"
    r"(?:/var/home/|/home/|/run/media/|/Users/|[A-Za-z]:[\\/]Users[\\/])"
    r"[^/\\\s,;\"'()]+(?: [^/\\\s,;\"'()]+){0,2}(?:[/\\][^\s,;\"'()]*)?"
    r"|~[A-Za-z0-9._-]+(?:/[^\s,;\"'()]*)?"
    r"|\$(?:\{HOME\}|HOME)(?:/[^\s,;\"'()]*)?"
    r")",
    re.IGNORECASE,
)
_UUID_RE = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b",
    re.IGNORECASE,
)
_MAC_RE = re.compile(
    r"\b[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}\b"
    r"|\b[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\.[0-9A-Fa-f]{4}\b"
)
_MAC_BARE_RE = re.compile(r"\b[0-9A-Fa-f]{12}\b")
_IPV6_RE = re.compile(r"\b[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?:%[A-Za-z0-9._-]+)?")
_IPV6_LEADING_RE = re.compile(
    r"(^|[^\w:>])::(?:[0-9A-Fa-f]{1,4}(?::[0-9A-Fa-f]{1,4}){0,6})?(?:%[A-Za-z0-9._-]+)?"
)
_IPV4_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?:/\d{1,2})?\b")
_SERIAL_RE = re.compile(
    r"\b(?:serial(?:\s*number)?|s/n|sn|service\s*tag|asset\s*tag|imei)"
    r"\s*[:=#-]\s*[A-Za-z0-9][A-Za-z0-9._-]{3,}",
    re.IGNORECASE,
)
_HOST_LABEL_RE = re.compile(
    r"\b(?:hostname|host|computer(?:\s*name)?|machine(?:\s*name)?|fqdn)"
    r"\s*[:=]\s*[A-Za-z0-9][A-Za-z0-9._-]{1,}",
    re.IGNORECASE,
)
_LOCAL_HOST_RE = re.compile(
    r"\b[A-Za-z0-9][A-Za-z0-9-]{0,62}\.(?:local|lan|home|internal|corp|home\.arpa)\b",
    re.IGNORECASE,
)
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
_GROUPED_NUM_RE = re.compile(r"\+?\(?[0-9][0-9 ()\-]{6,28}[0-9]\b")
_LONG_DIGITS_RE = re.compile(r"\b\d{6,}\b")


class SelfCheckError(Exception):
    """Raised when input files, arguments, or output paths are unsafe or invalid."""


@dataclass(frozen=True)
class CheckItem:
    """One checklist item parsed from the alpha tester guide."""

    item_id: str
    section: str
    text: str


@dataclass(frozen=True)
class CheckAnswer:
    """One recorded answer and its anonymized note."""

    item_id: str
    section: str
    text: str
    answer: str
    note: str = ""


@dataclass(frozen=True)
class SelfCheckReport:
    """Complete anonymized self-check report."""

    guide_title: str
    guide_name: str
    date: str
    answers: tuple[CheckAnswer, ...]
    redactions: dict[str, int] = field(default_factory=dict)

    @property
    def summary(self) -> dict[str, int]:
        counts = {"total": len(self.answers), "yes": 0, "no": 0, "skip": 0}
        for entry in self.answers:
            if entry.answer in counts:
                counts[entry.answer] += 1
        return counts

    @property
    def has_failures(self) -> bool:
        return any(entry.answer == "no" for entry in self.answers)


def get_translator(lang: str | None = None, localedir: Path | None = None):
    """Return gettext translator; falls back to English keys when no catalogue exists."""
    try:
        tr = gettext.translation(
            DOMAIN,
            localedir=str(localedir) if localedir else None,
            languages=[lang] if lang else None,
            fallback=True,
        )
        return tr.gettext
    except OSError:
        return gettext.NullTranslations().gettext


def _strip_control_and_invisible(text: str) -> str:
    """Remove control, invisible, and bidi override characters, collapsing whitespace."""
    cleaned = _INVISIBLE_RE.sub("", text)
    chars: list[str] = []
    for ch in cleaned:
        if ch in ("\n", "\r", "\t"):
            chars.append(" ")
        elif unicodedata.category(ch) in ("Cc", "Cf", "Cs"):
            continue
        else:
            chars.append(ch)
    return " ".join("".join(chars).split())


def _safe_read_text(path: Path, max_bytes: int, label: str) -> str:
    """Read a regular, non-symlink UTF-8 file with a strict byte limit."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SelfCheckError(f"{label} must not be a symbolic link: {path}") from exc
        raise SelfCheckError(f"Cannot open {label}: {path} ({exc.strerror or exc})") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise SelfCheckError(f"{label} is not a regular file: {path}")
        if st.st_size > max_bytes:
            raise SelfCheckError(f"{label} exceeds maximum size of {max_bytes} bytes: {path}")
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 16384)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise SelfCheckError(f"{label} exceeds maximum size of {max_bytes} bytes: {path}")
            chunks.append(chunk)
    finally:
        os.close(fd)

    raw = b"".join(chunks)
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SelfCheckError(f"{label} is not valid UTF-8: {path}") from exc


def _safe_write_text(path: Path, content: str) -> None:
    """Write a report safely: refuse symlinks and non-regular targets, mode 0o600."""
    if path.is_symlink():
        raise SelfCheckError(f"Output path must not be a symbolic link: {path}")
    parent = path.parent
    if not parent.exists() or not parent.is_dir():
        raise SelfCheckError(f"Output directory does not exist: {parent}")

    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise SelfCheckError(f"Output path must not be a symbolic link: {path}") from exc
        raise SelfCheckError(f"Cannot write output file: {path} ({exc.strerror or exc})") from exc

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise SelfCheckError(f"Output path is not a regular file: {path}")
        data = content.encode("utf-8")
        view = memoryview(data)
        written = 0
        while written < len(data):
            n = os.write(fd, view[written:])
            if n <= 0:
                raise SelfCheckError(f"Short write while saving output file: {path}")
            written += n
    finally:
        os.close(fd)


def _check_json_depth(value: object, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise SelfCheckError(f"JSON nesting exceeds maximum depth of {MAX_JSON_DEPTH}")
    if isinstance(value, dict):
        for v in value.values():
            _check_json_depth(v, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _check_json_depth(item, depth + 1)


def parse_guide_text(markdown: str) -> tuple[str, list[CheckItem]]:
    """Parse checklist items from alpha-tester-guide Markdown text."""
    raw_lines = markdown.splitlines()
    if len(raw_lines) > MAX_GUIDE_LINES:
        raise SelfCheckError(f"Guide exceeds maximum of {MAX_GUIDE_LINES} lines")

    stripped = _HTML_COMMENT_RE.sub("", markdown)
    lines = stripped.splitlines()

    title = "Vilna Alpha Tester Guide"
    current_section = ""
    items: list[CheckItem] = []
    in_fence = False
    pending_text: str | None = None
    pending_section = ""

    def flush_pending() -> None:
        nonlocal pending_text, pending_section
        if pending_text is None:
            return
        clean_text = _strip_control_and_invisible(pending_text)[:MAX_ITEM_CHARS]
        clean_section = _strip_control_and_invisible(pending_section)[:200]
        if clean_text and clean_section:
            if len(items) >= MAX_ITEMS:
                raise SelfCheckError(f"Guide exceeds maximum of {MAX_ITEMS} checklist items")
            item_id = f"C{len(items) + 1:02d}"
            items.append(CheckItem(item_id=item_id, section=clean_section, text=clean_text))
        pending_text = None
        pending_section = ""

    for line in lines:
        if _FENCE_RE.match(line):
            flush_pending()
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        h1 = _H1_RE.match(line)
        if h1:
            flush_pending()
            clean_h1 = _strip_control_and_invisible(h1.group(1))
            if clean_h1:
                title = clean_h1[:200]
            continue

        h2 = _H2_RE.match(line)
        if h2:
            flush_pending()
            current_section = _strip_control_and_invisible(h2.group(1))
            continue

        if not current_section:
            continue

        item_match = _ITEM_RE.match(line)
        if item_match:
            flush_pending()
            pending_section = current_section
            pending_text = item_match.group(1)
            continue

        if pending_text is not None and line.startswith(("  ", "\t")) and line.strip():
            pending_text = f"{pending_text} {line.strip()}"
        elif not line.strip():
            flush_pending()

    flush_pending()
    if not items:
        raise SelfCheckError("No checklist items found in guide")
    return title, items


def parse_guide_file(path: Path) -> tuple[str, list[CheckItem]]:
    """Safely read and parse a guide Markdown file."""
    text = _safe_read_text(path, MAX_GUIDE_BYTES, "Guide file")
    return parse_guide_text(text)


def _is_valid_ipv4(match_text: str) -> bool:
    addr = match_text.split("/", 1)[0]
    parts = addr.split(".")
    if len(parts) != 4:
        return False
    return all(part.isdigit() and 0 <= int(part) <= 255 for part in parts)


def _is_ipv6(match_text: str) -> bool:
    core = match_text.split("%", 1)[0]
    has_hex_alpha = any(c in "abcdefABCDEF" for c in core)
    return "::" in core or has_hex_alpha or core.count(":") == 7


def _is_hex_mac(match_text: str) -> bool:
    return any(c in "abcdefABCDEF" for c in match_text)


def _is_iban(match_text: str) -> bool:
    return sum(c.isdigit() for c in match_text) >= 10


def _is_phone_or_card(match_text: str) -> bool:
    if _DATE_RE.match(match_text):
        return False
    digits = sum(c.isdigit() for c in match_text)
    if not (9 <= digits <= 19):
        return False
    stripped = match_text.lstrip("+(")
    if match_text.startswith("+") or stripped.startswith("0"):
        return True
    groups = re.split(r"\D+", match_text)
    return any(len(g) > 2 for g in groups if g)


def anonymize_text(
    text: str,
    *,
    extra_terms: Sequence[str] = (),
) -> tuple[str, dict[str, int]]:
    """Scrub personal data, paths, network addresses, and secrets from free text.

    Returns (anonymized_text, redaction_counts).
    """
    cleaned = _strip_control_and_invisible(text)
    # Normalize fullwidth/small @ so obfuscated emails are caught reliably.
    cleaned = cleaned.replace("\uff20", "@").replace("\ufe6b", "@")
    counts: dict[str, int] = {}

    def bump(kind: str, n: int = 1) -> None:
        if n > 0:
            counts[kind] = counts.get(kind, 0) + n

    def sub_all(pattern: re.Pattern[str], placeholder: str, kind: str) -> None:
        nonlocal cleaned
        cleaned, n = pattern.subn(placeholder, cleaned)
        bump(kind, n)

    def sub_if(
        pattern: re.Pattern[str],
        placeholder: str,
        kind: str,
        predicate,
    ) -> None:
        nonlocal cleaned

        def repl(m: re.Match[str]) -> str:
            val = m.group(0)
            if predicate(val):
                bump(kind, 1)
                return placeholder
            return val

        cleaned = pattern.sub(repl, cleaned)

    # 1. Explicit caller-supplied sensitive terms (longest first).
    valid_terms = sorted(
        {t.strip() for t in extra_terms if isinstance(t, str) and len(t.strip()) >= 3},
        key=len,
        reverse=True,
    )[:MAX_REDACT_TERMS]
    for term in valid_terms:
        pat = re.compile(re.escape(term), re.IGNORECASE)
        cleaned, n = pat.subn("<redacted>", cleaned)
        bump("custom", n)

    # 2. Secrets, keys, tokens, auth headers, recovery keys.
    sub_all(_PEM_RE, "<secret>", "secret")
    sub_all(_KNOWN_TOKEN_RE, "<secret>", "secret")
    sub_all(_AUTH_HEADER_RE, "<secret>", "secret")
    sub_all(_SECRET_ASSIGN_RE, "<secret>", "secret")
    sub_all(_RECOVERY_KEY_RE, "<secret>", "secret")

    # 3. Emails and URLs.
    sub_all(_MAILTO_RE, "<email>", "email")
    sub_all(_URL_RE, "<url>", "url")
    sub_all(_EMAIL_RE, "<email>", "email")

    # 4. Home and user paths.
    sub_all(_HOME_PATH_RE, "<path>", "path")

    # 5. UUIDs and MAC addresses.
    sub_all(_UUID_RE, "<id>", "id")
    sub_all(_MAC_RE, "<mac>", "mac")
    sub_if(_MAC_BARE_RE, "<mac>", "mac", _is_hex_mac)

    # 6. IPv6 and IPv4 addresses.
    sub_if(_IPV6_RE, "<ip>", "ip", _is_ipv6)

    def _repl_ipv6_lead(m: re.Match[str]) -> str:
        bump("ip", 1)
        return f"{m.group(1)}<ip>"

    cleaned = _IPV6_LEADING_RE.sub(_repl_ipv6_lead, cleaned)
    sub_if(_IPV4_RE, "<ip>", "ip", _is_valid_ipv4)

    # 7. Serial numbers and hostnames.
    sub_all(_SERIAL_RE, "<serial>", "serial")
    sub_all(_HOST_LABEL_RE, "<host>", "host")
    sub_all(_LOCAL_HOST_RE, "<host>", "host")

    # 8. IBANs, phone/card numbers, long digit sequences.
    sub_if(_IBAN_RE, "<n>", "number", _is_iban)
    sub_if(_GROUPED_NUM_RE, "<n>", "number", _is_phone_or_card)
    sub_all(_LONG_DIGITS_RE, "<n>", "number")

    return cleaned[:MAX_NOTE_CHARS], counts


def _escape_md_cell(text: str) -> str:
    """Escape Markdown table delimiters without corrupting <placeholder> tokens."""
    escaped = text.replace("\\", "\\\\").replace("|", "\\|").replace("`", "\\`")
    escaped = escaped.replace("[", "\\[").replace("]", "\\]")
    return escaped


def normalize_answer(raw: str) -> str | None:
    """Normalize a user answer string to 'yes', 'no', 'skip', 'quit', or None."""
    token = _strip_control_and_invisible(raw).strip().lower()
    if token in _YES_TOKENS:
        return "yes"
    if token in _NO_TOKENS:
        return "no"
    if token in _SKIP_TOKENS:
        return "skip"
    if token in _QUIT_TOKENS:
        return "quit"
    return None


def load_answers_file(path: Path) -> dict[str, tuple[str, str]]:
    """Load scripted answers from a JSON file safely."""
    raw = _safe_read_text(path, MAX_ANSWERS_BYTES, "Answers file")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SelfCheckError(f"Answers file is not valid JSON: {exc.msg}") from exc
    _check_json_depth(data)

    if not isinstance(data, dict):
        raise SelfCheckError("Answers file root must be a JSON object")

    source = data.get("answers", data)
    parsed: dict[str, tuple[str, str]] = {}

    if isinstance(source, list):
        for entry in source:
            if not isinstance(entry, dict):
                raise SelfCheckError("Each item in 'answers' list must be a JSON object")
            item_id = entry.get("id")
            raw_ans = entry.get("answer")
            raw_note = entry.get("note", "")
            if not isinstance(item_id, str) or not isinstance(raw_ans, str):
                raise SelfCheckError("Each answer entry requires string 'id' and 'answer'")
            if not isinstance(raw_note, str):
                raise SelfCheckError(f"Answer note for {item_id} must be a string")
            norm = normalize_answer(raw_ans)
            if norm not in VALID_ANSWERS:
                raise SelfCheckError(f"Invalid answer {raw_ans!r} for {item_id}")
            parsed[item_id.strip()] = (norm, raw_note)
    elif isinstance(source, dict):
        for item_id, val in source.items():
            if not isinstance(item_id, str):
                raise SelfCheckError("Answer keys must be strings")
            if isinstance(val, str):
                norm = normalize_answer(val)
                note = ""
            elif isinstance(val, dict):
                raw_ans = val.get("answer")
                raw_note = val.get("note", "")
                if not isinstance(raw_ans, str) or not isinstance(raw_note, str):
                    raise SelfCheckError(f"Invalid answer object for {item_id}")
                norm = normalize_answer(raw_ans)
                note = raw_note
            else:
                raise SelfCheckError(f"Answer for {item_id} must be a string or object")
            if norm not in VALID_ANSWERS:
                raise SelfCheckError(f"Invalid answer for {item_id}")
            parsed[item_id.strip()] = (norm, note)
    else:
        raise SelfCheckError("'answers' must be a JSON object or list")

    return parsed


def collect_interactive_answers(
    items: Sequence[CheckItem],
    stdin: TextIO,
    stdout: TextIO,
    *,
    tr=None,
) -> dict[str, tuple[str, str]]:
    """Run the interactive step-by-step checklist prompt."""
    _ = tr or get_translator()
    results: dict[str, tuple[str, str]] = {}
    total = len(items)

    stdout.write(
        _("Answer each step with yes (y), no (n), skip (s), or quit (q). Offline only.") + "\n\n"
    )
    stdout.flush()

    for idx, item in enumerate(items, start=1):
        stdout.write(f"[{idx:02d}/{total:02d}] ({item.item_id}) {item.section}\n")
        stdout.write(f"  {item.text}\n")
        stdout.flush()

        chosen: str | None = None
        for _attempt in range(MAX_INVALID_ATTEMPTS):
            stdout.write(_("  Result [y/n/s/q]: "))
            stdout.flush()
            try:
                line = stdin.readline()
            except KeyboardInterrupt:
                stdout.write("\n" + _("Interrupted; remaining items marked as skipped.") + "\n")
                return results
            if line == "":
                stdout.write("\n" + _("End of input; remaining items marked as skipped.") + "\n")
                return results
            norm = normalize_answer(line)
            if norm == "quit":
                stdout.write(_("Stopped early; remaining items marked as skipped.") + "\n")
                return results
            if norm in VALID_ANSWERS:
                chosen = norm
                break
            stdout.write(_("  Please enter y (yes), n (no), s (skip), or q (quit).") + "\n")

        if chosen is None:
            stdout.write(_("  Too many invalid answers; marking as skipped.") + "\n")
            chosen = "skip"

        stdout.write(_("  Optional short note (Enter to leave blank): "))
        stdout.flush()
        try:
            note_line = stdin.readline()
        except KeyboardInterrupt:
            results[item.item_id] = (chosen, "")
            stdout.write("\n" + _("Interrupted; remaining items marked as skipped.") + "\n")
            return results
        if note_line == "":
            results[item.item_id] = (chosen, "")
            stdout.write("\n" + _("End of input; remaining items marked as skipped.") + "\n")
            return results
        results[item.item_id] = (chosen, note_line.strip())

    return results


def build_report(
    guide_title: str,
    guide_name: str,
    items: Sequence[CheckItem],
    raw_answers: Mapping[str, tuple[str, str]],
    *,
    date_str: str,
    extra_redact: Sequence[str] = (),
) -> SelfCheckReport:
    """Build an anonymized SelfCheckReport from checklist items and raw answers."""
    if not _DATE_RE.match(date_str):
        raise SelfCheckError(f"Invalid date (expected YYYY-MM-DD): {date_str}")

    total_redactions: dict[str, int] = {}
    records: list[CheckAnswer] = []

    for item in items:
        ans, raw_note = raw_answers.get(item.item_id, ("skip", ""))
        if ans not in VALID_ANSWERS:
            raise SelfCheckError(f"Invalid answer {ans!r} for {item.item_id}")
        anon_note, counts = anonymize_text(raw_note, extra_terms=extra_redact)
        for kind, count in counts.items():
            total_redactions[kind] = total_redactions.get(kind, 0) + count
        records.append(
            CheckAnswer(
                item_id=item.item_id,
                section=item.section,
                text=item.text,
                answer=ans,
                note=anon_note,
            )
        )

    return SelfCheckReport(
        guide_title=guide_title,
        guide_name=guide_name,
        date=date_str,
        answers=tuple(records),
        redactions=dict(sorted(total_redactions.items())),
    )


def format_report_markdown(report: SelfCheckReport) -> str:
    """Render the anonymized report as human-readable Markdown."""
    s = report.summary
    lines = [
        "# Vilna Alpha Tester Self-Check Report (Anonymized)",
        "",
        f"- Guide: `{_escape_md_cell(report.guide_name)}` ({_escape_md_cell(report.guide_title)})",
        f"- Date: {report.date}",
        f"- Summary: {s['yes']} yes, {s['no']} no, {s['skip']} skipped (total {s['total']})",
        "- Network: none (generated offline; review before sharing)",
    ]
    if report.redactions:
        red_str = ", ".join(f"{k}={v}" for k, v in report.redactions.items())
        lines.append(f"- Redactions applied: {red_str}")
    else:
        lines.append("- Redactions applied: none")

    lines.extend(
        [
            "",
            "| ID | Section | Check | Result | Note (anonymized) |",
            "|---|---|---|---|---|",
        ]
    )
    for entry in report.answers:
        lines.append(
            f"| {entry.item_id} "
            f"| {_escape_md_cell(entry.section)} "
            f"| {_escape_md_cell(entry.text)} "
            f"| {entry.answer} "
            f"| {_escape_md_cell(entry.note)} |"
        )
    lines.append("")
    return "\n".join(lines)


def format_report_json(report: SelfCheckReport) -> str:
    """Render the anonymized report as deterministic JSON."""
    payload = {
        "schema": 1,
        "anonymized": True,
        "network_used": False,
        "guide": report.guide_name,
        "guide_title": report.guide_title,
        "date": report.date,
        "summary": report.summary,
        "redactions": report.redactions,
        "results": [
            {
                "id": entry.item_id,
                "section": entry.section,
                "text": entry.text,
                "answer": entry.answer,
                "note": entry.note,
            }
            for entry in report.answers
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def confirm_review_before_save(
    output_path: Path,
    stdin: TextIO,
    stdout: TextIO,
    *,
    tr=None,
) -> bool:
    """Ask the tester to confirm saving after reading the full anonymized report."""
    _ = tr or get_translator()
    stdout.write(
        _("Have you read the full anonymized report above? Save to %s? [y/N]: ") % output_path
    )
    stdout.flush()
    try:
        line = stdin.readline()
    except KeyboardInterrupt:
        stdout.write("\n")
        return False
    if line == "":
        stdout.write("\n")
        return False
    return normalize_answer(line) == "yes"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tester_selfcheck.py",
        description=(
            "Offline alpha-tester self-check from docs/alpha-tester-guide.md. "
            f"Requires {ENV_FLAG}=1 or --enable."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=f"Enable the tool (alternative to {ENV_FLAG}=1).",
    )
    parser.add_argument(
        "--guide",
        type=Path,
        default=DEFAULT_GUIDE,
        help="Path to alpha-tester-guide.md.",
    )
    parser.add_argument(
        "--answers",
        type=Path,
        default=None,
        help="Optional JSON file with scripted answers (non-interactive mode).",
    )
    parser.add_argument(
        "--format",
        choices=("md", "json"),
        default="md",
        help="Report format: md (default) or json.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional file path to save the anonymized report after review.",
    )
    parser.add_argument(
        "--confirm-save",
        action="store_true",
        help="Confirm saving --output without prompting (for automated runs after review).",
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Report date in YYYY-MM-DD format (default: today UTC).",
    )
    parser.add_argument(
        "--redact",
        action="append",
        default=[],
        help="Additional literal term to scrub from notes (repeatable).",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        dest="list_only",
        help="List parsed checklist items and exit without prompting.",
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    env: Mapping[str, str] | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    environ = os.environ if env is None else env
    in_stream = sys.stdin if stdin is None else stdin
    out_stream = sys.stdout if stdout is None else stdout
    err_stream = sys.stderr if stderr is None else stderr
    _ = get_translator()

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return code

    if not args.enable and environ.get(ENV_FLAG) != "1":
        err_stream.write(
            _("Disabled by default. Set %s=1 or pass --enable to run.") % ENV_FLAG + "\n"
        )
        return 2

    try:
        guide_title, items = parse_guide_file(args.guide)
    except SelfCheckError as exc:
        err_stream.write(f"error: {exc}\n")
        return 2

    if args.list_only:
        for item in items:
            out_stream.write(f"{item.item_id}\t{item.section}\t{item.text}\n")
        return 0

    date_str = args.date or dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    if not _DATE_RE.match(date_str):
        err_stream.write(f"error: Invalid --date (expected YYYY-MM-DD): {date_str}\n")
        return 2

    try:
        if args.answers is not None:
            raw_answers = load_answers_file(args.answers)
        else:
            raw_answers = collect_interactive_answers(items, in_stream, out_stream, tr=_)

        report = build_report(
            guide_title=guide_title,
            guide_name=args.guide.name,
            items=items,
            raw_answers=raw_answers,
            date_str=date_str,
            extra_redact=args.redact,
        )
    except SelfCheckError as exc:
        err_stream.write(f"error: {exc}\n")
        return 2

    rendered = (
        format_report_json(report) if args.format == "json" else format_report_markdown(report)
    )

    # Always show the complete anonymized report for review before saving or sharing.
    out_stream.write("--- BEGIN ANONYMIZED REPORT ---\n")
    out_stream.write(rendered)
    out_stream.write("--- END ANONYMIZED REPORT ---\n")
    out_stream.flush()

    if args.output is not None:
        approved = args.confirm_save or confirm_review_before_save(
            args.output, in_stream, out_stream, tr=_
        )
        if not approved:
            out_stream.write(_("Report not saved.") + "\n")
            return 1
        try:
            _safe_write_text(args.output, rendered)
        except SelfCheckError as exc:
            err_stream.write(f"error: {exc}\n")
            return 2
        out_stream.write(_("Saved anonymized report to %s") % args.output + "\n")

    return 1 if report.has_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
