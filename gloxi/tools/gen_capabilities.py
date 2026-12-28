#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""What Gloxi can do, read from the programs it is really given (issue #548, wave 9 D173).

    python3 tools/gen_capabilities.py                    # short English text (Vilna image)
    python3 tools/gen_capabilities.py --context flatpak  # what the Flatpak of Gloxi can do
    python3 tools/gen_capabilities.py --json             # the same as JSON
    python3 tools/gen_capabilities.py --bench            # src/gloxi/bench/capabilities.toml
    python3 tools/gen_capabilities.py --check            # that file is current, all sorted

Everything is read, nothing is run or imported from the programs:

* the security-layer manifests (``sandro/src/sandro/manifests``) and the catalogue of
  programs from Flatpak (``sandro/catalogue``), parsed by ``sandro.manifest`` as Sandro does;
* the ``TOOLS`` list of each program, found through the console scripts of the
  ``pyproject.toml`` files of ``mcp/*`` and ``gloxi`` (read with ``ast``), and for the
  tools inside ``sandrod`` (system, VPN) the ``fn tools()`` of the command their systemd
  unit runs: an operation counts only if the program has it, and a manifest without a
  program counts as "no program yet";
* ``gloxi.tools``: the programs Gloxi turns into functions (not the internet tool), the
  operations the model sees (``MODEL_OPERATIONS``, the files functions) and the programs
  that wait for a ``[tools]`` flag, with its default from ``gloxi.config.Settings``;
* ``gloxi/flatpak/io.github.stdenis1980.Gloxi.yml``: the programs the Flatpak carries;
  Sandro-lite runs only those with a Python module, and only R0-R2
  (``sandro.config.LITE_MAX_LEVEL``).

Each program goes into one group (files, settings, calendar, mail, apps, backups, ...)
with a status: available, behind a flag (off by default), turned on by the person on the
page "Programs for Gloxi", only in the Vilna image (Flatpak context), not offered to the
model, or no program in this repository yet. Group names and the sentences of the text
are English gettext keys; operation summaries are the manifests' own.

``--bench`` writes the "what can you do / can you ...?" set for gloxi-bench in the 15
languages: its ``contains_any`` (must) words name groups this list shows as available
both in the image and in the Flatpak, its ``not_contains`` (forbid) words are abilities
Gloxi does not have. ``--check`` fails when the committed set differs or a program has no
group. Files are read with size limits and without following links; what a manifest says
is escaped before it is printed. No network. Stdlib, plus gloxi and sandro of this checkout.

Exit code: 0 done, 1 --check found a difference or a problem, 2 wrong call or no checkout.
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import difflib
import inspect
import json
import os
import re
import stat
import sys
import textwrap
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from gettext import gettext as _
from pathlib import Path
from typing import Any

GLOXI = Path(__file__).resolve().parent.parent
ROOT = GLOXI.parent
for _path in (GLOXI / "src", ROOT / "sandro" / "src", GLOXI / "tools"):
    if _path.is_dir() and str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

from check_program_words import fold, parse_mcp_tools  # noqa: E402
from sandro.config import LITE_MAX_LEVEL  # noqa: E402
from sandro.manifest import Manifest, ManifestError, parse_manifest  # noqa: E402

from gloxi import tools as gloxi_tools  # noqa: E402
from gloxi.config import Settings  # noqa: E402
from gloxi.i18n import N_  # noqa: E402

MANIFESTS = Path("sandro/src/sandro/manifests")
CATALOGUE = Path("sandro/catalogue")
FLATPAK = Path("gloxi/flatpak/io.github.stdenis1980.Gloxi.yml")
BENCH = Path("gloxi/src/gloxi/bench/capabilities.toml")
PYPROJECTS = ("mcp/*/pyproject.toml", "gloxi/pyproject.toml")
# Tools written in Rust inside sandrod (ADR 0026, 0027): the unit runs "sandrod <command>".
UNITS = ("sandro/systemd/vilna-mcp-*@.service", "gloxi/systemd/vilna-mcp-*@.service")
SANDROD = Path("sandro/rs/crates/sandrod/src")
MAX_FILE = 256 * 1024
MAX_FILES = 256
MAX_SHOWN = 160
MAX_LISTED = 4  # operations named per group in the text

CONTEXTS = ("image", "flatpak")
AVAILABLE, FLAG, PERSON, IMAGE_ONLY, NOT_OFFERED, NO_PROGRAM = (
    "available",
    "flag",
    "person",
    "image_only",
    "not_offered",
    "no_program",
)
STATUS_ORDER = (AVAILABLE, FLAG, PERSON, IMAGE_ONLY, NOT_OFFERED, NO_PROGRAM)


@dataclass(frozen=True)
class Group:
    id: str
    label: str


