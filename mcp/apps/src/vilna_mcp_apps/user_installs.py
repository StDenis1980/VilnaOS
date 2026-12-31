# SPDX-License-Identifier: Apache-2.0
"""Flatpak apps installed for the person only (the user installation).

The "programs" tool installs into the system installation and, through
libflatpak, lists only that one. An app the person installed for themselves
(``flatpak install --user``, kept in ``~/.local/share/flatpak``) is installed all
the same: search and the list of installed apps must show it, and install
must not offer it again (issue #943).

Two ways to learn those apps, both read-only and both tolerant of odd data:

- the user installation folder: ``app/<app id>/current`` exists for every app
  that is deployed there, the same check the launcher makes;
- the text of ``flatpak list``, with or without the ``installation`` column
  (``--columns=application,installation``), and refs such as
  ``app/org.example.App/x86_64/stable``.

Nothing here runs ``flatpak``, follows a symbolic link out of the folder it
reads, or raises on broken input: an unreadable folder means "no user apps
found", never a failed search.
"""

from __future__ import annotations

import os
import pwd
import re
import socket
import stat
import time
from dataclasses import dataclass
from pathlib import Path

from vilna_mcp_apps.appstream import is_app_id

# The unit of the tool for the person with this uid (sandro/systemd).
_UNIT = re.compile(r"(?:^|/)vilna-mcp-apps@([0-9]{1,10})\.service(?:/|$)")
# Tests and callers outside the unit may name the folder directly.
USER_DIR_ENV = "VILNA_APPS_USER_FLATPAK"
SERVICE_HOME = "/var/cache/vilna-mcp-apps"
# The socket of the person's own unit (vilna-mcp-apps-mine@): the tool itself
# sees no home folders, so it asks each time it needs the list.
USER_SOCKET_ENV = "VILNA_APPS_USER_SOCKET"
MAX_USER_LIST_BYTES = 256 * 1024
ANSWER_SECONDS = 5.0
IDLE_SECONDS = 60.0

MAX_DIR_ENTRIES = 10_000
MAX_LIST_BYTES = 8 * 1024 * 1024
MAX_LINE_CHARS = 4096
MAX_LIST_LINES = 100_000

USER = "user"
SYSTEM = "system"

# Ids Flatpak uses for runtimes and extensions, not for apps.
_RUNTIME_SUFFIXES = (".Platform", ".Sdk", ".Locale", ".Debug", ".Sources", ".Docs")


@dataclass(frozen=True)
class ListedRef:
    """One app of ``flatpak list``: its id and where it is installed."""

    app_id: str
    installation: str  # "user", "system", a named installation, or "" when not shown
    installations: tuple[str, ...] = ()  # every installation this app was listed in


# ------------------------------------------------------------ the folder


def _is_real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def user_app_ids(user_dir: Path | str | None) -> set[str]:
    """App ids deployed in the user installation at ``user_dir``.

    A missing folder, a folder that cannot be read, or a folder that is a
    symbolic link gives an empty set. Only real folders named like an app id
    and holding ``current`` count; runtimes live in ``runtime/`` and are never
    looked at.
    """
    if user_dir is None:
        return set()
    root = Path(user_dir)
    apps = root / "app"
    if not _is_real_dir(root) or not _is_real_dir(apps):
        return set()
    found: set[str] = set()
    try:
        with os.scandir(apps) as entries:
            for n, entry in enumerate(entries):
                if n >= MAX_DIR_ENTRIES:
                    break
                name = entry.name
                if not is_app_id(name) or is_runtime_id(name):
                    continue
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    if os.path.exists(os.path.join(entry.path, "current")):
                        found.add(name)
                except OSError:
                    continue
    except OSError:
        return set()
    return found


def serve_user_list(
    server: socket.socket, user_dir: Path | str | None, idle: float = IDLE_SECONDS
) -> None:
    """Answer each connection with the ids of the apps in ``user_dir``, one a line.

    Runs as the person. The folder is read at each connection, so an app just
    installed is in the next answer. Returns after ``idle`` seconds without one;
    systemd starts the unit again for the next connection.
    """
    server.settimeout(idle)
    while True:
        try:
            conn, _ = server.accept()
        except TimeoutError:
            return
        with conn:
            conn.settimeout(ANSWER_SECONDS)
            ids = sorted(user_app_ids(user_dir))
            try:
                conn.sendall("".join(f"{i}\n" for i in ids).encode())
            except OSError:
                continue  # the tool stopped waiting


def ask_user_list(path: Path | str) -> set[str]:
    """App ids from ``serve_user_list``; empty when nothing answers.

    The answer comes from the person's process, so it is read as untrusted: no
    more than ``MAX_USER_LIST_BYTES``, app ids only, and not waited for long.
    """
    data = b""
    deadline = time.monotonic() + ANSWER_SECONDS
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(ANSWER_SECONDS)
            conn.connect(os.fspath(path))
            while len(data) < MAX_USER_LIST_BYTES and time.monotonic() < deadline:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
    except OSError:
        return set()
    lines = data[:MAX_USER_LIST_BYTES].decode("utf-8", "replace").split("\n")
    return {line for line in lines if is_app_id(line) and not is_runtime_id(line)}


