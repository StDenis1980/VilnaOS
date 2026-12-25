#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""List every xfail, skip and Rust #[ignore] in a repository, with reason, task and age.

The test suites of Vilna OS mark known defects with `@pytest.mark.xfail(strict=True,
reason=...)` and skip tests that need a program, root, a display or a proposed
change with `skipif`, `pytest.skip(...)`, `@unittest.skipUnless(...)` or
`self.skipTest(...)`. This tool reads the source statically (Python through
`ast`, Rust line by line) and never runs a test. For every mark it reports:

* the file and line, the test, class or module it applies to;
* the kind (`xfail`, `skip`, `skipif`, `importorskip`, `ignore`) and the form
  it is written in (`decorator`, `pytestmark`, `alias`, `alias-use`, `param`,
  `call`, `attribute`);
* for `xfail`: `strict` (true, false or default) and `raises`;
* the reason, resolving module-level string constants (`reason=XFAIL_BIDI`)
  and literal concatenation; an empty or whitespace-only reason is flagged;
* linked tasks or issues named in the reason or in the comments right above
  or beside the mark (`#123`, `GH-123`, `issue 123`, `D260`, `TODO(...)`);
* the age in days from `git blame` of the line (commit, ISO date), with
  untracked files, uncommitted lines and folders outside git handled.

Exit codes: 0 report written and every xfail has a reason; 1 at least one
xfail without a reason (also a skip without a reason with
--fail-on-skip-without-reason, or an entry older than --max-age-days); 2 the
tool is off, the command line is wrong or the root cannot be read.

The tool is off unless VILNA_XFAIL_REPORT=1 or --enable is given.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tokenize
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from gettext import gettext as _
from pathlib import Path
from typing import Any

ENV_FLAG = "VILNA_XFAIL_REPORT"
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_FILES = 20000
MAX_ENTRIES = 50000
MAX_TREE_DEPTH = 64
MAX_DIR_DEPTH = 32
GIT_TIMEOUT = 60

SKIP_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "__pycache__",
        ".venv",
        "venv",
        ".tox",
        "node_modules",
        "target",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }
)

MARK_KINDS = {"xfail": "xfail", "skip": "skip", "skipif": "skipif"}
UNITTEST_MARKS = {
    "skip": "skip",
    "skipIf": "skipif",
    "skipUnless": "skipif",
    "expectedFailure": "xfail",
}

ISSUE_PATTERNS = (
    re.compile(r"(?<![\w&])#(\d{1,7})\b"),
    re.compile(r"\bGH-(\d{1,7})\b", re.IGNORECASE),
    re.compile(r"\bissues?\s+#?(\d{1,7})\b", re.IGNORECASE),
)
TASK_PATTERN = re.compile(r"\bD\d{2,4}\b")
TODO_PATTERN = re.compile(r"\bTODO\(([^)\n]{0,80})\)")

RUST_IGNORE = re.compile(r"""#\[\s*ignore\s*(?:=\s*(?P<lit>r?#*"(?:[^"\\]|\\.)*"#*))?\s*\]""")
RUST_FN = re.compile(r"\b(?:async\s+)?fn\s+([A-Za-z_]\w*)")


class InputError(Exception):
    """The root or the command line cannot be used (exit code 2)."""


@dataclass
class Names:
    """How a file refers to pytest and unittest."""

    pytest: set[str] = field(default_factory=set)
    mark: set[str] = field(default_factory=set)
    funcs: dict[str, str] = field(default_factory=dict)  # local name -> skip/xfail/...
    unittest: set[str] = field(default_factory=set)
    ut_marks: dict[str, str] = field(default_factory=dict)  # local name -> unittest mark


@dataclass
class Reason:
    text: str | None  # None: not given, or given but not a literal we can read
    dynamic: bool = False

    @property
    def missing(self) -> bool:
        if self.dynamic:
            return False
        return self.text is None or not self.text.strip()


@dataclass
class Entry:
    path: str
    line: int
    end_line: int
    target: str
    kind: str
    form: str
    language: str
    reason: str | None
    reason_dynamic: bool
    reason_missing: bool
    strict: str | None = None
    raises: str | None = None
    condition: str | None = None
    alias: str | None = None
    unused_alias: bool = False
    refs: list[str] = field(default_factory=list)
    age_days: int | None = None
    commit: str | None = None
    commit_date: str | None = None
    age_note: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "line": self.line,
            "target": self.target,
            "kind": self.kind,
            "form": self.form,
            "language": self.language,
            "reason": self.reason,
            "reason_dynamic": self.reason_dynamic,
            "reason_missing": self.reason_missing,
            "strict": self.strict,
            "raises": self.raises,
            "condition": self.condition,
            "alias": self.alias,
            "unused_alias": self.unused_alias,
            "refs": list(self.refs),
            "age_days": self.age_days,
            "commit": self.commit,
            "commit_date": self.commit_date,
            "age_note": self.age_note,
        }


# ------------------------------------------------------------------ files
def read_regular(path: Path, max_bytes: int = MAX_FILE_BYTES) -> bytes:
    """Bytes of a regular file; refuses symbolic links and special files."""
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise OSError(_("symbolic link, not followed"))
    if not stat.S_ISREG(info.st_mode):
        raise OSError(_("not a regular file"))
    if info.st_size > max_bytes:
        raise OSError(_("larger than {limit} bytes").format(limit=max_bytes))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(path, flags)
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode):
            raise OSError(_("not a regular file"))
        chunks: list[bytes] = []
        total = 0
        while True:
            piece = os.read(fd, min(65536, max_bytes + 1 - total))
            if not piece:
                break
            total += len(piece)
            if total > max_bytes:
                raise OSError(_("larger than {limit} bytes").format(limit=max_bytes))
            chunks.append(piece)
        return b"".join(chunks)
    finally:
        os.close(fd)


