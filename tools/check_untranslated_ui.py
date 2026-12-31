#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Find strings a person sees in the windows that are not translated (D335).

The windows of Gloxi, Sandro, vilna-erase and Backups ("Копії") are GTK 4 /
libadwaita code in Python. Their texts are English in the source and are
translated with ``_()`` or marked with ``N_()``; the catalogues are gettext
``.po`` files (``gloxi/po``, ``*/locale``).

For every area the check looks for two kinds of problems:

* ``unwrapped``: a string literal that reaches a place a person reads (the
  ``label``, ``title``, ``subtitle``, ``tooltip_text``, ``heading``, ``body``
  ... of a widget, ``set_label()``, ``set_text()``, ``add_response()``,
  ``add_toast()``, ``update_property([LABEL], [...])``, ``announce()``,
  ``MessageInput(...)``, ``Gio.Notification`` ...) without ``_()`` or
  ``N_()``. Names are followed to the string they were given in the same
  function or at the top of the module, also through module constants of
  other modules of the same area (``messages.CONFIRM``), f-strings, ``+``,
  ``if`` expressions, ``or`` and ``.format()``. A constant marked with
  ``N_()`` and translated where it is shown counts as wrapped.
* ``missing``, ``untranslated``, ``fuzzy``: a string wrapped in ``_()`` or
  ``N_()`` that has no entry, an empty ``msgstr`` or a fuzzy entry in the
  catalogue of a language.

For ``.ui`` files (GTK builder) a ``label``, ``title``, ``tooltip-text`` ...
property without ``translatable="yes"`` is ``unwrapped``; a translatable one
is looked up in the catalogues of its area.

Not reported: empty strings, strings without letters (punctuation, numbers,
placeholders only), markup without text, and the allowlist ``ALLOWLIST`` in
this file (each entry has a reason). A line with ``# noqa: untranslated``
(or the line above it) is not reported.

The sources are only parsed (``ast``, ``xml.etree``), never imported or run.
Nothing is written and nothing is read from the network. Symbolic links,
folders and other special files are not followed (exit code 2).

The check is off unless ``VILNA_CHECK_UNTRANSLATED_UI=1`` is set or
``--enable`` is given; without it the exit code is 2.

Run: VILNA_CHECK_UNTRANSLATED_UI=1 python3 tools/check_untranslated_ui.py
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import stat
import sys
import tokenize
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_CHECK_UNTRANSLATED_UI"

MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_FILES = 5000
MAX_PO_ENTRIES = 50_000
MAX_XML_DEPTH = 200
MAX_SHOWN = 80


@dataclass(frozen=True)
class Area:
    """One program with windows: its sources, its catalogues and its languages."""

    name: str
    sources: tuple[str, ...]
    catalogues: str
    languages: tuple[str, ...]
    windows: tuple[str, ...] = ()  # path prefixes of the window code; empty = all sources


# ADR 0009: the main languages; English is the source language.
LANGUAGES: tuple[str, ...] = (
    "uk",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "ca@valencia",
    "gl",
    "eu",
    "pt",
)

AREAS: tuple[Area, ...] = (
    Area("gloxi", ("gloxi/src/gloxi",), "gloxi/po", LANGUAGES, ("gloxi/src/gloxi/gui/",)),
    Area("sandro", ("sandro/src/sandro",), "sandro/src/sandro/locale", LANGUAGES),
    Area("erase", ("erase/src/vilna_erase",), "erase/src/vilna_erase/locale", LANGUAGES),
    Area(
        "pdfsearch",
        ("pdfsearch/src/vilna_pdf_search",),
        "pdfsearch/src/vilna_pdf_search/locale",
        LANGUAGES,
    ),
    Area("backup", ("backup/src/vilna_backup",), "backup/src/vilna_backup/locale", LANGUAGES),
)

# Strings shown as they are, on purpose: (path, text, reason).
ALLOWLIST: tuple[tuple[str, str, str], ...] = (
    (
        "gloxi/src/gloxi/gui/window.py",
        "Gloxi",
        "the name of the program, the same in every language",
    ),
    (
        "gloxi/src/gloxi/gui/window.py",
        "Gloxi:",
        "the name of the program before its answer, the same in every language",
    ),
)

NOQA = re.compile(r"#\s*noqa:\s*untranslated\b")

# Translation functions: the argument that holds the message.
WRAPPERS = {
    "_": 0,
    "N_": 0,
    "gettext": 0,
    "ngettext": 0,
    "gettext_lazy": 0,
    "pgettext": 1,
    "npgettext": 1,
}

# Keyword arguments of widget constructors that a person reads.
TEXT_KEYWORDS = frozenset(
    {
        "label",
        "title",
        "subtitle",
        "tooltip_text",
        "tooltip_markup",
        "placeholder_text",
        "heading",
        "body",
        "description",
    }
)
# "description" is also the help text of argparse; only these widgets show it.
DESCRIPTION_WIDGETS = frozenset({"StatusPage", "PreferencesGroup", "ExpanderRow", "Banner"})

