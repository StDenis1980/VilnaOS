#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that the public Vilna Flatpak repository is whole (ADR 0024), reading only.

    python3 tools/check_flatpak_repo.py https://flatpak.vilnaos.com/repo/
    python3 tools/check_flatpak_repo.py URL --sample 50 --key vilna-key.gpg
    python3 tools/check_flatpak_repo.py URL --json 2> details.json
    python3 tools/check_flatpak_repo.py                 # offline: the uploader and a self-check

What a Flatpak client reads first is checked as it reads it, over GET and HEAD only:

* ``config`` (an OSTree key file): ``[core] mode`` must be ``archive-z2`` or ``archive``;
* ``summary`` (GVariant ``(a(s(taya{sv}))a{sv})``): every ref with a 32-byte commit;
* ``summary.sig`` (``a{sv}`` with ``ostree.gpgsigs``): present, with OpenPGP signature
  packets; their creation time is not older than the summary, and with ``--key`` one of them
  names that key. The signature itself is not verified (that needs gpg; Flatpak does it);
* ``summary.idx`` and ``summary.idx.sig``, which Flatpak 1.9+ reads instead of ``summary``:
  every sub-summary ``summaries/<sha256>.gz`` exists, and a ref has the same commit there and
  in ``summary`` (a CDN that keeps an old ``summary.idx`` shows up here);
* a sample of the objects the summary points at (``--sample N``, the same sample for the
  same summary): commit objects and static delta superblocks by HEAD, and ``refs/heads/<ref>``
  of the sampled refs. For ``--deep N`` commits the commit object is read and its root
  ``.dirtree`` and ``.dirmeta`` are checked too;
* the order of the upload (gloxi/tools/upload_bunny.py puts the summary last): no sampled
  object is newer than the summary (HTTP Last-Modified), and ``ostree.summary.last-modified``
  is not older than any commit timestamp.

Output for an Uptime Kuma push monitor: one line on stdout (``OK ...`` or ``FAIL ...``), the
details on stderr (text, or JSON with ``--json``). Exit code: 0 whole, 1 not whole or not
checked (the line says which), 2 wrong call. Everything the server sends is
untrusted: sizes are capped, nothing is executed, names are escaped before they are printed,
paths are built only from checked hex checksums and plain ref names, redirects are not
followed and the address may not hold a user name or password.