def collect_files(root: Path, warnings: list[str]) -> list[Path]:
    """All .py and .rs files under root, without following symbolic links."""
    if root.is_file():
        return [root]
    found: list[Path] = []
    base_depth = len(root.parts)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        here = Path(dirpath)
        if len(here.parts) - base_depth >= MAX_DIR_DEPTH:
            if dirnames:
                warnings.append(
                    _("{path}: deeper than {limit} folders, not searched").format(
                        path=rel(here, root), limit=MAX_DIR_DEPTH
                    )
                )
            dirnames[:] = []
        keep = []
        for name in sorted(dirnames):
            if name in SKIP_DIRS:
                continue
            if (here / name).is_symlink():
                warnings.append(
                    _("{path}: symbolic link to a folder, not followed").format(
                        path=rel(here / name, root)
                    )
                )
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            if name.endswith((".py", ".rs")):
                found.append(here / name)
                if len(found) > MAX_FILES:
                    raise InputError(
                        _("more than {limit} source files under {root}").format(
                            limit=MAX_FILES, root=root
                        )
                    )
    return found


def rel(path: Path, root: Path) -> str:
    try:
        if root.is_file():
            return path.name
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


# ------------------------------------------------------------------ Python: names
def dotted(node: ast.AST) -> str | None:
    """'a.b.c' for an attribute chain of names, else None."""
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
        return ".".join(reversed(parts))
    return None


def imported_names(tree: ast.Module) -> Names:
    names = Names()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "pytest":
                    names.pytest.add(alias.asname or "pytest")
                elif alias.name == "unittest":
                    names.unittest.add(alias.asname or "unittest")
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            if node.module == "pytest":
                for alias in node.names:
                    local = alias.asname or alias.name
                    if alias.name == "mark":
                        names.mark.add(local)
                    elif alias.name in ("skip", "xfail", "importorskip", "param"):
                        names.funcs[local] = alias.name
            elif node.module == "unittest" or node.module.startswith("unittest."):
                for alias in node.names:
                    local = alias.asname or alias.name
                    if node.module == "unittest" and alias.name in UNITTEST_MARKS:
                        names.ut_marks[local] = alias.name
    return names


def mark_kind(node: ast.AST, names: Names) -> str | None:
    """Kind of `pytest.mark.X` referred to by node (not called), else None."""
    name = dotted(node)
    if name is None:
        return None
    parts = name.split(".")
    if len(parts) == 3 and parts[0] in names.pytest and parts[1] == "mark":
        return MARK_KINDS.get(parts[2])
    if len(parts) == 2 and parts[0] in names.mark:
        return MARK_KINDS.get(parts[1])
    return None


def unittest_mark(node: ast.AST, names: Names) -> str | None:
    name = dotted(node)
    if name is None:
        return None
    parts = name.split(".")
    if len(parts) == 2 and parts[0] in names.unittest and parts[1] in UNITTEST_MARKS:
        return parts[1]
    if len(parts) == 1 and parts[0] in names.ut_marks:
        return names.ut_marks[parts[0]]
    return None


def pytest_func(node: ast.AST, names: Names) -> str | None:
    name = dotted(node)
    if name is None:
        return None
    parts = name.split(".")
    if (
        len(parts) == 2
        and parts[0] in names.pytest
        and parts[1]
        in (
            "skip",
            "xfail",
            "importorskip",
            "param",
        )
    ):
        return parts[1]
    if len(parts) == 1 and parts[0] in names.funcs:
        return names.funcs[parts[0]]
    return None


# ------------------------------------------------------------------ Python: values
class Resolver:
    """Module-level constants: strings and marks bound to names."""

    def __init__(self, tree: ast.Module, names: Names) -> None:
        self.names = names
        self.strings: dict[str, str] = {}
        self.marks: dict[str, tuple[str, ast.AST]] = {}  # name -> (kind, value node)
        self.mark_lists: dict[str, list[ast.AST]] = {}
        self.rebound: set[str] = set()
        for stmt in tree.body:
            targets: list[ast.AST] = []
            value: ast.AST | None = None
            if isinstance(stmt, ast.Assign):
                targets, value = list(stmt.targets), stmt.value
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                targets, value = [stmt.target], stmt.value
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                if target.id in self.strings or target.id in self.marks:
                    self.rebound.add(target.id)
                text = self.string_of(value) if value is not None else None
                if text is not None:
                    self.strings[target.id] = text
                    continue
                kind = self.mark_value_kind(value) if value is not None else None
                if kind is not None and value is not None:
                    self.marks[target.id] = (kind, value)
                elif isinstance(value, (ast.List, ast.Tuple)):
                    self.mark_lists[target.id] = list(value.elts)

    def mark_value_kind(self, value: ast.AST) -> str | None:
        node = value.func if isinstance(value, ast.Call) else value
        kind = mark_kind(node, self.names)
        if kind is None:
            uname = unittest_mark(node, self.names)
            if uname is not None:
                kind = UNITTEST_MARKS[uname]
        if kind is None and isinstance(node, ast.Name) and node.id in self.marks:
            kind = self.marks[node.id][0]
        return kind

    def string_of(self, node: ast.AST | None, depth: int = 0) -> str | None:
        if node is None or depth > 16:
            return None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value
        if isinstance(node, ast.Name) and node.id in self.strings:
            return self.strings[node.id]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self.string_of(node.left, depth + 1)
            right = self.string_of(node.right, depth + 1)
            if left is not None and right is not None:
                return left + right
        if isinstance(node, ast.JoinedStr):
            pieces = []
            for part in node.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    pieces.append(part.value)
                elif isinstance(part, ast.FormattedValue) and part.format_spec is None:
                    inner = self.string_of(part.value, depth + 1)
                    if inner is None or part.conversion not in (-1, None):
                        return None
                    pieces.append(inner)
                else:
                    return None
            return "".join(pieces)
        return None


