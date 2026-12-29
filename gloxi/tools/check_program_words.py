#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that every Vilna program the model sees has word stems in every language.

Gloxi offers the local model at most eight program functions at a time and
picks them by the stems in ``gloxi/src/gloxi/data/program_words.toml``. A
program without stems is chosen only from its English descriptions, so a
message in another language never brings its functions to the model.

This check reads the stems file, the security-layer manifests
(``sandro/src/sandro/manifests``) and the ``TOOLS`` lists under ``mcp/``,
without importing or running the servers. For every program the model can
be offered, and every operation of that program, it requires:

* a list of stems, including a non-empty group for each of the 14 language
  lines of the file (uk, en, es, pl, de, fr, it, ro, cs, lt, ca with
  Valencian, gl, eu, pt — Catalan and Valencian share one line);
* no stem shorter than three letters, unless it ends in ``$`` (a whole-word
  match);
* no operation stem that would appear in more than half of the operations
  the model sees (``gloxi.tools._scores`` then drops it as too common, and
  it selects nothing).

Gaps already on the current main are LEGACY warnings. New gaps, short
stems, common stems and stems for an unknown program or operation are
errors. Built-in tools that Gloxi does not turn into program functions
(files, backup, the network tool) and MCP packages with no security-layer
manifest (the installer) are reported, but do not need stems: the model
never chooses them this way.

Run: python3 gloxi/tools/check_program_words.py [--root DIR] [--words FILE] [--strict]
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call.
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
import tomllib
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

_SRC = Path(__file__).resolve().parent.parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from gloxi.tools import MODEL_OPERATIONS, NOT_GENERIC  # noqa: E402

# The fifteen languages Gloxi ships. The stems file gives Catalan and
# Valencian one shared line, in this order (see the header of the file).
LANGUAGE_LINES: tuple[str, ...] = (
    "uk",
    "en",
    "es",
    "pl",
    "de",
    "fr",
    "it",
    "ro",
    "cs",
    "lt",
    "ca",
    "gl",
    "eu",
    "pt",
)
CA_SHARED = "ca@valencia"
LANGUAGE_LABEL = {lang: lang for lang in LANGUAGE_LINES}
LANGUAGE_LABEL["ca"] = "ca (with Valencian)"

WORDS_REL = Path("gloxi/src/gloxi/data/program_words.toml")
MANIFESTS_REL = Path("sandro/src/sandro/manifests")
WORDS_IN_GLOXI = Path("src/gloxi/data/program_words.toml")

# (tool, operation) gaps already on main 5c3e5fb. operation "" is the
# program-wide list. Fill the stems, then delete the line.
LEGACY_MISSING: frozenset[tuple[str, str]] = frozenset(
    {
        ("org.vilna.mcp.apps", ""),
        ("org.vilna.mcp.apps", "search"),
        ("org.vilna.mcp.apps", "describe"),
        ("org.vilna.mcp.apps", "list_installed"),
        ("org.vilna.mcp.apps", "install"),
        ("org.vilna.mcp.apps", "update"),
        ("org.vilna.mcp.apps", "uninstall"),
        ("org.vilna.mcp.apps", "restore"),
        ("org.vilna.mcp.apps", "add_remote"),
        ("org.vilna.mcp.apps", "install_from_file"),
        ("org.vilna.mcp.atspi", ""),
        ("org.vilna.mcp.atspi", "list_windows"),
        ("org.vilna.mcp.atspi", "read_window"),
        ("org.vilna.mcp.atspi", "describe"),
        ("org.vilna.mcp.atspi", "activate"),
        ("org.vilna.mcp.atspi", "set_text"),
        ("org.vilna.mcp.atspi", "restore"),
        ("org.vilna.mcp.desktop", ""),
        ("org.vilna.mcp.desktop", "battery"),
        ("org.vilna.mcp.desktop", "notify"),
        ("org.vilna.mcp.desktop", "media_status"),
        ("org.vilna.mcp.desktop", "media_control"),
        ("org.vilna.mcp.desktop", "lock_screen"),
        ("org.vilna.mcp.launcher", ""),
        ("org.vilna.mcp.launcher", "launch"),
        ("org.vilna.mcp.portals", ""),
        ("org.vilna.mcp.portals", "list"),
        ("org.vilna.mcp.portals", "revoke"),
        ("org.vilna.mcp.portals", "grant"),
        ("org.vilna.mcp.portals", "restore"),
        ("org.vilna.mcp.vpn", "status"),
        ("org.vilna.mcp.vpn", "killswitch_on"),
        ("org.vilna.mcp.vpn", "killswitch_off"),
        ("org.vilna.mcp.vpn", "allow_lan"),
        ("org.vilna.mcp.vpn", "forget_lan"),
        ("org.vilna.mcp.vpn", "open_portal"),
        ("org.vilna.mcp.vpn", "set_dns"),
        ("org.vilna.mcp.vpn", "dns_plain"),
        ("org.vilna.mcp.vpn", "start_provider"),
        ("org.vilna.mcp.mail", "list_accounts"),
        ("org.vilna.mcp.mail", "list_folders"),
        ("org.vilna.mcp.mail", "restore"),
        ("org.vilna.mcp.calendar", "list_calendars"),
        ("org.vilna.mcp.calendar", "restore"),
        ("org.vilna.mcp.settings", "get"),
        ("org.vilna.mcp.settings", "set_accent_color"),
        ("org.vilna.mcp.settings", "set_output"),
        ("org.vilna.mcp.settings", "set_event_sounds"),
        ("org.vilna.mcp.settings", "set_sound_theme"),
        ("org.vilna.mcp.settings", "set_sound"),
        ("org.vilna.mcp.settings", "restore"),
        ("org.vilna.mcp.system", "restore"),
        ("org.vilna.mcp.reminders", "restore"),
    }
)

