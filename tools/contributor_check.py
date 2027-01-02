#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check whether the programs needed to build and test Vilna are present (D394).

Each program is looked up on PATH with shutil.which and started only with its fixed
version argument. This script installs nothing, writes no files and uses no shell.
Relative PATH entries are ignored so that a program in the current directory is not
started by accident. Executable paths and raw program output are not printed.

Without --profile every program is checked: the base programs are required and the
others are optional (warnings). With one or more --profile options only the base
programs and those of the chosen profiles are checked, and all of them are required.

The check is off unless VILNA_CONTRIBUTOR_CHECK=1 is set or --enable is given.

Run: python3 tools/contributor_check.py --enable [--profile NAME ...] [--json] [--strict]
Exit code: 0 all required programs are usable, 1 a required program is missing or
unusable (or an optional one with --strict), 2 wrong call, switched off, or input over
the limits.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import selectors
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass

ENABLE_ENV = "VILNA_CONTRIBUTOR_CHECK"
DEFAULT_TIMEOUT = 5
MAX_ARGS = 32
MAX_ARG_CHARS = 256
MAX_PATH_CHARS = 64 * 1024
MAX_OUTPUT_BYTES = 4096
VERSION = re.compile(r"(?<![A-Za-z0-9_.])v?([0-9]{1,4})\.([0-9]{1,4})(?:\.([0-9]{1,6}))?")


@dataclass(frozen=True)
class Program:
    name: str
    minimum: tuple[int, int] | None
    purpose: str


PROGRAMS = {
    p.name: p
    for p in (
        Program("git", None, "Get the source code and review changes"),
        Program("python3", (3, 11), "Run Python components and repository checks"),
        Program("uv", None, "Prepare Python environments and run tests"),
        Program("rustc", (1, 85), "Compile Rust components"),
        Program("cargo", (1, 85), "Build and test Rust components"),
        Program("rustfmt", None, "Check Rust formatting"),
        Program("cargo-clippy", None, "Lint Rust components"),
        Program("node", (22,), "Test the GNOME Shell extension logic"),
        Program("glib-compile-schemas", None, "Compile GNOME Shell extension settings"),
        Program("flatpak", None, "Work with Flatpak builds"),
        Program("flatpak-builder", None, "Build the Gloxi Flatpak"),
    )
}

PROFILES: dict[str, tuple[str, ...]] = {
    "base": ("git", "python3", "uv"),
    "rust": ("rustc", "cargo", "rustfmt", "cargo-clippy"),
    "shell": ("node", "glib-compile-schemas"),
    "flatpak": ("flatpak", "flatpak-builder"),
}
PROFILES["all"] = tuple(name for names in PROFILES.values() for name in names)


@dataclass(frozen=True)
class Result:
    name: str
    status: str
    required: bool
    version: str | None
    minimum: str | None
    purpose: str


class InputError(Exception):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        clean = "".join(ch if ch.isprintable() else "?" for ch in message)[:MAX_ARG_CHARS]
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {clean}\n")


def version_text(version: tuple[int, ...] | None) -> str | None:
    return None if version is None else ".".join(str(part) for part in version)


def find(name: str) -> str | None:
    raw = os.environ.get("PATH", os.defpath)
    if len(raw) > MAX_PATH_CHARS:
        raise InputError(f"PATH is longer than {MAX_PATH_CHARS} characters")
    entries = [entry for entry in raw.split(os.pathsep) if entry and os.path.isabs(entry)]
    if not entries:
        return None
    return shutil.which(name, path=os.pathsep.join(entries))


def stop(process: subprocess.Popen[bytes]) -> None:
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
    except (ProcessLookupError, PermissionError):
        pass
    process.wait()


