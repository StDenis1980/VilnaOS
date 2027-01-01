#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Report the tools that change the system, their risk and their refusal tests (#609, D377).

The manifests of the MCP servers live in sandro/src/sandro/manifests/*.toml and
sandro/catalogue/*.toml (read only), the same two folders that other tools read.
In addition, manifests kept directly in mcp/ and sdk/ are read: TOML files
with "tool" and [operations], or files whose name contains "manifest".

Reading and classification reuse tools/check_agent_profiles.py and
tools/check_manifests.py. Nothing is fixed or written, and no server or test is run.
A refusal test is found statically (a heuristic): a test function must show a person's
refusal, have an assertion, not be skipped or xfail, and name the operation. The report
gives the place of every test it counted.

The report is off unless VILNA_MUTATING_TOOLS_REPORT=1 or --enable is given.

Run: python3 tools/mutating_tools_report.py --enable [--root DIR] [--lang uk|en]
                                            [--json] [--strict]
Exit code: 0 no mismatch, 1 mismatches found (or, with --strict, missing refusal tests),
2 wrong call, switched off, no manifests, or input over the limits.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import posixpath
import re
import stat
import sys
import tomllib
from collections import Counter
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import check_agent_profiles as ap  # noqa: E402
import check_manifests as cm  # noqa: E402

ENABLE_ENV = "VILNA_MUTATING_TOOLS_REPORT"
ROOT = HERE.parent
MANIFEST_DIRS = (cm.MANIFEST_DIR, "sandro/catalogue")
EXTRA_DIRS = ("mcp", "sdk")
SKIP_DIRS = frozenset(
    {".git", ".venv", "venv", "__pycache__", "node_modules", "thirdparty", "target", "dist"}
)
NOT_MANIFESTS = frozenset({"pyproject.toml", "Cargo.toml"})
MAX_WALK = 100_000
MAX_MANIFESTS = 256
MAX_OPERATIONS = 10_000
MAX_SOURCE_BYTES = 2_000_000
MAX_TOTAL_TEST_BYTES = 64 * 1024 * 1024
MAX_SHOWN_TESTS = 3
LOW = frozenset({"R0", "R1"})
HIGH = frozenset({"R2", "R3", "R4"})
NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,127}")
ERROR, WARNING = "error", "warning"


class InputError(Exception):
    """The report cannot be made at all (exit code 2)."""


@dataclass
class Finding:
    kind: str
    severity: str
    path: str
    tool: str = ""
    detail: str = ""


@dataclass
class Entry:
    server: str
    operation: str
    level: str
    manifest: str
    reasons: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)

    @property
    def name(self) -> str:
        return f"{self.server}.{self.operation}"


@dataclass
class TestInfo:
    place: str
    path: str
    strings: set[str]
    code_words: str
    file_text: str


def safe_chain(root: Path, rel: str) -> bool:
    """No part of the path below root is a symbolic link."""
    current = root
    for part in Path(rel).parts:
        current = current / part
        if current.is_symlink():
            return False
    return True


def read_bytes(root: Path, rel: str, limit: int) -> bytes | None:
    try:
        path = root / rel
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return None
            data = fh.read(limit + 1)
        return data if len(data) <= limit else None
    except (OSError, ValueError):
        return None


def add(
    findings: list[Finding],
    kind: str,
    path: str,
    tool: str = "",
    detail: str = "",
    severity: str = ERROR,
) -> None:
    f = Finding(kind, severity, path, tool, detail)
    if f not in findings:
        findings.append(f)


def is_named_manifest(name: str) -> bool:
    return name.endswith(".toml") and "manifest" in name.lower()


def is_test(path: str) -> bool:
    name = posixpath.basename(path)
    return name.endswith(".py") and (name.startswith("test_") or name.endswith("_test.py"))


def list_files(root: Path, findings: list[Finding]) -> list[str]:
    files: list[str] = []
    count = 0

    def failed(err: OSError) -> None:
        raise InputError(f"cannot list a folder: {type(err).__name__}") from None

    for folder in MANIFEST_DIRS:
        if not safe_chain(root, folder):
            raise InputError(f"{folder}: symbolic link")
    for base, dirs, names in os.walk(root, onerror=failed, followlinks=False):
        rel_base = Path(base).relative_to(root).as_posix()
        rel_base = "" if rel_base == "." else rel_base + "/"
        kept = []
        for d in sorted(dirs):
            rel = rel_base + d
            if d in SKIP_DIRS or d.startswith("."):
                continue
            if (root / rel).is_symlink():
                if any(rel == x or rel.startswith(x + "/") for x in (*MANIFEST_DIRS, *EXTRA_DIRS)):
                    add(findings, "unreadable", rel, detail="symbolic link")
                continue
            kept.append(d)
        dirs[:] = kept
        for n in sorted(names):
            count += 1
            if count > MAX_WALK:
                raise InputError("too many files")
            rel = rel_base + n
            if (root / rel).is_symlink():
                central = posixpath.dirname(rel) in MANIFEST_DIRS and n.endswith(".toml")
                extra = rel.startswith(("mcp/", "sdk/")) and is_named_manifest(n)
                if not (central or extra):
                    continue
            files.append(rel)
    return sorted(files)


def find_manifests(root: Path, files: Sequence[str], findings: list[Finding]) -> list[str]:
    found: list[str] = []
    for folder in MANIFEST_DIRS:
        found += [p for p in files if posixpath.dirname(p) == folder and p.endswith(".toml")]
    for p in files:
        if not p.startswith(("mcp/", "sdk/")) or not p.endswith(".toml"):
            continue
        name = posixpath.basename(p)
        if name in NOT_MANIFESTS:
            continue
        # Tests may keep invented manifests of their own; those are not installed tools.
        if any(x in ("tests", "test", "fixtures") for x in Path(p).parts[:-1]):
            continue
        if is_named_manifest(name):
            found.append(p)
            continue
        raw = read_bytes(root, p, MAX_SOURCE_BYTES)
        if raw is None:
            add(findings, "unreadable", p)
            continue
        try:
            doc = tomllib.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError, RecursionError):
            if re.search(rb"(?m)^\s*(\[operations[\].]|tool\s*=)", raw):
                found.append(p)
            else:
                add(findings, "unreadable", p, detail="not valid TOML")
            continue
        if "tool" in doc and "operations" in doc:
            found.append(p)
    if len(found) > MAX_MANIFESTS:
        raise InputError("too many manifests")
    return found


# --- refusal tests ---------------------------------------------------------------------

ACTOR = "(?:user|users|person|people|human|owner)"
REFUSE = "(?:refus(?:e|es|ed)|den(?:y|ies|ied)|declin(?:e|es|ed)|reject(?:s|ed)?)"
HUMAN_REFUSAL = re.compile(
    rf"\b{ACTOR}(?: (?:has|have|had|says|said|answers|answered|replies|replied|clicks|clicked))?"
    rf" (?:{REFUSE}|no)\b"
    rf"|\b{REFUSE} by (?:the |a )?{ACTOR}\b"
    r"|\b(?:confirmation|consent|approval) (?:is |was |gets )?"
    r"(?:refus(?:e|es|ed)|den(?:y|ies|ied)|declined|rejected|cancel(?:l)?ed)\b"
    r"|\brefus(?:e|es|ed) (?:the )?confirmation\b"
    r"|\bdenied user\b"
    r"|людина відмови|користувач відмови|відмова людини|відмова користувача"
)
PREFILTER = re.compile(
    r"denied_user|DENY|DENIED|refus|deni|deny|declin|reject|cancel|says.no|said.no|"
    r"\bno\b|відмов|confirm|approv",
    re.IGNORECASE,
)
CONFIRM_ARGS = frozenset({"confirm", "confirmed", "confirmation", "approve", "approved"})
SKIP_MARKS = frozenset({"skip", "skipif", "xfail", "skipTest", "skip_test"})
OWN_TEST = "tools/test_mutating_tools_report.py"

Func = ast.FunctionDef | ast.AsyncFunctionDef


def normal(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9а-щьюяєіїґ]+", text.lower()))


def dotted(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        left = dotted(node.value)
        return f"{left}.{node.attr}" if left else node.attr
    if isinstance(node, ast.Call):
        return dotted(node.func)
    return ""


def disabled(nodes: Sequence[ast.AST]) -> bool:
    for root_node in nodes:
        for n in ast.walk(root_node):
            if isinstance(n, (ast.Attribute, ast.Name)):
                name = n.attr if isinstance(n, ast.Attribute) else n.id
                if name in SKIP_MARKS:
                    return True
            if isinstance(n, ast.Call) and dotted(n.func) in (
                "pytest.skip",
                "pytest.xfail",
                "pytest.importorskip",
            ):
                return True
    return False


def has_assertion(nodes: Sequence[ast.AST]) -> bool:
    for root_node in nodes:
        for n in ast.walk(root_node):
            if isinstance(n, ast.Assert):
                return True
            if isinstance(n, ast.Call):
                name = dotted(n.func)
                last = name.rsplit(".", 1)[-1]
                if last.startswith(("assert", "_assert")) or name in (
                    "pytest.raises",
                    "pytest.warns",
                ):
                    return True
    return False


def docstring(fn: ast.AST) -> str | None:
    if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
        return ast.get_docstring(fn, clean=False)
    return None


def body_nodes(fn: Func) -> list[ast.AST]:
    """The code of a test with its decorators, without its docstring."""
    body: list[ast.AST] = list(fn.body)
    if docstring(fn) is not None and body:
        body = body[1:]
    return [*fn.decorator_list, *body]


def shows_refusal(nodes: Sequence[ast.AST], descriptions: Sequence[str]) -> bool:
    if any(HUMAN_REFUSAL.search(normal(d)) for d in descriptions):
        return True
    for root_node in nodes:
        for n in ast.walk(root_node):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                if n.value == "denied_user":
                    return True
            elif isinstance(n, ast.Attribute) and (
                dotted(n) in ("Answer.DENY", "Answer.DENIED", "Answer.REFUSED")
            ):
                return True
            elif isinstance(n, ast.keyword) and n.arg in CONFIRM_ARGS:
                v = n.value
                if isinstance(v, ast.Constant) and v.value is False:
                    return True
                if (
                    isinstance(v, ast.Lambda)
                    and isinstance(v.body, ast.Constant)
                    and v.body.value is False
                ):
                    return True
    return False


def test_functions(
    body: Sequence[ast.stmt], prefix: str = ""
) -> list[tuple[str, Func, list[ast.AST]]]:
    out: list[tuple[str, Func, list[ast.AST]]] = []
    for n in body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_"):
            out.append((prefix + n.name, n, []))
        elif isinstance(n, ast.ClassDef) and (n.name.startswith("Test") or n.bases):
            for name, fn, marks in test_functions(n.body, prefix + n.name + "::"):
                class_marks: list[ast.AST] = [*n.decorator_list]
                for item in n.body:
                    if isinstance(item, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id == "pytestmark" for t in item.targets
                    ):
                        class_marks.append(item)
                out.append((name, fn, [*marks, *class_marks]))
    return out


def scan_test_file(path: str, text: str) -> list[TestInfo]:
    tree = ast.parse(text, filename=path)
    module_marks: list[ast.AST] = []
    for n in tree.body:
        if isinstance(n, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "pytestmark" for t in n.targets
        ):
            module_marks.append(n)
    constants: dict[str, ast.AST] = {}
    for n in tree.body:
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    constants[t.id] = n.value

    out: list[TestInfo] = []
    for name, fn, marks in test_functions(tree.body):
        nodes = body_nodes(fn)
        if disabled([*module_marks, *marks, *nodes]) or not has_assertion(nodes):
            continue
        docs = [fn.name, docstring(fn) or ""]
        # Only module-level constants used by the test itself are followed: a helper
        # function often serves many operations and would give false matches.
        used: list[ast.AST] = list(nodes)
        seen: set[str] = set()
        for root_node in nodes:
            for n in ast.walk(root_node):
                if isinstance(n, ast.Name) and n.id not in seen:
                    seen.add(n.id)
                    if n.id in constants:
                        used.append(constants[n.id])
        if not shows_refusal(used, docs):
            continue
        strings: set[str] = set()
        idents: list[str] = []
        for root_node in used:
            for n in ast.walk(root_node):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    strings.add(n.value)
                elif isinstance(n, ast.Name):
                    idents.append(n.id)
                elif isinstance(n, ast.Attribute):
                    idents.append(n.attr)
        idents.append(fn.name)
        out.append(TestInfo(f"{path}::{name}", path, strings, " ".join(idents), text))
    return out


def find_refusal_tests(root: Path, files: Sequence[str], findings: list[Finding]) -> list[TestInfo]:
    out: list[TestInfo] = []
    total = 0
    for p in files:
        if not is_test(p) or p == OWN_TEST:
            continue
        raw = read_bytes(root, p, MAX_SOURCE_BYTES)
        if raw is None:
            add(findings, "unreadable", p)
            continue
        total += len(raw)
        if total > MAX_TOTAL_TEST_BYTES:
            raise InputError("too much test code")
        try:
            text = raw.decode("utf-8")
            if not PREFILTER.search(text):
                continue
            out.extend(scan_test_file(p, text))
        except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError, MemoryError):
            add(findings, "unreadable", p, detail="test file cannot be parsed")
    return out


def contains_name(text: str, name: str) -> bool:
    """The whole name, not a part of a longer dotted name."""
    if name not in text:
        return False
    pattern = r"(?<![A-Za-z0-9_.-])" + re.escape(name) + r"(?![A-Za-z0-9_-]|\.[A-Za-z0-9_])"
    return re.search(pattern, text) is not None


def component(where: str | None, server: str) -> str | None:
    if where:
        parts = where.split("/")
        if len(parts) > 2 and parts[0] in EXTRA_DIRS:
            return "/".join(parts[:2])
    if server.startswith("org.vilna.mcp."):
        return "mcp/" + server.removeprefix("org.vilna.mcp.").split(".")[0]
    return None


def match_tests(
    entry: Entry, where: str | None, tests: Sequence[TestInfo], servers: Sequence[str]
) -> list[str]:
    full = entry.name
    short = entry.server.rsplit(".", 1)[-1]
    alias = f"{short}_{entry.operation}"
    base = component(where, entry.server)
    found: list[str] = []
    for t in tests:
        explicit = any(contains_name(s, full) for s in t.strings)
        named = contains_name(" ".join(t.strings), alias) or contains_name(t.code_words, alias)
        if explicit or named:
            found.append(t.place)
            continue
        local = base is not None and t.path.startswith(base + "/")
        if not local:
            # Elsewhere a bare operation name counts only when the file names this server.
            if not contains_name(t.file_text, entry.server):
                continue
            others = [
                s for s in servers if s != entry.server and contains_name(" ".join(t.strings), s)
            ]
            if others and not any(contains_name(s, entry.server) for s in t.strings):
                # The test itself names another server; don't lend it to this one.
                fully_other = any(contains_name(text, o) for text in t.strings for o in others)
                if fully_other:
                    continue
        in_string = entry.operation in t.strings
        in_name = ("_" + entry.operation + "_") in ("_" + t.place.rsplit("::", 1)[-1] + "_")
        if in_string or (local and in_name):
            found.append(t.place)
    return sorted(set(found))


# --- the report ------------------------------------------------------------------------

TEXT = {
    "en": {
        "title": "Tools that change the system",
        "header": "Tool | Risk | Refusal test | Found tests",
        "yes": "yes",
        "no": "no",
        "na": "not needed (forbidden)",
        "summary": (
            "Manifests: {manifests} read, {broken} broken. Operations: {operations}. "
            "Changing the system: {mutating} ({levels}). With a refusal test: {with_test}. "
            "Without a refusal test: {without_test}."
        ),
        "mismatches": "Mismatches",
        "none": "none",
        "unknown": "Operations whose effect is unknown",
        "error": "error",
        "warning": "warning",
        "heuristic": "Refusal tests are found by a static heuristic; the tests were not run.",
        "dry": "This report only reads; nothing was changed.",
        "broken_manifest": "broken manifest",
        "invalid_operation": "invalid operation",
        "unknown_level": "missing or unknown risk level",
        "duplicate_manifest": "the server has another manifest",
        "duplicate_level": "the same operation has different risk levels",
        "low_level": "changes something but the risk level is for reading",
        "catalogue_level": "catalogue editing; the catalogue documents in-memory edits as R1",
        "weak_level": "its words suggest a change, but the risk level is for reading",
        "readonly_level": "declared read-only but its risk level is for changes",
        "destructive_level": "destructive tool with a risk level below R3",
        "missing_manifest": (
            "the server offers this changing tool but its manifest does not name it"
        ),
        "unreadable": "cannot be read completely",
        "invalid_flag": "manifest flag is not true or false",
    },
    "uk": {
        "title": "Інструменти, які змінюють систему",
        "header": "Інструмент | Ризик | Тест відмови | Знайдені тести",
        "yes": "так",
        "no": "ні",
        "na": "не потрібен (заборонено)",
        "summary": (
            "Маніфести: прочитано {manifests}, зламаних {broken}. Операцій: {operations}. "
            "Змінюють систему: {mutating} ({levels}). З тестом відмови: {with_test}. "
            "Без тесту відмови: {without_test}."
        ),
        "mismatches": "Розбіжності",
        "none": "немає",
        "unknown": "Операції з невідомим впливом",
        "error": "помилка",
        "warning": "попередження",
        "heuristic": "Тести відмови знайдено статичною евристикою; самі тести не запускалися.",
        "dry": "Цей звіт лише читає; нічого не змінено.",
        "broken_manifest": "зламаний маніфест",
        "invalid_operation": "неправильна операція",
        "unknown_level": "рівень ризику відсутній або невідомий",
        "duplicate_manifest": "сервер має ще один маніфест",
        "duplicate_level": "та сама операція має різні рівні ризику",
        "low_level": "щось змінює, але має рівень ризику для читання",
        "catalogue_level": "редагування в каталозі; каталог описує зміни в пам'яті як R1",
        "weak_level": "слова вказують на зміну, але рівень ризику призначено для читання",
        "readonly_level": "оголошено лише для читання, але рівень ризику призначено для змін",
        "destructive_level": "руйнівний інструмент із рівнем ризику нижче за R3",
        "missing_manifest": (
            "сервер пропонує цей інструмент змін, але його маніфест його не називає"
        ),
        "unreadable": "не вдалося прочитати повністю",
        "invalid_flag": "ознака в маніфесті не є true або false",
    },
}


def build_repo(root: Path, files: Sequence[str], findings: list[Finding]) -> cm.Repo:
    usable: list[str] = []
    for p in files:
        if p.endswith(".py") or posixpath.basename(p) == "pyproject.toml":
            try:
                info = (root / p).lstat()
            except OSError:
                add(findings, "unreadable", p)
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SOURCE_BYTES:
                add(findings, "unreadable", p)
                continue
            if p.endswith(".py"):
                usable.append(p)
            else:
                raw = read_bytes(root, p, MAX_SOURCE_BYTES)
                try:
                    doc = tomllib.loads(raw.decode("utf-8")) if raw is not None else None
                except (UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError, RecursionError):
                    doc = None
                if doc is None:
                    add(findings, "unreadable", p)
                elif isinstance(doc.get("project", {}), dict):
                    usable.append(p)
                else:
                    add(findings, "unreadable", p)
    return cm.Repo(
        root=root,
        tracked=usable,
        py_files=[p for p in usable if p.endswith(".py")],
        scripts=cm.script_modules(root, usable),
    )


def load(root: Path, p: str, findings: list[Finding]) -> dict | None:
    try:
        data, problem = ap.read_manifest(root, p)
    except (ValueError, RecursionError):
        data, problem = None, cm.Problem(p, "not a readable manifest")
    if data is not None and (not NAME.fullmatch(data["tool"]) or not data["operations"]):
        data, problem = None, cm.Problem(p, "bad tool name or no operations")
    if data is None:
        detail = problem.message if problem else "cannot read"
        add(findings, "broken_manifest", p, detail=detail)
    return data


def build(root: Path, strict: bool = False) -> dict:
    findings: list[Finding] = []
    files = list_files(root, findings)
    paths = find_manifests(root, files, findings)
    if not paths:
        raise InputError("no manifests found")
    repo = build_repo(root, files, findings)
    servers: dict[str, tuple[str, dict]] = {}
    entries: list[Entry] = []
    where_of: dict[int, str | None] = {}
    unknown: list[str] = []
    read_count = broken = operations = 0
    cache: dict[str, cm.Server | None] = {}

    for p in paths:
        data = load(root, p, findings)
        if data is None:
            broken += 1
            continue
        read_count += 1
        server_name: str = data["tool"]
        ops: dict = data["operations"]
        operations += len(ops)
        if operations > MAX_OPERATIONS:
            raise InputError("too many operations")
        launch = data.get("launch")
        key = json.dumps(launch, sort_keys=True, default=str)
        if key not in cache:
            server, problem = ap.server_of(p, launch, repo)
            cache[key] = server if isinstance(server, cm.Server) else None
            if problem:
                add(findings, "unreadable", p, detail=problem.message)
        srv = cache[key]
        if isinstance(launch, dict):
            module = launch.get("module")
            if not isinstance(module, str):
                program = launch.get("program")
                module = repo.scripts.get(program) if isinstance(program, str) else None
            if isinstance(module, str):
                candidates = cm.module_candidates(module, repo.py_files)
                if len(candidates) > 1:
                    add(
                        findings,
                        "unreadable",
                        p,
                        detail="several server modules: " + ", ".join(candidates),
                        severity=WARNING,
                    )
                if srv is not None:
                    for source in cm.server_files(srv.where, repo.py_files):
                        raw = read_bytes(root, source, MAX_SOURCE_BYTES)
                        try:
                            if raw is None:
                                raise ValueError("cannot read")
                            ast.parse(raw.decode("utf-8"), filename=source)
                        except (
                            UnicodeDecodeError,
                            SyntaxError,
                            ValueError,
                            RecursionError,
                            MemoryError,
                        ):
                            add(
                                findings,
                                "unreadable",
                                source,
                                detail="server code cannot be parsed",
                            )

        previous = servers.get(server_name)
        if previous:
            add(findings, "duplicate_manifest", p, server_name, detail=previous[0])
        else:
            servers[server_name] = (p, data)

        for op_name, op in sorted(ops.items()):
            full = f"{server_name}.{op_name}"
            if not isinstance(op, dict) or not NAME.fullmatch(op_name):
                add(findings, "invalid_operation", p, full if NAME.fullmatch(op_name) else "")
                continue
            level = cm.operation_level(op)
            level_text = level if level is not None else "unknown"
            if level is None:
                add(findings, "unknown_level", p, full)
            for flag in ("undoable", "reversible", "egress"):
                if flag in op and not isinstance(op[flag], bool):
                    add(findings, "invalid_flag", p, full, detail=flag)
            if previous:
                old = previous[1]["operations"].get(op_name)
                if isinstance(old, dict):
                    old_level = cm.operation_level(old) or "unknown"
                    if old_level != level_text:
                        add(
                            findings,
                            "duplicate_level",
                            p,
                            full,
                            detail=f"{old_level} ({previous[0]}) / {level_text}",
                        )

            tool = srv.tools.get(op_name) if srv else None
            hints = dict(tool.hints) if tool else None
            writes, reasons = ap.effect(op_name, op, hints)
            mutating = writes == "yes"
            if level in HIGH and not mutating:
                # Sandro itself treats every R2-R4 operation as changing the state.
                mutating = True
                reasons = [*reasons, f"manifest: level {level}"]
                if writes == "no":
                    add(
                        findings,
                        "readonly_level",
                        p,
                        full,
                        detail=f"{level_text}; " + "; ".join(reasons[:-1]),
                        severity=WARNING,
                    )
            if level is None and writes == "unknown":
                mutating = True
                reasons = ["unknown level and effect"]
            if not mutating:
                if writes == "unknown" and level != cm.FORBIDDEN:
                    unknown.append(full)
                continue

            entry = Entry(server_name, op_name, level_text, p, list(reasons))
            entries.append(entry)
            where_of[id(entry)] = srv.where if srv else None

            if level in LOW:
                detail = f"{level}; " + "; ".join(reasons)
                if p.startswith("sandro/catalogue/") and level == "R1":
                    add(findings, "catalogue_level", p, full, detail, WARNING)
                elif all(r.startswith("word:") for r in reasons):
                    add(findings, "weak_level", p, full, detail, WARNING)
                else:
                    add(findings, "low_level", p, full, detail, ERROR)
            for issue in cm.check_levels(p, {op_name: op}, srv):
                if issue.rule == "destructive-level":
                    add(findings, "destructive_level", p, full, detail=level_text)
                elif issue.rule == "read-only-level" and level in HIGH:
                    add(
                        findings,
                        "readonly_level",
                        p,
                        full,
                        detail=f"{level_text}; server: readOnlyHint",
                        severity=WARNING,
                    )

        # A server may offer changing tools that its manifest does not declare.
        if srv is not None:
            declared = set(ops)
            if previous:
                declared |= set(previous[1]["operations"])
            for op_name, tool in sorted(srv.tools.items()):
                if op_name in declared or not NAME.fullmatch(op_name):
                    continue
                writes, reasons = ap.effect(op_name, {}, dict(tool.hints))
                if writes == "yes":
                    full = f"{server_name}.{op_name}"
                    if any(e.name == full for e in entries):
                        continue
                    entry = Entry(server_name, op_name, "unknown", p, list(reasons))
                    entries.append(entry)
                    where_of[id(entry)] = srv.where
                    add(findings, "missing_manifest", p, full, detail=srv.where, severity=WARNING)

    tests = find_refusal_tests(root, files, findings)
    server_names = sorted(servers)
    for e in entries:
        e.tests = match_tests(e, where_of[id(e)], tests, server_names)
    entries.sort(key=lambda e: (e.name, e.manifest))
    findings.sort(key=lambda f: (f.severity != ERROR, f.path, f.tool, f.kind, f.detail))

    required = [e for e in entries if e.level != cm.FORBIDDEN]
    with_test = sum(1 for e in required if e.tests)
    without = len(required) - with_test
    errors = sum(1 for f in findings if f.severity == ERROR)
    summary = {
        "manifests": read_count,
        "broken": broken,
        "operations": operations,
        "mutating": len(entries),
        "levels": dict(sorted(Counter(e.level for e in entries).items())),
        "with_test": with_test,
        "without_test": without,
        "forbidden": len(entries) - len(required),
        "errors": errors,
        "warnings": len(findings) - errors,
        "unknown_effect": len(unknown),
    }
    code = 1 if errors or (strict and (findings or without)) else 0
    return {
        "summary": summary,
        "tools": [
            {
                "tool": e.name,
                "server": e.server,
                "operation": e.operation,
                "risk": e.level,
                "manifest": e.manifest,
                "reasons": e.reasons,
                "refusal_test": bool(e.tests),
                "refusal_test_required": e.level != cm.FORBIDDEN,
                "tests": e.tests,
            }
            for e in entries
        ],
        "mismatches": [
            {
                **asdict(f),
                "message": {lang: TEXT[lang][f.kind] for lang in ("uk", "en")},
            }
            for f in findings
        ],
        "unknown_effect": sorted(unknown),
        "heuristic": True,
        "exit_code": code,
    }


def render(report: dict, lang: str) -> str:
    t = TEXT[lang]
    c = ap.clean

    def show(value: object, limit: int = 400) -> str:
        return c(str(value), limit)

    lines = [t["title"], ""]
    headers = t["header"].split(" | ")
    lines += ["| " + " | ".join(headers) + " |", "| --- | --- | --- | --- |"]
    for e in report["tools"]:
        if not e["refusal_test_required"]:
            state = t["na"]
        else:
            state = t["yes"] if e["refusal_test"] else t["no"]
        shown = ", ".join(show(x) for x in e["tests"][:MAX_SHOWN_TESTS])
        if len(e["tests"]) > MAX_SHOWN_TESTS:
            shown += f" (+{len(e['tests']) - MAX_SHOWN_TESTS})"
        lines.append(f"| {show(e['tool'])} | {show(e['risk'])} | {state} | {shown or '-'} |")
    lines += ["", t["mismatches"] + ":"]
    if not report["mismatches"]:
        lines.append("- " + t["none"])
    for f in report["mismatches"]:
        subject = f["tool"] or f["path"]
        line = f"- [{t[f['severity']]}] {show(subject)}: {t[f['kind']]}"
        if f["detail"]:
            line += f" ({show(f['detail'])})"
        if f["tool"]:
            line += f" [{show(f['path'])}]"
        lines.append(line)
    if report["unknown_effect"]:
        lines += ["", t["unknown"] + ": " + ", ".join(show(x) for x in report["unknown_effect"])]
    values = dict(report["summary"])
    values["levels"] = ", ".join(f"{k}: {v}" for k, v in values["levels"].items()) or t["none"]
    lines += ["", t["summary"].format(**values), t["heuristic"], t["dry"]]
    return "\n".join(lines) + "\n"


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {ap.clean(message)}\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = Parser(description="Report tools that change the system (read only).")
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    parser.add_argument("--lang", choices=("uk", "en"), default="uk")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument(
        "--strict", action="store_true", help="also return 1 for warnings and missing refusal tests"
    )
    parser.add_argument("--enable", action="store_true", help=f"run the report (or {ENABLE_ENV}=1)")
    args = parser.parse_args(argv)
    if not args.enable and os.environ.get(ENABLE_ENV) != "1":
        print(f"switched off; set {ENABLE_ENV}=1 or use --enable", file=sys.stderr)
        return 2
    try:
        root = args.root.resolve()
        if not root.is_dir():
            raise InputError("root is not a directory")
        report = build(root, strict=args.strict)
    except (InputError, OSError, ValueError, RecursionError) as err:
        print(f"error: {ap.clean(str(err))}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render(report, args.lang), end="")
    return int(report["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