STEM_LINE = re.compile(r'"((?:[^"\\]|\\.)*)"')


@dataclass(frozen=True)
class Problem:
    path: str
    message: str
    warning: bool = False
    rule: str = ""

    def __str__(self) -> str:
        return f"{self.path}: {'warning: ' if self.warning else ''}{self.message}"


@dataclass(frozen=True)
class Program:
    tool: str
    operations: tuple[str, ...]
    source: str  # manifest path, relative to the checkout when possible


@dataclass(frozen=True)
class StemList:
    """Stems of one program or one operation, with the 14 language lines."""

    stems: tuple[str, ...]
    # The last 14 stem-lines, in LANGUAGE_LINES order. Shorter if lines are missing.
    lines: tuple[tuple[str, ...], ...]


@dataclass
class Report:
    problems: list[Problem]
    offered: list[Program]
    built_in: list[str]
    unlisted: list[tuple[str, tuple[str, ...]]]  # MCP packages the model never sees
    words_path: str


def fold(text: str) -> str:
    """Lower case without accents, as ``gloxi.tools._fold`` does for messages."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def find_root(start: Path | None = None) -> Path | None:
    """The VilnaOS checkout: has the stems file and the security-layer manifests."""
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if _looks_like_root(candidate):
            return candidate
    bundled = Path(__file__).resolve().parent.parent.parent
    if _looks_like_root(bundled):
        return bundled
    return None


def _looks_like_root(path: Path) -> bool:
    return (path / WORDS_REL).is_file() and (path / MANIFESTS_REL).is_dir()


def words_path_for(root: Path) -> Path:
    if (root / WORDS_REL).is_file():
        return root / WORDS_REL
    if (root / WORDS_IN_GLOXI).is_file():
        return root / WORDS_IN_GLOXI
    return root / WORDS_REL


def relpath(path: Path, root: Path | None) -> str:
    if root is not None:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    return path.as_posix()


def load_manifests(root: Path) -> dict[str, Program]:
    """Programs and operations from the security-layer manifests."""
    folder = root / MANIFESTS_REL
    if not folder.is_dir():
        raise FileNotFoundError(f"security-layer manifests not found: {folder}")
    out: dict[str, Program] = {}
    for path in sorted(folder.glob("*.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        tool = data.get("tool")
        if not isinstance(tool, str) or not tool:
            continue
        operations = data.get("operations")
        names = tuple(operations) if isinstance(operations, dict) else ()
        out[tool] = Program(tool, names, relpath(path, root))
    return out


def mcp_tool_files(root: Path) -> list[Path]:
    """Python files under ``mcp/`` that assign ``TOOLS``."""
    base = root / "mcp"
    if not base.is_dir():
        return []
    found: list[Path] = []
    for path in sorted(base.rglob("*.py")):
        posix = path.as_posix()
        if "/tests/" in posix or path.name.startswith("test_"):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if "\nTOOLS =" in text or text.startswith("TOOLS ="):
            found.append(path)
    return found


def parse_mcp_tools(path: Path) -> tuple[str, ...]:
    """Operation names from a ``TOOLS = [...]`` assignment."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: list[str] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not any(isinstance(t, ast.Name) and t.id == "TOOLS" for t in node.targets):
            continue
        if not isinstance(node.value, ast.List):
            continue
        for elt in node.value.elts:
            name = _tool_name(elt)
            if name:
                names.append(name)
    return tuple(dict.fromkeys(names))