def person_app_ids(environ: dict[str, str] | None = None) -> set[str]:
    """The person's own apps: asked over the socket when one is named, else the folder."""
    env = os.environ if environ is None else environ
    named = env.get(USER_SOCKET_ENV)
    if named:
        return ask_user_list(named)
    return user_app_ids(person_user_dir(environ=env))


def person_uid_from_cgroup(text: str) -> int | None:
    """The uid in ``vilna-mcp-apps@<uid>.service``, or None."""
    for line in text.replace("\\x2d", "-").splitlines():
        m = _UNIT.search(line.strip())
        if m:
            uid = int(m.group(1))
            return uid if 0 < uid < 2**32 - 1 else None
    return None


def person_user_dir(
    *,
    environ: dict[str, str] | None = None,
    cgroup_text: str | None = None,
) -> Path | None:
    """The person's user installation folder, if this process can tell whose it is.

    In the unit the process runs as ``vilna-apps`` with its own HOME, so the
    person is read from the unit name in the cgroup. Outside the unit, a HOME
    that is not the service's own is taken as the person's.
    """
    env = os.environ if environ is None else environ
    named = env.get(USER_DIR_ENV)
    if named:
        return Path(named)
    if cgroup_text is None:
        try:
            cgroup_text = Path("/proc/self/cgroup").read_text(encoding="utf-8", errors="replace")
        except OSError:
            cgroup_text = ""
    uid = person_uid_from_cgroup(cgroup_text)
    if uid is not None:
        try:
            home = pwd.getpwuid(uid).pw_dir
        except KeyError:
            return None
        return Path(home) / ".local/share/flatpak" if home else None
    home = env.get("HOME", "")
    if not home or home == SERVICE_HOME:
        return None
    data = env.get("XDG_DATA_HOME") or os.path.join(home, ".local/share")
    return Path(data) / "flatpak"


# ------------------------------------------------------------ flatpak list

_REF = re.compile(r"^(app|runtime)/([^/\s]+)/([^/\s]+)/([^/\s]+)$")


def is_runtime_id(name: str) -> bool:
    """Ids Flatpak uses for runtimes and extensions, not for apps."""
    parts = name.split(".")
    return name.endswith(_RUNTIME_SUFFIXES) or "Platform" in parts or "Sdk" in parts


def _decode(data: str | bytes) -> str:
    if isinstance(data, bytes):
        return data[:MAX_LIST_BYTES].decode("utf-8", "replace")
    if len(data) > MAX_LIST_BYTES:
        return data[:MAX_LIST_BYTES]
    return data


def parse_flatpak_list(data: str | bytes, default_installation: str = "") -> list[ListedRef]:
    """Apps in the output of ``flatpak list``, one entry per app id, in order.

    Works with ``--columns=application,installation``, with the default columns,
    with refs (``app/<id>/<arch>/<branch>``), and with old output that has no
    installation column: then ``default_installation`` is used, which the caller
    knows when it ran ``flatpak list --user`` or ``--system``. Runtime refs,
    runtime ids and lines without an app id are skipped. An app listed in both
    installations is one entry; ``installations`` names both.
    """
    text = _decode(data)
    seen: dict[str, list[str]] = {}
    for n, raw in enumerate(text.splitlines()):
        if n >= MAX_LIST_LINES:
            break
        line = raw.rstrip("\r")
        if not line.strip() or len(line) > MAX_LINE_CHARS:
            continue
        fields = [f.strip() for f in line.split("\t")]
        if len(fields) == 1:
            # Not a table: maybe space-padded columns.
            fields = [f for f in re.split(r" {2,}", line.strip()) if f] or fields
        app_id: str | None = None
        runtime = False
        for f in fields:
            m = _REF.match(f)
            if m:
                if m.group(1) == "runtime":
                    runtime = True
                    break
                if is_app_id(m.group(2)):
                    app_id = m.group(2)
                    break
        if runtime:
            continue
        if app_id is None:
            ids = [f for f in fields if is_app_id(f)]
            if not ids:
                continue
            app_id = ids[0]
        if is_runtime_id(app_id):
            continue
        installation = default_installation
        for f in reversed(fields):
            if f in (USER, SYSTEM) and f != app_id:
                installation = f
                break
        places = seen.setdefault(app_id, [])
        if installation and installation not in places:
            places.append(installation)
    return [
        ListedRef(a, USER if USER in places else (places[0] if places else ""), tuple(places))
        for a, places in seen.items()
    ]


def installations_of(refs: list[ListedRef]) -> dict[str, set[str]]:
    """App id -> the installations it was listed in."""
    out: dict[str, set[str]] = {}
    for r in refs:
        out.setdefault(r.app_id, set()).update(r.installations)
    return out
