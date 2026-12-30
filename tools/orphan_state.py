#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Find folders under /var/lib that belonged to removed accounts (D325, #898, #885).

Vilna keeps data about each person outside their home, filed by uid:
/var/lib/gloxi/<uid>/ (conversation, memory, cloud key and consent),
/var/lib/sandro/<uid>/ (permissions, journal, agent registry),
/var/lib/vilna-mcp-calendar/<uid>/ and /var/lib/vilna-mcp-reminders/<uid>/.
useradd gives a uid out again, so a folder left behind would go to the next
person with that uid (#898). The userdel hook vilna-userdel-home and
vilna-people-sync remove these folders, or, when the files are kept, set them
aside as <uid>.removed-<YYYYmmdd-HHMMSS> (root, 0700) for the administrator
(#885). This tool looks for what they left.

The list of state folders is STATE_SERVICES below. It is the STATE tuple of
gloxi/src/gloxi/people.py and the list in sandro/systemd/vilna-userdel-home.
Only these folders are scanned; other folders under /var/lib are not looked at.
/run/sandro-tools/<uid>/ holds sockets only and is gone after a reboot, so it
is not scanned.

A folder <uid> is an orphan when no account in the passwd file has that uid.
A folder <uid>.removed-<stamp> is reported as "kept": it was set aside on
purpose for the administrator. System uids (below 1000) and the nobody uid
(65534) are skipped and the reason is given. A uid that a new account has
again is not an orphan: the folder may be that account's own.

By default nothing is changed (dry run). Removing needs --delete and --yes
together, and removes only orphan folders <uid>. Kept folders are never
removed by this tool.

Symbolic links are never followed: every path component from the scan root
down is opened with O_NOFOLLOW and directory file descriptors, a state folder
or a uid folder that is a link is refused, and a folder on another file system
(a mount point) is not entered or removed. Removal uses shutil.rmtree with a
directory fd, which does not follow links.

Input is untrusted: the passwd file must be a regular file within size and
line limits, and every line that is not a comment must be well formed (a
damaged line could hide an account and make its folder look orphaned). The
number of entries in each state folder is limited.

Switched off by default: it runs only with VILNA_ORPHAN_STATE=1 or --enable.
Exit codes: 0 nothing found; 1 orphans or kept folders found (or removed);
2 switched off, wrong call, or the input cannot be read or trusted.
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import re
import shutil
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

sys.dont_write_bytecode = True

ENABLE_ENV = "VILNA_ORPHAN_STATE"
VERSION = 1

# /var/lib/<service>/<uid>: from gloxi/src/gloxi/people.py (STATE) and
# sandro/systemd/vilna-userdel-home (state_files).
STATE_SERVICES = ("gloxi", "sandro", "vilna-mcp-calendar", "vilna-mcp-reminders")
STATE_PARENT = ("var", "lib")

FIRST_UID = 1000  # people.py: FIRST_UID
NOBODY_UIDS = frozenset({65534})  # "nobody" / "nfsnobody"

MAX_PASSWD_BYTES = 4 * 1024 * 1024
MAX_PASSWD_LINES = 100_000
MAX_LINE_CHARS = 4096
MAX_ENTRIES = 100_000  # entries in one state folder
MAX_TREE_ENTRIES = 1_000_000  # entries inside one uid folder, for the dry-run count
MAX_DEPTH = 64
MAX_UID_DIGITS = 10

LANGUAGES = ("uk", "en", "es")

UID_DIR = re.compile(r"^(0|[1-9][0-9]{0,9})$")
KEPT_DIR = re.compile(r"^(0|[1-9][0-9]{0,9})\.removed-[0-9]{8}-[0-9]{6}$")

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class InputError(Exception):
    """The input cannot be read or trusted: exit 2."""

    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def shown(text: object, limit: int = 200) -> str:
    """Text safe to print: no control or invisible characters, bounded length."""
    raw = str(text).encode("utf-8", "backslashreplace").decode("utf-8")
    out = []
    for ch in raw:
        if ch.isprintable() and ch not in "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069":
            out.append(ch)
        else:
            out.append(ch.encode("unicode_escape", "backslashreplace").decode("ascii"))
    s = "".join(out)
    return s if len(s) <= limit else s[: limit - 3] + "..."


# ---------------------------------------------------------------- messages

TEXT: dict[str, dict[str, str]] = {
    "en": {
        "off": "orphan_state: switched off; set {env}=1 or pass --enable",
        "orphan": "orphan: {path}: uid {uid} is not in {passwd} ({entries} entries)",
        "kept": "kept: {path}: set aside for the administrator, not removed by this tool",
        "skip_system": "skipped: {path}: uid {uid} is a system uid (below {first})",
        "skip_nobody": "skipped: {path}: uid {uid} is the nobody uid",
        "refused_link": "refused: {path}: it is a symbolic link; links are not followed",
        "refused_type": "refused: {path}: it is not a folder",
        "refused_mount": "refused: {path}: it is on another file system (a mount point)",
        "refused_root_link": "{path}: a folder on the way is a symbolic link or not a folder",
        "would_remove": "dry run: {path} would be removed; pass --delete --yes to remove it",
        "removed": "removed: {path}",
        "remove_failed": "not removed: {path}: {error}",
        "none": "no folders of removed accounts found",
        "summary": "{orphans} orphan folder(s), {kept} kept folder(s), {removed} removed",
        "dry": "dry run: nothing was changed",
    },
    "uk": {
        "off": "orphan_state: вимкнено; задайте {env}=1 або --enable",
        "orphan": "сирота: {path}: uid {uid} немає в {passwd} ({entries} записів)",
        "kept": "відкладено: {path}: залишено для адміністратора, цей інструмент його не видаляє",
        "skip_system": "пропущено: {path}: uid {uid} системний (менше {first})",
        "skip_nobody": "пропущено: {path}: uid {uid} належить nobody",
        "refused_link": "відмова: {path}: це символьне посилання; за посиланнями не йдемо",
        "refused_type": "відмова: {path}: це не тека",
        "refused_mount": "відмова: {path}: інша файлова система (точка монтування)",
        "refused_root_link": "{path}: тека на шляху є символьним посиланням або не є текою",
        "would_remove": "лише показ: {path} було б видалено; для видалення додайте --delete --yes",
        "removed": "видалено: {path}",
        "remove_failed": "не видалено: {path}: {error}",
        "none": "тек видалених облікових записів не знайдено",
        "summary": "тек-сиріт: {orphans}, відкладених: {kept}, видалено: {removed}",
        "dry": "лише показ: нічого не змінено",
    },
    "es": {
        "off": "orphan_state: desactivado; defina {env}=1 o use --enable",
        "orphan": "huérfana: {path}: el uid {uid} no está en {passwd} ({entries} entradas)",
        "kept": "apartada: {path}: guardada para el administrador, esta herramienta no la borra",
        "skip_system": "omitida: {path}: el uid {uid} es del sistema (menor que {first})",
        "skip_nobody": "omitida: {path}: el uid {uid} es el de nobody",
        "refused_link": "rechazada: {path}: es un enlace simbólico; no se siguen enlaces",
        "refused_type": "rechazada: {path}: no es una carpeta",
        "refused_mount": "rechazada: {path}: está en otro sistema de archivos (punto de montaje)",
        "refused_root_link": "{path}: una carpeta de la ruta es un enlace o no es carpeta",
        "would_remove": "solo mostrar: se borraría {path}; añada --delete --yes para borrarla",
        "removed": "borrada: {path}",
        "remove_failed": "no borrada: {path}: {error}",
        "none": "no se encontraron carpetas de cuentas eliminadas",
        "summary": "carpetas huérfanas: {orphans}, apartadas: {kept}, borradas: {removed}",
        "dry": "solo mostrar: no se cambió nada",
    },
}

ERRORS: dict[str, dict[str, str]] = {
    "en": {
        "root": "--root {path}: not a folder, or a symbolic link",
        "dotdot": "{path}: '..' is not allowed in paths",
        "passwd_missing": "passwd file {path}: cannot be read ({error})",
        "passwd_type": "passwd file {path}: not a regular file",
        "passwd_big": "passwd file {path}: larger than {limit} bytes",
        "passwd_lines": "passwd file {path}: more than {limit} lines",
        "passwd_long": "passwd file {path}: line {line} is longer than {limit} characters",
        "passwd_bad": "passwd file {path}: line {line} is not a valid passwd entry",
        "passwd_empty": "passwd file {path}: no accounts in it",
        "too_many": "{path}: more than {limit} entries",
        "unreadable": "{path}: cannot be read ({error})",
        "yes": "--delete needs --yes as well",
        "usage": "{error}",
    },
    "uk": {
        "root": "--root {path}: не тека або символьне посилання",
        "dotdot": "{path}: «..» у шляхах не дозволено",
        "passwd_missing": "файл passwd {path}: не читається ({error})",
        "passwd_type": "файл passwd {path}: не звичайний файл",
        "passwd_big": "файл passwd {path}: більший за {limit} байтів",
        "passwd_lines": "файл passwd {path}: більше ніж {limit} рядків",
        "passwd_long": "файл passwd {path}: рядок {line} довший за {limit} символів",
        "passwd_bad": "файл passwd {path}: рядок {line} не є правильним записом passwd",
        "passwd_empty": "файл passwd {path}: у ньому немає облікових записів",
        "too_many": "{path}: більше ніж {limit} записів",
        "unreadable": "{path}: не читається ({error})",
        "yes": "--delete потребує також --yes",
        "usage": "{error}",
    },
    "es": {
        "root": "--root {path}: no es una carpeta o es un enlace simbólico",
        "dotdot": "{path}: no se permite '..' en las rutas",
        "passwd_missing": "archivo passwd {path}: no se puede leer ({error})",
        "passwd_type": "archivo passwd {path}: no es un archivo normal",
        "passwd_big": "archivo passwd {path}: mayor que {limit} bytes",
        "passwd_lines": "archivo passwd {path}: más de {limit} líneas",
        "passwd_long": "archivo passwd {path}: la línea {line} supera {limit} caracteres",
        "passwd_bad": "archivo passwd {path}: la línea {line} no es una entrada passwd válida",
        "passwd_empty": "archivo passwd {path}: no contiene cuentas",
        "too_many": "{path}: más de {limit} entradas",
        "unreadable": "{path}: no se puede leer ({error})",
        "yes": "--delete necesita también --yes",
        "usage": "{error}",
    },
}


def fmt(template: str, params: Mapping[str, Any]) -> str:
    safe = {k: shown(v, 300) for k, v in params.items()}
    try:
        return template.format(**safe)
    except (KeyError, IndexError):
        return template


# ---------------------------------------------------------------- opening paths


def split_checked(path: str) -> list[str]:
    if "\x00" in path:
        raise InputError("usage", error="a path contains a NUL byte")
    parts = [p for p in path.split("/") if p not in ("", ".")]
    if ".." in parts:
        raise InputError("dotdot", path=path)
    return parts


def open_root(root: str) -> tuple[int, str]:
    """Open the scan root without following a link as its last component."""
    if not os.path.isabs(root):
        root = os.path.join(os.getcwd(), root)
    parts = split_checked(root)
    # Parent components may be links (for example /home -> ...); the root itself may not.
    parent = "/" + "/".join(parts[:-1]) if parts else "/"
    try:
        if not parts:
            return os.open("/", DIR_FLAGS & ~os.O_NOFOLLOW), "/"
        pfd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            fd = os.open(parts[-1], DIR_FLAGS, dir_fd=pfd)
        finally:
            os.close(pfd)
    except OSError as e:
        raise InputError("root", path=root) from e
    return fd, "/" + "/".join(parts)


def open_under(fd: int, parts: Sequence[str], label: str) -> int | None:
    """Open a folder below fd, component by component, never through a link.

    Returns None when a component does not exist. Raises InputError when a
    component is a link or not a folder.
    """
    cur = os.dup(fd)
    try:
        for part in parts:
            try:
                nxt = os.open(part, DIR_FLAGS, dir_fd=cur)
            except FileNotFoundError:
                os.close(cur)
                return None
            except OSError as e:
                os.close(cur)
                if e.errno in (errno.ELOOP, errno.ENOTDIR):
                    raise InputError("refused_root_link", path=label) from e
                raise InputError("unreadable", path=label, error=e.strerror) from e
            os.close(cur)
            cur = nxt
        return cur
    except BaseException:
        raise


# ---------------------------------------------------------------- passwd


def read_passwd(path: str) -> set[int]:
    """Every uid in the passwd file. Any damaged line makes the file untrusted."""
    split_checked(path)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(path, flags)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise InputError("passwd_type", path=path) from e
        raise InputError("passwd_missing", path=path, error=e.strerror) from e
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("passwd_type", path=path)
        if st.st_size > MAX_PASSWD_BYTES:
            raise InputError("passwd_big", path=path, limit=MAX_PASSWD_BYTES)
        chunks = []
        size = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_PASSWD_BYTES:
                raise InputError("passwd_big", path=path, limit=MAX_PASSWD_BYTES)
            chunks.append(chunk)
    finally:
        os.close(fd)
    text = b"".join(chunks).decode("utf-8", "surrogateescape")
    lines = text.split("\n")
    if len(lines) > MAX_PASSWD_LINES + 1:
        raise InputError("passwd_lines", path=path, limit=MAX_PASSWD_LINES)
    uids: set[int] = set()
    for n, line in enumerate(lines, 1):
        if line.endswith("\r"):
            line = line[:-1]
        if not line or line.startswith("#"):
            continue
        if len(line) > MAX_LINE_CHARS:
            raise InputError("passwd_long", path=path, line=n, limit=MAX_LINE_CHARS)
        if line.startswith(("+", "-")):
            continue  # NIS inclusion: not a local account
        fields = line.split(":")
        if len(fields) != 7:
            raise InputError("passwd_bad", path=path, line=n)
        name, _pw, uid, gid = fields[0], fields[1], fields[2], fields[3]
        if not name or not uid.isascii() or not uid.isdigit() or len(uid) > MAX_UID_DIGITS:
            raise InputError("passwd_bad", path=path, line=n)
        if gid and (not gid.isascii() or not gid.isdigit() or len(gid) > MAX_UID_DIGITS):
            raise InputError("passwd_bad", path=path, line=n)
        uids.add(int(uid))
    if not uids:
        raise InputError("passwd_empty", path=path)
    return uids


# ---------------------------------------------------------------- scanning


@dataclass
class Finding:
    path: str  # path as on the scanned system, e.g. /var/lib/gloxi/1001
    service: str
    name: str
    uid: int
    kind: str  # orphan, kept, skip_system, skip_nobody, refused_link, refused_type, refused_mount
    entries: int = 0
    action: str = "none"  # none, would_remove, removed, remove_failed
    error: str = ""

    def as_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "path": shown(self.path, 4096),
            "service": self.service,
            "name": shown(self.name),
            "uid": self.uid,
            "kind": self.kind,
            "entries": self.entries,
            "action": self.action,
        }
        if self.error:
            d["error"] = shown(self.error)
        return d


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)
    notes: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


