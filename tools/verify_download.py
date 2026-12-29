#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check a downloaded Vilna image against its SHA-256 and explain the result in uk, en or es.

What the release looks like (docs/adr/0028-image-downloads.md): a release of the image is
published with a `SHA256SUMS` file in the format of coreutils `sha256sum`
(`<hex>  <filename>` or `<hex> *<filename>`) and a detached GPG signature
`SHA256SUMS.asc` made with the "Vilna Release" key. Test builds on OBS have a
`<image>.sha256` file next to the image, and the Gloxi release has
`gloxi.flatpak.sha256`; both are written by `sha256sum` too. This tool reads those files.
It also reads a structured manifest in JSON or TOML (entries with `sha256`, a file name
and optionally `size`), for example the pinned bundles in image/tinta-bundles.toml.

Usage:
  verify_download.py IMAGE --sha256 HEX
  verify_download.py IMAGE --sums SHA256SUMS [--name NAME]
  verify_download.py IMAGE --manifest manifest.json|manifest.toml [--name NAME]
  verify_download.py IMAGE SHA256SUMS            (the kind is detected from the content)

The image is read in chunks of 1 MiB, so an ISO of several GB needs constant memory.
Checksum lists and manifests are untrusted: only regular files are read (no symbolic
links, no FIFOs, no devices), with limits on size, lines, entries and nesting. File names
in a list are only compared with the name of the image; they are never opened, so
"../" in a list cannot reach another file.

The tool only reads. It uses no network, needs no root and checks no signature: it says
what a signature of the checksum list would prove and how to check it with gpg.

Switched off by default: it runs only with VILNA_VERIFY_DOWNLOAD=1 or --enable.
Exit codes: 0 the image matches; 1 it does not (SHA-256 differs, size differs, the image
is not listed, or the entry for it is not a valid SHA-256); 2 switched off, wrong call,
or an input cannot be read or parsed.
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import hmac
import json
import os
import re
import stat
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

sys.dont_write_bytecode = True

ENABLE_ENV = "VILNA_VERIFY_DOWNLOAD"
LANGUAGES = ("uk", "en", "es")

CHUNK = 1024 * 1024  # bytes read from the image at a time
MAX_LIST_FILE = 1024 * 1024  # bytes of a checksum list or manifest
MAX_LINE = 4096  # characters in one line of a checksum list
MAX_ENTRIES = 10_000  # entries in one list or manifest
MAX_DEPTH = 16  # nesting of arrays and tables in a manifest
MAX_NAME = 255  # bytes of one file name

HEX64 = re.compile(r"[0-9a-fA-F]{64}")
BSD_LINE = re.compile(r"SHA256 \((.*)\) = ([0-9a-fA-F]{64})")

OK = "ok"
MISMATCH = "mismatch"
SIZE_MISMATCH = "size_mismatch"
NOT_FOUND = "not_found"
INVALID_ENTRY = "invalid_entry"


