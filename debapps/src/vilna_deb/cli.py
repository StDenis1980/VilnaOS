# SPDX-License-Identifier: GPL-3.0-or-later
"""``vilna-deb``: programs from .deb files on Vilna (docs/adr/0034-deb-apps.md).

vilna-deb open FILE.deb      the window (what a double click runs)
vilna-deb inspect FILE.deb   what the package is, without installing
vilna-deb install FILE.deb   install in the terminal (asks first)
vilna-deb list               programs installed from .deb files
vilna-deb remove NAME        remove one (asks first; --gui: in a window)
vilna-deb update             update them all (the weekly timer runs this)
vilna-deb reset              remove them all and the Debian container
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from vilna_deb import facts
from vilna_deb.i18n import _
from vilna_deb.service import DebApps, OpError, Step

YES = {"y", "yes", "т", "так", "s", "sí", "si", "t", "tak", "j", "ja", "o", "oui", "a", "ano"}


def _say_step(step: Step | None, line: str | None, verbose: bool) -> None:
    if step is not None:
        print(facts.tr(*step), flush=True)
    elif line is not None and verbose:
        print("  " + line, flush=True)


def _ask(question: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin.isatty():
        print(_("Not installed: add --yes to install without a question."), file=sys.stderr)
        return False
    try:
        answer = input(question + " [y/N] ").strip().lower()
    except EOFError:
        return False
    return answer in YES


def _error(e: OpError) -> int:
    print(facts.tr(e.msgid, e.args_), file=sys.stderr)
    if e.log:
        print("\n".join(e.log.splitlines()[-20:]), file=sys.stderr)
    return 1


def _has_display() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))


def cmd_inspect(apps: DebApps, args) -> int:
    p = apps.prepare(args.file)
    apps.discard(p)
    if args.json:
        pkg = p.package
        print(
            json.dumps(
                {
                    "package": pkg.name,
                    "version": pkg.version,
                    "architecture": pkg.architecture,
                    "summary": pkg.summary,
                    "maintainer": pkg.maintainer,
                    "homepage": pkg.homepage,
                    "sha256": p.sha256,
                    "size": p.size,
                    "scripts": list(pkg.scripts),
                    "findings": [{"kind": f.kind, "message": f.msgid} for f in p.findings],
                    "store": p.suggestion.app_id if p.suggestion else None,
                    "first_time": p.first_time,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    _print_facts(p)
    return 0


def _print_facts(p) -> None:
    print(p.package.summary or p.package.title)
    for label, value in facts.about(p):
        print(f"  {label}: {value}")
    for kind, text in facts.warnings(p):
        mark = {"block": "✗", "warn": "!", "note": "·"}.get(kind, "·")
        print(f"{mark} {text}")
    store = facts.store_text(p)
    if store:
        print(f"→ {store}")
        if p.suggestion and not p.suggestion.installed:
            print(f"  {p.suggestion.uri}")


def cmd_install(apps: DebApps, args) -> int:
    p = apps.prepare(args.file)
    _print_facts(p)
    if any(kind == "block" for kind, _t in facts.warnings(p)):
        apps.discard(p)
        return 1
    question = facts.tr("Install {name}?", {"name": p.package.title})
    if not _ask(question, args.yes):
        apps.discard(p)
        return 1
    result = apps.install(p, lambda s, line: _say_step(s, line, args.verbose))
    for line in facts.done_lines(result):
        print(line)
    return 0


def cmd_list(apps: DebApps, args) -> int:
    records = apps.installed()
    if args.json:
        print(json.dumps(records, ensure_ascii=False, indent=2))
        return 0
    if not records:
        print(_("No programs from .deb files."))
    for name, r in sorted(records.items()):
        print(f"{r.get('title', name)}\t{r.get('version', '')}\t{name}")
    return 0


def cmd_remove(apps: DebApps, args) -> int:
    if args.gui and _has_display():
        from vilna_deb import window

        return window.remove(args.name)
    records = apps.installed()
    if args.name not in records:
        print(_("This program was not installed from a .deb file."), file=sys.stderr)
        return 1
    title = records[args.name].get("title", args.name)
    if not _ask(facts.tr("Remove {name}?", {"name": title}), args.yes):
        return 1
    apps.remove(args.name, lambda s, line: _say_step(s, line, args.verbose))
    return 0


def cmd_update(apps: DebApps, args) -> int:
    changed = apps.update(lambda s, line: _say_step(s, line, args.verbose))
    for name in changed:
        print(name)
    return 0


def cmd_reset(apps: DebApps, args) -> int:
    question = _("Remove every program from .deb files and the Debian container?")
    if not _ask(question, args.yes):
        return 1
    apps.reset(lambda s, line: _say_step(s, line, args.verbose))
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vilna-deb", description=_("Programs from .deb files"))
    p.add_argument("-v", "--verbose", action="store_true", help=_("show the output of apt"))
    sub = p.add_subparsers(dest="command", required=True)
    o = sub.add_parser("open")
    o.add_argument("file")
    i = sub.add_parser("inspect")
    i.add_argument("file")
    i.add_argument("--json", action="store_true")
    n = sub.add_parser("install")
    n.add_argument("file")
    n.add_argument("--yes", action="store_true")
    ls = sub.add_parser("list")
    ls.add_argument("--json", action="store_true")
    r = sub.add_parser("remove")
    r.add_argument("name")
    r.add_argument("--yes", action="store_true")
    r.add_argument("--gui", action="store_true")
    sub.add_parser("update")
    z = sub.add_parser("reset")
    z.add_argument("--yes", action="store_true")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "open":
        if _has_display():
            from vilna_deb import window

            return window.install(args.file)
        args.command, args.yes = "install", False
    apps = DebApps()
    commands = {
        "inspect": cmd_inspect,
        "install": cmd_install,
        "list": cmd_list,
        "remove": cmd_remove,
        "update": cmd_update,
        "reset": cmd_reset,
    }
    try:
        return commands[args.command](apps, args)
    except OpError as e:
        return _error(e)
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
