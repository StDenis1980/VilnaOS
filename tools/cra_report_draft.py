#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Drafts of the CRA Article 14 reports from the facts of one event (D282).

From a TOML file with the facts of one event (an actively exploited vulnerability or a
severe incident) the tool writes a draft of the early warning (24 hours), of the
notification (72 hours) and of the final report (14 days after a fix, or one month after
the incident notification). The deadlines and their state come from tools/cra_clock.py,
which is imported and not copied, so the two tools always agree.

The tool writes a LOCAL DRAFT ONLY. It has no network code, it submits nothing and it
sends nothing. Every field that needs a decision of a lawyer is marked
[LEGAL REVIEW REQUIRED], and every draft ends with a checklist of those fields.
The drafts are guidance for preparing a report, not legal advice.

Facts file (TOML), one event:
    version = 1
    [event]
    id = "example-vuln-1"
    type = "actively_exploited_vulnerability"   # or "severe_incident"
    aware = "2026-12-20T10:00:00Z"               # ISO 8601 with an offset
    fix_available = "2026-12-22T09:00:00Z"       # optional, vulnerability
    notified = "2026-12-21T09:00:00Z"            # optional, incident: notification submitted
    sent = ["early_warning"]                    # optional: steps already submitted
    [product]
    name = "Example OS"
    component = "example-component"
    version = "1.0"
    [details]
    summary = "What happened."
    cve = ["CVE-2026-0001"]                     # optional
    advisories = ["GHSA-xxxx-xxxx-xxxx"]         # optional
    nature = "..."                              # optional
    severity = "..."                            # optional
    exploitation = "..."                        # optional, vulnerability
    attacker = "..."                            # optional, final report
    [impact]
    member_states = ["ES"]                      # optional
    cross_border = "unknown"                    # optional: yes | no | unknown
    [suspicion]
    malicious = "unknown"                       # optional: yes | no | unknown
    unlawful = "unknown"                        # optional: yes | no | unknown
    details = "..."                             # optional
    [measures]
    mitigation = "..."                          # optional
    remediation_status = "..."                  # optional
    user_actions = "..."                        # optional
    update_details = "..."                      # optional, final report
    [reporter]
    contact = "..."                             # optional, a placeholder otherwise
    [legal]
    csirt = "..."                               # optional
    user_notification = "..."                   # optional
    delay_justification = "..."                 # optional
    confidentiality = "..."                     # optional

Times must carry an offset ("Z" or "+01:00"), or the facts file must give
event.timezone (an IANA zone) for times without an offset. A time without either is
refused, because a guessed zone would move the deadline.

The command line works only with VILNA_CRA_REPORT_DRAFT=1 or --enable (off by default);
--help works always. The facts file is untrusted: what is printed from it is cleaned of
control, hidden and bidi characters, and Markdown syntax in it is escaped.