def _tool_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Call) and node.args:
        return _const_str(node.args[0])
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values, strict=False):
            if _const_str(key) == "name":
                return _const_str(value)
    return None


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def load_mcp_operations(root: Path) -> dict[Path, tuple[str, ...]]:
    out: dict[Path, tuple[str, ...]] = {}
    for path in mcp_tool_files(root):
        try:
            names = parse_mcp_tools(path)
        except (OSError, SyntaxError, ValueError):
            continue
        if names:
            out[path] = names
    return out


def parse_words_file(path: Path) -> dict[str, dict[str, StemList]]:
    """Program and operation stem lists, with language lines from the source."""
    text = path.read_text(encoding="utf-8")
    data = tomllib.loads(text)
    groups = _language_groups(text)
    out: dict[str, dict[str, StemList]] = {}
    for tool, entry in data.items():
        if not isinstance(tool, str) or not isinstance(entry, dict):
            continue
        lists: dict[str, StemList] = {}
        words = entry.get("words")
        if isinstance(words, list):
            lists[""] = _stem_list(words, groups.get((tool, "words"), ()))
        operations = entry.get("operations")
        if isinstance(operations, dict):
            for name, stems in operations.items():
                if isinstance(name, str) and isinstance(stems, list):
                    lists[name] = _stem_list(stems, groups.get((tool, name), ()))
        out[tool] = lists
    return out


def _stem_list(raw: list[object], lines: tuple[tuple[str, ...], ...]) -> StemList:
    stems = tuple(w for w in raw if isinstance(w, str) and w)
    return StemList(stems=stems, lines=lines)


def _language_groups(text: str) -> dict[tuple[str, str], tuple[tuple[str, ...], ...]]:
    """The last 14 stem-lines of each list, in the file's language order.

    Extra stem-lines before those fourteen (a wrapped first language, or a
    second group of stems with a comment) are allowed and are not assigned
    to a language.
    """
    out: dict[tuple[str, str], tuple[tuple[str, ...], ...]] = {}
    tool = ""
    for kind, name, body in _iter_lists(text):
        if kind == "tool":
            tool = name
            continue
        if kind == "ops_header":
            tool = name
            continue
        if not tool:
            continue
        lines = _stem_lines(body)
        grid = lines[-len(LANGUAGE_LINES) :] if lines else ()
        out[(tool, name)] = grid
    return out


def _iter_lists(text: str) -> Iterable[tuple[str, str, str]]:
    """Yield (kind, name, body) for section headers and ``name = [ ... ]`` lists."""
    i = 0
    header = re.compile(
        r"(?m)^[ \t]*\[(?:\"([^\"]+)\"|'([^']+)')(?:\.operations)?\]"
        r"|^[ \t]*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*\["
    )
    while True:
        match = header.search(text, i)
        if not match:
            return
        if match.group(1) or match.group(2):
            name = match.group(1) or match.group(2)
            kind = "ops_header" if ".operations]" in match.group(0) else "tool"
            yield kind, name, ""
            i = match.end()
            continue
        name = match.group(3)
        start = match.end() - 1  # the opening [
        end = _matching_bracket(text, start)
        if end is None:
            return
        yield "list", name, text[start : end + 1]
        i = end + 1