class InputError(Exception):
    """The input cannot be read or parsed; the tool exits 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


@dataclass
class Entry:
    """One expected file: its name (None if the list gives none), hash and size."""

    name: str | None
    sha256: str | None  # lowercase hex, or None when the entry is not a valid SHA-256
    size: int | None = None
    raw: str = ""
    line: int = 0


@dataclass
class Listing:
    kind: str  # "sha256", "sums", "json" or "toml"
    entries: list[Entry] = field(default_factory=list)
    problems: list[tuple[int, str]] = field(default_factory=list)  # (line, text)


# --- safe reading ------------------------------------------------------------------------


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


def open_regular(path: str) -> tuple[int, os.stat_result]:
    """Open a regular file without following a link or blocking on a FIFO."""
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
            os.close(fd)
            raise InputError("not_regular", path=path)
    except OSError as e:
        os.close(fd)
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    return fd, st


def read_small(path: str, limit: int = MAX_LIST_FILE) -> bytes:
    """Read a whole small regular file (a checksum list or manifest), bounded."""
    fd, st = open_regular(path)
    try:
        if st.st_size > limit:
            raise InputError("too_big", path=path, limit=limit)
        chunks: list[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 64 * 1024)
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


def hash_stream(path: str) -> tuple[str, int]:
    """SHA-256 and size of the image, read in chunks of CHUNK bytes (constant memory)."""
    fd, _st = open_regular(path)
    digest = hashlib.sha256()
    size = 0
    try:
        while True:
            chunk = os.read(fd, CHUNK)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
    except OSError as e:
        raise InputError("cannot_read", path=path, why=type(e).__name__) from None
    finally:
        os.close(fd)
    return digest.hexdigest(), size


# --- names -------------------------------------------------------------------------------


def check_listed_name(name: str, where: str, line: int = 0) -> str:
    """A file name from a list must be a plain name: no folders, no '..', no NUL.

    A backslash is allowed: on Linux it is an ordinary character of a file name, and the
    name is only compared, never opened.
    """
    if (
        not name
        or name in (".", "..")
        or "/" in name
        or "\x00" in name
        or len(name.encode("utf-8", "surrogatepass")) > MAX_NAME
    ):
        raise InputError("bad_name", path=where, line=line, name=name)
    return name


def unescape_sums_name(name: str) -> str:
    """Undo the escapes coreutils writes for names with '\\', newline or CR."""
    out: list[str] = []
    i = 0
    while i < len(name):
        ch = name[i]
        if ch == "\\" and i + 1 < len(name):
            nxt = name[i + 1]
            out.append({"\\": "\\", "n": "\n", "r": "\r"}.get(nxt, nxt))
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


# --- checksum lists (sha256sum format) ---------------------------------------------------


def parse_sums(text: str, where: str) -> Listing:
    listing = Listing(kind="sums")
    lines = text.split("\n")
    if len(lines) > MAX_ENTRIES + 1:
        raise InputError("too_many", path=where, limit=MAX_ENTRIES)
    for number, raw in enumerate(lines, 1):
        line = raw[:-1] if raw.endswith("\r") else raw
        if not line.strip():
            continue
        if len(line) > MAX_LINE:
            raise InputError("line_long", path=where, line=number, limit=MAX_LINE)
        escaped = line.startswith("\\")
        body = line[1:] if escaped else line
        entry: Entry | None = None
        bsd = BSD_LINE.fullmatch(body)
        if bsd and not escaped:
            entry = Entry(bsd.group(1), bsd.group(2).lower(), raw=line, line=number)
        elif HEX64.fullmatch(body.strip()) and " " not in body.strip():
            # A bare hash, as some ".sha256" files have.
            entry = Entry(None, body.strip().lower(), raw=line, line=number)
        elif len(body) > 66 and body[64] == " " and body[65] in " *":
            digest, name = body[:64], body[66:]
            if escaped:
                name = unescape_sums_name(name)
            if HEX64.fullmatch(digest):
                entry = Entry(name, digest.lower(), raw=line, line=number)
            else:
                entry = Entry(name, None, raw=line, line=number)
        if entry is None:
            listing.problems.append((number, line))
            continue
        if entry.name is not None:
            check_listed_name(entry.name, where, number)
        listing.entries.append(entry)
        if len(listing.entries) + len(listing.problems) > MAX_ENTRIES:
            raise InputError("too_many", path=where, limit=MAX_ENTRIES)
    if not listing.entries and not listing.problems:
        raise InputError("empty_list", path=where)
    check_duplicates(listing, where)
    return listing


def check_duplicates(listing: Listing, where: str) -> None:
    seen: dict[str | None, Entry] = {}
    for entry in listing.entries:
        if entry.name in seen:
            raise InputError("duplicate", path=where, name=entry.name or "", line=entry.line)
        seen[entry.name] = entry


# --- manifests (JSON / TOML) -------------------------------------------------------------

LIST_KEYS = ("files", "images", "artifacts", "downloads", "bundle", "releases", "entries")
NAME_KEYS = ("file", "filename", "name", "path")


def nesting_depth(text: str, toml: bool) -> int:
    """Deepest nesting of [ ] and { } outside strings; a cheap guard before parsing."""
    depth = best = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if toml and ch == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if ch in "\"'":
            triple = text[i : i + 3] in ('"""', "'''")
            if triple:
                end = text.find(ch * 3, i + 3)
                i = n if end < 0 else end + 3
                continue
            j = i + 1
            while j < n:
                if not toml and text[j] == "\\" or (toml and ch == '"' and text[j] == "\\"):
                    j += 2
                    continue
                if text[j] == ch:
                    break
                if text[j] == "\n" and not triple:
                    break
                j += 1
            i = j + 1
            continue
        if ch in "[{":
            depth += 1
            best = max(best, depth)
            if best > MAX_DEPTH:
                return best
        elif ch in "]}":
            depth = max(0, depth - 1)
        i += 1
    return best


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise InputError("duplicate_key", dup=key)
        out[key] = value
    return out