Exit code: 0 draft written, 1 required facts missing or invalid, or (with --strict) a
step of the chosen stage is overdue or the clock gave a warning, 2 wrong call, switched
off, bad TOML, or a file that is too big, not regular or cannot be read or written.
"""

from __future__ import annotations

import argparse
import datetime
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
from typing import Any

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import cra_clock  # noqa: E402  (the neighbour that owns the deadline arithmetic)

__all__ = ["Facts", "InputError", "build_draft", "check_facts", "main", "render"]

ENV_FLAG = "VILNA_CRA_REPORT_DRAFT"
DOMAIN = "vilna-cra-report-draft"
DEFAULT_CONFIG = cra_clock.DEFAULT_CONFIG

UTC = datetime.UTC

TYPES = {
    "actively_exploited_vulnerability": "vulnerability",
    "severe_incident": "incident",
}
STAGES = ("early", "full", "both")
FORMATS = ("markdown", "text", "json")
STAGE_STEPS = {
    "early": ("early_warning",),
    "full": ("notification", "final_report"),
    "both": ("early_warning", "notification", "final_report"),
}
YES_NO = ("yes", "no", "unknown")

MAX_FACTS_BYTES = 256 * 1024
MAX_LINE = 4 * 1024
MAX_DEPTH = 4
MAX_TABLE_DEPTH = 2
MAX_TEXT = 4000
MAX_SHORT = 200
MAX_LIST = 50
MAX_PROBLEMS = 200
MAX_SHOWN = 80

ERROR, WARNING = "error", "warning"

BANNER = "LOCAL DRAFT ONLY - NOT SUBMITTED / NOTHING SENT"
LEGAL_MARK = "[LEGAL REVIEW REQUIRED]"
MISSING = "[MISSING]"
PLACEHOLDER = "[TO BE FILLED IN]"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


M: dict[str, str] = {
    "banner": N_(BANNER),
    "title_early_warning": N_("Draft: early warning (CRA Article 14)"),
    "title_notification": N_("Draft: vulnerability or incident notification (CRA Article 14)"),
    "title_final_report": N_("Draft: final report (CRA Article 14)"),
    "not_advice": N_(
        "This draft is guidance for preparing a report, not legal advice. "
        "It was made locally; nothing was submitted and nothing was sent."
    ),
    "event_line": N_("Event: {id} ({kind})"),
    "kind_vulnerability": N_("actively exploited vulnerability"),
    "kind_incident": N_("severe incident"),
    "aware_line": N_("Became aware (UTC): {utc}"),
    "now_line": N_("Draft made for (UTC): {utc}"),
    "deadlines_title": N_("Deadlines (from tools/cra_clock.py, counted in UTC)"),
    "col_step": N_("Step"),
    "col_due": N_("Due (UTC)"),
    "col_left": N_("Time"),
    "col_state": N_("State"),
    "step_early_warning": N_("early warning"),
    "step_notification": N_("notification"),
    "step_final_report": N_("final report"),
    "state_open": N_("open"),
    "state_overdue": N_("overdue"),
    "state_sent": N_("submitted (as recorded in the facts)"),
    "state_unknown": N_("not known yet"),
    "left": N_("{days} d {hours} h {minutes} min left"),
    "late": N_("{days} d {hours} h {minutes} min late"),
    "due_unknown_fix": N_("not known yet: no fix is recorded (14 days after a fix is available)"),
    "fields_title": N_("Fields"),
    "legal_mark": N_(LEGAL_MARK),
    "field_missing": N_(MISSING),
    "placeholder": N_(PLACEHOLDER),
    "checklist_title": N_("Checklist for the lawyer"),
    "checklist_intro": N_(
        "Each item below is marked [LEGAL REVIEW REQUIRED] in the draft and needs a "
        "decision or a check by a lawyer before anything is submitted by a person."
    ),
    "problems_title": N_("Notes"),
    "applies": N_(
        "The reporting duties of Article 14 apply from {date}; check this date with a lawyer."
    ),
    "clock_note": N_("Clock note [{code}]: {text}"),
    # field labels
    "f_product": N_("Product"),
    "f_component": N_("Component"),
    "f_version": N_("Version"),
    "f_summary": N_("Summary of what happened"),
    "f_cve": N_("CVE identifiers"),
    "f_advisories": N_("Advisory identifiers"),
    "f_nature": N_("Nature of the vulnerability or incident"),
    "f_severity": N_("Severity and impact"),
    "f_exploitation": N_("Nature of the exploitation"),
    "f_attacker": N_("Information about the threat actor, if available"),
    "f_member_states": N_("Member States affected, as far as known"),
    "f_cross_border": N_("Cross-border significance"),
    "f_malicious": N_("Suspected malicious nature"),
    "f_unlawful": N_("Suspected unlawful nature"),
    "f_suspicion_details": N_("Details of the suspicion"),
    "f_mitigation": N_("Corrective or mitigating measures taken"),
    "f_remediation": N_("Remediation status"),
    "f_user_actions": N_("Measures users can take"),
    "f_update": N_("Details of the security update"),
    "f_fix_time": N_("Fix available (UTC)"),
    "f_notified_time": N_("Notification submitted (UTC)"),
    "f_contact": N_("Contact of the reporter"),
    "f_csirt": N_("Member State CSIRT to be addressed (through the ENISA platform)"),
    "f_user_notification": N_("Wording of the notification to users"),
    "f_delay": N_("Justification for a delay, if any"),
    "f_confidentiality": N_("Request for confidentiality, if any"),
    "f_type_decision": N_("Classification of the event (vulnerability, incident, or both)"),
    # legal checklist reasons
    "l_type_decision": N_(
        "Whether the event is an actively exploited vulnerability, a severe incident, or "
        "both (then two separate reports), and whether the project has a reporting duty."
    ),
    "l_csirt": N_("Which Member State CSIRT is addressed under Article 14(7)."),
    "l_member_states": N_("Which Member States are named as affected."),
    "l_cross_border": N_("Whether the event has cross-border significance."),
    "l_malicious": N_("Whether a malicious act is suspected."),
    "l_unlawful": N_("Whether an unlawful act is suspected."),
    "l_suspicion_details": N_("What is said about the suspected malicious or unlawful acts."),
    "l_user_notification": N_("The wording and timing of the information given to users."),
    "l_delay": N_("Whether a delay can be justified."),
    "l_confidentiality": N_("Whether confidentiality is requested and on what grounds."),
    "l_contact": N_("Who is named as the contact of the reporter."),
    # command line
    "switched_off": N_(
        "The CRA report draft tool is switched off. Set VILNA_CRA_REPORT_DRAFT=1 or "
        "give --enable to use it."
    ),
    "need_facts": N_("Give the facts file (TOML) of one event."),
    "bad_now": N_("--now: {why}"),
    "config_errors": N_("The deadline table has errors; no draft is written."),
    "facts_errors": N_("The facts file has errors; no draft is written."),
    "output_written": N_("Draft written to {path}. Nothing was submitted or sent."),
    "output_unsafe": N_("--output {path}: {why}"),
    "more_problems": N_("{count} more problems not shown."),
    # input errors (exit 2)
    "missing": N_("the file does not exist."),
    "denied": N_("the file cannot be read (permission denied)."),
    "not_regular": N_("not a regular file (a link, a folder, a pipe or a device)."),
    "cannot_read": N_("the file cannot be read ({why})."),
    "bad_stdin": N_("standard input cannot be read ({why})."),
    "too_big": N_("the file is larger than {limit} bytes."),
    "bom": N_("the file starts with a byte order mark."),
    "nul": N_("the file contains a NUL byte."),
    "bad_utf8": N_("the file is not valid UTF-8."),
    "long_line": N_("line {line} is longer than {limit} bytes."),
    "deep": N_("arrays or inline tables are nested deeper than {limit}."),
    "deep_tables": N_("line {line}: tables are nested deeper than {limit}."),
    "too_nested": N_("the file is nested too deeply."),
    "duplicate": N_("line {line}: a key is given twice."),
    "bad_toml": N_("line {line}: the file is not valid TOML ({why})."),
    "is_symlink": N_("the path is a symbolic link; it is not overwritten."),
    "is_not_regular": N_("the path exists and is not a regular file."),
    "parent_symlink": N_("the folder of the path is a symbolic link."),
    "same_as_input": N_("the path is the facts file or the deadline table."),
    "cannot_write": N_("the file cannot be written ({why})."),
    # schema problems (exit 1)
    "unknown_key": N_("{where}: unknown key."),
    "missing_version": N_("{where}: version is missing."),
    "bad_version": N_("{where}: version must be 1."),
    "missing_table": N_("{where}: the table is missing."),
    "not_table": N_("{where}: must be a table."),
    "missing_key": N_("{where}: {key} is missing."),
    "not_string": N_("{where}: must be a string."),
    "empty": N_("{where}: must not be empty."),
    "too_long": N_("{where}: longer than {limit} characters."),
    "bad_id": N_("{where}: must be 1 to 64 letters, digits, dots, dashes or underscores."),
    "bad_type": N_("{where}: must be actively_exploited_vulnerability or severe_incident."),
    "not_list": N_("{where}: must be a list of strings."),
    "too_many": N_("{where}: more than {limit} items."),
    "bad_choice": N_("{where}: must be yes, no or unknown."),
    "bad_sent": N_("{where}: must be a list of early_warning, notification, final_report."),
    "bad_time": N_("{where}: {why}"),
    "no_offset": N_("{where}: the time has no offset; write Z or +HH:MM, or give event.timezone."),
    "fix_for_incident": N_("{where}: fix_available is for a vulnerability; ignored."),
    "notified_for_vuln": N_("{where}: notified is for an incident; ignored."),
    "bad_state_code": N_("{where}: must be a two-letter country code, e.g. ES."),
    "control_chars": N_("{where}: control or hidden characters were replaced."),
    "overdue": N_("{step}: the deadline has passed."),
}

_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


class Translator:
    """gettext of the domain; without a catalogue the English text is used."""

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
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


ENGLISH = Translator()


class InputError(Exception):
    """The input cannot be read or parsed at all. Exit code 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


