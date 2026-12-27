#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that security.txt on the site and SECURITY.md agree (RFC 9116).

    python3 tools/check_security_txt.py [--enable] [--root DIR]
        [--security-txt FILE] [--security-md FILE] [--now TIME]
        [--warn-days N] [--strict] [--report]

By default the tool reads ``<root>/site/public/.well-known/security.txt``
(the published site) and ``<root>/SECURITY.md``; ``--root`` moves both, and
``--security-txt`` / ``--security-md`` name other files, for fixtures. A
legacy ``security.txt`` at the top of the site (``site/public/security.txt``)
is noticed with ``lstat`` only and never read. Nothing is read from the
network, nothing is written and nothing is executed.

Boundary with the existing checks (nothing here repeats them):

* ``tools/check_security_docs.py`` reads ``SECURITY.md`` and ``docs/`` and
  looks for the statements the Cyber Resilience Act asks for (a private
  contact, two kinds of channel, a disclosure policy, the support period and
  so on). It never opens ``security.txt``.
* ``tools/check_site.py`` checks that ``site/public/.well-known/security.txt``
  exists, has some ``Contact`` and an ``Expires`` in the future with a time
  zone. It does not look at the other fields or at ``SECURITY.md``.
* This tool checks the RFC 9116 format of ``security.txt`` field by field and
  compares it with ``SECURITY.md``: every ``Contact`` must be named in
  ``SECURITY.md``, every way to report named in ``SECURITY.md`` should be a
  ``Contact``, ``Policy`` must point at ``SECURITY.md``,
  ``Preferred-Languages`` must name the languages ``SECURITY.md`` offers, and
  ``Encryption`` must agree with what ``SECURITY.md`` says about OpenPGP.

What is checked in ``security.txt``:

* the file is UTF-8 without NUL, control, BiDi or invisible characters, and
  every line ends with LF or CRLF;
* an OpenPGP cleartext signature envelope, if present, is well formed (armor
  header, ``Hash:`` line, blank line, dash-escaped body, signature block);
  the signature itself is not verified, and a note says so;
