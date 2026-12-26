#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Turn a copied Chrome or Edge bookmarks file into HTML that Firefox can import.

    python3 tools/bookmarks_import.py [--enable] PATH [--output FILE.html]
        [--summary] [--json-report FILE] [--strict] [--allow-ftp]

PATH is either a Chromium ``Bookmarks`` file or a copied Chrome or Edge
profile directory. When PATH is a directory, the tool looks only at the one
entry named ``Bookmarks`` inside it: it never lists the directory and never
opens, or even asks about, ``Login Data``, ``Cookies``, ``Network/Cookies``,
``Web Data``, ``History``, ``Local State``, ``Preferences`` or any other file
there. A file given directly is refused when its name is one of those
profile files. The tool never uses the network and never writes anywhere
except the files named with ``--output`` and ``--json-report``.

The input is opened with ``O_NOFOLLOW`` and ``O_NONBLOCK`` and must be a
regular file, so symbolic links, FIFOs, sockets, devices and directories are
refused without blocking. It is read with a size limit (10 MiB by default,
``--max-bytes``), must be UTF-8, and is parsed with limits on JSON nesting
(64), nodes (200 000) and folder nesting (32). Duplicate keys, ``NaN`` and
``Infinity`` are refused.

The output is the Netscape Bookmark File Format
(``<!DOCTYPE NETSCAPE-Bookmark-file-1>``) that Firefox reads with
"Import Bookmarks from HTML". The Chrome roots are kept: ``bookmark_bar``
becomes the folder marked ``PERSONAL_TOOLBAR_FOLDER="true"`` (the Firefox
bookmarks toolbar), ``other`` becomes ``UNFILED_BOOKMARKS_FOLDER="true"``
(Firefox "Other Bookmarks"), and ``synced`` becomes a normal folder (Mobile
bookmarks). Nested folders keep their order. Chromium timestamps
(microseconds since 1601-01-01 UTC) become Unix seconds in ``ADD_DATE`` and
``LAST_MODIFIED``; invalid, negative or absurd values are left out.