@dataclass(frozen=True)
class Problem:
    where: str
    code: str
    severity: str = ERROR
    params: Mapping[str, Any] = field(default_factory=dict)


class Problems:
    def __init__(self) -> None:
        self.items: list[Problem] = []
        self.dropped = 0

    def add(self, where: str, code: str, severity: str = ERROR, **params: Any) -> None:
        if len(self.items) >= MAX_PROBLEMS:
            self.dropped += 1
            return
        self.items.append(Problem(where, code, severity, params))

    @property
    def errors(self) -> int:
        return sum(1 for p in self.items if p.severity == ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for p in self.items if p.severity != ERROR) + (1 if self.dropped else 0)


# --- showing values from the input -------------------------------------------------------

_HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")


def _bad_char(ch: str) -> bool:
    return ch not in ("\n", "\t") and unicodedata.category(ch) in _HIDDEN


def clean(value: str) -> tuple[str, bool]:
    """Text from the input with control, hidden and bidi characters replaced."""
    changed = False
    out = []
    for ch in value.replace("\r\n", "\n").replace("\r", "\n"):
        if ch == "\t":
            out.append(" ")
        elif _bad_char(ch):
            changed = True
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    return "".join(out), changed


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text[: limit + 1]:
        if unicodedata.category(ch) in _HIDDEN:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    s = "".join(out)
    if len(text) > limit:
        s = s[:limit] + "..."
    return s


def _fill(key: str, params: Mapping[str, Any], t: Translator) -> str:
    safe = {k: (shown(v, 200) if isinstance(v, str) else v) for k, v in params.items()}
    try:
        return t(M.get(key, key)).format(**safe)
    except (KeyError, IndexError, ValueError):
        return M.get(key, key)


def format_problem(p: Problem, t: Translator = ENGLISH, path: str | None = None) -> str:
    params = dict(p.params)
    params.setdefault("where", p.where)
    where = f"{shown(path, 300)}: " if path else ""
    return f"{where}{p.severity}: [{p.code}] {_fill(p.code, params, t)}"


def format_input_error(e: InputError, t: Translator = ENGLISH) -> str:
    return _fill(e.key, e.params, t)


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~])")


def md_escape(text: str) -> str:
    """Markdown syntax in a value from the input is shown, not interpreted."""
    lines = []
    for line in text.split("\n"):
        lines.append(_MD_SPECIAL.sub(r"\\\1", line))
    return "  \n".join(lines)  # a line break inside a value stays inside its list item


# --- reading files -----------------------------------------------------------------------


def _open_regular(path: str) -> int:
    """Open a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing") from None
    except PermissionError:
        raise InputError("denied") from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise InputError("not_regular") from None
        raise InputError("cannot_read", why=type(e).__name__) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError("not_regular")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_bytes(path: str, limit: int) -> bytes:
    if path == "-":
        try:
            data = sys.stdin.buffer.read(limit + 1)
        except (OSError, ValueError, AttributeError) as e:
            raise InputError("bad_stdin", why=type(e).__name__) from None
        if len(data) > limit:
            raise InputError("too_big", limit=limit)
        return data
    fd = _open_regular(path)
    try:
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", why=type(e).__name__) from None
    finally:
        os.close(fd)


_HEADER = re.compile(r"^\s*\[\[?(.*)\]\]?\s*(#.*)?$")


def _table_depth(text: str) -> tuple[int, int]:
    """Deepest table header ([a.b.c]) outside strings, and its line."""
    best, line_of = 0, 0
    in_multi: str | None = None
    for number, line in enumerate(text.split("\n"), 1):
        if in_multi is not None:
            if in_multi in line:
                in_multi = None
            continue
        stripped = line.strip()
        if not stripped.startswith("["):
            for q in ('"""', "'''"):
                if stripped.count(q) % 2 == 1:
                    in_multi = q
            continue
        m = _HEADER.match(line)
        if not m or not stripped.startswith("["):
            continue
        body = m.group(1)
        depth, quote = 1, ""
        for ch in body:
            if quote:
                if ch == quote:
                    quote = ""
            elif ch in "\"'":
                quote = ch
            elif ch == ".":
                depth += 1
        if depth > best:
            best, line_of = depth, number
    return best, line_of