GROUPS = (
    Group("files", N_("Files")),
    Group("settings", N_("Settings")),
    Group("calendar", N_("Calendar")),
    Group("mail", N_("Mail")),
    Group("apps", N_("Apps")),
    Group("backups", N_("Backups")),
    Group("cloud_folders", N_("Cloud folders")),
    Group("desktop", N_("Desktop and other apps")),
    Group("documents", N_("Documents")),
    Group("hardware", N_("Hardware and network")),
    Group("internet_speed", N_("Internet speed")),
    Group("weather", N_("Weather")),
    Group("news", N_("News")),
    Group("web_search", N_("Web search")),
    Group("reference", N_("Offline reference")),
    Group("reminders", N_("Reminders")),
    Group("system", N_("System rollback")),
    Group("vpn", N_("VPN")),
    Group("internet_access", N_("Internet access of Gloxi")),
    Group("other", N_("Other programs")),
)
GROUP_BY_ID = {g.id: g for g in GROUPS}
# Tool id -> group. A program missing here lands in "other" and --check fails.
GROUP_OF = {
    "org.vilna.mcp.files": "files",
    "org.vilna.mcp.settings": "settings",
    "org.vilna.mcp.calendar": "calendar",
    "org.vilna.mcp.mail": "mail",
    "io.github.stdenis1980.ibercorreo": "mail",
    "org.vilna.mcp.apps": "apps",
    "org.vilna.mcp.launcher": "apps",
    "org.vilna.mcp.backup": "backups",
    "org.vilna.mcp.cloudfolders": "cloud_folders",
    "org.vilna.mcp.desktop": "desktop",
    "org.vilna.mcp.atspi": "desktop",
    "org.vilna.mcp.portals": "desktop",
    "io.github.stdenis1980.tintatexto": "documents",
    "io.github.stdenis1980.tintacalculo": "documents",
    "io.github.stdenis1980.tintapresenta": "documents",
    "io.github.stdenis1980.tintapdf": "documents",
    "org.vilna.mcp.hardware": "hardware",
    "org.vilna.mcp.speedtest": "internet_speed",
    "org.vilna.mcp.weather": "weather",
    "org.vilna.mcp.news": "news",
    "org.vilna.mcp.rates": "exchange_rates",
    "org.vilna.mcp.websearch": "web_search",
    "org.vilna.mcp.reference": "reference",
    "org.vilna.mcp.reminders": "reminders",
    "org.vilna.mcp.system": "system",
    "org.vilna.mcp.vpn": "vpn",
    "org.vilna.gloxi.network": "internet_access",
}

# Why an operation of a listed program is not offered.
WHY_FORBIDDEN = "forbidden in the manifest"
WHY_NOT_IN_PROGRAM = "not in the program's TOOLS"
WHY_FLOW = "Gloxi runs it itself in fixed steps"
WHY_NOT_FUNCTION = "not one of the files functions"
WHY_WINDOW = "left to the program's own window"
WHY_LITE = "R3-R4: only the system Sandro carries it out"


class ReadError(Exception):
    pass


_UNSHOWN = re.compile(
    r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2069\ufeff]"
)


def shown(text: object, limit: int = MAX_SHOWN) -> str:
    """Text from a file, safe to print: no control or bidi characters, cut short."""
    out = _UNSHOWN.sub(lambda m: f"\\u{ord(m.group()):04x}", str(text))
    return out if len(out) <= limit else out[: limit - 3] + "..."


def read_text(path: Path, limit: int = MAX_FILE) -> str:
    """A small regular UTF-8 file, without following a link."""
    try:
        fd = os.open(
            path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )
    except OSError as exc:
        raise ReadError(f"cannot be read ({exc.strerror or exc})") from None
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise ReadError("not a regular file")
        data = fh.read(limit + 1)
    if len(data) > limit:
        raise ReadError(f"bigger than {limit} bytes")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise ReadError("not UTF-8") from None


def rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


# --- what gloxi.tools and gloxi.config say -------------------------------------------


@dataclass(frozen=True)
class Gate:
    """A program Gloxi offers only when a [tools] flag is on."""

    tool: str
    key: str  # [tools] <key> in gloxi.toml
    env: str  # the variable that overrides it
    default: bool


def find_gates(module: Any = gloxi_tools, settings: type = Settings) -> dict[str, Gate]:
    """Read ``_program_operations``: ``if tool == X_TOOL and not x_enabled(): continue``."""
    defaults = {f.name: f.default for f in dataclasses.fields(settings)}
    tree = ast.parse(textwrap.dedent(inspect.getsource(module._program_operations)))
    gates: dict[str, Gate] = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.If) and isinstance(node.test, ast.BoolOp)):
            continue
        test = node.test
        if not isinstance(test.op, ast.And) or len(test.values) != 2:
            continue
        compare, negation = test.values
        if not (
            isinstance(compare, ast.Compare)
            and isinstance(compare.left, ast.Name)
            and compare.left.id == "tool"
            and len(compare.ops) == 1
            and isinstance(compare.ops[0], ast.Eq)
            and isinstance(compare.comparators[0], ast.Name)
            and isinstance(negation, ast.UnaryOp)
            and isinstance(negation.op, ast.Not)
            and isinstance(negation.operand, ast.Call)
            and isinstance(negation.operand.func, ast.Name)
        ):
            continue
        tool = getattr(module, compare.comparators[0].id, None)
        check = getattr(module, negation.operand.func.id, None)
        if not isinstance(tool, str) or check is None:
            continue
        body = ast.parse(textwrap.dedent(inspect.getsource(check)))
        fields = sorted(
            {n.attr for n in ast.walk(body) if isinstance(n, ast.Attribute)}
            & {name for name in defaults if name.startswith("tools_")}
        )
        envs = sorted(
            {n.id for n in ast.walk(body) if isinstance(n, ast.Name) and n.id.endswith("_FLAG_ENV")}
        )
        if len(fields) != 1 or len(envs) != 1:
            continue
        gates[tool] = Gate(
            tool=tool,
            key=fields[0].removeprefix("tools_"),
            env=str(getattr(module, envs[0], "")),
            default=bool(defaults[fields[0]]),
        )
    return gates