The network goes through an injected transport (``Transport``); tests use a fake one. Without
an address nothing goes to the network: the tool reads ``gloxi/tools/upload_bunny.py`` of this
repository (as text, with ``ast``; nothing is imported) and checks that its ``LAST`` puts the
summary files at the end with ``summary`` last, the order this check relies on, and then checks
itself on a made-up repository in memory. So tools/quality_report.py and CI can run it like
any other check. Stdlib only.
"""

from __future__ import annotations

import ast
import base64
import configparser
import email.utils
import gzip
import hashlib
import io
import json
import re
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

USER_AGENT = "vilna-check-flatpak-repo/1"
TIMEOUT = 30
MAX_CONFIG = 64 * 1024
MAX_SUMMARY = 32 * 1024 * 1024
MAX_SIG = 1024 * 1024
MAX_COMMIT = 1024 * 1024
MAX_REF_FILE = 1024
MAX_SUBSUMMARIES = 64
MAX_REFS = 100_000
MAX_SAMPLE = 5000
DEFAULT_SAMPLE = 20
DEFAULT_DEEP = 3
# Parallel uploads end within seconds of each other; more than this is "after the summary".
CLOCK_SLACK = 5
# A summary.sig made this long before the summary was written is the old one.
SIG_SLACK = 300
MAX_SHOWN = 200  # characters of one server value in the output
MAX_FINDINGS_SHOWN = 50

ERROR, WARNING = "error", "warning"
EXIT_WHOLE, EXIT_BROKEN, EXIT_USAGE = 0, 1, 2
ROOT = Path(__file__).resolve().parent.parent
UPLOADER = "gloxi/tools/upload_bunny.py"
MAX_SOURCE = 1024 * 1024
SUMMARY_FILES = ("summary.idx", "summary.idx.sig", "summary.sig", "summary")

SUMMARY_TYPE = "(a(s(taya{sv}))a{sv})"
SIG_TYPE = "a{sv}"
COMMIT_TYPE = "(a{sv}aya(say)sstayay)"
INDEX_TYPE = "(a{s(ayaaya{sv})}a{sv})"

REF_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*(?:/[A-Za-z0-9_][A-Za-z0-9._-]*){0,7}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


# --- GVariant (normal form), as GLib writes it ------------------------------------------


class ParseError(ValueError):
    """The bytes are not a well-formed value of the expected type."""


FIXED = {"b": 1, "y": 1, "n": 2, "q": 2, "i": 4, "u": 4, "x": 8, "t": 8, "h": 4, "d": 8}
FORMAT = {"b": "<?", "y": "<B", "n": "<h", "q": "<H", "i": "<i", "u": "<I", "x": "<q",
          "t": "<Q", "h": "<i", "d": "<d"}  # fmt: skip


@dataclass(frozen=True)
class GType:
    code: str  # the full type string
    kind: str  # "y", "s", "a", "m", "v", "(", "{"
    children: tuple[GType, ...]
    fixed: int | None  # size in bytes when every value has the same size
    align: int


def _align(n: int, a: int) -> int:
    return (n + a - 1) // a * a


def gtype(code: str) -> GType:
    t, end = _parse_type(code, 0)
    if end != len(code):
        raise ParseError("not one complete type")
    return t


def _parse_type(s: str, i: int, depth: int = 0) -> tuple[GType, int]:
    if depth > 64 or i >= len(s):
        raise ParseError("bad type string")
    c = s[i]
    if c in FIXED:
        return GType(c, c, (), FIXED[c], FIXED[c]), i + 1
    if c in "sog":
        return GType(c, c, (), None, 1), i + 1
    if c == "v":
        return GType(c, c, (), None, 8), i + 1
    if c in "am":
        child, end = _parse_type(s, i + 1, depth + 1)
        return GType(s[i:end], c, (child,), None, child.align), end
    if c in "({":
        close = ")" if c == "(" else "}"
        children = []
        j = i + 1
        while j < len(s) and s[j] != close:
            child, j = _parse_type(s, j, depth + 1)
            children.append(child)
        if j >= len(s):
            raise ParseError("unclosed type")
        if c == "{" and (len(children) != 2 or children[0].kind not in set(FIXED) | set("sog")):
            raise ParseError("bad dictionary entry type")
        align = max((ch.align for ch in children), default=1)
        fixed: int | None = None
        if all(ch.fixed is not None for ch in children):
            pos = 0
            for ch in children:
                pos = _align(pos, ch.align) + (ch.fixed or 0)
            fixed = _align(pos, align) if children else 1
        return GType(s[i : j + 1], c, tuple(children), fixed, align), j + 1
    raise ParseError("bad type string")


def _offset_size(n: int) -> int:
    if n == 0:
        return 0
    if n <= 0xFF:
        return 1
    if n <= 0xFFFF:
        return 2
    if n <= 0xFFFFFFFF:
        return 4
    return 8


def _read_offset(data: bytes, at: int, size: int) -> int:
    return int.from_bytes(data[at : at + size], "little")


def unpack(code: str | GType, data: bytes, depth: int = 0) -> object:
    """Bytes in GVariant normal form → Python: tuples, lists, str, int, bytes for ``ay``.

    Stricter than GLib: a value that is not in normal form raises :class:``ParseError``
    instead of becoming a default value."""
    t = gtype(code) if isinstance(code, str) else code
    if depth > 64:
        raise ParseError("nested too deep")
    if t.fixed is not None and t.kind not in "({" and len(data) != t.fixed:
        raise ParseError(f"{t.code}: {len(data)} bytes, expected {t.fixed}")
    if t.kind in FIXED:
        value = struct.unpack(FORMAT[t.kind], data)[0]
        if t.kind == "b" and data not in (b"\x00", b"\x01"):
            raise ParseError("bad boolean")
        return value
    if t.kind in "sog":
        if not data or data[-1] != 0 or 0 in data[:-1]:
            raise ParseError("bad string")
        try:
            return data[:-1].decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ParseError("string is not UTF-8") from exc
    if t.kind == "v":
        end = data.rfind(b"\x00")
        if end < 0:
            raise ParseError("bad variant")
        try:
            inner = gtype(data[end + 1 :].decode("ascii"))
        except UnicodeDecodeError as exc:
            raise ParseError("bad variant type") from exc
        return (inner.code, unpack(inner, data[:end], depth + 1))
    if t.kind == "m":
        child = t.children[0]
        if not data:
            return None
        if child.fixed is not None:
            return unpack(child, data, depth + 1)
        if data[-1] != 0:
            raise ParseError("bad maybe")
        return unpack(child, data[:-1], depth + 1)
    if t.kind == "a":
        return _unpack_array(t.children[0], data, depth)
    return _unpack_tuple(t, data, depth)


def _unpack_array(child: GType, data: bytes, depth: int) -> list[object]:
    if not data:
        return []
    if child.fixed is not None:
        if child.kind == "y":
            return data  # type: ignore[return-value]  # ay: the bytes themselves
        if len(data) % child.fixed:
            raise ParseError("array size is not a multiple of its element")
        n = child.fixed
        return [unpack(child, data[i : i + n], depth + 1) for i in range(0, len(data), n)]
    size = _offset_size(len(data))
    last = _read_offset(data, len(data) - size, size)
    if last > len(data) or (len(data) - last) % size:
        raise ParseError("bad array offsets")
    count = (len(data) - last) // size
    items, start = [], 0
    for k in range(count):
        end = _read_offset(data, last + k * size, size)
        start = _align(start, child.align)
        if not start <= end <= last:
            raise ParseError("bad array element")
        items.append(unpack(child, data[start:end], depth + 1))
        start = end
    return items


def _unpack_tuple(t: GType, data: bytes, depth: int) -> tuple[object, ...]:
    if t.fixed is not None and len(data) != t.fixed:
        raise ParseError(f"{t.code}: {len(data)} bytes, expected {t.fixed}")
    if not t.children:
        if data != b"\x00":
            raise ParseError("bad unit")
        return ()
    size = _offset_size(len(data))
    framing = sum(1 for ch in t.children[:-1] if ch.fixed is None)
    table = len(data) - size * framing
    if table < 0:
        raise ParseError("bad tuple offsets")
    values, pos, used = [], 0, 0
    for k, child in enumerate(t.children):
        pos = _align(pos, child.align)
        if child.fixed is not None:
            end = pos + child.fixed
        elif k == len(t.children) - 1:
            end = table
        else:
            used += 1
            end = _read_offset(data, len(data) - used * size, size)
        if not pos <= end <= table:
            raise ParseError("bad tuple member")
        values.append(unpack(child, data[pos:end], depth + 1))
        pos = end
    return tuple(values)


def pack(code: str | GType, value: object) -> bytes:
    """Python → GVariant normal form; the inverse of :func:``unpack`` (self-check, tests)."""
    t = gtype(code) if isinstance(code, str) else code
    if t.kind in FIXED:
        return struct.pack(FORMAT[t.kind], value)
    if t.kind in "sog":
        return str(value).encode("utf-8") + b"\x00"
    if t.kind == "v":
        inner, child = value  # type: ignore[misc]
        return pack(inner, child) + b"\x00" + str(inner).encode("ascii")
    if t.kind == "m":
        if value is None:
            return b""
        body = pack(t.children[0], value)
        return body if t.children[0].fixed is not None else body + b"\x00"
    if t.kind == "a":
        child = t.children[0]
        if child.kind == "y":
            return bytes(value)  # type: ignore[arg-type]
        items = list(value.items()) if isinstance(value, dict) else list(value)  # type: ignore[union-attr]
        body, ends = b"", []
        for item in items:
            body += b"\x00" * (_align(len(body), child.align) - len(body))
            body += pack(child, item)
            ends.append(len(body))
        if child.fixed is not None or not items:
            return body
        return body + _offsets(len(body), ends)
    children = t.children
    if not children:
        return b"\x00"
    body, ends = b"", []
    for k, (child, item) in enumerate(zip(children, value, strict=True)):  # type: ignore[call-overload]
        body += b"\x00" * (_align(len(body), child.align) - len(body))
        body += pack(child, item)
        if child.fixed is None and k < len(children) - 1:
            ends.append(len(body))
    if t.fixed is not None:
        return body + b"\x00" * (t.fixed - len(body))
    return body + _offsets(len(body), ends[::-1])


def _offsets(body: int, ends: list[int]) -> bytes:
    for size in (1, 2, 4, 8):
        if _offset_size(body + size * len(ends)) <= size:
            return b"".join(e.to_bytes(size, "little") for e in ends)
    raise ParseError("too big")


def vardict(items: object) -> dict[str, tuple[str, object]]:
    """``a{sv}`` as a dict; the first of duplicated keys wins."""
    out: dict[str, tuple[str, object]] = {}
    for key, value in items:  # type: ignore[union-attr]
        out.setdefault(key, value)
    return out


def be64(value: object) -> int | None:
    """OSTree writes its timestamps big-endian into a ``t``."""
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    return int.from_bytes(value.to_bytes(8, "little"), "big")


def checksum_hex(value: object) -> str | None:
    if isinstance(value, (bytes, bytearray)) and len(value) == 32:
        return bytes(value).hex()
    return None


def checksum_b64(hexsum: str) -> str:
    """OSTree's file-name base64 of a checksum: no padding, ``/`` written as ``_``."""
    return base64.b64encode(bytes.fromhex(hexsum)).decode().rstrip("=").replace("/", "_")