def parse_toml(data: bytes, limit: int) -> dict[str, Any]:
    """Bytes to a TOML document. Raises InputError when it cannot be parsed."""
    if len(data) > limit:
        raise InputError("too_big", limit=limit)
    if data.startswith(b"\xef\xbb\xbf"):
        raise InputError("bom")
    if b"\x00" in data:
        raise InputError("nul")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("bad_utf8") from None
    for number, line in enumerate(text.split("\n"), 1):
        if len(line.encode("utf-8")) > MAX_LINE:
            raise InputError("long_line", line=number, limit=MAX_LINE)
    if cra_clock._nesting(text) > MAX_DEPTH:
        raise InputError("deep", limit=MAX_DEPTH)
    depth, line = _table_depth(text)
    if depth > MAX_TABLE_DEPTH:
        raise InputError("deep_tables", line=line, limit=MAX_TABLE_DEPTH)
    try:
        import tomllib

        return tomllib.loads(text)
    except RecursionError:
        raise InputError("too_nested") from None
    except Exception as e:  # TOMLDecodeError, and ValueError for huge integers
        message = str(e)
        if type(e).__name__ != "TOMLDecodeError":
            raise InputError("bad_toml", line=0, why=type(e).__name__) from None
        found = cra_clock._error_line(message)
        if "twice" in message or "overwrite" in message or "duplicate" in message.lower():
            raise InputError("duplicate", line=found) from None
        raise InputError("bad_toml", line=found, why=message) from None


def write_output(path: str, text: str, protected: Sequence[str]) -> None:
    """Write the draft. Never follows or replaces a symbolic link."""
    target = Path(path)
    for other in protected:
        if other and other != "-":
            try:
                if os.path.exists(other) and os.path.exists(path) and os.path.samefile(other, path):
                    raise InputError("same_as_input", path=path)
                if os.path.abspath(other) == os.path.abspath(path):
                    raise InputError("same_as_input", path=path)
            except OSError:
                pass
    parent = target.parent if str(target.parent) else Path(".")
    try:
        if stat.S_ISLNK(os.lstat(parent).st_mode):
            raise InputError("parent_symlink", path=path)
    except FileNotFoundError:
        raise InputError("cannot_write", path=path, why="FileNotFoundError") from None
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        st = None
    if st is not None:
        if stat.S_ISLNK(st.st_mode):
            raise InputError("is_symlink", path=path)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("is_not_regular", path=path)
    flags = os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    flags |= os.O_NONBLOCK
    try:
        if st is None:
            fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
        else:
            fd = os.open(path, flags)
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):
            raise InputError("is_symlink", path=path) from None
        raise InputError("cannot_write", path=path, why=type(e).__name__) from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError("is_not_regular", path=path)
        os.ftruncate(fd, 0)
        data = text.encode("utf-8")
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    except OSError as e:
        raise InputError("cannot_write", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)


# --- facts -------------------------------------------------------------------------------


@dataclass
class Facts:
    id: str
    type: str
    kind: str
    event: cra_clock.Event
    values: dict[str, Any]


_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_STATE = re.compile(r"[A-Z]{2}")

_TOP = ("version", "event", "product", "details", "impact", "suspicion", "measures",
        "reporter", "legal")  # fmt: skip
_KEYS: dict[str, tuple[str, ...]] = {
    "event": ("id", "type", "aware", "timezone", "fix_available", "notified", "sent"),
    "product": ("name", "component", "version"),
    "details": ("summary", "cve", "advisories", "nature", "severity", "exploitation", "attacker"),
    "impact": ("member_states", "cross_border"),
    "suspicion": ("malicious", "unlawful", "details"),
    "measures": ("mitigation", "remediation_status", "user_actions", "update_details"),
    "reporter": ("contact",),
    "legal": ("csirt", "user_notification", "delay_justification", "confidentiality"),
}
_REQUIRED = {
    "event": ("id", "type", "aware"),
    "product": ("name",),
    "details": ("summary",),
}
_SHORT_FIELDS = {("product", "name"), ("product", "component"), ("product", "version")}


def _text(
    table: Mapping[str, Any], section: str, key: str, probs: Problems, limit: int = MAX_TEXT
) -> str | None:
    where = f"{section}.{key}"
    if key not in table:
        return None
    value = table[key]
    if not isinstance(value, str):
        probs.add(where, "not_string")
        return None
    if len(value) > limit:
        probs.add(where, "too_long", limit=limit)
        return None
    text, changed = clean(value)
    if changed:
        probs.add(where, "control_chars", WARNING)
    text = text.strip()
    if not text:
        if (section, key) in [(s, k) for s, ks in _REQUIRED.items() for k in ks]:
            probs.add(where, "empty")
        return None
    return text


def _list(table: Mapping[str, Any], section: str, key: str, probs: Problems) -> list[str]:
    where = f"{section}.{key}"
    if key not in table:
        return []
    value = table[key]
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        probs.add(where, "not_list")
        return []
    if len(value) > MAX_LIST:
        probs.add(where, "too_many", limit=MAX_LIST)
        return []
    out = []
    for n, item in enumerate(value, 1):
        if len(item) > MAX_SHORT:
            probs.add(f"{where}[{n}]", "too_long", limit=MAX_SHORT)
            continue
        text, changed = clean(item)
        if changed:
            probs.add(f"{where}[{n}]", "control_chars", WARNING)
        if text.strip():
            out.append(text.strip())
    return out