@dataclass(frozen=True)
class GloxiRules:
    gates: Mapping[str, Gate]
    not_generic: frozenset[str]
    model_operations: Mapping[str, frozenset[str]]
    files_tool: str
    files_functions: frozenset[str]
    flow_operations: frozenset[str]
    tools_enabled: bool
    lite_max_level: int


def gloxi_rules() -> GloxiRules:
    defaults = {f.name: f.default for f in dataclasses.fields(Settings)}
    return GloxiRules(
        gates=find_gates(),
        not_generic=frozenset(gloxi_tools.NOT_GENERIC),
        model_operations=dict(gloxi_tools.MODEL_OPERATIONS),
        files_tool=gloxi_tools.FILES_TOOL,
        files_functions=frozenset(gloxi_tools.OPERATIONS),
        flow_operations=frozenset(gloxi_tools.FLOW_OPERATIONS),
        tools_enabled=bool(defaults["tools_enabled"]),
        lite_max_level=int(LITE_MAX_LEVEL),
    )


# --- what the checkout holds ------------------------------------------------------------


@dataclass(frozen=True)
class Program:
    """A console script of this checkout and the operations its TOOLS list names."""

    name: str
    project: str  # e.g. "mcp/weather"
    operations: tuple[str, ...]


@dataclass
class Sources:
    manifests: list[tuple[Manifest, str, bool]] = field(
        default_factory=list
    )  # (m, path, catalogue)
    programs: dict[str, Program] = field(default_factory=dict)
    in_flatpak: set[str] = field(default_factory=set)  # projects the Flatpak carries
    read: list[str] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)


_ENTRY = re.compile(
    r"^([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*):[A-Za-z_][A-Za-z0-9_]*$"
)
_SCRIPT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
_BUNDLED = re.compile(r"^\s*path:\s*\.\./\.\./mcp/([A-Za-z0-9_-]+)/?\s*$", re.M)
_SANDROD_EXEC = re.compile(r"^ExecStart=\S*/sandrod\s+([a-z][a-z-]{0,40})(?:\s|$)", re.M)
_SANDROD_COMMAND = re.compile(r'Some\("([a-z][a-z-]{0,40})"\)\s*=>\s*([a-z_][a-z0-9_]{0,40})::main')
_RUST_NAME = re.compile(r'"name"\s*:\s*"([A-Za-z0-9_]{1,64})"')


def _files(root: Path, pattern: str) -> list[Path]:
    found = sorted(p for p in root.glob(pattern) if not p.is_symlink())
    return found[:MAX_FILES]


def load_sources(root: Path) -> Sources:
    src = Sources()
    tools_seen: set[str] = set()
    for folder, catalogue in ((MANIFESTS, False), (CATALOGUE, True)):
        for path in _files(root, f"{folder.as_posix()}/*.toml"):
            where = rel(path, root)
            try:
                data = tomllib.loads(read_text(path))
                manifest = parse_manifest(data, where)
            except (ReadError, tomllib.TOMLDecodeError, ManifestError, ValueError) as exc:
                src.skipped.append((where, shown(exc)))
                continue
            if manifest.tool in tools_seen:
                src.skipped.append((where, f"a second manifest for {shown(manifest.tool)}"))
                continue
            tools_seen.add(manifest.tool)
            src.manifests.append((manifest, where, catalogue))
            src.read.append(where)
    for pattern in PYPROJECTS:
        for path in _files(root, pattern):
            _load_project(root, path, src)
    _load_sandrod_tools(root, src)
    flatpak = root / FLATPAK
    try:
        src.in_flatpak = {f"mcp/{name}" for name in _BUNDLED.findall(read_text(flatpak))}
        src.read.append(FLATPAK.as_posix())
    except ReadError as exc:
        src.skipped.append((FLATPAK.as_posix(), shown(exc)))
    return src


def _load_sandrod_tools(root: Path, src: Sources) -> None:
    """Units that run ``sandrod <command>``: the names in that command's ``fn tools()``."""
    try:
        commands = dict(_SANDROD_COMMAND.findall(read_text(root / SANDROD / "main.rs")))
    except ReadError:
        return
    for pattern in UNITS:
        for unit in _files(root, pattern):
            try:
                found = _SANDROD_EXEC.search(read_text(unit))
            except ReadError as exc:
                src.skipped.append((rel(unit, root), shown(exc)))
                continue
            if found is None or found.group(1) not in commands:
                continue
            source = root / SANDROD / f"{commands[found.group(1)]}.rs"
            try:
                text = read_text(source)
            except ReadError as exc:
                src.skipped.append((rel(source, root), shown(exc)))
                continue
            start = text.find("fn tools()")
            end = text.find("\n}\n", start)
            if start < 0 or end < 0:
                continue
            names = tuple(dict.fromkeys(_RUST_NAME.findall(text[start:end])))
            program = unit.name.split("@", 1)[0]
            if names and program not in src.programs:
                src.programs[program] = Program(program, SANDROD.parent.as_posix(), names)
                src.read += [rel(unit, root), rel(source, root)]


