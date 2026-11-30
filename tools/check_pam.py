#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check PAM configs and the scripts that change them.

The files looked at are the tracked PAM configs and the scripts or specs that
write them or call ``pam-config``, under ``image/``, ``obs/packages/``,
``obs/images/`` and ``installer/``, plus any ``*.spec`` or ``*.sh`` that runs
``pam-config``. ``obs/images/`` is included because that is where the image
``config.sh`` scripts live.

For every PAM line (and every ``pam-config`` call or write to ``pam.d``):

* ``pam_fprintd`` is allowed only in the service ``gdm-fingerprint``. It must
  not appear in ``common-auth``, ``sudo``, ``polkit-1``, ``su`` or ``login``,
  nor in any other service. ``pam-config --add --fprint`` (or ``--fprintd``)
  would put it in ``common-auth`` and is an error.
* ``nullok`` on an ``auth`` or ``password`` module is an error unless the
  file and service are listed in ``DOCUMENTED_NULLOK``. There is no such
  exception on the current repo.
* ``pam_rootok`` is allowed only in ``su`` and ``su-l`` (the login form of
  ``su``).
* ``pam_permit`` must not appear in an ``auth`` line.

Violations the repo already has on ``main`` are listed in ``LEGACY`` and are
warnings (``path: warning: LEGACY: ...``). Anything else is an error and
makes the exit code 1. A ``LEGACY`` entry that nothing matches any more is a
warning too: delete it.

A package dependency such as ``Requires: pam-config`` or ``Requires:
fprintd-pam`` is not a change to PAM and is not reported. Commented-out PAM
lines are ignored. Only ``git ls-files`` is run; nothing else is executed,
nothing is read from the network and nothing is written.

Run: python3 tools/check_pam.py [FILE ...]
Without arguments every tracked relevant file is checked; with arguments,
those files (any path). Exit code: 0 all good (warnings allowed), 1 problems
found, 2 wrong call.
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent

MAX_BYTES = 4 * 1024 * 1024
BINARY_PROBE = 8192

# Directories that hold PAM configs and the scripts that change them.
# obs/images/ is included for the image config.sh / disk.sh scripts.
SCAN_ROOTS = ("image/", "obs/packages/", "obs/images/", "installer/")
SPEC_OR_SCRIPT_SUFFIXES = (".spec", ".sh")

FPRINTD_ONLY_SERVICE = "gdm-fingerprint"
FPRINTD_NAMED_FORBIDDEN = frozenset({"common-auth", "sudo", "polkit-1", "su", "login"})
ROOTOK_SERVICES = frozenset({"su", "su-l"})
PAM_TYPES = frozenset({"auth", "account", "password", "session"})
INCLUDE_CONTROLS = frozenset({"include", "substack"})
FPRINTD_PAM_CONFIG_FLAGS = frozenset({"--fprint", "--fprintd", "-fprint", "-fprintd"})
NULLOK_TYPES = frozenset({"auth", "password"})

# File suffixes that are never themselves a PAM service name.
NOT_A_SERVICE_SUFFIX = frozenset(
    {
        ".spec",
        ".sh",
        ".py",
        ".pyi",
        ".kiwi",
        ".md",
        ".rst",
        ".txt",
        ".yml",
        ".yaml",
        ".toml",
        ".xml",
        ".json",
        ".po",
        ".pot",
        ".in",
        ".conf",
        ".css",
        ".svg",
        ".desktop",
        ".policy",
        ".rules",
        ".service",
        ".preset",
        ".timer",
        ".path",
        ".target",
    }
)