def probe(path: str, timeout: float) -> tuple[str, bytes]:
    """Run a fixed version query and return its status and bounded output."""
    env = dict(os.environ)
    # Newer rustup versions would otherwise download a toolchain named by the project.
    env["RUSTUP_AUTO_INSTALL"] = "0"
    try:
        process = subprocess.Popen(
            [path, "--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            shell=False,
            env=env,
            start_new_session=os.name == "posix",
        )
    except (OSError, ValueError):
        return "failed", b""
    assert process.stdout is not None
    data = bytearray()
    status = "ok"
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    status = "timeout"
                    break
                if not selector.select(remaining):
                    status = "timeout"
                    break
                chunk = os.read(
                    process.stdout.fileno(), min(4096, MAX_OUTPUT_BYTES + 1 - len(data))
                )
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > MAX_OUTPUT_BYTES:
                    status = "output-too-large"
                    break
        if status == "ok":
            try:
                code = process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                status = "timeout"
            else:
                if code != 0:
                    status = "failed"
    finally:
        if process.returncode is None:
            stop(process)
        process.stdout.close()
    return status, bytes(data[:MAX_OUTPUT_BYTES])


def parse_version(data: bytes) -> tuple[int, int, int] | None:
    text = data.decode("utf-8", errors="replace")
    for line in text.splitlines():
        match = VERSION.search(line)
        if match:
            return int(match[1]), int(match[2]), int(match[3] or 0)
    return None


def check(program: Program, required: bool, timeout: float) -> Result:
    path = find(program.name)
    status = "missing"
    version: tuple[int, int, int] | None = None
    if path is not None:
        status, data = probe(path, timeout)
        if status == "ok":
            version = parse_version(data)
            if version is None:
                status = "unknown-version"
            elif program.minimum is not None:
                minimum = program.minimum + (0,) * (3 - len(program.minimum))
                if version < minimum:
                    status = "too-old"
    return Result(
        program.name,
        status,
        required,
        version_text(version),
        version_text(program.minimum),
        program.purpose,
    )


def select(profiles: Sequence[str]) -> list[tuple[Program, bool]]:
    if not profiles:
        base = set(PROFILES["base"])
        return [(program, name in base) for name, program in PROGRAMS.items()]
    chosen = set(PROFILES["base"])
    for profile in profiles:
        chosen.update(PROFILES[profile])
    return [(program, True) for name, program in PROGRAMS.items() if name in chosen]


def timeout_value(value: str) -> int:
    if not re.fullmatch(r"[0-9]{1,2}", value) or not 1 <= int(value) <= 30:
        raise argparse.ArgumentTypeError("timeout must be a whole number from 1 to 30 seconds")
    return int(value)


def render(results: Sequence[Result]) -> str:
    width = max(len(r.name) for r in results)
    lines = ["Development programs for Vilna (nothing is installed):"]
    for r in results:
        level = "required" if r.required else "optional"
        version = r.version or "-"
        need = f", needs {r.minimum}+" if r.minimum else ""
        lines.append(
            f"{r.name:<{width}}  {r.status:<16}  {level:<8}  {version}{need}  - {r.purpose}"
        )
    bad = sum(r.status != "ok" and r.required for r in results)
    warnings = sum(r.status != "ok" and not r.required for r in results)
    lines.append(
        f"{len(results)} programs checked: {bad} required problem(s), {warnings} warning(s)"
    )
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if len(args_list) > MAX_ARGS or any(len(arg) > MAX_ARG_CHARS for arg in args_list):
        print(
            f"error: at most {MAX_ARGS} arguments of {MAX_ARG_CHARS} characters each are allowed",
            file=sys.stderr,
        )
        return 2
    parser = Parser(
        description="Check the programs needed to build and test Vilna. Installs nothing.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--profile",
        action="append",
        choices=tuple(PROFILES),
        default=[],
        help="check only this component and the base programs; may be repeated",
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--strict", action="store_true", help="also return 1 for optional programs")
    parser.add_argument(
        "--timeout",
        type=timeout_value,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help="time limit for each program, 1 to 30 seconds (default: 5)",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    args = parser.parse_args(args_list)
    if not args.enable and os.environ.get(ENABLE_ENV) != "1":
        print(f"switched off; set {ENABLE_ENV}=1 or use --enable", file=sys.stderr)
        return 2
    try:
        selected = select(args.profile)
        # Check the whole PATH before starting any program.
        if len(os.environ.get("PATH", os.defpath)) > MAX_PATH_CHARS:
            raise InputError(f"PATH is longer than {MAX_PATH_CHARS} characters")
        results = [check(program, required, args.timeout) for program, required in selected]
    except InputError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    failed = any(r.status != "ok" and (r.required or args.strict) for r in results)
    code = 1 if failed else 0
    if args.json:
        report = {"programs": [asdict(r) for r in results], "exit_code": code}
        print(json.dumps(report, indent=2))
    else:
        print(render(results), end="")
    return code


if __name__ == "__main__":
    sys.exit(main())