def count_entries(fd: int, dev: int, depth: int = 0) -> int:
    """Entries inside an open folder, without following links or crossing mounts."""
    if depth > MAX_DEPTH:
        return 0
    total = 0
    with os.scandir(fd) as it:
        for entry in it:
            total += 1
            if total > MAX_TREE_ENTRIES:
                return total
            try:
                if not entry.is_dir(follow_symlinks=False):
                    continue
                st = entry.stat(follow_symlinks=False)
                if st.st_dev != dev:
                    continue
                sub = os.open(entry.name, DIR_FLAGS, dir_fd=fd)
            except OSError:
                continue
            try:
                total += count_entries(sub, dev, depth + 1)
            finally:
                os.close(sub)
    return total


def classify(name: str) -> tuple[str, int] | None:
    m = UID_DIR.match(name)
    if m:
        return "uid", int(name)
    m = KEPT_DIR.match(name)
    if m:
        return "kept", int(m.group(1))
    return None


def scan_service(root_fd: int, service: str, uids: set[int]) -> list[Finding]:
    label = "/var/lib/" + service
    fd = open_under(root_fd, (*STATE_PARENT, service), label)
    if fd is None:
        return []
    out: list[Finding] = []
    try:
        dev = os.fstat(fd).st_dev
        names = []
        with os.scandir(fd) as it:
            for entry in it:
                names.append(entry.name)
                if len(names) > MAX_ENTRIES:
                    raise InputError("too_many", path=label, limit=MAX_ENTRIES)
        for name in sorted(names, key=lambda s: s.encode("utf-8", "surrogateescape")):
            c = classify(name)
            if c is None:
                continue
            form, uid = c
            path = f"{label}/{name}"
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                out.append(Finding(path, service, name, uid, "refused_link"))
                continue
            if not stat.S_ISDIR(st.st_mode):
                out.append(Finding(path, service, name, uid, "refused_type"))
                continue
            if st.st_dev != dev:
                out.append(Finding(path, service, name, uid, "refused_mount"))
                continue
            if uid < FIRST_UID:
                out.append(Finding(path, service, name, uid, "skip_system"))
                continue
            if uid in NOBODY_UIDS:
                out.append(Finding(path, service, name, uid, "skip_nobody"))
                continue
            if form == "kept":
                out.append(Finding(path, service, name, uid, "kept"))
                continue
            if uid in uids:
                continue
            entries = 0
            try:
                sub = os.open(name, DIR_FLAGS, dir_fd=fd)
            except OSError:
                sub = -1
            if sub >= 0:
                try:
                    entries = count_entries(sub, dev)
                finally:
                    os.close(sub)
            out.append(Finding(path, service, name, uid, "orphan", entries))
    finally:
        os.close(fd)
    return out


