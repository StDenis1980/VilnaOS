#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check whether the UEFI Secure Boot databases hold the Microsoft 2023 certificates.

Microsoft's Secure Boot certificates from 2011 expire in 2026:

- Microsoft Corporation KEK CA 2011 (KEK),
- Microsoft Windows Production PCA 2011 (db),
- Microsoft Corporation UEFI CA 2011 (db).

Their replacements are Microsoft Corporation KEK 2K CA 2023 (KEK), Windows UEFI CA 2023,
Microsoft UEFI CA 2023 and Microsoft Option ROM UEFI CA 2023 (db). This tool reads
recorded data and says which of them are present, and explains the result in Ukrainian,
English or Spanish.

Relation to tools/secureboot_report.py: that tool reports the Secure Boot state, SetupMode,
shim, the MOK keys, the SBAT level and TPM/PCR7. It does not look at the certificates in
KEK and db and knows nothing about the 2011 -> 2023 change. This tool only looks at the
certificates in KEK and db (and dbx for revoked 2011 certificates) and at the Secure Boot
state as context. It does not report MOKs, SBAT or TPM.

Inputs (at least one list of KEK or db; files only, nothing is run):
  --mokutil-db FILE      what "mokutil --db" printed
  --mokutil-kek FILE     what "mokutil --kek" printed
  --mokutil-dbx FILE     what "mokutil --dbx" printed (optional)
  --mokutil-sb-state FILE  what "mokutil --sb-state" printed (optional)
  --mokutil-dir DIR      a folder with files named db, kek, dbx, sb-state (optionally
                         prefixed with "mokutil-" or "mokutil_", any extension)
  --efivars-dir DIR      a copy of /sys/firmware/efi/efivars (db-d719b2cb-...,
                         KEK-8be4df61-..., dbx-d719b2cb-..., SecureBoot-..., SetupMode-...)
  --efivars-db FILE      one efivarfs file of db (4 attribute bytes + EFI_SIGNATURE_LIST)
  --efivars-kek FILE     one efivarfs file of KEK
  --efivars-dbx FILE     one efivarfs file of dbx (optional)

The tool never runs mokutil or fwupdmgr, never reads or writes the live efivars, needs no
root and uses no network. Input files are untrusted: only regular files are read (no
symbolic links, no FIFOs, no devices), with size, count and nesting limits.

Switched off by default: it runs only with VILNA_SECUREBOOT_CERTS=1 or --enable.
Exit codes: 0 the 2023 certificates are in place (KEK 2023 and Windows UEFI CA 2023 and
Microsoft UEFI CA 2023 in db); 1 not ready or needs attention; 2 switched off, wrong call,
or the input cannot be read or parsed.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import datetime as dt
import errno
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

sys.dont_write_bytecode = True

ENABLE_ENV = "VILNA_SECUREBOOT_CERTS"
VERSION = 1

MAX_TEXT_FILE = 4 * 1024 * 1024  # one recorded mokutil output
MAX_VAR_FILE = 4 * 1024 * 1024  # one efivarfs file (db is usually well below 100 KiB)
MAX_TOTAL = 16 * 1024 * 1024  # all inputs together
MAX_LINE = 8192  # characters in one line of text
MAX_LINES = 200_000  # lines in one text input
MAX_DIR_ENTRIES = 4096  # entries looked at in one folder
MAX_LISTS = 1024  # EFI_SIGNATURE_LIST structures in one variable
MAX_SIGS = 4096  # signatures in one variable
MAX_CERT = 64 * 1024  # bytes of one DER certificate
MAX_DER_DEPTH = 24  # nesting of ASN.1 in a certificate
MAX_DER_ITEMS = 8192  # ASN.1 elements in one certificate
MAX_NAME = 200  # characters of a CN kept

LANGUAGES = ("uk", "en", "es")

GLOBAL_GUID = "8be4df61-93ca-11d2-aa0d-00e098032b8c"
IMAGE_GUID = "d719b2cb-3d3a-4596-a3bc-dad00e67656f"

# EFI_CERT_X509_GUID a159c0a5-94e4-4aa7-87b5-ab155c2bf072, as stored (little endian first)
X509_SIG_GUID = bytes.fromhex("a5c059a194e44aa787b5ab155c2bf072")
# EFI_CERT_SHA256_GUID c1c41626-504c-4092-aca9-41f936934328
SHA256_SIG_GUID = bytes.fromhex("2616c4c14c509240aca941f936934328")

# Certificate ids. "db" certificates and "kek" certificates are looked for in their own list.
CERTS: dict[str, dict[str, str]] = {
    "kek_2023": {"cn": "Microsoft Corporation KEK 2K CA 2023", "list": "kek", "era": "2023"},
    "kek_2011": {"cn": "Microsoft Corporation KEK CA 2011", "list": "kek", "era": "2011"},
    "windows_2023": {"cn": "Windows UEFI CA 2023", "list": "db", "era": "2023"},
    "uefi_2023": {"cn": "Microsoft UEFI CA 2023", "list": "db", "era": "2023"},
    "option_rom_2023": {"cn": "Microsoft Option ROM UEFI CA 2023", "list": "db", "era": "2023"},
    "windows_2011": {"cn": "Microsoft Windows Production PCA 2011", "list": "db", "era": "2011"},
    "uefi_2011": {"cn": "Microsoft Corporation UEFI CA 2011", "list": "db", "era": "2011"},
}
REQUIRED = ("kek_2023", "windows_2023", "uefi_2023")


class InputError(Exception):
    """The input cannot be read or parsed; the tool exits 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


# --- safe reading ------------------------------------------------------------------------


def read_regular(path: str, limit: int) -> bytes:
    """Read a regular file without following a link or blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except PermissionError:
        raise InputError("denied", path=path) from None
    except OSError as e:
        if e.errno in (errno.ELOOP, getattr(errno, "EMLINK", -1)):
            raise InputError("not_regular", path=path) from None
        if e.errno == errno.ENAMETOOLONG:
            raise InputError("missing", path=path) from None
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular", path=path)
        if st.st_size > limit:
            raise InputError("too_big", path=path, limit=limit)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", path=path, limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)


