#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check that every program a systemd unit of the repository starts is shipped.

For every `*.service`, `*.socket`, `*.timer` and `*.path` in the repository
(and the drop-ins `*.d/*.conf`) the checker reads `ExecStart`, `ExecStartPre`,
`ExecStartPost`, `ExecStop`, `ExecStopPost`, `ExecReload` and
`ExecCondition`. The prefixes `-`, `@`, `+`, `!`, `!!` and `:` are
removed; with `@` the next word is `argv[0]` and the word after it is the
program. Lines continued with a backslash are joined. `/usr/bin/env` is looked
through (`-S`, `-i`, `NAME=value`), and so are the shells `sh`, `bash`
and `dash` with `-c`: the first word of the command string is checked too,
unless it is a shell builtin or holds a variable. For an interpreter
(`python3`, `sh` without `-c`, `perl`) the script it runs is checked as
well; for `python3 -m MODULE` the module is looked up among the Python
packages the repository builds.

The package that ships a program is found from the `%files` sections of the
RPM spec files in `obs/packages` (subpackages included; `%install` lines
`install ... SOURCE DEST` give the source of a file). A system program comes
from `SYSTEM_BINARIES`, a conservative table kept as data below. The unit's
own package is the package whose `%files` lists the unit.

A program is fine when its package is the unit's own package, is in the
`Requires`/`PreReq` of the unit's package, or is in the image: the
`Requires` of `vilna_base` (`obs/packages/patterns-vilna`), the names in
`image/packages.yaml` that are not `planned`, and what those packages of
the repository require themselves.

Units that no spec file ships (the servers in `infra`, `site/deploy` and
`reports/deploy`) are installed by an `install.sh` next to them. For them a
program is fine when that script installs it (`install ... DEST`) or installs
its package with `apt-get install`, or when the program is a file of the
repository checkout under `/opt/VilnaOS`.

Errors (exit code 1):

* `not-shipped`: no package of the repository ships the program and it is
  not in `SYSTEM_BINARIES`;
* `not-available`: the package that ships the program is neither the unit's
  package nor required by it nor in the image;
* `not-absolute`: the program is not an absolute path;
* `script-missing`: the script an interpreter runs is not in the repository.

Warnings (listed, exit code unchanged unless `--strict`):

* `only-recommended`: the package is only `Recommends` of the unit's
  package, and the unit has `ConditionFileIsExecutable=` for the program, so
  it is skipped when the package is missing;
* `recommended-not-in-image`: the package is only recommended and not in the
  image, without such a condition;
* `unknown-system-program`: a program outside the repository that is not in
  `SYSTEM_BINARIES`;
* `unit-not-packaged`: no spec file and no install script ships the unit;
* `shell-command-not-checked`: the command string of a shell is not a plain
  program name;
* `module-not-found`: a `-m` module is not a Python package of the repository;
* `unparsed-exec`: the value cannot be split into words.

Only repository files are read, opened without following symbolic links and
without blocking on FIFOs. Nothing is run or written. A file larger than its
limit, or not UTF-8, cannot be checked (exit code 2). Python 3.11+, standard
library, no network.

The check is off unless `VILNA_CHECK_UNIT_PACKAGES=1` is set or `--enable`
is given; without it the exit code is 2.

Run: VILNA_CHECK_UNIT_PACKAGES=1 python3 tools/check_unit_packages.py [--root DIR] [--json]
Exit code: 0 all good (warnings allowed), 1 problems found, 2 wrong call,
switched off, or an input that cannot be checked.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import posixpath
import re
import shlex
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
ENABLE_ENV = "VILNA_CHECK_UNIT_PACKAGES"

SPEC_DIR = "obs/packages"
PATTERN_SPEC = "obs/packages/patterns-vilna/patterns-vilna.spec"
PACKAGES_YAML = "image/packages.yaml"

MAX_FILE_BYTES = 1024 * 1024
MAX_LINES = 50_000
MAX_LINE = 16_384
MAX_WALK_ENTRIES = 200_000
MAX_UNITS = 5_000
MAX_SPECS = 2_000
SKIP_DIRS = frozenset({".git", ".venv", "venv", "node_modules", "__pycache__", ".ruff_cache"})