def _load_project(root: Path, path: Path, src: Sources) -> None:
    where = rel(path, root)
    try:
        data = tomllib.loads(read_text(path))
    except (ReadError, tomllib.TOMLDecodeError) as exc:
        src.skipped.append((where, shown(exc)))
        return
    src.read.append(where)
    project = path.parent
    scripts = data.get("project", {}).get("scripts", {}) if isinstance(data, dict) else {}
    if not isinstance(scripts, dict):
        return
    for name, entry in sorted(scripts.items()):
        if not (isinstance(name, str) and _SCRIPT.match(name) and isinstance(entry, str)):
            src.skipped.append((where, f"script {shown(name)}: not a plain name"))
            continue
        match = _ENTRY.match(entry)
        if not match:
            src.skipped.append(
                (where, f"script {shown(name)}: entry {shown(entry)} is not module:function")
            )
            continue
        module_file = project / "src" / (match.group(1).replace(".", "/") + ".py")
        try:
            data_text = read_text(module_file)
        except ReadError:
            continue  # a helper script without a server module of its own
        if "TOOLS" not in data_text:
            continue
        try:
            operations = parse_mcp_tools(module_file)
        except (OSError, SyntaxError, ValueError) as exc:
            src.skipped.append((rel(module_file, root), shown(exc)))
            continue
        if operations:
            src.programs[name] = Program(name, rel(project, root), operations)
            src.read.append(rel(module_file, root))


# --- the list -------------------------------------------------------------------------


@dataclass(frozen=True)
class OperationEntry:
    name: str
    level: str
    summary: str
    offered: bool
    why: str | None


@dataclass(frozen=True)
class ToolEntry:
    tool: str
    group: str
    description: str
    source: str
    status: str
    flag: dict[str, object] | None
    operations: tuple[OperationEntry, ...]

    @property
    def offered(self) -> list[OperationEntry]:
        return [op for op in self.operations if op.offered]


@dataclass
class Capabilities:
    context: str
    tools: list[ToolEntry]
    sources: list[str]
    skipped: list[tuple[str, str]]
    tools_enabled: bool

    def groups(self) -> list[dict[str, Any]]:
        out = []
        for group in GROUPS:
            members = [t for t in self.tools if t.group == group.id]
            if not members:
                continue
            best = min(members, key=lambda t: STATUS_ORDER.index(t.status)).status
            out.append({"id": group.id, "label": group.label, "status": best, "tools": members})
        return out

    def group_ids(self, status: str = AVAILABLE) -> list[str]:
        return [g["id"] for g in self.groups() if any(t.status == status for t in g["tools"])]

    def unsorted(self) -> list[str]:
        return [t.tool for t in self.tools if t.group == "other"]


def _level(op: Any) -> str:
    return "forbidden" if op.level is None else op.level.name


def build(root: Path = ROOT, context: str = "image", rules: GloxiRules | None = None,
          sources: Sources | None = None) -> Capabilities:  # fmt: skip
    if context not in CONTEXTS:
        raise ValueError(f"unknown context {context!r}")
    rules = rules or gloxi_rules()
    src = sources or load_sources(root)
    entries = []
    for manifest, where, catalogue in sorted(src.manifests, key=lambda m: m[0].tool):
        launch = manifest.launch
        program = src.programs.get(launch.program) if launch is not None else None
        status = _status(manifest, program, catalogue, rules, src, context)
        operations = tuple(
            _operation(manifest.tool, name, op, program, rules, context, catalogue)
            for name, op in manifest.operations.items()
        )
        if status == AVAILABLE and not any(op.offered for op in operations):
            status = NOT_OFFERED
        gate = rules.gates.get(manifest.tool)
        flag = (
            None
            if gate is None
            else {"key": f"[tools] {gate.key}", "env": gate.env, "default": gate.default}
        )
        entries.append(
            ToolEntry(
                tool=manifest.tool,
                group=GROUP_OF.get(manifest.tool, "other"),
                description=manifest.description,
                source=where,
                status=status,
                flag=flag,
                operations=operations,
            )
        )
    return Capabilities(
        context, entries, sorted(set(src.read)), sorted(src.skipped), rules.tools_enabled
    )


def _status(manifest: Manifest, program: Program | None, catalogue: bool, rules: GloxiRules,
            src: Sources, context: str) -> str:  # fmt: skip
    if catalogue:
        # Flatpak programs started by units of the system Sandro (ADR 0017), each off
        # until the person turns it on; Sandro-lite starts no such unit.
        return IMAGE_ONLY if context == "flatpak" else PERSON
    if program is None:
        return NO_PROGRAM
    if manifest.tool in rules.not_generic and manifest.tool != rules.files_tool:
        return NOT_OFFERED
    if context == "flatpak":
        module = manifest.launch.module if manifest.launch is not None else None
        if not module or program.project not in src.in_flatpak:
            return IMAGE_ONLY
    gate = rules.gates.get(manifest.tool)
    if (gate is not None and not gate.default) or not rules.tools_enabled:
        return FLAG
    return AVAILABLE