* every line is empty, a comment (``#``) or ``Name: value`` with one space
  after the colon; field names are case-insensitive;
* ``Contact`` at least once, each a URI with a scheme: ``mailto:`` with an
  address, ``tel:`` with a number, ``https:`` with a host; ``http:`` is an
  error;
* ``Expires`` exactly once, an RFC 3339 date-time with a time zone, not in
  the past at ``--now`` (default: the current time), a warning when it is
  within ``--warn-days`` (default 30) or more than a year ahead;
* ``Canonical``, ``Policy``, ``Acknowledgments`` and ``Hiring`` are URIs, and
  web URIs use ``https://``; ``Canonical`` ends with
  ``/.well-known/security.txt``;
* ``Encryption`` is a URI (``https:``, ``dns:``, ``openpgp4fpr:``), never a key;
* ``Preferred-Languages`` at most once, a comma-separated list of language
  tags; unknown fields are reported as a warning.

Both inputs are opened with ``O_NOFOLLOW`` and ``O_NONBLOCK`` and must be
regular files, so symbolic links, FIFOs, sockets, devices and directories are
refused without blocking. Each file is read with a size limit (1 MiB by
default, ``--max-bytes``), and the number of lines and the length of a line
are limited too.

The tool is off unless ``VILNA_CHECK_SECURITY_TXT=1`` or ``--enable`` is given.

Exit codes: 0 no errors (warnings allowed, unless ``--strict``); 1 errors
found (or warnings with ``--strict``); 2 the tool is off, the call is wrong,
or an input cannot be read safely (missing, symbolic link, FIFO, too large,
not UTF-8, NUL byte, too many or too long lines).
"""

from __future__ import annotations

import argparse
import errno
import os
import re
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from gettext import gettext as _
from pathlib import Path
from urllib.parse import unquote, urlsplit

ENV_FLAG = "VILNA_CHECK_SECURITY_TXT"
ENABLE_ENV = ENV_FLAG  # tools/test_hostile_checks.py turns the tool on by this name
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})

MIB = 1024 * 1024
DEFAULT_MAX_BYTES = 1 * MIB
HARD_MAX_BYTES = 64 * MIB
MAX_LINES = 10_000
MAX_LINE_CHARS = 4_096
DEFAULT_WARN_DAYS = 30
MAX_WARN_DAYS = 3_650
YEAR = timedelta(days=366)

DEFAULT_TXT = ("site", "public", ".well-known", "security.txt")
DEFAULT_LEGACY = ("site", "public", "security.txt")
DEFAULT_MD = ("SECURITY.md",)

KNOWN_FIELDS = frozenset(
    {
        "acknowledgments",
        "canonical",
        "contact",
        "encryption",
        "expires",
        "hiring",
        "policy",
        "preferred-languages",
    }
)
SINGLE_FIELDS = frozenset({"expires", "preferred-languages"})
HTTPS_FIELDS = frozenset({"acknowledgments", "canonical", "policy", "hiring"})

PGP_BEGIN = "-----BEGIN PGP SIGNED MESSAGE-----"
PGP_SIG_BEGIN = "-----BEGIN PGP SIGNATURE-----"
PGP_SIG_END = "-----END PGP SIGNATURE-----"

# Characters that must not appear in either file: C0 controls except tab,
# DEL and C1 controls, line and paragraph separators, BiDi controls and
# invisible format characters, interlinear annotation and tag characters.
_BAD_RANGES = (
    (0x00, 0x08),
    (0x0B, 0x1F),
    (0x7F, 0x9F),
    (0x00AD, 0x00AD),
    (0x061C, 0x061C),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x2028, 0x202E),
    (0x2060, 0x206F),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0xE0000, 0xE007F),
)
BAD_CHARS = frozenset(chr(c) for a, b in _BAD_RANGES for c in range(a, b + 1))
DROP_TABLE = {ord(ch): None for ch in BAD_CHARS}

FIELD_NAME_RE = re.compile(r"[!-9;-~]+")
SCHEME_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*):(.*)", re.DOTALL)
URI_CHARS_RE = re.compile(r"(?:[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]|[^\x00-\x7f])+")
PERCENT_RE = re.compile(r"%(?![0-9A-Fa-f]{2})")
MAILBOX_RE = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
TEL_RE = re.compile(r"\+?[0-9](?:[0-9\-.()]*[0-9])?(?:;[A-Za-z0-9\-]+=[A-Za-z0-9\-.]+)*")
LANG_TAG_RE = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*")
DNS_RE = re.compile(r"[A-Za-z0-9_](?:[A-Za-z0-9_.\-]*[A-Za-z0-9_])?(?:\?[A-Za-z0-9=&_.\-]*)?")
FPR_RE = re.compile(r"(?:[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64})")
ARMOR_HEADER_RE = re.compile(r"[!-9;-~]+: [^\r\n]*")
BASE64_RE = re.compile(r"[A-Za-z0-9+/=]+")
RFC3339_RE = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})[Tt](\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?"
    r"([Zz]|[+-]\d{2}:\d{2})"
)
DATE_ONLY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

MD_LINK_RE = re.compile(r"\]\(\s*<?([^\s)>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
URL_RE = re.compile(r"https://[^\s<>\"')\]]+")
EMAIL_RE = re.compile(
    r"(?<![\w.+%\-])[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
)

# Language names as SECURITY.md writes them (English, Ukrainian, Spanish),
# mapped to the primary language subtag.
LANGUAGE_NAMES: dict[str, tuple[str, ...]] = {
    "en": ("english", "англійськ", "inglés", "ingles"),
    "uk": ("ukrainian", "українськ", "ucraniano"),
    "es": ("spanish", "іспанськ", "español", "espanol"),
    "pl": ("polish", "польськ", "polaco"),
    "de": ("german", "німецьк", "alemán", "aleman"),
    "fr": ("french", "французьк", "francés", "frances"),
    "it": ("italian", "італійськ", "italiano"),
    "ro": ("romanian", "румунськ", "rumano"),
    "cs": ("czech", "чеськ", "checo"),
    "lt": ("lithuanian", "литовськ", "lituano"),
    "ca": ("catalan", "каталонськ", "catalán", "catala"),
    "pt": ("portuguese", "португальськ", "portugués"),
    "nl": ("dutch", "нідерландськ", "neerlandés"),
}
NO_PGP_RE = re.compile(
    r"(?:do not|don't|does not|doesn't|not yet|no)\s+(?:\w+\s+){0,3}?(?:offer|provide|support|use)"
    r"[^.\n]{0,40}?(?:openpgp|pgp|encrypt)"
    r"|(?:openpgp|pgp)[^.\n]{0,60}?(?:не\s+(?:пропонуємо|робимо|підтримуємо)|поки\s+не)"
    r"|шифрування\s+пошти\s*\(openpgp\)\s+ми\s+поки\s+не",
    re.IGNORECASE,
)


class InputError(Exception):
    """An input cannot be read safely (exit code 2)."""


class UsageError(Exception):
    """The call is wrong (exit code 2)."""


@dataclass
class Finding:
    path: str
    line: int
    level: str  # "error" or "warning"
    message: str

    def render(self) -> str:
        where = f"{self.path}:{self.line}" if self.line else self.path
        level = _("error") if self.level == "error" else _("warning")
        return f"{where}: {level}: {self.message}"


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def error(self, path: str, line: int, message: str) -> None:
        self.findings.append(Finding(path, line, "error", message))

    def warning(self, path: str, line: int, message: str) -> None:
        self.findings.append(Finding(path, line, "warning", message))

    def count(self, level: str) -> int:
        return sum(1 for f in self.findings if f.level == level)


# ------------------------------------------------------------------ safe reading


def _open_error(path: str, exc: OSError) -> InputError:
    if exc.errno == errno.ELOOP:
        return InputError(_("{path} is a symbolic link").format(path=path))
    return InputError(
        _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror or exc)
    )


def read_regular(path: str, limit: int) -> bytes:
    """Read a regular file without following a symlink or blocking on a FIFO."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise _open_error(path, exc) from exc
    try:
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode):
            raise InputError(_("{path} is a directory").format(path=path))
        if not stat.S_ISREG(info.st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
        if info.st_size > limit:
            raise InputError(
                _("{path} is larger than {limit} bytes").format(path=path, limit=limit)
            )
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise InputError(
                    _("{path} is larger than {limit} bytes").format(path=path, limit=limit)
                )
            chunks.append(chunk)
    except OSError as exc:
        raise _open_error(path, exc) from exc
    finally:
        os.close(fd)
    return b"".join(chunks)


def decode(data: bytes, path: str, report: Report) -> str:
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=path))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(
            _("{path} is not UTF-8 (byte {pos})").format(path=path, pos=exc.start)
        ) from exc
    if text.startswith("\ufeff"):
        report.warning(path, 1, _("starts with a UTF-8 byte order mark"))
        text = text[1:]
    return text