def object_path(hexsum: str, kind: str) -> str:
    return f"objects/{hexsum[:2]}/{hexsum[2:]}.{kind}"


def delta_path(name: str) -> str | None:
    """``deltas/…/superblock`` for a key of ``ostree.static-deltas`` (``to`` or ``from-to``)."""
    parts = name.split("-")
    if not 1 <= len(parts) <= 2 or not all(HEX64.match(p) for p in parts):
        return None
    if len(parts) == 1:
        to = checksum_b64(parts[0])
        return f"deltas/{to[:2]}/{to[2:]}/superblock"
    frm, to = (checksum_b64(p) for p in parts)
    return f"deltas/{frm[:2]}/{frm[2:]}-{to}/superblock"


# --- OpenPGP packets: enough to read a signature's issuer and time ------------------------


@dataclass
class Signature:
    version: int
    created: int | None
    issuer: str | None  # fingerprint (hex) or key id (hex, 16 digits)


def _packets(data: bytes) -> list[tuple[int, bytes]]:
    out, i = [], 0
    while i < len(data):
        head = data[i]
        if not head & 0x80:
            raise ParseError("not an OpenPGP packet")
        if head & 0x40:
            tag = head & 0x3F
            if i + 1 >= len(data):
                raise ParseError("cut packet")
            first = data[i + 1]
            if first < 192:
                length, i = first, i + 2
            elif first < 224:
                if i + 2 >= len(data):
                    raise ParseError("cut packet")
                length, i = ((first - 192) << 8) + data[i + 2] + 192, i + 3
            elif first == 255:
                length, i = int.from_bytes(data[i + 2 : i + 6], "big"), i + 6
            else:
                raise ParseError("partial packet length")
        else:
            tag, kind = (head >> 2) & 0x0F, head & 0x03
            if kind == 3:
                raise ParseError("packet of unknown length")
            size = (1, 2, 4)[kind]
            length, i = int.from_bytes(data[i + 1 : i + 1 + size], "big"), i + 1 + size
        if i + length > len(data):
            raise ParseError("cut packet")
        out.append((tag, data[i : i + length]))
        i += length
    return out


def _subpackets(data: bytes) -> list[tuple[int, bytes]]:
    out, i = [], 0
    while i < len(data):
        first = data[i]
        if first < 192:
            length, i = first, i + 1
        elif first < 255:
            if i + 1 >= len(data):
                raise ParseError("cut subpacket")
            length, i = ((first - 192) << 8) + data[i + 1] + 192, i + 2
        else:
            length, i = int.from_bytes(data[i + 1 : i + 5], "big"), i + 5
        if length < 1 or i + length > len(data):
            raise ParseError("cut subpacket")
        out.append((data[i] & 0x7F, data[i + 1 : i + length]))
        i += length
    return out