# Calls whose first positional argument a person reads.
TEXT_METHODS = frozenset(
    {
        "set_label",
        "set_title",
        "set_subtitle",
        "set_text",
        "set_tooltip_text",
        "set_placeholder_text",
        "set_heading",
        "set_body",
        "set_description",
        "set_button_label",
        "add_toast",
        "announce",
        "set_markup",
    }
)
# Methods of the windows that show their first argument (helpers of the GUI code).
HELPERS = frozenset(
    {
        "show_note",
        "show_error",
        "show_status",
        "toast",
        "_toast",
        "_bubble",
        "append_answer",
        "start_answer",
    }
)
# Constructors whose first positional argument a person reads.
TEXT_CONSTRUCTORS = frozenset({"MessageInput"})

UI_TEXT_PROPERTIES = frozenset(
    {
        "label",
        "title",
        "subtitle",
        "tooltip-text",
        "tooltip_text",
        "placeholder-text",
        "placeholder_text",
        "description",
        "text",
    }
)
UI_TEXT_ELEMENTS = frozenset({"item"})


class InputError(Exception):
    """An input that cannot be checked (exit code 2)."""


@dataclass
class Finding:
    area: str
    path: str
    line: int
    rule: str
    message: str
    text: str = ""
    language: str = ""
    warning: bool = False

    def as_dict(self) -> dict[str, object]:
        return {
            "area": self.area,
            "path": self.path,
            "line": self.line,
            "rule": self.rule,
            "language": self.language,
            "text": self.text,
            "message": self.message,
            "warning": self.warning,
        }

    def __str__(self) -> str:
        level = "warning" if self.warning else "error"
        return f"{self.path}:{self.line}: {level}: {self.rule}: {self.message}"


@dataclass
class AreaResult:
    area: str
    files: int = 0
    ui_files: int = 0
    shown_strings: int = 0
    wrapped_strings: int = 0
    languages: list[str] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)


def shown(value: object) -> str:
    """A short, safe representation of a text for a message."""
    text = value if isinstance(value, str) else repr(value)
    text = "".join(ch if ch.isprintable() else "?" for ch in text)
    return text if len(text) <= MAX_SHOWN else text[: MAX_SHOWN - 3] + "..."


# --------------------------------------------------------------------------------------
# Reading files
# --------------------------------------------------------------------------------------


def read_text(path: Path, label: str) -> str:
    try:
        info = os.lstat(path)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(f"{label}: is a symbolic link; not followed")
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{label}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            opened = os.fstat(fh.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise InputError(f"{label}: not a regular file")
            data = fh.read(MAX_FILE_BYTES + 1)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    if len(data) > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    if b"\x00" in data:
        raise InputError(f"{label}: contains a NUL byte")
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        return data.decode(encoding)
    except (UnicodeDecodeError, SyntaxError, LookupError):
        raise InputError(f"{label}: not valid UTF-8") from None


def list_files(folder: Path, label: str) -> list[Path]:
    """Python and .ui files under ``folder``; symbolic links are not followed."""
    try:
        info = os.lstat(folder)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(f"{label}: is a symbolic link; not followed")
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(f"{label}: not a folder")
    found: list[Path] = []
    for base, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != "__pycache__")
        for name in sorted(files):
            if name.endswith((".py", ".ui")):
                found.append(Path(base) / name)
                if len(found) > MAX_FILES:
                    raise InputError(f"{label}: more than {MAX_FILES} files")
    return found


# --------------------------------------------------------------------------------------
# Catalogues
# --------------------------------------------------------------------------------------


@dataclass
class PoEntry:
    msgid: str
    plural: str | None
    msgstrs: list[str]
    fuzzy: bool

    @property
    def translated(self) -> bool:
        return bool(self.msgstrs) and all(s for s in self.msgstrs)


def _po_string(raw: str, label: str, line_no: int) -> str:
    try:
        value = ast.literal_eval(raw)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        raise InputError(f"{label}:{line_no}: not a valid .po string") from None
    if not isinstance(value, str):
        raise InputError(f"{label}:{line_no}: not a valid .po string")
    return value