def split_lines(text: str, path: str, report: Report) -> list[str]:
    """Split into lines on LF or CRLF; a lone CR is reported (RFC 9116 section 2.2)."""
    raw = text.split("\n")
    if raw and raw[-1] == "":
        raw.pop()
    if len(raw) > MAX_LINES:
        raise InputError(_("{path} has more than {n} lines").format(path=path, n=MAX_LINES))
    lines: list[str] = []
    for number, line in enumerate(raw, 1):
        if len(line) > MAX_LINE_CHARS:
            raise InputError(
                _("{path}:{line}: line is longer than {n} characters").format(
                    path=path, line=number, n=MAX_LINE_CHARS
                )
            )
        if line.endswith("\r"):
            line = line[:-1]
        if "\r" in line:
            report.error(path, number, _("bare carriage return inside a line"))
            line = line.replace("\r", "")
        bad = sorted({ch for ch in line if ch in BAD_CHARS})
        if bad:
            names = ", ".join(f"U+{ord(ch):04X}" for ch in bad[:5])
            report.error(
                path,
                number,
                _("control, BiDi or invisible character: {names}").format(names=names),
            )
            line = line.translate(DROP_TABLE)
        lines.append(line)
    return lines


def safe_label(text: object, limit: int = 80) -> str:
    """A short, printable form of an untrusted value for messages."""
    value = str(text).translate(DROP_TABLE)
    value = "".join(ch if ch.isprintable() else "?" for ch in value)
    if len(value) > limit:
        value = value[:limit] + " (cut)"
    return repr(value)


# ------------------------------------------------------------------ clearsign


