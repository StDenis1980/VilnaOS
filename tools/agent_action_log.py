#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader and checker of an agent's action log for "What Gloxi did".

The log is JSONL, one record per action, each record linked to the one before
by a hash. This tool only reads: it never writes, repairs or trims a log, and it
runs nothing from a log. Everything in a log is untrusted input.

Record fields:
  ts            ISO 8601 time in UTC, ending in "Z"
  actor         "gloxi", "user" or "agent:<id>" (id: 1-64 of A-Z a-z 0-9 . _ -)
  tool          the tool that was called, 1-128 characters
  risk          "R0" to "R4"
  args_summary  a string of at most 200 characters, already cleaned by the writer
  result        "ok", "denied", "error" or "undone"
  snapshot_id   optional, 1-128 characters
  prev_hash     hash of the record before, or 64 zeros for the first record
  hash          SHA-256 of the previous hash and the canonical JSON of the record

The hash: sha256(prev_hash as 64 ASCII characters + canonical JSON of the record
without its "hash" field). Canonical JSON is what
json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
writes. A record carries exactly the fields above (snapshot_id may be left out).

An optional head file "<log>.head" ({"records": N, "hash": H}, the same shape as
the head of the action journal of the security layer) shows that records were
cut off the end: a chain alone cannot show that.

Commands:
  verify        read the log and check its fields, hashes and chain
  summary       count the actions by risk and by result, list the undone ones
  redact-check  look in args_summary for home paths, emails, long tokens, IBANs

The command line works only with VILNA_AGENT_ACTION_LOG=1 (off by default).
Exit code: 0 no problems, 1 problems found, 2 wrong call, switched off, or the
log cannot be read.
"""

from __future__ import annotations

import argparse
import gettext
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

DOMAIN = "vilna-agent-action-log"
ENV_FLAG = "VILNA_AGENT_ACTION_LOG"

MAX_FILE = 20 * 1024 * 1024  # the brief: 20 MB
MAX_LINES = 100_000  # the brief: 100 thousand lines
MAX_LINE = 16 * 1024  # one flat record of short strings is far below 1 KiB
MAX_DEPTH = 4  # a record is a flat object; arrays or objects inside add levels
MAX_HEAD = 1024
MAX_PROBLEMS = 1000  # problems kept; more are counted only
MAX_LISTED = 1000  # undone actions listed in a summary
MAX_SHOWN = 120  # characters of a value from the log shown in a message
FUTURE_SLACK = timedelta(minutes=5)  # clocks differ a little
ARGS_MAX = 200
SUMMARY_MAX = 200

GENESIS = "0" * 64
REQUIRED = ("ts", "actor", "tool", "risk", "args_summary", "result", "prev_hash", "hash")
OPTIONAL = ("snapshot_id",)
RISKS = ("R0", "R1", "R2", "R3", "R4")
RESULTS = ("ok", "denied", "error", "undone")

LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

ERROR, WARNING = "error", "warning"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it (the tools of the repo do this)."""
    return text


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN, localedir=localedir, languages=[lang] if lang else None, fallback=True
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        # A translation is data too: it must keep the same placeholders.
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
ENGLISH = Translator.__new__(Translator)
ENGLISH._t = gettext.NullTranslations()


# --- messages (English gettext keys) ---------------------------------------------------

