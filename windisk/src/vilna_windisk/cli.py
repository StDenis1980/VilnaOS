# SPDX-License-Identifier: GPL-3.0-or-later
"""vilna-windisk: cloud folders on a Windows disk (docs/adr/0035-windows-disk.md).

vilna-windisk check /run/media/<user>/<disk>   which cloud folders, which files only in the cloud
vilna-windisk check --json …                   the same for Gloxi and scripts
vilna-windisk watch                            the user service: tell the person on mount
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .i18n import _
from .messages import disk_message, message
from .scan import (
    ALL_ENTRIES,
    ALL_SECONDS,
    Notes,
    _printable,
    check_volume,
    disk_notes,
    scan,
)

_UNSAFE = (
    set(range(0x20))
    | set(range(0x7F, 0xA0))
    | {0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}
)


def _safe(text: str) -> str:
    """Names from the disk shown in the terminal: control and BiDi characters as <U+XXXX>."""
    return "".join(f"<U+{ord(ch):04X}>" if ord(ch) in _UNSAFE else ch for ch in _printable(text))


def _safe_json(text: str) -> str:
    """JSON text with BiDi and C1 characters escaped, so a terminal shows it as written."""
    return "".join(
        f"\\u{ord(ch):04x}" if ord(ch) in _UNSAFE and ord(ch) >= 0x7F else ch for ch in text
    )


def _check(path: Path, as_json: bool, everything: bool = False) -> int:
    limits = (
        {"max_entries": ALL_ENTRIES, "max_seconds": ALL_SECONDS, "max_examples": ALL_ENTRIES}
        if everything
        else {}
    )
    try:
        if not path.is_dir() and not path.is_symlink():
            print(_("Not a folder: {path}").format(path=_safe(str(path))), file=sys.stderr)
            return 2
        users = path / "Users"
        notes = Notes()
        if users.is_dir() and not users.is_symlink():
            reports = check_volume(path, **limits)
            notes = disk_notes(path, **{k: v for k, v in limits.items() if k != "max_examples"})
        else:
            reports = [scan(path, **limits)]
    except OSError:
        print(_("Not a folder: {path}").format(path=_safe(str(path))), file=sys.stderr)
        return 2
    if as_json:
        items = [r.as_dict() for r in reports] + ([notes.as_dict()] if notes else [])
        text = json.dumps(items, ensure_ascii=False, indent=2)
        print(_safe_json(text))
        return 0
    if not reports:
        print(_("No cloud folders found."))
        return 0
    for report in reports:
        msg = message(report)
        if msg is None:
            done = (
                _("{folder}: all {count} files are on the disk")
                if report.complete
                else _(
                    "{folder}: not fully checked. Files found on the disk: {count}; "
                    "others may be only in the cloud."
                )
            )
            print(done.format(folder=_safe(str(report.folder)), count=report.local))
            continue
        print(f"{_safe(str(report.folder))}\n  {_safe(msg.title)}\n  {msg.body}")
        for example in report.examples:
            print(f"    {_safe(example)}")
    before_copying = disk_message(notes)
    if before_copying is not None:
        body = "\n  ".join(_safe(line) for line in before_copying.body.split("\n"))
        print(f"{before_copying.title}\n  {body}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vilna-windisk", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="cloud folders of a Windows disk or one folder")
    check.add_argument("path", type=Path)
    check.add_argument("--json", action="store_true")
    check.add_argument(
        "--all", action="store_true", help="list every file that cannot be copied, without limits"
    )
    sub.add_parser("watch", help="the user service")
    args = parser.parse_args(argv)
    if args.command == "check":
        return _check(args.path, args.json, args.all)
    from .watch import run

    return run()


if __name__ == "__main__":
    sys.exit(main())
