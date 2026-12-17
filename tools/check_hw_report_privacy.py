#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Privacy check of an anonymised hardware report (wave 11, D179).

Takes one JSON report of vilna-hw-report (obs/packages/vilna-hw-report, `--json`) and
checks that it carries nothing that points to one computer or one person: serial
numbers, MAC addresses, UUIDs of disks and partitions, the host name, the user name,
IP addresses, SSIDs, paths in a home folder, TPM endorsement key (EK) identifiers,
and e-mail addresses or IBANs as well.

Two layers:
* an allow-list of fields: the fields and device fields that vilna-hw-report writes
  (version, system, kernel, model, firmware, secure_boot, cpu, memory_gib, tpm,
  devices, no_driver; in a device: kind, name, ids, driver, note). Any other field,
  at any depth, is an error. A field with a personal-looking name (serial, mac, uuid,
  hostname ...) is named as such;
* a scan of every string, key and number for identifiers, also when they are hidden
  inside free text ("model name with a serial in brackets"), written with look-alike
  letters, full-width characters, invisible characters, split by spaces, or encoded
  (percent-encoding, base64, hexadecimal).

`--scrub` writes a cleaned copy of the report to standard output: fields outside
the allow-list are dropped, and a value with an identifier in it is replaced whole
(a string by "[removed]", a number by 0, a device or list by an empty one). The
list of what was removed goes to standard error and names paths and kinds only,
never the removed values.

The report is untrusted data: it is never executed, a symbolic link, a folder or a
FIFO is not read, and everything printed from it is escaped.

The command line works only with VILNA_HW_REPORT_PRIVACY=1 (off by default).
Exit code: 0 clean, 1 findings (with --strict also warnings), 2 wrong call, switched
off, or the report cannot be read or parsed.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import gettext
import ipaddress
import json
import math
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote_to_bytes

DOMAIN = "vilna-hw-report-privacy"
ENV_FLAG = "VILNA_HW_REPORT_PRIVACY"

MAX_BYTES = 1024 * 1024  # the same limit as hw_report_aggregate.py; a real report is a few KiB
MAX_DEPTH = 8  # a report has 3 levels: object, devices list, device object
MAX_ITEMS = 200  # devices in one list; hw_report_aggregate.py reads 200 per report
MAX_STRING = 500  # characters in one string value
MAX_SCAN = 4000  # characters of one string scanned for identifiers (longer is an error anyway)
MAX_KEY = 200
MAX_FINDINGS = 500  # findings kept; more are counted only
MAX_DECODED = 64  # decoded layers scanned per string
MAX_NUMBER_DIGITS = 12
REMOVED = "[removed]"

TOP_STRINGS = ("version", "system", "kernel", "model", "firmware", "secure_boot", "cpu", "tpm")
TOP_LISTS = ("devices", "no_driver")
TOP_FIELDS = TOP_STRINGS + TOP_LISTS + ("memory_gib",)
DEVICE_FIELDS = ("kind", "name", "ids", "driver", "note")
DEVICE_KINDS = ("wifi", "graphics", "npu", "fingerprint", "camera", "sound", "bluetooth", "pci")

LANGUAGES = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip

ERROR, WARNING = "error", "warning"


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it (the tools of the repo do this)."""
    return text


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")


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


ENGLISH = Translator.__new__(Translator)
ENGLISH._t = gettext.NullTranslations()


# --- messages (English gettext keys) ---------------------------------------------------

M = {
    "switched_off": N_(
        "The hardware report privacy check is switched off. "
        "Set VILNA_HW_REPORT_PRIVACY=1 to use it."
    ),
    "bad_lang": N_("--lang must be one of the 15 languages of Vilna."),
    "missing": N_("the file does not exist."),
    "denied": N_("the file cannot be read: permission denied."),
    "not_regular": N_("not a regular file (a folder, a link, a pipe or a device)."),
    "cannot_read": N_("the file cannot be read ({why})."),
    "too_big": N_("the report is larger than {limit} bytes."),
    "bad_utf8": N_("the report is not valid UTF-8 text."),
    "bom": N_("the report starts with a byte order mark."),
    "nul": N_("the report contains a NUL byte."),
    "bad_json": N_("the report is not valid JSON."),
    "repeated_key": N_("the key {key} is given more than once in one object."),
    "bad_constant": N_("NaN or Infinity is not allowed in JSON."),
    "deep": N_("the JSON is nested deeper than {limit} levels."),
    "not_object": N_("the report is not a JSON object."),
    "not_report": N_("the JSON object has none of the fields of a vilna-hw-report report."),
    "unknown_field": N_("{path}: a field outside the allow-list."),
    "personal_field": N_("{path}: a field whose name looks personal ({kind_name})."),
    "lookalike_key": N_(
        "{path}: a field name that looks like {key} but is written with other characters."
    ),
    "hidden_key": N_("{path}: a field name with invisible or control characters."),
    "bad_type": N_("{path}: the value has a type that this field does not have."),
    "bad_value": N_("{path}: the value is not one that vilna-hw-report writes."),
    "bad_ids": N_("{path}: ids is not a vendor:device identifier of 4 + 4 hex digits."),
    "bad_kind": N_("{path}: an unknown device kind."),
    "long_string": N_("{path}: the text is longer than {limit} characters."),
    "too_many": N_("{path}: more than {limit} items."),
    "bad_number": N_("{path}: the number is not a memory size in GiB."),
    "big_number": N_("{path}: a number with more than {limit} digits."),
    "hidden_chars": N_("{path}: invisible, control or direction-changing characters."),
    "lookalike_chars": N_("{path}: letters that look like Latin letters or ASCII digits."),
    "serial": N_("{path}: looks like a serial number."),
    "mac": N_("{path}: looks like a MAC address."),
    "uuid": N_("{path}: looks like a UUID."),
    "host": N_("{path}: looks like a host name."),
    "user": N_("{path}: looks like a user name."),
    "ip": N_("{path}: looks like an IP address."),
    "ssid": N_("{path}: looks like an SSID (a Wi-Fi network name)."),
    "home": N_("{path}: a path in a home folder."),
    "ek": N_("{path}: looks like a TPM endorsement key identifier."),
    "email": N_("{path}: looks like an e-mail address."),
    "iban": N_("{path}: looks like an IBAN."),
    "blob": N_("{path}: a long hexadecimal or base64 string that hardware does not need."),
    "encoded": N_("{path}: encoded text hides something that looks like {kind_name}."),
    "clean": N_("The report is clean: only allowed fields, no identifiers found."),
    "found": N_("{errors} errors, {warnings} warnings."),
    "more": N_("{count} more findings are not listed."),
    "scrub_head": N_("Removed {count} items (paths and kinds only, no values):"),
    "scrub_item": N_("  {path}: {what}"),
    "scrub_none": N_("Nothing was removed."),
    "scrub_left": N_("After cleaning, {count} findings are left."),
    "warning_word": N_("warning"),
    "error_word": N_("error"),
}

KIND_NAMES = {
    "serial": N_("a serial number"),
    "mac": N_("a MAC address"),
    "uuid": N_("a UUID"),
    "host": N_("a host name"),
    "user": N_("a user name"),
    "ip": N_("an IP address"),
    "ssid": N_("an SSID"),
    "home": N_("a home folder"),
    "ek": N_("a TPM EK identifier"),
    "email": N_("an e-mail address"),
}


class ReportError(Exception):
    """The report cannot be read or parsed: exit code 2."""

    def __init__(self, reason: str, **params: Any) -> None:
        super().__init__(reason)
        self.key = reason
        self.params = params


@dataclass
class Finding:
    path: str
    code: str
    severity: str = ERROR
    params: dict[str, Any] = field(default_factory=dict)


class Findings:
    def __init__(self) -> None:
        self.items: list[Finding] = []
        self.dropped = 0

    def add(self, path: str, code: str, severity: str = ERROR, **params: Any) -> None:
        if len(self.items) >= MAX_FINDINGS:
            self.dropped += 1
            return
        self.items.append(Finding(path, code, severity, params))


# --- text helpers -----------------------------------------------------------------------

_BIDI = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
_ZERO_WIDTH = set("\u00ad\u034f\u180e\u200b\u200c\u200d\u2060\ufeff")


def is_hidden(ch: str) -> bool:
    cat = unicodedata.category(ch)
    return (cat in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp") and ch != "\t") or ch in _BIDI


def has_hidden(text: str) -> bool:
    return any(is_hidden(ch) or ch in _ZERO_WIDTH for ch in text)


def shown(text: object, limit: int = 160) -> str:
    """Untrusted text made safe for a terminal: control, invisible and bidi characters escaped."""
    out = []
    for ch in str(text):
        if is_hidden(ch) or ch in _ZERO_WIDTH:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    s = "".join(out)
    return s if len(s) <= limit else s[: limit - 1] + "\u2026"


# Letters that look like Latin letters, and digits of other scripts.
_CONFUSABLE = {
    # Cyrillic
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y",
    "\u0445": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u0501": "d", "\u04bb": "h",
    "\u051b": "q", "\u051d": "w", "\u0261": "g", "\u0410": "A", "\u0412": "B", "\u0415": "E",
    "\u041a": "K", "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P", "\u0421": "C",
    "\u0422": "T", "\u0425": "X", "\u0406": "I", "\u0408": "J", "\u0405": "S",
    # Greek
    "\u03b1": "a", "\u03bf": "o", "\u03c1": "p", "\u03bd": "v", "\u03b9": "i", "\u03ba": "k",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0396": "Z", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u039f": "O", "\u03a1": "P", "\u03a4": "T",
    "\u03a5": "Y", "\u03a7": "X",
    # Armenian and others seen in look-alike names
    "\u0585": "o", "\u0578": "n",
    "\u0131": "i", "\u0142": "l", "\u00f8": "o",
}  # fmt: skip
_OTHER_DIGITS = {}
for _zero in (0x0660, 0x06F0, 0x0966, 0x09E6, 0x0E50, 0xFF10):
    for _d in range(10):
        _OTHER_DIGITS[chr(_zero + _d)] = str(_d)


def fold(text: str) -> str:
    """NFKC, invisible characters removed, look-alike letters and digits made ASCII."""
    text = unicodedata.normalize("NFKC", text)
    out = []
    for ch in text:
        if unicodedata.category(ch) == "Cf" or ch in _ZERO_WIDTH:
            continue
        ch = _CONFUSABLE.get(ch, ch)
        out.append(_OTHER_DIGITS.get(ch, ch))
    return "".join(out)


def has_lookalike(text: str) -> bool:
    nfkc = unicodedata.normalize("NFKC", text)
    if any(ch in _OTHER_DIGITS for ch in nfkc):
        return True
    # A look-alike letter next to Latin letters or digits: mixed scripts inside a word.
    for m in re.finditer(r"\w+", nfkc):
        word = m.group(0)
        latin = any("a" <= c.lower() <= "z" or c.isdigit() for c in word)
        alien = any(c in _CONFUSABLE for c in word)
        if latin and alien:
            return True
        if alien and not latin and word.lower() in ("sn", "mac", "ip", "id"):
            return True
    return False


def key_fold(key: str) -> str:
    return re.sub(r"[\s_\-.]", "", fold(key)).lower()


# --- reading -----------------------------------------------------------------------------


def _open_regular(path: str) -> int:
    """Open a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise ReportError("missing") from None
    except PermissionError:
        raise ReportError("denied") from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise ReportError("not_regular") from None
        raise ReportError("cannot_read", why=type(e).__name__) from None
    except ValueError:  # a NUL byte in the path
        raise ReportError("cannot_read", why="ValueError") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ReportError("not_regular")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_bytes(path: str, limit: int = MAX_BYTES) -> bytes:
    if path == "-":
        try:
            data = sys.stdin.buffer.read(limit + 1)
        except (OSError, ValueError, AttributeError):
            raise ReportError("cannot_read", why="stdin") from None
    else:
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
                    raise ReportError("too_big", limit=limit)
                chunks.append(chunk)
            data = b"".join(chunks)
        except OSError as e:
            raise ReportError("cannot_read", why=type(e).__name__) from None
        finally:
            os.close(fd)
    if len(data) > limit:
        raise ReportError("too_big", limit=limit)
    return data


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