def _entry_from_table(table: Mapping[str, Any], name: str | None, where: str) -> Entry:
    for key in NAME_KEYS:
        if key in table:
            value = table[key]
            if not isinstance(value, str):
                raise InputError("bad_field", path=where, field=key)
            name = value
            break
    if name is not None:
        check_listed_name(name, where)
    digest: str | None = None
    if "sha256" in table:
        value = table["sha256"]
        if not isinstance(value, str):
            raise InputError("bad_field", path=where, field="sha256")
        digest = value.strip().lower() if HEX64.fullmatch(value.strip()) else None
    size: int | None = None
    for key in ("size", "size_bytes", "bytes"):
        if key in table:
            value = table[key]
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise InputError("bad_field", path=where, field=key)
            size = value
            break
    raw = "" if digest else str(table.get("sha256", ""))
    return Entry(name, digest, size, raw=raw)


def entries_from_data(data: Any, where: str) -> list[Entry]:
    entries: list[Entry] = []
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                raise InputError("bad_manifest", path=where)
            entries.append(_entry_from_table(item, None, where))
    elif isinstance(data, dict):
        lists = [k for k in LIST_KEYS if k in data]
        if lists:
            for key in lists:
                items = data[key]
                if isinstance(items, dict):
                    items = [items]
                if not isinstance(items, list):
                    raise InputError("bad_manifest", path=where)
                for item in items:
                    if not isinstance(item, dict):
                        raise InputError("bad_manifest", path=where)
                    entries.append(_entry_from_table(item, None, where))
        elif "sha256" in data:
            entries.append(_entry_from_table(data, None, where))
        else:
            # A table of name -> hash or name -> {sha256, size}.
            for key, value in data.items():
                if isinstance(value, str):
                    check_listed_name(key, where)
                    digest = value.strip().lower() if HEX64.fullmatch(value.strip()) else None
                    entries.append(Entry(key, digest, raw="" if digest else value))
                elif isinstance(value, dict):
                    entries.append(_entry_from_table(value, key, where))
                else:
                    raise InputError("bad_manifest", path=where)
    else:
        raise InputError("bad_manifest", path=where)
    if not entries:
        raise InputError("empty_list", path=where)
    if len(entries) > MAX_ENTRIES:
        raise InputError("too_many", path=where, limit=MAX_ENTRIES)
    return entries


def parse_manifest(data: bytes, where: str, kind: str | None) -> Listing:
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=where) from None
    if text.startswith("\ufeff"):
        text = text[1:]
    if kind is None:
        stripped = text.lstrip()
        kind = "json" if stripped[:1] in "{[" else "toml"
    if nesting_depth(text, toml=(kind == "toml")) > MAX_DEPTH:
        raise InputError("too_deep", path=where, limit=MAX_DEPTH)
    try:
        if kind == "json":
            parsed = json.loads(text, object_pairs_hook=_no_duplicate_keys)
        else:
            parsed = tomllib.loads(text)
    except InputError as e:
        e.params.setdefault("path", where)
        raise
    except (ValueError, RecursionError, tomllib.TOMLDecodeError):
        raise InputError("bad_syntax", path=where, kind=kind.upper()) from None
    listing = Listing(kind=kind, entries=entries_from_data(parsed, where))
    check_duplicates(listing, where)
    return listing


def detect_kind(data: bytes, path: str) -> str:
    lower = path.lower()
    if lower.endswith(".json"):
        return "json"
    if lower.endswith(".toml"):
        return "toml"
    head = data.lstrip()[:1]
    if head in (b"{", b"["):
        return "json"
    return "sums"


def load_listing(path: str, kind: str | None) -> Listing:
    data = read_small(path)
    if kind is None:
        kind = detect_kind(data, path)
    if kind in ("json", "toml"):
        return parse_manifest(data, path, kind)
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("not_utf8", path=path) from None
    if "\x00" in text:
        raise InputError("not_utf8", path=path)
    return parse_sums(text, path)