def keyword(call: ast.Call, name: str) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == name:
            return kw.value
    return None


def reason_from(node: ast.AST | None, resolver: Resolver) -> Reason:
    if node is None:
        return Reason(None)
    if isinstance(node, ast.Constant) and node.value is None:
        return Reason(None)
    text = resolver.string_of(node)
    if text is None:
        return Reason(None, dynamic=True)
    return Reason(text)


def unparse(node: ast.AST | None) -> str | None:
    if node is None:
        return None
    try:
        text = ast.unparse(node)
    except (RecursionError, ValueError, AttributeError):
        return "?"
    text = " ".join(text.split())
    return text if len(text) <= 120 else text[:117] + "..."


def tree_depth_ok(tree: ast.AST, limit: int = MAX_TREE_DEPTH * 8) -> bool:
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        if depth > limit:
            return False
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return True


# ------------------------------------------------------------------ Python: scanner
class PyScanner:
    def __init__(self, path: str, tree: ast.Module, source: str) -> None:
        self.path = path
        self.tree = tree
        self.lines = source.splitlines()
        self.names = imported_names(tree)
        self.resolver = Resolver(tree, self.names)
        self.entries: list[Entry] = []
        self.alias_uses: dict[str, int] = {}
        self.alias_defs: dict[str, Entry] = {}
        self.recorded: set[int] = set()
        self.stack: list[ast.AST] = []

    # -- helpers
    def add(self, node: ast.AST, target: str, kind: str, form: str, reason: Reason, **kw: Any):
        line = getattr(node, "lineno", 1)
        entry = Entry(
            path=self.path,
            line=line,
            end_line=getattr(node, "end_lineno", None) or line,
            target=target,
            kind=kind,
            form=form,
            language="python",
            reason=reason.text,
            reason_dynamic=reason.dynamic,
            reason_missing=reason.missing,
            **kw,
        )
        self.entries.append(entry)
        self.recorded.add(id(node))
        return entry

    def mark_from_value(
        self, value: ast.AST, target: str, form: str, alias: str | None = None
    ) -> bool:
        """Record a mark expression (call or bare attribute or alias name)."""
        if isinstance(value, ast.Call):
            func = value.func
            kind = mark_kind(func, self.names)
            if kind is not None:
                self.add(
                    value,
                    target,
                    kind,
                    form,
                    self.pytest_reason(kind, value),
                    alias=alias,
                    **self.xfail_details(kind, value),
                )
                return True
            uname = unittest_mark(func, self.names)
            if uname is not None:
                self.add(
                    value,
                    target,
                    UNITTEST_MARKS[uname],
                    form,
                    self.unittest_reason(uname, value),
                    alias=alias,
                    condition=self.unittest_condition(uname, value),
                )
                return True
            if isinstance(func, ast.Name) and func.id in self.resolver.marks:
                return self.alias_applied(value, func.id, target, form)
            return False
        kind = mark_kind(value, self.names)
        if kind is not None:  # bare @pytest.mark.skip / @pytest.mark.xfail
            self.add(value, target, kind, form, Reason(None), alias=alias)
            return True
        uname = unittest_mark(value, self.names)
        if uname == "expectedFailure":
            self.add(value, target, "xfail", form, Reason(None), alias=alias)
            return True
        if isinstance(value, ast.Name) and value.id in self.resolver.marks:
            return self.alias_applied(value, value.id, target, form)
        return False

    def alias_applied(self, node: ast.AST, name: str, target: str, form: str) -> bool:
        kind, value = self.resolver.marks[name]
        self.alias_uses[name] = self.alias_uses.get(name, 0) + 1
        if isinstance(value, ast.Call):
            if mark_kind(value.func, self.names) is not None:
                reason = self.pytest_reason(kind, value)
                details = self.xfail_details(kind, value)
            else:
                uname = unittest_mark(value.func, self.names) or ""
                reason = self.unittest_reason(uname, value)
                details = {"condition": self.unittest_condition(uname, value)}
        else:
            reason, details = Reason(None), {}
        self.add(node, target, kind, "alias-use", reason, alias=name, **details)
        return True

    def pytest_reason(self, kind: str, call: ast.Call) -> Reason:
        given = keyword(call, "reason")
        if given is None and kind == "skip" and call.args:
            given = call.args[0]
        return reason_from(given, self.resolver)

    def xfail_details(self, kind: str, call: ast.Call) -> dict[str, Any]:
        details: dict[str, Any] = {}
        if kind == "xfail":
            strict = keyword(call, "strict")
            if strict is None:
                details["strict"] = "default"
            elif isinstance(strict, ast.Constant) and isinstance(strict.value, bool):
                details["strict"] = "true" if strict.value else "false"
            else:
                details["strict"] = "dynamic"
            raises = keyword(call, "raises")
            if raises is not None:
                details["raises"] = unparse(raises)
        if kind in ("xfail", "skipif"):
            conds = [unparse(a) or "?" for a in call.args]
            cond = keyword(call, "condition")
            if cond is not None:
                conds.insert(0, unparse(cond) or "?")
            if conds:
                details["condition"] = " and ".join(conds)[:120]
        return details

    def unittest_reason(self, uname: str, call: ast.Call) -> Reason:
        if uname == "expectedFailure":
            return Reason(None)
        given = keyword(call, "reason")
        index = 0 if uname == "skip" else 1
        if given is None and len(call.args) > index:
            given = call.args[index]
        return reason_from(given, self.resolver)

    def unittest_condition(self, uname: str, call: ast.Call) -> str | None:
        if uname in ("skipIf", "skipUnless") and call.args:
            prefix = "unless " if uname == "skipUnless" else ""
            return (prefix + (unparse(call.args[0]) or "?"))[:120]
        return None

    def marks_argument(self, node: ast.AST, target: str) -> None:
        items: list[ast.AST]
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            items = list(node.elts)
        elif isinstance(node, ast.Name) and node.id in self.resolver.mark_lists:
            items = self.resolver.mark_lists[node.id]
        else:
            items = [node]
        for item in items:
            self.mark_from_value(item, target, "param")

    # -- walking with scope names
    def scan(self) -> list[Entry]:
        self.visit_body(self.tree.body, [])
        loads: dict[str, int] = {}
        for node in ast.walk(self.tree):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                loads[node.id] = loads.get(node.id, 0) + 1
            elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
                loads[node.attr] = loads.get(node.attr, 0) + 1
        self.exported = {
            item.value
            for node in self.tree.body
            if isinstance(node, ast.Assign)
            for target in node.targets
            if isinstance(target, ast.Name)
            and target.id == "__all__"
            and isinstance(node.value, (ast.List, ast.Tuple))
            for item in node.value.elts
            if isinstance(item, ast.Constant) and isinstance(item.value, str)
        }
        for name, entry in self.alias_defs.items():
            if not loads.get(name) and not self.alias_uses.get(name):
                entry.unused_alias = True
        return self.entries

    def visit_body(self, body: list[ast.stmt], scope: list[str]) -> None:
        for stmt in body:
            self.visit_stmt(stmt, scope)

    def visit_stmt(self, stmt: ast.stmt, scope: list[str]) -> None:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            qual = ".".join([*scope, stmt.name])
            is_class = isinstance(stmt, ast.ClassDef)
            for dec in stmt.decorator_list:
                self.mark_from_value(dec, ("class " if is_class else "") + qual, "decorator")
                self.params_in(dec, ("class " if is_class else "") + qual)
            self.visit_body(stmt.body, [*scope, stmt.name])
            return
        here = ".".join(scope) if scope else "<module>"
        self.stack.append(stmt)
        try:
            self.visit_simple(stmt, scope, here)
        finally:
            self.stack.pop()

    def visit_simple(self, stmt: ast.stmt, scope: list[str], here: str) -> None:
        if (
            isinstance(stmt, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets)
            or (
                isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name)
                and stmt.target.id == "pytestmark"
                and stmt.value is not None
            )
        ):
            self.pytestmark(stmt.value, "module" if not scope else "class " + here)
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            value = stmt.value
            if not scope and value is not None:
                for t in targets:
                    if isinstance(t, ast.Name) and t.id in self.resolver.marks:
                        before = len(self.entries)
                        if (
                            self.mark_from_value(value, "mark " + t.id, "alias", alias=t.id)
                            and len(self.entries) > before
                            and self.entries[-1].form == "alias"
                        ):
                            self.alias_defs[t.id] = self.entries[-1]
        # calls anywhere inside this statement (not nested defs, handled above)
        for node in self.calls_in(stmt):
            self.visit_call(node, here, stmt)
        for child in self.nested_defs(stmt):
            self.visit_stmt(child, scope)

    def calls_in(self, stmt: ast.stmt) -> list[ast.Call]:
        out: list[ast.Call] = []
        stack: list[ast.AST] = [stmt]
        while stack:
            node = stack.pop()
            if isinstance(node, ast.Call):
                out.append(node)
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    continue
                if isinstance(stmt, (ast.Assign,)) and child is stmt:
                    continue
                stack.append(child)
        out.sort(key=lambda c: (c.lineno, c.col_offset))
        return out

    def nested_defs(self, stmt: ast.stmt) -> list[ast.stmt]:
        out: list[ast.stmt] = []
        stack: list[ast.AST] = list(ast.iter_child_nodes(stmt))
        while stack:
            node = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                out.append(node)
                continue
            stack.extend(ast.iter_child_nodes(node))
        out.sort(key=lambda n: n.lineno)
        return out

    def pytestmark(self, value: ast.AST, target: str) -> None:
        items = list(value.elts) if isinstance(value, (ast.List, ast.Tuple)) else [value]
        for item in items:
            self.mark_from_value(item, target, "pytestmark")

    def visit_call(self, call: ast.Call, here: str, stmt: ast.stmt) -> None:
        func = pytest_func(call.func, self.names)
        if func == "param":
            marks = keyword(call, "marks")
            if marks is not None:
                self.marks_argument(marks, here)
            return
        if func in ("skip", "xfail"):
            given = keyword(call, "reason")
            if given is None and call.args:
                given = call.args[0]
            self.add(call, here, func, "call", reason_from(given, self.resolver))
            return
        if func == "importorskip":
            given = keyword(call, "reason")
            if given is None and len(call.args) > 1:
                given = call.args[1]
            module = unparse(call.args[0]) if call.args else None
            self.add(
                call,
                here,
                "importorskip",
                "call",
                reason_from(given, self.resolver),
                condition=("module " + module) if module else None,
            )
            return
        if isinstance(call.func, ast.Attribute) and call.func.attr == "skipTest":
            given = keyword(call, "reason")
            if given is None and call.args:
                given = call.args[0]
            self.add(
                call, here, "skip", "call", reason_from(given, self.resolver), alias="skipTest"
            )
            return
        if id(call) in self.recorded:
            return
        # a mark built anywhere else: marks.append(pytest.mark.xfail(...)),
        # marks = pytest.mark.xfail(...) inside a function, a list of marks
        kind = mark_kind(call.func, self.names)
        uname = None if kind is not None else unittest_mark(call.func, self.names)
        if kind is None and uname is None:
            return
        if uname is not None:
            kind = UNITTEST_MARKS[uname]
        name = self.assigned_name(call)
        form = "alias" if name else "expression"
        if uname is not None:
            self.add(
                call,
                here,
                kind,
                form,
                self.unittest_reason(uname, call),
                alias=name,
                condition=self.unittest_condition(uname, call),
            )
        else:
            self.add(
                call,
                here,
                kind,
                form,
                self.pytest_reason(kind, call),
                alias=name,
                **self.xfail_details(kind, call),
            )

    def assigned_name(self, call: ast.Call) -> str | None:
        stmt = self.stack[-1] if self.stack else None
        if isinstance(stmt, ast.Assign) and stmt.value is call:
            targets = list(stmt.targets)
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is call:
            targets = [stmt.target]
        else:
            return None
        if targets and isinstance(targets[0], ast.Name):
            return targets[0].id
        return None

    def params_in(self, node: ast.AST, target: str) -> None:
        """pytest.param(..., marks=...) anywhere inside a decorator expression."""
        todo = list(ast.iter_child_nodes(node))
        while todo:
            item = todo.pop()
            if isinstance(item, ast.Call) and pytest_func(item.func, self.names) == "param":
                marks = keyword(item, "marks")
                if marks is not None:
                    self.marks_argument(marks, target)
            todo.extend(ast.iter_child_nodes(item))


