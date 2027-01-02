#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Watch the parts of GNOME Shell that Vilna depends on.

An update of GNOME Shell can break Vilna without any error: GNOME 51 stopped
asking for the fingerprint on the login screen and nothing failed, it just
disappeared. This check reads the JavaScript of GNOME Shell and verifies:

* the extension (no GNOME Shell needed): every module it imports from the
  Shell and every method it overrides is named in ``CONTRACTS``, so a new
  dependency cannot be added without saying what it needs;
* the contracts (``--library`` or ``--shell``): the code each Vilna feature
  relies on is still there, and code known to break a feature is not;
* the baseline (add ``--baseline``): the watched files have not changed since
  somebody last looked at them. After reading the change and trying the login
  and lock screens, accept it with ``--update``.

A contract with ``known`` is already broken: it is a warning, and a warning
again once it holds, so that ``known`` is then removed.

Run: python3 tools/check_gnome_shell.py
     python3 tools/check_gnome_shell.py --library /usr/lib64/gnome-shell/libshell-51.so
     python3 tools/check_gnome_shell.py --shell DIR [--baseline | --update] [--version V]
``DIR`` holds ``org/gnome/shell/...``. ``--library`` runs ``gresource`` to
read the Shell's files; nothing is read from the network. Only ``--update``
writes (the baseline). Exit code: 0 all good (warnings allowed), 1 problems
found, 2 wrong call or unreadable input.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "shell-extension" / "vilna@stdenis1980.github.io"
BASELINE = ROOT / "tools" / "gnome_shell_baseline.json"
PREFIX = "org/gnome/shell/"
# Watched whole: the login and lock screens, where a change is hard to notice.
WATCHED_DIRS = ("gdm/",)


@dataclass(frozen=True)
class Contract:
    """What one Vilna feature needs from one file of the Shell."""

    name: str
    feature: str
    file: str  # below org/gnome/shell/
    require: tuple[str, ...] = ()
    forbid: tuple[str, ...] = ()
    hooks: tuple[str, ...] = ()  # methods the extension overrides
    known: str = ""


CONTRACTS = (
    Contract(
        "login-fingerprint",
        "a finger on the sensor logs in on the login screen (#285)",
        "gdm/authServicesLegacy.js",
        require=(r"'gdm-fingerprint'", r"_connectFingerprintManager\(\)\s*\{"),
        forbid=(r"_connectFingerprintManager\(\)\s*\{\s*if\s*\(!this\._reauthOnly\)\s*return;",),
        known="GNOME Shell 51 asks fprintd only on the lock screen (found 2026-12-06)",
    ),
    Contract(
        "lock-fingerprint",
        "a finger unlocks the lock screen",
        "gdm/authServicesLegacy.js",
        require=(r"FingerprintManager\.getFingerprintManager\(\)", r"checkReaderType\("),
    ),
    Contract(
        "login-hint",
        "one sentence instead of GNOME's fingerprint hint (loginHint.js)",
        "gdm/authPrompt.js",
        require=(r"\bsetMessage\(message",),
        hooks=("setMessage",),
    ),
    Contract(
        "login-hint-text",
        "the texts loginHint.js recognises GNOME's hint by",
        "gdm/authServicesLegacy.js",
        require=(r"\(or place finger on reader\)", r"\(or swipe finger across reader\)"),
    ),
    Contract(
        "login-user",
        "the login screen picks the person (loginUser.js)",
        "gdm/loginDialog.js",
        require=(
            r"\b_showUserList\(\)\s*\{", r"\b_onUserListActivated\(", r"\bcontainsUser\(",
            r"\bgetItemFromUserName\(", r"\b_userListLoaded\b", r"\b_disableUserList\b",
            r"\b_timedLoginBatch\b", r"\b_userSelectionBox\b", r"\b_userList\b",
            r"\b_userManager\b", r"this\._user\b",
        ),
        hooks=("_showUserList",),
    ),
    Contract(
        "login-user-return",
        "the login screen picks the person again after returning to it (#859)",
        "gdm/loginDialog.js",
        require=(
            r"\b_loginScreenSessionActivated\(\)\s*\{",
            r"this\._loginScreenSessionActivated\(\)",
            r"this\._greeterSessionProxy",
        ),
        hooks=("_loginScreenSessionActivated",),
    ),
    Contract(
        "apps-button",
        "the name of the apps button on the dock (appsButton.js)",
        "ui/dash.js",
        require=(r"\bShowAppsIcon\b", r"\bsetLabelText\(text\)", r"_\('Show Apps'\)"),
        hooks=("setLabelText",),
    ),
    Contract(
        "window-motion",
        "window animations (windowMotion.js)",
        "ui/windowManager.js",
        require=(r"\b_shouldAnimateActor\(actor,\s*types\)",),
        hooks=("_shouldAnimateActor",),
    ),
    Contract(
        "widgets-layer",
        "desktop widgets sit above the background (widgets.js)",
        "ui/layout.js",
        require=(r"this\._backgroundGroup\s*=",),
    ),
    Contract(
        "widgets-calendar",
        "events in the widgets (widgets.js)",
        "ui/calendar.js",
        require=(r"\bclass DBusEventSource\b",),
    ),
    Contract(
        "password-layout",
        "a Latin layout in password fields (passwordLayout.js)",
        "ui/status/keyboard.js",
        require=(r"export function getInputSourceManager\(",),
    ),
    Contract(
        "password-purpose",
        "the Shell's input method knows a field is a password",
        "misc/inputMethod.js",
        require=(r"InputContentPurpose\.PASSWORD",),
    ),
    Contract(
        "notifications",
        "Vilna's notifications (rollback, VPN, weather)",
        "ui/messageTray.js",
        require=(r"export function getSystemSource\(", r"\bclass Notification\b", r"\bclass Source\b"),
    ),
)
# Imported modules with nothing particular to require beyond being there.
PLAIN_IMPORTS = ("extensions/extension.js", "ui/main.js", "ui/panelMenu.js", "ui/popupMenu.js")