def _refuse(name: str) -> Any:
    raise _Const(name)


def _number(text: str) -> Any:
    if len(text) > 40:
        raise _Const("long number")
    return float(text) if any(c in text for c in ".eE") else int(text)


def depth_of(text: str) -> int:
    """Nesting depth of JSON text, counted outside strings, before parsing."""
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
        elif ch in "[{":
            depth += 1
            best = max(best, depth)
        elif ch in "]}":
            depth -= 1
    return best


def parse_report(data: bytes) -> dict[str, Any]:
    if data.startswith(b"\xef\xbb\xbf"):
        raise ReportError("bom")
    if b"\x00" in data:
        raise ReportError("nul")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise ReportError("bad_utf8") from None
    if depth_of(text) > MAX_DEPTH:
        raise ReportError("deep", limit=MAX_DEPTH)
    try:
        obj = json.loads(
            text,
            object_pairs_hook=_pairs,
            parse_constant=_refuse,
            parse_float=_number,
            parse_int=_number,
        )
    except _Dup as e:
        raise ReportError("repeated_key", key=shown(e.key, 60)) from None
    except _Const:
        raise ReportError("bad_constant") from None
    except (ValueError, RecursionError):
        raise ReportError("bad_json") from None
    if not isinstance(obj, dict):
        raise ReportError("not_object")
    if not any(k in obj for k in ("devices", "secure_boot", "tpm", "memory_gib", "cpu", "model")):
        raise ReportError("not_report")
    return obj


# --- identifier scan ---------------------------------------------------------------------