def read_signature(data: bytes) -> Signature:
    """One signature packet (tag 2), version 4 or 6."""
    packets = _packets(data)
    if not packets or packets[0][0] != 2:
        raise ParseError("not a signature packet")
    body = packets[0][1]
    if len(body) < 6 or body[0] not in (4, 6):
        raise ParseError("unknown signature version")
    wide = 4 if body[0] == 6 else 2
    pos = 4
    hashed_len = int.from_bytes(body[pos : pos + wide], "big")
    hashed = body[pos + wide : pos + wide + hashed_len]
    pos += wide + hashed_len
    unhashed_len = int.from_bytes(body[pos : pos + wide], "big")
    unhashed = body[pos + wide : pos + wide + unhashed_len]
    if len(hashed) != hashed_len or len(unhashed) != unhashed_len:
        raise ParseError("cut signature")
    created, issuer = None, None
    for kind, value in _subpackets(hashed) + _subpackets(unhashed):
        if kind == 2 and len(value) == 4 and created is None:
            created = int.from_bytes(value, "big")
        elif kind == 33 and len(value) in (21, 33):
            issuer = value[1:].hex()
        elif kind == 16 and len(value) == 8 and issuer is None:
            issuer = value.hex()
    return Signature(body[0], created, issuer)


def key_fingerprint(data: bytes) -> str:
    """Fingerprint of the primary key of ``gpg --export`` output (v4: SHA-1, v6: SHA-256)."""
    packets = _packets(data)
    if not packets or packets[0][0] != 6 or not packets[0][1]:
        raise ParseError("not a public key")
    body = packets[0][1]
    if body[0] == 4:
        return hashlib.sha1(b"\x99" + len(body).to_bytes(2, "big") + body).hexdigest()
    if body[0] == 6:
        return hashlib.sha256(b"\x9b" + len(body).to_bytes(4, "big") + body).hexdigest()
    raise ParseError("unknown key version")


def read_key_file(path: Path) -> str:
    """The fingerprint from a binary key or from a .flatpakrepo / .flatpakref (GPGKey=)."""
    data = path.read_bytes()[: 1024 * 1024]
    found = re.search(rb"^GPGKey=([A-Za-z0-9+/=]+)\s*$", data, re.MULTILINE)
    if found:
        data = base64.b64decode(found.group(1))
    return key_fingerprint(data)


# --- transport ----------------------------------------------------------------------------


@dataclass
class Response:
    status: int  # 0: no answer (network error, timeout)
    headers: dict[str, str] = field(default_factory=dict)  # lower-case names
    body: bytes = b""
    too_big: bool = False
    error: str = ""


# (method "GET" or "HEAD", address, most bytes to read) -> Response. Never raises.
Transport = Callable[[str, str, int], Response]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # a redirect is an answer to report, not an address to follow


def http_transport(method: str, url: str, limit: int) -> Response:
    """The real transport: urllib, GET or HEAD only, no redirects, a size cap."""
    if method not in ("GET", "HEAD"):
        raise ValueError("read-only transport")
    opener = urllib.request.build_opener(_NoRedirect)
    request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT})
    try:
        with opener.open(request, timeout=TIMEOUT) as answer:
            headers = {k.lower(): v for k, v in answer.headers.items()}
            body = answer.read(limit + 1) if method == "GET" else b""
            return Response(answer.status, headers, body[:limit], len(body) > limit)
    except urllib.error.HTTPError as exc:
        headers = {k.lower(): v for k, v in (exc.headers or {}).items()}
        return Response(exc.code, headers)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return Response(0, error=type(exc).__name__)


# --- the check ------------------------------------------------------------------------------


def shown(value: object, limit: int = MAX_SHOWN) -> str:
    """A server value for the output: one line, controls escaped, cut."""
    text = value if isinstance(value, str) else repr(value)
    out = []
    for ch in text[: limit * 2]:
        code = ord(ch)
        if (
            code < 0x20
            or 0x7F <= code < 0xA0
            or ch in "\u2028\u2029\u200e\u200f"
            or (0x202A <= code <= 0x202E or 0x2066 <= code <= 0x2069 or code == 0xFEFF)
        ):
            out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}")
        else:
            out.append(ch)
    text = "".join(out)
    return text if len(text) <= limit else text[: limit - 3] + "..."


@dataclass
class Finding:
    level: str
    code: str
    message: str


@dataclass
class Report:
    url: str
    findings: list[Finding] = field(default_factory=list)
    refs: int = 0
    sampled: int = 0
    present: int = 0
    missing: list[str] = field(default_factory=list)
    signed: bool = False
    indexed: bool = False
    summary_time: int | None = None
    unreachable: bool = False

    def add(self, level: str, code: str, message: str) -> None:
        self.findings.append(Finding(level, code, message))

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.level == ERROR]

    @property
    def warnings(self) -> list[Finding]:
        return [f for f in self.findings if f.level == WARNING]

    def exit_code(self) -> int:
        return EXIT_BROKEN if self.errors else EXIT_WHOLE

    def line(self) -> str:
        """One line for the Kuma push message."""
        when = (
            datetime.fromtimestamp(self.summary_time, UTC).strftime("%Y-%m-%d %H:%M UTC")
            if self.summary_time
            else "unknown"
        )
        facts = (
            f"{self.refs} refs, {self.present} of {self.sampled} sampled objects present, "
            f"{'signed' if self.signed else 'not signed'}, summary {when}"
        )
        if self.unreachable:
            return f"FAIL flatpak repo not checked: {shown(self.errors[0].message, 120)}"
        if self.errors:
            first = shown(self.errors[0].message, 120)
            return f"FAIL flatpak repo not whole: {len(self.errors)} errors ({first}); {facts}"
        return f"OK flatpak repo whole: {facts}"

    def details(self) -> str:
        lines = [
            f"repository: {shown(self.url)}",
            (
                f"refs: {self.refs}; sampled objects: {self.sampled}; present: {self.present}; "
                f"missing: {len(self.missing)}"
            ),
            (
                f"signed: {'yes' if self.signed else 'no'}; summary.idx: "
                f"{'yes' if self.indexed else 'no'}"
            ),
        ]
        for f in self.findings[:MAX_FINDINGS_SHOWN]:
            lines.append(f"{f.level}: [{f.code}] {f.message}")
        if len(self.findings) > MAX_FINDINGS_SHOWN:
            lines.append(f"... and {len(self.findings) - MAX_FINDINGS_SHOWN} more")
        lines.append(f"{len(self.errors)} errors, {len(self.warnings)} warnings")
        return "\n".join(lines) + "\n"

    def as_json(self) -> str:
        data = {
            "url": self.url,
            "whole": self.exit_code() == EXIT_WHOLE,
            "exit": self.exit_code(),
            "refs": self.refs,
            "sampled": self.sampled,
            "present": self.present,
            "missing": self.missing,
            "signed": self.signed,
            "summary_idx": self.indexed,
            "summary_time": self.summary_time,
            "findings": [f.__dict__ for f in self.findings],
        }
        return json.dumps(data, ensure_ascii=True, indent=2) + "\n"


