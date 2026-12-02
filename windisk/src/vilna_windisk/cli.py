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


def _check(path: Path, as_json: bool) -> int:
    if not path.is_dir() and not path.is_symlink():
        print(_("Not a folder: {path}").format(path=path), file=sys.stderr)
        return 2
    reports = check_volume(path) if (path / "Users").is_dir() else [scan(path)]
    if as_json:
        print(json.dumps([r.as_dict() for r in reports], ensure_ascii=False, indent=2))
        return 0
    if not reports:
        print(_("No cloud folders found."))
        return 0
    for report in reports:
        msg = message(report)
        if msg is None:
            print(
                _("{folder}: all {count} files are on the disk").format(
                    folder=report.folder, count=report.local
                )
            )
            continue
        print(f"{_printable(str(report.folder))}\n  {msg.title}\n  {msg.body}")
        for example in report.examples:
            print(f"    {_printable(example)}")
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