# --- matching ----------------------------------------------------------------------------


def select(listing: Listing, wanted: str, where: str) -> Entry | None:
    """The entry for the wanted name, or the only entry when it has no name."""
    named = [e for e in listing.entries if e.name == wanted]
    if named:
        return named[0]
    if len(listing.entries) == 1 and not listing.problems and listing.entries[0].name is None:
        return listing.entries[0]
    # A line that could not be parsed may be the entry of this image.
    for _line, text in listing.problems:
        if wanted in text:
            raise _Invalid(text)
    if listing.problems and not listing.entries:
        raise _Invalid(listing.problems[0][1])
    return None


class _Invalid(Exception):
    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


def verify(image: str, listing: Listing, wanted: str, where: str) -> dict[str, Any]:
    result: dict[str, Any] = {
        "image": image,
        "name": wanted,
        "source": listing.kind,
        "expected_sha256": None,
        "actual_sha256": None,
        "expected_size": None,
        "actual_size": None,
    }
    invalid: str | None = None
    try:
        entry = select(listing, wanted, where)
    except _Invalid as e:
        entry = None
        invalid = e.text
    if entry is None and invalid is None:
        result["status"] = NOT_FOUND
        result["listed"] = [e.name for e in listing.entries if e.name is not None][:20]
        # Still confirm the image can be read, so a missing image is exit 2.
        _digest, size = hash_stream(image)
        result["actual_size"] = size
        return result
    if entry is not None and entry.sha256 is None:
        invalid = entry.raw
    digest, size = hash_stream(image)
    result["actual_sha256"] = digest
    result["actual_size"] = size
    if invalid is not None:
        result["status"] = INVALID_ENTRY
        result["entry"] = invalid
        return result
    assert entry is not None and entry.sha256 is not None
    result["expected_sha256"] = entry.sha256
    result["expected_size"] = entry.size
    if not hmac.compare_digest(digest, entry.sha256):
        result["status"] = MISMATCH
    elif entry.size is not None and entry.size != size:
        result["status"] = SIZE_MISMATCH
    else:
        result["status"] = OK
    return result


# --- messages ----------------------------------------------------------------------------

SIGNATURE = {
    "en": (
        "About signatures: the SHA-256 check shows that the file is exactly the one the"
        " checksum list describes (it was not damaged or changed on the way). It does not"
        " show who made the list: whoever could replace the image could replace the list"
        " next to it. A cryptographic signature of the list (for Vilna releases:"
        ' SHA256SUMS.asc, made with the GPG key "Vilna Release"; other projects use'
        " minisign or cosign) proves that the list comes from the holder of the key."
        " This tool does not check signatures. Check it separately, for example:"
        " gpg --verify SHA256SUMS.asc SHA256SUMS, and compare the key fingerprint with the"
        " one published on the project pages."
    ),
    "uk": (
        "Про підписи: перевірка SHA-256 показує, що файл точно той, який описує список"
        " контрольних сум (його не пошкоджено й не змінено дорогою). Вона не показує, хто"
        " склав список: той, хто міг підмінити образ, міг підмінити й список поруч."
        " Криптографічний підпис списку (для випусків Vilna: SHA256SUMS.asc, зроблений"
        " ключем GPG «Vilna Release»; інші проєкти використовують minisign або cosign)"
        " доводить, що список походить від власника ключа. Ця програма підписів не"
        " перевіряє. Перевірте підпис окремо, наприклад: gpg --verify SHA256SUMS.asc"
        " SHA256SUMS, і звірте відбиток ключа з опублікованим на сторінках проєкту."
    ),
    "es": (
        "Sobre las firmas: la comprobación SHA-256 muestra que el archivo es exactamente el"
        " que describe la lista de sumas (no se dañó ni se cambió por el camino). No muestra"
        " quién hizo la lista: quien pudiera sustituir la imagen podría sustituir también la"
        " lista que la acompaña. Una firma criptográfica de la lista (para las versiones de"
        " Vilna: SHA256SUMS.asc, hecha con la clave GPG «Vilna Release»; otros proyectos usan"
        " minisign o cosign) demuestra que la lista procede del titular de la clave. Esta"
        " herramienta no comprueba firmas. Compruébela aparte, por ejemplo:"
        " gpg --verify SHA256SUMS.asc SHA256SUMS, y compare la huella de la clave con la"
        " publicada en las páginas del proyecto."
    ),
}

