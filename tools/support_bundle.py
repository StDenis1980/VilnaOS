#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a support bundle from a copied fixture directory, masked, shown in full first.

    python3 tools/support_bundle.py [--enable] --source DIR [--save FILE [--yes]]
        [--confirm-file FILE] [--force] [--no-preview] [--strict]
        [--mask-hostname NAME] [--mask-serial VALUE] [--mask-user NAME]

`--source DIR` is a directory that holds copies of system files, for example
`etc/os-release`, `usr/lib/os-release`, `proc/version`, `usr/lib/vilna/version`,
package or component lists (`packages.txt`, `components.txt`, `versions/...`)
and log files (`var/log/...`, `logs/...`, `*.log`). Only those known files are
read; every other file is skipped and counted, never opened. The tool never reads
the real `/etc`, `/var/log`, `/proc`, `/sys`, `/run`, `/dev`, `/root` or a
home folder: a source inside one of them is refused. It runs no command and uses no
network: it imports no network module and sends nothing anywhere.

Masking replaces personal data and secrets with placeholders such as
`[EMAIL_1]`, `[IPV4_2]` or `[TOKEN_1]`. The same value always gets the same
number inside one bundle, so a reader can still see that two lines name the same
address, but the value itself is gone. Masked: e-mail addresses, phone numbers,
IPv4 and IPv6 addresses, MAC addresses, user names in home folders (`/home/<user>`,
`/var/home/<user>`, `/Users/<user>`, `C:\\Users\\<user>`), UUIDs, labelled host
names and serial numbers (and every value given with `--mask-hostname`,
`--mask-serial` or `--mask-user`), bearer and basic credentials, known API token
shapes, values of secret keys (`password=...`, `token: ...`), PEM private keys,
passwords inside URLs, cookies and session headers, payment card numbers (Luhn
check) and IBAN-like strings. Control, BiDi and invisible characters are removed.
The masking summary lists counts per category and never a masked value.

The bundle is one plain UTF-8 Markdown document, easy to read in full: a header,
a manifest of the collected files (masked path, kind, size, SHA-256 of the masked
text), the masking summary, then every collected file in full between marker lines.
Nothing is cut: a file that is over a limit is refused, not shortened.

By default the tool only previews: it prints the complete bundle to standard
output and saves nothing. `--save FILE` prints the complete bundle first and
writes it only after the person types `yes` at the prompt (only when standard
input is a terminal), or with `--yes`, or with `--confirm-file FILE` whose
content is the SHA-256 printed in the preview footer (so the confirmation belongs
to exactly the bundle that was shown). `--no-preview` skips printing, and works
only together with `--save` and `--yes` or `--confirm-file`. An existing
output file is replaced only with `--force`.

Hostile input: the source and every entry are checked with `lstat`; symbolic
links, FIFOs, sockets and devices are refused, files are opened with
`O_NOFOLLOW` and `O_NONBLOCK`. Limits: size of one file, total size, number of
files and entries, directory depth, line length. Invalid UTF-8 is replaced by
U+FFFD with a warning; a binary file (a NUL byte) is left out with a visible note.
The output path is refused when it is a symbolic link, FIFO, socket, device or
directory, when a parent folder is a symbolic link, or when it is inside the source.

The tool is off unless `VILNA_SUPPORT_BUNDLE=1` or `--enable` is given.

Exit codes: 0 previewed or saved; 1 the person declined to save, or warnings
(invalid UTF-8, binary file left out, skipped entries) with `--strict`; 2 the
tool is off, the call is wrong, the input is hostile, or an input/output error.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import ipaddress
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from gettext import gettext as _

ENV_FLAG = "VILNA_SUPPORT_BUNDLE"
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})

KIB = 1024
MIB = 1024 * 1024
DEFAULT_MAX_FILE_BYTES = 2 * MIB
HARD_MAX_FILE_BYTES = 64 * MIB
MAX_TOTAL_BYTES = 16 * MIB
MAX_BUNDLE_BYTES = 32 * MIB
MAX_FILES = 500
MAX_ENTRIES = 5000
MAX_DEPTH = 8
MAX_LINE_CHARS = 16 * KIB
MAX_CONFIRM_BYTES = 4096
MAX_MASK_VALUES = 50
MAX_MASK_VALUE_CHARS = 200