def check_url(url: str) -> str:
    """An https:// address of a repository folder, without credentials, query or fragment."""
    if any(c.isspace() or ord(c) < 0x20 for c in url):
        raise ValueError("the address has a space or a control character")
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("the address must start with https://")
    if parts.username or parts.password or "@" in parts.netloc:
        raise ValueError("the address may not hold a user name or password")
    if parts.query or parts.fragment:
        raise ValueError("the address may not have ?query or #fragment")
    return url if url.endswith("/") else url + "/"


def http_time(headers: dict[str, str]) -> int | None:
    value = headers.get("last-modified")
    if not value:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        return None
    if parsed is None or parsed.tzinfo is None:
        return None
    return int(parsed.timestamp())


def sample(items: list[str], count: int, seed: str) -> list[str]:
    """The same items for the same seed: sorted by a hash, not by chance."""
    ranked = sorted(set(items), key=lambda x: hashlib.sha256((seed + x).encode()).hexdigest())
    return ranked[:count]


class Checker:
    def __init__(
        self,
        url: str,
        transport: Transport = http_transport,
        *,
        sample_size: int = DEFAULT_SAMPLE,
        deep: int = DEFAULT_DEEP,
        key: str | None = None,
        seed: str | None = None,
    ) -> None:
        self.base = check_url(url)
        self.transport = transport
        self.sample_size = sample_size
        self.deep = deep
        self.key = key.lower() if key else None
        self.seed = seed
        self.report = Report(self.base)
        self.object_times: list[tuple[int, str]] = []
        self.commit_times: list[int] = []

    def fetch(self, method: str, rel: str, limit: int) -> Response:
        answer = self.transport(method, self.base + rel, limit)
        if not isinstance(answer, Response):
            return Response(0, error="bad transport answer")
        return answer

    def get(self, rel: str, limit: int, *, needed: bool = True) -> bytes | None:
        """The body of a file, or None with a finding (when ``needed``)."""
        answer = self.fetch("GET", rel, limit)
        if answer.status == 200 and not answer.too_big:
            return answer.body
        if needed:
            self.report.add(ERROR, "missing" if answer.status == 404 else "fetch",
                            f"{rel}: {self.why(answer, limit)}")  # fmt: skip
        return None

    @staticmethod
    def why(answer: Response, limit: int) -> str:
        if answer.too_big:
            return f"bigger than {limit} bytes"
        if answer.status == 0:
            return f"no answer ({shown(answer.error, 40) or 'network error'})"
        if 300 <= answer.status < 400:
            return f"HTTP {answer.status}: a redirect (not followed)"
        return f"HTTP {answer.status}"

    def run(self) -> Report:
        r = self.report
        first = self.fetch("GET", "summary", MAX_SUMMARY)
        if first.status == 0:
            r.unreachable = True
            r.add(ERROR, "unreachable", f"summary: {self.why(first, MAX_SUMMARY)}")
            return r
        if first.status != 200 or first.too_big:
            r.add(ERROR, "summary", f"summary: {self.why(first, MAX_SUMMARY)}")
            return r
        summary_bytes = first.body
        try:
            refs, meta = self.read_summary(summary_bytes, "summary")
        except ParseError as exc:
            r.add(ERROR, "summary", f"summary is not an OSTree summary: {shown(str(exc), 80)}")
            return r
        r.refs = len(refs)
        modified = be64(meta.get("ostree.summary.last-modified", ("", None))[1])
        r.summary_time = modified or http_time(first.headers)
        summary_http = http_time(first.headers)
        self.check_config(meta)
        self.check_signature("summary", modified)
        self.check_index(refs, modified)
        self.check_objects(refs, meta, summary_bytes)
        self.check_times(refs, modified, summary_http)
        return r

    def read_summary(
        self, data: bytes, name: str
    ) -> tuple[dict[str, tuple[str, dict]], dict[str, tuple[str, object]]]:
        """{ref: (commit hex, metadata)}, summary metadata."""
        refs_in, meta_in = unpack(SUMMARY_TYPE, data)  # type: ignore[misc]
        if len(refs_in) > MAX_REFS:
            raise ParseError(f"more than {MAX_REFS} refs")
        refs: dict[str, tuple[str, dict]] = {}
        for ref, (_size, csum, ref_meta) in refs_in:
            hexsum = checksum_hex(csum)
            if hexsum is None:
                self.report.add(ERROR, "summary", f"{name}: ref {shown(ref)} has no 32-byte commit")
                continue
            if ref in refs:
                self.report.add(WARNING, "summary", f"{name}: ref {shown(ref)} is listed twice")
                continue
            refs[ref] = (hexsum, vardict(ref_meta))
        return refs, vardict(meta_in)

    def check_config(self, meta: dict[str, tuple[str, object]]) -> None:
        data = self.get("config", MAX_CONFIG)
        if data is None:
            return
        parser = configparser.ConfigParser(interpolation=None, strict=False)
        try:
            parser.read_string(data.decode("utf-8"))
            mode = parser.get("core", "mode", fallback="")
        except (UnicodeDecodeError, configparser.Error):
            self.report.add(ERROR, "config", "config is not an OSTree key file")
            return
        if mode not in ("archive-z2", "archive"):
            self.report.add(ERROR, "config",
                            f"config: mode {shown(mode) or '(none)'} is not archive-z2")  # fmt: skip
        stated = meta.get("ostree.summary.mode", ("", None))[1]
        if isinstance(stated, str) and mode and stated != mode:
            self.report.add(WARNING, "config",
                            f"summary says mode {shown(stated)}, config says {shown(mode)}")  # fmt: skip

    def check_signature(self, name: str, modified: int | None) -> bool:
        raw = self.get(f"{name}.sig", MAX_SIG)
        if raw is None:
            return False
        try:
            sigs = vardict(unpack(SIG_TYPE, raw)).get("ostree.gpgsigs")
            if sigs is None or sigs[0] != "aay" or not sigs[1]:
                raise ParseError("no ostree.gpgsigs")
            found = [read_signature(bytes(s)) for s in sigs[1]]  # type: ignore[union-attr]
        except ParseError as exc:
            self.report.add(ERROR, "signature", f"{name}.sig: {shown(str(exc), 80)}")
            return False
        if name == "summary":
            self.report.signed = True
        newest = max((s.created or 0 for s in found), default=0)
        if modified and newest and newest + SIG_SLACK < modified:
            self.report.add(ERROR, "signature",
                            f"{name}.sig was made before {name} was written: an old copy?")  # fmt: skip
        if self.key:
            issuers = {s.issuer for s in found if s.issuer}
            if not any(self.key.endswith(i) for i in issuers):
                self.report.add(ERROR, "signature",
                                f"{name}.sig is not made by the given key")  # fmt: skip
        return True

    def check_index(self, refs: dict[str, tuple[str, dict]], modified: int | None) -> None:
        r = self.report
        answer = self.fetch("GET", "summary.idx", MAX_SUMMARY)
        if answer.status == 404:
            r.add(WARNING, "index", "no summary.idx: Flatpak 1.9+ then reads the old summary")
            return
        if answer.status != 200 or answer.too_big:
            r.add(ERROR, "index", f"summary.idx: {self.why(answer, MAX_SUMMARY)}")
            return
        r.indexed = True
        try:
            subs, _meta = unpack(INDEX_TYPE, answer.body)  # type: ignore[misc]
        except ParseError as exc:
            r.add(ERROR, "index", f"summary.idx is not a Flatpak index: {shown(str(exc), 80)}")
            return
        self.check_signature("summary.idx", modified)
        if len(subs) > MAX_SUBSUMMARIES:
            r.add(
                WARNING, "index", f"more than {MAX_SUBSUMMARIES} sub-summaries: the rest unchecked"
            )
        for name, (digest, _history, _sub_meta) in subs[:MAX_SUBSUMMARIES]:
            hexsum = checksum_hex(digest)
            if hexsum is None:
                r.add(ERROR, "index", f"summary.idx: {shown(name)} has no 32-byte digest")
                continue
            rel = f"summaries/{hexsum}.gz"
            packed = self.get(rel, MAX_SUMMARY)
            if packed is None:
                continue
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(packed)) as fh:
                    data = fh.read(MAX_SUMMARY + 1)
            except (OSError, EOFError, zlib.error):
                r.add(ERROR, "index", f"{rel} is not gzip")
                continue
            if len(data) > MAX_SUMMARY:
                r.add(ERROR, "index", f"{rel}: bigger than {MAX_SUMMARY} bytes unpacked")
                continue
            if hashlib.sha256(data).hexdigest() != hexsum:
                r.add(WARNING, "index", f"{rel}: its SHA-256 is not the name it has")
            try:
                sub_refs, _ = self.read_summary(data, rel)
            except ParseError as exc:
                r.add(ERROR, "index", f"{rel} is not a summary: {shown(str(exc), 80)}")
                continue
            for ref, (commit, _m) in sorted(sub_refs.items()):
                if ref not in refs:
                    r.add(WARNING, "index", f"{rel}: ref {shown(ref)} is not in summary")
                elif refs[ref][0] != commit:
                    r.add(ERROR, "stale",
                          f"ref {shown(ref)}: summary.idx and summary name other commits "
                          "(an old cached copy of one of them?)")  # fmt: skip

    def check_objects(
        self, refs: dict[str, tuple[str, dict]], meta: dict[str, tuple[str, object]], raw: bytes
    ) -> None:
        r = self.report
        seed = self.seed or hashlib.sha256(raw).hexdigest()
        wanted = [object_path(commit, "commit") for commit, _m in refs.values()]
        deltas = meta.get("ostree.static-deltas", ("", None))
        if deltas[0] == "a{sv}" and isinstance(deltas[1], list):
            for name, _value in deltas[1]:
                path = delta_path(name) if isinstance(name, str) else None
                if path is None:
                    r.add(WARNING, "delta", f"static delta {shown(name)} has a bad name")
                else:
                    wanted.append(path)
        chosen = sample(wanted, self.sample_size, seed)
        by_commit = {object_path(c, "commit"): (ref, c) for ref, (c, _m) in refs.items()}
        deep_left = self.deep
        for rel in chosen:
            if not self.head(rel):
                continue
            if rel in by_commit:
                ref, commit = by_commit[rel]
                self.check_ref_file(ref, commit)
                if deep_left > 0:
                    deep_left -= 1
                    self.check_commit(rel)

    def head(self, rel: str) -> bool:
        r = self.report
        r.sampled += 1
        answer = self.fetch("HEAD", rel, 0)
        if answer.status == 200:
            r.present += 1
            when = http_time(answer.headers)
            if when is not None:
                self.object_times.append((when, rel))
            return True
        if answer.status == 404:
            r.missing.append(rel)
            r.add(ERROR, "missing", f"{rel} is missing")
        else:
            r.add(ERROR, "fetch", f"{rel}: {self.why(answer, 0)}")
        return False

    def check_ref_file(self, ref: str, commit: str) -> None:
        if not REF_NAME.match(ref) or ".." in ref.split("/"):
            self.report.add(WARNING, "ref", f"ref {shown(ref)}: an odd name, refs/heads not read")
            return
        rel = "refs/heads/" + "/".join(urllib.parse.quote(p, safe="") for p in ref.split("/"))
        answer = self.fetch("GET", rel, MAX_REF_FILE)
        if answer.status == 404:
            self.report.add(WARNING, "ref", f"{rel} is missing (Flatpak reads the summary)")
            return
        if answer.status != 200 or answer.too_big:
            self.report.add(ERROR, "ref", f"{rel}: {self.why(answer, MAX_REF_FILE)}")
            return
        served = answer.body.decode("ascii", "replace").strip()
        if served != commit:
            self.report.add(ERROR, "stale",
                            f"{rel} names another commit than summary (an old cached copy?)")  # fmt: skip

    def check_commit(self, rel: str) -> None:
        data = self.get(rel, MAX_COMMIT)
        if data is None:
            return
        try:
            fields = unpack(COMMIT_TYPE, data)
            tree, dirmeta = checksum_hex(fields[6]), checksum_hex(fields[7])  # type: ignore[index]
            stamp = be64(fields[5])  # type: ignore[index]
        except ParseError as exc:
            self.report.add(ERROR, "commit", f"{rel} is not a commit: {shown(str(exc), 80)}")
            return
        if tree is None or dirmeta is None:
            self.report.add(ERROR, "commit", f"{rel} has no root tree")
            return
        if stamp:
            self.commit_times.append(stamp)
        self.head(object_path(tree, "dirtree"))
        self.head(object_path(dirmeta, "dirmeta"))

    def check_times(
        self, refs: dict[str, tuple[str, dict]], modified: int | None, summary_http: int | None
    ) -> None:
        r = self.report
        if summary_http is not None and self.object_times:
            newest, rel = max(self.object_times)
            if newest > summary_http + CLOCK_SLACK:
                r.add(ERROR, "order",
                      f"{rel} was uploaded after summary: the summary was not uploaded last")  # fmt: skip
        elif summary_http is None:
            r.add(WARNING, "order", "the server gives no Last-Modified: upload order unchecked")
        stamps = [be64(m.get("ostree.commit.timestamp", ("", None))[1]) for _c, m in refs.values()]
        stamps += self.commit_times
        stamps = [s for s in stamps if s]
        if modified and stamps and max(stamps) > modified + CLOCK_SLACK:
            r.add(ERROR, "order", "a commit is newer than ostree.summary.last-modified")
        if not modified:
            r.add(WARNING, "order", "summary has no ostree.summary.last-modified")