TEXT = {
    "en": {
        OK: "OK: {name} matches the expected SHA-256. The download is complete and unchanged.",
        MISMATCH: (
            "MISMATCH: {name} does not match the expected SHA-256. The file is damaged or was"
            " changed. Do not boot or install it; download it again."
        ),
        SIZE_MISMATCH: (
            "SIZE MISMATCH: {name} has the expected SHA-256 but its size is {actual_size} bytes,"
            " not {expected_size}. Do not boot or install it; download it again."
        ),
        NOT_FOUND: (
            "NOT FOUND: {name} is not listed in {source_name}. Check the file name, or give the"
            " name as it appears in the list with --name."
        ),
        INVALID_ENTRY: (
            "INVALID ENTRY: the entry for {name} in {source_name} is not a valid SHA-256"
            " (64 hexadecimal characters). The image cannot be verified with it."
        ),
        "expected": "expected SHA-256: {expected_sha256}",
        "actual": "actual SHA-256:   {actual_sha256}",
        "size": "size: {actual_size} bytes",
        "listed": "listed files: {listed}",
    },
    "uk": {
        OK: "ГАРАЗД: {name} збігається з очікуваним SHA-256. Завантаження ціле й незмінене.",
        MISMATCH: (
            "НЕ ЗБІГАЄТЬСЯ: {name} не збігається з очікуваним SHA-256. Файл пошкоджено або"
            " змінено. Не завантажуйте з нього систему й не встановлюйте його; завантажте ще раз."
        ),
        SIZE_MISMATCH: (
            "РОЗМІР НЕ ЗБІГАЄТЬСЯ: {name} має очікуваний SHA-256, але його розмір"
            " {actual_size} байтів, а не {expected_size}. Не завантажуйте з нього систему й не"
            " встановлюйте його; завантажте ще раз."
        ),
        NOT_FOUND: (
            "НЕ ЗНАЙДЕНО: {name} немає у списку {source_name}. Перевірте назву файлу або вкажіть"
            " назву так, як вона записана у списку, через --name."
        ),
        INVALID_ENTRY: (
            "ХИБНИЙ ЗАПИС: запис для {name} у {source_name} не є правильним SHA-256"
            " (64 шістнадцяткові символи). За ним не можна перевірити образ."
        ),
        "expected": "очікуваний SHA-256: {expected_sha256}",
        "actual": "справжній SHA-256:  {actual_sha256}",
        "size": "розмір: {actual_size} байтів",
        "listed": "файли у списку: {listed}",
    },
    "es": {
        OK: (
            "CORRECTO: {name} coincide con el SHA-256 esperado. La descarga está completa"
            " y sin cambios."
        ),
        MISMATCH: (
            "NO COINCIDE: {name} no coincide con el SHA-256 esperado. El archivo está dañado o"
            " fue modificado. No arranque ni instale desde él; descárguelo de nuevo."
        ),
        SIZE_MISMATCH: (
            "EL TAMAÑO NO COINCIDE: {name} tiene el SHA-256 esperado, pero su tamaño es de"
            " {actual_size} bytes, no {expected_size}. No arranque ni instale desde él;"
            " descárguelo de nuevo."
        ),
        NOT_FOUND: (
            "NO ENCONTRADO: {name} no aparece en {source_name}. Compruebe el nombre del archivo"
            " o indique el nombre tal como aparece en la lista con --name."
        ),
        INVALID_ENTRY: (
            "ENTRADA NO VÁLIDA: la entrada de {name} en {source_name} no es un SHA-256 válido"
            " (64 caracteres hexadecimales). No se puede verificar la imagen con ella."
        ),
        "expected": "SHA-256 esperado: {expected_sha256}",
        "actual": "SHA-256 real:     {actual_sha256}",
        "size": "tamaño: {actual_size} bytes",
        "listed": "archivos en la lista: {listed}",
    },
}