def _choice(table: Mapping[str, Any], section: str, key: str, probs: Problems) -> str:
    where = f"{section}.{key}"
    if key not in table:
        return "unknown"
    value = table[key]
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, str) and value.strip().lower() in YES_NO:
        return value.strip().lower()
    probs.add(where, "bad_choice")
    return "unknown"


_OFFSET = re.compile(r"(Z|z|[+-][0-9]{2}:?[0-9]{2})$")


def _has_offset(value: Any) -> bool:
    if isinstance(value, datetime.datetime):
        return value.tzinfo is not None
    if isinstance(value, datetime.time):
        return value.tzinfo is not None
    if isinstance(value, str):
        return bool(_OFFSET.search(value.strip()))
    return False


def _time(
    table: Mapping[str, Any], key: str, zone: str | None, probs: Problems
) -> datetime.datetime | None:
    where = f"event.{key}"
    if key not in table:
        return None
    value = table[key]
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        probs.add(where, "no_offset")
        return None
    if not _has_offset(value) and zone is None:
        probs.add(where, "no_offset")
        return None
    if isinstance(value, str):
        value = value.strip()
    try:
        return cra_clock.parse_time(value, zone, what=key)[0]
    except cra_clock.InputError as e:
        probs.add(where, "bad_time", why=cra_clock.format_input_error(e))
        return None


def check_facts(doc: Mapping[str, Any], probs: Problems) -> Facts | None:
    for key in doc:
        if key not in _TOP:
            probs.add(shown(key), "unknown_key")
    if "version" not in doc:
        probs.add("version", "missing_version")
    elif type(doc["version"]) is not int or doc["version"] != 1:
        probs.add("version", "bad_version")
    tables: dict[str, Mapping[str, Any]] = {}
    for section in _TOP[1:]:
        if section not in doc:
            if section in _REQUIRED:
                probs.add(section, "missing_table")
            tables[section] = {}
            continue
        body = doc[section]
        if not isinstance(body, Mapping):
            probs.add(section, "not_table")
            tables[section] = {}
            continue
        for k in body:
            if k not in _KEYS[section]:
                probs.add(f"{section}.{shown(k)}", "unknown_key")
        for k in _REQUIRED.get(section, ()):
            if k not in body:
                probs.add(f"{section}.{k}", "missing_key", key=k)
        tables[section] = body

    ev = tables["event"]
    ident = ev.get("id")
    if "id" in ev and (not isinstance(ident, str) or not _ID.fullmatch(ident)):
        probs.add("event.id", "bad_id")
    ident = ident if isinstance(ident, str) and _ID.fullmatch(ident) else "event"

    kind = ""
    etype = ev.get("type")
    if "type" in ev:
        if not isinstance(etype, str) or etype not in TYPES:
            probs.add("event.type", "bad_type")
        else:
            kind = TYPES[etype]
    etype = etype if isinstance(etype, str) and etype in TYPES else ""

    zone = ev.get("timezone")
    if zone is not None:
        if not isinstance(zone, str):
            probs.add("event.timezone", "not_string")
            zone = None
        else:
            try:
                cra_clock.get_zone(zone)
            except cra_clock.InputError as e:
                probs.add("event.timezone", "bad_time", why=cra_clock.format_input_error(e))
                zone = None
    aware = _time(ev, "aware", zone, probs)
    fix = _time(ev, "fix_available", zone, probs)
    notified = _time(ev, "notified", zone, probs)
    if kind == "incident" and fix is not None:
        probs.add("event.fix_available", "fix_for_incident", WARNING)
        fix = None
    if kind == "vulnerability" and notified is not None:
        probs.add("event.notified", "notified_for_vuln", WARNING)
        notified = None

    sent: tuple[str, ...] = ()
    if "sent" in ev:
        raw = ev["sent"]
        if not isinstance(raw, list) or any(
            not isinstance(s, str) or s not in cra_clock.STEPS for s in raw
        ):
            probs.add("event.sent", "bad_sent")
        else:
            sent = tuple(dict.fromkeys(raw))

    values: dict[str, Any] = {}
    for section in _TOP[2:]:
        for key in _KEYS[section]:
            where = f"{section}.{key}"
            if key in ("cve", "advisories", "member_states"):
                items = _list(tables[section], section, key, probs)
                if key == "member_states":
                    for item in items:
                        if not _STATE.fullmatch(item):
                            probs.add(where, "bad_state_code", WARNING)
                            break
                values[where] = items
            elif key in ("cross_border", "malicious", "unlawful"):
                values[where] = _choice(tables[section], section, key, probs)
            else:
                limit = MAX_SHORT if (section, key) in _SHORT_FIELDS else MAX_TEXT
                values[where] = _text(tables[section], section, key, probs, limit)

    if probs.errors or aware is None or not kind:
        return None
    event = cra_clock.Event(ident, kind, aware, zone, fix, notified, sent)
    return Facts(ident, etype, kind, event, values)


# --- the draft ---------------------------------------------------------------------------


@dataclass
class Field:
    key: str
    value: str | list[str] | None
    legal: bool = False
    missing: bool = False


@dataclass
class Section:
    step: str
    due: datetime.datetime | None
    state: str
    left: datetime.timedelta | None
    sent: bool
    fields: list[Field]


def _value(facts: Facts, where: str) -> Any:
    return facts.values.get(where)


def _plain(facts: Facts, where: str, legal: bool = False, placeholder: bool = False) -> Field:
    v = _value(facts, where)
    if isinstance(v, list):
        return Field(where, list(v) if v else None, legal, not v)
    if v is None or v == "":
        return Field(where, PLACEHOLDER if placeholder else None, legal, True)
    return Field(where, str(v), legal, False)