# --- a made-up repository (self-check and tests) -------------------------------------------


def fake_repository(
    refs: dict[str, str] | None = None, *, when: int = 1_900_000_000, signed: bool = True
) -> dict[str, bytes]:
    """Files of a small archive-z2 repository with made-up commits: path → bytes."""
    refs = refs or {
        "app/org.example.Demo/x86_64/stable": hashlib.sha256(b"demo").hexdigest(),
        "runtime/org.example.Demo.Locale/x86_64/stable": hashlib.sha256(b"locale").hexdigest(),
    }
    files: dict[str, bytes] = {"config": b"[core]\nrepo_version=1\nmode=archive-z2\n"}
    summary_refs = []
    for n, (ref, commit) in enumerate(sorted(refs.items())):
        tree = hashlib.sha256(f"tree{n}".encode()).hexdigest()
        meta = hashlib.sha256(f"meta{n}".encode()).hexdigest()
        stamp = be64(when - 60)
        commit_value = ([], b"", [], "made up", "", stamp, bytes.fromhex(tree),
                        bytes.fromhex(meta))  # fmt: skip
        files[object_path(commit, "commit")] = pack(COMMIT_TYPE, commit_value)
        files[object_path(tree, "dirtree")] = b"tree"
        files[object_path(meta, "dirmeta")] = b"meta"
        files["refs/heads/" + ref] = commit.encode() + b"\n"
        summary_refs.append(
            (ref, (1000 + n, bytes.fromhex(commit), [("ostree.commit.timestamp", ("t", stamp))]))
        )
    meta_items = [
        ("ostree.summary.last-modified", ("t", be64(when))),
        ("ostree.summary.mode", ("s", "archive-z2")),
    ]
    summary = pack(SUMMARY_TYPE, (summary_refs, meta_items))
    files["summary"] = summary
    digest = hashlib.sha256(summary).hexdigest()
    files[f"summaries/{digest}.gz"] = gzip.compress(summary, mtime=0)
    files["summary.idx"] = pack(INDEX_TYPE, ([("x86_64", (bytes.fromhex(digest), [], []))], []))
    if signed:
        sig = fake_signature(when + 1)
        for name in ("summary.sig", "summary.idx.sig"):
            files[name] = pack(SIG_TYPE, [("ostree.gpgsigs", ("aay", [sig]))])
    return files