_H = r"[0-9a-f]"
MAC_RE = re.compile(
    r"(?<![0-9a-f])" + _H + r"{2}(?:[:\-]" + _H + r"{2}){5}(?![0-9a-z])"
    r"|(?<![0-9a-f])" + _H + r"{2}(?:\." + _H + r"{2}){5}(?![0-9a-z])"
    r"|(?<![0-9a-f])" + _H + r"{4}\." + _H + r"{4}\." + _H + r"{4}(?![0-9a-z])"
    r"|(?<![0-9a-f])" + _H + r"{2}(?: " + _H + r"{2}){5}(?![0-9a-z])",
    re.IGNORECASE,
)
MAC_LABEL = re.compile(
    r"\b(?:mac|hwaddr|ether|bssid)\b\W{0,3}((?:" + _H + r"{2}[\s:.\-]?){6})(?!" + _H + ")",
    re.IGNORECASE,
)
UUID_RE = re.compile(
    r"(?<![0-9a-f])"
    + _H
    + r"{8}-"
    + _H
    + r"{4}-"
    + _H
    + r"{4}-"
    + _H
    + r"{4}-"
    + _H
    + r"{12}(?![0-9a-z])",
    re.IGNORECASE,
)
UUID_LABEL = re.compile(
    r"\b(?:uuid|guid|partuuid)\b\W{0,3}((?:" + _H + r"[\s\-]*){32})(?!" + _H + ")", re.IGNORECASE
)
SERIAL_LABEL = re.compile(
    r"\b(?:serial(?:\s*(?:number|no|num))?|s\s*/\s*n|sn|ser\s*no|service\s*tag|asset\s*tag)"
    r"\b\s*[:#=.\-]?\s*[\[\(\{]?\s*([a-z0-9][a-z0-9\-/]{3,})",
    re.IGNORECASE,
)
SERIAL_WORD = re.compile(r"\b(?:serial|s/n)\b", re.IGNORECASE)
BRACKET = re.compile(r"[\(\[\{]([^\)\]\}]{1,80})[\)\]\}]")
HOST_LABEL = re.compile(
    r"\b(?:hostname|host\s*name|computer\s*name|machine\s*name|nodename|node\s*name)\b"
    r"\s*[:#=]?\s*(\S+)",
    re.IGNORECASE,
)
LOCAL_NAME = re.compile(
    r"\b[a-z0-9][a-z0-9\-]{0,62}\.(?:local|lan|home|localdomain|internal)\b", re.IGNORECASE
)
USER_LABEL = re.compile(
    r"\b(?:username|user\s*name|user|login|owner|logged\s*in\s*as)\b\s*[:#=]\s*(\S+)",
    re.IGNORECASE,
)
SSID_LABEL = re.compile(
    r"\b(?:ssid|essid|network\s*name|wifi\s*name|wi-fi\s*name)\b\s*[:#=]?\s*(\S+)",
    re.IGNORECASE,
)
HOME_RE = re.compile(
    r"(?:/var)?/home/[^/\s]+|/users/[^/\s]+|(?<![a-z])[a-z]:[\\/]+users[\\/]+[^\\/\s]+"
    r"|(?<!\w)~/|\$home\b|%userprofile%",
    re.IGNORECASE,
)
EK_LABEL = re.compile(
    r"\b(?:ek|ekpub|ekcert|ek\s*cert(?:ificate)?|endorsement(?:\s*key)?)\b\s*[:#=]?\s*(\S+)?",
    re.IGNORECASE,
)
EMAIL_RE = re.compile(
    r"(?<![a-z0-9._%+\-])[a-z0-9._%+\-]{1,64}@[a-z0-9\-]{1,63}(?:\.[a-z0-9\-]{1,63})*\.[a-z]{2,24}",
    re.IGNORECASE,
)
IBAN_RE = re.compile(
    r"(?<![a-z0-9])[a-z]{2}\d{2}(?:\s?[a-z0-9]{4}){2,7}(?:\s?[a-z0-9]{1,4})?(?![a-z0-9])",
    re.IGNORECASE,
)
IPV4_RE = re.compile(r"(?<![\w.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?!\w)(?!\.\d)")
IPV6_RE = re.compile(r"(?<![\w:.])[0-9a-f:.]{2,}(?:%\w+)?(?![\w:])", re.IGNORECASE)
HEX_BLOB = re.compile(r"(?<![0-9a-f])[0-9a-f]{16,}(?![0-9a-z])", re.IGNORECASE)
B64_BLOB = re.compile(
    r"(?<![a-z0-9+/=_\-])[a-z0-9+/_\-]{16,}={0,2}(?![a-z0-9+/=_\-])", re.IGNORECASE
)
PCT = re.compile(r"(?:%[0-9a-f]{2}){2,}", re.IGNORECASE)
UESC = re.compile(r"(?:\\u[0-9a-f]{4}){2,}", re.IGNORECASE)

IBAN_LENGTHS = {
    "AD": 24, "AE": 23, "AL": 28, "AT": 20, "AZ": 28, "BA": 20, "BE": 16, "BG": 22, "BH": 22,
    "BR": 29, "BY": 28, "CH": 21, "CR": 22, "CY": 28, "CZ": 24, "DE": 22, "DK": 18, "DO": 28,
    "EE": 20, "EG": 29, "ES": 24, "FI": 18, "FO": 18, "FR": 27, "GB": 22, "GE": 22, "GI": 23,
    "GL": 18, "GR": 27, "GT": 28, "HR": 21, "HU": 28, "IE": 22, "IL": 23, "IS": 26,
    "IT": 27, "JO": 30, "KW": 30, "KZ": 20, "LB": 28, "LI": 21, "LT": 20, "LU": 20,
    "LV": 21, "MC": 27, "MD": 24, "ME": 22, "MK": 19, "MT": 31, "MU": 30, "NL": 18,
    "NO": 15, "PK": 24, "PL": 28, "PS": 29, "PT": 25, "QA": 29, "RO": 24, "RS": 22, "SA": 24,
    "SE": 24, "SI": 19, "SK": 24, "SM": 27, "TN": 24, "TR": 26, "UA": 29, "VA": 22, "XK": 20,
}  # fmt: skip