UNIT_SUFFIXES = (".service", ".socket", ".timer", ".path")
EXEC_KEYS = frozenset(
    {
        "ExecStart",
        "ExecStartPre",
        "ExecStartPost",
        "ExecStop",
        "ExecStopPost",
        "ExecReload",
        "ExecCondition",
    }
)

# System programs and the package that ships them (openSUSE names; Debian uses
# the same names for these). Data of this check: a program that is not here and
# not shipped by the repository is reported, never guessed.
SYSTEM_BINARIES: dict[str, str] = {
    "/bin/sh": "bash",
    "/usr/bin/sh": "bash",
    "/bin/bash": "bash",
    "/usr/bin/bash": "bash",
    "/usr/bin/dash": "dash",
    "/usr/bin/env": "coreutils",
    "/bin/rm": "coreutils",
    "/usr/bin/rm": "coreutils",
    "/usr/bin/mkdir": "coreutils",
    "/usr/bin/install": "coreutils",
    "/usr/bin/python3": "python3",
    "/usr/bin/python": "python3",
    "/usr/bin/perl": "perl",
    "/usr/bin/podman": "podman",
    "/usr/bin/docker": "docker",
    "/usr/bin/distrobox-upgrade": "distrobox",
    "/usr/bin/distrobox": "distrobox",
    "/usr/bin/flatpak": "flatpak",
    "/usr/bin/systemctl": "systemd",
    "/usr/bin/xdg-dbus-proxy": "xdg-dbus-proxy",
    "/usr/sbin/transactional-update": "transactional-update",
    "/usr/bin/transactional-update": "transactional-update",
}
# Prefixes whose programs all come from one package.
SYSTEM_PREFIXES: tuple[tuple[str, str], ...] = (("/usr/lib/systemd/systemd-", "systemd"),)

MACROS = {
    "%{_bindir}": "/usr/bin",
    "%{_sbindir}": "/usr/sbin",
    "%{_libexecdir}": "/usr/libexec",
    "%{_prefix}": "/usr",
    "%{_unitdir}": "/usr/lib/systemd/system",
    "%{_userunitdir}": "/usr/lib/systemd/user",
    "%{_libdir}": "/usr/lib",
    "%{_datadir}": "/usr/share",
    "%{_sysconfdir}": "/etc",
}
UNIT_DIRS = ("/usr/lib/systemd/system/", "/usr/lib/systemd/user/", "/etc/systemd/system/")

INTERPRETERS = frozenset({"python", "python3", "perl", "ruby"})
SHELLS = frozenset({"sh", "bash", "dash"})
SHELL_BUILTINS = frozenset(
    {
        ".", ":", "[", "alias", "break", "cd", "command", "continue", "echo", "eval", "exec",
        "exit", "export", "false", "getopts", "hash", "printf", "pwd", "read", "readonly",
        "return", "set", "shift", "test", "times", "trap", "true", "type", "ulimit", "umask",
        "unset", "wait",
    }
)  # fmt: skip
ENV_FLAGS_WITH_ARG = frozenset({"-u", "--unset", "-C", "--chdir"})
CHECKOUT_PREFIX = "/opt/VilnaOS/"

INVISIBLE = frozenset(
    "\u00ad\u034f\u061c\u180e\u200b\u200c\u200d\u200e\u200f"
    "\u202a\u202b\u202c\u202d\u202e\u2060\u2061\u2062\u2063\u2064"
    "\u2066\u2067\u2068\u2069\ufeff"
)


class InputError(Exception):
    """Input that cannot be read or parsed safely (exit code 2)."""


@dataclass(frozen=True)
class Finding:
    path: str
    line: int
    level: str  # "error" or "warning"
    rule: str
    message: str

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "line": self.line,
            "level": self.level,
            "rule": self.rule,
            "message": self.message,
        }


@dataclass
class Package:
    name: str
    spec: str
    requires: set[str] = field(default_factory=set)
    recommends: set[str] = field(default_factory=set)
    files: list[str] = field(default_factory=list)


def show(text: object, limit: int = 80) -> str:
    """A short, escaped form of a value for a message (never raw control characters)."""
    value = text if isinstance(text, str) else repr(text)
    out = []
    for ch in value[:limit]:
        if ch.isprintable() and ch not in INVISIBLE:
            out.append(ch)
        else:
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
    return "".join(out) + ("..." if len(value) > limit else "")