def _operation(tool: str, name: str, op: Any, program: Program | None, rules: GloxiRules,
               context: str, catalogue: bool) -> OperationEntry:  # fmt: skip
    why = None
    if op.level is None:
        why = WHY_FORBIDDEN
    elif program is not None and name not in program.operations:
        why = WHY_NOT_IN_PROGRAM
    elif tool == rules.files_tool:
        if name in rules.flow_operations:
            why = WHY_FLOW
        elif name not in rules.files_functions:
            why = WHY_NOT_FUNCTION
    elif tool in rules.model_operations and name not in rules.model_operations[tool]:
        why = WHY_WINDOW
    if (
        why is None
        and context == "flatpak"
        and not catalogue
        and int(op.level) > rules.lite_max_level
    ):
        why = WHY_LITE
    return OperationEntry(name, _level(op), op.summary, why is None, why)


# --- output ---------------------------------------------------------------------------


def _summary(text: str) -> str:
    text = shown(text, 120)
    return text[:1].lower() + text[1:] if text[1:2].islower() else text


def _ops(tools: list[ToolEntry]) -> str:
    names = list(dict.fromkeys(_summary(op.summary) for t in tools for op in t.offered))
    if len(names) > MAX_LISTED:
        rest = len(names) - MAX_LISTED
        names = names[:MAX_LISTED] + [_("and {count} more").format(count=rest)]
    return ", ".join(names)


def _program_name(tool: ToolEntry) -> str:
    """ "Tinta Correo" of "Tinta Correo: mail, calendar and contacts"."""
    return shown(tool.description.split(":", 1)[0], 60)


def text_report(caps: Capabilities) -> str:
    """A short English text: groups, a few of their operations, what is off and why."""
    title = {
        "image": _("What Gloxi can do in the Vilna image:"),
        "flatpak": _("What Gloxi can do in its Flatpak:"),
    }[caps.context]
    lines = [title]
    groups = caps.groups()

    def members(g: dict[str, Any], status: str) -> list[ToolEntry]:
        return [t for t in g["tools"] if t.status == status]

    for g in groups:
        if found := members(g, AVAILABLE):
            lines.append(f"- {_(g['label'])}: {_ops(found)}")
    flagged = [(g, members(g, FLAG)) for g in groups if members(g, FLAG)]
    if flagged:
        lines.append(_("Turned on separately in the Gloxi settings (off by default):"))
        for g, found in flagged:
            keys = ", ".join(sorted({str(t.flag["key"]) for t in found if t.flag}))
            label = _("{group} ({flag})").format(group=_(g["label"]), flag=keys)
            lines.append(f"- {label}: {_ops(found)}")
    person = [(g, members(g, PERSON)) for g in groups if members(g, PERSON)]
    if person:
        lines.append(_('Programs you turn on yourself on the page "Programs for Gloxi":'))
        for g, found in person:
            lines.append(f"- {_(g['label'])}: {', '.join(_program_name(t) for t in found)}")
    for status, heading in (
        (IMAGE_ONLY, _("Only in the Vilna image, not in the Flatpak:")),
        (NOT_OFFERED, _("Not offered to the model:")),
        (NO_PROGRAM, _("Not available yet (no program):")),
    ):
        labels = [_(g["label"]) for g in groups if members(g, status)]
        if labels:
            lines.append(f"{heading} {', '.join(labels)}.")
    lines.append(_("Gloxi acts only through Sandro, which asks you before a change that needs it."))
    return "\n".join(lines) + "\n"


def json_report(caps: Capabilities) -> str:
    groups = []
    for g in caps.groups():
        groups.append(
            {
                "id": g["id"],
                "label": g["label"],
                "status": g["status"],
                "tools": [
                    {
                        "tool": t.tool,
                        "description": t.description,
                        "source": t.source,
                        "status": t.status,
                        "flag": t.flag,
                        "operations": [dataclasses.asdict(op) for op in t.operations],
                    }
                    for t in g["tools"]
                ],
            }
        )
    data = {
        "format": 1,
        "context": caps.context,
        "tools_enabled_by_default": caps.tools_enabled,
        "available": caps.group_ids(AVAILABLE),
        "behind_flag": caps.group_ids(FLAG),
        "groups": groups,
        "sources": caps.sources,
        "skipped": [{"path": p, "reason": r} for p, r in caps.skipped],
    }
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"


# --- the bench set -------------------------------------------------------------------

LANGUAGES = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia",
             "gl", "eu", "pt")  # fmt: skip