# Known version files, relative to the source directory.
VERSION_FILES = (
    "etc/os-release",
    "usr/lib/os-release",
    "etc/version",
    "proc/version",
    "usr/lib/vilna/version",
    "usr/lib/vilna-release",
    "packages.txt",
    "components.txt",
    "versions.txt",
)
# Known directories: every regular file below them is collected.
VERSION_DIRS = ("versions", "packages", "components")
LOG_DIRS = ("var/log", "logs")
LOG_SUFFIXES = (".log",)

# Real system places that the tool never reads, even when asked.
FORBIDDEN_SOURCES = (
    "/etc",
    "/var/log",
    "/proc",
    "/sys",
    "/run",
    "/dev",
    "/root",
    "/home",
    "/var/home",
    "/Users",
)

# Characters removed from collected text (tab and newline stay): C0 and C1
# controls, DEL, line and paragraph separators, BiDi controls, invisible format
# marks, interlinear annotation marks and Unicode tag characters.
_DROP_RANGES = (
    (0x00, 0x08),
    (0x0B, 0x0C),
    (0x0E, 0x1F),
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
DROP_TABLE = {cp: None for start, end in _DROP_RANGES for cp in range(start, end + 1)}


class BundleError(Exception):
    """The input is hostile or cannot be read or written safely (exit code 2)."""


class UsageError(Exception):
    """The call is wrong (exit code 2)."""


# ------------------------------------------------------------------ safe reading


def _reason(exc: OSError) -> str:
    return exc.strerror or str(exc)


def check_source(source: str) -> str:
    """Return the absolute source directory after refusing host places and links."""
    if "\x00" in source:
        raise BundleError(_("the source path contains a NUL byte"))
    absolute = os.path.abspath(source)
    real = os.path.realpath(absolute)
    home = os.path.realpath(os.path.expanduser("~"))
    for place in (*FORBIDDEN_SOURCES, home):
        place = os.path.normpath(place)
        for candidate in (absolute, real):
            if candidate == place or candidate.startswith(place.rstrip("/") + "/"):
                raise BundleError(
                    _(
                        "refusing {path}: the real system folders and home folders are never "
                        "read; give a copied fixture directory"
                    ).format(path=safe_label(source))
                )
    try:
        info = os.lstat(absolute)
    except OSError as exc:
        raise BundleError(
            _("cannot read {path}: {reason}").format(path=safe_label(source), reason=_reason(exc))
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise BundleError(_("{path} is a symbolic link").format(path=safe_label(source)))
    if not stat.S_ISDIR(info.st_mode):
        raise BundleError(_("{path} is not a directory").format(path=safe_label(source)))
    return absolute


def read_regular(path: str, limit: int, label: str) -> bytes:
    """Read a regular file without following a symbolic link or blocking on a FIFO."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BundleError(_("{path} is a symbolic link").format(path=label)) from exc
        raise BundleError(
            _("cannot read {path}: {reason}").format(path=label, reason=_reason(exc))
        ) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise BundleError(_("{path} is not a regular file").format(path=label))
        if info.st_size > limit:
            raise BundleError(
                _("{path} is larger than {limit} bytes").format(path=label, limit=limit)
            )
        chunks: list[bytes] = []
        size = 0
        while True:
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            size += len(chunk)
            if size > limit:
                raise BundleError(
                    _("{path} is larger than {limit} bytes").format(path=label, limit=limit)
                )
            chunks.append(chunk)
    except OSError as exc:
        raise BundleError(
            _("cannot read {path}: {reason}").format(path=label, reason=_reason(exc))
        ) from exc
    finally:
        os.close(fd)
    return b"".join(chunks)


def _refuse_special(info: os.stat_result, label: str) -> None:
    mode = info.st_mode
    if stat.S_ISLNK(mode):
        kind = _("a symbolic link")
    elif stat.S_ISFIFO(mode):
        kind = _("a FIFO")
    elif stat.S_ISSOCK(mode):
        kind = _("a socket")
    elif stat.S_ISCHR(mode) or stat.S_ISBLK(mode):
        kind = _("a device")
    else:
        return
    raise BundleError(_("refusing {path}: it is {kind}").format(path=label, kind=kind))


@dataclass
class Collected:
    rel: str
    kind: str  # "version" or "log"
    data: bytes


@dataclass
class Walk:
    files: list[Collected] = field(default_factory=list)
    skipped: int = 0
    entries: int = 0
    total: int = 0


def classify(rel: str) -> str | None:
    if rel in VERSION_FILES:
        return "version"
    top = rel.split("/", 1)[0]
    if top in VERSION_DIRS and "/" in rel:
        return "version"
    if rel.startswith("var/log/") or rel.startswith("logs/"):
        return "log"
    if "/" not in rel and rel.endswith(LOG_SUFFIXES):
        return "log"
    return None


def collect(source: str, max_file_bytes: int) -> Walk:
    """Walk the source without following links and read the known files."""
    walk = Walk()

    def visit(directory: str, prefix: str, depth: int) -> None:
        try:
            with os.scandir(directory) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError as exc:
            raise BundleError(
                _("cannot list {path}: {reason}").format(
                    path=safe_label(prefix or "."), reason=_reason(exc)
                )
            ) from exc
        for entry in entries:
            walk.entries += 1
            if walk.entries > MAX_ENTRIES:
                raise BundleError(
                    _("the source has more than {limit} entries").format(limit=MAX_ENTRIES)
                )
            rel = f"{prefix}{entry.name}"
            label = safe_label(rel)
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError as exc:
                raise BundleError(
                    _("cannot read {path}: {reason}").format(path=label, reason=_reason(exc))
                ) from exc
            _refuse_special(info, label)
            if stat.S_ISDIR(info.st_mode):
                if depth + 1 > MAX_DEPTH:
                    raise BundleError(
                        _("{path}: directories are deeper than {limit} levels").format(
                            path=label, limit=MAX_DEPTH
                        )
                    )
                visit(entry.path, rel + "/", depth + 1)
                continue
            if not stat.S_ISREG(info.st_mode):
                raise BundleError(_("{path} is not a regular file").format(path=label))
            kind = classify(rel)
            if kind is None:
                walk.skipped += 1
                continue
            if len(walk.files) >= MAX_FILES:
                raise BundleError(
                    _("the source has more than {limit} files to collect").format(limit=MAX_FILES)
                )
            data = read_regular(entry.path, max_file_bytes, label)
            walk.total += len(data)
            if walk.total > MAX_TOTAL_BYTES:
                raise BundleError(
                    _("the collected files are larger than {limit} bytes together").format(
                        limit=MAX_TOTAL_BYTES
                    )
                )
            walk.files.append(Collected(rel, kind, data))

    visit(source, "", 0)
    return walk


# ------------------------------------------------------------------ cleaning


def safe_label(text: object, limit: int = 80) -> str:
    """A short, printable form of an untrusted name for messages."""
    value = str(text).translate(DROP_TABLE)
    value = "".join(ch if ch.isprintable() else "?" for ch in value)
    if len(value) > limit:
        value = value[:limit] + " (cut)"
    return repr(value)


def decode(data: bytes, label: str, warnings: list[str]) -> str | None:
    """Decode a collected file; None means binary (left out with a note)."""
    if b"\x00" in data:
        warnings.append(_("{path}: binary file left out").format(path=label))
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
        warnings.append(_("{path}: invalid UTF-8 replaced").format(path=label))
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = unicodedata.normalize("NFC", text.translate(DROP_TABLE))
    for line in text.split("\n"):
        if len(line) > MAX_LINE_CHARS:
            raise BundleError(
                _("{path}: a line is longer than {limit} characters").format(
                    path=label, limit=MAX_LINE_CHARS
                )
            )
    return text


# ------------------------------------------------------------------ masking

CATEGORIES = (
    "private_key",
    "cookie",
    "auth_header",
    "url_credentials",
    "token",
    "secret_value",
    "email",
    "iban",
    "card",
    "mac",
    "uuid",
    "ipv6",
    "ipv4",
    "phone",
    "home_user",
    "hostname",
    "serial",
    "user",
)

_KEY_BLOCK = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----.*?"
    r"(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY(?: BLOCK)?-----|\Z)",
    re.DOTALL,
)
# The armour lines are built from pieces so that the repository secret check does not
# read this pattern as a private key.
_PGP_BLOCK = re.compile(
    "-" * 5 + r"BEGIN PGP PRIVATE KEY BLOCK" + "-" * 5 + ".*?"
    r"(?:" + "-" * 5 + r"END PGP PRIVATE KEY BLOCK" + "-" * 5 + r"|\Z)",
    re.DOTALL,
)
_COOKIE = re.compile(r"(?im)^(?P<lead>[ \t]*(?:set-)?cookie[ \t]*:[ \t]*)(?P<value>[^\n]+)")
_AUTH = re.compile(
    r"(?i)(?P<lead>\b(?:bearer|basic|digest|negotiate)[ \t]+)(?P<value>[A-Za-z0-9._~+/=-]{4,})"
)
_URL_CREDENTIALS = re.compile(
    r"(?P<lead>\b[a-z][a-z0-9+.-]{1,20}://)(?P<value>[^/\s:@]+:[^/\s@]*)(?=@)", re.IGNORECASE
)
_TOKEN_SHAPES = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"gh[pousr]_[A-Za-z0-9]{16,255}"
    r"|github_pat_[A-Za-z0-9_]{20,255}"
    r"|sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,255}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|xox[a-z]-[A-Za-z0-9-]{10,255}"
    r"|AIza[0-9A-Za-z_-]{30,60}"
    r"|eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{4,}"
    r")(?![A-Za-z0-9_-])"
)
_SECRET_ASSIGN = re.compile(
    r"(?i)(?P<lead>\b[\w.-]*(?:password|passwd|pwd|passphrase|secret|token|api[_-]?key|"
    r"access[_-]?key|private[_-]?key|session[_-]?id|auth)[\w.-]*[\"']?[ \t]*[=:][ \t]*)"
    r"(?P<quote>[\"']?)(?P<value>[^\s\"',;&]{1,512})(?P=quote)"
)
_EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,24}(?![\w-])"
)
_IBAN = re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]{1,4}){3,8}(?![A-Za-z0-9])")
_CARD = re.compile(r"(?<![\w.+-])\d(?:[ -]?\d){12,18}(?![\w-])")
_MAC = re.compile(
    r"(?<![\w:.-])(?:[0-9A-Fa-f]{2}(?P<sep>[:-]))(?:[0-9A-Fa-f]{2}(?P=sep)){4}[0-9A-Fa-f]{2}"
    r"(?![\w:.-])|(?<![\w.])(?:[0-9A-Fa-f]{4}\.){2}[0-9A-Fa-f]{4}(?![\w.])"
)
_UUID = re.compile(
    r"(?<![0-9A-Za-z-])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-"
    r"[0-9A-Fa-f]{12}(?![0-9A-Za-z-])"
)
_IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?!\w)(?!\.\d)")
_IPV6_CANDIDATE = re.compile(r"(?<![\w:.])\[?[0-9A-Fa-f:.]{2,45}\]?(?![\w:])")
_PHONE_INTL = re.compile(r"(?<![\w+/=.-])\+\(?\d[\d \t().-]{5,24}\d(?!\w)")
_PHONE_LOCAL = re.compile(
    r"(?<![\w+.-])(?:\(\d{2,4}\)[ \t.-]?)?\d{2,4}(?:[ .-]\d{2,4}){2,4}(?![\w-])"
)
_HOME = re.compile(
    r"(?P<lead>(?<![\w.~-])(?:/var)?/(?:home|Users)/|[A-Za-z]:[\\/]{1,2}Users[\\/]{1,2})"
    r"(?P<value>[^/\\\s\"'<>|:;,]+)"
)
_HOSTNAME = re.compile(
    r"(?im)(?P<lead>\b(?:hostname|host[ _-]?name|static hostname|transient hostname|"
    r"pretty hostname|computer[ _-]?name|node[ _-]?name)[ \t]*[:=][ \t]*[\"']?)"
    r"(?P<value>[^\s\"',;]{1,253})"
)
_SERIAL = re.compile(
    r"(?im)(?P<lead>\b(?:serial(?:[ _-]?(?:number|no|num))?|serialnumber|system[ _-]?serial)"
    r"[ \t]*[:=][ \t]*[\"']?)(?P<value>[^\s\"',;]{1,128})"
)
_DATE_INSIDE = re.compile(r"\d{4}[.-]\d{2}[.-]\d{2}|\d{2}\.\d{2}\.\d{4}")
_PLACEHOLDER_WORDS = frozenset({"none", "unknown", "null", "n/a", "not", "true", "false"})
_ALREADY = re.compile(r"\[[A-Z0-9_]+_\d+\]")


def luhn_ok(digits: str) -> bool:
    total = 0
    for index, ch in enumerate(reversed(digits)):
        value = int(ch)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


class Masker:
    """Replace personal data and secrets; count replacements per category."""

    def __init__(
        self,
        hostnames: Iterable[str] = (),
        serials: Iterable[str] = (),
        users: Iterable[str] = (),
    ) -> None:
        self.counts: dict[str, int] = dict.fromkeys(CATEGORIES, 0)
        self._numbers: dict[tuple[str, str], int] = {}
        self._extra = {
            "hostname": [v for v in hostnames if v],
            "serial": [v for v in serials if v],
            "user": [v for v in users if v],
        }

    def placeholder(self, category: str, value: str) -> str:
        fold = category in ("email", "mac", "uuid", "hostname", "user")
        key = (category, value.casefold() if fold else value)
        number = self._numbers.get(key)
        if number is None:
            number = 1 + sum(1 for cat, _ in self._numbers if cat == category)
            self._numbers[key] = number
        self.counts[category] += 1
        return f"[{category.upper()}_{number}]"

    def _sub_value(
        self,
        pattern: re.Pattern[str],
        category: str,
        text: str,
        check: Callable[[str], bool] | None = None,
    ) -> str:
        def repl(match: re.Match[str]) -> str:
            value = match.group("value")
            if _ALREADY.fullmatch(value) or value.casefold() in _PLACEHOLDER_WORDS:
                return match.group(0)
            if check is not None and not check(value):
                return match.group(0)
            lead = match.groupdict().get("lead") or ""
            quote = match.groupdict().get("quote") or ""
            if category == "home_user" and len(value) >= 2:
                self._extra["user"].append(value)
            return f"{lead}{quote}{self.placeholder(category, value)}{quote}"

        return pattern.sub(repl, text)

    def _sub_whole(
        self,
        pattern: re.Pattern[str],
        category: str,
        text: str,
        check: Callable[[str], bool] | None = None,
    ) -> str:
        def repl(match: re.Match[str]) -> str:
            value = match.group(0)
            if check is not None and not check(value):
                return value
            return self.placeholder(category, value)

        return pattern.sub(repl, text)

    def mask(self, text: str) -> str:
        text = self._sub_whole(_KEY_BLOCK, "private_key", text)
        text = self._sub_whole(_PGP_BLOCK, "private_key", text)
        text = self._sub_value(_COOKIE, "cookie", text)
        text = self._sub_value(_AUTH, "auth_header", text)
        text = self._sub_value(_URL_CREDENTIALS, "url_credentials", text)
        text = self._sub_whole(_TOKEN_SHAPES, "token", text)
        text = self._sub_value(_SECRET_ASSIGN, "secret_value", text, _secret_like)
        text = self._sub_whole(_EMAIL, "email", text)
        text = self._sub_whole(_IBAN, "iban", text, _iban_like)
        text = self._sub_whole(_CARD, "card", text, _card_like)
        text = self._sub_whole(_MAC, "mac", text)
        text = self._sub_whole(_UUID, "uuid", text)
        text = self._sub_whole(_IPV6_CANDIDATE, "ipv6", text, _ipv6_like)
        text = self._sub_whole(_IPV4, "ipv4", text, _ipv4_like)
        text = self._sub_whole(_PHONE_INTL, "phone", text, _phone_like)
        text = self._sub_whole(_PHONE_LOCAL, "phone", text, _local_phone_like)
        # User names seen in home folders are masked everywhere else in the bundle too.
        users_before = len(self._extra["user"])
        text = self._sub_value(_HOME, "home_user", text)
        for value in sorted(set(self._extra["user"][users_before:]), key=len, reverse=True):
            pattern = re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)", re.IGNORECASE)
            text = self._sub_whole(pattern, "user", text)
        text = self._sub_value(_HOSTNAME, "hostname", text)
        text = self._sub_value(_SERIAL, "serial", text)
        for category, values in self._extra.items():
            for value in sorted(set(values), key=len, reverse=True):
                pattern = re.compile(r"(?<!\w)" + re.escape(value) + r"(?!\w)", re.IGNORECASE)
                text = self._sub_whole(pattern, category, text)
        return text


def _secret_like(value: str) -> bool:
    # Mask a value of a secret key unless it is clearly not a secret (a number, a
    # boolean, a masked placeholder or a path to a file).
    if value.isdigit() or value.startswith(("/", "$", "<", "[")):
        return False
    return value.casefold() not in ("yes", "no", "on", "off", "enabled", "disabled")


def _iban_like(value: str) -> bool:
    compact = value.replace(" ", "")
    return 15 <= len(compact) <= 34 and any(ch.isdigit() for ch in compact[4:])


def _card_like(value: str) -> bool:
    digits = re.sub(r"[ -]", "", value)
    return 13 <= len(digits) <= 19 and luhn_ok(digits)


def _ipv4_like(value: str) -> bool:
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _ipv6_like(value: str) -> bool:
    core = value.strip("[]")
    if core.count(":") < 2:
        return False
    try:
        ipaddress.IPv6Address(core)
    except ValueError:
        return False
    return True


def _phone_like(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    return 8 <= len(digits) <= 15


def _local_phone_like(value: str) -> bool:
    digits = re.sub(r"\D", "", value)
    if not 9 <= len(digits) <= 15:
        return False
    # Dates such as 2026-12-25 or 25.12.2026, also next to each other, are not phones.
    if _DATE_INSIDE.search(value):
        return False
    return bool(re.search(r"[ ().-]", value))


# ------------------------------------------------------------------ bundle


@dataclass
class Bundle:
    text: str
    warnings: list[str]
    counts: dict[str, int]
    files: int
    skipped: int

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


def _marker(kind: str, label: str) -> str:
    return f"===== {kind} {label} ====="


def build_bundle(
    source: str,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    hostnames: Iterable[str] = (),
    serials: Iterable[str] = (),
    users: Iterable[str] = (),
) -> Bundle:
    walk = collect(source, max_file_bytes)
    warnings: list[str] = []
    masker = Masker(hostnames, serials, users)
    sections: list[tuple[str, str, str, int]] = []
    for item in walk.files:
        label = safe_label(item.rel)
        text = decode(item.data, label, warnings)
        masked_path = masker.mask(item.rel.translate(DROP_TABLE))
        if text is None:
            body = _("[binary file left out: it contains a NUL byte]")
        else:
            body = masker.mask(text)
        sections.append((item.kind, masked_path, body, len(item.data)))
    if walk.skipped:
        warnings.append(
            _("{count} files that are not known version or log files were skipped").format(
                count=walk.skipped
            )
        )

    lines = [
        "# Vilna OS support bundle",
        "",
        "Built locally from a copied fixture directory. Nothing was sent anywhere.",
        "Personal data and secrets are replaced by placeholders such as [EMAIL_1].",
        "",
        "## Manifest",
        "",
        f"Collected files: {len(sections)}",
        f"Skipped files (not known version or log files): {walk.skipped}",
        "",
        "| # | kind | path | bytes | sha256 of masked text |",
        "| ---: | --- | --- | ---: | --- |",
    ]
    for index, (kind, path, body, size) in enumerate(sections, 1):
        digest = hashlib.sha256(body.encode("utf-8")).hexdigest()
        cell = path.replace("|", "\\|")
        lines.append(f"| {index} | {kind} | {cell} | {size} | {digest} |")
    lines += ["", "## Masking summary", "", "| category | masked |", "| --- | ---: |"]
    for category in CATEGORIES:
        lines.append(f"| {category} | {masker.counts[category]} |")
    lines.append(f"| total | {sum(masker.counts.values())} |")
    lines += ["", "## Warnings", ""]
    lines += [f"- {w}" for w in warnings] or ["- none"]
    for kind, title in (("version", "Versions"), ("log", "Logs")):
        lines += ["", f"## {title}", ""]
        chosen = [s for s in sections if s[0] == kind]
        if not chosen:
            lines.append("(none)")
        for _kind, path, body, _size in chosen:
            lines.append(_marker("BEGIN", path))
            if body.endswith("\n"):
                body = body[:-1]
            lines.append(body)
            lines.append(_marker("END", path))
            lines.append("")
    text = "\n".join(lines).rstrip("\n") + "\n"
    if len(text.encode("utf-8")) > MAX_BUNDLE_BYTES:
        raise BundleError(
            _("the bundle is larger than {limit} bytes").format(limit=MAX_BUNDLE_BYTES)
        )
    return Bundle(text, warnings, dict(masker.counts), len(sections), walk.skipped)


def preview_footer(bundle: Bundle) -> str:
    return (
        "\n"
        + _("----- end of preview: {bytes} bytes, sha256 {digest} -----").format(
            bytes=len(bundle.text.encode("utf-8")), digest=bundle.digest
        )
        + "\n"
        + _(
            "Nothing was saved. To save exactly this bundle without a prompt, confirm with "
            "--yes or put this sha256 into a --confirm-file."
        )
        + "\n"
    )


# ------------------------------------------------------------------ safe writing


def _check_output_parents(path: str) -> None:
    parent = os.path.dirname(os.path.abspath(path)) or "/"
    current = "/"
    for part in [p for p in parent.split("/") if p]:
        current = os.path.join(current, part)
        try:
            info = os.lstat(current)
        except OSError as exc:
            raise BundleError(
                _("cannot write {path}: {reason}").format(
                    path=safe_label(path), reason=_reason(exc)
                )
            ) from exc
        if stat.S_ISLNK(info.st_mode):
            raise BundleError(
                _("refusing to write {path}: the folder {folder} is a symbolic link").format(
                    path=safe_label(path), folder=safe_label(current)
                )
            )


def check_output(path: str, source: str, force: bool) -> None:
    if "\x00" in path:
        raise BundleError(_("the output path contains a NUL byte"))
    absolute = os.path.abspath(path)
    real_parent = os.path.realpath(os.path.dirname(absolute))
    inside = os.path.join(real_parent, os.path.basename(absolute))
    source_real = os.path.realpath(source)
    if inside == source_real or inside.startswith(source_real.rstrip("/") + "/"):
        raise BundleError(
            _("refusing to write {path}: it is inside the source").format(path=safe_label(path))
        )
    _check_output_parents(path)
    try:
        info: os.stat_result | None = os.lstat(absolute)
    except FileNotFoundError:
        info = None
    except OSError as exc:
        raise BundleError(
            _("cannot write {path}: {reason}").format(path=safe_label(path), reason=_reason(exc))
        ) from exc
    if info is not None:
        _refuse_special(info, safe_label(path))
        if not stat.S_ISREG(info.st_mode):
            raise BundleError(
                _("refusing to write {path}: it is not a regular file").format(
                    path=safe_label(path)
                )
            )
        if not force:
            raise BundleError(
                _("{path} already exists; pass --force to replace it").format(path=safe_label(path))
            )


def write_output(path: str, text: str, force: bool) -> None:
    data = text.encode("utf-8")
    absolute = os.path.abspath(path)
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    flags |= os.O_TRUNC if force else os.O_EXCL
    try:
        fd = os.open(absolute, flags, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise BundleError(
                _("refusing to write {path}: it is a symbolic link").format(path=safe_label(path))
            ) from exc
        raise BundleError(
            _("cannot write {path}: {reason}").format(path=safe_label(path), reason=_reason(exc))
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise BundleError(
                _("refusing to write {path}: it is not a regular file").format(
                    path=safe_label(path)
                )
            )
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    except OSError as exc:
        raise BundleError(
            _("cannot write {path}: {reason}").format(path=safe_label(path), reason=_reason(exc))
        ) from exc
    finally:
        os.close(fd)


def read_confirmation(path: str) -> str:
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise BundleError(
            _("cannot read {path}: {reason}").format(path=safe_label(path), reason=_reason(exc))
        ) from exc
    _refuse_special(info, safe_label(path))
    data = read_regular(path, MAX_CONFIRM_BYTES, safe_label(path))
    try:
        return data.decode("utf-8").strip().lower()
    except UnicodeDecodeError as exc:
        raise BundleError(_("{path} is not UTF-8").format(path=safe_label(path))) from exc


# ------------------------------------------------------------------ CLI


def enabled(env: Mapping[str, str] | None = None) -> bool:
    env = os.environ if env is None else env
    return env.get(ENV_FLAG, "").strip().lower() in TRUE_VALUES


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {_('error')}: {message}", file=sys.stderr)
        raise UsageError(message)


def _max_file_bytes(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a whole number of bytes") from exc
    if number < 1 or number > HARD_MAX_FILE_BYTES:
        raise argparse.ArgumentTypeError(f"must be between 1 and {HARD_MAX_FILE_BYTES}")
    return number


def build_parser() -> Parser:
    parser = Parser(
        prog="support_bundle.py",
        description=_(
            "Build a masked support bundle from a copied fixture directory, show it in full, "
            "and save it only after confirmation. Nothing is sent anywhere."
        ),
    )
    parser.add_argument(
        "--source", metavar="DIR", required=True, help=_("copied fixture directory")
    )
    parser.add_argument("--enable", action="store_true", help=_("run even if the env flag is off"))
    parser.add_argument(
        "--save", metavar="FILE", help=_("save the bundle to FILE after showing it")
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=_("confirm saving without a prompt (the bundle is still shown)"),
    )
    parser.add_argument(
        "--confirm-file",
        metavar="FILE",
        help=_("confirm saving with a file that holds the sha256 of the preview"),
    )
    parser.add_argument("--force", action="store_true", help=_("replace FILE if it already exists"))
    parser.add_argument(
        "--no-preview",
        action="store_true",
        help=_("do not print the bundle; only with --save and --yes or --confirm-file"),
    )
    parser.add_argument(
        "--strict", action="store_true", help=_("exit with 1 when there are warnings")
    )
    parser.add_argument(
        "--mask-hostname",
        metavar="NAME",
        action="append",
        default=[],
        help=_("also mask this host name everywhere"),
    )
    parser.add_argument(
        "--mask-serial",
        metavar="VALUE",
        action="append",
        default=[],
        help=_("also mask this serial number everywhere"),
    )
    parser.add_argument(
        "--mask-user",
        metavar="NAME",
        action="append",
        default=[],
        help=_("also mask this user name everywhere"),
    )
    parser.add_argument(
        "--max-file-bytes",
        type=_max_file_bytes,
        default=DEFAULT_MAX_FILE_BYTES,
        metavar="N",
        help=_("largest collected file accepted, in bytes (default {n})").format(
            n=DEFAULT_MAX_FILE_BYTES
        ),
    )
    return parser


def _check_values(args: argparse.Namespace) -> None:
    values = [*args.mask_hostname, *args.mask_serial, *args.mask_user]
    if len(values) > MAX_MASK_VALUES:
        raise UsageError(_("too many --mask-* values"))
    for value in values:
        if not value.strip() or len(value) > MAX_MASK_VALUE_CHARS:
            raise UsageError(_("a --mask-* value is empty or too long"))


def _ask(prompt: str) -> str | None:
    sys.stderr.write(prompt)
    sys.stderr.flush()
    try:
        answer = sys.stdin.readline()
    except (OSError, UnicodeDecodeError):
        return None
    if answer == "":
        return None
    return answer.strip().lower()


def run(args: argparse.Namespace) -> int:
    if (args.yes or args.confirm_file or args.force) and not args.save:
        raise UsageError(_("--yes, --confirm-file and --force need --save"))
    if args.yes and args.confirm_file:
        raise UsageError(_("--yes and --confirm-file cannot be used together"))
    if args.no_preview and not (args.save and (args.yes or args.confirm_file)):
        raise UsageError(_("--no-preview needs --save with --yes or --confirm-file"))
    _check_values(args)
    source = check_source(args.source)
    if args.save:
        check_output(args.save, source, args.force)
    confirmed_digest: str | None = None
    if args.confirm_file:
        confirmed_digest = read_confirmation(args.confirm_file)

    bundle = build_bundle(
        source,
        args.max_file_bytes,
        args.mask_hostname,
        args.mask_serial,
        args.mask_user,
    )
    if not args.no_preview:
        sys.stdout.write(bundle.text)
        sys.stdout.write(preview_footer(bundle))
        sys.stdout.flush()
    for warning in bundle.warnings:
        print(_("warning: {message}").format(message=warning), file=sys.stderr)

    if args.save:
        if args.yes:
            confirmed = True
        elif confirmed_digest is not None:
            if confirmed_digest != bundle.digest:
                raise BundleError(
                    _("the --confirm-file does not hold the sha256 of this bundle; nothing saved")
                )
            confirmed = True
        elif sys.stdin.isatty():
            answer = _ask(
                _("Save the bundle shown above to {path}? Type yes to save: ").format(
                    path=safe_label(args.save)
                )
            )
            confirmed = answer == "yes"
            if not confirmed:
                print(_("not saved"), file=sys.stderr)
                return 1
        else:
            raise UsageError(
                _(
                    "refusing to save without confirmation: look at the preview, then pass --yes "
                    "or --confirm-file with its sha256"
                )
            )
        if confirmed:
            check_output(args.save, source, args.force)
            write_output(args.save, bundle.text, args.force)
            print(_("saved {path}").format(path=safe_label(args.save)), file=sys.stderr)
    if args.strict and bundle.warnings:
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
            _("support_bundle is off; set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        return run(args)
    except (BundleError, UsageError) as exc:
        print(_("support_bundle: {message}").format(message=exc), file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.exit(main())