def unwrap_clearsign(lines: list[str], path: str, report: Report) -> list[tuple[int, str]]:
    """Return (line number, text) pairs of the body, unwrapping a clearsign envelope."""
    numbered = list(enumerate(lines, 1))
    start = 0
    while start < len(numbered) and numbered[start][1].strip() == "":
        start += 1
    if start >= len(numbered) or numbered[start][1].rstrip() != PGP_BEGIN:
        if any(text.rstrip() == PGP_BEGIN for _, text in numbered):
            report.error(path, 1, _("OpenPGP signed message marker is not at the start"))
        return numbered
    report.notes.append(_("OpenPGP cleartext signature found; the signature is not verified"))
    index = start + 1
    hashes = 0
    while index < len(numbered) and numbered[index][1].strip() != "":
        header = numbered[index][1].rstrip()
        if not ARMOR_HEADER_RE.fullmatch(header):
            report.error(path, numbered[index][0], _("bad armor header in the signed message"))
        elif header.startswith("Hash: "):
            hashes += 1
        index += 1
    if hashes == 0:
        report.error(path, numbered[start][0], _("signed message has no Hash header"))
    if index >= len(numbered):
        report.error(path, numbered[start][0], _("signed message has no blank line after headers"))
        return []
    index += 1  # the blank line
    body: list[tuple[int, str]] = []
    while index < len(numbered) and numbered[index][1].rstrip() != PGP_SIG_BEGIN:
        number, text = numbered[index]
        if text.startswith("- "):
            text = text[2:]
        elif text.startswith("-"):
            report.error(path, number, _("dash-escaped line without a space after the dash"))
        body.append((number, text))
        index += 1
    if index >= len(numbered):
        report.error(path, numbered[start][0], _("signed message has no signature block"))
        return body
    index += 1
    while index < len(numbered) and numbered[index][1].strip() != "":
        if not ARMOR_HEADER_RE.fullmatch(numbered[index][1].rstrip()):
            report.error(path, numbered[index][0], _("bad armor header in the signature"))
        index += 1
    index += 1
    data = 0
    while index < len(numbered) and numbered[index][1].rstrip() != PGP_SIG_END:
        text = numbered[index][1].strip()
        if text and not BASE64_RE.fullmatch(text):
            report.error(path, numbered[index][0], _("signature data is not base64"))
        data += bool(text)
        index += 1
    if index >= len(numbered):
        report.error(path, numbered[start][0], _("signature block is not closed"))
    else:
        if data == 0:
            report.error(path, numbered[index][0], _("signature block is empty"))
        for number, text in numbered[index + 1 :]:
            if text.strip():
                report.error(path, number, _("text after the end of the signature"))
                break
    return body


# ------------------------------------------------------------------ field values


def is_uri(value: str) -> bool:
    match = SCHEME_RE.fullmatch(value)
    if not match:
        return False
    rest = match.group(2)
    if not rest or not URI_CHARS_RE.fullmatch(rest):
        return False
    return not PERCENT_RE.search(rest)


def web_host_ok(value: str) -> bool:
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return bool(parts.hostname) and parts.username is None and parts.password is None


def check_contact(value: str) -> str | None:
    """Return a problem for a Contact value, or None when it is usable."""
    if not is_uri(value):
        return _("Contact {value} is not a URI with a scheme (use mailto:, tel: or https://)")
    scheme, rest = SCHEME_RE.fullmatch(value).groups()  # type: ignore[union-attr]
    scheme = scheme.lower()
    if scheme == "mailto":
        address = unquote(rest.split("?", 1)[0])
        if not MAILBOX_RE.fullmatch(address):
            return _("Contact {value} is not a valid mailto: address")
    elif scheme == "tel":
        if not TEL_RE.fullmatch(rest):
            return _("Contact {value} is not a valid tel: number")
    elif scheme == "https":
        if not web_host_ok(value):
            return _("Contact {value} has no host or carries user information")
    elif scheme == "http":
        return _("Contact {value} uses http:, web URIs must begin with https://")
    else:
        return _("Contact {value} uses the unsupported scheme {scheme}:").format(
            value=safe_label(value), scheme=safe_label(scheme, 20)
        )
    return None


def check_https_field(name: str, value: str) -> str | None:
    if not is_uri(value):
        return _("{name} {value} is not a URI").format(name=name, value=safe_label(value))
    scheme = value.split(":", 1)[0].lower()
    if scheme == "http":
        return _("{name} {value} uses http:, web URIs must begin with https://").format(
            name=name, value=safe_label(value)
        )
    if scheme != "https":
        return _("{name} {value} must be an https:// URI").format(
            name=name, value=safe_label(value)
        )
    if not web_host_ok(value):
        return _("{name} {value} has no host or carries user information").format(
            name=name, value=safe_label(value)
        )
    return None