def _matching_bracket(text: str, start: int) -> int | None:
    depth = 0
    in_str = False
    escape = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escape:
                escape = False
            elif ch == "\\":
                escape = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i
    return None


def _stem_lines(body: str) -> tuple[tuple[str, ...], ...]:
    lines: list[tuple[str, ...]] = []
    for raw in body.splitlines():
        stripped = raw.strip()
        if not stripped or stripped in {"[", "]", "[]", "[],"} or stripped.startswith("#"):
            continue
        found = tuple(_unescape(m.group(1)) for m in STEM_LINE.finditer(stripped))
        if found:
            lines.append(found)
    return tuple(lines)


def _unescape(text: str) -> str:
    try:
        return ast.literal_eval(f'"{text}"')
    except (SyntaxError, ValueError):
        return text.encode("utf-8").decode("unicode_escape")


def check_words(
    *,
    root: Path,
    words: Path,
    manifests: dict[str, Program] | None = None,
    mcp: dict[Path, tuple[str, ...]] | None = None,
    not_generic: frozenset[str] | None = None,
) -> Report:
    skipped = not_generic if not_generic is not None else NOT_GENERIC
    programs = manifests if manifests is not None else load_manifests(root)
    mcp_ops = mcp if mcp is not None else load_mcp_operations(root)
    path = relpath(words, root)
    problems: list[Problem] = []

    try:
        parsed = parse_words_file(words)
    except FileNotFoundError:
        problems.append(Problem(path, "stems file is missing", rule="missing-file"))
        return Report(problems, [], sorted(skipped & set(programs)), [], path)
    except (OSError, tomllib.TOMLDecodeError) as err:
        problems.append(Problem(path, f"cannot read stems file: {err}", rule="bad-file"))
        return Report(problems, [], sorted(skipped & set(programs)), [], path)

    offered = [_model_sees(p) for t, p in sorted(programs.items()) if t not in skipped]
    built_in = sorted(t for t in programs if t in skipped)
    unlisted = _unlisted_mcp(root, programs, mcp_ops)

    for program in offered:
        entry = parsed.get(program.tool, {})
        problems += _check_entry(path, program, entry)

    problems += _check_stem_quality(path, parsed, offered)
    problems += _check_unknown(path, parsed, programs, skipped)
    problems += _check_mcp_drift(root, programs, mcp_ops)

    for tool in built_in:
        source = programs[tool].source
        problems.append(
            Problem(
                source,
                f"{tool} is built in and is not offered as a program function; "
                "word stems are not required",
                warning=True,
                rule="not-offered",
            )
        )
    for source, names in unlisted:
        problems.append(
            Problem(
                source,
                f"MCP operations {', '.join(names)} have no security-layer "
                "manifest; the model never sees them, so word stems are not required",
                warning=True,
                rule="unlisted",
            )
        )

    return Report(problems, offered, built_in, unlisted, path)


def _unlisted_mcp(
    root: Path, programs: dict[str, Program], mcp_ops: dict[Path, tuple[str, ...]]
) -> list[tuple[str, tuple[str, ...]]]:
    """TOOLS lists whose operations are not those of any manifest (e.g. installer)."""
    known = {op for program in programs.values() for op in program.operations}
    # A file whose names are a subset of one manifest is that program's source.
    listed_sets = [set(p.operations) for p in programs.values()]
    out: list[tuple[str, tuple[str, ...]]] = []
    for path, names in sorted(mcp_ops.items(), key=lambda item: relpath(item[0], root)):
        got = set(names)
        if any(got <= listed or listed <= got for listed in listed_sets):
            continue
        if got <= known:
            continue
        out.append((relpath(path, root), names))
    return out


def _check_entry(path: str, program: Program, entry: dict[str, StemList]) -> list[Problem]:
    problems: list[Problem] = []
    program_list = entry.get("")
    if program_list is None or not program_list.stems:
        problems.append(
            _gap(
                path,
                program.tool,
                "",
                "missing-program",
                f"{program.tool} has no program-wide word stems",
            )
        )
    else:
        problems += _check_languages(path, program.tool, "", program_list)
    for name in program.operations:
        op_list = entry.get(name)
        if op_list is None or not op_list.stems:
            problems.append(
                _gap(
                    path,
                    program.tool,
                    name,
                    "missing-operation",
                    f"{program.tool} operation {name} has no word stems",
                )
            )
        else:
            problems += _check_languages(path, program.tool, name, op_list)
    return problems