RPM_DEP = re.compile(
    r"^\s*(?:BuildRequires|Requires|Recommends|Suggests|Supplements|Enhances|"
    r"Provides|Obsoletes|Conflicts|PreReq|Source\d*|Patch\d*)(?:\([^)]*\))?\s*:",
    re.IGNORECASE,
)
PAM_DIR_IN_PATH = re.compile(
    r"(?:^|/)(?:(?:usr/)?(?:local/)?(?:etc|lib|lib64)/)?pam\.d/(?P<svc>[^/]+)$"
)
PAM_DIR_IN_TEXT = re.compile(
    r"(?:(?:/usr)?(?:/local)?(?:/etc|/lib|/lib64)|/usr/etc)/pam\.d/"
    r"(?P<svc>[A-Za-z0-9][A-Za-z0-9._+-]*)"
)
HEREDOC = re.compile(r"<<[-]?[ \t]*(?P<quote>['\"]?)(?P<end>[A-Za-z0-9_]+)(?P=quote)")
PAM_CONFIG_WORD = re.compile(r"(?:^|[\s;|&(`])(?:(?:/usr)?/s?bin/)?pam-config(?=\s|$)")
# A command that only prints text, not one that runs pam-config.
ECHO_PREFIX = re.compile(r"^\s*(?:echo|printf|:)(?:\s|$)")
MODULE_NAME = re.compile(r"(?:^|/)(pam_[A-Za-z0-9_]+)(?:\.so)?$")
NULLOK_OPTION = re.compile(r"(?<![\w])nullok(?![\w])")
SERVICE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
HEADER_PAM = re.compile(r"^#%PAM", re.MULTILINE)

# (path from the repo root, rule, service). Empty on the current main: there
# are no PAM configs or pam-config calls that change a service. Fix the file,
# then delete the line.
LEGACY: frozenset[tuple[str, str, str]] = frozenset()

# (path from the repo root, service) where nullok on a password or auth
# module is documented. Empty: nothing in the repo documents an exception.
DOCUMENTED_NULLOK: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True)
class Problem:
    path: str
    message: str
    line: int = 0
    warning: bool = False
    rule: str = ""
    service: str = ""
    legacy: bool = False

    def __str__(self) -> str:
        where = f"line {self.line}: " if self.line else ""
        kind = "warning: " if self.warning else ""
        tag = "LEGACY: " if self.legacy else ""
        return f"{self.path}: {kind}{tag}{where}{self.message}"


@dataclass(frozen=True)
class PamLine:
    ptype: str
    control: str
    module: str
    options: tuple[str, ...]
    include: bool
    service: str | None = None  # set for the pam.conf four-field form


def _norm_module(raw: str) -> str:
    name = raw.strip().strip("\"'").rstrip("*")
    found = MODULE_NAME.search(name)
    if found:
        return found.group(1).lower()
    return name.lower()


def _split_bracket_control(parts: list[str]) -> tuple[str, list[str]] | None:
    """Return (control, remaining parts) when control is ``[... ]`` or a word."""
    if not parts:
        return None
    if not parts[0].startswith("["):
        return parts[0].lower(), parts[1:]
    chunks = [parts[0]]
    if parts[0].endswith("]") and parts[0] != "[":
        return parts[0], parts[1:]
    for index, item in enumerate(parts[1:], start=1):
        chunks.append(item)
        if item.endswith("]"):
            return " ".join(chunks), parts[index + 1 :]
    return None


def parse_pam_line(line: str) -> PamLine | None:
    """Parse one PAM config line. Comments are ignored. None if it is not one."""
    stripped = line.split("#", 1)[0].strip()
    if not stripped:
        return None
    if stripped.startswith("-"):
        stripped = stripped[1:].lstrip()
    parts = stripped.split()
    if len(parts) < 2:
        return None
    pam_service: str | None = None
    ptype = parts[0].lower()
    rest = parts[1:]
    if ptype not in PAM_TYPES:
        if len(parts) >= 3 and parts[1].lower() in PAM_TYPES:
            pam_service = parts[0]
            ptype = parts[1].lower()
            rest = parts[2:]
        else:
            return None
    split = _split_bracket_control(rest)
    if split is None:
        return None
    control, module_parts = split
    if control in INCLUDE_CONTROLS:
        if not module_parts:
            return None
        return PamLine(ptype, control, module_parts[0], tuple(module_parts[1:]), True, pam_service)
    if not module_parts:
        return None
    module = _norm_module(module_parts[0])
    if not module.startswith("pam_"):
        return None
    return PamLine(ptype, control, module, tuple(module_parts[1:]), False, pam_service)