def check_encryption(value: str) -> str | None:
    if "BEGIN PGP" in value.upper() or " " in value:
        return _("Encryption must be a URI pointing to a key, not the key itself")
    if not is_uri(value):
        return _("Encryption {value} is not a URI").format(value=safe_label(value))
    scheme, rest = SCHEME_RE.fullmatch(value).groups()  # type: ignore[union-attr]
    scheme = scheme.lower()
    if scheme == "https":
        if not web_host_ok(value):
            return _("Encryption {value} has no host").format(value=safe_label(value))
    elif scheme == "http":
        return _("Encryption {value} uses http:, web URIs must begin with https://").format(
            value=safe_label(value)
        )
    elif scheme == "dns":
        if not DNS_RE.fullmatch(rest):
            return _("Encryption {value} is not a valid dns: URI").format(value=safe_label(value))
    elif scheme == "openpgp4fpr":
        if not FPR_RE.fullmatch(rest):
            return _("Encryption {value} is not a 40- or 64-digit fingerprint").format(
                value=safe_label(value)
            )
    else:
        return _("Encryption {value} uses an unexpected scheme {scheme}:").format(
            value=safe_label(value), scheme=safe_label(scheme, 20)
        )
    return None


def parse_rfc3339(value: str) -> datetime | None:
    match = RFC3339_RE.fullmatch(value)
    if not match:
        return None
    year, month, day, hour, minute, second, frac, zone = match.groups()
    if int(second) > 60 or int(hour) > 23 or int(minute) > 59:
        return None
    try:
        base = datetime(
            int(year), int(month), int(day), int(hour), int(minute), min(int(second), 59)
        )
    except ValueError:
        return None
    if zone in ("Z", "z"):
        offset = timedelta(0)
    else:
        sign = 1 if zone[0] == "+" else -1
        zh, zm = int(zone[1:3]), int(zone[4:6])
        if zh > 23 or zm > 59:
            return None
        offset = sign * timedelta(hours=zh, minutes=zm)
    micro = int((frac or "0")[:6].ljust(6, "0"))
    try:
        return (base - offset).replace(microsecond=micro, tzinfo=UTC)
    except (OverflowError, ValueError):
        return None


def parse_now(value: str) -> datetime | None:
    if DATE_ONLY_RE.fullmatch(value):
        value = value + "T00:00:00Z"
    return parse_rfc3339(value)


# ------------------------------------------------------------------ security.txt


@dataclass
class SecurityTxt:
    fields: dict[str, list[tuple[int, str]]] = field(default_factory=dict)
    signed: bool = False

    def values(self, name: str) -> list[tuple[int, str]]:
        return self.fields.get(name, [])