def parse_po(text: str, label: str) -> dict[str, PoEntry]:
    """msgid -> entry, for the entries without a context; obsolete entries are left out."""
    entries: dict[str, PoEntry] = {}
    msgid: list[str] | None = None
    plural: list[str] | None = None
    msgstrs: dict[int, list[str]] = {}
    ctxt = False
    fuzzy = False
    obsolete = False
    current: list[str] | None = None

    def flush() -> None:
        if msgid is None or obsolete or ctxt:
            return
        key = "".join(msgid)
        ordered = ["".join(msgstrs[i]) for i in sorted(msgstrs)]
        entries[key] = PoEntry(key, "".join(plural) if plural is not None else None, ordered, fuzzy)

    lines = text.splitlines()
    for line_no, raw in enumerate([*lines, ""], start=1):
        line = raw.strip()
        if not line:
            flush()
            msgid = plural = None
            msgstrs = {}
            ctxt = fuzzy = obsolete = False
            current = None
            continue
        if line.startswith("#~"):
            obsolete = True
            line = line[2:].strip()
            if not line:
                continue
        if line.startswith("#"):
            if line.startswith("#,"):
                fuzzy = fuzzy or "fuzzy" in [f.strip() for f in line[2:].split(",")]
            continue
        if line.startswith('"'):
            if current is None:
                raise InputError(f"{label}:{line_no}: a string outside an entry")
            current.append(_po_string(line, label, line_no))
            continue
        keyword, _, rest = line.partition(" ")
        rest = rest.strip()
        if keyword == "msgctxt":
            ctxt = True
            current = []
        elif keyword == "msgid":
            msgid = [_po_string(rest, label, line_no)]
            current = msgid
        elif keyword == "msgid_plural":
            plural = [_po_string(rest, label, line_no)]
            current = plural
        elif keyword == "msgstr" or (keyword.startswith("msgstr[") and keyword.endswith("]")):
            index = 0
            if keyword != "msgstr":
                try:
                    index = int(keyword[7:-1])
                except ValueError:
                    raise InputError(f"{label}:{line_no}: bad plural index") from None
                if not 0 <= index < 20:
                    raise InputError(f"{label}:{line_no}: bad plural index")
            msgstrs[index] = [_po_string(rest, label, line_no)]
            current = msgstrs[index]
        else:
            raise InputError(f"{label}:{line_no}: not valid .po syntax")
        if len(entries) > MAX_PO_ENTRIES:
            raise InputError(f"{label}: more than {MAX_PO_ENTRIES} entries")
    return entries


# --------------------------------------------------------------------------------------
# Python sources
# --------------------------------------------------------------------------------------