def _model_sees(program: Program) -> Program:
    """Only the operations Gloxi offers the model (gloxi.tools.MODEL_OPERATIONS)."""
    only = MODEL_OPERATIONS.get(program.tool)
    if only is None:
        return program
    return replace(program, operations=tuple(n for n in program.operations if n in only))


def _check_languages(path: str, tool: str, operation: str, listing: StemList) -> list[Problem]:
    problems: list[Problem] = []
    where = tool if not operation else f"{tool} operation {operation}"
    if len(listing.lines) < len(LANGUAGE_LINES):
        missing = LANGUAGE_LINES[len(listing.lines) :]
        labels = ", ".join(LANGUAGE_LABEL[lang] for lang in missing)
        problems.append(
            _gap(
                path,
                tool,
                operation,
                "missing-language",
                f"{where} is missing stem lines for {labels}",
            )
        )
        return problems
    for lang, group in zip(LANGUAGE_LINES, listing.lines, strict=False):
        if not group:
            problems.append(
                _gap(
                    path,
                    tool,
                    operation,
                    "missing-language",
                    f"{where} has no stems for {LANGUAGE_LABEL[lang]}",
                )
            )
    return problems


def _gap(path: str, tool: str, operation: str, rule: str, message: str) -> Problem:
    legacy = (tool, operation) in LEGACY_MISSING
    suffix = " (LEGACY)" if legacy else ""
    return Problem(path, message + suffix, warning=legacy, rule=rule)


def _check_stem_quality(
    path: str, parsed: dict[str, dict[str, StemList]], offered: Sequence[Program]
) -> list[Problem]:
    problems: list[Problem] = []
    offered_ops: list[tuple[str, str]] = [
        (program.tool, name) for program in offered for name in program.operations
    ]
    op_counts: Counter[str] = Counter()
    for tool, name in offered_ops:
        listing = parsed.get(tool, {}).get(name)
        if listing is None:
            continue
        for stem in dict.fromkeys(fold(s) for s in listing.stems):
            op_counts[stem] += 1
    total = len(offered_ops)
    seen_program: dict[str, str] = {}

    for tool, lists in parsed.items():
        for operation, listing in lists.items():
            where = tool if not operation else f"{tool} operation {operation}"
            for stem in listing.stems:
                problems += _check_one_stem(path, where, stem)
                folded = fold(stem)
                if operation == "":
                    other = seen_program.get(folded)
                    if other is not None and other != tool:
                        problems.append(
                            Problem(
                                path,
                                f"program-wide stem {stem!r} is shared by {other} and {tool}",
                                rule="shared-program-stem",
                            )
                        )
                    else:
                        seen_program[folded] = tool
            if operation and total > 1:
                for stem in dict.fromkeys(fold(s) for s in listing.stems):
                    if op_counts[stem] * 2 > total:
                        problems.append(
                            Problem(
                                path,
                                f"{where} stem {stem!r} appears in "
                                f"{op_counts[stem]} of {total} operations; "
                                "the picker would drop it as too common",
                                rule="common-stem",
                            )
                        )
    return problems


def _check_one_stem(path: str, where: str, stem: str) -> list[Problem]:
    problems: list[Problem] = []
    if stem != stem.strip() or " " in stem:
        problems.append(Problem(path, f"{where} stem {stem!r} has spaces", rule="bad-stem"))
    if stem.count("$") > 1 or (stem and "$" in stem[:-1]):
        problems.append(
            Problem(
                path,
                f"{where} stem {stem!r} may have '$' only at the end",
                rule="bad-stem",
            )
        )
    core = stem.rstrip("$")
    if not core:
        problems.append(Problem(path, f"{where} has an empty stem", rule="bad-stem"))
    elif len(fold(core)) < 3 and not stem.endswith("$"):
        problems.append(
            Problem(
                path,
                f"{where} stem {stem!r} is shorter than 3 letters "
                "(mark a whole-word match with '$')",
                rule="short-stem",
            )
        )
    return problems