def parse_security_txt(lines: list[str], path: str, report: Report) -> SecurityTxt:
    body = unwrap_clearsign(lines, path, report)
    result = SecurityTxt(signed=bool(report.notes))
    for number, raw in body:
        line = raw.rstrip(" \t")
        if line == "" or line.startswith("#"):
            continue
        if line != line.lstrip(" \t"):
            report.error(path, number, _("field line starts with white space"))
            line = line.lstrip(" \t")
        name, sep, value = line.partition(":")
        if not sep or not FIELD_NAME_RE.fullmatch(name):
            report.error(path, number, _("line is not a field, a comment or empty"))
            continue
        if not value.startswith(" "):
            report.error(path, number, _("no space after the colon in {name}:").format(name=name))
        value = value.strip(" \t")
        if not value:
            report.error(path, number, _("{name}: has an empty value").format(name=name))
            continue
        key = name.lower()
        if key not in KNOWN_FIELDS:
            report.warning(
                path, number, _("unknown field {name}: (ignored by readers)").format(name=name)
            )
        result.fields.setdefault(key, []).append((number, value))

    for key in sorted(SINGLE_FIELDS):
        found = result.values(key)
        if len(found) > 1:
            report.error(
                path,
                found[1][0],
                _("{name}: appears {n} times, at most once is allowed").format(
                    name=key, n=len(found)
                ),
            )
    if not result.values("contact"):
        report.error(path, 0, _("no Contact: field (required by RFC 9116)"))
    if not result.values("expires"):
        report.error(path, 0, _("no Expires: field (required by RFC 9116)"))

    seen: set[str] = set()
    for number, value in result.values("contact"):
        problem = check_contact(value)
        if problem:
            report.error(path, number, problem.format(value=safe_label(value)))
        norm = normalize_contact(value)
        if norm in seen:
            report.warning(
                path, number, _("Contact {value} is listed twice").format(value=safe_label(value))
            )
        seen.add(norm)
    for key in sorted(HTTPS_FIELDS):
        for number, value in result.values(key):
            problem = check_https_field(key.capitalize(), value)
            if problem:
                report.error(path, number, problem)
            elif key == "canonical":
                parts = urlsplit(value)
                if not parts.path.endswith("/.well-known/security.txt"):
                    report.warning(
                        path,
                        number,
                        _("Canonical {value} does not end with /.well-known/security.txt").format(
                            value=safe_label(value)
                        ),
                    )
                if parts.query or parts.fragment:
                    report.error(path, number, _("Canonical must not have a query or fragment"))
    for number, value in result.values("encryption"):
        problem = check_encryption(value)
        if problem:
            report.error(path, number, problem)
    for number, value in result.values("preferred-languages"):
        tags = [tag.strip(" \t") for tag in value.split(",")]
        if not all(tags) or not all(LANG_TAG_RE.fullmatch(tag) for tag in tags if tag):
            report.error(
                path,
                number,
                _(
                    "Preferred-Languages {value} is not a comma-separated list of language tags"
                ).format(value=safe_label(value)),
            )
    return result


def check_expiry(
    parsed: SecurityTxt, path: str, now: datetime, warn_days: int, report: Report
) -> None:
    for number, value in parsed.values("expires")[:1]:
        when = parse_rfc3339(value)
        if when is None:
            report.error(
                path,
                number,
                _("Expires {value} is not an RFC 3339 date-time with a time zone").format(
                    value=safe_label(value)
                ),
            )
            continue
        if when <= now:
            report.error(
                path,
                number,
                _("Expires {value} has passed (now {now}); renew it").format(
                    value=value, now=now.strftime("%Y-%m-%dT%H:%M:%SZ")
                ),
            )
        elif when - now <= timedelta(days=warn_days):
            days = (when - now).days
            report.warning(
                path,
                number,
                _("Expires {value} is in {days} days, within the {warn}-day warning window").format(
                    value=value, days=days, warn=warn_days
                ),
            )
        elif when - now > YEAR:
            report.warning(
                path,
                number,
                _("Expires {value} is more than a year ahead (RFC 9116 recommends less)").format(
                    value=value
                ),
            )


# ------------------------------------------------------------------ SECURITY.md


def normalize_url(url: str) -> str:
    url = url.rstrip(".,;:")
    try:
        parts = urlsplit(url)
    except ValueError:
        return url.lower()
    host = (parts.hostname or "").lower()
    path = parts.path.rstrip("/")
    return f"{parts.scheme.lower()}://{host}{path}"


def normalize_contact(value: str) -> str:
    match = SCHEME_RE.fullmatch(value.strip())
    if not match:
        return value.strip().lower()
    scheme, rest = match.groups()
    scheme = scheme.lower()
    if scheme == "mailto":
        return "mailto:" + unquote(rest.split("?", 1)[0]).lower()
    if scheme == "tel":
        return "tel:" + re.sub(r"[^0-9+]", "", rest.split(";", 1)[0])
    if scheme in ("https", "http"):
        return normalize_url(value.strip())
    return value.strip().lower()


@dataclass
class SecurityMd:
    contacts: set[str] = field(default_factory=set)
    emails: set[str] = field(default_factory=set)
    languages: set[str] = field(default_factory=set)
    no_pgp: bool = False
    text: str = ""


def read_security_md(text: str) -> SecurityMd:
    md = SecurityMd(text=text)
    for match in MD_LINK_RE.finditer(text):
        target = match.group(1)
        if target.lower().startswith("mailto:"):
            md.contacts.add(normalize_contact(target))
        elif target.lower().startswith("https://"):
            md.contacts.add(normalize_url(target))
    for match in URL_RE.finditer(text):
        md.contacts.add(normalize_url(match.group(0)))
    for match in EMAIL_RE.finditer(text):
        address = match.group(0).rstrip(".").lower()
        md.emails.add(address)
        md.contacts.add("mailto:" + address)
    lowered = text.lower()
    for code, names in LANGUAGE_NAMES.items():
        if any(name in lowered for name in names):
            md.languages.add(code)
    md.no_pgp = bool(NO_PGP_RE.search(text))
    return md