def looks_like_pam_config(path: str, text: str) -> bool:
    """True when the file is a PAM config (by path or by its lines)."""
    suffix = Path(path).suffix.lower()
    if pam_service_from_path(path) is not None and suffix not in NOT_A_SERVICE_SUFFIX:
        return True
    name = Path(path).name
    if name == "pam.conf" or name.endswith(".pam"):
        return True
    if _script_or_spec(path):
        return False
    parsed = [parse_pam_line(line) for line in text.splitlines()]
    found = sum(item is not None for item in parsed)
    return found >= 2 or (found == 1 and bool(HEADER_PAM.search(text)))


def pam_service_from_path(path: str) -> str | None:
    posix = path.replace("\\", "/")
    found = PAM_DIR_IN_PATH.search(posix)
    if found:
        return found.group("svc")
    return None


def service_from_file(path: str, text: str) -> str | None:
    """Service name of a PAM config file, or None when it is pam.conf / unknown."""
    named = pam_service_from_path(path)
    if named is not None:
        return named
    name = Path(path).name
    if name == "pam.conf":
        return None
    if name.endswith(".pam"):
        name = name[: -len(".pam")]
    if _script_or_spec(path):
        return None
    if (
        SERVICE_NAME.match(name)
        and Path(path).suffix.lower() not in NOT_A_SERVICE_SUFFIX
        and looks_like_pam_config(path, text)
    ):
        return name
    return None


def _script_or_spec(path: str) -> bool:
    name = Path(path).name
    suffix = Path(path).suffix.lower()
    if suffix in {".spec", ".sh", ".py", ".kiwi", ".in"}:
        return True
    return name in {"config.sh", "disk.sh", "config", "disk"}


def in_scan_roots(path: str) -> bool:
    posix = path.replace("\\", "/").lstrip("./")
    return any(posix == root[:-1] or posix.startswith(root) for root in SCAN_ROOTS)


def is_spec_or_script(path: str) -> bool:
    posix = path.replace("\\", "/").lower()
    return posix.endswith(SPEC_OR_SCRIPT_SUFFIXES)


def is_candidate(path: str, text: str | None = None) -> bool:
    """Whether a tracked file should be checked when scanning the whole repo."""
    posix = path.replace("\\", "/").lstrip("./")
    if in_scan_roots(posix):
        if text is None:
            return True
        name = Path(posix).name
        if pam_service_from_path(posix) is not None or name == "pam.conf" or name.endswith(".pam"):
            return True
        if looks_like_pam_config(posix, text):
            return True
        return _mentions_pam_change(text)
    if is_spec_or_script(posix):
        return text is None or _mentions_pam_change(text)
    return False


def _mentions_pam_change(text: str) -> bool:
    if PAM_DIR_IN_TEXT.search(text):
        return True
    if re.search(r"(?<![\w-])pam_(?:fprintd|rootok|permit)\b", text):
        return True
    if re.search(r"(?<![\w-])nullok(?![\w-])", text) and re.search(r"(?<![\w-])pam_", text):
        return True
    for _, logical in join_continuations(text):
        code = _strip_shell_comment(logical)
        if not code.strip() or RPM_DEP.match(code):
            continue
        if PAM_CONFIG_WORD.search(code) and not ECHO_PREFIX.match(code):
            return True
    return False


def join_from(lines: list[str], index: int) -> tuple[str, int]:
    """``lines[index]`` with the lines its trailing backslashes continue, and the last index.

    The same as repeating ``piece.rstrip()[:-1] + " " + next_line``, but the
    pieces are kept in a list so a long run of continuations stays linear.
    """
    parts = [lines[index]]
    while index + 1 < len(lines):
        last = len(parts) - 1
        while last >= 0 and not parts[last].rstrip():
            last -= 1
        if last < 0:
            break
        tail = parts[last].rstrip()
        if not tail.endswith("\\"):
            break
        del parts[last + 1 :]
        parts[last] = tail[:-1]
        parts.append(" " + lines[index + 1])
        index += 1
    return "".join(parts), index