# --------------------------------------------------------------------------------------
# Reading and walking
# --------------------------------------------------------------------------------------


def read_file(path: Path, label: str) -> bytes:
    """Read a regular file without following a symbolic link and without blocking."""
    try:
        info = os.lstat(path)
    except OSError as err:
        raise InputError(f"{label}: {err.strerror or err}") from None
    except ValueError:
        raise InputError(f"{label}: invalid file name") from None
    if stat.S_ISLNK(info.st_mode):
        raise InputError(f"{label}: is a symbolic link; not followed")
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"{label}: not a regular file")
    if info.st_size > MAX_FILE_BYTES:
        raise InputError(f"{label}: larger than {MAX_FILE_BYTES} bytes")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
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
    return data


def decode(data: bytes, label: str) -> str:
    if b"\x00" in data:
        raise InputError(f"{label}: contains a NUL byte")
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as err:
        line = data[: err.start].count(b"\n") + 1
        raise InputError(f"{label}:{line}: not valid UTF-8") from None
    lines = text.split("\n")
    if len(lines) > MAX_LINES:
        raise InputError(f"{label}: more than {MAX_LINES} lines")
    for number, line in enumerate(lines, start=1):
        if len(line) > MAX_LINE:
            raise InputError(f"{label}:{number}: a line longer than {MAX_LINE} characters")
    return text


def read_text(root: Path, rel: str) -> str:
    return decode(read_file(root / rel, rel), rel)


def is_regular(root: Path, rel: str) -> bool:
    try:
        return stat.S_ISREG(os.lstat(root / rel).st_mode)
    except (OSError, ValueError):
        return False


def walk(root: Path) -> list[str]:
    """Relative paths of the regular files under root; links and SKIP_DIRS are not entered."""
    found: list[str] = []
    seen = 0
    stack = [(root, "")]
    while stack:
        folder, rel = stack.pop()
        try:
            entries = sorted(os.scandir(folder), key=lambda e: e.name)
        except OSError as err:
            raise InputError(f"{rel or '.'}: {err.strerror or err}") from None
        for entry in entries:
            seen += 1
            if seen > MAX_WALK_ENTRIES:
                raise InputError(f"more than {MAX_WALK_ENTRIES} files under the root")
            child = f"{rel}/{entry.name}" if rel else entry.name
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in SKIP_DIRS:
                        stack.append((Path(entry.path), child))
                elif entry.is_file(follow_symlinks=False):
                    found.append(child)
            except OSError:
                continue
    return sorted(found)


def is_unit(rel: str) -> bool:
    name = posixpath.basename(rel)
    if name.endswith(UNIT_SUFFIXES):
        return True
    parent = posixpath.basename(posixpath.dirname(rel))
    return (
        name.endswith(".conf")
        and parent.endswith(".d")
        and parent[: -len(".d")].endswith(UNIT_SUFFIXES)
    )


# --------------------------------------------------------------------------------------
# Spec files
# --------------------------------------------------------------------------------------


def join_continuations(text: str) -> list[tuple[int, str]]:
    """Lines with the line number of their first part; a line ending in a backslash continues."""
    out: list[tuple[int, str]] = []
    pending: str | None = None
    start = 0
    for number, raw in enumerate(text.split("\n"), start=1):
        line = raw.rstrip("\r")
        if pending is None:
            start = number
            pending = line
        else:
            pending += " " + line.strip()
        if pending.endswith("\\") and not pending.endswith("\\\\"):
            pending = pending[:-1]
            continue
        out.append((start, pending))
        pending = None
    if pending is not None:
        out.append((start, pending))
    return out


def expand_macros(word: str, name: str) -> str:
    word = word.replace("%{name}", name)
    for macro, value in MACROS.items():
        word = word.replace(macro, value)
    return word


NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*")
VERSION_RE = re.compile(r"[0-9][0-9A-Za-z._]*")


def dependency_names(value: str) -> set[str]:
    """Package names of a Requires line; file paths, versions and rich deps are left out."""
    names: set[str] = set()
    for word in value.replace(",", " ").split():
        if word.startswith("/") or word.startswith("("):
            if word == "/usr/bin/python3":
                names.add("python3")
            continue
        word = word.replace("%{name}", "").strip()
        if NAME_RE.fullmatch(word) and not VERSION_RE.fullmatch(word):
            names.add(word)
    return names


