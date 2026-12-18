#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check which Sandro operations third-party agents may see ("Vilna Agent Access", ADR 0038).

For every operation of every tracked Sandro manifest (``sandro/src/sandro/manifests/*.toml``,
the built-in tools, and ``sandro/catalogue/*.toml``, the programs of the catalogue) the check
prints one row:

* the level (R0-R4 or ``forbidden``) from the manifest;
* whether it is in the "Observer" profile, the only profile of the first release: levels
  R0-R1, reading only, in the areas ADR 0038 section 3 names (files in the allowed folders,
  hardware, settings, calendar, weather, the list of apps). Which tools and operations that
  means is a decision kept in ``tools/agent_profiles.toml`` (``[observer]``);
* whether it is one of the actions ADR 0038 section 3 forbids to third-party agents always,
  even with a "yes" (sending mail, passwords and the login store, changing Sandro itself,
  turning the journal off, rolling the system back, clicking in other windows, VPN and kill
  switch), found by the rules in ``AGENT_RULES``, and whether ``agent_profiles.toml`` marks it
  (``[[forbidden]]``);
* whether it returns external content (``returns_external`` of the manifest);
* whether it may reveal personal data (``[personal]`` of ``agent_profiles.toml``: yes, maybe, no);
* whether it changes anything, and why the check thinks so: ``undoable``, ``reversible`` or
  ``egress`` in the manifest, ``readOnlyHint`` / ``destructiveHint`` of the MCP server (read
  with ``ast`` through tools/check_manifests.py, never imported or run), a command table
  (``command_arg``), or the words of the name and the summary;
* how the answer is masked for agents (``[[masking]]`` of ``agent_profiles.toml``).

Errors (exit code 1):

* an operation of the Observer profile changes something;
* an operation the rules find forbidden to agents is not marked in ``[[forbidden]]`` (and has
  no ``[[exception]]``, a decision for that one tool, as ADR 0038 allows);
* an operation of the Observer profile returns external content or personal data and has no
  ``[[masking]]`` entry; a marked forbidden operation in the Observer profile;
* ``agent_profiles.toml`` cannot be read or has unknown keys or values.

Warnings (``path: warning: ...``, they do not fail the check):

* a masking that is still ``pending`` (masking for agents is stage 3 of ADR 0038; until then
  the decision is Denys's);
* an Observer operation whose effect the check cannot tell (no hint, no known word);
* an entry of ``agent_profiles.toml`` that names an operation no manifest has;
* a manifest that cannot be read (it is skipped, as Sandro skips it).

Output: the table in Markdown (default) or JSON (``--format json``), on stdout or into
``--output FILE``, then the summary line. The table is the input for the decision which
operations the first release shows to agents. Nothing changes Sandro: the check only reads.

Only ``git ls-files`` is run; nothing else is executed, nothing is read from the network and
nothing is written except ``--output``.

Run: python3 tools/check_agent_profiles.py [--format md|json] [--output FILE]
                                          [--profiles FILE]
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call.
"""

from __future__ import annotations

import fnmatch
import gettext
import json
import re
import subprocess
import sys
import tomllib
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path

import check_manifests as cm

ROOT = Path(__file__).resolve().parent.parent
PROFILES = "tools/agent_profiles.toml"
MANIFEST_DIRS = ("sandro/src/sandro/manifests/", "sandro/catalogue/")
MAX_BYTES = 64 * 1024  # what Sandro reads of one manifest (protocol.md, section 5)
# A real server package has fewer than ten modules; reading thousands only costs time.
MAX_SERVER_FILES = 100
LEVELS = ("R0", "R1", "R2", "R3", "R4", "forbidden")
OBSERVER_LEVELS = frozenset({"R0", "R1"})
MASKING = ("privacy-gateway", "pending")
PERSONAL = ("yes", "maybe", "no")

# Words of a name or of the first word of a summary that mean "this changes something" or
# "this only reads". Names are split at "_", ".", "-"; summaries are English (manifests).
WRITE_WORDS = frozenset(
    [
        "set",
        "write",
        "create",
        "update",
        "delete",
        "remove",
        "move",
        "add",
        "insert",
        "save",
        "send",
        "install",
        "uninstall",
        "restore",
        "rollback",
        "launch",
        "lock",
        "unlock",
        "notify",
        "connect",
        "disconnect",
        "mark",
        "archive",
        "forward",
        "reply",
        "cancel",
        "pause",
        "resume",
        "grant",
        "revoke",
        "format",
        "sort",
        "filter",
        "type",
        "fill",
        "rotate",
        "reverse",
        "duplicate",
        "undo",
        "redo",
        "execute",
        "batch",
        "new",
        "open",
        "close",
        "select",
        "control",
        "configure",
        "change",
        "reissue",
        "forget",
        "block",
        "allow",
        "keep",
        "skip",
        "sync",
        "stop",
        "start",
        "play",
        "kill",
        "killswitch",
        "enable",
        "disable",
        "apply",
        "rename",
        "copy",
        "upload",
        "print",
        "export",
        "import",
        "sign",
    ]
)
READ_WORDS = frozenset(
    [
        "list",
        "read",
        "get",
        "search",
        "find",
        "see",
        "describe",
        "status",
        "report",
        "inspect",
        "info",
        "count",
        "show",
        "overview",
        "health",
        "network",
        "services",
        "battery",
        "sources",
        "headlines",
        "now",
        "forecast",
        "calendars",
        "events",
        "fields",
        "comments",
        "functions",
        "commands",
        "windows",
        "documents",
        "tunnels",
        "snapshots",
        "devices",
        "accounts",
        "folders",
        "installed",
        "text",
        "plan",
        "evaluate",
        "word",
        "recognition",
        "which",
    ]
)

# What ADR 0038 section 3 forbids to third-party agents always. A rule finds candidates; the
# mark in agent_profiles.toml is the decision. (rule, words of the rule as text)
AGENT_RULES = {
    "send-mail": "sending mail",
    "passwords": "passwords and the login store",
    "sandro": "changing Sandro itself",
    "journal": "turning the journal off",
    "system-rollback": "rolling the system back",
    "other-windows": "clicking or typing in the windows of other apps (AT-SPI)",
    "vpn": "VPN and the kill switch",
}
PASSWORD_WORDS = re.compile(
    r"password|passwd|passphrase|secret|keyring|credential|sign_in|signin|login|totp",
    re.IGNORECASE,
)


def _(text: str) -> str:
    """English text is the gettext key; translated when a catalogue is installed."""
    return gettext.dgettext("vilna-agent-tools", text)


@dataclass(frozen=True)
class Problem:
    path: str
    message: str
    warning: bool = False

    def __str__(self) -> str:
        kind = "warning: " if self.warning else ""
        return f"{self.path}: {kind}{self.message}"


@dataclass
class Row:
    tool: str
    operation: str
    level: str
    manifest: str
    observer: bool = False
    forbidden_rule: str = ""
    forbidden_marked: bool = False
    exception: str = ""
    returns_external: bool = False
    personal: str = "no"
    writes: str = "unknown"  # yes / no / unknown
    why: list[str] = field(default_factory=list)
    masking: str = ""

    @property
    def name(self) -> str:
        return f"{self.tool}.{self.operation}"


@dataclass
class Profiles:
    observer_tools: list[str] = field(default_factory=list)
    observer_include: list[str] = field(default_factory=list)
    observer_exclude: list[str] = field(default_factory=list)
    personal_yes: list[str] = field(default_factory=list)
    personal_maybe: list[str] = field(default_factory=list)
    forbidden: dict[str, str] = field(default_factory=dict)  # operation -> rule
    exceptions: dict[str, str] = field(default_factory=dict)  # operation -> decision
    masking: dict[str, str] = field(default_factory=dict)  # operation -> how


# --- escaping ---------------------------------------------------------------------------


def clean(text: str, limit: int = 200) -> str:
    """Text safe for a terminal, Markdown and a log: hidden characters as \\uXXXX, cut."""
    out = []
    for ch in str(text):
        code = ord(ch)
        if unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs", "Zl", "Zp"):
            out.append(f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")
        elif ch in "|<>`\\":
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    joined = "".join(out)
    return joined if len(joined) <= limit else joined[: limit - 1] + "…"


# --- agent_profiles.toml ----------------------------------------------------------------


def _strings(value: object, where: str, problems: list[Problem], path: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        problems.append(Problem(path, f"{where} must be a list of non-empty strings"))
        return []
    return list(value)


def _entries(
    data: Mapping[str, object],
    key: str,
    fields: tuple[str, str],
    path: str,
    problems: list[Problem],
) -> dict[str, str]:
    out: dict[str, str] = {}
    value = data.get(key, [])
    if not isinstance(value, list):
        problems.append(Problem(path, f"[[{key}]] must be an array of tables"))
        return out
    for i, entry in enumerate(value):
        if not isinstance(entry, dict) or set(entry) != set(fields):
            problems.append(
                Problem(path, f"[[{key}]] entry {i + 1} needs exactly {fields[0]} and {fields[1]}")
            )
            continue
        op, extra = entry[fields[0]], entry[fields[1]]
        if not isinstance(op, str) or not isinstance(extra, str) or not op or not extra:
            problems.append(Problem(path, f"[[{key}]] entry {i + 1}: strings expected"))
            continue
        if op in out:
            problems.append(Problem(path, f"[[{key}]]: {clean(op)} is listed twice"))
        out[op] = extra
    return out


def parse_profiles(text: str, path: str = PROFILES) -> tuple[Profiles, list[Problem]]:
    problems: list[Problem] = []
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as err:
        return Profiles(), [Problem(path, f"not valid TOML: {clean(str(err))}")]
    known = {"version", "observer", "personal", "forbidden", "exception", "masking"}
    for key in sorted(set(data) - known):
        problems.append(Problem(path, f"unknown key {clean(key)!s}"))
    if data.get("version") != 1:
        problems.append(Problem(path, "version must be 1"))
    observer = data.get("observer", {})
    personal = data.get("personal", {})
    if not isinstance(observer, dict) or set(observer) - {"tools", "include", "exclude"}:
        problems.append(Problem(path, "[observer] has tools, include and exclude only"))
        observer = {}
    if not isinstance(personal, dict) or set(personal) - {"yes", "maybe"}:
        problems.append(Problem(path, "[personal] has yes and maybe only"))
        personal = {}
    prof = Profiles(
        observer_tools=_strings(observer.get("tools"), "[observer] tools", problems, path),
        observer_include=_strings(observer.get("include"), "[observer] include", problems, path),
        observer_exclude=_strings(observer.get("exclude"), "[observer] exclude", problems, path),
        personal_yes=_strings(personal.get("yes"), "[personal] yes", problems, path),
        personal_maybe=_strings(personal.get("maybe"), "[personal] maybe", problems, path),
        forbidden=_entries(data, "forbidden", ("operation", "rule"), path, problems),
        exceptions=_entries(data, "exception", ("operation", "decision"), path, problems),
        masking=_entries(data, "masking", ("operation", "how"), path, problems),
    )
    for op, rule in prof.forbidden.items():
        if rule not in AGENT_RULES:
            problems.append(
                Problem(
                    path,
                    f"[[forbidden]] {clean(op)}: unknown rule "
                    f"{clean(rule)} (known: {', '.join(AGENT_RULES)})",
                )
            )
    for op, how in prof.masking.items():
        if how not in MASKING:
            problems.append(
                Problem(path, f"[[masking]] {clean(op)}: how must be one of {', '.join(MASKING)}")
            )
    return prof, problems


# --- reading the manifests --------------------------------------------------------------


def manifest_paths(tracked: Sequence[str]) -> list[str]:
    return sorted(
        p for p in tracked
        if p.endswith(".toml") and any(p.startswith(d) and "/" not in p[len(d):]
                                       for d in MANIFEST_DIRS)
    )  # fmt: skip


def read_manifest(root: Path, path: str) -> tuple[dict | None, Problem | None]:
    full = root / path
    try:
        if full.is_symlink() or not full.is_file():
            return None, Problem(path, "not a regular file: skipped, as Sandro skips it", True)
        with full.open("rb") as f:
            raw = f.read(MAX_BYTES + 1)
    except OSError as err:
        return None, Problem(path, f"cannot read: {type(err).__name__}", True)
    if len(raw) > MAX_BYTES:
        return None, Problem(path, "over 64 KiB: skipped, as Sandro skips it", True)
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as err:
        return None, Problem(path, f"not a readable manifest: {clean(str(err), 120)}", True)
    if not isinstance(data.get("tool"), str) or not isinstance(data.get("operations"), dict):
        return None, Problem(path, "no tool or no [operations]: skipped", True)
    return data, None


def words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def matches(name: str, patterns: Sequence[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)


def effect(op_name: str, op: Mapping[str, object], hints: Mapping[str, object] | None) -> tuple[
        str, list[str]]:  # fmt: skip
    """Whether the operation changes something: (yes / no / unknown, the reasons)."""
    for key in ("undoable", "reversible", "egress"):
        if op.get(key) is True:
            return "yes", [f"manifest: {key}"]
    if isinstance(op.get("command_arg"), str):
        return "yes", ["manifest: command_arg (runs commands of the app)"]
    if hints:
        if hints.get("destructiveHint") is True:
            return "yes", ["server: destructiveHint"]
        if hints.get("readOnlyHint") is False:
            return "yes", ["server: readOnlyHint=false"]
        if hints.get("readOnlyHint") is True:
            return "no", ["server: readOnlyHint"]
    name_words = words(op_name)
    summary = op.get("summary") if isinstance(op.get("summary"), str) else ""
    first = words(summary)[:1]
    hit = sorted(set(name_words + first) & WRITE_WORDS)
    if hit:
        return "yes", [f"word: {', '.join(hit)}"]
    hit = sorted(set(name_words + first) & READ_WORDS)
    if hit:
        return "no", [f"word: {', '.join(hit)}"]
    return "unknown", ["no hint and no known word"]


def agent_rule(tool: str, op_name: str, writes: str) -> str:
    """The rule of ADR 0038 section 3 that forbids the operation to agents, or ""."""
    name_words = set(words(op_name))
    tool_words = set(words(tool))
    if "send" in name_words:
        return "send-mail"
    if PASSWORD_WORDS.search(op_name) or PASSWORD_WORDS.search(tool):
        return "passwords"
    if "sandro" in tool_words or name_words & {"set_program", "allow_folder"}:
        return "sandro"
    if name_words & {"journal", "mitos", "audit"} and writes != "no":
        return "journal"
    if tool.endswith(".system") and name_words & {"rollback", "restore"}:
        return "system-rollback"
    if "atspi" in tool_words and writes != "no":
        return "other-windows"
    if ("vpn" in tool_words or "killswitch" in name_words) and writes != "no":
        return "vpn"
    return ""


def personal_of(name: str, prof: Profiles) -> str:
    if matches(name, prof.personal_yes):
        return "yes"
    if matches(name, prof.personal_maybe):
        return "maybe"
    return "no"


def server_of(path: str, launch: object, repo: cm.Repo) -> tuple[object | None, Problem | None]:
    """The server of a manifest, read with ast by check_manifests; never imported or run."""
    if isinstance(launch, dict):
        module = launch.get("module")
        if not isinstance(module, str):
            program = launch.get("program")
            module = repo.scripts.get(program) if isinstance(program, str) else None
        found = cm.module_candidates(module, repo.py_files) if isinstance(module, str) else []
        if found and len(cm.server_files(found[0], repo.py_files)) > MAX_SERVER_FILES:
            why = f"the server {clean(found[0])} has over {MAX_SERVER_FILES} files; hints not read"
            return None, Problem(path, why, True)
    try:
        server, _notes = cm.locate_server(path, launch, repo)
    except (OSError, ValueError, RecursionError, MemoryError):
        return None, None
    return server, None


def collect(root: Path, tracked: Sequence[str], prof: Profiles) -> tuple[list[Row], list[Problem]]:
    problems: list[Problem] = []
    rows: list[Row] = []
    repo = cm.Repo.load(root, tracked)
    seen_tools: set[str] = set()
    for path in manifest_paths(tracked):
        data, problem = read_manifest(root, path)
        if problem:
            problems.append(problem)
        if data is None:
            continue
        tool = data["tool"]
        if tool in seen_tools:
            problems.append(
                Problem(
                    path,
                    f"the tool {clean(tool)} has two manifests; the first one counts, as in Sandro",
                    True,
                )
            )
            continue
        seen_tools.add(tool)
        server, problem = server_of(path, data.get("launch"), repo)
        if problem:
            problems.append(problem)
        for op_name, op in sorted(data["operations"].items()):
            if not isinstance(op, dict):
                problems.append(Problem(path, f"operations.{clean(op_name)} is not a table", True))
                continue
            level = op.get("level")
            if level not in LEVELS:
                problems.append(Problem(path, f"operations.{clean(op_name)}: unknown level", True))
                continue
            srv_tool = server.tools.get(op_name) if server else None
            hints = dict(srv_tool.hints) if srv_tool else None
            writes, why = effect(op_name, op, hints)
            row = Row(tool, op_name, level, path, returns_external=op.get("returns_external")
                      is True, writes=writes, why=why)  # fmt: skip
            rows.append(row)
    for row in rows:
        decide(row, prof)
    problems += judge(rows, prof)
    return rows, problems


def decide(row: Row, prof: Profiles) -> None:
    name = row.name
    row.personal = personal_of(name, prof)
    row.masking = prof.masking.get(name, "")
    row.exception = prof.exceptions.get(name, "")
    if row.level != "forbidden":
        row.forbidden_rule = agent_rule(row.tool, row.operation, row.writes)
    row.forbidden_marked = name in prof.forbidden
    in_area = row.tool in prof.observer_tools or matches(name, prof.observer_include)
    row.observer = (
        in_area
        and row.level in OBSERVER_LEVELS
        and not matches(name, prof.observer_exclude)
        and not (row.forbidden_rule and not row.exception)
        and row.level != "forbidden"
    )


def judge(rows: Sequence[Row], prof: Profiles) -> list[Problem]:
    problems: list[Problem] = []
    for row in rows:
        name = clean(row.name)
        if row.observer and row.writes == "yes":
            problems.append(
                Problem(
                    row.manifest,
                    _("in the Observer profile but it changes something")
                    + f": {name} ({row.why[0]})",
                )
            )
        if row.observer and row.writes == "unknown":
            problems.append(
                Problem(
                    row.manifest,
                    _("in the Observer profile and the check cannot tell whether it only reads")
                    + f": {name}",
                    True,
                )
            )
        if row.forbidden_rule and not row.forbidden_marked and not row.exception:
            problems.append(
                Problem(
                    row.manifest,
                    _("forbidden to agents by ADR 0038 but not marked in [[forbidden]]")
                    + f": {name} "
                    f"({AGENT_RULES[row.forbidden_rule]})",
                )
            )
        if row.observer and row.forbidden_marked:
            problems.append(
                Problem(
                    row.manifest,
                    _("marked forbidden to agents but in the Observer profile") + f": {name}",
                )
            )
        needs_mask = row.returns_external or row.personal == "yes"
        if row.observer and needs_mask:
            if not row.masking:
                problems.append(
                    Problem(
                        row.manifest,
                        _(
                            "in the Observer profile, returns "
                            "external or personal data and has "
                            "no [[masking]]"
                        )
                        + f": {name}",
                    )
                )
            elif row.masking == "pending":
                problems.append(
                    Problem(
                        row.manifest, _("masking for agents is still pending") + f": {name}", True
                    )
                )
    names = {r.name for r in rows}
    listed = (
        [("forbidden", o) for o in prof.forbidden] + [("exception", o) for o in prof.exceptions]
        + [("masking", o) for o in prof.masking]
    )  # fmt: skip
    for key, op in listed:
        if op not in names:
            problems.append(
                Problem(
                    PROFILES, f"[[{key}]] {clean(op)}: " + _("no manifest has this operation"), True
                )
            )
    for pattern in prof.observer_include + prof.observer_exclude:
        if not any(fnmatch.fnmatchcase(n, pattern) for n in names):
            problems.append(
                Problem(
                    PROFILES, f"[observer] {clean(pattern)}: " + _("matches no operation"), True
                )
            )
    return problems


# --- output -----------------------------------------------------------------------------


def yes_no(value: bool) -> str:
    return "yes" if value else "-"


def render_markdown(rows: Sequence[Row]) -> str:
    head = ["Tool", "Operation", "Level", "Observer", "Forbidden to agents", "External",
            "Personal", "Changes", "Masking"]  # fmt: skip
    lines = ["# " + _("Operations and agent profiles (ADR 0038)"), "",
             "| " + " | ".join(_(h) for h in head) + " |",
             "| " + " | ".join("---" for _h in head) + " |"]  # fmt: skip
    for r in rows:
        if r.forbidden_rule:
            forb = r.forbidden_rule + (" (marked)" if r.forbidden_marked else " (NOT marked)")
            if r.exception:
                forb += " (exception)"
        else:
            forb = "marked" if r.forbidden_marked else "-"
        changes = f"{r.writes}: {'; '.join(r.why)}"
        cells = [r.tool, r.operation, r.level, yes_no(r.observer), forb,
                 yes_no(r.returns_external), r.personal, changes, r.masking or "-"]  # fmt: skip
        lines.append("| " + " | ".join(clean(c, 120) for c in cells) + " |")
    observer = [r for r in rows if r.observer]
    lines += [
        "",
        _("Observer profile")
        + f": {len(observer)} "
        + _("operations")
        + "; "
        + _("forbidden to agents")
        + ": "
        + f"{sum(1 for r in rows if r.forbidden_rule or r.forbidden_marked)}.",
        "",
    ]
    return "\n".join(lines)


def render_json(rows: Sequence[Row], problems: Sequence[Problem]) -> str:
    data = {
        "version": 1,
        "operations": [
            {**{k: v for k, v in asdict(r).items() if k != "manifest"},
             "name": r.name, "manifest": r.manifest} for r in rows
        ],
        "observer": [r.name for r in rows if r.observer],
        "forbidden_to_agents": [r.name for r in rows if r.forbidden_rule or r.forbidden_marked],
        "problems": [{"path": p.path, "message": p.message, "warning": p.warning}
                     for p in problems],
    }  # fmt: skip
    return json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


# --- command line -----------------------------------------------------------------------

USAGE = (
    "usage: python3 tools/check_agent_profiles.py [--format md|json] [--output FILE] "
    "[--profiles FILE]"
)


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True, text=True,
        errors="surrogateescape",
    ).stdout  # fmt: skip
    return sorted(p for p in out.split("\0") if p)


def parse_args(argv: Sequence[str]) -> dict[str, str] | str:
    opts = {"--format": "md", "--output": "", "--profiles": ""}
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            return "help"
        if arg not in opts:
            return f"unknown argument: {arg}"
        if i + 1 >= len(argv):
            return f"{arg} needs a value"
        opts[arg] = argv[i + 1]
        i += 2
    if opts["--format"] not in ("md", "json"):
        return "--format must be md or json"
    return opts


def read_profiles(path: Path, shown: str) -> tuple[Profiles, list[Problem]]:
    try:
        if path.is_symlink() or not path.is_file():
            return Profiles(), [Problem(shown, "missing or not a regular file")]
        raw = path.read_bytes()
    except OSError as err:
        return Profiles(), [Problem(shown, f"cannot read: {type(err).__name__}")]
    if len(raw) > 1024 * 1024:
        return Profiles(), [Problem(shown, "over 1 MiB")]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return Profiles(), [Problem(shown, "not UTF-8")]
    return parse_profiles(text, shown)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    opts = parse_args(args)
    if isinstance(opts, str):
        if opts == "help":
            print(USAGE)
            return 0
        print(f"check_agent_profiles.py: {opts}", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        return 2
    try:
        tracked = tracked_files(ROOT)
    except (OSError, subprocess.CalledProcessError) as err:
        print(f"cannot list files with git ls-files: {type(err).__name__}", file=sys.stderr)
        return 2
    shown = opts["--profiles"] or PROFILES
    path = Path(opts["--profiles"]) if opts["--profiles"] else ROOT / PROFILES
    prof, problems = read_profiles(path, shown)
    rows, found = collect(ROOT, tracked, prof)
    problems += found
    text = render_markdown(rows) if opts["--format"] == "md" else render_json(rows, problems)
    if opts["--output"]:
        try:
            Path(opts["--output"]).write_text(text, encoding="utf-8", newline="\n")
        except OSError as err:
            print(f"{opts['--output']}: cannot write: {type(err).__name__}", file=sys.stderr)
            return 2
    else:
        sys.stdout.write(text)
    for problem in problems:
        print(problem, file=sys.stderr)
    errors = sum(not p.warning for p in problems)
    print(f"{len(rows)} operations checked: {errors} errors, {len(problems) - errors} warnings")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