# Words in brackets that are part of hardware names, not serial numbers.
BRACKET_OK = re.compile(
    r"^(?:r|tm|c|rev\.?\s*[\w.]+|[\w\-\s]*graphics[\w\s\-]*|mobile|desktop|integrated|"
    r"gen\s*\d+|\d+(?:st|nd|rd|th)\s*gen(?:eration)?|[\w\-]+\s+(?:family|series|generation)|"
    r"[^\)\]]*corp(?:oration)?|intel|amd|nvidia)$",
    re.IGNORECASE,
)


def _ipv6_like(text: str) -> bool:
    text = text.split("%")[0].rstrip(".")
    if text.count(":") < 2:
        return False
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return False
    return True


def _iban_like(text: str) -> bool:
    compact = text.replace(" ", "").upper()
    return IBAN_LENGTHS.get(compact[:2]) == len(compact) and compact[2:4].isdigit()


def _serial_in_brackets(inner: str) -> bool:
    inner = inner.strip()
    if not inner or BRACKET_OK.match(inner):
        return False
    if SERIAL_WORD.search(inner) or re.match(r"^(?:sn|s/n)\b", inner, re.IGNORECASE):
        return True
    tokens = inner.split()
    if len(tokens) != 1:
        # Several words without a label are a name ("Iris Xe").
        return False
    tok = tokens[0]
    if re.fullmatch(r"\d{6,}", tok):
        return True
    if (
        re.fullmatch(r"[a-z0-9\-/]{6,}", tok, re.IGNORECASE)
        and re.search(r"\d", tok)
        and re.search(r"[a-z]", tok, re.IGNORECASE)
    ):
        return not re.fullmatch(r"(?:i[3579]|ryzen\s*\d)[\w\-]*", tok, re.IGNORECASE)
    return False


def scan_plain(text: str) -> list[str]:
    """Kinds of identifiers found in already folded text."""
    kinds: list[str] = []

    def hit(kind: str) -> None:
        if kind not in kinds:
            kinds.append(kind)

    if MAC_RE.search(text) or MAC_LABEL.search(text):
        hit("mac")
    if UUID_RE.search(text) or UUID_LABEL.search(text):
        hit("uuid")
    if HOME_RE.search(text):
        hit("home")
    if EMAIL_RE.search(text):
        hit("email")
    for m in IPV4_RE.finditer(text):
        if max(int(g) for g in m.groups()) <= 255:
            hit("ip")
            break
    if ":" in text and any(_ipv6_like(m.group(0)) for m in IPV6_RE.finditer(text)):
        hit("ip")
    for m in IBAN_RE.finditer(text):
        if _iban_like(m.group(0)):
            hit("iban")
            break
    if SSID_LABEL.search(text):
        hit("ssid")
    if HOST_LABEL.search(text) or LOCAL_NAME.search(text):
        hit("host")
    if USER_LABEL.search(text):
        hit("user")
    m = EK_LABEL.search(text)
    if m and (m.group(1) or re.search(r"\b(?:ekpub|ekcert|endorsement)\b", text, re.IGNORECASE)):
        hit("ek")
    labelled = SERIAL_LABEL.search(text)
    labelled_serial = bool(labelled) and bool(re.search(r"\d", labelled.group(1)))
    if labelled_serial or any(_serial_in_brackets(b.group(1)) for b in BRACKET.finditer(text)):
        hit("serial")
    if not kinds:
        compact = text.replace(" ", "")
        if any(
            re.search(r"\d", h.group(0)) or len(h.group(0)) >= 24
            for h in HEX_BLOB.finditer(compact)
        ):
            hit("blob")
        else:
            for b in B64_BLOB.finditer(text):
                tok = b.group(0)
                if re.search(r"\d", tok) and re.search(r"[a-z]", tok) and re.search(r"[A-Z]", tok):
                    hit("blob")
                    break
                if re.search(r"[+/=]", tok) and re.search(r"\d", tok):
                    hit("blob")
                    break
    return kinds


def _b64_decode(tok: str) -> bytes | None:
    t = tok.rstrip("=").replace("-", "+").replace("_", "/")
    if len(t) % 4 == 1:
        return None
    try:
        return base64.b64decode(t + "=" * (-len(t) % 4), validate=True)
    except (binascii.Error, ValueError):
        return None


def _as_text(raw: bytes) -> str | None:
    for enc in ("utf-8", "utf-16-le"):
        try:
            s = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if s and sum(ch.isprintable() or ch.isspace() for ch in s) >= 0.9 * len(s):
            return s
    return None