def _check_unknown(
    path: str,
    parsed: dict[str, dict[str, StemList]],
    programs: dict[str, Program],
    skipped: frozenset[str],
) -> list[Problem]:
    problems: list[Problem] = []
    for tool, lists in parsed.items():
        if tool not in programs:
            problems.append(
                Problem(
                    path,
                    f"{tool} is not a security-layer program",
                    rule="unknown-program",
                )
            )
            continue
        if tool in skipped:
            problems.append(
                Problem(
                    path,
                    f"{tool} is built in and is not offered as a program function; "
                    "stems here would be unused and fail the existing tests",
                    rule="not-offered-stems",
                )
            )
            continue
        known = set(programs[tool].operations)
        for operation in lists:
            if operation and operation not in known:
                problems.append(
                    Problem(
                        path,
                        f"{tool} has stems for unknown operation {operation}",
                        rule="unknown-operation",
                    )
                )
    return problems


def _check_mcp_drift(
    root: Path, programs: dict[str, Program], mcp_ops: dict[Path, tuple[str, ...]]
) -> list[Problem]:
    """Warn when a manifest and the matching MCP ``TOOLS`` list disagree."""
    problems: list[Problem] = []
    by_names = {frozenset(p.operations): p for p in programs.values() if p.operations}
    for path, names in mcp_ops.items():
        key = frozenset(names)
        program = by_names.get(key)
        if program is None:
            # Try a unique exact tool match by set equality against any program
            matches = [p for p in programs.values() if set(p.operations) == set(names)]
            program = matches[0] if len(matches) == 1 else None
        if program is None:
            continue
        missing = [n for n in program.operations if n not in set(names)]
        extra = [n for n in names if n not in set(program.operations)]
        rel = relpath(path, root)
        if missing:
            problems.append(
                Problem(
                    rel,
                    f"{program.tool}: manifest has {', '.join(missing)}, "
                    "missing from the MCP TOOLS list",
                    warning=True,
                    rule="drift",
                )
            )
        if extra:
            problems.append(
                Problem(
                    rel,
                    f"{program.tool}: MCP TOOLS has {', '.join(extra)}, missing from the manifest",
                    warning=True,
                    rule="drift",
                )
            )
    return problems


def render(report: Report) -> str:
    offered_ops = sum(len(p.operations) for p in report.offered)
    errors = sum(not p.warning for p in report.problems)
    warnings = sum(p.warning for p in report.problems)
    n_unlisted = len(report.unlisted)
    packages = "package" if n_unlisted == 1 else "packages"
    lines = [
        f"{len(report.offered)} programs offered to the model "
        f"({offered_ops} operations), {len(report.built_in)} built-in, "
        f"{n_unlisted} MCP {packages} the model never sees: "
        f"{errors} errors, {warnings} warnings",
    ]
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_program_words",
        description=(
            "Check that every Vilna program the model sees has word stems for every language."
        ),
    )
    parser.add_argument("--root", type=Path, help="VilnaOS checkout (default: discover it)")
    parser.add_argument("--words", type=Path, help="stems file (default: the file in the checkout)")
    parser.add_argument("--strict", action="store_true", help="treat warnings as errors")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        code = exc.code
        if code in (0, 2):
            return int(code or 0)
        return 2
    root = args.root.resolve() if args.root else find_root()
    if root is None:
        print("cannot find the VilnaOS checkout (pass --root)", file=sys.stderr)
        return 2
    if not root.is_dir():
        print(f"checkout is not a directory: {root}", file=sys.stderr)
        return 2
    words = args.words.resolve() if args.words else words_path_for(root)
    if args.words and not words.is_file():
        print(f"stems file not found: {words}", file=sys.stderr)
        return 2
    try:
        report = check_words(root=root, words=words)
    except FileNotFoundError as err:
        print(f"check_program_words: {err}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as err:
        print(f"check_program_words: cannot check: {err}", file=sys.stderr)
        return 2
    for problem in report.problems:
        print(problem, file=sys.stderr)
    print(render(report))
    errors = sum(not p.warning for p in report.problems)
    if args.strict:
        return 1 if report.problems else 0
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