M = {
    "not_object": N_("line {line}: the line is not a JSON object."),
    "bad_json": N_("line {line}: the line is not valid JSON."),
    "bad_utf8": N_("line {line}: the line is not valid UTF-8 text."),
    "nul": N_("line {line}: the line contains a NUL byte."),
    "bom": N_("line {line}: the file starts with a byte order mark."),
    "long_line": N_("line {line}: the line is longer than {limit} bytes."),
    "deep": N_("line {line}: the JSON is nested deeper than {limit} levels."),
    "repeated_key": N_("line {line}: the key {key} is given more than once."),
    "bad_constant": N_("line {line}: NaN or Infinity is not allowed in JSON."),
    "blank": N_("line {line}: the line is empty."),
    "truncated": N_(
        "line {line}: the last line is cut off (no line end, or the JSON is incomplete)."
    ),
    "too_big": N_("the log is larger than {limit} bytes."),
    "too_many_lines": N_("the log has more than {limit} lines."),
    "missing_field": N_("line {line}: the field {key} is missing."),
    "unknown_field": N_("line {line}: the field {key} is not a field of a record."),
    "not_string": N_("line {line}: the field {key} is not a string."),
    "bad_ts": N_("line {line}: ts is not an ISO 8601 time in UTC ending in Z."),
    "future": N_("line {line}: ts is in the future."),
    "backwards": N_("line {line}: ts is earlier than the time of the record before."),
    "bad_actor": N_("line {line}: actor is not gloxi, user or agent:<id>."),
    "lookalike_actor": N_(
        "line {line}: actor has characters that only look like the letters of gloxi, user or agent."
    ),
    "bad_tool": N_("line {line}: tool is empty, too long or has control characters."),
    "lookalike_tool": N_(
        "line {line}: tool has characters of mixed alphabets or look-alike letters."
    ),
    "bad_risk": N_("line {line}: risk is not R0, R1, R2, R3 or R4."),
    "bad_result": N_("line {line}: result is not ok, denied, error or undone."),
    "long_args": N_("line {line}: args_summary is longer than {limit} characters."),
    "hidden_chars": N_("line {line}: the field {key} has hidden or direction-changing characters."),
    "bad_snapshot": N_("line {line}: snapshot_id is not a short non-empty string."),
    "bad_hash": N_("line {line}: the field {key} is not 64 lower-case hexadecimal characters."),
    "bad_genesis": N_("line {line}: the first record does not start from the zero hash."),
    "changed": N_("line {line}: the record does not match its hash: it was changed."),
    "duplicate": N_("line {line}: the same hash as on line {other}: a record was copied."),
    "deleted": N_(
        "line {line}: the chain is broken: it links past the record before, "
        "so a record was deleted or changed."
    ),
    "reordered": N_(
        "line {line}: the chain is broken: the record links to one that comes later, "
        "so records were reordered."
    ),
    "broken": N_(
        "line {line}: the chain is broken: a record was changed, deleted or moved, "
        "or the start of the log was cut off."
    ),
    "cut_tail": N_("the end of the log was cut off: {count} records, its head says {head}."),
    "head_mismatch": N_("the log does not match its head at record {count}."),
    "head_bad": N_("the head file of the log is not a head."),
    "head_longer": N_(
        "the head of the log counts {head} records, the log has {count}: "
        "records were added after the head was written, or the head is old."
    ),
    "more_problems": N_("{count} more problems are not listed."),
    "verify_ok": N_("{count} records: the log and its chain are in order."),
    "verify_bad": N_("{count} records: {errors} errors, {warnings} warnings."),
    "summary_head": N_("{count} actions since {since}."),
    "summary_all": N_("{count} actions."),
    "by_risk": N_("By risk:"),
    "by_result": N_("By result:"),
    "undone_head": N_("Undone actions: {count}"),
    "undone_item": N_("line {line}: {ts} {actor} {tool} ({risk})"),
    "more_undone": N_("{count} more undone actions are not listed."),
    "redact_item": N_("line {line}: {kind} in args_summary."),
    "redact_none": N_("{count} records: nothing private found in args_summary."),
    "redact_found": N_("{count} records: {found} findings in args_summary."),
    "kind_home": N_("a path in a home folder"),
    "kind_email": N_("an email address"),
    "kind_hex": N_("a long hexadecimal token"),
    "kind_base64": N_("a long base64 token"),
    "kind_iban": N_("an IBAN"),
    "kind_hidden": N_("hidden characters that can hide private data"),
    "switched_off": N_(
        "The agent action log reader is switched off. Set VILNA_AGENT_ACTION_LOG=1 to use it."
    ),
    "cannot_read": N_("the log cannot be read: {why}"),
    "not_regular": N_("the log is not a regular file."),
    "missing": N_("the log does not exist."),
    "denied": N_("the log cannot be opened (no permission)."),
    "bad_since": N_("--since is not an ISO 8601 time."),
    "bad_lang": N_("--lang must be one of the 15 languages."),
    "empty": N_("the log is empty."),
}


