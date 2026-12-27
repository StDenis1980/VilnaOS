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
from .messages import message
from .scan import _printable, check_volume, scan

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


def _check(path: Path, as_json: bool) -> int:
    try:
        if not path.is_dir() and not path.is_symlink():
            print(_("Not a folder: {path}").format(path=_safe(str(path))), file=sys.stderr)
            return 2
        users = path / "Users"
        reports = check_volume(path) if users.is_dir() and not users.is_symlink() else [scan(path)]
    except OSError:
        print(_("Not a folder: {path}").format(path=_safe(str(path))), file=sys.stderr)
        return 2
    if as_json:
        text = json.dumps([r.as_dict() for r in reports], ensure_ascii=False, indent=2)
        print(_safe_json(text))
        return 0
    if not reports:
        print(_("No cloud folders found."))
        return 0
    for report in reports:
        msg = message(report)
        if msg is None:
            print(
                _("{folder}: all {count} files are on the disk").format(
                    folder=_safe(str(report.folder)), count=report.local
                )
            )
            continue
        print(f"{_safe(str(report.folder))}\n  {_safe(msg.title)}\n  {msg.body}")
        for example in report.examples:
            print(f"    {_safe(example)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="vilna-windisk", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="cloud folders of a Windows disk or one folder")
    check.add_argument("path", type=Path)
    check.add_argument("--json", action="store_true")
    sub.add_parser("watch", help="the user service")
    args = parser.parse_args(argv)
    if args.command == "check":
        return _check(args.path, args.json)
    from .watch import run

    return run()


if __name__ == "__main__":
    sys.exit(main())
