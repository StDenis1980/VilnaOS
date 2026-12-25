#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""List the feature flags and settings of Gloxi and whether the documentation describes them.

The tool reads the Python sources of Gloxi (``gloxi/src/gloxi`` by default)
with :mod:`ast`. It never imports or runs them. It finds:

* environment variables ``GLOXI_*`` and ``VILNA_*`` that the code reads
  (``os.environ.get``, ``os.getenv``, ``os.environ[...]``, ``in os.environ``,
  ``env.get(...)`` on a mapping that stands for the environment, the
  ``_get(env, "GLOXI_...", table, key, default)`` helper of ``config.py``,
  and module constants such as ``FLAG_ENV = "GLOXI_..."``), with the default
  the code uses when the variable is not set;
* settings of the TOML config file: every ``_get(env, ENV, table, key,
  default)`` call, top-level keys such as ``system_prompt``, and fields with
  defaults of dataclasses named ``*Settings`` or ``*Config``.

Then it reads the Markdown documentation (``docs/``, ``gloxi/README.md``,
``gloxi/docs/`` and the ``mcp/*/README.md`` files by default) and marks each
environment variable that is named there and each setting that is written
as ``[section] key`` (or ``[section]`` with a ``key = ...`` line after it).
Each document is classed as user help (``help-vilna*``, ``getting-started*``),
user documentation (other READMEs and guides) or developer documentation
(ADR, benchmarks, design, roadmap).

The report is a Markdown table (or JSON, or plain text). With ``--strict``
the exit code is 1 when something is not described anywhere. The tool is
off unless ``VILNA_FEATURE_FLAGS_REPORT=1`` or ``--enable`` is given.

Exit codes: 0 the report was made (and, with ``--strict``, everything is
described); 1 with ``--strict``, something is not described; 2 the tool is
off, the call is wrong, or a file cannot be read safely.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import stat
import sys
import warnings
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path

ENV_FLAG = "VILNA_FEATURE_FLAGS_REPORT"

MAX_PY_BYTES = 4 * 1024 * 1024
MAX_DOC_BYTES = 8 * 1024 * 1024
MAX_FILES = 20_000
MAX_DIR_DEPTH = 24
MAX_AST_DEPTH = 150
MAX_DOCS_DIRS = 32
MAX_VALUE_CHARS = 80

DEFAULT_SRC = "gloxi/src/gloxi"
DEFAULT_DOC_PATHS = ("docs", "gloxi/README.md", "gloxi/docs")
DEFAULT_DOC_GLOBS = ("mcp/*/README.md",)

ENV_NAME = re.compile(r"^(GLOXI|VILNA)_[A-Z0-9_]+$")
ENV_METHODS = ("get", "getenv")
MAPPING_NAMES = ("env", "environ", "mapping", "lookup", "environment")
SECTION_RE = re.compile(r"\[([A-Za-z_][\w.-]*)\]")
TOML_KEY_RE = re.compile(r"^\s*#?\s*([A-Za-z_][\w-]*)\s*=")

HELP_PATTERNS = ("help-vilna", "getting-started")
DEV_PARTS = ("adr", "design", "agents", "org-examples", "images")
DEV_NAMES = ("benchmarks", "roadmap", "tracker", "sbom", "alpha-freeze")


class InputError(Exception):
    """A file or folder cannot be read safely."""


@dataclass
class Entry:
    kind: str  # "env" or "setting"
    name: str
    default: str
    type: str = ""
    sources: list[str] = field(default_factory=list)
    env_names: list[str] = field(default_factory=list)  # settings: overriding variables
    key: str = ""  # settings: the bare key
    section: str = ""
    docs: list[tuple[str, str]] = field(default_factory=list)  # (path, category)

    @property
    def documented(self) -> bool:
        return bool(self.docs)


# ------------------------------------------------------------------ safe reading


def read_regular(path: Path, limit: int) -> bytes:
    """Read a regular file without following a symlink, at most ``limit`` bytes."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=path))
    if not stat.S_ISREG(info.st_mode):
        raise InputError(_("{path} is not a regular file").format(path=path))
    if info.st_size > limit:
        raise InputError(_("{path} is larger than {limit} bytes").format(path=path, limit=limit))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError(_("{path} is not a regular file").format(path=path))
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
        raise InputError(
            _("cannot read {path}: {reason}").format(path=path, reason=exc.strerror)
        ) from exc
    finally:
        os.close(fd)
    data = b"".join(chunks)
    if b"\x00" in data:
        raise InputError(_("{path} contains a NUL byte").format(path=path))
    return data


def decode(data: bytes, path: Path) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InputError(_("{path} is not UTF-8").format(path=path)) from exc


def walk_files(root: Path, suffixes: tuple[str, ...], warnings: list[str]) -> list[Path]:
    """Regular files under ``root`` with one of ``suffixes``, sorted; symlinks are skipped."""
    try:
        info = os.lstat(root)
    except OSError as exc:
        raise InputError(
            _("cannot read {path}: {reason}").format(path=root, reason=exc.strerror)
        ) from exc
    if stat.S_ISLNK(info.st_mode):
        raise InputError(_("{path} is a symbolic link").format(path=root))
    if stat.S_ISREG(info.st_mode):
        return [root] if root.suffix in suffixes else []
    if not stat.S_ISDIR(info.st_mode):
        raise InputError(_("{path} is not a folder or a regular file").format(path=root))
    found: list[Path] = []
    seen = 0

    def visit(folder: Path, depth: int) -> None:
        nonlocal seen
        if depth > MAX_DIR_DEPTH:
            warnings.append(
                _("skipped {path}: deeper than {n} folders").format(path=folder, n=MAX_DIR_DEPTH)
            )
            return
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError as exc:
            raise InputError(
                _("cannot read {path}: {reason}").format(path=folder, reason=exc.strerror)
            ) from exc
        for entry in entries:
            seen += 1
            if seen > MAX_FILES:
                raise InputError(_("more than {n} files and folders").format(n=MAX_FILES))
            path = Path(entry.path)
            try:
                if entry.is_symlink():
                    warnings.append(_("skipped {path}: symbolic link").format(path=path))
                elif entry.is_dir(follow_symlinks=False):
                    if entry.name not in ("__pycache__", ".git"):
                        visit(path, depth + 1)
                elif entry.name.endswith(suffixes):
                    if entry.is_file(follow_symlinks=False):
                        found.append(path)
                    else:
                        warnings.append(_("skipped {path}: not a regular file").format(path=path))
            except OSError as exc:
                warnings.append(
                    _("skipped {path}: {reason}").format(path=path, reason=exc.strerror)
                )

    visit(root, 0)
    return found


def rel(path: Path, base: Path) -> str:
    try:
        return path.resolve().relative_to(base.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def ast_depth(tree: ast.AST) -> int:
    """The deepest nesting of the tree, counted without recursion."""
    deepest = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    while stack:
        node, depth = stack.pop()
        deepest = max(deepest, depth)
        if depth > MAX_AST_DEPTH:
            return depth
        for child in ast.iter_child_nodes(node):
            stack.append((child, depth + 1))
    return deepest


# ------------------------------------------------------------------ source analysis


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return f"{base}.{node.attr}" if base else node.attr
    return ""


def short(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= MAX_VALUE_CHARS else text[: MAX_VALUE_CHARS - 3] + "..."


class SourceFile:
    """One parsed Python file with its module constants."""

    def __init__(self, path: str, tree: ast.Module) -> None:
        self.path = path
        self.tree = tree
        self.constants: dict[str, ast.AST] = {}
        self.env_constants: dict[str, list[str]] = {}
        self.parents: dict[ast.AST, ast.AST] = {}
        self.locals: dict[ast.AST, dict[str, ast.AST]] = {}
        for node in ast.walk(tree):
            for child in ast.iter_child_nodes(node):
                self.parents[child] = node
        for stmt in tree.body:
            targets: list[ast.AST] = []
            value: ast.AST | None = None
            if isinstance(stmt, ast.Assign):
                targets, value = list(stmt.targets), stmt.value
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                targets, value = [stmt.target], stmt.value
            for target in targets:
                if isinstance(target, ast.Name) and value is not None:
                    self.constants[target.id] = value
                    names = self.env_names_of(value)
                    if names:
                        self.env_constants[target.id] = names

    @staticmethod
    def env_names_of(value: ast.AST) -> list[str]:
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return [value.value] if ENV_NAME.match(value.value) else []
        if isinstance(value, (ast.Tuple, ast.List)):
            names = [
                e.value
                for e in value.elts
                if isinstance(e, ast.Constant)
                and isinstance(e.value, str)
                and ENV_NAME.match(e.value)
            ]
            return names if names and len(names) == len(value.elts) else []
        return []

    def resolve_env(self, node: ast.AST) -> list[str]:
        """Environment variable names that ``node`` stands for (a literal or a constant)."""
        names = self.env_names_of(node)
        if names:
            return names
        if isinstance(node, ast.Name):
            return list(self.env_constants.get(node.id, []))
        if isinstance(node, ast.Attribute):
            return list(self.env_constants.get(node.attr, []))
        return []

    def local_value(self, node: ast.AST, name: str) -> ast.AST | None:
        """The value a local variable ``name`` was given in the function around ``node``."""
        func = self.enclosing_function(node)
        if func is None:
            return None
        if func not in self.locals:
            found: dict[str, ast.AST] = {}
            for sub in ast.walk(func):
                if (
                    isinstance(sub, ast.Assign)
                    and len(sub.targets) == 1
                    and isinstance(sub.targets[0], ast.Name)
                ):
                    found.setdefault(sub.targets[0].id, sub.value)
            self.locals[func] = found
        return self.locals[func].get(name)

    def show(self, node: ast.AST | None, depth: int = 0, at: ast.AST | None = None) -> str:
        """A default as written, with module constants replaced by their values."""
        if node is None:
            return ""
        if isinstance(node, ast.Name) and depth < 4:
            if node.id in self.constants:
                return self.show(self.constants[node.id], depth + 1, at)
            local = self.local_value(at, node.id) if at is not None else None
            if local is not None:
                return self.show(local, depth + 1, at)
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            # ``x or DEFAULT``: the default is the last value that is tried
            return self.show(node.values[-1], depth, at)
        try:
            return short(ast.unparse(node))
        except (ValueError, RecursionError):
            return "?"

    def enclosing_function(self, node: ast.AST) -> ast.AST | None:
        current = self.parents.get(node)
        while current is not None:
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return current
            current = self.parents.get(current)
        return None


def is_os_environ(node: ast.AST) -> bool:
    return dotted(node) in ("os.environ", "environ")


def type_of(default: str) -> str:
    if default in ("True", "False"):
        return "bool"
    if re.fullmatch(r"-?\d+", default):
        return "int"
    if re.fullmatch(r"-?\d+\.\d+", default):
        return "float"
    if default[:1] in ("'", '"'):
        return "str"
    if default in ("None",):
        return "none"
    return ""


def truth_default(src: SourceFile, node: ast.AST) -> str | None:
    """``False`` when a function reads ``node`` and falls back to "not set" being off."""
    func = src.enclosing_function(node)
    if func is None:
        return None
    for sub in ast.walk(func):
        if (
            isinstance(sub, ast.Return)
            and isinstance(sub.value, ast.Constant)
            and sub.value.value is False
        ):
            return "False"
    return None


def weak(default: str) -> bool:
    return default in ("", "unset", "''", '""')


class Scanner:
    def __init__(self) -> None:
        self.env: dict[str, Entry] = {}
        self.settings: dict[str, Entry] = {}
        self.warnings: list[str] = []
        self.env_pending: list[tuple[str, str | None, str, str | None]] = []

    def add_env(self, name: str, default: str, source: str, config: bool = False) -> None:
        entry = self.env.get(name)
        if entry is None:
            entry = Entry("env", name, default, type_of(default))
            self.env[name] = entry
        elif config and not entry.key:
            # The default in config.py is the one Gloxi uses when nothing is set.
            entry.default = default
            entry.type = type_of(default)
            entry.key = "config"
        elif not entry.key and weak(entry.default) and not weak(default):
            entry.default = default
            entry.type = type_of(default)
        if source not in entry.sources:
            entry.sources.append(source)

    def add_setting(
        self,
        section: str,
        key: str,
        default: str,
        kind_type: str,
        source: str,
        env_names: list[str],
    ) -> None:
        name = f"[{section}] {key}" if section else key
        entry = self.settings.get(name)
        if entry is None:
            entry = Entry(
                "setting", name, default, kind_type or type_of(default), key=key, section=section
            )
            self.settings[name] = entry
        for env_name in env_names:
            if env_name not in entry.env_names:
                entry.env_names.append(env_name)
        if source not in entry.sources:
            entry.sources.append(source)

    dataclasses: set[str] = set()

    def scan_file(self, src: SourceFile) -> None:
        for node in ast.walk(src.tree):
            if isinstance(node, ast.ClassDef) and any(
                dotted(d.func if isinstance(d, ast.Call) else d).endswith("dataclass")
                for d in node.decorator_list
            ):
                self.dataclasses.add(node.name)
        config_calls: set[ast.AST] = set()
        get_calls = [
            n
            for n in ast.walk(src.tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "_get"
            and len(n.args) >= 5
        ]
        tables = self.table_names(src) if get_calls else {}
        for call in get_calls:
            config_calls.update(ast.walk(call.args[1]))
            self.scan_get(src, call, tables)
        if get_calls:
            self.scan_top_level_keys(src)
        for node in ast.walk(src.tree):
            self.scan_env_node(src, node, config_calls)
            if isinstance(node, ast.ClassDef):
                self.scan_dataclass(src, node)

    @staticmethod
    def table_names(src: SourceFile) -> dict[str, str]:
        """``local = _table(data, "local", path)`` gives ``{"local": "local"}``."""
        tables: dict[str, str] = {}
        for node in ast.walk(src.tree):
            if (
                isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Call)
                and dotted(node.value.func).endswith("_table")
                and len(node.value.args) >= 2
                and isinstance(node.value.args[1], ast.Constant)
                and isinstance(node.value.args[1].value, str)
            ):
                tables[node.targets[0].id] = node.value.args[1].value
        return tables

    def scan_get(self, src: SourceFile, call: ast.Call, tables: dict[str, str]) -> None:
        env_names = src.resolve_env(call.args[1])
        table = call.args[2]
        section = tables.get(table.id, table.id) if isinstance(table, ast.Name) else ""
        key_node = call.args[3]
        if not (isinstance(key_node, ast.Constant) and isinstance(key_node.value, str)):
            return
        default = src.show(call.args[4], at=call)
        source = f"{src.path}:{call.lineno}"
        self.add_setting(section, key_node.value, default, "", source, env_names)
        for name in env_names:
            self.add_env(name, default, source, config=True)

    def scan_top_level_keys(self, src: SourceFile) -> None:
        for node in ast.walk(src.tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "get"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "data"
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
            ):
                key = node.args[0].value
                default = ""
                func = src.enclosing_function(node)
                scope = func if func is not None else src.tree
                for sub in ast.walk(scope):
                    if (
                        isinstance(sub, ast.IfExp)
                        and isinstance(sub.body, ast.Name)
                        and sub.body.id.startswith("DEFAULT")
                    ):
                        default = src.show(sub.body, at=sub)
                        break
                known = self.settings.get(key)
                source = f"{src.path}:{node.lineno}"
                if known is not None and not known.section:
                    if source not in known.sources:
                        known.sources.append(source)
                    continue
                self.add_setting("", key, default or "unset", "", source, [])

    def scan_env_node(self, src: SourceFile, node: ast.AST, skip: set[ast.AST]) -> None:
        if node in skip:
            return
        names: list[str] = []
        default: str | None = None
        if isinstance(node, ast.Call):
            func = node.func
            fname = func.attr if isinstance(func, ast.Attribute) else dotted(func)
            owner = func.value if isinstance(func, ast.Attribute) else None
            if fname in ENV_METHODS and node.args:
                environ = fname == "getenv" or (owner is not None and is_os_environ(owner))
                mapping = owner is not None and (
                    (isinstance(owner, ast.Name) and owner.id in MAPPING_NAMES)
                    or (isinstance(owner, ast.Attribute) and owner.attr in MAPPING_NAMES)
                )
                helper = fname.startswith("_") and "env" in fname
                candidates = (
                    list(node.args[:2]) if helper and not (environ or mapping) else node.args[:1]
                )
                for arg in candidates:
                    names = src.resolve_env(arg)
                    if names and (environ or mapping or helper):
                        break
                    names = []
                if names:
                    rest = [a for a in node.args[1:] if not src.resolve_env(a)]
                    default = src.show(rest[0]) if rest else None
                elif (environ or mapping) and isinstance(node.args[0], ast.Name):
                    names = self.loop_names(src, node, node.args[0])
            elif fname.startswith("_") and ("flag" in fname or "env" in fname):
                for arg in node.args:
                    names = src.resolve_env(arg)
                    if names:
                        break
        elif isinstance(node, ast.Subscript) and is_os_environ(node.value):
            names = src.resolve_env(node.slice)
        elif isinstance(node, ast.Subscript) and dotted(node.value) in MAPPING_NAMES:
            names = self.loop_names(src, node, node.slice)
        elif (
            isinstance(node, ast.Compare)
            and len(node.ops) == 1
            and isinstance(node.ops[0], (ast.In, ast.NotIn))
            and is_os_environ(node.comparators[0])
        ):
            names = src.resolve_env(node.left)
        if not names:
            return
        source = f"{src.path}:{node.lineno}"
        for name in names:
            if default not in (None, "", "''", '""'):
                self.add_env(name, default, source)
                continue
            # No explicit default: "not set" means off for a switch, otherwise unset.
            self.env_pending.append((name, default, source, truth_default(src, node)))
            self.add_env(name, "''" if default is not None else "unset", source)

    @staticmethod
    def loop_names(src: SourceFile, node: ast.AST, target: ast.AST) -> list[str]:
        """Names of a tuple constant that a ``for`` loop or comprehension binds to ``target``."""
        if not isinstance(target, ast.Name):
            return []
        current = src.parents.get(node)
        while current is not None:
            iterables: list[ast.AST] = []
            if isinstance(current, ast.For) and isinstance(current.target, ast.Name):
                if current.target.id == target.id:
                    iterables.append(current.iter)
            elif isinstance(current, (ast.ListComp, ast.GeneratorExp, ast.SetComp)):
                iterables += [
                    g.iter
                    for g in current.generators
                    if isinstance(g.target, ast.Name) and g.target.id == target.id
                ]
            for iterable in iterables:
                names = src.resolve_env(iterable)
                if names:
                    return names
                if isinstance(iterable, (ast.Tuple, ast.List)):
                    names = [
                        e.value
                        for e in iterable.elts
                        if isinstance(e, ast.Constant)
                        and isinstance(e.value, str)
                        and ENV_NAME.match(e.value)
                    ]
                    if names:
                        return names
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Module)):
                return []
            current = src.parents.get(current)
        return []

    def scan_dataclass(self, src: SourceFile, node: ast.ClassDef) -> None:
        if not node.name.endswith(("Settings", "Config")):
            return
        if not any(
            dotted(d.func if isinstance(d, ast.Call) else d).endswith("dataclass")
            for d in node.decorator_list
        ):
            return
        for stmt in node.body:
            if not (isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name)):
                continue
            default_node = stmt.value
            if isinstance(default_node, ast.Call) and dotted(default_node.func).endswith("field"):
                default_node = None
                for kw in stmt.value.keywords:
                    if kw.arg == "default" or kw.arg == "default_factory":
                        default_node = kw.value
            if default_node is None and stmt.value is None:
                continue
            annotation_text = ast.unparse(stmt.annotation).replace(" ", "")
            annotation_parts = {
                part.split(".")[-1] for part in annotation_text.replace("|", ",").split(",")
            }
            if annotation_parts & self.dataclasses:
                continue  # a nested group of settings, listed by its own fields
            default = src.show(default_node) if default_node is not None else "required"
            try:
                annotation = short(ast.unparse(stmt.annotation))
            except (ValueError, RecursionError):
                annotation = ""
            key = stmt.target.id
            # A field that repeats a setting read from the file is the same setting:
            # ``tools_enabled`` is ``[tools] enabled``, ``langid`` is ``[language] langid``.
            same = [
                e
                for e in self.settings.values()
                if e.section and key in (e.key, f"{e.section}_{e.key}")
            ]
            if same:
                entry = same[0]
                if not entry.type:
                    entry.type = annotation
                continue
            self.add_setting("", key, default, annotation, f"{src.path}:{stmt.lineno}", [])


def scan_sources(src_root: Path, base: Path, warnings: list[str]) -> Scanner:
    scanner = Scanner()
    files = walk_files(src_root, (".py",), warnings)
    for path in files:
        shown = rel(path, base)
        try:
            text = decode(read_regular(path, MAX_PY_BYTES), path)
        except InputError as exc:
            warnings.append(str(exc))
            continue
        try:
            with warnings_as_errors():
                tree = ast.parse(text, filename=shown)
        except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
            reason = getattr(exc, "msg", None) or type(exc).__name__
            warnings.append(
                _("skipped {path}: cannot parse ({reason})").format(path=shown, reason=reason)
            )
            continue
        if ast_depth(tree) > MAX_AST_DEPTH:
            warnings.append(
                _("skipped {path}: nested deeper than {n}").format(path=shown, n=MAX_AST_DEPTH)
            )
            continue
        scanner.scan_file(SourceFile(shown, tree))
    # A variable read without a default is off when its reader returns False for "not set".
    for name, _default, _source, inferred in scanner.env_pending:
        entry = scanner.env.get(name)
        if entry is not None and entry.default == "unset" and inferred:
            entry.default = inferred
            entry.type = "bool"
    # Defaults of settings carry over to their environment variables.
    for setting in scanner.settings.values():
        for name in setting.env_names:
            entry = scanner.env.get(name)
            if entry is not None and not entry.key and weak(entry.default) and setting.default:
                entry.default = setting.default
                entry.type = setting.type
    return scanner


class warnings_as_errors:
    def __enter__(self) -> None:
        self.ctx = warnings.catch_warnings()
        self.ctx.__enter__()
        warnings.simplefilter("error")

    def __exit__(self, *exc: object) -> None:
        self.ctx.__exit__(*exc)


# ------------------------------------------------------------------ documentation


def category(path: str) -> str:
    parts = Path(path).parts
    name = Path(path).name.lower()
    if any(name.startswith(p) for p in HELP_PATTERNS):
        return "help"
    if any(p in DEV_PARTS for p in parts[:-1]) or any(name.startswith(p) for p in DEV_NAMES):
        return "developer"
    return "user"


def collect_docs(paths: list[Path], base: Path, warnings: list[str]) -> list[tuple[str, str, str]]:
    """``(path, category, text)`` for every Markdown document, sorted by path."""
    docs: dict[str, tuple[str, str, str]] = {}
    for root in paths:
        for path in walk_files(root, (".md",), warnings):
            shown = rel(path, base)
            if shown in docs:
                continue
            try:
                text = decode(read_regular(path, MAX_DOC_BYTES), path)
            except InputError as exc:
                warnings.append(str(exc))
                continue
            docs[shown] = (shown, category(shown), text)
    return [docs[k] for k in sorted(docs)]


def env_mentioned(name: str, text: str) -> bool:
    return re.search(rf"(?<![A-Z0-9_]){re.escape(name)}(?![A-Z0-9_])", text) is not None


def setting_mentioned(section: str, key: str, text: str) -> bool:
    k = re.escape(key)
    if not section:
        return re.search(rf"(?<![\w.-]){k}\s*=", text) is not None
    s = re.escape(section)
    if re.search(rf"\[{s}\]\s*`?\s*{k}(?![\w-])", text):
        return True
    lines = text.splitlines()
    in_section = False
    for line in lines:
        found = SECTION_RE.search(line)
        if found and (line.lstrip().startswith(("[", "#")) or "`[" in line):
            in_section = found.group(1) == section
            # ``[tools] weather`` on one line was checked above; keep looking below
            if in_section:
                m = TOML_KEY_RE.match(line[found.end() :])
                if m and m.group(1) == key:
                    return True
            continue
        if in_section:
            m = TOML_KEY_RE.match(line)
            if m and m.group(1) == key:
                return True
    return False


def match_docs(entries: list[Entry], docs: list[tuple[str, str, str]]) -> None:
    for entry in entries:
        entry.docs = []
        for path, cat, text in docs:
            if entry.kind == "env":
                hit = env_mentioned(entry.name, text)
            else:
                hit = setting_mentioned(entry.section, entry.key, text)
            if hit:
                entry.docs.append((path, cat))


# ------------------------------------------------------------------ output


def md_cell(text: str) -> str:
    text = text.replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")
    return text


def code(text: str) -> str:
    if not text:
        return ""
    fence = "``" if "`" in text else "`"
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{fence}{pad}{text}{pad}{fence}"


def docs_cell(entry: Entry, limit: int = 4) -> str:
    if not entry.docs:
        return _("no")
    shown = [f"{p} ({c})" for p, c in entry.docs[:limit]]
    more = len(entry.docs) - limit
    if more > 0:
        shown.append(_("+{n} more").format(n=more))
    return _("yes") + ": " + "; ".join(shown)


def summary(entries: list[Entry]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for kind in ("env", "setting", "all"):
        chosen = [e for e in entries if kind == "all" or e.kind == kind]
        out[kind] = {
            "total": len(chosen),
            "documented": sum(1 for e in chosen if e.documented),
            "undocumented": sum(1 for e in chosen if not e.documented),
            "in_help": sum(1 for e in chosen if any(c == "help" for _, c in e.docs)),
        }
    return out


def render_markdown(entries: list[Entry], notes: list[str], docs_count: int) -> str:
    lines = [_("# Gloxi feature flags and settings"), ""]
    lines += [
        "| "
        + " | ".join([_("Kind"), _("Name"), _("Default"), _("Type"), _("Source"), _("Documented")])
        + " |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for e in entries:
        kind = _("env") if e.kind == "env" else _("setting")
        sources = ", ".join(e.sources[:3]) + (
            f" (+{len(e.sources) - 3})" if len(e.sources) > 3 else ""
        )
        lines.append(
            "| "
            + " | ".join(
                [
                    kind,
                    md_cell(code(e.name)),
                    md_cell(code(e.default)),
                    md_cell(e.type),
                    md_cell(code(sources)),
                    md_cell(docs_cell(e)),
                ]
            )
            + " |"
        )
    s = summary(entries)
    lines += ["", _("## Summary"), ""]
    lines += [
        "| "
        + " | ".join([_("Kind"), _("Total"), _("Documented"), _("Undocumented"), _("In user help")])
        + " |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for kind in ("env", "setting", "all"):
        row = s[kind]
        lines.append(
            f"| {kind} | {row['total']} | {row['documented']} | {row['undocumented']} | "
            f"{row['in_help']} |"
        )
    lines += ["", _("Documents read: {n}").format(n=docs_count)]
    if notes:
        lines += ["", _("## Notes"), ""] + [f"- {md_cell(n)}" for n in notes]
    return "\n".join(lines) + "\n"


def render_text(entries: list[Entry], notes: list[str], docs_count: int) -> str:
    lines = []
    for e in entries:
        state = "documented" if e.documented else "undocumented"
        where = ", ".join(p for p, _c in e.docs)
        lines.append(
            f"{e.kind}\t{e.name}\t{e.default}\t{', '.join(e.sources)}\t{state}"
            + (f"\t{where}" if where else "")
        )
    s = summary(entries)["all"]
    lines.append(
        _(
            "total {total}, documented {documented}, undocumented {undocumented}, "
            "documents read {docs}"
        ).format(docs=docs_count, **s)
    )
    lines += [f"note: {n}" for n in notes]
    return "\n".join(lines) + "\n"


def render_json(entries: list[Entry], notes: list[str], docs_count: int) -> str:
    data = {
        "entries": [
            {
                "kind": e.kind,
                "name": e.name,
                "default": e.default,
                "type": e.type,
                "sources": e.sources,
                "env": e.env_names,
                "documented": e.documented,
                "docs": [{"path": p, "category": c} for p, c in e.docs],
            }
            for e in entries
        ],
        "summary": summary(entries),
        "documents_read": docs_count,
        "notes": notes,
    }
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


# ------------------------------------------------------------------ CLI


def find_repo(start: Path) -> Path:
    for folder in [start, *start.parents]:
        if (folder / DEFAULT_SRC).is_dir():
            return folder
    return start


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="feature_flags_report.py",
        description=_(
            "List Gloxi feature flags and settings, their defaults and whether "
            "the documentation describes them."
        ),
    )
    parser.add_argument(
        "--enable",
        action="store_true",
        help=_("run even when {flag} is not 1").format(flag=ENV_FLAG),
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=None,
        help=_("repository root (default: found from the current folder)"),
    )
    parser.add_argument(
        "--src-dir",
        type=Path,
        default=None,
        help=_("Gloxi sources (default: REPO/{src})").format(src=DEFAULT_SRC),
    )
    parser.add_argument(
        "--docs-dir",
        type=Path,
        action="append",
        default=None,
        help=_("documentation folder or file; may be repeated"),
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json", "text"),
        default="markdown",
        help=_("output format (default: markdown)"),
    )
    parser.add_argument(
        "--strict",
        "--check",
        action="store_true",
        help=_("exit 1 when a flag or setting is not described anywhere"),
    )
    parser.add_argument(
        "--undocumented-only",
        action="store_true",
        help=_("list only flags and settings that are not described"),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.enable and os.environ.get(ENV_FLAG, "") != "1":
        print(
            _("feature_flags_report is off: set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    repo = (args.repo if args.repo is not None else find_repo(Path.cwd())).absolute()
    src_dir = args.src_dir if args.src_dir is not None else repo / DEFAULT_SRC
    if args.docs_dir is not None:
        if len(args.docs_dir) > MAX_DOCS_DIRS:
            print(_("error: more than {n} --docs-dir").format(n=MAX_DOCS_DIRS), file=sys.stderr)
            return 2
        doc_paths = list(args.docs_dir)
    else:
        doc_paths = [repo / p for p in DEFAULT_DOC_PATHS]
        for pattern in DEFAULT_DOC_GLOBS:
            doc_paths += sorted(repo.glob(pattern))
    notes: list[str] = []
    try:
        if not os.path.lexists(src_dir):
            raise InputError(_("{path} does not exist").format(path=src_dir))
        if args.docs_dir is not None:
            for p in doc_paths:
                if not os.path.lexists(p):
                    raise InputError(_("{path} does not exist").format(path=p))
        else:
            kept = []
            for p in doc_paths:
                if os.path.lexists(p):
                    kept.append(p)
                else:
                    notes.append(_("no documentation at {path}").format(path=rel(p, repo)))
            doc_paths = kept
        scanner = scan_sources(src_dir, repo, notes)
        docs = collect_docs(doc_paths, repo, notes)
    except InputError as exc:
        print(_("error: {reason}").format(reason=exc), file=sys.stderr)
        return 2
    entries = sorted(scanner.env.values(), key=lambda e: e.name) + sorted(
        scanner.settings.values(), key=lambda e: (e.section == "", e.section, e.key)
    )
    match_docs(entries, docs)
    if not docs:
        notes.append(_("no documentation files found"))
    shown = [e for e in entries if not e.documented] if args.undocumented_only else entries
    render = {"markdown": render_markdown, "json": render_json, "text": render_text}[args.format]
    try:
        sys.stdout.write(render(shown, notes, len(docs)))
    except BrokenPipeError:
        return 0
    if args.strict and any(not e.documented for e in entries):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