# ------------------------------------------------------------------ Rust
def strip_rust_comments(text: str) -> str:
    out = []
    in_block = 0
    for line in text.splitlines():
        result = []
        i = 0
        in_str = False
        while i < len(line):
            two = line[i : i + 2]
            if in_block:
                if two == "/*":
                    in_block += 1
                    i += 2
                    continue
                if two == "*/":
                    in_block -= 1
                    i += 2
                    continue
                i += 1
                continue
            ch = line[i]
            if in_str:
                result.append(ch)
                if ch == "\\":
                    if i + 1 < len(line):
                        result.append(line[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    in_str = False
                i += 1
                continue
            if two == "//":
                break
            if two == "/*":
                in_block = 1
                i += 2
                continue
            if ch == '"':
                in_str = True
            result.append(ch)
            i += 1
        out.append("".join(result))
    return "\n".join(out)


def rust_literal(lit: str) -> str:
    if lit.startswith("r"):
        body = lit[1:]
        hashes = len(body) - len(body.lstrip("#"))
        return body[hashes + 1 : len(body) - hashes - 1]
    body = lit[1:-1]
    try:
        return ast.literal_eval('"' + body + '"')
    except (ValueError, SyntaxError):
        return body


def scan_rust(path: str, text: str) -> list[Entry]:
    clean = strip_rust_comments(text).splitlines()
    entries: list[Entry] = []
    for index, line in enumerate(clean):
        for match in RUST_IGNORE.finditer(line):
            lit = match.group("lit")
            reason = Reason(rust_literal(lit)) if lit is not None else Reason(None)
            target = "<unknown>"
            for follow in clean[index : index + 12]:
                fn = RUST_FN.search(follow)
                if fn:
                    target = fn.group(1)
                    break
            entries.append(
                Entry(
                    path=path,
                    line=index + 1,
                    end_line=index + 1,
                    target=target,
                    kind="ignore",
                    form="attribute",
                    language="rust",
                    reason=reason.text,
                    reason_dynamic=False,
                    reason_missing=reason.missing,
                )
            )
    return entries


# ------------------------------------------------------------------ comments and refs
def python_comments(source: str) -> dict[int, str]:
    comments: dict[int, str] = {}
    try:
        import io

        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                comments[tok.start[0]] = tok.string
    except (tokenize.TokenError, IndentationError, SyntaxError, ValueError):
        pass
    return comments


def find_refs(*texts: str | None) -> list[str]:
    refs: list[str] = []
    for text in texts:
        if not text:
            continue
        for pattern in ISSUE_PATTERNS:
            for m in pattern.finditer(text):
                ref = "#" + m.group(1)
                if ref not in refs:
                    refs.append(ref)
        for m in TASK_PATTERN.finditer(text):
            if m.group(0) not in refs:
                refs.append(m.group(0))
        for m in TODO_PATTERN.finditer(text):
            ref = "TODO(" + m.group(1).strip() + ")"
            if ref not in refs:
                refs.append(ref)
    return refs


DEF_LINE = re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+(\w+)")


def header_comments(
    entry: Entry, comments: dict[int, str], lines: list[str], defs: dict[str, list[int]]
) -> list[str]:
    """Comments right above the def/class a call inside it belongs to."""
    name = entry.target.split(".")[-1]
    starts = [n for n in defs.get(name, []) if n <= entry.line]
    if not starts or entry.form not in ("call", "expression", "alias"):
        return []
    number = max(starts)
    found: list[str] = []
    number -= 1
    while number >= 1 and number >= max(starts) - 8:
        text = lines[number - 1].strip() if number - 1 < len(lines) else ""
        if text.startswith("@"):
            number -= 1
            continue
        if number in comments and text.startswith("#"):
            found.append(comments[number])
            number -= 1
            continue
        break
    return found


def attach_refs(
    entries: list[Entry],
    comments: dict[int, str],
    lines: list[str],
    defs: dict[str, list[int]] | None = None,
) -> None:
    if defs is None:
        defs = {}
        for index, text in enumerate(lines, 1):
            match = DEF_LINE.match(text)
            if match:
                defs.setdefault(match.group(1), []).append(index)
    for entry in entries:
        near: list[str] = []
        for number in range(entry.line, entry.end_line + 1):
            if number in comments:
                near.append(comments[number])
        number = entry.line - 1
        while number >= 1 and number >= entry.line - 5:
            text = lines[number - 1].strip() if number - 1 < len(lines) else ""
            if number in comments and text.startswith(("#", "//")):
                near.append(comments[number])
                number -= 1
                continue
            break
        near.extend(header_comments(entry, comments, lines, defs))
        entry.refs = find_refs(entry.reason, *near)


# ------------------------------------------------------------------ git age
class GitAge:
    def __init__(self, root: Path, now: datetime) -> None:
        self.root = root if root.is_dir() else root.parent
        self.now = now
        self.git = shutil.which("git")
        self.toplevel: Path | None = None
        self.tracked: set[str] = set()
        self.cache: dict[str, dict[int, tuple[str, int]] | None] = {}
        self.note: str | None = None
        if self.git is None:
            self.note = _("git is not installed")
            return
        top = self.run(["rev-parse", "--show-toplevel"])
        if top is None:
            self.note = _("not inside a git checkout")
            return
        self.toplevel = Path(top.strip())
        listed = self.run(["ls-files", "-z", "--", "."])
        if listed is not None:
            self.tracked = {p for p in listed.split("\0") if p}

    def run(self, args: list[str]) -> str | None:
        assert self.git is not None
        env = dict(os.environ)
        env.update({"GIT_OPTIONAL_LOCKS": "0", "LC_ALL": "C", "GIT_PAGER": "cat"})
        try:
            done = subprocess.run(
                [self.git, "--no-pager", "-C", str(self.root), *args],
                capture_output=True,
                timeout=GIT_TIMEOUT,
                check=False,
                env=env,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        if done.returncode != 0:
            return None
        return done.stdout.decode("utf-8", "replace")

    def blame(self, file: Path) -> dict[int, tuple[str, int]] | None:
        key = str(file)
        if key in self.cache:
            return self.cache[key]
        if self.toplevel is None:
            self.cache[key] = None
            return None
        try:
            relative = file.resolve().relative_to(self.toplevel.resolve()).as_posix()
        except ValueError:
            self.cache[key] = None
            return None
        if relative not in self.tracked:
            self.cache[key] = {}
            return {}
        out = self.run(["blame", "--porcelain", "--", relative])
        result: dict[int, tuple[str, int]] | None = {} if out is not None else None
        if out is not None:
            sha = ""
            times: dict[str, int] = {}
            for line in out.split("\n"):
                head = re.match(r"^([0-9a-f]{40,64}) \d+ (\d+)(?: \d+)?$", line)
                if head:
                    sha = head.group(1)
                    final = int(head.group(2))
                    continue
                if line.startswith("committer-time "):
                    times[sha] = int(line.split(" ", 1)[1])
                elif line.startswith("\t") and result is not None:
                    result[final] = (sha, times.get(sha, 0))
        self.cache[key] = result
        return result

    def apply(self, file: Path, entries: list[Entry]) -> None:
        blamed = self.blame(file)
        for entry in entries:
            if blamed is None:
                entry.age_note = self.note or _("git blame failed")
                continue
            if not blamed:
                entry.age_note = _("not tracked by git")
                continue
            found = None
            for number in range(entry.line, entry.end_line + 1):
                if number in blamed:
                    found = blamed[number]
                    break
            if found is None:
                entry.age_note = _("line not found in git blame")
                continue
            sha, when = found
            if set(sha) == {"0"}:
                entry.age_note = _("not committed yet")
                continue
            if not when:
                entry.commit = sha[:10]
                entry.age_note = _("no commit date (shallow clone?)")
                continue
            stamp = datetime.fromtimestamp(when, UTC)
            entry.commit = sha[:10]
            entry.commit_date = stamp.date().isoformat()
            entry.age_days = (self.now - stamp).days


# ------------------------------------------------------------------ report
def summarise(entries: list[Entry]) -> dict[str, Any]:
    by_kind: dict[str, int] = {}
    for entry in entries:
        by_kind[entry.kind] = by_kind.get(entry.kind, 0) + 1
    xfail = [e for e in entries if e.kind == "xfail"]
    return {
        "entries": len(entries),
        "by_kind": dict(sorted(by_kind.items())),
        "xfail": len(xfail),
        "xfail_without_reason": sum(1 for e in xfail if e.reason_missing),
        "xfail_unused_alias": sum(1 for e in xfail if e.unused_alias),
        "xfail_not_strict": sum(1 for e in xfail if e.strict not in (None, "true")),
        "skips_without_reason": sum(1 for e in entries if e.kind != "xfail" and e.reason_missing),
        "without_refs": sum(1 for e in entries if not e.refs),
        "files_with_entries": len({e.path for e in entries}),
    }


def cell(text: Any) -> str:
    if text is None:
        return ""
    return str(text).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def reason_cell(entry: Entry) -> str:
    if entry.reason_dynamic:
        return _("(computed at run time)")
    if entry.reason is None:
        return _("(none)")
    if not entry.reason.strip():
        return _("(empty)")
    return entry.reason


def age_cell(entry: Entry) -> str:
    if entry.age_days is None:
        return entry.age_note or "-"
    return f"{entry.age_days} d ({entry.commit}, {entry.commit_date})"


def render_markdown(data: dict[str, Any], entries: list[Entry]) -> str:
    s = data["summary"]
    out = [
        "# " + _("xfail and skip report"),
        "",
        _("Root: {root}").format(root=data["root"]),
        "",
        _("Entries: {n}; by kind: {kinds}").format(
            n=s["entries"], kinds=", ".join(f"{k} {v}" for k, v in s["by_kind"].items()) or "-"
        ),
        "",
        _("xfail without a reason: {n}").format(n=s["xfail_without_reason"]),
        "",
        "| "
        + " | ".join(
            [
                _("file"),
                _("line"),
                _("test"),
                _("kind"),
                _("form"),
                _("strict"),
                _("reason"),
                _("tasks"),
                _("age"),
            ]
        )
        + " |",
        "| --- | ---: | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for e in entries:
        target = e.target + (" " + _("(unused)") if e.unused_alias else "")
        out.append(
            "| "
            + " | ".join(
                [
                    cell(e.path),
                    str(e.line),
                    cell(target),
                    e.kind,
                    e.form,
                    cell(e.strict),
                    cell(reason_cell(e)),
                    cell(", ".join(e.refs)),
                    cell(age_cell(e)),
                ]
            )
            + " |"
        )
    if data["warnings"]:
        out += ["", "## " + _("Warnings"), ""]
        out += ["- " + cell(w) for w in data["warnings"]]
    return "\n".join(out) + "\n"


def render_text(data: dict[str, Any], entries: list[Entry]) -> str:
    s = data["summary"]
    out = []
    for e in entries:
        flags = []
        if e.reason_missing:
            flags.append(_("NO REASON"))
        if e.unused_alias:
            flags.append(_("unused"))
        if e.strict is not None:
            flags.append("strict=" + e.strict)
        out.append(
            f"{e.path}:{e.line}: {e.kind} [{e.form}] {e.target}"
            + (f" ({', '.join(flags)})" if flags else "")
        )
        out.append("    " + _("reason") + ": " + reason_cell(e))
        out.append(
            "    "
            + _("tasks")
            + ": "
            + (", ".join(e.refs) or "-")
            + "; "
            + _("age")
            + ": "
            + age_cell(e)
        )
    out.append(
        _(
            "entries: {n} ({kinds}); xfail without a reason: {x}; skips without a reason: {s}"
        ).format(
            n=s["entries"],
            kinds=", ".join(f"{k} {v}" for k, v in s["by_kind"].items()) or "-",
            x=s["xfail_without_reason"],
            s=s["skips_without_reason"],
        )
    )
    for w in data["warnings"]:
        out.append(_("warning") + ": " + w)
    for problem in data["problems"]:
        out.append(_("problem") + ": " + problem)
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ CLI
class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {message}", file=sys.stderr)
        raise SystemExit(2)


def parse_now(text: str) -> datetime:
    try:
        if len(text) == 10:
            day = date.fromisoformat(text)
            # the end of that day, so commits made on it are 0 days old
            return datetime(day.year, day.month, day.day, 23, 59, 59, tzinfo=UTC)
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise InputError(_("--now must be an ISO 8601 date or time")) from exc
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=UTC)
    return stamp


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="xfail_report.py",
        description=_("List xfail, skip and Rust #[ignore] marks with reason, task and git age."),
    )
    p.add_argument("root", nargs="?", default=".", help=_("repository folder or one file"))
    p.add_argument(
        "--enable", action="store_true", help=_("run even if {flag} is not 1").format(flag=ENV_FLAG)
    )
    p.add_argument("--format", choices=("text", "json", "markdown"), default="text")
    p.add_argument("--no-git", action="store_true", help=_("do not read the age from git"))
    p.add_argument("--now", help=_("time for the age, ISO 8601 (default: now)"))
    p.add_argument(
        "--kind",
        action="append",
        choices=("xfail", "skip", "skipif", "importorskip", "ignore"),
        help=_("show only these kinds (repeatable)"),
    )
    p.add_argument(
        "--include-importorskip", action="store_true", help=_("also list pytest.importorskip calls")
    )
    p.add_argument(
        "--fail-on-skip-without-reason",
        action="store_true",
        help=_("exit 1 also when a skip, skipif or ignore has no reason"),
    )
    p.add_argument(
        "--max-age-days", type=int, help=_("exit 1 when an entry is older than this many days")
    )
    return p


def imported_from(tree: ast.Module) -> dict[str, str]:
    """Local name -> module it was imported from (from X import name)."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            for alias in node.names:
                out[alias.asname or alias.name] = node.module.split(".")[-1]
    return out


def cross_file_uses(
    infos: dict[str, dict[str, Any]],
) -> list[tuple[str, Entry]]:
    """Uses of marks imported from another module, e.g. conftest.needs_restic."""
    by_module: dict[tuple[str, str], tuple[str, Entry]] = {}
    for shown, info in infos.items():
        module = Path(shown).stem
        for name, entry in info.get("aliases", {}).items():
            by_module[(module, name)] = (shown, entry)
    extra: list[tuple[str, Entry]] = []
    for shown, info in infos.items():
        tree = info.get("tree")
        if tree is None:
            continue
        imports = info.get("imports", {})
        local = set(info.get("aliases", {}))

        def lookup(name: str, imports=imports, local=local) -> tuple[str, Entry] | None:
            if name in local or name not in imports:
                return None
            return by_module.get((imports[name], name))

        candidates: list[tuple[ast.AST, str, str]] = []
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                prefix = "class " if isinstance(node, ast.ClassDef) else ""
                for dec in node.decorator_list:
                    target = dec.func if isinstance(dec, ast.Call) else dec
                    if isinstance(target, ast.Name):
                        candidates.append((dec, target.id, prefix + node.name))
            elif isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets
            ):
                items = (
                    node.value.elts
                    if isinstance(node.value, (ast.List, ast.Tuple))
                    else [node.value]
                )
                for item in items:
                    target = item.func if isinstance(item, ast.Call) else item
                    if isinstance(target, ast.Name):
                        candidates.append((item, target.id, "module"))
        used_here: list[Entry] = []
        for node, name, target in candidates:
            found = lookup(name)
            if found is None:
                continue
            _origin, source_entry = found
            source_entry.unused_alias = False
            entry = Entry(
                path=shown,
                line=node.lineno,
                end_line=getattr(node, "end_lineno", None) or node.lineno,
                target=target,
                kind=source_entry.kind,
                form="alias-use",
                language="python",
                reason=source_entry.reason,
                reason_dynamic=source_entry.reason_dynamic,
                reason_missing=source_entry.reason_missing,
                strict=source_entry.strict,
                raises=source_entry.raises,
                condition=source_entry.condition,
                alias=name,
            )
            used_here.append(entry)
        if used_here:
            attach_refs(used_here, info.get("comments", {}), info.get("lines", []))
            extra.extend((shown, e) for e in used_here)
    # an alias listed in the module's __all__ or imported elsewhere by name is used
    imported_names_all: dict[str, set[str]] = {}
    for _shown, info in infos.items():
        for local, module in info.get("imports", {}).items():
            imported_names_all.setdefault(module, set()).add(local)
    for shown, info in infos.items():
        module = Path(shown).stem
        for name, entry in info.get("aliases", {}).items():
            if name in imported_names_all.get(module, set()):
                entry.unused_alias = False
    return extra


def scan_file(
    path: Path, shown: str, warnings: list[str], info: dict[str, Any] | None = None
) -> list[Entry]:
    try:
        raw = read_regular(path)
    except OSError as exc:
        warnings.append(f"{shown}: {exc.args[0] if exc.args else exc}")
        return []
    try:
        if path.suffix == ".rs":
            text = raw.decode("utf-8")
            entries = scan_rust(shown, text)
            comments = {
                number: line[line.index("//") :]
                for number, line in enumerate(text.splitlines(), 1)
                if "//" in line
            }
            attach_refs(entries, comments, text.splitlines())
            return entries
        encoding = tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
        source = raw.decode(encoding)
        tree = ast.parse(source, filename=shown)
    except (UnicodeDecodeError, LookupError, SyntaxError, ValueError) as exc:
        warnings.append(
            _("{path}: cannot be parsed ({why})").format(path=shown, why=str(exc)[:100])
        )
        return []
    except RecursionError:
        warnings.append(_("{path}: nested too deeply").format(path=shown))
        return []
    if not tree_depth_ok(tree):
        warnings.append(_("{path}: nested too deeply").format(path=shown))
        return []
    try:
        scanner = PyScanner(shown, tree, source)
        entries = scanner.scan()
        if info is not None:
            info["aliases"] = {name: entry for name, entry in scanner.alias_defs.items()}
            info["imports"] = imported_from(tree)
            info["tree"] = tree
            info["comments"] = python_comments(source)
            info["lines"] = source.splitlines()
    except RecursionError:
        warnings.append(_("{path}: nested too deeply").format(path=shown))
        return []
    attach_refs(entries, python_comments(source), source.splitlines())
    return entries


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not (args.enable or os.environ.get(ENV_FLAG, "") == "1"):
        print(
            _("xfail_report is off; set {flag}=1 or pass --enable").format(flag=ENV_FLAG),
            file=sys.stderr,
        )
        return 2
    try:
        root = Path(args.root)
        try:
            info = os.lstat(root)
        except OSError as exc:
            raise InputError(
                _("{path}: cannot be read ({why})").format(path=root, why=exc.strerror)
            ) from exc
        if stat.S_ISLNK(info.st_mode):
            raise InputError(_("{path}: is a symbolic link, not followed").format(path=root))
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise InputError(_("{path}: is not a folder or a regular file").format(path=root))
        if stat.S_ISREG(info.st_mode) and root.suffix not in (".py", ".rs"):
            raise InputError(_("{path}: not a .py or .rs file").format(path=root))
        if args.max_age_days is not None and args.max_age_days < 0:
            raise InputError(_("--max-age-days must not be negative"))
        now = parse_now(args.now) if args.now else datetime.now(UTC)
        warnings: list[str] = []
        files = collect_files(root, warnings)
        found: list[tuple[Path, Entry]] = []
        infos: dict[str, dict[str, Any]] = {}
        paths: dict[str, Path] = {}
        for path in files:
            shown = rel(path, root)
            info: dict[str, Any] = {}
            paths[shown] = path
            for entry in scan_file(path, shown, warnings, info):
                found.append((path, entry))
            if info:
                infos[shown] = info
            if len(found) > MAX_ENTRIES:
                raise InputError(_("more than {limit} entries").format(limit=MAX_ENTRIES))
        for shown, entry in cross_file_uses(infos):
            found.append((paths[shown], entry))
    except InputError as exc:
        print(f"xfail_report: {exc}", file=sys.stderr)
        return 2
    except RecursionError:
        print("xfail_report: " + _("input nested too deeply"), file=sys.stderr)
        return 2

    if not args.no_git:
        git = GitAge(root, now)
        by_file: dict[Path, list[Entry]] = {}
        for path, entry in found:
            by_file.setdefault(path, []).append(entry)
        for path, items in by_file.items():
            git.apply(path, items)
    else:
        for _path, entry in found:
            entry.age_note = _("git age not requested")

    entries = [e for _, e in found]
    if not args.include_importorskip and not (args.kind and "importorskip" in args.kind):
        entries = [e for e in entries if e.kind != "importorskip"]
    entries.sort(key=lambda e: (e.path, e.line, e.kind))
    problems: list[str] = []
    for e in entries:
        if e.kind == "xfail" and e.reason_missing:
            problems.append(
                _("{path}:{line}: xfail without a reason").format(path=e.path, line=e.line)
            )
        elif args.fail_on_skip_without_reason and e.kind != "xfail" and e.reason_missing:
            problems.append(
                _("{path}:{line}: {kind} without a reason").format(
                    path=e.path, line=e.line, kind=e.kind
                )
            )
        if (
            args.max_age_days is not None
            and e.age_days is not None
            and e.age_days > args.max_age_days
        ):
            problems.append(
                _("{path}:{line}: older than {days} days ({age})").format(
                    path=e.path, line=e.line, days=args.max_age_days, age=e.age_days
                )
            )
    everything = entries
    if args.kind:
        entries = [e for e in entries if e.kind in args.kind]
    data = {
        "root": str(root),
        "now": now.isoformat(),
        "git": not args.no_git,
        "summary": summarise(everything),
        "problems": problems,
        "warnings": warnings,
        "entries": [e.as_dict() for e in entries],
    }
    if args.format == "json":
        sys.stdout.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    elif args.format == "markdown":
        sys.stdout.write(render_markdown(data, entries))
    else:
        sys.stdout.write(render_text(data, entries))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