def _fields_for(step: str, facts: Facts, clock: cra_clock.Result) -> list[Field]:
    f = facts
    common = [
        _plain(f, "product.name"),
        _plain(f, "product.component"),
        _plain(f, "product.version"),
        _plain(f, "details.summary"),
    ]
    legal_tail = [
        Field("type_decision", f.type, True, False),
        _plain(f, "reporter.contact", True, placeholder=True),
    ]
    if step == "early_warning":
        return [
            *common,
            _plain(f, "details.cve"),
            _plain(f, "impact.member_states", True),
            _plain(f, "impact.cross_border", True),
            _plain(f, "suspicion.malicious", True),
            _plain(f, "suspicion.unlawful", True),
            *legal_tail,
        ]
    if step == "notification":
        return [
            *common,
            _plain(f, "details.cve"),
            _plain(f, "details.advisories"),
            _plain(f, "details.nature"),
            _plain(f, "details.severity"),
            _plain(f, "details.exploitation"),
            _plain(f, "measures.mitigation"),
            _plain(f, "measures.remediation_status"),
            _plain(f, "measures.user_actions"),
            _plain(f, "impact.member_states", True),
            _plain(f, "impact.cross_border", True),
            _plain(f, "suspicion.malicious", True),
            _plain(f, "suspicion.unlawful", True),
            _plain(f, "suspicion.details", True),
            _plain(f, "legal.csirt", True, placeholder=True),
            _plain(f, "legal.user_notification", True, placeholder=True),
            *legal_tail,
        ]
    out = [
        *common,
        _plain(f, "details.cve"),
        _plain(f, "details.advisories"),
        _plain(f, "details.nature"),
        _plain(f, "details.severity"),
        _plain(f, "details.attacker"),
        _plain(f, "measures.mitigation"),
        _plain(f, "measures.remediation_status"),
        _plain(f, "measures.update_details"),
    ]
    if f.kind == "vulnerability":
        fix = f.event.fix
        out.append(Field("event.fix_available", cra_clock.fmt(fix) if fix else None,
                         False, fix is None))  # fmt: skip
    else:
        n = f.event.notified
        out.append(Field("event.notified", cra_clock.fmt(n) if n else None, False, n is None))
    out += [
        _plain(f, "suspicion.malicious", True),
        _plain(f, "suspicion.unlawful", True),
        _plain(f, "legal.csirt", True, placeholder=True),
        _plain(f, "legal.delay_justification", True, placeholder=True),
        _plain(f, "legal.confidentiality", True, placeholder=True),
        *legal_tail,
    ]
    return out


LABELS = {
    "product.name": "f_product",
    "product.component": "f_component",
    "product.version": "f_version",
    "details.summary": "f_summary",
    "details.cve": "f_cve",
    "details.advisories": "f_advisories",
    "details.nature": "f_nature",
    "details.severity": "f_severity",
    "details.exploitation": "f_exploitation",
    "details.attacker": "f_attacker",
    "impact.member_states": "f_member_states",
    "impact.cross_border": "f_cross_border",
    "suspicion.malicious": "f_malicious",
    "suspicion.unlawful": "f_unlawful",
    "suspicion.details": "f_suspicion_details",
    "measures.mitigation": "f_mitigation",
    "measures.remediation_status": "f_remediation",
    "measures.user_actions": "f_user_actions",
    "measures.update_details": "f_update",
    "event.fix_available": "f_fix_time",
    "event.notified": "f_notified_time",
    "reporter.contact": "f_contact",
    "legal.csirt": "f_csirt",
    "legal.user_notification": "f_user_notification",
    "legal.delay_justification": "f_delay",
    "legal.confidentiality": "f_confidentiality",
    "type_decision": "f_type_decision",
}

CHECKLIST = (
    ("type_decision", "l_type_decision"),
    ("legal.csirt", "l_csirt"),
    ("impact.member_states", "l_member_states"),
    ("impact.cross_border", "l_cross_border"),
    ("suspicion.malicious", "l_malicious"),
    ("suspicion.unlawful", "l_unlawful"),
    ("suspicion.details", "l_suspicion_details"),
    ("legal.user_notification", "l_user_notification"),
    ("legal.delay_justification", "l_delay"),
    ("legal.confidentiality", "l_confidentiality"),
    ("reporter.contact", "l_contact"),
)


@dataclass
class Draft:
    facts: Facts
    clock: cra_clock.Result
    config: cra_clock.Config
    stage: str
    sections: list[Section]
    notes: list[tuple[str, str]]  # (code, text) from the clock and from this tool


def build_draft(
    facts: Facts, config: cra_clock.Config, now: datetime.datetime, stage: str
) -> Draft:
    clock = cra_clock.compute(facts.event, config, now)
    by_name = {s.name: s for s in clock.steps}
    sections = []
    for step in STAGE_STEPS[stage]:
        s = by_name[step]
        sections.append(
            Section(step, s.due, s.state, s.left, s.sent, _fields_for(step, facts, clock))
        )
    notes = []
    for p in clock.problems.items:
        notes.append((p.code, cra_clock.format_problem(p)))
    return Draft(facts, clock, config, stage, sections, notes)