ERRORS = {
    "en": {
        "off": "verify_download is off: set {env}=1 or pass --enable",
        "usage": (
            "give the image and exactly one of --sha256, --sums or --manifest"
            " (or the list as the second argument)"
        ),
        "bad_sha256": "--sha256 must be 64 hexadecimal characters",
        "missing": "no such file: {path}",
        "denied": "permission denied: {path}",
        "not_regular": "not a regular file (symbolic link, FIFO, folder or device): {path}",
        "cannot_read": "cannot read {path} ({why})",
        "too_big": "{path} is larger than {limit} bytes",
        "line_long": "{path}: line {line} is longer than {limit} characters",
        "too_many": "{path} has more than {limit} entries",
        "too_deep": "{path} is nested deeper than {limit} levels",
        "not_utf8": "{path} is not UTF-8 text",
        "bad_syntax": "{path} is not valid {kind}",
        "bad_manifest": "{path} is not a manifest of files with SHA-256",
        "bad_field": "{path}: field {field} has the wrong type or value",
        "duplicate_key": "{path}: key {dup} appears twice",
        "duplicate": "{path}: {name} is listed twice (line {line})",
        "bad_name": "{path}: unsafe file name in the list: {name}",
        "empty_list": "{path} has no checksum entries",
    },
    "uk": {
        "off": "verify_download вимкнено: задайте {env}=1 або передайте --enable",
        "usage": (
            "вкажіть образ і рівно одне з --sha256, --sums чи --manifest"
            " (або список другим аргументом)"
        ),
        "bad_sha256": "--sha256 має містити 64 шістнадцяткові символи",
        "missing": "немає файлу: {path}",
        "denied": "доступ заборонено: {path}",
        "not_regular": "не звичайний файл (символьне посилання, FIFO, тека чи пристрій): {path}",
        "cannot_read": "не вдалося прочитати {path} ({why})",
        "too_big": "{path} більший за {limit} байтів",
        "line_long": "{path}: рядок {line} довший за {limit} символів",
        "too_many": "{path} має понад {limit} записів",
        "too_deep": "{path} вкладено глибше ніж на {limit} рівнів",
        "not_utf8": "{path} не є текстом UTF-8",
        "bad_syntax": "{path} не є правильним {kind}",
        "bad_manifest": "{path} не є маніфестом файлів із SHA-256",
        "bad_field": "{path}: поле {field} має хибний тип або значення",
        "duplicate_key": "{path}: ключ {dup} трапляється двічі",
        "duplicate": "{path}: {name} записано двічі (рядок {line})",
        "bad_name": "{path}: небезпечна назва файлу у списку: {name}",
        "empty_list": "{path} не має записів контрольних сум",
    },
    "es": {
        "off": "verify_download está desactivado: defina {env}=1 o pase --enable",
        "usage": (
            "indique la imagen y exactamente uno de --sha256, --sums o --manifest"
            " (o la lista como segundo argumento)"
        ),
        "bad_sha256": "--sha256 debe tener 64 caracteres hexadecimales",
        "missing": "no existe el archivo: {path}",
        "denied": "permiso denegado: {path}",
        "not_regular": (
            "no es un archivo normal (enlace simbólico, FIFO, carpeta o dispositivo): {path}"
        ),
        "cannot_read": "no se puede leer {path} ({why})",
        "too_big": "{path} supera los {limit} bytes",
        "line_long": "{path}: la línea {line} supera los {limit} caracteres",
        "too_many": "{path} tiene más de {limit} entradas",
        "too_deep": "{path} está anidado a más de {limit} niveles",
        "not_utf8": "{path} no es texto UTF-8",
        "bad_syntax": "{path} no es {kind} válido",
        "bad_manifest": "{path} no es un manifiesto de archivos con SHA-256",
        "bad_field": "{path}: el campo {field} tiene un tipo o valor incorrecto",
        "duplicate_key": "{path}: la clave {dup} aparece dos veces",
        "duplicate": "{path}: {name} aparece dos veces (línea {line})",
        "bad_name": "{path}: nombre de archivo no seguro en la lista: {name}",
        "empty_list": "{path} no tiene entradas de sumas de verificación",
    },
}


def _fmt(template: str, params: Mapping[str, Any]) -> str:
    safe = {k: shown(v) for k, v in params.items()}
    try:
        return template.format(**safe)
    except (KeyError, IndexError):
        return template