FILE_ATTRS = re.compile(
    r"^%(?:config(?:\([^)]*\))?|doc|license|dir|attr\([^)]*\)|ghost|verify\([^)]*\)|artifact)$"
)
SECTION_END = ("%description", "%prep", "%build", "%check", "%changelog", "%files")


def parse_spec(rel: str, text: str) -> tuple[dict[str, Package], dict[str, str]]:
    """Packages of one spec file and the install sources: installed path -> source word."""
    main = ""
    packages: dict[str, Package] = {}
    sources: dict[str, str] = {}
    section = "header"  # header, package-header, files, install, other
    current = ""
    for _, line in join_continuations(text):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("%"):
            word = stripped.split(None, 1)[0]
            rest = stripped[len(word) :].strip()
            parts = rest.split()
            if word == "%package":
                if len(parts) >= 2 and parts[0] == "-n":
                    current = parts[1]
                elif parts:
                    current = f"{main}-{parts[0]}"
                packages.setdefault(current, Package(current, rel))
                section = "package-header"
                continue
            if word == "%files":
                if len(parts) >= 2 and parts[0] == "-n":
                    current = parts[1]
                elif parts and not parts[0].startswith("-"):
                    current = f"{main}-{parts[0]}"
                else:
                    current = main
                packages.setdefault(current, Package(current, rel))
                section = "files"
                continue
            if word == "%install":
                section = "install"
                continue
            if word.startswith(SECTION_END) or word.startswith(("%pre", "%post")):
                section = "other"
                continue
        if section in ("header", "package-header"):
            key, sep, value = stripped.partition(":")
            if not sep:
                continue
            key = key.strip()
            if key == "Name" and section == "header":
                main = value.strip()
                packages.setdefault(main, Package(main, rel))
                current = main
            elif (key.startswith("Requires") or key.startswith("PreReq")) and current in packages:
                packages[current].requires |= dependency_names(value)
            elif key == "Recommends" and current in packages:
                packages[current].recommends |= dependency_names(value)
        elif section == "files" and current in packages:
            words = [w for w in stripped.split() if not FILE_ATTRS.match(w)]
            if "-f" in words:
                continue
            for word in words:
                packages[current].files.append(expand_macros(word, main))
        elif section == "install":
            words = stripped.split()
            if len(words) >= 3 and words[0] == "install":
                cleaned: list[str] = []
                skip = False
                for w in words[1:]:
                    if skip:
                        skip = False
                        continue
                    if w in ("-m", "-o", "-g"):
                        skip = True
                        continue
                    if w.startswith("-"):
                        continue
                    cleaned.append(w)
                if len(cleaned) >= 2:
                    dest = expand_macros(cleaned[-1], main)
                    dest = dest.replace("%{buildroot}", "").replace("$RPM_BUILD_ROOT", "")
                    sources[dest] = cleaned[-2]
    return packages, sources


def files_match(pattern: str, path: str) -> bool:
    if any(ch in pattern for ch in "*?["):
        return fnmatch.fnmatchcase(path, pattern)
    return pattern == path


# --------------------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------------------


@dataclass
class ExecLine:
    line: int
    key: str
    value: str


def parse_unit(text: str) -> tuple[list[ExecLine], list[str]]:
    """Exec lines and the paths of ConditionFileIsExecutable= of a unit."""
    execs: list[ExecLine] = []
    guards: list[str] = []
    for number, line in join_continuations(text):
        stripped = line.strip()
        if not stripped or stripped[0] in "#;" or stripped.startswith("["):
            continue
        key, sep, value = stripped.partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip()
        if key in EXEC_KEYS:
            if value:
                execs.append(ExecLine(number, key, value))
        elif key == "ConditionFileIsExecutable":
            guards.append(value.lstrip("!"))
    return execs, guards


def split_words(value: str) -> list[str] | None:
    try:
        return shlex.split(value, posix=True)
    except ValueError:
        return None


def strip_prefixes(word: str) -> tuple[str, str]:
    prefixes = ""
    while len(word) > 1 and word[0] in "-@+!:":
        prefixes += word[0]
        word = word[1:]
    return prefixes, word