def is_reporting_url(url: str) -> bool:
    """A URL in SECURITY.md that is a way to report, not a link to a document."""
    lowered = url.lower()
    return "/security/advisories" in lowered or lowered.endswith("/report")


def compare(
    parsed: SecurityTxt, txt_path: str, md: SecurityMd, md_path: str, report: Report
) -> None:
    matched = 0
    listed: set[str] = set()
    for number, value in parsed.values("contact"):
        if check_contact(value):
            continue
        norm = normalize_contact(value)
        listed.add(norm)
        if norm in md.contacts:
            matched += 1
        else:
            report.error(
                txt_path,
                number,
                _("Contact {value} is not named in {md}").format(
                    value=safe_label(value), md=md_path
                ),
            )
    if parsed.values("contact") and matched == 0:
        report.error(
            txt_path,
            0,
            _("no valid Contact: matches a way to report named in {md}").format(md=md_path),
        )
    for contact in sorted(md.contacts):
        if contact.startswith("mailto:"):
            if contact not in listed:
                report.warning(
                    md_path,
                    0,
                    _("{md} names {contact}, which is not a Contact: in security.txt").format(
                        md=md_path, contact=contact
                    ),
                )
        elif is_reporting_url(contact) and contact not in listed:
            report.warning(
                md_path,
                0,
                _("{md} names {contact}, which is not a Contact: in security.txt").format(
                    md=md_path, contact=contact
                ),
            )

    policies = parsed.values("policy")
    if not policies:
        report.warning(txt_path, 0, _("no Policy: field pointing at {md}").format(md=md_path))
    md_name = os.path.basename(md_path).lower()
    for number, value in policies:
        if check_https_field("Policy", value):
            continue
        path = urlsplit(value).path.lower().rstrip("/")
        if not (path.endswith("/" + md_name) or path == md_name):
            report.error(
                txt_path,
                number,
                _("Policy {value} does not point at {md}").format(
                    value=safe_label(value), md=md_path
                ),
            )

    langs = parsed.values("preferred-languages")
    if langs and md.languages:
        number, value = langs[0]
        tags = [tag.strip().lower() for tag in value.split(",") if tag.strip()]
        primary = {tag.split("-", 1)[0] for tag in tags}
        for tag in sorted(primary - md.languages):
            report.error(
                txt_path,
                number,
                _("Preferred-Languages names {lang}, which {md} does not offer").format(
                    lang=safe_label(tag, 20), md=md_path
                ),
            )
        for code in sorted(md.languages - primary):
            report.warning(
                txt_path,
                number,
                _("{md} offers {lang}, which Preferred-Languages does not list").format(
                    md=md_path, lang=code
                ),
            )

    encryption = parsed.values("encryption")
    if encryption and md.no_pgp:
        report.error(
            txt_path,
            encryption[0][0],
            _(
                "Encryption: is present, but {md} says encrypted mail (OpenPGP) is not offered"
            ).format(md=md_path),
        )
    if not encryption and not md.no_pgp and re.search(r"openpgp|pgp", md.text, re.IGNORECASE):
        report.warning(
            txt_path,
            0,
            _("{md} mentions OpenPGP without saying it is not offered; check Encryption:").format(
                md=md_path
            ),
        )


# ------------------------------------------------------------------ CLI


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in TRUE_VALUES


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {_('error')}: {message}", file=sys.stderr)
        raise UsageError(message)