def fake_signature(created: int, issuer: bytes = b"\x11" * 20) -> bytes:
    """A v4 signature packet with a creation time and an issuer, no real signature."""
    hashed = bytes([5, 2]) + created.to_bytes(4, "big") + bytes([22, 33, 4]) + issuer
    body = bytes([4, 0, 22, 8]) + len(hashed).to_bytes(2, "big") + hashed + b"\x00\x00"
    body += b"\x00\x00" + b"\x00\x08" + b"\x00"
    return bytes([0xC2, len(body)]) + body


def fake_transport(
    files: dict[str, bytes], base: str, times: dict[str, int] | None = None
) -> Transport:
    """Serves ``files`` under ``base``; GET and HEAD only, like the real one."""

    def answer(method: str, url: str, limit: int) -> Response:
        if method not in ("GET", "HEAD"):
            raise ValueError("read-only transport")
        rel = url[len(base) :] if url.startswith(base) else None
        if rel is None or rel not in files:
            return Response(404)
        stamp = (times or {}).get(rel, 1_800_000_000)
        headers = {"last-modified": email.utils.formatdate(stamp, usegmt=True)}
        body = files[rel] if method == "GET" else b""
        return Response(200, headers, body[:limit], len(body) > limit)

    return answer


def uploader_problems(root: Path = ROOT) -> list[str]:
    """``LAST`` of the uploader must end with the summary files, ``summary`` the very last."""
    try:
        with open(root / UPLOADER, "rb") as fh:
            data = fh.read(MAX_SOURCE + 1)
    except OSError:
        return [f"{UPLOADER}: cannot be read"]
    if len(data) > MAX_SOURCE:
        return [f"{UPLOADER}: bigger than {MAX_SOURCE} bytes"]
    try:
        tree = ast.parse(data.decode("utf-8"))
    except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError, MemoryError):
        return [f"{UPLOADER}: not readable Python"]
    last = None
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "LAST" for t in node.targets)
            and isinstance(node.value, (ast.Tuple, ast.List))
        ):
            last = [e.value for e in node.value.elts if isinstance(e, ast.Constant)]
    if last is None:
        return [f"{UPLOADER}: no LAST tuple (the files uploaded at the very end)"]
    problems = []
    if not last or last[-1] != "summary":
        problems.append(f"{UPLOADER}: LAST does not end with summary")
    missing = [name for name in SUMMARY_FILES if name not in last]
    if missing:
        problems.append(f"{UPLOADER}: LAST lacks {', '.join(missing)}")
    return problems