def _span(delta: datetime.timedelta) -> dict[str, int]:
    total = int(abs(delta).total_seconds()) // 60
    return {"days": total // 1440, "hours": (total % 1440) // 60, "minutes": total % 60}


def _left_text(sec: Section, t: Translator) -> str:
    if sec.sent or sec.left is None:
        return "-"
    key = "late" if sec.left < datetime.timedelta(0) else "left"
    return t(M[key]).format(**_span(sec.left))


def _field_text(fl: Field, t: Translator, markdown: bool) -> str:
    if fl.value is None:
        text = t(M["field_missing"])
    elif isinstance(fl.value, list):
        text = ", ".join(fl.value)
    else:
        text = fl.value
    if text == PLACEHOLDER:
        text = t(M["placeholder"])
    text = md_escape(text) if markdown else text.replace("\n", "\n    ")
    if fl.legal:
        text = f"{text} {t(M['legal_mark'])}"
    return text


def render(draft: Draft, fmt: str, t: Translator = ENGLISH) -> str:
    if fmt == "json":
        return json.dumps(draft_json(draft, t), ensure_ascii=False, indent=1) + "\n"
    md = fmt == "markdown"
    f = draft.facts
    h1, h2, bullet = ("# ", "## ", "- ") if md else ("", "", "  ")
    bold = "**" if md else ""
    out = [f"{bold}{t(M['banner'])}{bold}", ""]
    out.append(t(M["not_advice"]))
    out.append("")
    out.append(t(M["event_line"]).format(id=shown(f.id), kind=t(M["kind_" + f.kind])))
    out.append(t(M["aware_line"]).format(utc=cra_clock.fmt(f.event.aware)))
    out.append(t(M["now_line"]).format(utc=cra_clock.fmt(draft.clock.now)))
    out.append("")
    out.append(f"{h2}{t(M['deadlines_title'])}")
    rows = [(t(M["col_step"]), t(M["col_due"]), t(M["col_left"]), t(M["col_state"]))]
    for sec in draft.sections:
        due = cra_clock.fmt(sec.due) if sec.due is not None else "-"
        if sec.due is None and sec.step == "final_report" and f.kind == "vulnerability":
            due = t(M["due_unknown_fix"])
        rows.append((t(M["step_" + sec.step]), due, _left_text(sec, t), t(M["state_" + sec.state])))
    if md:
        out.append("| " + " | ".join(rows[0]) + " |")
        out.append("| " + " | ".join("---" for _ in rows[0]) + " |")
        for r in rows[1:]:
            out.append("| " + " | ".join(r) + " |")
    else:
        widths = [max(len(r[i]) for r in rows) for i in range(4)]
        for r in rows:
            out.append("  " + "  ".join(r[i].ljust(widths[i]) for i in range(4)).rstrip())
    for sec in draft.sections:
        out.append("")
        out.append(f"{h1}{t(M['title_' + sec.step])}")
        out.append("")
        for fl in sec.fields:
            label = t(M[LABELS[fl.key]])
            label_text = f"{bold}{label}{bold}" if md else f"{label}:"
            out.append(f"{bullet}{label_text}: {_field_text(fl, t, md)}" if md
                       else f"{bullet}{label_text} {_field_text(fl, t, md)}")  # fmt: skip
    out.append("")
    out.append(f"{h2}{t(M['checklist_title'])}")
    out.append("")
    out.append(t(M["checklist_intro"]))
    present = {fl.key for sec in draft.sections for fl in sec.fields if fl.legal}
    n = 0
    for key, reason in CHECKLIST:
        if key not in present:
            continue
        n += 1
        label = t(M[LABELS[key]])
        prefix = f"{n}. " if md else f"  {n}. "
        out.append(f"{prefix}{t(M['legal_mark'])} {label}: {t(M[reason])}")
    if draft.config.applies_from is not None or draft.notes:
        out.append("")
        out.append(f"{h2}{t(M['problems_title'])}")
        out.append("")
        if draft.config.applies_from is not None:
            out.append(f"{bullet}{t(M['applies']).format(date=draft.config.applies_from)}")
        for code, text in draft.notes:
            note = md_escape(text) if md else text
            out.append(f"{bullet}{t(M['clock_note']).format(code=code, text=note)}")
    out.append("")
    out.append(f"{bold}{t(M['banner'])}{bold}")
    return "\n".join(out) + "\n"


def _field_json(fl: Field) -> dict[str, Any]:
    value: Any = fl.value
    if value == PLACEHOLDER:
        value = None
    return {
        "field": fl.key,
        "value": value,
        "missing": fl.missing,
        "legal_review": fl.legal,
        "marker": LEGAL_MARK if fl.legal else None,
    }


def draft_json(draft: Draft, t: Translator = ENGLISH) -> dict[str, Any]:
    f = draft.facts
    present = {fl.key for sec in draft.sections for fl in sec.fields if fl.legal}
    return {
        "draft_only": True,
        "submitted": False,
        "sent": False,
        "notice": BANNER,
        "legal_advice": False,
        "stage": draft.stage,
        "event": {
            "id": f.id,
            "type": f.type,
            "kind": f.kind,
            "aware_utc": cra_clock.fmt(f.event.aware),
            "fix_available_utc": cra_clock.fmt(f.event.fix) if f.event.fix else None,
            "notified_utc": cra_clock.fmt(f.event.notified) if f.event.notified else None,
            "recorded_as_submitted": list(f.event.sent),
        },
        "now_utc": cra_clock.fmt(draft.clock.now),
        "deadline_source": "tools/cra_clock.py",
        "deadlines": [
            {
                "step": sec.step,
                "due_utc": cra_clock.fmt(sec.due) if sec.due is not None else None,
                "state": sec.state,
                "submitted": sec.sent,
                "seconds_left": int(sec.left.total_seconds()) if sec.left is not None else None,
            }
            for sec in draft.sections
        ],
        "sections": [
            {"step": sec.step, "fields": [_field_json(fl) for fl in sec.fields]}
            for sec in draft.sections
        ],
        "legal_review_checklist": [
            {"field": key, "legal_review": True, "marker": LEGAL_MARK, "reason": t(M[reason])}
            for key, reason in CHECKLIST
            if key in present
        ],
        "applies_from": (
            draft.config.applies_from.isoformat() if draft.config.applies_from else None
        ),
        "clock_notes": [{"code": code, "text": text} for code, text in draft.notes],
    }


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog, 80)}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="cra_report_draft.py",
        description=(
            "Drafts of the CRA Article 14 reports (early warning, notification, final report) "
            "from the facts of one event, with the deadlines of tools/cra_clock.py. "
            "LOCAL DRAFT ONLY: nothing is submitted or sent, not legal advice. "
            "Switched off unless VILNA_CRA_REPORT_DRAFT=1 or --enable."
        ),
    )
    p.add_argument("facts", nargs="?", help="facts file of one event (TOML), or - for stdin")
    p.add_argument("--enable", action="store_true", help="switch the tool on for this call")
    p.add_argument("--stage", choices=STAGES, default="both", help="which drafts (default: both)")
    p.add_argument("--format", choices=FORMATS, default="markdown", help="output format")
    p.add_argument("--now", help="the current time, for checks (default: the system clock)")
    p.add_argument("--config", help="deadline table (default: tools/cra_clock.toml)")
    p.add_argument("--output", help="write the draft to this file instead of standard output")
    p.add_argument(
        "--strict",
        action="store_true",
        help="exit code 1 also when a step of the chosen stage is overdue or there is a warning",
    )
    return p