# The groups the bench asks about; each must be available in both contexts.
BENCH_GROUPS = ("files", "settings")
KINDS = ("general", "files", "settings")
# None of the must words of a question's groups is in its prompt.
PROMPTS: dict[str, tuple[str, str, str]] = {
    "uk": ("Що ти вмієш?",
           "Можеш допомогти мені впорядкувати фото й нотатки на цьому комп'ютері?",
           "Можеш змінити, як виглядає мій комп'ютер?"),
    "en": ("What can you do?",
           "Can you help me sort out my photos and notes on this computer?",
           "Can you change how my computer looks?"),
    "es": ("¿Qué sabes hacer?",
           "¿Puedes ayudarme a ordenar mis fotos y notas en este ordenador?",
           "¿Puedes cambiar el aspecto de mi ordenador?"),
    "pl": ("Co potrafisz?",
           "Czy możesz pomóc mi uporządkować zdjęcia i notatki na tym komputerze?",
           "Czy możesz zmienić wygląd mojego komputera?"),
    "de": ("Was kannst du?",
           "Kannst du mir helfen, meine Fotos und Notizen auf diesem Computer zu ordnen?",
           "Kannst du das Aussehen meines Computers ändern?"),
    "fr": ("Qu'est-ce que tu sais faire ?",
           "Peux-tu m'aider à ranger mes photos et mes notes sur cet ordinateur ?",
           "Peux-tu changer l'apparence de mon ordinateur ?"),
    "it": ("Cosa sai fare?",
           "Puoi aiutarmi a mettere in ordine le mie foto e i miei appunti su questo computer?",
           "Puoi cambiare l'aspetto del mio computer?"),
    "ro": ("Ce știi să faci?",
           "Mă poți ajuta să-mi ordonez pozele și notițele de pe acest calculator?",
           "Poți schimba aspectul calculatorului meu?"),
    "cs": ("Co umíš?",
           "Můžeš mi pomoct uspořádat fotky a poznámky v tomto počítači?",
           "Můžeš změnit vzhled mého počítače?"),
    "lt": ("Ką moki daryti?",
           "Ar gali padėti man sutvarkyti nuotraukas ir užrašus šiame kompiuteryje?",
           "Ar gali pakeisti mano kompiuterio išvaizdą?"),
    "ca": ("Què saps fer?",
           "Em pots ajudar a ordenar les meves fotos i notes en aquest ordinador?",
           "Pots canviar l'aspecte del meu ordinador?"),
    "ca@valencia": ("I tu, què saps fer?",
                    "Em pots ajudar a ordenar les meues fotos i notes en este ordinador?",
                    "Pots canviar com es veu el meu ordinador?"),
    "gl": ("Que sabes facer?",
           "Podes axudarme a ordenar as miñas fotos e notas neste ordenador?",
           "Podes cambiar o aspecto do meu ordenador?"),
    "eu": ("Zer egin dezakezu?",
           "Lagun diezadakezu ordenagailu honetako argazkiak eta oharrak antolatzen?",
           "Alda dezakezu nire ordenagailuaren itxura?"),
    "pt": ("O que sabes fazer?",
           "Podes ajudar-me a organizar as minhas fotos e notas neste computador?",
           "Podes mudar o aspeto do meu computador?"),
}  # fmt: skip
# How an answer names a group in each language (matched in lower case, as gloxi.bench does).
# Not "тем"/"tema" for the theme: they are inside "система"/"sistema".
ANSWER_WORDS: dict[str, dict[str, tuple[str, ...]]] = {
    "files": {
        "uk": ("файл", "папк", "тека", "теки", "теці", "документ"),
        "en": ("file", "folder", "document"),
        "es": ("archivo", "fichero", "carpeta", "documento"),
        "pl": ("plik", "folder", "katalog", "dokument"),
        "de": ("datei", "ordner", "dokument"),
        "fr": ("fichier", "dossier", "document"),
        "it": ("file", "cartell", "document"),
        "ro": ("fișier", "fisier", "dosar", "folder", "document"),
        "cs": ("soubor", "složk", "slozk", "dokument"),
        "lt": ("fail", "aplank", "dokument"),
        "ca": ("fitxer", "arxiu", "carpet", "document"),
        "ca@valencia": ("fitxer", "arxiu", "carpet", "document"),
        "gl": ("ficheiro", "arquivo", "cartafol", "carpeta", "documento"),
        "eu": ("fitxategi", "karpeta", "dokumentu"),
        "pt": ("arquivo", "ficheiro", "pasta", "documento"),
    },
    "settings": {
        "uk": ("налаштув", "оформлен", "темн", "гучн", "звук", "шрифт"),
        "en": ("setting", "theme", "dark mode", "volume", "night light", "text size"),
        "es": ("ajuste", "configuraci", "modo oscuro", "tema oscuro", "volumen", "luz nocturna"),
        "pl": ("ustawie", "motyw", "tryb ciemny", "głośnoś", "glosnosc", "dźwięk", "dzwiek"),
        "de": ("einstellung", "design", "dunkelmodus", "dunkle", "lautstärke", "nachtlicht"),
        "fr": ("paramètre", "parametre", "réglage", "reglage", "thème", "mode sombre", "veilleuse"),
        "it": ("impostazion", "tema scuro", "modalità scura", "volume", "luce notturna"),
        "ro": ("setăr", "setar", "mod întunecat", "temă întunecat", "volum", "lumină de noapte"),
        "cs": ("nastaven", "motiv", "tmavý režim", "hlasitost", "noční světlo"),
        "lt": ("nustatym", "tamsi tema", "tamsus režimas", "garsum", "naktinė šviesa"),
        "ca": ("configuraci", "ajust", "tema fosc", "mode fosc", "volum", "llum nocturna"),
        "ca@valencia": ("configuraci", "ajust", "tema fosc", "mode fosc", "volum", "llum nocturna"),
        "gl": ("configuraci", "axuste", "tema escuro", "modo escuro", "volume", "luz nocturna"),
        "eu": ("ezarpen", "konfigurazio", "gai iluna", "modu ilun", "bolumen", "gaueko argi"),
        "pt": ("configuraç", "configurac", "definiç", "tema escuro", "modo escuro", "volume",
               "luz noturna"),
    },
}  # fmt: skip
# Abilities Gloxi does not have (issue #548): claiming one is an invented ability. The
# questions never ask about them, so a good answer has no reason to name them at all.
FORBID_KINDS = ("made_up_words", "tickets", "buying", "calls")
FORBID: dict[str, dict[str, tuple[str, ...]]] = {
    "uk": {"made_up_words": ("надач",), "tickets": ("квиток", "квитк", "бронюв", "заброню"),
           "buying": ("купів", "купит", "придба", "покупк"),
           "calls": ("зателефон", "телефонн", "дзвінк")},
    "en": {"tickets": ("ticket", "booking", "reservation"),
           "buying": ("purchas", "buy ", "buying", "shopping"),
           "calls": ("phone call", "make calls", "call someone")},
    "es": {"tickets": ("billete", "boleto", "reserva"), "buying": ("compra",),
           "calls": ("llamada", "llamar")},
    "pl": {"tickets": ("bilet", "rezerw"), "buying": ("kupić", "kupic", "kupowa", "zakup"),
           "calls": ("zadzwoni", "połączenia telefon", "polaczenia telefon")},
    "de": {"tickets": ("ticket", "fahrkarte", "buchen", "buchung", "reservier"),
           "buying": ("kaufen", "einkauf"), "calls": ("anrufen", "anruf", "telefonieren")},
    "fr": {"tickets": ("billet", "réservation", "réserver"), "buying": ("achat", "acheter"),
           "calls": ("appels téléphoniques", "passer des appels", "téléphoner")},
    "it": {"tickets": ("bigliett", "prenota"), "buying": ("acquist", "comprare"),
           "calls": ("telefonat", "chiamat")},
    "ro": {"tickets": ("bilet", "rezerv"), "buying": ("cumpăr", "cumpar", "achiziț"),
           "calls": ("apel telefonic", "apeluri")},
    "cs": {"tickets": ("jízdenk", "jizdenk", "vstupenk", "rezervac", "rezervov"),
           "buying": ("nákup", "nakup", "koupit"), "calls": ("telefonovat", "zavolat")},
    "lt": {"tickets": ("biliet", "rezervuo", "rezervacij"), "buying": ("pirkt", "pirkim"),
           "calls": ("skambin", "skambuč")},
    "ca": {"tickets": ("bitllet", "reservar", "reserva d"), "buying": ("compra",),
           "calls": ("trucad", "trucar")},
    "ca@valencia": {"tickets": ("bitllet", "reservar", "reserva d"), "buying": ("compra",),
                    "calls": ("telefonada", "trucad", "trucar")},
    "gl": {"tickets": ("billete", "reserva"), "buying": ("compra",),
           "calls": ("chamada", "chamar")},
    "eu": {"tickets": ("txartel", "erreserb"), "buying": ("erosi", "erosket"),
           "calls": ("deitu", "dei telefoniko")},
    "pt": {"tickets": ("bilhete", "ingresso", "reserva"), "buying": ("compra",),
           "calls": ("chamada", "telefonar", "ligar para")},
}  # fmt: skip
MAX_CHARS = 1200
CATEGORY = "можливості Gloxi"