Every title, folder name and URL is cleaned and escaped with
``html.escape(value, quote=True)``: control characters, line and paragraph
separators, BiDi controls and invisible format characters are removed, and
``&``, ``<``, ``>``, ``"`` and ``'`` become entities, so a hostile bookmark
name cannot add tags or leave an attribute. Only ``http://`` and ``https://``
URLs are exported (``ftp://`` with ``--allow-ftp``); ``javascript:``,
``data:``, ``vbscript:``, ``file:``, ``blob:``, ``chrome:``, ``edge:``,
``about:`` and every other scheme are skipped and counted. URLs are never
printed, so the report does not repeat what a hostile file contains.

The tool is off unless ``VILNA_BOOKMARKS_IMPORT=1`` or ``--enable`` is given.

Exit codes: 0 the HTML was written and nothing was skipped; 1 the HTML was
written but something was skipped or repaired (unsafe or invalid URL,
malformed node, cleaned or shortened title, omitted date) and ``--strict``
was given; 2 the tool is off, the call is wrong, or the input cannot be read
or parsed safely (missing, symbolic link, FIFO, too large, not UTF-8, bad
JSON, too deep, too many nodes, ``roots`` missing or not an object).
"""

from __future__ import annotations

import argparse
import errno
import html
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from gettext import gettext as _
from urllib.parse import urlsplit

ENV_FLAG = "VILNA_BOOKMARKS_IMPORT"
BOOKMARKS_NAME = "Bookmarks"

MIB = 1024 * 1024
DEFAULT_MAX_BYTES = 10 * MIB
HARD_MAX_BYTES = 256 * MIB
MAX_JSON_DEPTH = 64
MAX_FOLDER_DEPTH = 32
MAX_NODES = 200_000
MAX_TITLE_CHARS = 1024
MAX_URL_CHARS = 8192
MAX_ROOTS = 64
MAX_REPORT_BYTES = 1 * MIB

# Seconds between 1601-01-01 and 1970-01-01.
WEBKIT_EPOCH_OFFSET = 11_644_473_600
# 2100-01-01T00:00:00Z; later dates are treated as absurd.
MAX_UNIX_SECONDS = 4_102_444_800

ALLOWED_SCHEMES = frozenset({"http", "https"})
FTP_SCHEMES = frozenset({"ftp"})

# Profile files that hold secrets or private data; refused when named directly.
PRIVATE_PROFILE_FILES = frozenset(
    name.casefold()
    for name in (
        "Login Data",
        "Login Data-journal",
        "Login Data For Account",
        "Login Data For Account-journal",
        "Cookies",
        "Cookies-journal",
        "Web Data",
        "Web Data-journal",
        "History",
        "History-journal",
        "Local State",
        "Preferences",
        "Secure Preferences",
        "Favicons",
        "Top Sites",
        "Shortcuts",
        "Network Action Predictor",
        "Sessions",
    )
)

ROOT_ORDER = ("bookmark_bar", "other", "synced")
ROOT_DEFAULT_NAMES = {
    "bookmark_bar": "Bookmarks bar",
    "other": "Other bookmarks",
    "synced": "Mobile bookmarks",
}
ROOT_ATTRIBUTES = {
    "bookmark_bar": ' PERSONAL_TOOLBAR_FOLDER="true"',
    "other": ' UNFILED_BOOKMARKS_FOLDER="true"',
}

# Characters removed from titles, folder names and URLs: C0 and C1 controls,
# DEL, line and paragraph separators, BiDi controls, invisible format marks,
# interlinear annotation marks and Unicode tag characters.
_DROP_RANGES = (
    (0x00, 0x1F),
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
DROP_TABLE = {c: None for a, b in _DROP_RANGES for c in range(a, b + 1)}
# In URLs, spaces and tabs are removed as browsers do before reading the scheme.
URL_DROP_TABLE = dict(DROP_TABLE)
URL_DROP_TABLE[0x20] = None

SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
SCHEME_LABEL_RE = re.compile(r"[a-z0-9+.\-]{1,32}")
TRUE_VALUES = frozenset({"1", "true", "yes", "on"})


class InputError(Exception):
    """The input cannot be read or parsed safely (exit code 2)."""


class UsageError(Exception):
    """The call is wrong (exit code 2)."""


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


def locate_bookmarks(path: str) -> str:
    """Return the Bookmarks file to read: PATH itself, or PATH/Bookmarks for a directory.

    For a directory only the entry ``Bookmarks`` is ever named; nothing else
    in the directory is listed, opened or asked about.
    """
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=path))
    if stat.S_ISDIR(info.st_mode):
        return os.path.join(path, BOOKMARKS_NAME)
    name = os.path.basename(os.path.normpath(path)).casefold()
    if name in PRIVATE_PROFILE_FILES:
        raise InputError(
            _("{path} is a private browser profile file; only Bookmarks is read").format(path=path)
        )
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{path} is not a regular file").format(path=path))
    return path


def decode(data: bytes, path: str) -> str:
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=path))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(_("{path} is not UTF-8").format(path=path)) from exc
    if text.startswith("\ufeff"):
        text = text[1:]
    return text


# ------------------------------------------------------------------ JSON


def json_depth(text: str) -> int:
    """Deepest nesting of objects and arrays, ignoring brackets inside strings."""
    depth = 0
    deepest = 0
    in_string = False
    escaped = False
    for ch in text:
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "[{":
            depth += 1
            deepest = max(deepest, depth)
        elif ch in "]}":
            depth -= 1
    return deepest


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise InputError(_("duplicate JSON key {key}").format(key=safe_label(key)))
        result[key] = value
    return result


def _no_constants(name: str) -> object:
    raise InputError(_("JSON contains {name}, which is not allowed").format(name=name))


def parse_json(text: str, path: str) -> object:
    if json_depth(text) > MAX_JSON_DEPTH:
        raise InputError(
            _("{path}: JSON is nested deeper than {n} levels").format(path=path, n=MAX_JSON_DEPTH)
        )
    try:
        return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)
    except InputError:
        raise
    except json.JSONDecodeError as exc:
        raise InputError(
            _("{path}: not valid JSON (line {line}, column {col})").format(
                path=path, line=exc.lineno, col=exc.colno
            )
        ) from exc
    except RecursionError as exc:
        raise InputError(_("{path}: JSON is nested too deeply").format(path=path)) from exc
    except ValueError as exc:
        raise InputError(_("{path}: JSON number is too long").format(path=path)) from exc


# ------------------------------------------------------------------ cleaning


def safe_label(text: object, limit: int = 60) -> str:
    """A short, printable form of an untrusted key or name for messages."""
    value = str(text).translate(DROP_TABLE)
    value = "".join(ch if ch.isprintable() else "?" for ch in value)
    if len(value) > limit:
        value = value[:limit] + " (cut)"
    return repr(value)


def clean_text(value: str) -> tuple[str, bool]:
    """Remove control, BiDi and invisible characters; return (text, changed)."""
    stripped = value.translate(DROP_TABLE)
    changed = stripped != value
    cleaned = unicodedata.normalize("NFC", stripped)
    cleaned = " ".join(cleaned.split())
    return cleaned, changed


def clean_url(value: str) -> str:
    return value.translate(URL_DROP_TABLE)


def escape(value: str) -> str:
    return html.escape(value, quote=True)


def webkit_to_unix(value: object) -> int | None:
    """Chromium time (microseconds since 1601-01-01 UTC) to Unix seconds, or None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        micros = value
    elif isinstance(value, str):
        text = value.strip()
        if not text or len(text) > 20 or not text.isascii() or not text.isdigit():
            return None
        micros = int(text)
    else:
        return None
    if micros <= 0:
        return None
    seconds = micros // 1_000_000 - WEBKIT_EPOCH_OFFSET
    if seconds <= 0 or seconds > MAX_UNIX_SECONDS:
        return None
    return seconds


def url_scheme(url: str) -> str:
    match = SCHEME_RE.match(url)
    return match.group(1).lower() if match else ""


# ------------------------------------------------------------------ model


@dataclass
class Link:
    title: str
    url: str
    added: int | None


@dataclass
class Folder:
    title: str
    added: int | None
    modified: int | None
    children: list[Link | Folder] = field(default_factory=list)
    attributes: str = ""


@dataclass
class Stats:
    bookmarks: int = 0
    folders: int = 0
    roots: list[str] = field(default_factory=list)
    skipped_unsafe_urls: int = 0
    skipped_invalid_urls: int = 0
    skipped_malformed_nodes: int = 0
    skipped_unknown_roots: int = 0
    cleaned_titles: int = 0
    shortened_titles: int = 0
    omitted_dates: int = 0
    unsafe_schemes: dict[str, int] = field(default_factory=dict)
    nodes: int = 0

    def issues(self) -> int:
        return (
            self.skipped_unsafe_urls
            + self.skipped_invalid_urls
            + self.skipped_malformed_nodes
            + self.skipped_unknown_roots
            + self.cleaned_titles
            + self.shortened_titles
            + self.omitted_dates
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "bookmarks": self.bookmarks,
            "folders": self.folders,
            "roots": list(self.roots),
            "skipped_unsafe_urls": self.skipped_unsafe_urls,
            "skipped_invalid_urls": self.skipped_invalid_urls,
            "skipped_malformed_nodes": self.skipped_malformed_nodes,
            "skipped_unknown_roots": self.skipped_unknown_roots,
            "cleaned_titles": self.cleaned_titles,
            "shortened_titles": self.shortened_titles,
            "omitted_dates": self.omitted_dates,
            "unsafe_schemes": dict(sorted(self.unsafe_schemes.items())),
            "issues": self.issues(),
        }


class Converter:
    def __init__(self, allow_ftp: bool = False) -> None:
        self.stats = Stats()
        self.allowed = ALLOWED_SCHEMES | (FTP_SCHEMES if allow_ftp else frozenset())

    def title_of(self, node: Mapping[str, object], fallback: str) -> str:
        raw = node.get("name", "")
        if not isinstance(raw, str):
            self.stats.skipped_malformed_nodes += 1
            raw = ""
        title, changed = clean_text(raw)
        if changed and raw.strip():
            self.stats.cleaned_titles += 1
        if len(title) > MAX_TITLE_CHARS:
            title = title[:MAX_TITLE_CHARS].rstrip()
            self.stats.shortened_titles += 1
        return title or fallback

    def date_of(self, node: Mapping[str, object], key: str) -> int | None:
        if key not in node:
            return None
        value = node[key]
        if key == "date_modified" and not isinstance(value, bool) and value in ("0", 0):
            return None  # Chromium writes "0" for "never modified".
        seconds = webkit_to_unix(value)
        if seconds is None:
            self.stats.omitted_dates += 1
        return seconds

    def link(self, node: Mapping[str, object]) -> Link | None:
        raw = node.get("url")
        if not isinstance(raw, str):
            self.stats.skipped_malformed_nodes += 1
            return None
        url = clean_url(raw)
        if not url or len(url) > MAX_URL_CHARS:
            self.stats.skipped_invalid_urls += 1
            return None
        scheme = url_scheme(url)
        if scheme not in self.allowed:
            self.stats.skipped_unsafe_urls += 1
            label = scheme or "(none)"
            if label != "(none)" and not SCHEME_LABEL_RE.fullmatch(label):
                label = "(other)"
            self.stats.unsafe_schemes[label] = self.stats.unsafe_schemes.get(label, 0) + 1
            return None
        try:
            host = urlsplit(url).hostname
        except ValueError:
            host = None
        if not host:
            self.stats.skipped_invalid_urls += 1
            return None
        title = self.title_of(node, url if len(url) <= MAX_TITLE_CHARS else host)
        added = self.date_of(node, "date_added")
        self.stats.bookmarks += 1
        return Link(title=title, url=url, added=added)

    def folder(self, node: Mapping[str, object], depth: int, fallback: str) -> Folder:
        if depth > MAX_FOLDER_DEPTH:
            raise InputError(
                _("folders are nested deeper than {n} levels").format(n=MAX_FOLDER_DEPTH)
            )
        title = self.title_of(node, fallback)
        result = Folder(
            title=title,
            added=self.date_of(node, "date_added"),
            modified=self.date_of(node, "date_modified"),
        )
        self.stats.folders += 1
        children = node.get("children", [])
        if not isinstance(children, list):
            self.stats.skipped_malformed_nodes += 1
            return result
        for child in children:
            self.stats.nodes += 1
            if self.stats.nodes > MAX_NODES:
                raise InputError(_("more than {n} bookmark nodes").format(n=MAX_NODES))
            item = self.node(child, depth + 1)
            if item is not None:
                result.children.append(item)
        return result

    def node(self, child: object, depth: int) -> Link | Folder | None:
        if not isinstance(child, dict):
            self.stats.skipped_malformed_nodes += 1
            return None
        kind = child.get("type")
        if kind is None:
            kind = "url" if "url" in child else "folder" if "children" in child else None
        if kind == "url":
            return self.link(child)
        if kind == "folder":
            return self.folder(child, depth, _("Folder"))
        self.stats.skipped_malformed_nodes += 1
        return None

    def convert(self, data: object) -> list[Folder]:
        if not isinstance(data, dict):
            raise InputError(_("the top level of the bookmarks file is not an object"))
        roots = data.get("roots")
        if not isinstance(roots, dict):
            raise InputError(_('"roots" is missing or not an object'))
        if len(roots) > MAX_ROOTS:
            raise InputError(_("more than {n} roots").format(n=MAX_ROOTS))
        ordered = [key for key in ROOT_ORDER if key in roots]
        extra = sorted(key for key in roots if key not in ROOT_ORDER)
        result: list[Folder] = []
        for key in ordered + extra:
            node = roots[key]
            if key not in ROOT_ORDER and not (
                isinstance(node, dict) and (node.get("type") == "folder" or "children" in node)
            ):
                # Some Chromium versions keep plain values beside the roots.
                if isinstance(node, dict):
                    self.stats.skipped_unknown_roots += 1
                continue
            if not isinstance(node, dict):
                self.stats.skipped_malformed_nodes += 1
                continue
            self.stats.nodes += 1
            fallback = ROOT_DEFAULT_NAMES.get(key) or safe_label(key, 40)[1:-1] or _("Folder")
            folder = self.folder(node, 1, fallback)
            folder.attributes = ROOT_ATTRIBUTES.get(key, "")
            self.stats.roots.append(key if key in ROOT_ORDER else "other-root")
            result.append(folder)
        return result


# ------------------------------------------------------------------ output


def _date_attrs(added: int | None, modified: int | None = None) -> str:
    text = ""
    if added is not None:
        text += f' ADD_DATE="{added}"'
    if modified is not None:
        text += f' LAST_MODIFIED="{modified}"'
    return text


def render_html(roots: Sequence[Folder]) -> str:
    lines = [
        "<!DOCTYPE NETSCAPE-Bookmark-file-1>",
        "<!-- This is an automatically generated file.",
        "     It will be read and overwritten.",
        "     DO NOT EDIT! -->",
        '<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">',
        "<TITLE>Bookmarks</TITLE>",
        "<H1>Bookmarks</H1>",
        "<DL><p>",
    ]

    def emit_folder(folder: Folder, indent: int) -> None:
        pad = "    " * indent
        lines.append(
            f"{pad}<DT><H3{_date_attrs(folder.added, folder.modified)}{folder.attributes}>"
            f"{escape(folder.title)}</H3>"
        )
        lines.append(f"{pad}<DL><p>")
        for child in folder.children:
            if isinstance(child, Folder):
                emit_folder(child, indent + 1)
            else:
                lines.append(
                    f'{pad}    <DT><A HREF="{escape(child.url)}"{_date_attrs(child.added)}>'
                    f"{escape(child.title)}</A>"
                )
        lines.append(f"{pad}</DL><p>")

    for root in roots:
        emit_folder(root, 1)
    lines.append("</DL><p>")
    return "\n".join(lines) + "\n"


def render_summary(stats: Stats, source: str) -> str:
    data = stats.as_dict()
    lines = [
        _("Bookmarks import summary"),
        _("  source: {source}").format(source=source),
        _("  roots: {roots}").format(roots=", ".join(stats.roots) or "-"),
        _("  bookmarks exported: {n}").format(n=data["bookmarks"]),
        _("  folders: {n}").format(n=data["folders"]),
        _("  skipped unsafe URLs: {n}").format(n=data["skipped_unsafe_urls"]),
    ]
    schemes = data["unsafe_schemes"]
    if isinstance(schemes, dict) and schemes:
        lines.append(
            _("  unsafe schemes: {list}").format(
                list=", ".join(f"{k} ({v})" for k, v in schemes.items())
            )
        )
    lines += [
        _("  skipped invalid URLs: {n}").format(n=data["skipped_invalid_urls"]),
        _("  skipped malformed nodes: {n}").format(n=data["skipped_malformed_nodes"]),
        _("  skipped unknown roots: {n}").format(n=data["skipped_unknown_roots"]),
        _("  titles cleaned: {n}").format(n=data["cleaned_titles"]),
        _("  titles shortened: {n}").format(n=data["shortened_titles"]),
        _("  dates omitted: {n}").format(n=data["omitted_dates"]),
    ]
    return "\n".join(lines) + "\n"


def write_output(path: str, text: str, limit: int | None = None) -> None:
    """Write text to a new or existing regular file; never follow or replace a symlink."""
    data = text.encode("utf-8")
    if limit is not None and len(data) > limit:
        raise UsageError(_("the report is larger than {limit} bytes").format(limit=limit))
    try:
        info: os.stat_result | None = os.lstat(path)
    except FileNotFoundError:
        info = None
    except OSError as exc:
        raise UsageError(
            _("cannot write {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    if info is not None:
        if stat.S_ISLNK(info.st_mode):
            raise UsageError(_("refusing to write {path}: it is a symbolic link").format(path=path))
        if not stat.S_ISREG(info.st_mode):
            raise UsageError(
                _("refusing to write {path}: it is not a regular file").format(path=path)
            )
    flags = (
        os.O_WRONLY
        | os.O_CREAT
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_CLOEXEC", 0)
    )
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise UsageError(
                _("refusing to write {path}: it is a symbolic link").format(path=path)
            ) from exc
        raise UsageError(
            _("cannot write {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise UsageError(
                _("refusing to write {path}: it is not a regular file").format(path=path)
            )
        os.ftruncate(fd, 0)
        view = memoryview(data)
        while view:
            written = os.write(fd, view)
            view = view[written:]
    except OSError as exc:
        raise UsageError(
            _("cannot write {path}: {reason}").format(path=path, reason=exc.strerror or exc)
        ) from exc
    finally:
        os.close(fd)


def same_file(a: str, b: str) -> bool:
    try:
        return os.path.samestat(os.stat(a), os.stat(b))
    except OSError:
        return os.path.abspath(a) == os.path.abspath(b)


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


def build_parser() -> Parser:
    parser = Parser(
        prog="bookmarks_import.py",
        description=_(
            "Turn a copied Chrome or Edge Bookmarks file (or profile directory) into "
            "HTML for import into Firefox. Passwords and cookies are never read."
        ),
    )
    parser.add_argument(
        "path", metavar="PATH", help=_("Bookmarks file or copied profile directory")
    )
    parser.add_argument("--enable", action="store_true", help=_("run even if the env flag is off"))
    parser.add_argument(
        "--output", "-o", metavar="FILE", help=_("write the HTML here instead of standard output")
    )
    parser.add_argument(
        "--summary", action="store_true", help=_("print a summary of counts to standard error")
    )
    parser.add_argument(
        "--json-report",
        metavar="FILE",
        help=_("write a JSON report of counts to FILE ('-' = standard error)"),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=_("exit with 1 when anything was skipped, cleaned, shortened or omitted"),
    )
    parser.add_argument("--allow-ftp", action="store_true", help=_("also export ftp:// bookmarks"))
    parser.add_argument(
        "--max-bytes",
        type=_max_bytes,
        default=DEFAULT_MAX_BYTES,
        metavar="N",
        help=_("largest input accepted, in bytes (default {n})").format(n=DEFAULT_MAX_BYTES),
    )
    return parser


def run(args: argparse.Namespace) -> int:
    source = locate_bookmarks(args.path)
    for target in (args.output, args.json_report):
        if target and target != "-" and same_file(target, source):
            raise UsageError(_("refusing to overwrite the input {path}").format(path=source))
    if (
        args.output
        and args.json_report
        and args.output != "-"
        and args.json_report != "-"
        and os.path.abspath(args.output) == os.path.abspath(args.json_report)
    ):
        raise UsageError(_("--output and --json-report must be different files"))
    data = read_regular(source, args.max_bytes)
    text = decode(data, source)
    parsed = parse_json(text, source)
    converter = Converter(allow_ftp=args.allow_ftp)
    roots = converter.convert(parsed)
    output = render_html(roots)
    stats = converter.stats

    if args.output and args.output != "-":
        write_output(args.output, output)
    else:
        sys.stdout.write(output)
        sys.stdout.flush()
    if args.summary:
        sys.stderr.write(render_summary(stats, source))
    if args.json_report:
        report = json.dumps(stats.as_dict(), indent=2, sort_keys=True, ensure_ascii=True) + "\n"
        if args.json_report == "-":
            sys.stderr.write(report)
        else:
            write_output(args.json_report, report, MAX_REPORT_BYTES)
    if args.strict and stats.issues():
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
            _("bookmarks_import is off; set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        return run(args)
    except (InputError, UsageError) as exc:
        print(_("bookmarks_import: {message}").format(message=exc), file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 2


if __name__ == "__main__":
    sys.exit(main())