@dataclass
class Program:
    """A program an Exec line runs: the executable, or a script or module it runs."""

    path: str
    kind: str  # "binary", "script", "module", "shell-word"


def shell_first_word(command: str) -> str | None:
    words = split_words(command)
    if not words:
        return None
    while len(words) > 1 and "=" in words[0] and not words[0].startswith(("/", ".")):
        words = words[1:]
    return words[0]


def programs_of(value: str) -> tuple[list[Program], str | None]:
    """The programs of one Exec value, or a reason why it cannot be read."""
    words = split_words(value)
    if words is None:
        return [], "unparsed-exec"
    if not words:
        return [], None
    prefixes, first = strip_prefixes(words[0])
    rest = words[1:]
    if "@" in prefixes and rest:
        # The word after the path is argv[0]; the arguments follow it.
        rest = rest[1:]
    programs = [Program(first, "binary")]
    if posixpath.basename(first) == "env":
        i = 0
        while i < len(rest):
            w = rest[i]
            if w in ENV_FLAGS_WITH_ARG:
                i += 2
                continue
            if w.startswith("-") or ("=" in w and not w.startswith("/")):
                i += 1
                continue
            break
        if i < len(rest):
            inner = rest[i] if "/" in rest[i] else "/usr/bin/" + rest[i]
            programs.append(Program(inner, "binary"))
            programs.extend(interpreter_programs(inner, rest[i + 1 :]))
        return programs, None
    programs.extend(interpreter_programs(first, rest))
    return programs, None


def interpreter_programs(executable: str, args: list[str]) -> list[Program]:
    base = posixpath.basename(executable)
    is_python = base.startswith("python")
    if not (is_python or base in INTERPRETERS or base in SHELLS):
        return []
    i = 0
    while i < len(args):
        w = args[i]
        if base in SHELLS and w.startswith("-") and not w.startswith("--") and "c" in w[1:]:
            if i + 1 >= len(args):
                return []
            first = shell_first_word(args[i + 1])
            if first is None or first in SHELL_BUILTINS:
                return []
            if "$" in first or "`" in first or "/" not in first:
                return [Program(first, "shell-word")]
            return [Program(first, "script")]
        if is_python and w == "-m":
            return [Program(args[i + 1], "module")] if i + 1 < len(args) else []
        if is_python and w in ("-W", "-X"):
            i += 2
            continue
        if w == "--":
            i += 1
            break
        if w.startswith("-"):
            i += 1
            continue
        break
    if i < len(args) and args[i] != "-":
        return [Program(args[i], "script")]
    return []


# --------------------------------------------------------------------------------------
# The check
# --------------------------------------------------------------------------------------


def yaml_image_names(text: str) -> set[str]:
    names = set()
    section = ""
    for line in text.split("\n"):
        if line and not line[0].isspace() and line.rstrip().endswith(":"):
            section = line.split(":")[0].strip()
        if section == "not_in_image":
            continue
        m = re.search(r"\{name:\s*([^,\s]+)\s*,(.*)\}", line)
        if m and "status: planned" not in m.group(2):
            names.add(m.group(1))
    return names


def providers_of(path: str, packages: dict[str, Package]) -> list[str]:
    return sorted(p.name for p in packages.values() if any(files_match(f, path) for f in p.files))


def system_package(path: str) -> str | None:
    if path in SYSTEM_BINARIES:
        return SYSTEM_BINARIES[path]
    for prefix, package in SYSTEM_PREFIXES:
        if path.startswith(prefix):
            return package
    return None


def module_providers(module: str, packages: dict[str, Package]) -> list[str]:
    top = module.split(".")[0]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", top):
        return []
    found = set()
    for p in packages.values():
        for f in p.files:
            if "site-packages/" in f or "python_sitelib" in f:
                tail = f.rstrip("/")
                if tail.endswith("/" + top) or tail.endswith("/" + top + ".py"):
                    found.add(p.name)
    return sorted(found)


def install_scripts(files: list[str]) -> dict[str, str]:
    return {
        posixpath.dirname(f): f
        for f in files
        if posixpath.basename(f).startswith("install") and f.endswith(".sh")
    }