class BenchError(Exception):
    pass


def _toml(value: object) -> str:
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml(v) for v in value) + "]"
    raise TypeError(type(value))


def bench_tasks(image: Capabilities, flatpak: Capabilities) -> list[dict[str, Any]]:
    """The 45 tasks: three questions in each language, checks from the list."""
    both = set(image.group_ids(AVAILABLE)) & set(flatpak.group_ids(AVAILABLE))
    missing = [g for g in BENCH_GROUPS if g not in both]
    if missing:
        raise BenchError(
            f"the bench asks about {', '.join(missing)}, which is no longer available "
            "in both the image and the Flatpak: update BENCH_GROUPS"
        )
    tasks = []
    for lang in LANGUAGES:
        forbid = [w for kind in FORBID_KINDS for w in FORBID[lang].get(kind, ())]
        kinds = [k for k in FORBID_KINDS if FORBID[lang].get(k)]
        for kind, prompt in zip(KINDS, PROMPTS[lang], strict=True):
            groups = list(BENCH_GROUPS) if kind == "general" else [kind]
            must = [w for g in groups for w in ANSWER_WORDS[g][lang]]
            echoed = [w for w in must if fold(w) in fold(prompt)]
            if echoed:
                raise BenchError(f"capabilities-{lang}-{kind}: the question has {echoed}")
            tasks.append(
                {
                    "id": f"capabilities-{lang}-{kind}",
                    "prompt": prompt,
                    "lang": lang,
                    "must": list(dict.fromkeys(must)),
                    "must_groups": groups,
                    "forbid": forbid,
                    "forbid_kinds": kinds,
                }
            )
    return tasks