def list_dir(path: str) -> list[str]:
    """Names in a real folder (not a symbolic link), bounded."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        raise InputError("missing", path=path) from None
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    if not stat.S_ISDIR(st.st_mode):
        raise InputError("not_dir", path=path)
    names: list[str] = []
    try:
        with os.scandir(path) as it:
            for entry in it:
                names.append(entry.name)
                if len(names) > MAX_DIR_ENTRIES:
                    raise InputError("dir_many", path=path, limit=MAX_DIR_ENTRIES)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    return sorted(names)


def shown(value: Any, limit: int = 160) -> str:
    """Text safe to print: no control, invisible or bidirectional characters."""
    text = str(value)
    out = []
    for ch in text[:limit]:
        cat = unicodedata.category(ch)
        if cat[0] == "C" or cat in ("Zl", "Zp"):
            out.append(f"\\u{{{ord(ch):04x}}}")
        else:
            out.append(ch)
    if len(text) > limit:
        out.append("...")
    return "".join(out)


# --- DER / X.509 -------------------------------------------------------------------------


class DerError(ValueError):
    pass


def _tlv(buf: bytes, pos: int, limit: int, depth: int) -> tuple[int, int, int, int]:
    """Return (tag, start of value, end of value, end of element); DER rules only."""
    if depth > MAX_DER_DEPTH:
        raise DerError("deep")
    if pos + 2 > limit:
        raise DerError("short")
    tag = buf[pos]
    if tag & 0x1F == 0x1F:
        raise DerError("high tag")
    n = buf[pos + 1]
    p = pos + 2
    if n & 0x80:
        k = n & 0x7F
        if k == 0 or k > 4 or p + k > limit:
            raise DerError("length")
        if buf[p] == 0:
            raise DerError("non-minimal length")
        n = int.from_bytes(buf[p : p + k], "big")
        if n < 0x80:
            raise DerError("non-minimal length")
        p += k
    end = p + n
    if end > limit:
        raise DerError("cut")
    return tag, p, end, end


def _children(buf: bytes, start: int, end: int, depth: int) -> list[tuple[int, int, int]]:
    out: list[tuple[int, int, int]] = []
    pos = start
    while pos < end:
        tag, vs, ve, nxt = _tlv(buf, pos, end, depth)
        out.append((tag, vs, ve))
        pos = nxt
        if len(out) > MAX_DER_ITEMS:
            raise DerError("many")
    return out


def cert_length(der: bytes) -> int:
    """Length of the first DER element (a certificate inside a signature)."""
    _, _, _, end = _tlv(der, 0, len(der), 0)
    return end


OID_CN = bytes.fromhex("0603550403")


def _decode_string(tag: int, raw: bytes) -> str:
    if tag == 0x1E:
        if len(raw) % 2:
            raise DerError("bmp")
        return raw.decode("utf-16-be", "replace")
    if tag == 0x1C:
        if len(raw) % 4:
            raise DerError("universal")
        return raw.decode("utf-32-be", "replace")
    if tag in (0x13, 0x16, 0x14, 0x12):
        return raw.decode("latin-1", "replace")
    return raw.decode("utf-8", "replace")


def _name_cn(der: bytes, start: int, end: int) -> str | None:
    cn = None
    for tag_rdn, s, e in _children(der, start, end, 4):
        if tag_rdn != 0x31:
            raise DerError("rdn")
        for tag_atv, s2, e2 in _children(der, s, e, 5):
            if tag_atv != 0x30:
                raise DerError("atv")
            parts = _children(der, s2, e2, 6)
            if len(parts) != 2 or parts[0][0] != 0x06:
                raise DerError("atv parts")
            if der[s2 : parts[0][2]] == OID_CN:
                cn = _decode_string(parts[1][0], der[parts[1][1] : parts[1][2]])
    return cn


def _time(tag: int, raw: bytes) -> dt.date | None:
    text = raw.decode("ascii", "replace")
    try:
        if tag == 0x17 and re.fullmatch(r"\d{10}(\d{2})?Z", text):
            yy = int(text[:2])
            year = 2000 + yy if yy < 50 else 1900 + yy
            return dt.date(year, int(text[2:4]), int(text[4:6]))
        if tag == 0x18 and re.fullmatch(r"\d{12}(\d{2})?(\.\d+)?Z", text):
            return dt.date(int(text[:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None
    return None


@dataclass
class Cert:
    cn: str | None
    issuer_cn: str | None
    not_before: dt.date | None
    not_after: dt.date | None
    sha256: str
    size: int


def clean_name(cn: str | None) -> str | None:
    if cn is None:
        return None
    cn = "".join(
        ch
        for ch in cn
        if ch.isprintable() and unicodedata.category(ch)[0] != "C" and ch not in "\u2028\u2029"
    )
    cn = " ".join(cn.split())
    return cn[:MAX_NAME] or None


def parse_cert(der: bytes) -> Cert:
    """Subject CN, issuer CN, validity and SHA-256 of a DER X.509 certificate."""
    if len(der) > MAX_CERT:
        raise DerError("big certificate")
    tag, vs, ve, end = _tlv(der, 0, len(der), 0)
    if tag != 0x30 or end != len(der):
        raise DerError("not a certificate")
    top = _children(der, vs, ve, 1)
    if len(top) != 3 or top[0][0] != 0x30:
        raise DerError("structure")
    tbs = _children(der, top[0][1], top[0][2], 2)
    i = 0
    if tbs and tbs[0][0] == 0xA0:
        i = 1
    # serial, signature, issuer, validity, subject
    if len(tbs) < i + 6:
        raise DerError("short tbs")
    if tbs[i][0] != 0x02 or tbs[i + 2][0] != 0x30 or tbs[i + 3][0] != 0x30:
        raise DerError("tbs fields")
    if tbs[i + 4][0] != 0x30 or tbs[i + 5][0] != 0x30:
        raise DerError("tbs fields")
    issuer = _name_cn(der, tbs[i + 2][1], tbs[i + 2][2])
    subject = _name_cn(der, tbs[i + 4][1], tbs[i + 4][2])
    val = _children(der, tbs[i + 3][1], tbs[i + 3][2], 3)
    if len(val) != 2:
        raise DerError("validity")
    nb = _time(val[0][0], der[val[0][1] : val[0][2]])
    na = _time(val[1][0], der[val[1][1] : val[1][2]])
    return Cert(
        clean_name(subject),
        clean_name(issuer),
        nb,
        na,
        hashlib.sha256(der).hexdigest(),
        len(der),
    )


# --- EFI_SIGNATURE_LIST ------------------------------------------------------------------


@dataclass
class SigList:
    certs: list[Cert] = field(default_factory=list)
    hashes: list[str] = field(default_factory=list)  # SHA-256 revocation entries
    other: int = 0  # signatures of other types


def parse_siglists(value: bytes, source: str) -> SigList:
    out = SigList()
    pos = 0
    lists = 0
    sigs = 0
    if not value:
        return out
    while pos < len(value):
        lists += 1
        if lists > MAX_LISTS:
            raise InputError("too_many", path=source, limit=MAX_LISTS)
        if pos + 28 > len(value):
            raise InputError("esl_cut", path=source)
        guid = value[pos : pos + 16]
        size = int.from_bytes(value[pos + 16 : pos + 20], "little")
        hdr = int.from_bytes(value[pos + 20 : pos + 24], "little")
        sig = int.from_bytes(value[pos + 24 : pos + 28], "little")
        if size < 28 or sig < 16 or pos + size > len(value) or 28 + hdr > size:
            raise InputError("esl_bad", path=source)
        if (size - 28 - hdr) % sig:
            raise InputError("esl_bad", path=source)
        p = pos + 28 + hdr
        while p + sig <= pos + size:
            sigs += 1
            if sigs > MAX_SIGS:
                raise InputError("too_many", path=source, limit=MAX_SIGS)
            data = value[p + 16 : p + sig]
            if guid == X509_SIG_GUID:
                try:
                    body = data[: cert_length(data)]
                    out.certs.append(parse_cert(body))
                except DerError:
                    raise InputError("bad_der", path=source) from None
            elif guid == SHA256_SIG_GUID and len(data) == 32:
                out.hashes.append(data.hex())
            else:
                out.other += 1
            p += sig
        pos += size
    return out


def parse_efivar(data: bytes, source: str) -> tuple[int, bytes]:
    """Split an efivarfs file into attributes and value."""
    if len(data) < 4:
        raise InputError("short_var", path=source)
    return int.from_bytes(data[:4], "little"), data[4:]


def parse_flag_var(data: bytes, source: str) -> bool:
    _, value = parse_efivar(data, source)
    if len(value) != 1 or value[0] not in (0, 1):
        raise InputError("bad_flag", path=source)
    return value[0] == 1


# --- mokutil text ------------------------------------------------------------------------


@dataclass
class TextList:
    certs: list[Cert] = field(default_factory=list)
    names: list[tuple[str | None, str | None, dt.date | None]] = field(
        default_factory=list
    )  # (subject, issuer, not after)
    hashes: list[str] = field(default_factory=list)
    unsupported: bool = False
    denied: bool = False


UNSUPPORTED = re.compile(
    r"efi variables are not supported|doesn't support secure boot|does not support secure boot"
    r"|not supported on this system|system is not booted in uefi|not a uefi",
    re.IGNORECASE,
)
DENIED = re.compile(r"permission denied|operation not permitted|must be root", re.IGNORECASE)
FAILED = re.compile(r"^(failed|error|cannot|could not|unable)\b", re.IGNORECASE)
SUBJECT = re.compile(r"^\s*Subject:\s*(.*)$")
ISSUER = re.compile(r"^\s*Issuer:\s*(.*)$")
CN_PART = re.compile(r"(?:^|,|/)\s*CN\s*=\s*((?:[^,/\\]|\\.)*)", re.IGNORECASE)
SHA256_LINE = re.compile(r"^\s*SHA256\s*:\s*([0-9a-fA-F]{64})\s*$", re.IGNORECASE)
VALIDITY = re.compile(r"^\s*Not (Before|After)\s*:\s*(.+?)\s*$")
PEM_BEGIN = "-----BEGIN CERTIFICATE-----"
PEM_END = "-----END CERTIFICATE-----"
MONTHS = {
    m: i
    for i, m in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}


def _cn_of(text: str) -> str | None:
    found = CN_PART.findall(text)
    if found:
        return clean_name(found[-1].replace("\\", ""))
    text = text.strip()
    return clean_name(text) if text and "=" not in text else None


def _openssl_date(text: str) -> dt.date | None:
    m = re.match(r"^([A-Za-z]{3})\s+(\d{1,2})\s+[\d:]+\s+(\d{4})", text)
    if not m or m.group(1).lower() not in MONTHS:
        return None
    try:
        return dt.date(int(m.group(3)), MONTHS[m.group(1).lower()], int(m.group(2)))
    except ValueError:
        return None


def decode_text(data: bytes, source: str) -> list[str]:
    if b"\x00" in data:
        raise InputError("binary_text", path=source)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=source) from None
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if len(lines) > MAX_LINES:
        raise InputError("too_many", path=source, limit=MAX_LINES)
    for line in lines:
        if len(line) > MAX_LINE:
            raise InputError("line_long", path=source, limit=MAX_LINE)
    return lines


def parse_mokutil(data: bytes, source: str) -> TextList:
    out = TextList()
    lines = decode_text(data, source)
    subject: str | None = None
    issuer: str | None = None
    nb: dt.date | None = None
    na: dt.date | None = None
    in_subject = False
    in_issuer = False
    pem: list[str] | None = None
    pem_entries = 0
    text_entries = 0

    def flush() -> None:
        nonlocal subject, issuer, nb, na, text_entries
        if subject is not None or issuer is not None:
            out.names.append((subject, issuer, na))
            text_entries += 1
        subject = issuer = None

    for raw in lines:
        s = raw.strip()
        if pem is not None:
            if s == PEM_END:
                try:
                    der = base64.b64decode("".join(pem), validate=True)
                    out.certs.append(parse_cert(der[: cert_length(der)]))
                except (binascii.Error, ValueError):
                    raise InputError("bad_der", path=source) from None
                pem = None
                pem_entries += 1
            else:
                pem.append(s)
                if sum(len(x) for x in pem) > 2 * MAX_CERT * 2:
                    raise InputError("too_big", path=source, limit=MAX_CERT)
            continue
        if s == PEM_BEGIN:
            flush()
            pem = []
            continue
        if UNSUPPORTED.search(s):
            out.unsupported = True
            continue
        if DENIED.search(s):
            out.denied = True
            continue
        if FAILED.search(s) and not out.denied:
            raise InputError("mokutil_failed", path=source, text=s)
        m = SHA256_LINE.match(raw)
        if m:
            out.hashes.append(m.group(1).lower())
            continue
        m = SUBJECT.match(raw)
        if m:
            flush()
            rest = m.group(1).strip()
            subject = _cn_of(rest) if rest else None
            in_subject = not rest
            in_issuer = False
            if not rest:
                subject = ""
            continue
        m = ISSUER.match(raw)
        if m:
            rest = m.group(1).strip()
            issuer = _cn_of(rest) if rest else ""
            in_issuer = not rest
            in_subject = False
            continue
        if in_subject or in_issuer:
            if not s or re.match(r"^(Validity|Subject Public Key|Signature|X509v3)\b", s):
                in_subject = in_issuer = False
            elif re.match(r"^CN\s*=", s, re.IGNORECASE):
                if in_subject:
                    subject = _cn_of(s)
                else:
                    issuer = _cn_of(s)
                continue
            else:
                continue
        if s.startswith("Validity"):
            in_subject = in_issuer = False
        m = VALIDITY.match(raw)
        if m:
            if m.group(1) == "Before":
                nb = _openssl_date(m.group(2))
            else:
                na = _openssl_date(m.group(2))
            continue
        if re.match(r"^\[\s*key\s+\d+\s*\]$", s, re.IGNORECASE):
            flush()
            nb = na = None
    if pem is not None:
        raise InputError("pem_cut", path=source)
    flush()
    if out.denied:
        raise InputError("denied_text", path=source)
    # Text entries carry the names and dates printed by openssl; PEM entries carry the DER.
    # When both are present for the same certificates, keep the DER ones only.
    if pem_entries and text_entries and pem_entries == text_entries:
        out.names = []
    return out


SB_STATE = (
    (re.compile(r"secureboot\s+enabled", re.IGNORECASE), "on"),
    (re.compile(r"secureboot\s+disabled", re.IGNORECASE), "off"),
    (re.compile(r"secure boot is disabled|secureboot.*disabled", re.IGNORECASE), "off"),
)


def parse_sb_state(data: bytes, source: str) -> str:
    lines = decode_text(data, source)
    text = "\n".join(lines)
    if UNSUPPORTED.search(text):
        return "unsupported"
    found = set()
    for rx, val in SB_STATE:
        if rx.search(text):
            found.add(val)
    if len(found) == 1:
        return found.pop()
    return "unknown"


# --- matching ----------------------------------------------------------------------------


def norm(cn: str | None) -> str:
    if not cn:
        return ""
    cn = unicodedata.normalize("NFKC", cn)
    return " ".join(cn.split()).casefold()


CN_TO_ID = {norm(v["cn"]): k for k, v in CERTS.items()}


def match_id(cn: str | None) -> str | None:
    return CN_TO_ID.get(norm(cn))


# --- inputs ------------------------------------------------------------------------------


@dataclass
class Entry:
    cn: str | None
    issuer_cn: str | None
    not_after: dt.date | None
    sha256: str | None
    source: str


@dataclass
class Db:
    name: str
    entries: list[Entry] = field(default_factory=list)
    hashes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    unsupported: bool = False

    def ids(self) -> set[str]:
        found = set()
        for e in self.entries:
            cid = match_id(e.cn)
            if cid and CERTS[cid]["list"] == ("kek" if self.name == "kek" else "db"):
                found.add(cid)
        return found


MOKUTIL_DIR_NAMES = {
    "db": "db",
    "kek": "kek",
    "dbx": "dbx",
    "sb-state": "sb-state",
    "sb_state": "sb-state",
    "sbstate": "sb-state",
}
EFIVAR_RE = re.compile(
    r"^(db|dbx|KEK|SecureBoot|SetupMode)-([0-9a-fA-F-]{36})$",
)
EFIVAR_GUID = {
    "db": IMAGE_GUID,
    "dbx": IMAGE_GUID,
    "KEK": GLOBAL_GUID,
    "SecureBoot": GLOBAL_GUID,
    "SetupMode": GLOBAL_GUID,
}


class Loader:
    def __init__(self) -> None:
        self.total = 0
        self.dbs: dict[str, Db] = {n: Db(n) for n in ("kek", "db", "dbx")}
        self.states: list[tuple[str, str]] = []
        self.setup: list[tuple[str, bool]] = []
        self.notes: list[str] = []

    def read(self, path: str, limit: int) -> bytes:
        data = read_regular(path, limit)
        self.total += len(data)
        if self.total > MAX_TOTAL:
            raise InputError("total_big", path=path, limit=MAX_TOTAL)
        return data

    def add_mokutil(self, kind: str, path: str) -> None:
        data = self.read(path, MAX_TEXT_FILE)
        if kind == "sb-state":
            self.states.append((path, parse_sb_state(data, path)))
            return
        t = parse_mokutil(data, path)
        db = self.dbs[kind]
        db.sources.append(path)
        if t.unsupported:
            db.unsupported = True
        for cert in t.certs:
            db.entries.append(Entry(cert.cn, cert.issuer_cn, cert.not_after, cert.sha256, path))
        for subject, issuer, not_after in t.names:
            db.entries.append(Entry(subject or None, issuer or None, not_after, None, path))
        db.hashes.extend(t.hashes)

    def add_efivar(self, kind: str, path: str) -> None:
        data = self.read(path, MAX_VAR_FILE)
        if kind in ("SecureBoot", "SetupMode"):
            flag = parse_flag_var(data, path)
            if kind == "SecureBoot":
                self.states.append((path, "on" if flag else "off"))
            else:
                self.setup.append((path, flag))
            return
        _, value = parse_efivar(data, path)
        parsed = parse_siglists(value, path)
        db = self.dbs[kind.lower()]
        db.sources.append(path)
        for cert in parsed.certs:
            db.entries.append(Entry(cert.cn, cert.issuer_cn, cert.not_after, cert.sha256, path))
        db.hashes.extend(parsed.hashes)

    def add_mokutil_dir(self, path: str) -> None:
        found = 0
        for name in list_dir(path):
            stem = name
            low = stem.lower()
            for prefix in ("mokutil-", "mokutil_"):
                if low.startswith(prefix):
                    stem = stem[len(prefix) :]
                    break
            stem = re.sub(r"\.(txt|out|log)$", "", stem, flags=re.IGNORECASE).lower()
            kind = MOKUTIL_DIR_NAMES.get(stem)
            if kind is None:
                continue
            full = os.path.join(path, name)
            if os.path.islink(full):
                raise InputError("not_regular", path=full)
            self.add_mokutil(kind, full)
            found += 1
        if not found:
            raise InputError("dir_empty", path=path)

    def add_efivars_dir(self, path: str) -> None:
        found = 0
        for name in list_dir(path):
            m = EFIVAR_RE.match(name)
            if not m or m.group(2).lower() != EFIVAR_GUID[m.group(1)]:
                continue
            full = os.path.join(path, name)
            if os.path.islink(full):
                raise InputError("not_regular", path=full)
            self.add_efivar(m.group(1), full)
            found += 1
        if not found:
            raise InputError("dir_empty", path=path)


# --- verdict -----------------------------------------------------------------------------


def _agree(claims: list[tuple[str, Any]]) -> Any:
    vals = {v for _, v in claims}
    if not vals:
        return None
    if len(vals) > 1:
        return "conflict"
    return vals.pop()


def analyse(loader: Loader, today: dt.date) -> dict[str, Any]:
    kek, db, dbx = loader.dbs["kek"], loader.dbs["db"], loader.dbs["dbx"]
    kek_known = bool(kek.sources) and not (kek.unsupported and not kek.entries)
    db_known = bool(db.sources) and not (db.unsupported and not db.entries)
    if not kek_known and not db_known:
        raise InputError("no_lists")

    kek_ids = kek.ids() if kek_known else set()
    db_ids = db.ids() if db_known else set()
    present = {
        cid: ((cid in kek_ids) if CERTS[cid]["list"] == "kek" else (cid in db_ids))
        if (kek_known if CERTS[cid]["list"] == "kek" else db_known)
        else None
        for cid in CERTS
    }

    # Same certificate seen in mokutil text and in efivars: compare the two sources.
    conflicts: list[str] = []
    for d in (kek, db):
        by_source: dict[str, set[str]] = {}
        for e in d.entries:
            cid = match_id(e.cn)
            if cid:
                by_source.setdefault(e.source, set()).add(cid)
        if len(d.sources) > 1 and len({frozenset(by_source.get(s, set())) for s in d.sources}) > 1:
            conflicts.append(d.name)

    revoked_2011 = []
    if dbx.sources:
        dbx_hashes = set(dbx.hashes)
        for e in db.entries:
            if match_id(e.cn) in ("windows_2011", "uefi_2011") and e.sha256 in dbx_hashes:
                revoked_2011.append(match_id(e.cn))

    state = _agree(loader.states)
    setup = _agree(loader.setup)
    if setup is True:
        state = "setup"

    missing = [cid for cid in REQUIRED if present[cid] is not True]
    unknown = [cid for cid in REQUIRED if present[cid] is None]
    if conflicts:
        verdict = "conflict"
    elif not missing:
        verdict = "ready"
    elif (
        unknown
        and len(unknown) == len(missing)
        and all(present[c] is True for c in REQUIRED if present[c] is not None)
    ):
        verdict = "incomplete"
    elif not any(present[c] is True for c in CERTS if CERTS[c]["era"] == "2023"):
        verdict = "legacy_only"
    else:
        verdict = "partial"

    expired = []
    for d in (kek, db):
        for e in d.entries:
            cid = match_id(e.cn)
            if cid and CERTS[cid]["era"] == "2011" and e.not_after and e.not_after < today:
                expired.append(cid)

    notes: list[str] = []
    if state == "off":
        notes.append("sb_off")
    elif state == "setup":
        notes.append("setup_mode")
    elif state in ("unknown", "conflict", "unsupported"):
        notes.append("sb_" + str(state))
    if present["option_rom_2023"] is False and verdict == "ready":
        notes.append("no_option_rom")
    if present["uefi_2011"] is True:
        notes.append("third_party_2011")
    if revoked_2011:
        notes.append("revoked_2011")
    if expired:
        notes.append("expired_2011")

    code = 0 if verdict == "ready" else 1
    return {
        "version": VERSION,
        "verdict": verdict,
        "secure_boot": state if state is not None else "unknown",
        "setup_mode": None if setup in (None, "conflict") else setup,
        "certificates": {
            cid: {
                "name": CERTS[cid]["cn"],
                "list": CERTS[cid]["list"],
                "era": CERTS[cid]["era"],
                "present": present[cid],
            }
            for cid in CERTS
        },
        "missing_required": missing,
        "conflicts": conflicts,
        "revoked_2011_in_dbx": sorted(set(revoked_2011)),
        "notes": notes,
        "lists": {
            d.name: {
                "sources": [shown(s, 300) for s in d.sources],
                "entries": [
                    {
                        "cn": e.cn,
                        "issuer_cn": e.issuer_cn,
                        "not_after": e.not_after.isoformat() if e.not_after else None,
                        "sha256": e.sha256,
                        "known_as": match_id(e.cn),
                    }
                    for e in d.entries
                ],
                "sha256_hashes": len(d.hashes),
            }
            for d in (kek, db, dbx)
        },
        "exit": code,
    }


# --- messages ----------------------------------------------------------------------------

M: dict[str, dict[str, str]] = {
    "en": {
        "title": "Microsoft Secure Boot certificates: 2011 -> 2023",
        "ready": "Ready: the 2023 certificates are in place (KEK 2023, Windows UEFI CA 2023 and"
        " Microsoft UEFI CA 2023).",
        "legacy_only": "Not ready: only the old Microsoft certificates from 2011 were found;"
        " none of the 2023 certificates is present.",
        "partial": "Not ready: some 2023 certificates are present, but not all required ones.",
        "incomplete": "Cannot say: not every list (KEK and db) was given, and the lists that were"
        " given have no problem. Give both KEK and db.",
        "conflict": "Needs attention: the sources disagree about which certificates are in a list.",
        "present": "present",
        "absent": "missing",
        "unknown": "unknown (list not given)",
        "list_kek": "KEK",
        "list_db": "db",
        "state": "Secure Boot",
        "on": "on",
        "off": "off",
        "setup": "setup mode",
        "conflict_state": "sources disagree",
        "unsupported": "not supported (no UEFI Secure Boot)",
        "missing_head": "Missing required 2023 certificates:",
        "notes_head": "Notes:",
        "sb_off": "Secure Boot is off. The certificates matter only when Secure Boot is on.",
        "setup_mode": "The firmware is in Setup Mode: the keys can be written by anyone.",
        "sb_unknown": "The Secure Boot state could not be read.",
        "sb_conflict": "The sources disagree about the Secure Boot state.",
        "sb_unsupported": "This system does not report UEFI Secure Boot.",
        "no_option_rom": "Microsoft Option ROM UEFI CA 2023 is not in db. It is needed only for"
        " signed option ROMs of some devices.",
        "third_party_2011": "Microsoft Corporation UEFI CA 2011 is still in db. It signs"
        " third-party boot loaders such as shim; its replacement is Microsoft UEFI CA 2023.",
        "revoked_2011": "A 2011 certificate from db is also listed in dbx (revoked).",
        "expired_2011": "A 2011 certificate in the lists is past its end date.",
        "about": "The Microsoft certificates from 2011 expire in 2026 (KEK CA 2011 on"
        " 24 June 2026, UEFI CA 2011 on 27 June 2026, Windows Production PCA 2011 on"
        " 19 October 2026). Firmware and boot loaders signed with the 2023 certificates need"
        " the 2023 certificates in KEK and db.",
        "steps_head": "Safe next steps (read-only):",
        "steps_ready": "- Nothing is needed for the certificates. Keep firmware updates on.",
        "steps_fix": "- Check for a firmware (UEFI/BIOS) update from the computer maker, for"
        " example with: fwupdmgr get-updates\n"
        "- Install system updates: they can bring a newer shim signed for the 2023 certificate.\n"
        "- Check again after the update. Do not delete keys or change Secure Boot settings"
        " by hand unless the maker's instructions say so.",
        "steps_incomplete": "- Record both lists, for example: mokutil --kek and mokutil --db,"
        " and give both files.",
        "readonly": "This tool only reads the files you give it. It changes nothing.",
    },
    "uk": {
        "title": "Сертифікати Microsoft для Secure Boot: 2011 -> 2023",
        "ready": "Готово: сертифікати 2023 року на місці (KEK 2023, Windows UEFI CA 2023 і"
        " Microsoft UEFI CA 2023).",
        "legacy_only": "Не готово: знайдено лише старі сертифікати Microsoft 2011 року;"
        " жодного сертифіката 2023 року немає.",
        "partial": "Не готово: частина сертифікатів 2023 року є, але не всі потрібні.",
        "incomplete": "Не можна сказати: надано не всі списки (KEK і db), а в наданих проблем"
        " немає. Надайте і KEK, і db.",
        "conflict": "Потребує уваги: джерела розходяться щодо того, які сертифікати є у списку.",
        "present": "є",
        "absent": "немає",
        "unknown": "невідомо (список не надано)",
        "list_kek": "KEK",
        "list_db": "db",
        "state": "Secure Boot",
        "on": "увімкнено",
        "off": "вимкнено",
        "setup": "режим налаштування (Setup Mode)",
        "conflict_state": "джерела розходяться",
        "unsupported": "не підтримується (немає UEFI Secure Boot)",
        "missing_head": "Бракує потрібних сертифікатів 2023 року:",
        "notes_head": "Примітки:",
        "sb_off": "Secure Boot вимкнено. Сертифікати мають значення, лише коли Secure Boot"
        " увімкнено.",
        "setup_mode": "Прошивка в режимі налаштування (Setup Mode): ключі може записати будь-хто.",
        "sb_unknown": "Стан Secure Boot прочитати не вдалося.",
        "sb_conflict": "Джерела розходяться щодо стану Secure Boot.",
        "sb_unsupported": "Ця система не повідомляє про UEFI Secure Boot.",
        "no_option_rom": "Microsoft Option ROM UEFI CA 2023 немає в db. Він потрібен лише для"
        " підписаних option ROM деяких пристроїв.",
        "third_party_2011": "Microsoft Corporation UEFI CA 2011 досі є в db. Ним підписано"
        " сторонні завантажувачі, як-от shim; його заміна — Microsoft UEFI CA 2023.",
        "revoked_2011": "Сертифікат 2011 року з db також є в dbx (відкликаний).",
        "expired_2011": "Сертифікат 2011 року у списках уже прострочений.",
        "about": "Сертифікати Microsoft 2011 року спливають у 2026 році (KEK CA 2011 —"
        " 24 червня 2026, UEFI CA 2011 — 27 червня 2026, Windows Production PCA 2011 —"
        " 19 жовтня 2026). Прошивці й завантажувачам, підписаним сертифікатами 2023 року,"
        " потрібні сертифікати 2023 року в KEK і db.",
        "steps_head": "Безпечні наступні кроки (лише читання):",
        "steps_ready": "- Для сертифікатів нічого робити не треба. Не вимикайте оновлення"
        " прошивки.",
        "steps_fix": "- Перевірте оновлення прошивки (UEFI/BIOS) від виробника комп'ютера,"
        " наприклад: fwupdmgr get-updates\n"
        "- Установіть оновлення системи: вони можуть принести новіший shim, підписаний для"
        " сертифіката 2023 року.\n"
        "- Після оновлення перевірте ще раз. Не видаляйте ключі й не змінюйте налаштування"
        " Secure Boot вручну, якщо цього не вимагає інструкція виробника.",
        "steps_incomplete": "- Запишіть обидва списки, наприклад: mokutil --kek і mokutil --db,"
        " і надайте обидва файли.",
        "readonly": "Ця програма лише читає надані файли. Вона нічого не змінює.",
    },
    "es": {
        "title": "Certificados de Secure Boot de Microsoft: 2011 -> 2023",
        "ready": "Listo: los certificados de 2023 están presentes (KEK 2023, Windows UEFI CA 2023"
        " y Microsoft UEFI CA 2023).",
        "legacy_only": "No está listo: solo se encontraron los certificados antiguos de"
        " Microsoft de 2011; no hay ningún certificado de 2023.",
        "partial": "No está listo: hay algunos certificados de 2023, pero no todos los necesarios.",
        "incomplete": "No se puede decir: no se dieron todas las listas (KEK y db), y las listas"
        " dadas no tienen problemas. Da tanto KEK como db.",
        "conflict": "Necesita atención: las fuentes no coinciden sobre qué certificados hay en"
        " una lista.",
        "present": "presente",
        "absent": "falta",
        "unknown": "desconocido (lista no dada)",
        "list_kek": "KEK",
        "list_db": "db",
        "state": "Secure Boot",
        "on": "activado",
        "off": "desactivado",
        "setup": "modo de configuración (Setup Mode)",
        "conflict_state": "las fuentes no coinciden",
        "unsupported": "no compatible (sin UEFI Secure Boot)",
        "missing_head": "Faltan certificados de 2023 necesarios:",
        "notes_head": "Notas:",
        "sb_off": "Secure Boot está desactivado. Los certificados solo importan cuando Secure"
        " Boot está activado.",
        "setup_mode": "El firmware está en modo de configuración (Setup Mode): cualquiera puede"
        " escribir las claves.",
        "sb_unknown": "No se pudo leer el estado de Secure Boot.",
        "sb_conflict": "Las fuentes no coinciden sobre el estado de Secure Boot.",
        "sb_unsupported": "Este sistema no informa de UEFI Secure Boot.",
        "no_option_rom": "Microsoft Option ROM UEFI CA 2023 no está en db. Solo hace falta para"
        " las option ROM firmadas de algunos dispositivos.",
        "third_party_2011": "Microsoft Corporation UEFI CA 2011 sigue en db. Firma cargadores de"
        " arranque de terceros como shim; su sustituto es Microsoft UEFI CA 2023.",
        "revoked_2011": "Un certificado de 2011 de db también está en dbx (revocado).",
        "expired_2011": "Un certificado de 2011 de las listas ya ha caducado.",
        "about": "Los certificados de Microsoft de 2011 caducan en 2026 (KEK CA 2011 el"
        " 24 de junio de 2026, UEFI CA 2011 el 27 de junio de 2026, Windows Production PCA 2011"
        " el 19 de octubre de 2026). El firmware y los cargadores firmados con los certificados"
        " de 2023 necesitan los certificados de 2023 en KEK y db.",
        "steps_head": "Siguientes pasos seguros (solo lectura):",
        "steps_ready": "- No hace falta nada para los certificados. Mantén las actualizaciones"
        " de firmware activadas.",
        "steps_fix": "- Busca una actualización de firmware (UEFI/BIOS) del fabricante del"
        " equipo, por ejemplo con: fwupdmgr get-updates\n"
        "- Instala las actualizaciones del sistema: pueden traer un shim más nuevo firmado"
        " para el certificado de 2023.\n"
        "- Vuelve a comprobar después de actualizar. No borres claves ni cambies la"
        " configuración de Secure Boot a mano salvo que lo indiquen las instrucciones del"
        " fabricante.",
        "steps_incomplete": "- Registra ambas listas, por ejemplo: mokutil --kek y"
        " mokutil --db, y da los dos archivos.",
        "readonly": "Esta herramienta solo lee los archivos que le das. No cambia nada.",
    },
}

ERRORS: dict[str, dict[str, str]] = {
    "en": {
        "off": "secureboot_certs is off. Set {env}=1 or pass --enable.",
        "missing": "no such file or folder: {path}",
        "denied": "permission denied: {path}",
        "not_regular": "not a regular file (symbolic link, FIFO or device): {path}",
        "not_dir": "not a folder: {path}",
        "cannot_read": "cannot read {path} ({why})",
        "too_big": "{path} is larger than {limit} bytes",
        "total_big": "the inputs together are larger than {limit} bytes",
        "dir_many": "{path} has more than {limit} entries",
        "dir_empty": "{path} has none of the expected files",
        "no_input": "no input given: pass mokutil output files or an efivars folder",
        "no_lists": "no readable KEK or db list in the input",
        "binary_text": "{path} is not text (it contains NUL bytes)",
        "not_utf8": "{path} is not UTF-8 text",
        "line_long": "{path} has a line longer than {limit} characters",
        "too_many": "{path} has more than {limit} items",
        "mokutil_failed": "{path}: mokutil reported a failure: {text}",
        "denied_text": "{path}: mokutil could not read the variable (permission denied)",
        "pem_cut": "{path}: a PEM certificate is not finished",
        "bad_der": "{path}: a certificate is not valid DER",
        "short_var": "{path}: shorter than the 4 attribute bytes of an EFI variable",
        "bad_flag": "{path}: the Secure Boot or SetupMode variable is not one byte 0 or 1",
        "esl_cut": "{path}: a signature list header is cut off",
        "esl_bad": "{path}: a signature list is cut off or invalid",
    },
    "uk": {
        "off": "secureboot_certs вимкнено. Задайте {env}=1 або передайте --enable.",
        "missing": "немає такого файлу чи теки: {path}",
        "denied": "немає доступу: {path}",
        "not_regular": "не звичайний файл (символьне посилання, FIFO чи пристрій): {path}",
        "not_dir": "не тека: {path}",
        "cannot_read": "не вдалося прочитати {path} ({why})",
        "too_big": "{path} більший за {limit} байтів",
        "total_big": "вхідні дані разом більші за {limit} байтів",
        "dir_many": "у {path} більше ніж {limit} записів",
        "dir_empty": "у {path} немає жодного з очікуваних файлів",
        "no_input": "не надано вхідних даних: передайте файли виводу mokutil або теку efivars",
        "no_lists": "у вхідних даних немає читабельного списку KEK чи db",
        "binary_text": "{path} не є текстом (містить байти NUL)",
        "not_utf8": "{path} не є текстом UTF-8",
        "line_long": "у {path} є рядок довший за {limit} символів",
        "too_many": "у {path} більше ніж {limit} елементів",
        "mokutil_failed": "{path}: mokutil повідомив про помилку: {text}",
        "denied_text": "{path}: mokutil не зміг прочитати змінну (немає доступу)",
        "pem_cut": "{path}: PEM-сертифікат не завершено",
        "bad_der": "{path}: сертифікат не є коректним DER",
        "short_var": "{path}: коротший за 4 байти атрибутів змінної EFI",
        "bad_flag": "{path}: змінна Secure Boot чи SetupMode не є одним байтом 0 чи 1",
        "esl_cut": "{path}: заголовок списку підписів обрізано",
        "esl_bad": "{path}: список підписів обрізано або він некоректний",
    },
    "es": {
        "off": "secureboot_certs está desactivado. Define {env}=1 o pasa --enable.",
        "missing": "no existe el archivo o la carpeta: {path}",
        "denied": "permiso denegado: {path}",
        "not_regular": "no es un archivo normal (enlace simbólico, FIFO o dispositivo): {path}",
        "not_dir": "no es una carpeta: {path}",
        "cannot_read": "no se puede leer {path} ({why})",
        "too_big": "{path} es mayor que {limit} bytes",
        "total_big": "las entradas juntas superan {limit} bytes",
        "dir_many": "{path} tiene más de {limit} entradas",
        "dir_empty": "{path} no tiene ninguno de los archivos esperados",
        "no_input": "no se dio ninguna entrada: pasa archivos de salida de mokutil o una"
        " carpeta efivars",
        "no_lists": "no hay una lista KEK o db legible en la entrada",
        "binary_text": "{path} no es texto (contiene bytes NUL)",
        "not_utf8": "{path} no es texto UTF-8",
        "line_long": "{path} tiene una línea de más de {limit} caracteres",
        "too_many": "{path} tiene más de {limit} elementos",
        "mokutil_failed": "{path}: mokutil informó de un fallo: {text}",
        "denied_text": "{path}: mokutil no pudo leer la variable (permiso denegado)",
        "pem_cut": "{path}: un certificado PEM no está terminado",
        "bad_der": "{path}: un certificado no es DER válido",
        "short_var": "{path}: más corto que los 4 bytes de atributos de una variable EFI",
        "bad_flag": "{path}: la variable Secure Boot o SetupMode no es un byte 0 o 1",
        "esl_cut": "{path}: la cabecera de una lista de firmas está cortada",
        "esl_bad": "{path}: una lista de firmas está cortada o no es válida",
    },
}


def _fmt(text: str, params: Mapping[str, Any]) -> str:
    safe = {k: (shown(v, 300) if k in ("path", "text", "why") else v) for k, v in params.items()}
    try:
        return text.format(**safe)
    except (KeyError, IndexError, ValueError):
        return text


def render_text(rep: Mapping[str, Any], lang: str) -> str:
    t = M[lang]
    lines = [t["title"], "", t[rep["verdict"]], ""]
    st = rep["secure_boot"]
    st_key = {"setup": "setup", "conflict": "conflict_state"}.get(st, st)
    lines.append(f"{t['state']}: {t.get(st_key, st)}")
    lines.append("")
    for c in rep["certificates"].values():
        p = c["present"]
        word = t["unknown"] if p is None else (t["present"] if p else t["absent"])
        lines.append(f"  [{t['list_' + c['list']]}] {c['name']}: {word}")
    if rep["missing_required"] and rep["verdict"] != "ready":
        lines.append("")
        lines.append(t["missing_head"])
        for cid in rep["missing_required"]:
            lines.append(f"  - {CERTS[cid]['cn']}")
    if rep["notes"]:
        lines.append("")
        lines.append(t["notes_head"])
        for n in rep["notes"]:
            lines.append(f"  - {t[n]}")
    lines.append("")
    lines.append(t["about"])
    lines.append("")
    lines.append(t["steps_head"])
    if rep["verdict"] == "ready":
        lines.append(t["steps_ready"])
    elif rep["verdict"] == "incomplete":
        lines.append(t["steps_incomplete"])
    else:
        lines.append(t["steps_fix"])
    lines.append("")
    lines.append(t["readonly"])
    return "\n".join(lines) + "\n"


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="secureboot_certs.py",
        description=(
            "Check recorded mokutil output or efivars files for the Microsoft 2023 Secure Boot"
            " certificates and explain the result in uk, en or es. Runs no commands."
            f" Switched off unless {ENABLE_ENV}=1 or --enable."
        ),
    )
    p.add_argument("--enable", action="store_true", help="run even if the environment flag is off")
    p.add_argument("--mokutil-db", metavar="FILE")
    p.add_argument("--mokutil-kek", metavar="FILE")
    p.add_argument("--mokutil-dbx", metavar="FILE")
    p.add_argument("--mokutil-sb-state", metavar="FILE")
    p.add_argument("--mokutil-dir", metavar="DIR")
    p.add_argument("--efivars-dir", metavar="DIR")
    p.add_argument("--efivars-db", metavar="FILE")
    p.add_argument("--efivars-kek", metavar="FILE")
    p.add_argument("--efivars-dbx", metavar="FILE")
    p.add_argument("--efivars-secureboot", metavar="FILE")
    p.add_argument("--lang", choices=LANGUAGES, default="en")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument(
        "--today",
        metavar="YYYY-MM-DD",
        help="date used to tell whether a 2011 certificate is past its end date (default: today)",
    )
    return p


def flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    argv = list(sys.argv[1:] if argv is None else argv)
    # The language of error messages is read before parsing, so bad calls are explained too.
    lang = "en"
    for i, a in enumerate(argv):
        if a.startswith("--lang="):
            lang = a.split("=", 1)[1]
        elif a == "--lang" and i + 1 < len(argv):
            lang = argv[i + 1]
    if lang not in LANGUAGES:
        lang = "en"
    err = ERRORS[lang]
    args = build_parser().parse_args(argv)
    lang = args.lang
    err = ERRORS[lang]
    if not args.enable and not flag_on(env):
        print(_fmt(err["off"], {"env": ENABLE_ENV}), file=sys.stderr)
        return 2
    today = dt.date.today()
    if args.today:
        try:
            today = dt.date.fromisoformat(args.today)
        except ValueError:
            print(f"{shown(args.today, 40)}: not a date YYYY-MM-DD", file=sys.stderr)
            return 2

    loader = Loader()
    try:
        given = False
        for kind, path in (
            ("db", args.mokutil_db),
            ("kek", args.mokutil_kek),
            ("dbx", args.mokutil_dbx),
            ("sb-state", args.mokutil_sb_state),
        ):
            if path:
                given = True
                loader.add_mokutil(kind, path)
        if args.mokutil_dir:
            given = True
            loader.add_mokutil_dir(args.mokutil_dir)
        for kind, path in (
            ("db", args.efivars_db),
            ("KEK", args.efivars_kek),
            ("dbx", args.efivars_dbx),
            ("SecureBoot", args.efivars_secureboot),
        ):
            if path:
                given = True
                loader.add_efivar(kind, path)
        if args.efivars_dir:
            given = True
            loader.add_efivars_dir(args.efivars_dir)
        if not given:
            raise InputError("no_input")
        rep = analyse(loader, today)
    except InputError as e:
        print("secureboot_certs: " + _fmt(err.get(e.key, e.key), e.params), file=sys.stderr)
        return 2
    except RecursionError:
        print("secureboot_certs: " + err["bad_der"], file=sys.stderr)
        return 2

    t = M[lang]
    if args.json:
        out = dict(rep)
        out["language"] = lang
        out["summary"] = t[rep["verdict"]]
        out["messages"] = [t[n] for n in rep["notes"]]
        print(json.dumps(out, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        sys.stdout.write(render_text(rep, lang))
    return int(rep["exit"])


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