def deploy_info(root: Path, script: str) -> tuple[set[str], set[str], dict[str, str]]:
    """Destinations an install script writes, packages it installs, destination -> source."""
    text = read_text(root, script)
    dests: set[str] = set()
    apts: set[str] = set()
    sources: dict[str, str] = {}
    for _, line in join_continuations(text):
        words = [w.strip("\"'") for w in line.strip().split()]
        if not words or words[0].startswith("#"):
            continue
        for idx, w in enumerate(words):
            if w in ("apt-get", "apt") and "install" in words[idx + 1 :]:
                for p in words[words.index("install", idx + 1) + 1 :]:
                    if not p.startswith("-") and NAME_RE.fullmatch(p):
                        apts.add(p)
                break
        if "install" not in words:
            continue
        idx = words.index("install")
        if idx > 0 and words[idx - 1] in ("apt-get", "apt"):
            continue
        args: list[str] = []
        skip = False
        for w in words[idx + 1 :]:
            if skip:
                skip = False
                continue
            if w in ("-m", "-o", "-g"):
                skip = True
                continue
            if w.startswith("-") or w in ("||", "&&", ";"):
                continue
            args.append(w)
        if len(args) >= 2 and "-d" not in words[idx + 1 :]:
            dest = args[-1]
            for src in args[:-1]:
                target = dest if not dest.endswith("/") else dest + posixpath.basename(src)
                dests.add(target)
                sources[target] = src
    return dests, apts, sources


def nearest_script(unit: str, scripts: dict[str, str]) -> str | None:
    folder = posixpath.dirname(unit)
    while True:
        if folder in scripts:
            return scripts[folder]
        if not folder:
            return None
        folder = posixpath.dirname(folder)


def source_in_repo(src: str, script_dir: str, files: set[str]) -> bool:
    """Whether the source of an install line is a file of the repository (or a build output)."""
    src = src.replace('"', "")
    if "target/" in src or "buildroot" in src:
        return True
    for var in ("$here/", "$HERE/", "$root/", "${here}/", "${HERE}/"):
        src = src.replace(var, "")
    if "$" in src:
        return True  # cannot tell; do not report
    rel = src if src in files else posixpath.normpath(posixpath.join(script_dir, src))
    return rel in files or any(f.endswith("/" + src) for f in files)


def check(root: Path) -> tuple[list[Finding], dict[str, int]]:
    files = walk(root)
    units = [f for f in files if is_unit(f)]
    if len(units) > MAX_UNITS:
        raise InputError(f"more than {MAX_UNITS} unit files")
    specs = [f for f in files if f.startswith(SPEC_DIR + "/") and f.endswith(".spec")]
    if len(specs) > MAX_SPECS:
        raise InputError(f"more than {MAX_SPECS} spec files")
    packages: dict[str, Package] = {}
    sources: dict[str, str] = {}
    for spec in specs:
        found, src = parse_spec(spec, read_text(root, spec))
        for name, pkg in found.items():
            if name in packages:
                packages[name].files.extend(pkg.files)
                packages[name].requires |= pkg.requires
                packages[name].recommends |= pkg.recommends
            else:
                packages[name] = pkg
        sources.update(src)

    image: set[str] = set()
    if is_regular(root, PATTERN_SPEC):
        pattern, _ = parse_spec(PATTERN_SPEC, read_text(root, PATTERN_SPEC))
        for pkg in pattern.values():
            image |= pkg.requires
            image.add(pkg.name)
    if is_regular(root, PACKAGES_YAML):
        image |= yaml_image_names(read_text(root, PACKAGES_YAML))
    # What the image's own repository packages require comes with them.
    frontier = list(image)
    while frontier:
        pkg = packages.get(frontier.pop())
        if pkg is None:
            continue
        for req in pkg.requires - image:
            image.add(req)
            frontier.append(req)

    scripts = install_scripts(files)
    findings: list[Finding] = []
    counts = {"units": len(units), "exec_lines": 0, "programs": 0, "ok": 0}
    file_set = set(files)

    for unit in units:
        text = read_text(root, unit)
        execs, guards = parse_unit(text)
        base = posixpath.basename(unit)
        owners = sorted(
            p.name
            for p in packages.values()
            if any(
                f.startswith(UNIT_DIRS) and files_match(posixpath.basename(f), base)
                for f in p.files
            )
        )
        owner = owners[0] if owners else None
        script = None if owner else nearest_script(unit, scripts)
        deploy = deploy_info(root, script) if script else None
        if owner is None and script is None and execs:
            findings.append(
                Finding(
                    unit,
                    0,
                    "warning",
                    "unit-not-packaged",
                    "no spec file and no install script ships this unit",
                )
            )
        for ex in execs:
            counts["exec_lines"] += 1
            programs, problem = programs_of(ex.value)
            if problem:
                findings.append(
                    Finding(
                        unit, ex.line, "warning", problem, f"{ex.key}= cannot be split into words"
                    )
                )
                continue
            for prog in programs:
                counts["programs"] += 1
                result = judge(
                    root,
                    unit,
                    ex,
                    prog,
                    owner,
                    packages,
                    image,
                    guards,
                    deploy,
                    script,
                    sources,
                    file_set,
                )
                if result is None:
                    counts["ok"] += 1
                else:
                    findings.append(result)
    return findings, counts