class LogError(Exception):
    """The log cannot be read at all. The message key is in M."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


@dataclass(frozen=True)
class Problem:
    line: int
    code: str
    severity: str
    params: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Record:
    line: int
    data: Mapping[str, Any]  # the parsed object as it is; fields may be wrong
    valid: bool  # every field has the right shape


@dataclass
class ParseResult:
    records: list[Record]
    problems: list[Problem]
    lines: int = 0
    size: int = 0
    dropped: int = 0  # problems beyond MAX_PROBLEMS


# --- showing values from the log -------------------------------------------------------

_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_ZERO_WIDTH = frozenset("\u200b\u200c\u200d\u2060\ufeff\u00ad\u180e")


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    """A value from the log, safe to print: no control, hidden or bidi characters, short."""
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=True, default=str)
    out = []
    for ch in text[: limit + 1]:
        cat = unicodedata.category(ch)
        if cat[0] == "C" or ch in _BIDI or ch in _ZERO_WIDTH or cat in ("Zl", "Zp"):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    s = "".join(out)
    if len(text) > limit:
        s = s[:limit] + "..."
    return s


def format_problem(p: Problem, t: Translator = ENGLISH, path: str | None = None) -> str:
    key = M.get(p.code, p.code)
    params = {k: (shown(v) if isinstance(v, str) else v) for k, v in p.params.items()}
    params.setdefault("line", p.line)
    try:
        text = t(key).format(**params).replace("{line}", str(p.line))
    except (KeyError, IndexError, ValueError):
        text = key
    where = f"{shown(path, 300)}: " if path else ""
    return f"{where}{p.severity}: [{p.code}] {text}"


# --- reading ---------------------------------------------------------------------------


def _open_regular(path: str) -> int:
    """Open a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise LogError("missing") from None
    except PermissionError:
        raise LogError("denied") from None
    except OSError as e:
        # ELOOP: a symbolic link.
        if getattr(e, "errno", None) == 40:
            raise LogError("not_regular") from None
        raise LogError("cannot_read", why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise LogError("not_regular")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_bytes(path: str, limit: int = MAX_FILE) -> bytes:
    fd = _open_regular(path)
    try:
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise LogError("too_big", limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise LogError("cannot_read", why=type(e).__name__) from None
    finally:
        os.close(fd)


class _Dup(ValueError):
    def __init__(self, key: str) -> None:
        super().__init__(key)
        self.key = key


class _Const(ValueError):
    pass


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in pairs:
        if k in out:
            raise _Dup(k)
        out[k] = v
    return out


def _no_const(name: str) -> Any:
    raise _Const(name)


def _depth(text: str) -> int:
    """Deepest nesting of { and [ outside strings."""
    depth = best = 0
    in_str = esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
            best = max(best, depth)
        elif ch in "}]":
            depth -= 1
    return best


def _loads(text: str) -> Any:
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_no_const)


# --- fields ----------------------------------------------------------------------------

_TS = re.compile(
    r"^([0-9]{4})-([0-9]{2})-([0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?Z$"
)
_ACTOR_ID = re.compile(r"^agent:[A-Za-z0-9._-]{1,64}$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

# Letters of other alphabets and full-width forms that look like Latin letters.
_FOLD = {
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x", "і": "i",
    "ѕ": "s", "ј": "j", "ԁ": "d", "һ": "h", "ӏ": "l", "ԛ": "q", "ԝ": "w", "ѵ": "v",
    "А": "A", "В": "B", "Е": "E", "К": "K", "М": "M", "Н": "H", "О": "O", "Р": "P",
    "С": "C", "Т": "T", "Х": "X", "Ѕ": "S", "Ј": "J",
    "α": "a", "ο": "o", "ρ": "p", "ν": "v", "ι": "i", "κ": "k", "τ": "t", "χ": "x",
    "Α": "A", "Β": "B", "Ε": "E", "Ζ": "Z", "Η": "H", "Ι": "I", "Κ": "K", "Μ": "M",
    "Ν": "N", "Ο": "O", "Ρ": "P", "Τ": "T", "Υ": "Y", "Χ": "X",
    "ɡ": "g", "ⅼ": "l", "ℓ": "l", "ո": "n", "ս": "u",
}  # fmt: skip


def fold(text: str) -> str:
    """The text with full-width forms and look-alike letters turned into Latin ones."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(_FOLD.get(ch, ch) for ch in text)


def _hidden(text: str) -> bool:
    for ch in text:
        if ch in _BIDI or ch in _ZERO_WIDTH or unicodedata.category(ch)[0] == "C":
            return True
    return False


def parse_ts(value: str) -> datetime | None:
    m = _TS.match(value)
    if not m:
        return None
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    frac = m.group(7) or "0"
    try:
        return datetime(y, mo, d, h, mi, s, int(frac.ljust(6, "0")), tzinfo=UTC)
    except ValueError:
        return None


def actor_ok(value: str) -> bool:
    return value in ("gloxi", "user") or bool(_ACTOR_ID.match(value))


def _script_of(ch: str) -> str | None:
    if not ch.isalpha():
        return None
    try:
        name = unicodedata.name(ch)
    except ValueError:
        return "?"
    for s in ("LATIN", "CYRILLIC", "GREEK", "ARMENIAN"):
        if name.startswith(s):
            return s
    return name.split()[0]


def mixed_or_lookalike(text: str) -> bool:
    scripts = {s for s in (_script_of(c) for c in text) if s}
    if len(scripts) > 1:
        return True
    return any(
        ch in _FOLD
        or (
            ord(ch) > 0x7F
            and unicodedata.normalize("NFKC", ch) != ch
            and ch.isascii() is False
            and fold(ch).isascii()
        )
        for ch in text
    )


def canonical(record: Mapping[str, Any]) -> bytes:
    body = {k: v for k, v in record.items() if k != "hash"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def compute_hash(prev_hash: str, record: Mapping[str, Any]) -> str:
    try:
        body = canonical(record)
    except UnicodeEncodeError:
        # A lone surrogate (from "\ud800" in the JSON) cannot be hashed; no writer makes one.
        body = json.dumps(
            {k: v for k, v in record.items() if k != "hash"},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("ascii")
    return hashlib.sha256(prev_hash.encode("ascii") + body).hexdigest()


class _Sink:
    def __init__(self) -> None:
        self.items: list[Problem] = []
        self.dropped = 0

    def add(self, line: int, code: str, severity: str = ERROR, **params: Any) -> None:
        if len(self.items) >= MAX_PROBLEMS:
            self.dropped += 1
            return
        self.items.append(Problem(line, code, severity, params))


def check_fields(
    line: int, obj: Mapping[str, Any], sink: _Sink, now: datetime
) -> tuple[bool, datetime | None]:
    ok = True
    for key in REQUIRED:
        if key not in obj:
            sink.add(line, "missing_field", key=key)
            ok = False
    for key in obj:
        if key not in REQUIRED and key not in OPTIONAL:
            sink.add(line, "unknown_field", key=key)
            ok = False
    strings: dict[str, str] = {}
    for key in (*REQUIRED, *OPTIONAL):
        if key in obj:
            if isinstance(obj[key], str):
                strings[key] = obj[key]
            else:
                sink.add(line, "not_string", key=key)
                ok = False
    for key, value in strings.items():
        if key != "args_summary" and _hidden(value):
            sink.add(line, "hidden_chars", key=key)
            ok = False
    when = None
    if "ts" in strings:
        when = parse_ts(strings["ts"])
        if when is None:
            sink.add(line, "bad_ts")
            ok = False
        elif when > now + FUTURE_SLACK:
            sink.add(line, "future")
            ok = False
    if "actor" in strings:
        a = strings["actor"]
        if not actor_ok(a):
            if fold(a) != a and actor_ok(fold(a)):
                sink.add(line, "lookalike_actor")
            else:
                sink.add(line, "bad_actor")
            ok = False
    if "tool" in strings:
        t = strings["tool"]
        if not t or len(t) > 128 or t != t.strip():
            sink.add(line, "bad_tool")
            ok = False
        elif mixed_or_lookalike(t):
            sink.add(line, "lookalike_tool", WARNING)
    if "risk" in strings and strings["risk"] not in RISKS:
        sink.add(line, "bad_risk")
        ok = False
    if "result" in strings and strings["result"] not in RESULTS:
        sink.add(line, "bad_result")
        ok = False
    if "args_summary" in strings:
        a = strings["args_summary"]
        if len(a) > ARGS_MAX:
            sink.add(line, "long_args", limit=ARGS_MAX)
            ok = False
        if _hidden(a):
            sink.add(line, "hidden_chars", WARNING, key="args_summary")
    if "snapshot_id" in strings:
        s = strings["snapshot_id"]
        if not s or len(s) > 128:
            sink.add(line, "bad_snapshot")
            ok = False
    for key in ("prev_hash", "hash"):
        if key in strings and not _HEX64.match(strings[key]):
            sink.add(line, "bad_hash", key=key)
            ok = False
    return ok, when


def parse(path: str | os.PathLike[str], *, now: datetime | None = None) -> ParseResult:
    """Read a log. Raises LogError when it cannot be read at all (missing, not a file, too big)."""
    now = now or datetime.now(UTC)
    data = read_bytes(os.fspath(path))
    sink = _Sink()
    records: list[Record] = []
    raw_lines = data.split(b"\n")
    ends_nl = data.endswith(b"\n")
    if ends_nl:
        raw_lines = raw_lines[:-1]
    if len(raw_lines) > MAX_LINES:
        raise LogError("too_many_lines", limit=MAX_LINES)
    if data.startswith(b"\xef\xbb\xbf"):
        sink.add(1, "bom")
        raw_lines[0] = raw_lines[0][3:] if raw_lines else b""
    last_when: datetime | None = None
    for i, raw in enumerate(raw_lines, start=1):
        last = i == len(raw_lines)
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        if len(raw) > MAX_LINE:
            sink.add(i, "long_line", limit=MAX_LINE)
            continue
        if b"\x00" in raw:
            sink.add(i, "nul")
            continue
        if not raw.strip():
            if last and not ends_nl and raw == b"":
                continue
            sink.add(i, "blank", WARNING)
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            sink.add(i, "bad_utf8")
            continue
        if _depth(text) > MAX_DEPTH:
            sink.add(i, "deep", limit=MAX_DEPTH)
            continue
        try:
            obj = _loads(text)
        except _Dup as e:
            sink.add(i, "repeated_key", key=e.key)
            continue
        except _Const:
            sink.add(i, "bad_constant")
            continue
        except (ValueError, RecursionError):
            if last and not ends_nl:
                sink.add(i, "truncated")
            else:
                sink.add(i, "bad_json")
            continue
        if last and not ends_nl and not isinstance(obj, dict):
            sink.add(i, "truncated")
            continue
        if not isinstance(obj, dict):
            sink.add(i, "not_object")
            continue
        valid, when = check_fields(i, obj, sink, now)
        if when is not None:
            if last_when is not None and when < last_when:
                sink.add(i, "backwards", WARNING)
            last_when = when
        records.append(Record(i, obj, valid))
    if not raw_lines or (len(raw_lines) == 1 and not raw_lines[0].strip()):
        pass
    return ParseResult(records, sink.items, len(raw_lines), len(data), sink.dropped)


# --- chain -----------------------------------------------------------------------------


def _h(rec: Record, key: str) -> str | None:
    v = rec.data.get(key)
    return v if isinstance(v, str) and _HEX64.match(v) else None


def verify_chain(records: Sequence[Record]) -> list[Problem]:
    """Find changed, deleted, reordered or copied records. Records are those parse() returned."""
    sink = _Sink()
    seen: dict[str, int] = {}
    hash_pos: dict[str, int] = {}
    for n, rec in enumerate(records):
        h = _h(rec, "hash")
        if h is not None and h not in hash_pos:
            hash_pos[h] = n
    expected: str | None = GENESIS
    # Hashes of records before the one just before, to see a link that jumps back.
    earlier: set[str] = set()
    previous: str | None = None
    for n, rec in enumerate(records):
        h, p = _h(rec, "hash"), _h(rec, "prev_hash")
        if previous is not None:
            earlier.add(previous)
        if h is None or p is None:
            # Already reported as a field problem; the next record is checked against this one
            # only if this one has a hash.
            previous = expected
            expected = h
            continue
        if h in seen:
            sink.add(rec.line, "duplicate", other=seen[h])
        else:
            seen[h] = rec.line
        intact = compute_hash(p, rec.data) == h
        if not intact:
            sink.add(rec.line, "changed")
        if p != expected:
            if n == 0:
                sink.add(rec.line, "bad_genesis")
            elif p in hash_pos and hash_pos[p] > n:
                sink.add(rec.line, "reordered")
            elif p in earlier or (p == GENESIS and n > 0):
                sink.add(rec.line, "deleted")
            elif intact and p not in hash_pos:
                # It links to a record that is not in the log: that record was deleted,
                # or the start of the log was cut off.
                sink.add(rec.line, "deleted")
            else:
                sink.add(rec.line, "broken")
        previous = expected
        expected = h
    return sink.items


def read_head(path: str | os.PathLike[str]) -> tuple[int, str] | None:
    """(records, hash) from "<log>.head"; None when there is no head file."""
    head = os.fspath(path) + ".head"
    try:
        os.lstat(head)
    except FileNotFoundError:
        return None
    except OSError:
        raise LogError("head_bad") from None
    try:
        data = read_bytes(head, MAX_HEAD)
        obj = _loads(data.decode("utf-8"))
    except (LogError, ValueError, UnicodeDecodeError):
        raise LogError("head_bad") from None
    if not isinstance(obj, dict) or set(obj) != {"records", "hash"}:
        raise LogError("head_bad")
    n, h = obj["records"], obj["hash"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 0 or not isinstance(h, str):
        raise LogError("head_bad")
    if not _HEX64.match(h):
        raise LogError("head_bad")
    return n, h


def check_head(records: Sequence[Record], head: tuple[int, str] | None) -> list[Problem]:
    if head is None:
        return []
    count, h = head
    if count > len(records):
        return [
            Problem(len(records) + 1, "cut_tail", ERROR, {"count": len(records), "head": count})
        ]
    if count == 0:
        if records or h != GENESIS:
            return [Problem(1, "head_mismatch", ERROR, {"count": 0})]
        return []
    at = _h(records[count - 1], "hash")
    out = []
    if at != h:
        out.append(Problem(records[count - 1].line, "head_mismatch", ERROR, {"count": count}))
    if count < len(records):
        out.append(
            Problem(
                records[count].line, "head_longer", WARNING, {"head": count, "count": len(records)}
            )
        )
    return out


# --- summary ---------------------------------------------------------------------------


@dataclass
class Summary:
    count: int
    by_risk: dict[str, int]
    by_result: dict[str, int]
    undone: list[dict[str, Any]]
    skipped: int  # records left out because ts or another field is not usable
    since: str | None


def parse_since(value: str) -> datetime:
    v = value.strip()
    if v.endswith("Z"):
        got = parse_ts(v)
        if got is None and re.match(r"^\d{4}-\d{2}-\d{2}$", v[:-1]):
            got = None
        if got is not None:
            return got
    if re.match(r"^\d{4}-\d{2}-\d{2}$", v):
        try:
            return datetime.fromisoformat(v).replace(tzinfo=UTC)
        except ValueError:
            pass
    try:
        got = datetime.fromisoformat(v)
    except ValueError:
        raise LogError("bad_since") from None
    if got.tzinfo is None:
        got = got.replace(tzinfo=UTC)
    return got.astimezone(UTC)


def summarize(records: Sequence[Record], since: str | datetime | None = None) -> Summary:
    start: datetime | None
    if since is None:
        start = None
    elif isinstance(since, datetime):
        start = since if since.tzinfo else since.replace(tzinfo=UTC)
    else:
        start = parse_since(since)
    by_risk = dict.fromkeys(RISKS, 0)
    by_result = dict.fromkeys(RESULTS, 0)
    undone: list[dict[str, Any]] = []
    count = skipped = 0
    for rec in records:
        d = rec.data
        ts = d.get("ts")
        when = parse_ts(ts) if isinstance(ts, str) else None
        risk, result = d.get("risk"), d.get("result")
        if when is None or risk not in RISKS or result not in RESULTS:
            skipped += 1
            continue
        if start is not None and when < start:
            continue
        count += 1
        by_risk[risk] += 1  # type: ignore[index]
        by_result[result] += 1  # type: ignore[index]
        if result == "undone" and len(undone) < MAX_LISTED:
            undone.append(
                {
                    "line": rec.line,
                    "ts": shown(ts, 40),
                    "actor": shown(d.get("actor"), 80),
                    "tool": shown(d.get("tool"), 128),
                    "risk": risk,
                    "snapshot_id": shown(d["snapshot_id"], 128)
                    if isinstance(d.get("snapshot_id"), str)
                    else None,
                }
            )
    since_text = start.isoformat().replace("+00:00", "Z") if start else None
    return Summary(count, by_risk, by_result, undone, skipped, since_text)


# --- redact check ----------------------------------------------------------------------

_INVISIBLE = re.compile(
    "[" + "".join(sorted(_BIDI | _ZERO_WIDTH)) + "\u0000-\u0008\u000b-\u001f\u007f-\u009f]"
)
_HOME = re.compile(r"(?:/home/|\\Users\\|/Users/|~/|\bhome/)([^\s/\\]+)", re.IGNORECASE)
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_HEX = re.compile(r"(?<![0-9A-Za-z])[0-9A-Fa-f]{32,}(?![0-9A-Za-z])")
_B64 = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{32,}(?![A-Za-z0-9+/=_-])")
_IBAN = re.compile(
    r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{4}){2,7}(?:[ ]?[A-Z0-9]{1,4})?(?![A-Za-z0-9])"
)

IBAN_LENGTHS = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22,
    "DK": 18, "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "GR": 27, "HR": 21,
    "HU": 28, "IE": 22, "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20, "LV": 21,
    "MC": 27, "MT": 31, "NL": 18, "NO": 15, "PL": 28, "PT": 25, "RO": 24, "SE": 24,
    "SI": 19, "SK": 24, "SM": 27, "UA": 29, "VA": 22,
}  # fmt: skip


def iban_ok(text: str) -> bool:
    s = text.replace(" ", "")
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]+$", s) or not 15 <= len(s) <= 34:
        return False
    want = IBAN_LENGTHS.get(s[:2])
    if want is not None and len(s) != want:
        return False
    moved = s[4:] + s[:4]
    digits = "".join(str(int(c, 36)) for c in moved)
    return int(digits) % 97 == 1


@dataclass(frozen=True)
class Finding:
    line: int
    kind: str  # home, email, hex, base64, iban, hidden
    start: int
    length: int


def _clean_for_search(text: str) -> str:
    text = _INVISIBLE.sub("", text)
    text = unicodedata.normalize("NFKC", text)
    return "".join(_FOLD.get(ch, ch) for ch in text)


def redact_check(records: Sequence[Record]) -> list[Finding]:
    """Private data left in args_summary. The values themselves are never returned."""
    out: list[Finding] = []
    for rec in records:
        raw = rec.data.get("args_summary")
        if not isinstance(raw, str):
            continue
        raw = raw[: ARGS_MAX * 4]
        text = _clean_for_search(raw)
        if _INVISIBLE.search(raw):
            out.append(Finding(rec.line, "hidden", 0, 0))
        for m in _HOME.finditer(text):
            out.append(Finding(rec.line, "home", m.start(), len(m.group(0))))
        for m in _EMAIL.finditer(text):
            out.append(Finding(rec.line, "email", m.start(), len(m.group(0))))
        hexes = []
        for m in _HEX.finditer(text):
            hexes.append((m.start(), m.end()))
            out.append(Finding(rec.line, "hex", m.start(), len(m.group(0))))
        for m in _B64.finditer(text):
            if any(a <= m.start() and m.end() <= b for a, b in hexes):
                continue
            tok = m.group(0)
            # A long word of letters only (a path, a sentence glued) is not a token
            # unless it mixes cases and digits like encoded data.
            if tok.isalpha() and (tok.islower() or tok.isupper()):
                continue
            # A long word (even in CamelCase) is not a token; encoded data has digits.
            if not any("0" <= c <= "9" for c in tok):
                continue
            out.append(Finding(rec.line, "base64", m.start(), len(m.group(0))))
        for m in _IBAN.finditer(text):
            if iban_ok(m.group(0)):
                out.append(Finding(rec.line, "iban", m.start(), len(m.group(0))))
    return out


# --- command line ----------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog, 80)}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="agent_action_log.py",
        description=(
            "Read an agent's action log (JSONL with a hash chain) and check it. "
            "Switched off unless VILNA_AGENT_ACTION_LOG=1. Never writes to the log."
        ),
    )
    p.add_argument("command", choices=("verify", "summary", "redact-check"))
    p.add_argument("log", help="the log file")
    p.add_argument("--since", help="summary: only actions at or after this ISO 8601 time")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--lang", help="language of the messages, one of the 15")
    p.add_argument("--localedir", help="where the gettext catalogues are")
    p.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    return p


def _emit_problems(
    problems: Sequence[Problem], t: Translator, path: str, as_json: bool
) -> list[dict]:
    rows = []
    for p in problems:
        rows.append(
            {
                "line": p.line,
                "code": p.code,
                "severity": p.severity,
                "message": format_problem(p, t).split(": ", 1)[1],
            }
        )
        if not as_json:
            print(format_problem(p, t, path), file=sys.stderr)
    return rows


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    t = ENGLISH
    if args.lang is not None:
        if args.lang not in LANGUAGES:
            print(ENGLISH(M["bad_lang"]), file=sys.stderr)
            return 2
        t = Translator(args.lang, args.localedir)
    if not _flag_on(env):
        print(t(M["switched_off"]), file=sys.stderr)
        return 2
    if args.since is not None and args.command != "summary":
        print("--since is only for summary", file=sys.stderr)
        return 2
    try:
        parsed = parse(args.log)
        head = read_head(args.log) if args.command == "verify" else None
    except LogError as e:
        key = M.get(e.key, e.key)
        try:
            msg = t(key).format(**e.params)
        except (KeyError, IndexError, ValueError):
            msg = key
        print(f"{shown(args.log, 300)}: {msg}", file=sys.stderr)
        return 2
    problems = list(parsed.problems)
    count = len(parsed.records)
    result: dict[str, Any] = {"command": args.command, "records": count}
    # Every command says when the log is damaged: a summary of a changed log misleads.
    problems += verify_chain(parsed.records)
    if args.command == "verify":
        problems += check_head(parsed.records, head)
        problems.sort(key=lambda p: (p.line, p.code))
    errors = sum(1 for p in problems if p.severity == ERROR)
    warnings = sum(1 for p in problems if p.severity != ERROR) + (1 if parsed.dropped else 0)
    rows = _emit_problems(problems, t, args.log, args.json)
    if parsed.dropped and not args.json:
        print(t(M["more_problems"]).format(count=parsed.dropped), file=sys.stderr)
    code = 1 if errors or (args.strict and warnings) else 0
    if args.command == "verify":
        text = (
            t(M["verify_ok"]).format(count=count)
            if not errors and not warnings
            else t(M["verify_bad"]).format(count=count, errors=errors, warnings=warnings)
        )
        result.update(problems=rows, errors=errors, warnings=warnings, more=parsed.dropped)
    elif args.command == "summary":
        try:
            s = summarize(parsed.records, args.since)
        except LogError:
            print(t(M["bad_since"]), file=sys.stderr)
            return 2
        undone_total = s.by_result["undone"]
        lines = []
        if s.since:
            lines.append(t(M["summary_head"]).format(count=s.count, since=s.since))
        else:
            lines.append(t(M["summary_all"]).format(count=s.count))
        lines.append(t(M["by_risk"]) + " " + ", ".join(f"{k} {v}" for k, v in s.by_risk.items()))
        lines.append(
            t(M["by_result"]) + " " + ", ".join(f"{k} {v}" for k, v in s.by_result.items())
        )
        lines.append(t(M["undone_head"]).format(count=undone_total))
        for u in s.undone:
            lines.append("  " + t(M["undone_item"]).format(**u))
        if undone_total > len(s.undone):
            lines.append(t(M["more_undone"]).format(count=undone_total - len(s.undone)))
        text = "\n".join(lines)
        result.update(
            count=s.count, since=s.since, by_risk=s.by_risk, by_result=s.by_result,
            undone=s.undone, skipped=s.skipped, problems=rows,
        )  # fmt: skip
    else:
        found = redact_check(parsed.records)
        kinds = {"home": "kind_home", "email": "kind_email", "hex": "kind_hex",
                 "base64": "kind_base64", "iban": "kind_iban", "hidden": "kind_hidden"}  # fmt: skip
        items = []
        for f in found:
            msg = t(M["redact_item"]).format(line=f.line, kind=t(M[kinds[f.kind]]))
            items.append({"line": f.line, "kind": f.kind, "message": msg})
            if not args.json:
                print(f"{shown(args.log, 300)}: {msg}", file=sys.stderr)
        text = (
            t(M["redact_none"]).format(count=count)
            if not found
            else t(M["redact_found"]).format(count=count, found=len(found))
        )
        result.update(findings=items, problems=rows)
        if found:
            code = 1
    if args.json:
        result["exit"] = code
        print(json.dumps(result, ensure_ascii=True, sort_keys=True))
    else:
        print(text)
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