def render_text(result: Mapping[str, Any], lang: str, source_name: str) -> str:
    t = TEXT[lang]
    params = dict(result)
    params["source_name"] = source_name
    params["listed"] = ", ".join(result.get("listed") or []) or "-"
    lines = [_fmt(t[result["status"]], params)]
    if result.get("expected_sha256"):
        lines.append(_fmt(t["expected"], params))
    if result.get("actual_sha256"):
        lines.append(_fmt(t["actual"], params))
    if result.get("actual_size") is not None:
        lines.append(_fmt(t["size"], params))
    if result["status"] == NOT_FOUND:
        lines.append(_fmt(t["listed"], params))
    lines.append("")
    lines.append(SIGNATURE[lang])
    return "\n".join(shown_line(x) for x in lines) + "\n"


def shown_line(line: str) -> str:
    """Like shown(), but keeps the line as one line and does not cut messages."""
    return shown(line, limit=len(line) + 1)


# --- command line ------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="verify_download.py",
        description=(
            "Check a downloaded image against a SHA-256, a SHA256SUMS file or a JSON/TOML"
            " manifest, and explain the result in uk, en or es. Reads the image in chunks;"
            f" checks no signatures. Switched off unless {ENABLE_ENV}=1 or --enable."
        ),
    )
    p.add_argument("image", nargs="?", metavar="IMAGE")
    p.add_argument("list_file", nargs="?", metavar="LIST", help="SHA256SUMS or manifest")
    p.add_argument("--enable", action="store_true", help="run even if the environment flag is off")
    src = p.add_mutually_exclusive_group()
    src.add_argument("--sha256", metavar="HEX", help="expected SHA-256 of the image")
    src.add_argument("--sums", metavar="FILE", help="SHA256SUMS file (sha256sum format)")
    src.add_argument("--manifest", metavar="FILE", help="JSON or TOML manifest")
    p.add_argument("--name", metavar="NAME", help="name of the image as written in the list")
    p.add_argument("--lang", choices=LANGUAGES, default="en")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def _lang_of(argv: Sequence[str]) -> str:
    lang = "en"
    for i, a in enumerate(argv):
        if a.startswith("--lang="):
            lang = a.split("=", 1)[1]
        elif a == "--lang" and i + 1 < len(argv):
            lang = argv[i + 1]
    return lang if lang in LANGUAGES else "en"


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    argv = list(sys.argv[1:] if argv is None else argv)
    lang = _lang_of(argv)
    as_json = "--json" in argv
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    lang = args.lang
    err = ERRORS[lang]

    def fail(key: str, **params: Any) -> int:
        message = _fmt(err.get(key, key), params)
        if as_json:
            print(
                json.dumps(
                    {
                        "status": "error",
                        "exit": 2,
                        "error": key,
                        "message": message,
                        "language": lang,
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                )
            )
        else:
            print(message, file=sys.stderr)
        return 2

    if not args.enable and not flag_on(env):
        return fail("off", env=ENABLE_ENV)
    if not args.image:
        return fail("usage")
    chosen = [x for x in (args.sha256, args.sums, args.manifest, args.list_file) if x is not None]
    if len(chosen) != 1:
        return fail("usage")

    source_name = "--sha256"
    try:
        if args.sha256 is not None:
            value = args.sha256.strip()
            if not HEX64.fullmatch(value):
                return fail("bad_sha256")
            listing = Listing(kind="sha256", entries=[Entry(None, value.lower())])
        else:
            path = args.sums or args.manifest or args.list_file
            assert path is not None
            source_name = path
            kind = "sums" if args.sums else None
            listing = load_listing(path, kind)
        wanted = args.name if args.name is not None else os.path.basename(args.image)
        if args.name is not None:
            check_listed_name(args.name, "--name")
        result = verify(args.image, listing, wanted, source_name)
    except InputError as e:
        return fail(e.key, **e.params)
    except RecursionError:
        return fail("too_deep", path=source_name, limit=MAX_DEPTH)
    except Exception as e:  # a damaged input must end with exit 2, not a traceback
        return fail("cannot_read", path=source_name, why=type(e).__name__)

    code = 0 if result["status"] == OK else 1
    result["exit"] = code
    result["language"] = lang
    result["signature_checked"] = False
    result["signature_note"] = SIGNATURE[lang]
    t = TEXT[lang]
    params = dict(result)
    params["source_name"] = source_name
    params["listed"] = ", ".join(result.get("listed") or []) or "-"
    result["message"] = _fmt(t[result["status"]], params)
    if as_json:
        print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    else:
        sys.stdout.write(render_text(result, lang, source_name))
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