def join_continuations(text: str) -> list[tuple[int, str]]:
    """Join lines that end in a backslash. The line number is the first line."""
    lines = text.splitlines()
    out: list[tuple[int, str]] = []
    index = 0
    while index < len(lines):
        start = index + 1
        piece, index = join_from(lines, index)
        out.append((start, piece))
        index += 1
    return out


def _strip_shell_comment(line: str) -> str:
    """Drop a ``#`` comment that is not inside quotes."""
    in_single = False
    in_double = False
    escape = False
    for index, char in enumerate(line):
        if escape:
            escape = False
            continue
        if char == "\\" and not in_single:
            escape = True
            continue
        if char == "'" and not in_double:
            in_single = not in_single
            continue
        if char == '"' and not in_single:
            in_double = not in_double
            continue
        if (
            char == "#"
            and not in_single
            and not in_double
            and (index == 0 or line[index - 1].isspace())
        ):
            return line[:index]
    return line


def check_pam_lines(
    path: str,
    lines: Sequence[tuple[int, str]],
    service: str | None,
) -> list[Problem]:
    """Apply the four rules to already-numbered PAM lines."""
    problems: list[Problem] = []
    for number, text in lines:
        parsed = parse_pam_line(text)
        if parsed is None:
            continue
        current = parsed.service or service
        problems += _rules_for_line(path, number, parsed, current)
    return problems


def _rules_for_line(path: str, number: int, parsed: PamLine, service: str | None) -> list[Problem]:
    problems: list[Problem] = []
    label = service or "unknown service"
    if parsed.include:
        return problems
    if parsed.module == "pam_fprintd" and service != FPRINTD_ONLY_SERVICE:
        where = service if service else "an unknown service"
        problems.append(
            Problem(
                path,
                f"pam_fprintd is only allowed in {FPRINTD_ONLY_SERVICE}, not in {where}",
                number,
                rule="fprintd",
                service=service or "",
            )
        )
    if parsed.module == "pam_rootok" and service not in ROOTOK_SERVICES:
        if service is None:
            detail = "pam_rootok is only allowed in su (and su-l), not in an unknown service"
        else:
            detail = f"pam_rootok is only allowed in su (and su-l), not in {label}"
        problems.append(Problem(path, detail, number, rule="rootok", service=service or ""))
    if parsed.module == "pam_permit" and parsed.ptype == "auth":
        problems.append(
            Problem(
                path,
                f"pam_permit is not allowed in auth ({label})",
                number,
                rule="permit",
                service=service or "",
            )
        )
    if (
        parsed.ptype in NULLOK_TYPES
        and any(NULLOK_OPTION.search(opt) for opt in parsed.options)
        and (path, service or "") not in DOCUMENTED_NULLOK
    ):
        problems.append(
            Problem(
                path,
                f"nullok on {parsed.module} in {parsed.ptype} is not documented ({label})",
                number,
                rule="nullok",
                service=service or "",
            )
        )
    return problems


def check_pam_file(path: str, text: str) -> list[Problem]:
    service = service_from_file(path, text)
    numbered = [(index, line) for index, line in enumerate(text.splitlines(), 1)]
    return check_pam_lines(path, numbered, service)


def _pam_config_flags(args: list[str]) -> tuple[bool, list[str]]:
    """Return (adding, flags) for a pam-config invocation."""
    adding = False
    deleting = False
    flags: list[str] = []
    for item in args:
        if item in {"--add", "-a"}:
            adding = True
        elif item in {"--delete", "-d"}:
            deleting = True
        elif item.startswith("-"):
            flags.append(item.strip('"' + "',"))
    return (adding and not deleting), flags


def _iter_pam_config_args(command: str) -> Iterable[tuple[int, list[str]]]:
    """Yield (offset, argv-without-name) for each pam-config in a logical line."""
    for found in PAM_CONFIG_WORD.finditer(command):
        start = found.end()
        chunk = command[start:]
        chunk = re.split(r"\s*[;|&]\s*", chunk, maxsplit=1)[0]
        try:
            args = shlex.split(chunk, posix=True)
        except ValueError:
            args = chunk.split()
        yield found.start(), args