def scan(root_fd: int, uids: set[int]) -> Report:
    report = Report()
    for service in STATE_SERVICES:
        report.findings.extend(scan_service(root_fd, service, uids))
    return report


# ---------------------------------------------------------------- removal


def remove_orphans(root_fd: int, report: Report, passwd: str) -> bool:
    """Remove orphan folders. The passwd file is read again just before."""
    ok = True
    fresh = read_passwd(passwd)
    for f in report.findings:
        if f.kind != "orphan":
            continue
        if f.uid in fresh:
            f.action = "remove_failed"
            f.error = "an account with this uid exists now"
            ok = False
            continue
        label = "/var/lib/" + f.service
        try:
            fd = open_under(root_fd, (*STATE_PARENT, f.service), label)
        except InputError as e:
            f.action, f.error, ok = "remove_failed", e.key, False
            continue
        if fd is None:
            f.action, f.error, ok = "remove_failed", "the state folder is gone", False
            continue
        try:
            st = os.stat(f.name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISDIR(st.st_mode) or st.st_dev != os.fstat(fd).st_dev:
                raise OSError(errno.ELOOP, "not a folder any more, or a link")
            if not shutil.rmtree.avoids_symlink_attacks:
                raise OSError(errno.ENOTSUP, "safe removal is not available here")
            shutil.rmtree(f.name, dir_fd=fd)
            f.action = "removed"
        except FileNotFoundError:
            f.action = "removed"  # already gone
        except OSError as e:
            f.action, f.error, ok = "remove_failed", e.strerror or str(e), False
        finally:
            os.close(fd)
    return ok


# ---------------------------------------------------------------- CLI


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="orphan_state.py",
        description=(
            "Find folders under /var/lib that belonged to removed accounts (dry run by"
            f" default). Switched off unless {ENABLE_ENV}=1 or --enable."
        ),
    )
    p.add_argument("--enable", action="store_true", help="run even if the environment flag is off")
    p.add_argument("--root", default="/", help="scan root that holds var/lib and etc/passwd")
    p.add_argument("--passwd", help="passwd file (default <root>/etc/passwd)")
    p.add_argument("--delete", action="store_true", help="remove orphan folders (needs --yes)")
    p.add_argument("--yes", action="store_true", help="confirm --delete")
    p.add_argument("--lang", choices=LANGUAGES, default="en")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--list-roots", action="store_true", help="print the scanned state folders")
    return p


def flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


def render(report: Report, lang: str, passwd: str, dry: bool, as_json: bool) -> str:
    t = TEXT[lang]
    orphans = [f for f in report.findings if f.kind == "orphan"]
    kept = [f for f in report.findings if f.kind == "kept"]
    removed = [f for f in orphans if f.action == "removed"]
    if as_json:
        return json.dumps(
            {
                "schema": VERSION,
                "dry_run": dry,
                "passwd": shown(passwd, 4096),
                "state_roots": ["/var/lib/" + s for s in STATE_SERVICES],
                "orphans": len(orphans),
                "kept": len(kept),
                "removed": len(removed),
                "findings": [f.as_dict() for f in report.findings],
            },
            ensure_ascii=True,
            indent=2,
        )
    lines = []
    for f in report.findings:
        params = {
            "path": f.path,
            "uid": f.uid,
            "passwd": passwd,
            "entries": f.entries,
            "first": FIRST_UID,
        }
        lines.append(fmt(t[f.kind], params))
        if f.kind == "orphan":
            if f.action == "would_remove":
                lines.append("  " + fmt(t["would_remove"], params))
            elif f.action == "removed":
                lines.append("  " + fmt(t["removed"], params))
            elif f.action == "remove_failed":
                lines.append("  " + fmt(t["remove_failed"], {**params, "error": f.error}))
    if not orphans and not kept:
        lines.append(t["none"])
    lines.append(
        fmt(t["summary"], {"orphans": len(orphans), "kept": len(kept), "removed": len(removed)})
    )
    if dry:
        lines.append(t["dry"])
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    argv = list(sys.argv[1:] if argv is None else argv)
    lang = "en"
    for i, a in enumerate(argv):
        if a.startswith("--lang="):
            lang = a.split("=", 1)[1]
        elif a == "--lang" and i + 1 < len(argv):
            lang = argv[i + 1]
    if lang not in LANGUAGES:
        lang = "en"
    args = build_parser().parse_args(argv)
    lang = args.lang
    if args.list_roots:
        for s in STATE_SERVICES:
            print("/var/lib/" + s)
        return 0
    if not args.enable and not flag_on(env):
        print(fmt(TEXT[lang]["off"], {"env": ENABLE_ENV}), file=sys.stderr)
        return 2
    root_fd = -1
    try:
        if args.yes and not args.delete:
            raise InputError("usage", error="--yes makes sense only with --delete")
        if args.delete and not args.yes:
            raise InputError("yes")
        root_fd, root = open_root(args.root)
        passwd = args.passwd if args.passwd else os.path.join(root, "etc", "passwd")
        if not os.path.isabs(passwd):
            passwd = os.path.join(os.getcwd(), passwd)
        uids = read_passwd(passwd)
        report = scan(root_fd, uids)
        dry = not args.delete
        failed = False
        if dry:
            for f in report.findings:
                if f.kind == "orphan":
                    f.action = "would_remove"
        else:
            failed = not remove_orphans(root_fd, report, passwd)
    except InputError as e:
        key = e.key
        table = ERRORS[lang]
        if key in table:
            msg = fmt(table[key], e.params)
        elif key in TEXT[lang]:
            msg = fmt(TEXT[lang][key], e.params)
        else:
            msg = key
        print("orphan_state: " + msg, file=sys.stderr)
        return 2
    finally:
        if root_fd >= 0:
            os.close(root_fd)
    print(render(report, lang, passwd, dry, args.json))
    found = any(f.kind in ("orphan", "kept") for f in report.findings)
    if failed:
        return 1
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
