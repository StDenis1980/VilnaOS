# SPDX-License-Identifier: GPL-3.0-or-later
"""Child accounts: Gloxi is off until an administrator turns it on (ADR 0042, section 2).

An adult marks the account of a child under 13 with ``vilna-child-account``.
The mark is one small root-owned file per uid in ``/etc/vilna/child-accounts``,
which the child can read and cannot change. Gloxi never guesses anybody's age:
an account without a mark is an adult's.

With the mark, ``vilna-people-sync`` does not start the person's Gloxi. With
``gloxi=on`` it does, as a helper for the computer and studying: no cloud
model, no programs of other makers, no role of a friend.
"""

from __future__ import annotations

import argparse
import dataclasses
import grp
import os
import pwd
import sys
import tempfile
from gettext import gettext as _
from pathlib import Path
from typing import Any

MARKS = Path("/etc/vilna/child-accounts")
FIRST_UID = 1000
LAST_UID = 59999
ADMIN_GROUPS = ("wheel", "sudo")
ON = "gloxi=on"
OFF = "gloxi=off"
MAX_MARK_BYTES = 256

# Added to the system prompt of a child's Gloxi.
PROMPT = (
    "This is a child's account. Help with the computer and with studying, in simple words. "
    "Do not act as a friend or companion and do not play a character: you are a program. "
    "If the child is upset, in danger or asked to keep a secret from adults, "
    "tell them to talk to an adult they trust."
)


@dataclasses.dataclass(frozen=True)
class Mark:
    gloxi: bool  # an administrator turned Gloxi on for this child


def mark_of(uid: int, marks: Path | None = None) -> Mark | None:
    """The child mark of ``uid``, or None for an account that has none.

    A mark that cannot be read, or says anything but ``gloxi=on``, keeps
    Gloxi off.
    """
    path = (marks or MARKS) / str(uid)
    try:
        with path.open("rb") as f:
            text = f.read(MAX_MARK_BYTES)
    except FileNotFoundError:
        return None
    except OSError:
        return Mark(gloxi=False)
    return Mark(gloxi=text.strip() == ON.encode())


def blocked(uid: int, marks: Path | None = None) -> bool:
    """A child account for which Gloxi is not turned on."""
    mark = mark_of(uid, marks)
    return mark is not None and not mark.gloxi


def blocked_message() -> str:
    return _(
        "Gloxi is turned off in this account, because it is a child's account. "
        "An adult with administrator rights can turn it on."
    )


def restrict(settings: Any) -> Any:
    """``settings`` for a child's Gloxi: the cloud off and the child prompt."""
    return dataclasses.replace(
        settings,
        cloud=None,
        router=dataclasses.replace(settings.router, mode="local", cloud_allowed=False),
        system_prompt=f"{settings.system_prompt}\n\n{PROMPT}",
    )


def marked(marks: Path | None = None) -> list[int]:
    try:
        names = os.listdir(marks or MARKS)
    except FileNotFoundError:
        return []
    return sorted(int(n) for n in names if n.isascii() and n.isdigit() and len(n) <= 10)


def write_mark(uid: int, gloxi: bool, marks: Path | None = None) -> None:
    folder = marks or MARKS
    # Every level made here must be readable by everybody: under root's umask
    # 077 a closed /etc/vilna would turn Gloxi off in all accounts.
    made = [p for p in (folder, *folder.parents) if not p.exists()]
    folder.mkdir(parents=True, exist_ok=True)
    for path in (folder, *made):
        os.chmod(path, 0o755)
    fd, tmp = tempfile.mkstemp(prefix=".mark.", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(f"{ON if gloxi else OFF}\n")
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, folder / str(uid))
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def remove_mark(uid: int, marks: Path | None = None) -> None:
    ((marks or MARKS) / str(uid)).unlink(missing_ok=True)


def is_admin(name: str, gid: int) -> bool:
    groups = set()
    for gid_ in os.getgrouplist(name, gid):
        try:
            groups.add(grp.getgrgid(gid_).gr_name)
        except KeyError:
            continue
    return bool(groups.intersection(ADMIN_GROUPS))


def _person(name: str) -> pwd.struct_passwd:
    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        raise SystemExit(f"vilna-child-account: no such account: {name}") from None
    if not FIRST_UID <= entry.pw_uid <= LAST_UID:
        raise SystemExit(f"vilna-child-account: {name} is not a person's account")
    return entry


def _apply(uid: int) -> int:
    """Start or stop the person's Gloxi at once, as the mark now says."""
    from gloxi.people import Sync, run

    sync = Sync()
    code = sync.apply()
    # A Gloxi that was already running keeps what it read when it started.
    if sync.systemd_running():
        code |= run(["systemctl", "try-restart", f"gloxi@{uid}.service"])
    return 1 if code else 0


def main(argv: list[str] | None = None, *, apply=_apply, admin=is_admin) -> int:
    parser = argparse.ArgumentParser(
        prog="vilna-child-account",
        description="Mark the account of a child under 13: Gloxi is off there (ADR 0042)",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list", help="the marked accounts")
    for command, text in (
        ("add", "mark an account as a child's; Gloxi is turned off there"),
        ("remove", "remove the mark: an adult's account again"),
    ):
        sub.add_parser(command, help=text).add_argument("name")
    gloxi = sub.add_parser("gloxi", help="turn Gloxi on or off in a child's account")
    gloxi.add_argument("name")
    gloxi.add_argument("state", choices=("on", "off"))
    args = parser.parse_args(argv)

    if args.command == "list":
        for uid in marked():
            try:
                name = pwd.getpwuid(uid).pw_name
            except KeyError:
                name = str(uid)
            mark = mark_of(uid)
            print(f"{name}: Gloxi {'on' if mark and mark.gloxi else 'off'}")
        return 0

    if os.geteuid() != 0:
        print("vilna-child-account: must run as root (use sudo)", file=sys.stderr)
        return 1
    person = _person(args.name)
    uid = person.pw_uid
    if args.command == "remove":
        remove_mark(uid)
    elif args.command == "add":
        if admin(person.pw_name, person.pw_gid):
            print(
                f"vilna-child-account: {person.pw_name} has administrator rights and could "
                "remove the mark. Take those rights away first.",
                file=sys.stderr,
            )
            return 1
        if mark_of(uid) is None:
            write_mark(uid, False)
    else:
        if mark_of(uid) is None:
            print(
                f"vilna-child-account: {person.pw_name} is not marked as a child. "
                f"First: vilna-child-account add {person.pw_name}",
                file=sys.stderr,
            )
            return 1
        write_mark(uid, args.state == "on")
    return apply(uid)


if __name__ == "__main__":
    raise SystemExit(main())