def decoded_layers(text: str) -> list[str]:
    """Texts hidden by percent-encoding, \\u escapes, base64 or hexadecimal."""
    out: list[str] = []
    if PCT.search(text):
        s = unquote_to_bytes(text).decode("utf-8", errors="replace")
        if s != text:
            out.append(s)
    for m in UESC.finditer(text):
        with contextlib.suppress(UnicodeDecodeError):
            out.append(m.group(0).encode("ascii").decode("unicode_escape"))
    for b in B64_BLOB.finditer(text):
        tok = b.group(0)
        # Base64 groups 3 bytes into 4 characters: an identifier inside a longer text
        # may start 1 or 2 characters later, so those offsets are tried as well.
        for skip in range(3):
            if len(out) >= MAX_DECODED:
                break
            raw = _b64_decode(tok[skip:]) if len(tok) - skip >= 8 else None
            s = _as_text(raw) if raw else None
            if s and len(s) >= 4:
                out.append(s)
    compact = re.sub(r"\s", "", text)
    for h in re.finditer(r"(?<![0-9a-f])(?:[0-9a-f]{2}){6,}(?![0-9a-z])", compact, re.IGNORECASE):
        if len(out) >= MAX_DECODED:
            break
        try:
            raw = bytes.fromhex(h.group(0))
        except ValueError:
            continue
        s = _as_text(raw)
        if s and sum(c.isalnum() for c in s) >= 0.7 * len(s):
            out.append(s)
    return out


def scan_text(text: str) -> list[tuple[str, bool]]:
    """(kind, encoded) for identifiers in a string, plain or hidden."""
    # Pieces of MAX_SCAN with an overlap, so an identifier on a border is still whole.
    if len(text) > MAX_SCAN:
        found: list[tuple[str, bool]] = []
        step = MAX_SCAN - 400
        for i in range(0, len(text), step):
            for item in scan_text(text[i : i + MAX_SCAN]):
                if item not in found:
                    found.append(item)
            if i + MAX_SCAN >= len(text):
                break
        return found
    folded = fold(text)
    found = [(k, False) for k in scan_plain(folded)]
    seen = {k for k, _ in found}
    todo = [(s, 0) for s in decoded_layers(folded)]
    while todo:
        layer, level = todo.pop(0)
        lf = fold(layer)
        for k in scan_plain(lf):
            if k not in seen and k != "blob":
                seen.add(k)
                found.append((k, True))
        if level < 1:
            todo += [(s, level + 1) for s in decoded_layers(lf)]
    return found


# --- field names ---------------------------------------------------------------------------

PERSONAL_KEY = (
    ("serial", "serial"), ("mac", "mac"), ("hwaddr", "mac"), ("bssid", "mac"),
    ("uuid", "uuid"), ("guid", "uuid"), ("partuuid", "uuid"),
    ("hostname", "host"), ("host", "host"), ("nodename", "host"), ("computername", "host"),
    ("username", "user"), ("user", "user"), ("login", "user"), ("owner", "user"),
    ("ipaddr", "ip"), ("ipv4", "ip"), ("ipv6", "ip"), ("ip", "ip"),
    ("ssid", "ssid"), ("essid", "ssid"),
    ("home", "home"), ("homedir", "home"),
    ("ek", "ek"), ("ekpub", "ek"), ("ekcert", "ek"), ("endorsement", "ek"),
    ("email", "email"),
)  # fmt: skip


def personal_key_kind(key: str) -> str | None:
    f = key_fold(key)
    for needle, kind in PERSONAL_KEY:
        if needle == f or (len(needle) > 2 and needle in f):
            return kind
    return None


def lookalike_of(key: str, allowed: Sequence[str]) -> str | None:
    f = key_fold(key)
    for a in allowed:
        if f == key_fold(a) and key != a:
            return a
    return None


KNOWN_KEYS = frozenset(TOP_FIELDS + DEVICE_FIELDS)


def join(path: str, key: object) -> str:
    """A path step. A key outside the allow-list is shown only if it is a plain short word
    without an identifier in it; any other key could itself be a serial or a MAC, so it is
    replaced by <key>."""
    k = shown(key, 60)
    if str(key) not in KNOWN_KEYS and (
        not re.fullmatch(r"[A-Za-z_\-]{1,32}", str(key)) or scan_text(str(key))
    ):
        k = "<key>"
    elif not re.fullmatch(r"[A-Za-z0-9_\-]{1,60}", k):
        k = json.dumps(k, ensure_ascii=True)
    return f"{path}.{k}" if path else k


# --- the check -------------------------------------------------------------------------------


@dataclass
class Result:
    findings: Findings = field(default_factory=Findings)
    clean: Any = None  # the scrubbed copy

    @property
    def errors(self) -> int:
        return sum(1 for f in self.findings.items if f.severity == ERROR)

    @property
    def warnings(self) -> int:
        return sum(1 for f in self.findings.items if f.severity != ERROR)


def _check_string(value: str, path: str, res: Result) -> str:
    bad = False
    f = res.findings
    if len(value) > MAX_STRING:
        f.add(path, "long_string", limit=MAX_STRING)
        bad = True
    if has_hidden(value):
        f.add(path, "hidden_chars")
        bad = True
    if has_lookalike(value):
        f.add(path, "lookalike_chars", WARNING)
    for kind, encoded in scan_text(value):
        if encoded:
            f.add(path, "encoded", kind_name=KIND_NAMES.get(kind, kind))
        else:
            f.add(path, kind)
        bad = True
    return REMOVED if bad else value


