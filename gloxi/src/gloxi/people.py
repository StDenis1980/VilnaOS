# SPDX-License-Identifier: GPL-3.0-or-later
"""vilna-people-sync: a Gloxi for every person on this computer (ADR 0025).

Runs as root, on every boot and after every change of ``/etc/passwd``
(``vilna-people-sync.path``). For each person (uid 1000-59999 with a login
shell) it makes sure that:

1. the system user ``gloxi-<uid>`` exists (group ``gloxi``), so that the
   person's Gloxi runs apart from them and from everybody else;
2. ``/etc/sandro/system.toml`` lists the person and their Gloxi, so the
   system Sandro knows whom a connection speaks for; sandrod reads the file
   only when it starts, so it is restarted when the list changes;
3. the socket ``gloxi@<uid>.socket`` is enabled, so the window finds Gloxi.

A child's account (``gloxi.child``, ADR 0042) gets no socket unless an
administrator turned Gloxi on there, and its way to the internet is closed.

For a person who is gone it undoes all three, and drops their child mark.
Removing the account removes or sets aside what is kept about them under
/var/lib (the userdel hook vilna-userdel-home); whatever is left once no
account has that uid is set aside here (root, 0700), so a new person given
the same uid never gets it.

Nothing here needs a running systemd: inside an image build (a chroot) it
only enables units and starts nothing.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from gloxi import child

FIRST_UID = 1000
LAST_UID = 59999
GROUP = "gloxi"
NO_LOGIN = {"", "/usr/sbin/nologin", "/sbin/nologin", "/bin/false", "/usr/bin/false"}
# /var/lib/<service>/<uid>: what Vilna keeps about one person outside their home.
STATE = ("gloxi", "sandro", "vilna-mcp-calendar", "vilna-mcp-reminders")
GLOXI_USER = re.compile(r"^gloxi-(\d{1,10})$")
NAME = re.compile(r"^[a-z_][a-z0-9_.-]{0,31}\$?$", re.IGNORECASE)

HEADER = """\
# SPDX-License-Identifier: GPL-3.0-or-later
# /etc/sandro/system.toml: who the system Sandro answers.
#
# Written by vilna-people-sync (gloxi package) from /etc/passwd: one
# [[person]] per person on this computer, and the system user their Gloxi
# runs as. Changes made by hand are overwritten.
"""


@dataclass(frozen=True)
class Person:
    name: str
    uid: int


def parse_passwd(text: str) -> list[tuple[str, int, str]]:
    """(name, uid, shell) of each well-formed line; anything odd is skipped."""
    out = []
    for line in text.splitlines():
        if not line or line.startswith(("#", "+", "-")):
            continue
        fields = line.split(":")
        if len(fields) != 7:
            continue
        name, _pw, uid, _gid, _gecos, _home, shell = fields
        if not uid.isdigit() or len(uid) > 10:
            continue
        out.append((name, int(uid), shell.strip()))
    return out


def people(text: str) -> list[Person]:
    found = []
    for name, uid, shell in parse_passwd(text):
        if not FIRST_UID <= uid <= LAST_UID or shell in NO_LOGIN:
            continue
        if not NAME.match(name):
            continue  # a name system.toml could not hold safely
        found.append(Person(name, uid))
    return sorted(found, key=lambda p: p.uid)


def gloxi_users(text: str) -> set[int]:
    """The people (by uid) who already have a gloxi-<uid> user."""
    out = set()
    for name, _uid, _shell in parse_passwd(text):
        m = GLOXI_USER.match(name)
        if m:
            out.add(int(m.group(1)))
    return out


def system_toml(found: Sequence[Person]) -> str:
    lines = [HEADER]
    for p in found:
        lines.append(f'\n[[person]]\nuser = "{p.name}"\ngloxi = "gloxi-{p.uid}"\n')
    return "".join(lines)


def write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".system.toml.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


Runner = Callable[[list[str]], int]


def run(cmd: list[str]) -> int:
    return subprocess.run(cmd, check=False).returncode


class Sync:
    def __init__(
        self,
        *,
        passwd: Path = Path("/etc/passwd"),
        config: Path = Path("/etc/sandro/system.toml"),
        runner: Runner = run,
        systemd_running: Callable[[], bool] = lambda: Path("/run/systemd/system").is_dir(),
        state_root: Path = Path("/var/lib"),
        chown: Callable[[Path, int, int], None] = os.chown,
        marks: Path | None = None,
    ) -> None:
        self.passwd = passwd
        self.config = config
        self.run = runner
        self.systemd_running = systemd_running
        self.state_root = state_root
        self.chown = chown
        self.marks = marks or child.MARKS
        self.failed: list[str] = []

    def _do(self, *cmd: str) -> bool:
        code = self.run(list(cmd))
        if code != 0:
            self.failed.append(" ".join(cmd))
        return code == 0

    def _set_aside(self, uid: int) -> bool:
        """Close what is left of a removed person to everybody but root."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        done = True
        for service in STATE:
            folder = self.state_root / service / str(uid)
            if folder.is_symlink() or not folder.is_dir():
                continue
            kept = folder.with_name(f"{uid}.removed-{stamp}")
            try:
                if kept.exists():
                    raise FileExistsError(kept)
                self.chown(folder, 0, 0)
                folder.chmod(0o700)
                folder.rename(kept)
            except OSError:
                self.failed.append(f"set aside {folder}")
                done = False
        return done

    def _turn_off(self, uid: int, live: bool) -> None:
        self._do("systemctl", "disable", f"gloxi@{uid}.socket")
        if live:
            self._do("systemctl", "stop", f"gloxi@{uid}.socket", f"gloxi@{uid}.service")

    def apply(self) -> int:
        text = self.passwd.read_text(encoding="utf-8", errors="replace")
        found = people(text)
        have = gloxi_users(text)
        live = self.systemd_running()
        wanted = {p.uid for p in found}
        # A disabled account (nologin) keeps its data; a removed one does not.
        accounts = {uid for _name, uid, _shell in parse_passwd(text)}

        for p in found:
            if p.uid not in have:
                self._do(
                    "useradd",
                    "--system",
                    "--gid",
                    GROUP,
                    "--home-dir",
                    f"/var/lib/gloxi/{p.uid}",
                    "--no-create-home",
                    "--shell",
                    "/usr/sbin/nologin",
                    "--comment",
                    f"Gloxi for uid {p.uid}",
                    f"gloxi-{p.uid}",
                )
            mark = child.mark_of(p.uid, self.marks)
            if mark is not None:
                # No cloud for a child, whatever was allowed before the mark.
                self._do("systemctl", "revert", f"gloxi@{p.uid}.service")
            if mark is not None and not mark.gloxi:
                self._turn_off(p.uid, live)
                continue
            self._do("systemctl", "enable", f"gloxi@{p.uid}.socket")
            if live:
                self._do("systemctl", "start", f"gloxi@{p.uid}.socket")

        for uid in sorted(have - wanted):
            self._turn_off(uid, live)
            # The internet opened for the cloud (gloxi.network) goes with them.
            self._do("systemctl", "revert", f"gloxi@{uid}.service")
            # The gloxi-<uid> user stays until this works, so it is tried again.
            if uid not in accounts and not self._set_aside(uid):
                continue
            self._do("userdel", f"gloxi-{uid}")

        # A new person given the uid of a removed child is not marked.
        for uid in child.marked(self.marks):
            if uid not in accounts:
                child.remove_mark(uid, self.marks)

        new = system_toml(found)
        try:
            old = self.config.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            old = None
        if new != old:
            write_atomic(self.config, new)
            if live:
                # sandrod reads the list only when it starts; agents reconnect.
                self._do("systemctl", "try-restart", "sandrod.service")

        for cmd in self.failed:
            print(f"vilna-people-sync: failed: {cmd}", file=sys.stderr)
        return 1 if self.failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vilna-people-sync", description="A Gloxi for every person (ADR 0025)"
    )
    parser.add_argument("--passwd", type=Path, default=Path("/etc/passwd"))
    parser.add_argument("--config", type=Path, default=Path("/etc/sandro/system.toml"))
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        print("vilna-people-sync: must run as root", file=sys.stderr)
        return 1
    return Sync(passwd=args.passwd, config=args.config).apply()


if __name__ == "__main__":
    raise SystemExit(main())