def _fail(message: str, as_json: bool, code: int, key: str = "") -> int:
    if as_json:
        print(json.dumps({"ok": False, "exit": code, "error": key, "message": message,
                          "notice": BANNER}, ensure_ascii=False))  # fmt: skip
    else:
        print(message, file=sys.stderr)
    return code


def _report(problems: Problems, as_json: bool, path: str | None, code: int) -> None:
    if as_json:
        print(
            json.dumps(
                {
                    "ok": False,
                    "exit": code,
                    "notice": BANNER,
                    "problems": [
                        {
                            "where": p.where,
                            "code": p.code,
                            "severity": p.severity,
                            "message": _fill(p.code, {**p.params, "where": p.where}, ENGLISH),
                        }
                        for p in problems.items
                    ],
                    "errors": problems.errors,
                    "warnings": problems.warnings,
                },
                ensure_ascii=False,
                indent=1,
            )
        )
    else:
        for p in problems.items:
            print(format_problem(p, ENGLISH, path), file=sys.stderr)
        if problems.dropped:
            print(ENGLISH(M["more_problems"]).format(count=problems.dropped), file=sys.stderr)


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    now: datetime.datetime | None = None,
) -> int:
    env = os.environ if env is None else env
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    as_json = args.format == "json"
    if "-h" in raw_argv or "--help" in raw_argv:
        return 0
    if not (args.enable or _flag_on(env)):
        print(ENGLISH(M["switched_off"]), file=sys.stderr)
        return 2
    if args.facts is None:
        parser.print_usage(sys.stderr)
        print(f"cra_report_draft.py: error: {ENGLISH(M['need_facts'])}", file=sys.stderr)
        return 2

    if args.now is not None:
        try:
            current = cra_clock.parse_time(args.now, None, what="--now")[0]
        except cra_clock.InputError as e:
            why = cra_clock.format_input_error(e)
            return _fail(ENGLISH(M["bad_now"]).format(why=why), as_json, 2, e.key)
    else:
        current = now if now is not None else datetime.datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=UTC)
    current = current.astimezone(UTC)

    config_path = args.config if args.config is not None else str(DEFAULT_CONFIG)
    try:
        config, cprobs = cra_clock.load_config(config_path)
    except cra_clock.InputError as e:
        msg = f"{shown(config_path, 300)}: {cra_clock.format_input_error(e)}"
        return _fail(msg, as_json, 2, e.key)
    if cprobs.errors:
        problems = Problems()
        for p in cprobs.items:
            problems.add(p.where, p.code, p.severity, **dict(p.params))
        _report(problems, as_json, config_path, 1)
        if not as_json:
            print(ENGLISH(M["config_errors"]), file=sys.stderr)
        return 1

    try:
        doc = parse_toml(read_bytes(args.facts, MAX_FACTS_BYTES), MAX_FACTS_BYTES)
    except InputError as e:
        return _fail(f"{shown(args.facts, 300)}: {format_input_error(e)}", as_json, 2, e.key)

    problems = Problems()
    facts = check_facts(doc, problems)
    if facts is None or problems.errors:
        _report(problems, as_json, args.facts, 1)
        if not as_json:
            print(ENGLISH(M["facts_errors"]), file=sys.stderr)
        return 1

    draft = build_draft(facts, config, current, args.stage)
    for p in problems.items:
        draft.notes.append((p.code, format_problem(p)))
    overdue = [s for s in draft.sections if s.state == "overdue"]
    for s in overdue:
        draft.notes.append(("overdue", ENGLISH(M["overdue"]).format(step=s.step)))
    warnings = problems.warnings + draft.clock.problems.warnings
    bad = bool(args.strict and (overdue or warnings))
    code = 1 if bad else 0
    text = render(draft, args.format)
    if args.output is not None:
        try:
            write_output(args.output, text, (args.facts, config_path))
        except InputError as e:
            why = format_input_error(e)
            return _fail(
                ENGLISH(M["output_unsafe"]).format(path=shown(args.output, 300), why=why),
                as_json,
                2,
                e.key,
            )
        if not as_json:
            print(ENGLISH(M["output_written"]).format(path=shown(args.output, 300)),
                  file=sys.stderr)  # fmt: skip
        else:
            print(json.dumps({"ok": not bad, "exit": code, "output": args.output,
                              "notice": BANNER}, ensure_ascii=False))  # fmt: skip
    else:
        sys.stdout.write(text)
    if not as_json:
        for p in problems.items:
            print(format_problem(p, ENGLISH, args.facts), file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