def self_check() -> int:
    """No address: the uploader's order, then the made-up repository, whole and broken."""
    base = "https://repo.example.org/repo/"
    files = fake_repository()
    problems = uploader_problems()
    whole = Checker(base, fake_transport(files, base)).run()
    if whole.exit_code() != EXIT_WHOLE:
        problems.append("the made-up whole repository is reported broken")
    broken = dict(files)
    del broken[next(k for k in sorted(broken) if k.endswith(".commit"))]
    if Checker(base, fake_transport(broken, base)).run().exit_code() != EXIT_BROKEN:
        problems.append("a missing commit object is not found")
    for p in problems:
        print(f"check_flatpak_repo: {p}", file=sys.stderr)
    print(
        f"check_flatpak_repo, no address (uploader order, self-check): {len(problems)} errors, 0 warnings"
    )
    return 1 if problems else 0


# --- command line ---------------------------------------------------------------------------

USAGE = (
    "usage: python3 tools/check_flatpak_repo.py [URL] [--sample N] [--deep N] [--key FILE] "
    "[--seed TEXT] [--json]"
)


def parse_args(argv: list[str]) -> dict[str, object] | str:
    args: dict[str, object] = {"url": None, "sample": DEFAULT_SAMPLE, "deep": DEFAULT_DEEP,
                               "key": None, "seed": None, "json": False}  # fmt: skip
    it = iter(argv)
    for arg in it:
        if arg == "--json":
            args["json"] = True
        elif arg in ("--sample", "--deep", "--key", "--seed"):
            value = next(it, None)
            if value is None:
                return f"{arg} needs a value"
            if arg in ("--sample", "--deep"):
                if not value.isdigit() or int(value) > MAX_SAMPLE:
                    return f"{arg} needs a whole number from 0 to {MAX_SAMPLE}"
                args[arg[2:]] = int(value)
            else:
                args[arg[2:]] = value
        elif arg.startswith("-"):
            return f"unknown argument: {shown(arg, 60)}"
        elif args["url"] is None:
            args["url"] = arg
        else:
            return "only one URL"
    return args


def main(argv: list[str] | None = None, transport: Transport = http_transport) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    if isinstance(args, str):
        print(f"{args}\n{USAGE}", file=sys.stderr)
        return EXIT_USAGE
    if args["url"] is None:
        return self_check()
    key = None
    if args["key"]:
        try:
            key = read_key_file(Path(str(args["key"])))
        except (OSError, ParseError, ValueError) as exc:
            print(f"cannot read the key: {shown(str(exc), 80)}", file=sys.stderr)
            return EXIT_USAGE
    try:
        checker = Checker(
            str(args["url"]),
            transport,
            sample_size=int(str(args["sample"])),
            deep=int(str(args["deep"])),
            key=key,
            seed=str(args["seed"]) if args["seed"] else None,
        )
    except ValueError as exc:
        print(f"{exc}\n{USAGE}", file=sys.stderr)
        return EXIT_USAGE
    report = checker.run()
    print(report.line())
    sys.stderr.write(report.as_json() if args["json"] else report.details())
    return report.exit_code()


if __name__ == "__main__":
    sys.exit(main())