IMPORT = re.compile(r"resource:///org/gnome/shell/([A-Za-z0-9_./-]+\.js)")
HOOK = re.compile(r"overrideMethod\([^\n]*?,\s*'([A-Za-z0-9_]+)'")


def check_extension(extension: Path, contracts=CONTRACTS, plain=PLAIN_IMPORTS) -> list[str]:
    """Dependencies of the extension that no contract names."""
    files = {c.file for c in contracts} | set(plain)
    hooks = {h for c in contracts for h in c.hooks}
    problems = []
    for path in sorted(extension.rglob("*.js")):
        # prefs.js runs in another process, with its own resources.
        text = path.read_text(encoding="utf-8")
        where = path.relative_to(extension).as_posix()
        for module in IMPORT.findall(text):
            if module not in files and not module.startswith("Extensions/"):
                problems.append(f"{where}: imports {module}: add it to CONTRACTS or PLAIN_IMPORTS")
        for method in HOOK.findall(text):
            if method not in hooks:
                problems.append(f"{where}: overrides {method}: add a contract with this hook")
    return problems


def check_contracts(shell: Path, contracts=CONTRACTS, plain=PLAIN_IMPORTS) -> tuple[list[str], list[str]]:
    """(errors, warnings) of the contracts against the Shell in ``shell``."""
    errors, warnings = [], []
    for module in plain:
        if not (shell / PREFIX / module).is_file():
            errors.append(f"{module}: gone, the extension imports it")
    for c in contracts:
        path = shell / PREFIX / c.file
        if not path.is_file():
            broken = [f"{c.file} is gone"]
        else:
            text = path.read_text(encoding="utf-8")
            broken = [f"no longer has /{p}/" for p in c.require if not re.search(p, text)]
            broken += [f"now has /{p}/" for p in c.forbid if re.search(p, text)]
        if broken and not c.known:
            errors.append(f"{c.name} ({c.feature}): {c.file}: {'; '.join(broken)}")
        elif broken:
            warnings.append(f"{c.name} is still broken: {c.known}")
        elif c.known:
            warnings.append(f"{c.name} holds now: try it, then remove 'known'")
    return errors, warnings


def digests(shell: Path, contracts=CONTRACTS, plain=PLAIN_IMPORTS) -> dict[str, str]:
    """SHA-256 of every watched file."""
    root = shell / PREFIX
    names = {c.file for c in contracts} | set(plain)
    for folder in WATCHED_DIRS:
        names |= {p.relative_to(root).as_posix() for p in (root / folder).glob("*.js")}
    return {n: hashlib.sha256((root / n).read_bytes()).hexdigest()
            for n in sorted(names) if (root / n).is_file()}


def compare(old: dict[str, str], new: dict[str, str]) -> list[str]:
    changes = [f"changed: {n}" for n in sorted(old.keys() & new.keys()) if old[n] != new[n]]
    changes += [f"added: {n}" for n in sorted(new.keys() - old.keys())]
    changes += [f"removed: {n}" for n in sorted(old.keys() - new.keys())]
    return changes


def extract(library: Path, target: Path) -> None:
    """Write the Shell's JavaScript from its library into ``target``."""
    listing = subprocess.run(["gresource", "list", str(library)], check=True,
                             capture_output=True, text=True).stdout.split()
    names = [n for n in listing if n.startswith("/" + PREFIX) and n.endswith(".js") and ".." not in n]
    if not names:
        raise ValueError(f"{library} holds no GNOME Shell JavaScript")
    for name in names:
        path = target / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(subprocess.run(["gresource", "extract", str(library), name],
                                        check=True, capture_output=True).stdout)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--library", type=Path)
    source.add_argument("--shell", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline", action="store_true")
    mode.add_argument("--update", action="store_true")
    parser.add_argument("--version", default="unknown")
    parser.add_argument("--baseline-file", type=Path, default=BASELINE)
    args = parser.parse_args(argv)
    if (args.baseline or args.update) and not (args.library or args.shell):
        parser.error("--baseline and --update need --library or --shell")

    errors: list[str] = []
    warnings: list[str] = []
    try:
        errors = check_extension(EXTENSION)
        with tempfile.TemporaryDirectory() as temp:
            shell = args.shell
            if args.library:
                shell = Path(temp)
                extract(args.library, shell)
            if shell:
                if not (shell / PREFIX).is_dir():
                    raise ValueError(f"{shell} has no {PREFIX}")
                more, warnings = check_contracts(shell)
                errors += more
                if args.update:
                    data = {"gnome-shell": args.version, "files": digests(shell)}
                    args.baseline_file.write_text(json.dumps(data, indent=2) + "\n",
                                                  encoding="utf-8", newline="\n")
                elif args.baseline:
                    data = json.loads(args.baseline_file.read_text(encoding="utf-8"))
                    changes = compare(data["files"], digests(shell))
                    if changes:
                        errors.append(
                            f"GNOME Shell {args.version} differs from the reviewed "
                            f"{data['gnome-shell']}: {', '.join(changes)}. Read the change, try the "
                            "login and lock screens, then run with --update")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as e:
        print(f"check_gnome_shell: {e}", file=sys.stderr)
        return 2
    for line in warnings:
        print(f"warning: {line}")
    for line in errors:
        print(f"error: {line}")
    if not errors:
        print("check_gnome_shell: ok")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