def check_pam_config_calls(path: str, text: str) -> list[Problem]:
    problems: list[Problem] = []
    for number, logical in join_continuations(text):
        code = _strip_shell_comment(logical)
        if not code.strip() or RPM_DEP.match(code):
            continue
        if ECHO_PREFIX.match(code):
            continue
        if not PAM_CONFIG_WORD.search(code):
            continue
        for _, args in _iter_pam_config_args(code):
            adding, flags = _pam_config_flags(args)
            if not adding:
                continue
            lower = {flag.lower() for flag in flags}
            if lower & FPRINTD_PAM_CONFIG_FLAGS:
                problems.append(
                    Problem(
                        path,
                        "pam-config --add --fprint would put pam_fprintd in common-auth",
                        number,
                        rule="fprintd",
                        service="common-auth",
                    )
                )
            if any(NULLOK_OPTION.search(flag) for flag in flags):
                problems.append(
                    Problem(
                        path,
                        "pam-config --add with a nullok flag is not documented "
                        "(common-auth / common-password)",
                        number,
                        rule="nullok",
                        service="common-auth",
                    )
                )
    return problems


def _extract_quoted(text: str) -> list[str]:
    out: list[str] = []
    for found in re.finditer(r"\"([^\"\\]|\\.)*\"|'([^'\\]|\\.)*'", text):
        raw = found.group(0)
        try:
            out.append(ast_unquote(raw))
        except ValueError:
            out.append(raw[1:-1])
    return out


def ast_unquote(raw: str) -> str:
    """Undo one layer of shell quotes without evaluating anything else."""
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        inner = raw[1:-1]
        if raw[0] == "'":
            # printf 'line\n' still uses \n as a format escape.
            return inner.replace("\\n", "\n")

        def _escape(match: re.Match[str]) -> str:
            table = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}
            return table.get(match.group(1), match.group(1))

        return re.sub(r"\\(.)", _escape, inner)
    return raw


def check_embedded_pam_lines(path: str, text: str) -> list[Problem]:
    """PAM lines written by a script: heredocs to pam.d, echo/printf, same-line paths."""
    problems: list[Problem] = []
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        number = index + 1
        # Join backslash continuations for path / heredoc detection.
        logical, index = join_from(lines, index)
        code = _strip_shell_comment(logical)
        heredoc = HEREDOC.search(code)
        dest = PAM_DIR_IN_TEXT.search(code)
        if heredoc and dest:
            end = heredoc.group("end")
            body: list[tuple[int, str]] = []
            index += 1
            while index < len(lines):
                if lines[index].rstrip("\r") == end or lines[index].lstrip("\t") == end:
                    break
                body.append((index + 1, lines[index]))
                index += 1
            problems += check_pam_lines(path, body, dest.group("svc"))
            index += 1
            continue
        if not dest and not parse_pam_line(code):
            # Quoted PAM lines on the same line as a pam.d path, or alone.
            pass
        service = dest.group("svc") if dest else None
        snippets = [code]
        snippets += _extract_quoted(code)
        for snippet in snippets:
            for piece in snippet.split("\n"):
                parsed = parse_pam_line(piece)
                if parsed is None:
                    continue
                current = parsed.service or service
                problems += _rules_for_line(path, number, parsed, current)
        index += 1
    return problems


def check_script(path: str, text: str) -> list[Problem]:
    problems = check_pam_config_calls(path, text)
    problems += check_embedded_pam_lines(path, text)
    return _dedupe(problems)


def _dedupe(problems: list[Problem]) -> list[Problem]:
    seen: set[tuple[str, int, str, str]] = set()
    out: list[Problem] = []
    for item in problems:
        key = (item.path, item.line, item.rule, item.message)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def apply_legacy(problems: list[Problem], complete: bool) -> list[Problem]:
    """Known old problems become warnings; stale LEGACY entries are warnings."""
    result: list[Problem] = []
    used: set[tuple[str, str, str]] = set()
    for item in problems:
        key = (item.path, item.rule, item.service)
        if not item.warning and key in LEGACY:
            used.add(key)
            item = Problem(
                item.path,
                item.message,
                item.line,
                True,
                item.rule,
                item.service,
                True,
            )
        result.append(item)
    if complete:
        for path, rule, service in sorted(set(LEGACY) - used):
            where = f" in {service}" if service else ""
            result.append(
                Problem(
                    path,
                    f"LEGACY entry {rule}{where} matches nothing: delete it",
                    0,
                    True,
                    "legacy",
                    service,
                )
            )
    return result