def _max_bytes(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a whole number of bytes") from exc
    if number < 1 or number > HARD_MAX_BYTES:
        raise argparse.ArgumentTypeError(f"must be between 1 and {HARD_MAX_BYTES}")
    return number


def _warn_days(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a whole number of days") from exc
    if number < 0 or number > MAX_WARN_DAYS:
        raise argparse.ArgumentTypeError(f"must be between 0 and {MAX_WARN_DAYS}")
    return number


def build_parser() -> Parser:
    parser = Parser(
        prog="check_security_txt.py",
        description=_(
            "Check that security.txt on the site and SECURITY.md agree (RFC 9116 format, "
            "expiry, contacts, policy, languages, encryption)."
        ),
    )
    parser.add_argument("--enable", action="store_true", help=_("run even if the env flag is off"))
    parser.add_argument(
        "--root", metavar="DIR", help=_("repository root (default: the parent of tools/)")
    )
    parser.add_argument("--security-txt", metavar="FILE", help=_("security.txt to check"))
    parser.add_argument("--security-md", metavar="FILE", help=_("SECURITY.md to compare with"))
    parser.add_argument(
        "--now", metavar="TIME", help=_("current time as RFC 3339 or YYYY-MM-DD (UTC)")
    )
    parser.add_argument(
        "--warn-days",
        type=_warn_days,
        default=DEFAULT_WARN_DAYS,
        metavar="N",
        help=_("warn when Expires is within N days (default {n})").format(n=DEFAULT_WARN_DAYS),
    )
    parser.add_argument("--strict", action="store_true", help=_("warnings fail the check too"))
    parser.add_argument("--report", action="store_true", help=_("print notes and the fields found"))
    parser.add_argument(
        "--max-bytes",
        type=_max_bytes,
        default=DEFAULT_MAX_BYTES,
        metavar="N",
        help=_("largest input accepted, in bytes (default {n})").format(n=DEFAULT_MAX_BYTES),
    )
    return parser


def exists_nofollow(path: str) -> bool:
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    return True


def run(args: argparse.Namespace) -> int:
    root = args.root or str(Path(__file__).resolve().parent.parent)
    if "\x00" in root:
        raise UsageError(_("a path cannot hold a NUL byte"))
    if not os.path.isdir(root):
        raise UsageError(_("--root {path} is not a directory").format(path=root))
    txt_path = args.security_txt or os.path.join(root, *DEFAULT_TXT)
    md_path = args.security_md or os.path.join(root, *DEFAULT_MD)
    for given in (args.security_txt, args.security_md, args.root):
        if given is not None and "\x00" in given:
            raise UsageError(_("a path cannot hold a NUL byte"))
    if args.now is None:
        now = datetime.now(UTC)
    else:
        parsed_now = parse_now(args.now)
        if parsed_now is None:
            raise UsageError(_("--now needs an RFC 3339 time or YYYY-MM-DD"))
        now = parsed_now

    report = Report()
    if not exists_nofollow(txt_path):
        report.error(txt_path, 0, _("security.txt is missing"))
        txt_lines: list[str] | None = None
    else:
        txt_lines = split_lines(
            decode(read_regular(txt_path, args.max_bytes), txt_path, report), txt_path, report
        )
    if not exists_nofollow(md_path):
        raise InputError(_("{path} is missing").format(path=md_path))
    md_text = decode(read_regular(md_path, args.max_bytes), md_path, report)
    md_lines = split_lines(md_text, md_path, report)

    legacy = os.path.join(root, *DEFAULT_LEGACY)
    if args.security_txt is None and exists_nofollow(legacy):
        report.warning(
            legacy,
            0,
            _("a legacy security.txt at the top of the site exists; /.well-known/ wins (RFC 9116)"),
        )

    parsed = None
    if txt_lines is not None:
        parsed = parse_security_txt(txt_lines, txt_path, report)
        check_expiry(parsed, txt_path, now, args.warn_days, report)
        compare(parsed, txt_path, read_security_md("\n".join(md_lines)), md_path, report)

    for finding in report.findings:
        print(finding.render(), file=sys.stderr)
    if args.report:
        for note in report.notes:
            print(_("note: {note}").format(note=note))
        if parsed is not None:
            for key in sorted(parsed.fields):
                print(f"{key}: {len(parsed.fields[key])}")
    errors = report.count("error")
    warnings = report.count("warning")
    print(
        _("security.txt checked against {md}: {errors} errors, {warnings} warnings").format(
            md=md_path, errors=errors, warnings=warnings
        )
    )
    if errors or (args.strict and warnings):
        return 1
    return 0


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        args = build_parser().parse_args(argv)
    except UsageError:
        return 2
    except SystemExit as exc:
        return 0 if exc.code in (0, None) else 2
    if not (args.enable or enabled(env)):
        print(
            _("check_security_txt is off; set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        return run(args)
    except (InputError, UsageError) as exc:
        print(_("check_security_txt: {message}").format(message=exc), file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