def call_name(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def wrapper_arg(node: ast.AST) -> ast.AST | None:
    """The message argument if ``node`` is a call to a translation function."""
    if not isinstance(node, ast.Call):
        return None
    name = call_name(node)
    if name not in WRAPPERS:
        return None
    index = WRAPPERS[name]
    if len(node.args) > index:
        return node.args[index]
    return None


def literal_strings(node: ast.AST | None) -> list[tuple[str, int]]:
    """String literals of an expression, without looking into calls (except .format)."""
    out: list[tuple[str, int]] = []
    if node is None:
        return out
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        out.append((node.value, node.lineno))
    elif isinstance(node, ast.JoinedStr):
        for value in node.values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                out.append((value.value, value.lineno))
    elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        out += literal_strings(node.left) + literal_strings(node.right)
    elif isinstance(node, ast.IfExp):
        out += literal_strings(node.body) + literal_strings(node.orelse)
    elif isinstance(node, ast.BoolOp):
        for value in node.values:
            out += literal_strings(value)
    elif isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "format":
            out += literal_strings(func.value)
    return out


_PLACEHOLDER = re.compile(r"\{[^{}]*\}|%(?:\([^)]*\))?[#0\- +]*\d*(?:\.\d+)?[a-zA-Z%]")
_TAG = re.compile(r"<[^<>]*>")


def ignorable(text: str) -> bool:
    """Empty, without letters, or only placeholders and markup."""
    stripped = _TAG.sub("", text)
    stripped = _PLACEHOLDER.sub("", stripped)
    return not any(ch.isalpha() for ch in stripped)


@dataclass
class SourceFile:
    path: Path
    rel: str
    text: str
    tree: ast.Module
    lines: list[str]
    module: str


def module_names(rel: str, area_root: str) -> set[str]:
    """Names a module can be imported as: ``messages`` and ``vilna_erase.messages``."""
    inner = rel[len(area_root) :].lstrip("/")
    parts = inner[: -len(".py")].split("/")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    names = set()
    if parts:
        names.add(parts[-1])
        package = Path(area_root).name
        names.add(".".join([package, *parts]))
    return names


class AreaScan:
    """The Python sources of one area, with their constants and imports."""

    def __init__(self, area: Area, root: Path) -> None:
        self.area = area
        self.root = root
        self.files: list[SourceFile] = []
        self.ui_files: list[tuple[Path, str]] = []
        self.constants: dict[str, dict[str, ast.AST]] = {}  # module name -> name -> value
        self.marked: dict[str, tuple[str, int]] = {}  # wrapped string -> where first seen
        self.constant_names: dict[str, tuple[str, ast.AST]] = {}  # imported constant -> value
        self.functions: dict[str, list[ast.AST]] = {}  # function name -> returned expressions
        self.owners: dict[int, str] = {}  # top-level constant value -> file
        self.resolvers: dict[str, Resolver] = {}
        self.indirect: set[str] = set()

    def resolver(self, sf: SourceFile) -> Resolver:
        if sf.rel not in self.resolvers:
            self.resolvers[sf.rel] = Resolver(self, sf)
        return self.resolvers[sf.rel]

    def load(self) -> None:
        for source in self.area.sources:
            folder = self.root / source
            if not os.path.lexists(folder):
                continue
            entries: list[tuple[str, str]] = []
            for path in list_files(folder, source):
                rel = path.relative_to(self.root).as_posix()
                text = read_text(path, rel)
                if path.suffix == ".ui":
                    self.ui_files.append((path, rel))
                    continue
                entries.append((rel, text))
            wanted = needed_modules(entries, self.area.windows)
            for rel, text in entries:
                if wanted is not None and rel not in wanted:
                    continue
                try:
                    tree = ast.parse(text, filename=rel)
                except (SyntaxError, ValueError) as err:
                    line = getattr(err, "lineno", 0) or 0
                    raise InputError(f"{rel}:{line}: cannot parse Python") from None
                except (RecursionError, MemoryError):
                    raise InputError(f"{rel}: Python nested too deeply") from None
                sf = SourceFile(path, rel, text, tree, text.splitlines(), "")
                self.files.append(sf)
                consts = top_level_constants(tree)
                for name in module_names(rel, source):
                    self.constants.setdefault(name, {}).update(consts)
                for name, value in consts.items():
                    self.constant_names.setdefault(name, (rel, value))
                    self.owners[id(value)] = rel
                # One walk: the returns of every function, also of nested ones.
                stack: list[tuple[ast.AST, str | None]] = [(tree, None)]
                while stack:
                    node, function = stack.pop()
                    if isinstance(node, ast.Return) and node.value is not None and function:
                        self.functions.setdefault(function, []).append(node.value)
                    for child in ast.iter_child_nodes(node):
                        inner = function
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                            inner = child.name
                        if is_indirect_call(child):
                            self.indirect.add(rel)
                        if isinstance(child, ast.Call):
                            mark_call(child, rel, self.marked)
                        stack.append((child, inner))


def imported_names(text: str) -> set[str]:
    """Module names a source imports, read from its import lines (no parsing)."""
    names: set[str] = set()
    for match in IMPORT_LINE.finditer(text):
        if match.group(1) is None:
            for part in (match.group(3) or "").split(","):
                words = part.split()
                if words:
                    names.add(words[0])
                    names.add(words[0].split(".")[-1])
            continue
        for part in match.group(1).replace("(", " ").replace(")", " ").split(","):
            words = part.split()
            if not words:
                continue
            dotted = words[0]
            names.add(dotted)
            names.add(dotted.split(".")[-1])
            if len(words) >= 3 and words[1] == "as":
                names.add(words[2])
        if match.group(3):
            for part in match.group(3).split(","):
                words = part.split()
                if words:
                    names.add(words[0])
                    names.add(words[0].split(".")[-1])
        if match.group(2):
            for part in match.group(2).split(","):
                words = part.split()
                if words and words[0] != "*":
                    names.add(words[0])
                    if len(words) >= 3 and words[1] == "as":
                        names.add(words[2])
    return names


TRANSLATION_CALL = re.compile(r"\b(?:_|N_|gettext|ngettext|pgettext|npgettext)\s*\(")

IMPORT_LINE = re.compile(
    r"^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+import[ \t]+([^\n]*(?:\\n[^\n]*)*)"
    r"|import[ \t]+([^\n]+))",
    re.M,
)


def needed_modules(entries: list[tuple[str, str]], windows: tuple[str, ...]) -> set[str] | None:
    """Files to parse: the window code and the modules it imports (directly or not).

    None means every file. A file that does not parse is still parsed when it is
    needed, so a broken window file is reported; other broken files are not read
    as code.
    """
    if not windows:
        return None
    by_name: dict[str, set[str]] = {}
    for rel, _text in entries:
        parts = rel[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            by_name.setdefault(parts[-1], set()).add(rel)
    wanted = {
        rel for rel, text in entries if rel.startswith(windows) or TRANSLATION_CALL.search(text)
    }
    frontier = list(wanted)
    texts = dict(entries)
    while frontier:
        rel = frontier.pop()
        for name in imported_names(texts[rel]):
            for target in by_name.get(name, ()):
                if target not in wanted:
                    wanted.add(target)
                    frontier.append(target)
    return wanted


def is_indirect_call(node: ast.AST) -> bool:
    """``_(name)`` or ``gettext(name)``: a translation of something that is not a literal."""
    return (
        isinstance(node, ast.Call)
        and call_name(node) in ("_", "gettext")
        and bool(node.args)
        and not (isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str))
    )


def top_level_constants(tree: ast.Module) -> dict[str, ast.AST]:
    consts: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                consts[target.id] = node.value
        elif (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.value is not None
        ):
            consts[node.target.id] = node.value
    return consts


def import_aliases(tree: ast.Module) -> dict[str, str]:
    """Local name -> module name for ``from x import y`` and ``import x.y as z``."""
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            for alias in node.names:
                aliases[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    aliases[alias.asname] = alias.name
    return aliases


class Resolver:
    """Finds the string literals an expression can show, and whether they are wrapped."""

    def __init__(self, scan: AreaScan, sf: SourceFile) -> None:
        self.scan = scan
        self.sf = sf
        self.aliases = import_aliases(sf.tree)
        self.has_indirect = False
        self.module_consts = top_level_constants(sf.tree)
        self._scopes: dict[int, int] | None = None
        self._locals: dict[int, dict[str, list[ast.AST]]] | None = None

    def _build_scopes(self) -> None:
        sf = self.sf
        self._scopes = {}
        self._locals = {}
        # One walk: every node belongs to the nearest function around it.
        stack: list[tuple[ast.AST, ast.AST | None]] = [(sf.tree, None)]
        while stack:
            node, scope = stack.pop()
            for child in ast.iter_child_nodes(node):
                inner = (
                    child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else scope
                )
                if scope is not None:
                    self._scopes[id(child)] = id(scope)
                if inner is not None and inner is not child:
                    table = self._locals.setdefault(id(inner), {})
                    if isinstance(child, ast.Assign):
                        for target in child.targets:
                            if isinstance(target, ast.Name):
                                table.setdefault(target.id, []).append(child.value)
                    elif (
                        isinstance(child, ast.AnnAssign)
                        and isinstance(child.target, ast.Name)
                        and child.value is not None
                    ):
                        table.setdefault(child.target.id, []).append(child.value)
                if (
                    isinstance(child, ast.Call)
                    and call_name(child) in ("_", "gettext")
                    and child.args
                    and not (
                        isinstance(child.args[0], ast.Constant)
                        and isinstance(child.args[0].value, str)
                    )
                ):
                    self.has_indirect = True
                stack.append((child, inner))

    @property
    def scopes(self) -> dict[int, int]:
        if self._scopes is None:
            self._build_scopes()
        assert self._scopes is not None
        return self._scopes

    @property
    def locals(self) -> dict[int, dict[str, list[ast.AST]]]:
        if self._locals is None:
            self._build_scopes()
        assert self._locals is not None
        return self._locals

    def local_values(self, node: ast.AST, name: str) -> list[ast.AST]:
        scope = self.scopes.get(id(node))
        if scope is None:
            return []
        return self.locals.get(scope, {}).get(name, [])

    def lookup(self, node: ast.AST, name: str) -> list[ast.AST]:
        local = self.local_values(node, name)
        if local:
            return local
        if name in self.module_consts:
            return [self.module_consts[name]]
        target = self.aliases.get(name, name)
        consts = self.scan.constants.get(target)
        if consts is None and target != name:
            consts = self.scan.constants.get(name)
        if consts is not None:
            return [v for k, v in consts.items()]
        return []

    def module_attribute(self, node: ast.Attribute) -> list[ast.AST]:
        value = node.value
        if isinstance(value, ast.Name):
            module = value.id
        elif isinstance(value, ast.Attribute) and isinstance(value.value, ast.Name):
            module = f"{value.value.id}.{value.attr}"
        else:
            return []
        for key in (module, self.aliases.get(module, module)):
            consts = self.scan.constants.get(key)
            if consts is not None and node.attr in consts:
                return [consts[node.attr]]
        return []

    def owner(self, value: ast.AST, where: str | None) -> str | None:
        """The file a top-level constant is written in."""
        return self.scan.owners.get(id(value), where)

    def unwrapped(
        self, node: ast.AST | None, depth: int = 0, where: str | None = None
    ) -> list[tuple[str, int, str]]:
        """Literals of ``node`` that are not inside ``_()`` or ``N_()``."""
        if node is None or depth > 8:
            return []
        if wrapper_arg(node) is not None or (
            isinstance(node, ast.Call) and call_name(node) in WRAPPERS
        ):
            return []
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [(node.value, node.lineno, where or self.sf.rel)]
        if isinstance(node, ast.Name):
            out: list[tuple[str, int]] = []
            for value in self.lookup(node, node.id):
                if isinstance(value, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
                    # A table of texts: only report it when nothing in it is wrapped.
                    items = value.values if isinstance(value, ast.Dict) else value.elts
                    if any(self._has_wrapper(item) for item in items):
                        continue
                out += self.unwrapped(value, depth + 1, self.owner(value, where))
            return out
        if isinstance(node, ast.Attribute):
            out = []
            for value in self.module_attribute(node):
                out += self.unwrapped(value, depth + 1, self.owner(value, where))
            return out
        if isinstance(node, ast.Subscript):
            return self.unwrapped(node.value, depth + 1, where)
        if isinstance(node, ast.JoinedStr):
            return [
                (v.value, v.lineno, where or self.sf.rel)
                for v in node.values
                if isinstance(v, ast.Constant) and isinstance(v.value, str)
            ]
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
            return self.unwrapped(node.left, depth + 1, where) + self.unwrapped(
                node.right, depth + 1, where
            )
        if isinstance(node, ast.IfExp):
            return self.unwrapped(node.body, depth + 1, where) + self.unwrapped(
                node.orelse, depth + 1, where
            )
        if isinstance(node, ast.BoolOp):
            out = []
            for value in node.values:
                out += self.unwrapped(value, depth + 1, where)
            return out
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            out = []
            for element in node.elts:
                out += self.unwrapped(element, depth + 1, where)
            return out
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr == "format":
                return self.unwrapped(func.value, depth + 1, where)
            if isinstance(func, ast.Attribute) and func.attr == "get" and len(node.args) >= 2:
                return self.unwrapped(func.value, depth + 1, where) + self.unwrapped(
                    node.args[1], depth + 1, where
                )
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "new"
                and isinstance(func.value, ast.Attribute)
                and func.value.attr == "StringList"
            ):
                out = []
                for arg in node.args:
                    out += self.unwrapped(arg, depth + 1, where)
                return out
            return []
        return []

    @staticmethod
    def _has_wrapper(node: ast.AST) -> bool:
        return any(isinstance(n, ast.Call) and call_name(n) in WRAPPERS for n in ast.walk(node))


def sink_arguments(node: ast.Call) -> list[tuple[str, ast.AST]]:
    """(what, expression) pairs of a call that a person reads."""
    name = call_name(node)
    out: list[tuple[str, ast.AST]] = []
    if name is None:
        return out
    for keyword in node.keywords:
        if keyword.arg in TEXT_KEYWORDS and (
            keyword.arg != "description" or name in DESCRIPTION_WIDGETS
        ):
            out.append((f"{name}({keyword.arg}=)", keyword.value))
    if (name in TEXT_METHODS or name in HELPERS or name in TEXT_CONSTRUCTORS) and node.args:
        out.append((f"{name}()", node.args[0]))
    if name == "add_response" and len(node.args) >= 2:
        out.append(("add_response()", node.args[1]))
    if name in ("add_titled", "add_titled_with_icon") and len(node.args) >= 3:
        out.append((f"{name}()", node.args[2]))
    if name == "update_property" and len(node.args) >= 2:
        props = node.args[0]
        if isinstance(props, (ast.List, ast.Tuple)) and any(
            isinstance(p, ast.Attribute) and p.attr in ("LABEL", "DESCRIPTION") for p in props.elts
        ):
            out.append(("update_property()", node.args[1]))
    func = node.func
    if (
        name == "new"
        and isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "Notification"
        and node.args
    ):
        out.append(("Notification.new()", node.args[0]))
    if name == "StringList" or (
        name == "new"
        and isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Attribute)
        and func.value.attr == "StringList"
    ):
        for arg in node.args:
            out.append(("StringList.new()", arg))
    return out


def constant_literals(node: ast.AST | None) -> list[tuple[str, int]]:
    """String literals of a constant value: a string, N_(...), or the values of a table."""
    out: list[tuple[str, int]] = []
    if node is None:
        return out
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [(node.value, node.lineno)]
    if isinstance(node, ast.Call):
        arg = wrapper_arg(node)
        if arg is not None:
            return constant_literals(arg)
        return out
    if isinstance(node, ast.Dict):
        for value in node.values:
            out += constant_literals(value)
        return out
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        for element in node.elts:
            # A table of pairs (key, text): only the text is shown.
            if (
                isinstance(element, (ast.Tuple, ast.List))
                and len(element.elts) == 2
                and isinstance(element.elts[0], ast.Constant)
                and isinstance(element.elts[0].value, str)
                and not isinstance(element.elts[1], ast.Constant)
            ):
                out += constant_literals(element.elts[1])
                continue
            if (
                isinstance(element, (ast.Tuple, ast.List))
                and len(element.elts) == 2
                and all(isinstance(e, ast.Constant) for e in element.elts)
            ):
                out += constant_literals(element.elts[1])
                continue
            out += constant_literals(element)
        return out
    if isinstance(node, ast.IfExp):
        return constant_literals(node.body) + constant_literals(node.orelse)
    return out


def translated_later(
    scan: AreaScan, sf: SourceFile, resolver: Resolver
) -> list[tuple[str, int, str]]:
    """Strings that reach ``_()`` through a name: ``_(TITLE)``, ``_(LABELS[choice])``.

    Returns (text, line, path) of the literal. A name that cannot be followed to
    constants of this area (a value from outside) gives nothing.
    """
    owners = scan.owners

    def located(value: ast.AST) -> list[tuple[str, int, str]]:
        where = owners.get(id(value), sf.rel)
        return [(text, line, where) for text, line in constant_literals(value)]

    def follow(node: ast.AST | None, depth: int = 0) -> list[tuple[str, int, str]]:
        if node is None or depth > 6:
            return []
        if isinstance(node, ast.Name):
            local = resolver.local_values(node, node.id)
            if local:
                found: list[tuple[str, int, str]] = []
                for value in local:
                    found += follow(value, depth + 1)
                return found
            if node.id in resolver.module_consts:
                return located(resolver.module_consts[node.id])
            target = resolver.aliases.get(node.id)
            if target is not None and target in scan.constant_names:
                where, value = scan.constant_names[target]
                return [(t, ln, where) for t, ln in constant_literals(value)]
            if node.id in scan.constant_names:
                where, value = scan.constant_names[node.id]
                return [(t, ln, where) for t, ln in constant_literals(value)]
            return []
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            module = node.value.id
            for key in (module, resolver.aliases.get(module, module)):
                consts = scan.constants.get(key)
                if consts is not None and node.attr in consts:
                    return located(consts[node.attr])
            return []
        if isinstance(node, ast.Subscript):
            return follow(node.value, depth + 1)
        if isinstance(node, ast.IfExp):
            return follow(node.body, depth + 1) + follow(node.orelse, depth + 1)
        if isinstance(node, ast.BoolOp):
            found = []
            for value in node.values:
                found += follow(value, depth + 1)
            return found
        if isinstance(node, ast.Call):
            if call_name(node) in WRAPPERS:
                return []
            if isinstance(node.func, ast.Name) and node.func.id in scan.functions:
                found = []
                for value in scan.functions[node.func.id]:
                    found += follow(value, depth + 1)
                return found
            if call_name(node) == "dict" and node.args:
                return follow(node.args[0], depth + 1)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                found = follow(node.func.value, depth + 1)
                for arg in node.args[1:]:
                    found += follow(arg, depth + 1)
                return found
        return []

    out: list[tuple[str, int, str]] = []
    for node in ast.walk(sf.tree):
        if isinstance(node, ast.Call) and call_name(node) in ("_", "gettext"):
            arg = wrapper_arg(node)
            if arg is None or (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
                continue
            out += follow(arg)
    return out


def noqa_lines(lines: Sequence[str]) -> set[int]:
    marked: set[int] = set()
    for number, line in enumerate(lines, start=1):
        if NOQA.search(line):
            marked.add(number)
            marked.add(number + 1)
    return marked


def allowed(rel: str, text: str) -> bool:
    return any(rel == path and text == value for path, value, _reason in ALLOWLIST)


def mark_call(node: ast.Call, rel: str, marked: dict[str, tuple[str, int]]) -> None:
    arg = wrapper_arg(node)
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and arg.value:
        marked.setdefault(arg.value, (rel, node.lineno))
    if call_name(node) in ("ngettext", "npgettext"):
        index = 2 if call_name(node) == "npgettext" else 1
        if len(node.args) > index:
            plural = node.args[index]
            if isinstance(plural, ast.Constant) and isinstance(plural.value, str):
                marked.setdefault(plural.value, (rel, node.lineno))


# --------------------------------------------------------------------------------------
# .ui files
# --------------------------------------------------------------------------------------


def check_ui(
    area: Area, rel: str, text: str, marked: dict[str, tuple[str, int]]
) -> tuple[list[Finding], int]:
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise InputError(f"{rel}: DTD and entities are not allowed")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as err:
        raise InputError(f"{rel}:{err.position[0]}: cannot parse XML") from None
    findings: list[Finding] = []
    count = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    lines = text.splitlines()
    skip = noqa_lines(lines)
    while stack:
        element, depth = stack.pop()
        if depth > MAX_XML_DEPTH:
            raise InputError(f"{rel}: XML nested too deeply")
        stack.extend((child, depth + 1) for child in element)
        candidates: list[tuple[str, str, str | None]] = []
        if element.tag == "property":
            name = element.get("name", "")
            if name in UI_TEXT_PROPERTIES:
                candidates.append((name, element.text or "", element.get("translatable")))
        elif element.tag in UI_TEXT_ELEMENTS:
            candidates.append(("item", element.text or "", element.get("translatable")))
        for name, value, translatable in candidates:
            value = value.strip()
            if ignorable(value):
                continue
            count += 1
            line = _ui_line(lines, value)
            if (translatable or "").lower() in ("yes", "true", "1"):
                marked.setdefault(value, (rel, line))
                continue
            if line in skip or allowed(rel, value):
                continue
            findings.append(
                Finding(
                    area.name,
                    rel,
                    line,
                    "unwrapped",
                    f'{name} "{shown(value)}" is not translatable (translatable="yes" missing)',
                    value,
                )
            )
    return findings, count


def _ui_line(lines: Sequence[str], value: str) -> int:
    needle = value.splitlines()[0] if value else value
    for number, line in enumerate(lines, start=1):
        if needle and needle in line:
            return number
    return 1


# --------------------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------------------


def load_catalogues(area: Area, root: Path) -> dict[str, dict[str, PoEntry] | None]:
    folder = root / area.catalogues
    out: dict[str, dict[str, PoEntry] | None] = {}
    folder_ok = os.path.lexists(folder) and not folder.is_symlink() and folder.is_dir()
    for lang in area.languages:
        path = folder / f"{lang}.po"
        if not folder_ok or not os.path.lexists(path):
            out[lang] = None
            continue
        label = f"{area.catalogues}/{lang}.po"
        out[lang] = parse_po(read_text(path, label), label)
    return out


def check_area(area: Area, root: Path, languages: Sequence[str] | None = None) -> AreaResult:
    result = AreaResult(area.name)
    scan = AreaScan(area, root)
    scan.load()
    result.files = len(scan.files)
    result.ui_files = len(scan.ui_files)
    shown_seen: set[tuple[str, int, str]] = set()
    for sf in scan.files:
        if sf.rel in scan.indirect:
            for text, line, where in translated_later(scan, sf, scan.resolver(sf)):
                if text:
                    scan.marked.setdefault(text, (where, line))
        if area.windows and not sf.rel.startswith(area.windows):
            continue
        resolver = scan.resolver(sf)
        skip = noqa_lines(sf.lines)
        for node in ast.walk(sf.tree):
            if not isinstance(node, ast.Call):
                continue
            for what, expr in sink_arguments(node):
                for text, line, where in resolver.unwrapped(expr):
                    if ignorable(text):
                        continue
                    key = (where, line, text)
                    if key in shown_seen:
                        continue
                    shown_seen.add(key)
                    result.shown_strings += 1
                    if where == sf.rel and line in skip:
                        continue
                    if allowed(sf.rel, text) or allowed(where, text):
                        continue
                    result.findings.append(
                        Finding(
                            area.name,
                            where,
                            line,
                            "unwrapped",
                            f'{what}: "{shown(text)}" is not wrapped in _() or N_()',
                            text,
                        )
                    )
    for _path, rel in scan.ui_files:
        text = read_text(root / rel, rel)
        findings, count = check_ui(area, rel, text, scan.marked)
        result.shown_strings += count
        result.findings.extend(findings)
    result.wrapped_strings = len(scan.marked)
    catalogues = load_catalogues(area, root)
    wanted = [lang for lang in area.languages if languages is None or lang in languages]
    result.languages = wanted
    for lang in wanted:
        catalogue = catalogues.get(lang)
        if catalogue is None:
            if scan.marked:
                result.findings.append(
                    Finding(
                        area.name,
                        f"{area.catalogues}/{lang}.po",
                        0,
                        "missing",
                        f"no catalogue for {lang}",
                        "",
                        lang,
                    )
                )
            continue
        for text, (rel, line) in sorted(scan.marked.items(), key=lambda kv: (kv[1][0], kv[1][1])):
            if ignorable(text):
                continue
            entry = catalogue.get(text)
            if entry is None:
                rule, why = "missing", f"has no entry in {lang}.po"
            elif entry.fuzzy:
                rule, why = "fuzzy", f"is fuzzy in {lang}.po"
            elif not entry.translated:
                rule, why = "untranslated", f"has an empty msgstr in {lang}.po"
            else:
                continue
            result.findings.append(
                Finding(
                    area.name,
                    rel,
                    line,
                    rule,
                    f'"{shown(text)}" {why}',
                    text,
                    lang,
                )
            )
    return result


def summarize(results: Iterable[AreaResult]) -> list[str]:
    lines = []
    for result in results:
        by_rule: dict[str, int] = {}
        for finding in result.findings:
            by_rule[finding.rule] = by_rule.get(finding.rule, 0) + 1
        per_language = []
        for lang in result.languages:
            count = sum(
                1
                for f in result.findings
                if f.language == lang and f.rule in ("missing", "untranslated", "fuzzy")
            )
            per_language.append(f"{lang} {count}")
        rules = ", ".join(f"{rule} {count}" for rule, count in sorted(by_rule.items())) or "none"
        lines.append(
            f"{result.area}: {result.files} Python files, {result.ui_files} .ui files, "
            f"{result.shown_strings} unwrapped shown strings, "
            f"{result.wrapped_strings} wrapped strings; findings: {rules}"
        )
        if per_language:
            lines.append(
                f"{result.area}: missing translations per language: " + ", ".join(per_language)
            )
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_untranslated_ui.py",
        description="Find strings of the windows that are not wrapped or not translated.",
        add_help=True,
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument("--strict", action="store_true", help="warnings also make the exit code 1")
    parser.add_argument(
        "--area", action="append", choices=[a.name for a in AREAS], help="only this area"
    )
    parser.add_argument("--lang", action="append", help="only this language (repeatable)")
    parser.add_argument("--root", default=None, help="repository root (default: this repository)")
    parser.add_argument("--json", action="store_true", help="JSON output")
    parser.add_argument("--summary", action="store_true", help="print the counts per area")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(list(sys.argv[1:] if argv is None else argv))
    except SystemExit as err:
        return err.code if isinstance(err.code, int) and err.code in (0, 2) else 2
    if not (args.enable or os.environ.get(ENABLE_ENV) == "1"):
        print(f"check_untranslated_ui is off: set {ENABLE_ENV}=1 or pass --enable", file=sys.stderr)
        return 2
    root = Path(args.root) if args.root else ROOT
    if args.lang:
        unknown = [lang for lang in args.lang if lang not in LANGUAGES]
        if unknown:
            print(f"unknown language {shown(unknown[0])}", file=sys.stderr)
            return 2
    results: list[AreaResult] = []
    try:
        if not root.is_dir():
            raise InputError(f"{shown(str(root))}: not a folder")
        for area in AREAS:
            if args.area and area.name not in args.area:
                continue
            results.append(check_area(area, root, args.lang))
    except InputError as err:
        print(f"cannot check: {err}", file=sys.stderr)
        return 2
    except RecursionError:
        print("cannot check: input nested too deeply", file=sys.stderr)
        return 2
    findings = [f for r in results for f in r.findings]
    findings.sort(key=lambda f: (f.area, f.path, f.line, f.rule, f.language, f.text))
    errors = sum(not f.warning for f in findings)
    warnings = len(findings) - errors
    if args.json:
        print(
            json.dumps(
                {
                    "findings": [f.as_dict() for f in findings],
                    "areas": [
                        {
                            "area": r.area,
                            "files": r.files,
                            "ui_files": r.ui_files,
                            "unwrapped_shown_strings": r.shown_strings,
                            "wrapped_strings": r.wrapped_strings,
                        }
                        for r in results
                    ],
                    "errors": errors,
                    "warnings": warnings,
                },
                ensure_ascii=True,
                indent=2,
            )
        )
    else:
        for finding in findings:
            print(finding)
        if args.summary:
            for line in summarize(results):
                print(line)
        files = sum(r.files + r.ui_files for r in results)
        print(f"{files} files checked: {errors} errors, {warnings} warnings")
    if errors or (args.strict and warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