def read_text(path: Path) -> tuple[str | None, str]:
    """(text, reason): the text of a file, or None and why it is not scanned."""
    try:
        info = os.lstat(path)
    except OSError as err:
        return None, f"cannot read: {err.strerror or err}"
    if stat.S_ISLNK(info.st_mode):
        return None, "symlink"
    if not stat.S_ISREG(info.st_mode):
        return None, "not a regular file"
    if info.st_size > MAX_BYTES:
        return None, "too large"
    try:
        data = path.read_bytes()
    except OSError as err:
        return None, f"cannot read: {err.strerror or err}"
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace"), ""
    if b"\0" in data[:BINARY_PROBE]:
        return None, "binary"
    return data.decode("utf-8", errors="replace"), ""


def path_might_be_relevant(path: str) -> bool:
    """True when the path itself may hold a PAM config, a spec or a script."""
    posix = path.replace("\\", "/").lstrip("./")
    return in_scan_roots(posix) or is_spec_or_script(posix)


def check(
    root: Path, paths: Sequence[str], *, complete: bool = False
) -> tuple[list[Problem], dict[str, int]]:
    problems: list[Problem] = []
    stats = {"files": 0, "scanned": 0, "skipped": 0}
    for rel in paths:
        stats["files"] += 1
        if complete and not path_might_be_relevant(rel):
            stats["skipped"] += 1
            continue
        text, reason = read_text(root / rel)
        if text is None:
            stats["skipped"] += 1
            if reason == "too large":
                problems.append(
                    Problem(
                        rel,
                        f"larger than {MAX_BYTES // (1024 * 1024)} MiB: not scanned",
                        warning=True,
                        rule="too-large",
                    )
                )
            elif reason in {"symlink", "not a regular file", "binary"}:
                continue
            else:
                problems.append(Problem(rel, reason, rule="unreadable"))
            continue
        if complete and not is_candidate(rel, text):
            stats["skipped"] += 1
            continue
        stats["scanned"] += 1
        if looks_like_pam_config(rel, text) and not _script_or_spec(rel):
            problems += check_pam_file(rel, text)
        else:
            problems += check_script(rel, text)
    problems = apply_legacy(_dedupe(problems), complete)
    problems.sort(key=lambda item: (item.warning, item.path, item.line, item.message))
    return problems, stats


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        errors="surrogateescape",
    ).stdout
    return sorted(path for path in out.split("\0") if path)


def main(argv: list[str] | None = None) -> int:
    try:
        args = sys.argv[1:] if argv is None else argv
        usage = "usage: python3 tools/check_pam.py [FILE ...]"
        if args in (["-h"], ["--help"]):
            print(usage)
            return 0
        if any(item.startswith("-") for item in args):
            print(usage, file=sys.stderr)
            return 2
        if args:
            base = Path.cwd()
            paths = [os.path.normpath(item) for item in args]
            missing = [item for item in paths if not os.path.lexists(base / item)]
            if missing:
                print(f"no such file: {', '.join(missing)}", file=sys.stderr)
                return 2
            complete = False
        else:
            base = ROOT
            try:
                paths = tracked_files(ROOT)
            except (OSError, subprocess.CalledProcessError) as err:
                print(f"cannot list files with git ls-files: {err}", file=sys.stderr)
                return 2
            complete = True
        problems, stats = check(base, paths, complete=complete)
        for item in problems:
            print(item, file=sys.stderr)
        errors = sum(not item.warning for item in problems)
        print(
            f"{stats['scanned']} files checked ({stats['files']} listed, "
            f"{stats['skipped']} skipped): {errors} errors, "
            f"{len(problems) - errors} warnings"
        )
        return 1 if errors else 0
    except (OSError, ValueError) as err:
        print(f"{os.path.basename(__file__)}: cannot check: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    # A file name that is not UTF-8 is printed escaped, not as a traceback.
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