def _unknown(key: str, kpath: str, allowed: Sequence[str], res: Result) -> None:
    f = res.findings
    if has_hidden(key):
        f.add(kpath, "hidden_key")
    twin = lookalike_of(key, allowed)
    if twin:
        f.add(kpath, "lookalike_key", key=twin)
        return
    kind = personal_key_kind(key)
    if kind:
        f.add(kpath, "personal_field", kind_name=KIND_NAMES[kind])
        return
    f.add(kpath, "unknown_field")
    # A key may itself carry an identifier: report the kind, never the key as a value.
    for k, _enc in scan_text(key):
        f.add(kpath, k)


def _walk_unknown(value: Any, path: str, res: Result, depth: int = 0) -> None:
    """Identifiers inside a field that is dropped anyway, so the report shows them too."""
    if depth > MAX_DEPTH:
        return
    if isinstance(value, str):
        for k, enc in scan_text(value):
            if enc:
                res.findings.add(path, "encoded", kind_name=KIND_NAMES.get(k, k))
            else:
                res.findings.add(path, k)
    elif isinstance(value, dict):
        for k, v in value.items():
            kp = join(path, k)
            kind = personal_key_kind(k)
            if kind:
                res.findings.add(kp, "personal_field", kind_name=KIND_NAMES[kind])
            _walk_unknown(v, kp, res, depth + 1)
    elif isinstance(value, list):
        for i, v in enumerate(value[:MAX_ITEMS]):
            _walk_unknown(v, f"{path}[{i}]", res, depth + 1)
    elif (
        isinstance(value, int)
        and not isinstance(value, bool)
        and len(str(abs(value))) > MAX_NUMBER_DIGITS
    ):
        res.findings.add(path, "big_number", limit=MAX_NUMBER_DIGITS)


def _check_device_list(items: list[Any], path: str, res: Result) -> list[Any]:
    f = res.findings
    if len(items) > MAX_ITEMS:
        f.add(path, "too_many", limit=MAX_ITEMS)
    out = []
    for i, dev in enumerate(items[:MAX_ITEMS]):
        where = f"{path}[{i}]"
        if not isinstance(dev, dict):
            f.add(where, "bad_type")
            if isinstance(dev, str):
                _check_string(dev, where, res)
            continue
        kept: dict[str, Any] = {}
        for key, value in dev.items():
            kpath = join(where, key)
            if key not in DEVICE_FIELDS:
                _unknown(key, kpath, DEVICE_FIELDS, res)
                _walk_unknown(value, kpath, res)
                continue
            if not isinstance(value, str):
                f.add(kpath, "bad_type")
                continue
            new = _check_string(value, kpath, res)
            # ":" is what vilna-hw-report writes when the bus has no vendor/device ids.
            if (
                key == "ids"
                and value not in ("", ":")
                and not re.fullmatch(r"[0-9a-f]{4}:[0-9a-f]{4}", value)
            ):
                f.add(kpath, "bad_ids")
                new = ""  # an empty ids is what vilna-hw-report writes when it has none
            if key == "kind" and value and value not in DEVICE_KINDS:
                f.add(kpath, "bad_kind", WARNING)
            kept[key] = new
        out.append(kept)
    return out


SECURE_BOOT = ("on", "off", "unknown", "not available")


def check_report(obj: Mapping[str, Any]) -> Result:
    res = Result()
    f = res.findings
    clean: dict[str, Any] = {}
    for key, value in obj.items():
        kpath = join("", key)
        if key not in TOP_FIELDS:
            _unknown(key, kpath, TOP_FIELDS, res)
            _walk_unknown(value, kpath, res)
            continue
        if key in TOP_STRINGS:
            if not isinstance(value, str):
                f.add(kpath, "bad_type")
                continue
            new = _check_string(value, kpath, res)
            if key == "version" and not re.fullmatch(r"\d{1,3}\.\d{1,3}(?:\.\d{1,3})?", value):
                f.add(kpath, "bad_value")
                new = REMOVED
            if key == "secure_boot" and value not in SECURE_BOOT and new != REMOVED:
                # vilna-hw-report translates these words; a translation is a warning only.
                f.add(kpath, "bad_value", WARNING)
            clean[key] = new
        elif key == "memory_gib":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                f.add(kpath, "bad_type")
                continue
            digits = len(str(value).replace(".", "").replace("-", "").lstrip("0"))
            if digits > MAX_NUMBER_DIGITS:
                f.add(kpath, "big_number", limit=MAX_NUMBER_DIGITS)
                clean[key] = 0
                continue
            if not math.isfinite(value) or not 0 <= value < 100000:
                f.add(kpath, "bad_number")
                clean[key] = 0
                continue
            clean[key] = value
        else:
            if not isinstance(value, list):
                f.add(kpath, "bad_type")
                continue
            clean[key] = _check_device_list(value, kpath, res)
    res.clean = clean
    return res