def judge(
    root: Path,
    unit: str,
    ex: ExecLine,
    prog: Program,
    owner: str | None,
    packages: dict[str, Package],
    image: set[str],
    guards: list[str],
    deploy: tuple[set[str], set[str], dict[str, str]] | None,
    script: str | None,
    sources: dict[str, str],
    files: set[str],
) -> Finding | None:
    path = prog.path
    what = f"{ex.key}= runs {show(path)}"
    if prog.kind == "shell-word":
        return Finding(
            unit,
            ex.line,
            "warning",
            "shell-command-not-checked",
            f"{ex.key}= runs a shell command starting with {show(path)}, not checked",
        )
    if prog.kind == "module":
        provs = module_providers(path, packages)
        if not provs:
            return Finding(
                unit,
                ex.line,
                "warning",
                "module-not-found",
                f"{ex.key}= runs module {show(path)}, which no package of the repository ships",
            )
        return availability(unit, ex, what, provs, owner, packages, image, guards, path)
    if not path.startswith("/"):
        return Finding(
            unit, ex.line, "error", "not-absolute", f"{what}, which is not an absolute path"
        )

    if prog.kind == "script" and path.startswith(CHECKOUT_PREFIX):
        rel = path[len(CHECKOUT_PREFIX) :]
        if rel in files:
            return None
        return Finding(
            unit, ex.line, "error", "script-missing", f"{what}, which is not in the repository"
        )

    if owner is None and deploy is not None and script is not None:
        dests, apts, dsources = deploy
        if path in dests:
            src = dsources.get(path, "")
            if source_in_repo(src, posixpath.dirname(script), files):
                return None
            return Finding(
                unit,
                ex.line,
                "error",
                "script-missing",
                f"{what}, installed by {script} from {show(src)}, which is not in the repository",
            )
        if path.startswith(CHECKOUT_PREFIX):
            if path[len(CHECKOUT_PREFIX) :] in files:
                return None
            return Finding(
                unit, ex.line, "error", "script-missing", f"{what}, which is not in the repository"
            )
        pkg = system_package(path)
        if pkg:
            if pkg in apts:
                return None
            return Finding(
                unit,
                ex.line,
                "error",
                "not-available",
                f"{what} from {pkg}, which {script} does not install",
            )
        provs = providers_of(path, packages)
        if provs:
            return (
                None
                if any(p in apts for p in provs)
                else Finding(
                    unit,
                    ex.line,
                    "error",
                    "not-available",
                    f"{what} from {', '.join(provs)}, which {script} does not install",
                )
            )
        return Finding(
            unit,
            ex.line,
            "error",
            "not-shipped",
            f"{what}, which {script} does not install and which is not in the table of "
            "system programs",
        )

    provs = providers_of(path, packages)
    if provs:
        src = sources.get(path)
        if src and "$" not in src and "%" not in src and not src.startswith(("/", "target/")):
            spec_dir = posixpath.dirname(packages[provs[0]].spec)
            if not source_in_repo(src, spec_dir, files):
                return Finding(
                    unit,
                    ex.line,
                    "error",
                    "not-shipped",
                    f"{what}, which {provs[0]} installs from {show(src)}, missing in the "
                    "repository",
                )
        return availability(unit, ex, what, provs, owner, packages, image, guards, path)
    pkg = system_package(path)
    if pkg:
        return availability(unit, ex, what, [pkg], owner, packages, image, guards, path)
    repo_like = posixpath.basename(path).startswith(("vilna", "sandro", "gloxi"))
    if repo_like or path.startswith(("/opt/", "/usr/local/", "/srv/")):
        return Finding(
            unit,
            ex.line,
            "error",
            "not-shipped",
            f"{what}, which nothing in the repository ships",
        )
    return Finding(
        unit,
        ex.line,
        "warning",
        "unknown-system-program",
        f"{what}, which is not in the table of system programs",
    )