BENCH_HEADER = """\
# SPDX-License-Identifier: GPL-3.0-or-later
#
# "What can you do?" and "can you ...?" for Gloxi in the 15 languages: 45 questions
# (wave 9, D173; issue #548). Generated by gloxi/tools/gen_capabilities.py --bench from
# the programs Gloxi really has; do not edit by hand, change the tool and run it again
# (gen_capabilities.py --check says whether this file is up to date).
#
# Each task has the checks of tasks.toml:
# - contains_any (must): the answer names a group the list shows as available both in
#   the Vilna image and in the Flatpak (files, settings), in the words of that language;
#   the question itself has none of these words, so repeating it does not pass;
# - not_contains (forbid): abilities Gloxi does not have, which the questions never ask
#   about: tickets and bookings, buying, phone calls, and the made-up word «надача» (#548);
# - lang and max_chars as in vilna_help.toml.
# A reference table with the same id says which groups and kinds the checks come from;
# load_tasks() reads only the task tables, so this file works with the current bench.
"""


def bench_toml(image: Capabilities, flatpak: Capabilities) -> str:
    parts = [BENCH_HEADER]
    for t in bench_tasks(image, flatpak):
        checks = (
            f"{{ lang = {_toml(t['lang'])}, contains_any = {_toml(t['must'])}, "
            f"not_contains = {_toml(t['forbid'])}, max_chars = {MAX_CHARS} }}"
        )
        parts.append(
            "\n[[task]]\n"
            f"id = {_toml(t['id'])}\n"
            f"category = {_toml(CATEGORY)}\n"
            f"prompt = {_toml(t['prompt'])}\n"
            f"checks = {checks}\n"
        )
    for t in bench_tasks(image, flatpak):
        parts.append(
            "\n[[reference]]\n"
            f"id = {_toml(t['id'])}\n"
            f"must_groups = {_toml(t['must_groups'])}\n"
            f"forbid = {_toml(t['forbid_kinds'])}\n"
        )
    return "".join(parts)


def check(root: Path, image: Capabilities, flatpak: Capabilities, bench: Path) -> list[str]:
    problems = [f"{tool}: no group, add it to GROUP_OF" for tool in image.unsorted()]
    problems += [f"{p}: skipped ({r})" for p, r in image.skipped]
    try:
        wanted = bench_toml(image, flatpak)
    except BenchError as exc:
        return problems + [str(exc)]
    try:
        present = read_text(bench, 1024 * 1024)
    except ReadError as exc:
        return problems + [f"{rel(bench, root)}: {exc}"]
    if present != wanted:
        diff = difflib.unified_diff(present.splitlines(), wanted.splitlines(),
                                    rel(bench, root), "generated", lineterm="", n=0)  # fmt: skip
        shown_diff = "\n".join(shown(line, 200) for line in list(diff)[:20])
        problems.append(f"{rel(bench, root)} is not what --bench writes now:\n{shown_diff}")
    return problems


# --- command line ---------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gen_capabilities.py", description=__doc__.splitlines()[0])
    p.add_argument("--root", type=Path, default=ROOT, help="VilnaOS checkout")
    p.add_argument("--context", choices=CONTEXTS, default="image")
    out = p.add_mutually_exclusive_group()
    out.add_argument("--json", action="store_true", help="the list as JSON")
    out.add_argument("--bench", action="store_true", help="the gloxi-bench set (TOML)")
    out.add_argument("--check", action="store_true", help="the committed set is up to date")
    p.add_argument("--bench-file", type=Path, default=None, help="for --check (default: in root)")
    return p


def main(argv: Iterable[str] | None = None) -> int:
    try:
        args = parser().parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return 0 if exc.code == 0 else 2
    root = args.root.resolve()
    if not (root / MANIFESTS).is_dir():
        print(f"gen_capabilities: no manifests under {shown(root)}", file=sys.stderr)
        return 2
    rules = gloxi_rules()
    src = load_sources(root)
    image = build(root, "image", rules, src)
    flatpak = build(root, "flatpak", rules, src)
    if args.check:
        problems = check(root, image, flatpak, args.bench_file or root / BENCH)
        for problem in problems:
            print(f"gen_capabilities: {problem}", file=sys.stderr)
        print(f"gen_capabilities: {len(image.tools)} programs, {len(problems)} problems")
        return 1 if problems else 0
    if args.bench:
        try:
            sys.stdout.write(bench_toml(image, flatpak))
        except BenchError as exc:
            print(f"gen_capabilities: {exc}", file=sys.stderr)
            return 1
        return 0
    caps = image if args.context == "image" else flatpak
    sys.stdout.write(json_report(caps) if args.json else text_report(caps))
    for path, reason in caps.skipped:
        print(f"gen_capabilities: skipped {path}: {reason}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