def scrub(obj: Mapping[str, Any]) -> tuple[dict[str, Any], Result]:
    """The cleaned copy and the findings that describe what was removed."""
    res = check_report(obj)
    return res.clean, res


# --- output ------------------------------------------------------------------------------------


def describe(fd: Finding, t: Translator) -> str:
    params = dict(fd.params)
    params["path"] = shown(fd.path, 200)
    if params.get("kind_name") in KIND_NAMES.values():
        params["kind_name"] = t(params["kind_name"])
    try:
        return t(M.get(fd.code, fd.code)).format(**params)
    except (KeyError, IndexError, ValueError):
        return fd.code


def finding_line(name: str, fd: Finding, t: Translator) -> str:
    word = t(M["warning_word"] if fd.severity == WARNING else M["error_word"])
    return f"{shown(name, 300)}: {word}: [{fd.code}] {describe(fd, t)}"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog)}: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="check_hw_report_privacy.py",
        description=ENGLISH("Check that a JSON hardware report carries no identifying data."),
    )
    p.add_argument(
        "report", help=ENGLISH("a JSON report of vilna-hw-report --json, or - for standard input")
    )
    p.add_argument(
        "--scrub", action="store_true", help=ENGLISH("write a cleaned copy to standard output")
    )
    p.add_argument("--json", action="store_true", help=ENGLISH("write the findings as JSON"))
    p.add_argument("--strict", action="store_true", help=ENGLISH("warnings also give exit code 1"))
    p.add_argument("--lang", default=None, help=ENGLISH("language of the messages"))
    p.add_argument("--localedir", default=None, help=argparse.SUPPRESS)
    return p


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def removed_items(obj: Mapping[str, Any], clean: Mapping[str, Any]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    def walk(before: Any, after: Any, path: str) -> None:
        if isinstance(before, dict):
            after_d = after if isinstance(after, dict) else {}
            for k, v in before.items():
                kp = join(path, k)
                if k not in after_d:
                    out.append((kp, "field dropped"))
                else:
                    walk(v, after_d[k], kp)
        elif isinstance(before, list):
            after_l = after if isinstance(after, list) else []
            if len(after_l) < len(before):
                out.append((path, f"{len(before) - len(after_l)} items dropped"))
            for i, (b, a) in enumerate(zip(before, after_l, strict=False)):
                walk(b, a, f"{path}[{i}]")
        elif before != after:
            out.append((path, "value removed" if after == "" else "value replaced"))

    walk(obj, clean, "")
    return out


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    try:
        args = build_parser().parse_args(sys.argv[1:] if argv is None else list(argv))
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
    try:
        obj = parse_report(read_bytes(args.report))
    except ReportError as e:
        try:
            msg = t(M.get(e.key, e.key)).format(**e.params)
        except (KeyError, IndexError, ValueError):
            msg = e.key
        print(f"{shown(args.report, 300)}: {msg}", file=sys.stderr)
        return 2
    res = check_report(obj)
    items = res.findings.items
    code = 1 if res.errors or (args.strict and res.warnings) else 0
    rows = [
        {
            "path": shown(fd.path, 200),
            "code": fd.code,
            "severity": fd.severity,
            "message": describe(fd, t),
        }
        for fd in items
    ]
    if args.scrub:
        removed = removed_items(obj, res.clean)
        left = check_report(res.clean)
        left_errors = left.errors
        out_code = 1 if left_errors else code
        if args.json:
            print(
                json.dumps(
                    {
                        "report": res.clean,
                        "removed": [{"path": shown(p, 200), "what": w} for p, w in removed],
                        "findings": rows,
                        "left": len(left.findings.items),
                        "exit": out_code,
                    },
                    ensure_ascii=True,
                    sort_keys=True,
                    indent=1,
                )
            )
            return out_code
        sys.stdout.write(json.dumps(res.clean, ensure_ascii=True, indent=2, sort_keys=True) + "\n")
        if removed:
            print(t(M["scrub_head"]).format(count=len(removed)), file=sys.stderr)
            for p, w in removed:
                print(t(M["scrub_item"]).format(path=shown(p, 200), what=w), file=sys.stderr)
        else:
            print(t(M["scrub_none"]), file=sys.stderr)
        if left.findings.items:
            print(t(M["scrub_left"]).format(count=len(left.findings.items)), file=sys.stderr)
        return out_code
    if args.json:
        print(
            json.dumps(
                {
                    "findings": rows,
                    "errors": res.errors,
                    "warnings": res.warnings,
                    "more": res.findings.dropped,
                    "exit": code,
                },
                ensure_ascii=True,
                sort_keys=True,
            )
        )
        return code
    for fd in items:
        print(finding_line(args.report, fd, t), file=sys.stderr)
    if res.findings.dropped:
        print(t(M["more"]).format(count=res.findings.dropped), file=sys.stderr)
    if not items:
        print(t(M["clean"]))
    else:
        print(t(M["found"]).format(errors=res.errors, warnings=res.warnings))
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