def availability(
    unit: str,
    ex: ExecLine,
    what: str,
    provs: list[str],
    owner: str | None,
    packages: dict[str, Package],
    image: set[str],
    guards: list[str],
    path: str,
) -> Finding | None:
    names = ", ".join(provs)
    if owner is None:
        if any(p in image for p in provs):
            return None
        return Finding(
            unit,
            ex.line,
            "warning",
            "unit-not-packaged",
            f"{what} from {names}, and the unit is in no package",
        )
    own = packages.get(owner)
    requires = own.requires if own else set()
    recommends = own.recommends if own else set()
    if owner in provs or any(p in requires or p in image for p in provs):
        return None
    if any(p in recommends for p in provs):
        if path in guards:
            return Finding(
                unit,
                ex.line,
                "warning",
                "only-recommended",
                f"{what} from {names}, only recommended by {owner} and not in the image; "
                "the unit is skipped while the program is missing",
            )
        return Finding(
            unit,
            ex.line,
            "warning",
            "recommended-not-in-image",
            f"{what} from {names}, only recommended by {owner} and not in the image",
        )
    return Finding(
        unit,
        ex.line,
        "error",
        "not-available",
        f"{what} from {names}, which {owner} does not require and which is not in the image",
    )


# --------------------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_unit_packages.py",
        description="Check that every program a systemd unit starts is shipped and available.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument(
        "--root", default=None, help="repository root (default: the repo of this file)"
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument(
        "--strict", action="store_true", help="warnings make the exit code 1 as well"
    )
    return parser


def emit_error(message: str, as_json: bool) -> int:
    message = show(message, 400)
    if as_json:
        print(json.dumps({"ok": False, "exit_code": 2, "error": message}, ensure_ascii=False))
    print(f"check_unit_packages: {message}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(None if argv is None else list(argv))
    except SystemExit as err:
        return 0 if err.code in (0, None) else 2
    as_json = bool(args.json)
    enabled = args.enable or os.environ.get(ENABLE_ENV) == "1"
    if not enabled:
        return emit_error(
            f"check_unit_packages is off: set {ENABLE_ENV}=1 or pass --enable", as_json
        )
    if args.root is not None and (not args.root or "\0" in args.root or len(args.root) > 4096):
        return emit_error("--root needs a usable folder name", as_json)
    root = Path(args.root) if args.root else ROOT
    try:
        if not stat.S_ISDIR(os.stat(root).st_mode):
            return emit_error(f"{show(str(root), 300)}: not a folder", as_json)
        findings, counts = check(root)
    except InputError as err:
        return emit_error(str(err), as_json)
    except (OSError, ValueError, RecursionError, MemoryError) as err:
        return emit_error(f"cannot be checked ({type(err).__name__})", as_json)

    findings.sort(key=lambda f: (f.level != "error", f.rule, f.path, f.line, f.message))
    errors = sum(f.level == "error" for f in findings)
    warnings = len(findings) - errors
    code = 1 if errors or (args.strict and warnings) else 0
    if as_json:
        print(
            json.dumps(
                {
                    "ok": code == 0,
                    "exit_code": code,
                    "units": counts["units"],
                    "exec_lines": counts["exec_lines"],
                    "programs": counts["programs"],
                    "errors": errors,
                    "warnings": warnings,
                    "findings": [f.as_dict() for f in findings],
                },
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        for f in findings:
            where = f"{f.path}:{f.line}" if f.line else f.path
            print(f"{where}: {f.level}: {f.rule}: {f.message}")
        print(
            f"check_unit_packages: {counts['units']} units, {counts['exec_lines']} Exec lines, "
            f"{counts['programs']} programs checked, {counts['ok']} available, "
            f"{errors} errors, {warnings} warnings"
        )
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
