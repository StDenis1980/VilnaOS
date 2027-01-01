#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Check device access of a non-administrator from saved fixtures.

The input is one JSON file that holds the user, an excerpt of /etc/group, a
device listing ("ls -l" text or a JSON list of path, type, mode, owner and
group), udev rules and optional hints from logind, ACLs and CUPS. The tool
reads only that file: never the real /dev, /etc or the network.

The supplied udev rules are applied in order to the listing, as for an "add"
event. Supported conditions: ACTION, KERNEL, SUBSYSTEM, ENV{...} and TAG.
Other conditions make a permission-changing rule uncertain, which is reported
as a problem instead of being guessed.

Off unless VILNA_CHECK_DEVICE_ACCESS=1 or --enable.
Exit code: 0 all good, 1 problems found, 2 wrong call, switched off, or an
input that cannot be checked.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_crisis_lines as common  # noqa: E402  (shared safe file reading)

ENABLE_ENV = "VILNA_CHECK_DEVICE_ACCESS"
DEFAULT_FILE = "image/tests/device-access-snapshot.json"
InputError = common.InputError

MAX_FILE_BYTES = common.MAX_FILE_BYTES
MAX_DEVICES = 2_000
MAX_GROUPS = 2_000
MAX_RULES = 2_000
MAX_RULE_FILES = 100
MAX_STEPS = 300_000
MAX_TEXT = 256

R, W = 4, 2
RW = R | W
ADMIN_GROUPS = frozenset({"wheel", "sudo", "admin"})
CATEGORIES = ("user", "camera", "sound", "printing", "disk")

NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\$?")
PART_RE = re.compile(r"[A-Za-z0-9_+!:,=@.-]+")
CLAUSE_RE = re.compile(r'([A-Z_]+(?:\{[^{}"]{1,128}\})?)\s*(==|!=|:=|\+=|-=|=)\s*"([^"]*)"')
DATE = (
    r"(?:[A-Z][a-z]{2}\s+\d{1,2}\s+(?:\d{2}:\d{2}|\d{4})"
    r"|\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)"
)
LS_RE = re.compile(
    r"^([bcdlps-][rwxSsTt-]{9})([+.@]?)\s+\d+\s+(\S+)\s+(\S+)\s+"
    r"(?:\d+\s*,\s*\d+|\d+)\s+" + DATE + r"\s+(\S(?:.*\S)?)$"
)

# English, Ukrainian, Spanish.
TEXT: dict[str, tuple[str, str, str]] = {
    "title": (
        "Device access check for {user}",
        "Перевірка доступу до пристроїв: {user}",
        "Comprobación de acceso a dispositivos: {user}",
    ),
    "camera": ("Camera", "Камера", "Cámara"),
    "sound": ("Sound", "Звук", "Sonido"),
    "printing": ("Printing", "Друк", "Impresión"),
    "disk": ("Raw disks", "Сирі диски", "Discos sin procesar"),
    "user": ("User", "Користувач", "Usuario"),
    "ok": ("OK", "ГАРАЗД", "BIEN"),
    "fail": ("PROBLEM", "ПРОБЛЕМА", "PROBLEMA"),
    "warn": ("WARNING", "УВАГА", "AVISO"),
    "all_ok": (
        "All checks passed.",
        "Усі перевірки пройдено.",
        "Todas las comprobaciones son correctas.",
    ),
    "total": (
        "{count} problem(s) found.",
        "Знайдено проблем: {count}.",
        "Se encontraron {count} problema(s).",
    ),
    "available": ("Access is available.", "Доступ є.", "El acceso está disponible."),
    "protected": (
        "The user has no access to raw disks.",
        "Користувач не має доступу до сирих дисків.",
        "El usuario no tiene acceso a los discos sin procesar.",
    ),
    "ordinary": (
        "The user is not an administrator.",
        "Користувач не є адміністратором.",
        "El usuario no es administrador.",
    ),
    "admin": (
        "The user is an administrator ({detail}); check an ordinary user.",
        "Користувач є адміністратором ({detail}); перевірте звичайного користувача.",
        "El usuario es administrador ({detail}); compruebe un usuario normal.",
    ),
    "missing": (
        "No device of this kind in the fixture; cannot verify it.",
        "У даних немає пристрою цього типу; перевірити неможливо.",
        "No hay ningún dispositivo de este tipo en los datos; no se puede verificar.",
    ),
    "denied": (
        "{detail}: the user cannot read and write this device.",
        "{detail}: користувач не може читати й записувати на цей пристрій.",
        "{detail}: el usuario no puede leer y escribir en este dispositivo.",
    ),
    "disk_access": (
        "{detail}: the user can read or write this raw disk.",
        "{detail}: користувач може читати або записувати на цей сирий диск.",
        "{detail}: el usuario puede leer o escribir en este disco sin procesar.",
    ),
    "disk_world": (
        "{detail}: this raw disk is readable or writable by everyone.",
        "{detail}: цей сирий диск доступний для читання або запису всім.",
        "{detail}: todos pueden leer o escribir en este disco sin procesar.",
    ),
    "disk_owner": (
        "{detail}: the user owns this raw disk and can change its permissions.",
        "{detail}: користувач володіє цим сирим диском і може змінити його права.",
        "{detail}: el usuario es propietario de este disco y puede cambiar sus permisos.",
    ),
    "disk_tag": (
        "{detail}: this raw disk has the uaccess tag.",
        "{detail}: цей сирий диск має позначку uaccess.",
        "{detail}: este disco sin procesar tiene la etiqueta uaccess.",
    ),
    "disk_group": (
        "The user belongs to the disk group.",
        "Користувач належить до групи disk.",
        "El usuario pertenece al grupo disk.",
    ),
    "wrong_type": (
        "{detail}: unexpected file type; a device node is required.",
        "{detail}: неочікуваний тип файла; потрібен вузол пристрою.",
        "{detail}: tipo de archivo inesperado; se requiere un nodo de dispositivo.",
    ),
    "unknown_acl": (
        "{detail}: the listing shows an ACL but its entries are missing.",
        "{detail}: список показує ACL, але записи цього ACL відсутні.",
        "{detail}: el listado muestra una ACL, pero faltan sus entradas.",
    ),
    "uncertain": (
        "{detail}: a udev rule cannot be evaluated from this fixture.",
        "{detail}: правило udev не можна оцінити за цими даними.",
        "{detail}: una regla de udev no se puede evaluar con estos datos.",
    ),
    "no_print": (
        "No printing route is available through CUPS, the lp group or a printer device.",
        "Друк недоступний ні через CUPS, ні через групу lp, ні через принтер.",
        "No se puede imprimir mediante CUPS, el grupo lp ni un dispositivo de impresión.",
    ),
    "external": (
        "External programs in udev rules were not run; their effect is unknown.",
        "Зовнішні програми з правил udev не запускалися; їхній вплив невідомий.",
        "No se ejecutaron los programas externos de las reglas de udev; se desconoce su efecto.",
    ),
    "off": (
        "The device access check is off: set VILNA_CHECK_DEVICE_ACCESS=1 or pass --enable.",
        "Перевірку доступу до пристроїв вимкнено: задайте VILNA_CHECK_DEVICE_ACCESS=1 "
        "або передайте --enable.",
        "La comprobación de acceso a dispositivos está desactivada: defina "
        "VILNA_CHECK_DEVICE_ACCESS=1 o use --enable.",
    ),
    "input": (
        "Cannot check the input: {detail}",
        "Неможливо перевірити вхідні дані: {detail}",
        "No se pueden comprobar los datos de entrada: {detail}",
    ),
}
LANGS = {"en": 0, "uk": 1, "es": 2}


def tr(lang: str, key: str, **values: object) -> str:
    shown = {k: common.show(v, 200) if isinstance(v, str) else v for k, v in values.items()}
    return TEXT[key][LANGS[lang]].format(**shown)


@dataclass
class Device:
    path: str
    kind: str
    mode: int
    owner: str
    group: str
    subsystem: str = ""
    env: dict[str, str] = field(default_factory=dict)
    tags: set[str] = field(default_factory=set)
    acl_marker: bool = False
    final: set[str] = field(default_factory=set)


@dataclass
class Acl:
    users: dict[str, int]
    groups: dict[str, int]
    mask: int | None = None
    owner_group: int | None = None


@dataclass(frozen=True)
class Rule:
    where: str
    clauses: tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class Finding:
    category: str
    code: str
    detail: str = ""
    warning: bool = False


def obj(value: object, label: str, required: set[str], optional: set[str] | None = None) -> dict:
    if not isinstance(value, dict):
        raise InputError(f"{label}: expected an object")
    missing = required - value.keys()
    extra = value.keys() - required - (optional or set())
    if missing:
        raise InputError(f"{label}: missing field {common.show(sorted(missing)[0])}")
    if extra:
        raise InputError(f"{label}: unknown field {common.show(sorted(extra)[0])}")
    return value


def name(value: object, label: str) -> str:
    if not isinstance(value, str) or not NAME_RE.fullmatch(value):
        raise InputError(f"{label}: invalid user or group name")
    return value


def string(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise InputError(f"{label}: expected text")
    return value


def short(value: object, label: str) -> str:
    text = string(value, label)
    if len(text) > MAX_TEXT or common.bad_characters(text):
        raise InputError(f"{label}: text is too long or contains control characters")
    return text


def boolean(value: object, label: str) -> bool:
    if not isinstance(value, bool):
        raise InputError(f"{label}: expected true or false")
    return value


def mode_of(value: object, label: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[0-7]{3,4}", value):
        raise InputError(f"{label}: mode must be an octal string such as 0660")
    return int(value, 8)


def device_path(value: object, base: str = "/dev") -> str:
    text = short(value, "device path")
    if text.startswith("/"):
        if not text.startswith("/dev/"):
            raise InputError(f"device path {common.show(text)} is not under /dev")
        rel = text[5:]
    else:
        rel = base[5:] + "/" + text if base != "/dev" else text
    parts = rel.split("/")
    if any(p in ("", ".", "..") or not PART_RE.fullmatch(p) for p in parts):
        raise InputError(f"invalid device path {common.show(text)}")
    return "/dev/" + rel


def category(path: str) -> str | None:
    n = path[5:]
    if re.fullmatch(r"video[0-9]+", n):
        return "camera"
    if n.startswith("snd/"):
        return "sound"
    if re.fullmatch(r"(?:usb/)?lp[0-9]+", n):
        return "printing"
    if re.match(r"(?:sd[a-z]+[0-9]*$|nvme|mmcblk|dm-|loop)", n):
        return "disk"
    return None


def infer(dev: Device) -> None:
    cat = category(dev.path)
    kernel = dev.path.rsplit("/", 1)[-1]
    if not dev.subsystem:
        if cat == "camera":
            dev.subsystem = "video4linux"
        elif cat == "sound":
            dev.subsystem = "sound"
        elif dev.path == "/dev/loop-control":
            dev.subsystem = "misc"
        elif cat == "printing":
            dev.subsystem = "usbmisc" if dev.path.startswith("/dev/usb/") else "printer"
        elif dev.kind == "block":
            dev.subsystem = "block"
    dev.env.setdefault("DEVNAME", dev.path)
    dev.env.setdefault("SUBSYSTEM", dev.subsystem)
    if dev.kind == "block":
        if re.match(r"(?:nvme|mmcblk)", kernel):
            part = bool(re.search(r"p[0-9]+$", kernel))
        else:
            part = bool(re.fullmatch(r"sd[a-z]+[0-9]+", kernel))
        dev.env.setdefault("DEVTYPE", "partition" if part else "disk")


def permissions(chars: str) -> int:
    """Three symbolic permission characters; S and T mean no execute bit."""
    return (
        (4 if chars[0] == "r" else 0)
        | (2 if chars[1] == "w" else 0)
        | (1 if chars[2] in "xst" else 0)
    )


def parse_ls(text: str) -> list[Device]:
    devices: list[Device] = []
    base = "/dev"
    kinds = {"b": "block", "c": "char", "l": "symlink"}
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or re.fullmatch(r"total\s+\d+", line):
            continue
        label = f"devices:{number}"
        if line.startswith("/dev") and line.endswith(":"):
            header = line[:-1].rstrip("/")
            base = "/dev" if header == "/dev" else device_path(header)
            continue
        m = LS_RE.fullmatch(line)
        if not m:
            raise InputError(f"{label}: not an ls -l line (use LC_ALL=C)")
        perms, marker, owner, group, entry = m.groups()
        if perms[0] == "d":
            continue
        if perms[0] == "l":
            entry, sep, _target = entry.partition(" -> ")
            if not sep:
                raise InputError(f"{label}: symbolic link without a target")
        path = device_path(entry, base)
        if perms[0] not in ("b", "c") and category(path) is None:
            continue
        mode = (
            (permissions(perms[1:4]) << 6)
            | (permissions(perms[4:7]) << 3)
            | permissions(perms[7:10])
        )
        devices.append(
            Device(
                path=path,
                kind=kinds.get(perms[0], "other"),
                mode=mode,
                owner=name(owner, label),
                group=name(group, label),
                acl_marker=marker == "+",
            )
        )
        if len(devices) > MAX_DEVICES:
            raise InputError(f"devices: more than {MAX_DEVICES} entries")
    return devices


def parse_devices(value: object) -> list[Device]:
    if isinstance(value, str):
        devices = parse_ls(value)
    elif isinstance(value, list):
        if len(value) > MAX_DEVICES:
            raise InputError(f"devices: more than {MAX_DEVICES} entries")
        devices = []
        for i, item in enumerate(value, 1):
            label = f"devices[{i}]"
            d = obj(
                item,
                label,
                {"path", "mode", "owner", "group"},
                {"type", "subsystem", "env", "tags"},
            )
            path = device_path(d["path"])
            default = (
                "block" if category(path) == "disk" and path != "/dev/loop-control" else "char"
            )
            kind = d.get("type", default)
            if kind not in ("char", "block"):
                raise InputError(f"{label}: type must be char or block")
            env = d.get("env", {})
            if not isinstance(env, dict):
                raise InputError(f"{label}.env: expected an object")
            tags = d.get("tags", [])
            if not isinstance(tags, list):
                raise InputError(f"{label}.tags: expected a list")
            devices.append(
                Device(
                    path=path,
                    kind=kind,
                    mode=mode_of(d["mode"], label),
                    owner=name(d["owner"], label + ".owner"),
                    group=name(d["group"], label + ".group"),
                    subsystem=short(d.get("subsystem", ""), label + ".subsystem"),
                    env={
                        short(k, label + ".env"): short(v, label + ".env") for k, v in env.items()
                    },
                    tags={short(t, label + ".tags") for t in tags},
                )
            )
    else:
        raise InputError("devices: expected ls -l text or a JSON list")
    seen: set[str] = set()
    for dev in devices:
        if dev.path in seen:
            raise InputError(f"devices: duplicate {common.show(dev.path)}")
        seen.add(dev.path)
        infer(dev)
    return devices


@dataclass
class Groups:
    members: dict[str, set[str]]
    gids: dict[str, str]

    def canonical(self, group: str) -> str:
        return self.gids.get(group, group)


def parse_groups(text: str) -> Groups:
    members: dict[str, set[str]] = {}
    gids: dict[str, str] = {}
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        label = f"groups:{number}"
        fields = line.split(":")
        if len(fields) != 4 or not re.fullmatch(r"[0-9]{1,10}", fields[2]):
            raise InputError(f"{label}: expected name:x:gid:user,user")
        group = name(fields[0], label)
        gid = str(int(fields[2]))
        if group in members or gid in gids:
            raise InputError(f"{label}: duplicate group name or gid")
        users = {name(u, label) for u in fields[3].split(",")} if fields[3] else set()
        members[group] = users
        gids[gid] = group
        if len(members) > MAX_GROUPS:
            raise InputError(f"groups: more than {MAX_GROUPS} entries")
    gids.setdefault("0", "root")
    return Groups(members, gids)


def acl_bits(value: object, label: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[r-][w-][x-]", value):
        raise InputError(f"{label}: ACL permissions must look like rw-, r-- or ---")
    return permissions(value)


def parse_acls(value: object, devices: list[Device], groups: Groups) -> dict[str, Acl]:
    if not isinstance(value, dict):
        raise InputError("acls: expected an object")
    known = {d.path for d in devices}
    out: dict[str, Acl] = {}
    for raw_path, item in value.items():
        path = device_path(raw_path)
        label = f"acls {common.show(path)}"
        if path not in known:
            raise InputError(f"{label}: no such device in the listing")
        if path in out:
            raise InputError(f"{label}: duplicate ACL")
        a = obj(item, label, set(), {"users", "groups", "mask", "owner_group"})
        maps: list[dict[str, int]] = []
        for key in ("users", "groups"):
            entries = a.get(key, {})
            if not isinstance(entries, dict):
                raise InputError(f"{label}.{key}: expected an object")
            parsed: dict[str, int] = {}
            for who, bits in entries.items():
                who = name(who, label)
                if key == "groups":
                    who = groups.canonical(who)
                parsed[who] = acl_bits(bits, label)
            maps.append(parsed)
        out[path] = Acl(
            users=maps[0],
            groups=maps[1],
            mask=acl_bits(a["mask"], label) if "mask" in a else None,
            owner_group=acl_bits(a["owner_group"], label) if "owner_group" in a else None,
        )
    return out


def split_clauses(line: str, where: str) -> tuple[tuple[str, str, str], ...]:
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    for ch in line:
        if ch == '"':
            quoted = not quoted
        if ch == "," and not quoted:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(ch)
    if quoted:
        raise InputError(f"{where}: unterminated quote")
    last = "".join(current).strip()
    if last:
        parts.append(last)
    clauses = []
    for part in parts:
        m = CLAUSE_RE.fullmatch(part)
        if not m:
            raise InputError(f"{where}: cannot parse udev rule")
        clauses.append((m.group(1), m.group(2), m.group(3)))
    if not clauses:
        raise InputError(f"{where}: empty udev rule")
    return tuple(clauses)


@dataclass
class RuleFile:
    rules: list[Rule] = field(default_factory=list)
    labels: dict[str, int] = field(default_factory=dict)


def parse_udev(value: object) -> list[RuleFile]:
    texts = [value] if isinstance(value, str) else value
    if not isinstance(texts, list) or len(texts) > MAX_RULE_FILES:
        raise InputError("udev: expected text or a list of at most 100 rule files")
    files: list[RuleFile] = []
    total = 0
    for f, text in enumerate(texts, 1):
        text = string(text, "udev")
        rf = RuleFile()
        pending: list[str] = []
        start = 0
        for number, line_raw in enumerate(text.split("\n"), 1):
            line = line_raw.rstrip("\r")
            if not pending:
                if not line.strip() or line.lstrip().startswith("#"):
                    continue
                start = number
            continued = line.endswith("\\")
            pending.append(line[:-1] if continued else line)
            if continued:
                continue
            where = f"udev file {f}, line {start}"
            rule = Rule(where, split_clauses(" ".join(pending).strip(), where))
            pending = []
            total += 1
            if total > MAX_RULES:
                raise InputError(f"udev: more than {MAX_RULES} rules")
            for key, op, val in rule.clauses:
                if key == "LABEL":
                    if op != "=" or val in rf.labels:
                        raise InputError(f"{where}: invalid or duplicate label")
                    rf.labels[val] = len(rf.rules)
            rf.rules.append(rule)
        if pending:
            raise InputError(f"udev file {f}, line {start}: unfinished continuation")
        for i, rule in enumerate(rf.rules):
            for key, op, val in rule.clauses:
                if key == "GOTO":
                    target = rf.labels.get(val)
                    if op != "=" or target is None or target <= i:
                        raise InputError(f"{rule.where}: GOTO needs a later label in the same file")
        files.append(rf)
    return files


def glob(value: str, pattern: str) -> bool:
    return any(fnmatch.fnmatchcase(value, p) for p in pattern.split("|"))


PERMISSION_KEYS = frozenset({"OWNER", "GROUP", "MODE", "TAG"})


def apply_udev(dev: Device, files: list[RuleFile], acl: Acl | None) -> tuple[list[str], bool]:
    """Apply rules to one device; return uncertain rule locations and whether RUN was seen."""
    uncertain: list[str] = []
    external = False
    kernel = dev.path.rsplit("/", 1)[-1]

    def note(where: str) -> None:
        location = f"{dev.path}: {where}"
        if location not in uncertain:
            uncertain.append(location)

    for rf in files:
        i = 0
        while i < len(rf.rules):
            rule = rf.rules[i]
            i += 1
            matched: bool | None = True
            for key, op, val in rule.clauses:
                if op not in ("==", "!="):
                    continue
                result: bool | None = None
                if key == "ACTION":
                    result = glob("add", val)
                elif key == "KERNEL":
                    result = glob(kernel, val)
                elif key == "SUBSYSTEM":
                    result = glob(dev.subsystem, val) if dev.subsystem else None
                elif key == "TAG":
                    result = any(glob(t, val) for t in dev.tags)
                elif key.startswith("ENV{") and key.endswith("}"):
                    prop = key[4:-1]
                    if prop in dev.env:
                        result = glob(dev.env[prop], val)
                if result is not None and op == "!=":
                    result = not result
                if result is False:
                    matched = False
                    break
                if result is None:
                    matched = None
            if matched is False:
                continue

            relevant = any(
                op not in ("==", "!=")
                and (
                    key in PERMISSION_KEYS
                    or key == "GOTO"
                    or key.startswith("IMPORT")
                    or (key == "OPTIONS" and val == "last_rule")
                    or ((key == "RUN" or key.startswith("RUN{")) and "uaccess" in val)
                )
                for key, op, val in rule.clauses
            )
            if matched is None:
                if relevant:
                    note(rule.where)
                # A property changed under an unknown condition is unknown afterwards.
                for key, op, _val in rule.clauses:
                    if op in ("==", "!="):
                        continue
                    if key.startswith("ENV{") and key.endswith("}"):
                        dev.env.pop(key[4:-1], None)
                    elif key.startswith("IMPORT"):
                        dev.env = {
                            k: v for k, v in dev.env.items() if k in ("DEVNAME", "SUBSYSTEM")
                        }
                continue

            jump = None
            stop = False
            for key, op, val in rule.clauses:
                if op in ("==", "!="):
                    continue
                if key in ("OWNER", "GROUP", "MODE"):
                    if op not in ("=", ":="):
                        note(rule.where)
                        continue
                    if key in dev.final:
                        continue
                    if "%" in val or "$" in val:
                        note(rule.where)
                        continue
                    if key == "MODE":
                        dev.mode = mode_of(val, rule.where)
                        if acl is not None:
                            acl.mask = (dev.mode >> 3) & 7
                    elif key == "OWNER":
                        dev.owner = name(val, rule.where)
                    else:
                        dev.group = name(val, rule.where)
                    if op == ":=":
                        dev.final.add(key)
                elif key == "TAG":
                    if "%" in val or "$" in val:
                        note(rule.where)
                    elif "TAG" in dev.final:
                        continue
                    elif op == "+=":
                        dev.tags.add(val)
                    elif op == "-=":
                        dev.tags.discard(val)
                    elif op in ("=", ":="):
                        dev.tags = {val} if val else set()
                        if op == ":=":
                            dev.final.add("TAG")
                elif key.startswith("ENV{") and key.endswith("}"):
                    prop = key[4:-1]
                    if op == "=" and "%" not in val and "$" not in val:
                        dev.env[prop] = val
                    else:
                        dev.env.pop(prop, None)
                elif key.startswith("IMPORT"):
                    # Imported properties are unknown afterwards; keep only device identity.
                    dev.env = {k: v for k, v in dev.env.items() if k in ("DEVNAME", "SUBSYSTEM")}
                    external = True
                elif key == "RUN" or key.startswith("RUN{"):
                    if key == "RUN{builtin}" and val == "uaccess":
                        # The logind builtin applies the existing uaccess tag.
                        if "uaccess" not in dev.tags:
                            note(rule.where)
                    else:
                        external = True
                elif key == "GOTO":
                    jump = rf.labels[val]
                elif key == "OPTIONS" and val == "last_rule":
                    stop = True
                elif key == "NAME":
                    note(rule.where)
            if stop:
                return uncertain, external
            if jump is not None:
                i = jump
    return uncertain, external


def same_user(owner: str, user: str, uid: int | None) -> bool:
    return owner == user or (uid is not None and owner == str(uid))


def access(
    dev: Device, user: str, uid: int | None, membership: set[str], groups: Groups, acl: Acl | None
) -> int:
    if same_user(dev.owner, user, uid):
        return (dev.mode >> 6) & 7
    group = groups.canonical(dev.group)
    if acl is not None:
        mask = acl.mask if acl.mask is not None else (dev.mode >> 3) & 7
        named = [bits for who, bits in acl.users.items() if same_user(who, user, uid)]
        if named:
            result = 0
            for bits in named:
                result |= bits
            return result & mask
        matched = False
        result = 0
        if group in membership:
            matched = True
            result |= acl.owner_group if acl.owner_group is not None else (dev.mode >> 3) & 7
        for g, bits in acl.groups.items():
            if g in membership:
                matched = True
                result |= bits
        if matched:
            return result & mask
        return dev.mode & 7
    if group in membership:
        return (dev.mode >> 3) & 7
    return dev.mode & 7


@dataclass
class Snapshot:
    user: str
    findings: list[Finding]


def evaluate(data: object) -> Snapshot:
    d = obj(data, "input", {"user", "groups", "devices", "udev"}, {"logind", "acls", "cups"})
    u = d["user"]
    if isinstance(u, str):
        u = {"name": u}
    u = obj(u, "user", {"name"}, {"uid", "primary_group"})
    user = name(u["name"], "user.name")
    uid = u.get("uid")
    if uid is not None and (not isinstance(uid, int) or isinstance(uid, bool) or uid < 0):
        raise InputError("user.uid: expected a non-negative integer")

    groups = parse_groups(string(d["groups"], "groups"))
    membership = {g for g, users in groups.members.items() if user in users}
    if "primary_group" in u:
        membership.add(groups.canonical(name(u["primary_group"], "user.primary_group")))
    devices = parse_devices(d["devices"])
    acls = parse_acls(d.get("acls", {}), devices, groups)
    rules = parse_udev(d["udev"])

    seat = False
    if "logind" in d:
        lo = obj(d["logind"], "logind", {"user", "seat", "active"}, {"remote"})
        lo_user = name(lo["user"], "logind.user")
        active = boolean(lo["active"], "logind.active")
        remote = boolean(lo.get("remote", False), "logind.remote")
        seat_name = lo["seat"]
        if seat_name is not None:
            seat_name = short(seat_name, "logind.seat")
        seat = lo_user == user and active and bool(seat_name) and not remote

    cups = False
    if "cups" in d:
        c = obj(d["cups"], "cups", {"enabled"}, {"allowed_users", "denied_users"})
        enabled = boolean(c["enabled"], "cups.enabled")

        def listed(key: str, default: list[str]) -> bool:
            entries = c.get(key, default)
            if not isinstance(entries, list):
                raise InputError(f"cups.{key}: expected a list")
            found = False
            for e in entries:
                e = string(e, f"cups.{key}")
                if e == "*":
                    found = True
                elif e.startswith("@"):
                    found |= groups.canonical(name(e[1:], f"cups.{key}")) in membership
                else:
                    found |= name(e, f"cups.{key}") == user
            return found

        allowed = listed("allowed_users", ["*"])
        denied = listed("denied_users", [])
        cups = enabled and allowed and not denied

    checked = [dev for dev in devices if category(dev.path) is not None or dev.kind == "block"]
    rule_count = sum(len(rf.rules) for rf in rules)
    if len(checked) * rule_count > MAX_STEPS:
        raise InputError(f"input: more than {MAX_STEPS} device and rule combinations")

    findings: list[Finding] = []
    unique: set[Finding] = set()

    def add(cat: str, code: str, detail: str = "", warning: bool = False) -> None:
        f = Finding(cat, code, detail, warning)
        if f not in unique:
            unique.add(f)
            findings.append(f)

    admins = sorted(membership & ADMIN_GROUPS)
    if user == "root" or uid == 0:
        admins.insert(0, "root")
    if admins:
        add("user", "admin", ", ".join(admins))
    if "disk" in membership:
        add("disk", "disk_group")

    present = {cat: 0 for cat in CATEGORIES}
    printer_ok = False
    external = False
    for dev in checked:
        # Any other block device (for example virtio) also exposes raw storage.
        cat = category(dev.path) or "disk"
        present[cat] += 1
        acl = acls.get(dev.path)
        uncertain, ran = apply_udev(dev, rules, acl)
        external |= ran
        for where in uncertain:
            add(cat, "uncertain", where)
        expected = "block" if cat == "disk" and dev.path != "/dev/loop-control" else "char"
        if dev.kind != expected:
            add(cat, "wrong_type", dev.path)
        if dev.acl_marker and acl is None:
            add(cat, "unknown_acl", dev.path)

        bits = access(dev, user, uid, membership, groups, acl)
        tagged = "uaccess" in dev.tags
        if tagged and seat and not same_user(dev.owner, user, uid):
            bits |= RW

        if cat == "disk":
            if bits & RW:
                add(cat, "disk_access", dev.path)
            if dev.mode & RW:
                add(cat, "disk_world", dev.path)
            if same_user(dev.owner, user, uid):
                add(cat, "disk_owner", dev.path)
            if tagged:
                add(cat, "disk_tag", dev.path)
        elif cat == "printing":
            printer_ok |= (bits & RW) == RW and dev.kind == expected
        elif (bits & RW) != RW:
            add(cat, "denied", dev.path)

    for cat in ("camera", "sound", "disk"):
        if not present[cat]:
            add(cat, "missing")
    lp_without_devices = not present["printing"] and "lp" in membership
    if not (cups or printer_ok or lp_without_devices):
        add("printing", "no_print")
    if external:
        add("user", "external", warning=True)
    return Snapshot(user, findings)


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise InputError(f"input: duplicate JSON key {common.show(key)}")
        out[key] = value
    return out


def reject_constant(value: str) -> object:
    raise InputError(f"input: invalid JSON constant {common.show(value)}")


def parse(text: str) -> object:
    try:
        return json.loads(text, object_pairs_hook=unique_object, parse_constant=reject_constant)
    except json.JSONDecodeError as err:
        raise InputError(f"input:{err.lineno}:{err.colno}: not valid JSON") from None
    except RecursionError:
        raise InputError("input: JSON is nested too deeply") from None


def forbid_system_path(path: Path) -> None:
    candidates = [os.path.abspath(path), os.path.realpath(path)]
    for candidate in candidates:
        for base in ("/dev", "/proc", "/sys", "/etc"):
            if candidate == base or candidate.startswith(base + "/"):
                raise InputError("only saved fixture files are read, not system paths")


def languages(lang: str) -> list[str]:
    return ["uk", "en", "es"] if lang == "all" else [lang]


def render(snapshot: Snapshot, lang: str) -> str:
    lines = [tr(lang, "title", user=snapshot.user)]
    for cat in CATEGORIES:
        items = [f for f in snapshot.findings if f.category == cat]
        problems = [f for f in items if not f.warning]
        label = tr(lang, cat)
        if not problems:
            good = {"disk": "protected", "user": "ordinary"}.get(cat, "available")
            lines.append(f"[{tr(lang, 'ok')}] {label}: {tr(lang, good)}")
        for f in items:
            status = tr(lang, "warn" if f.warning else "fail")
            lines.append(f"[{status}] {label}: {tr(lang, f.code, detail=f.detail)}")
    count = sum(not f.warning for f in snapshot.findings)
    lines.append(tr(lang, "total", count=count) if count else tr(lang, "all_ok"))
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="check_device_access.py",
        description="Check camera, sound, printing and raw disk access from a saved JSON fixture.",
    )
    parser.add_argument("--enable", action="store_true", help=f"run the check (or {ENABLE_ENV}=1)")
    parser.add_argument("--root", default=None, help="repository root (default: this repository)")
    parser.add_argument(
        "--path", default=None, help=f"fixture file (default: {DEFAULT_FILE} under the root)"
    )
    parser.add_argument("files", nargs="*", metavar="FILE", help="fixture file (same as --path)")
    parser.add_argument(
        "--lang",
        choices=("uk", "en", "es", "all"),
        default="all",
        help="report language (default: all three)",
    )
    parser.add_argument("--json", action="store_true", help="print JSON")
    return parser


def emit_error(key: str, lang: str, as_json: bool, detail: str = "") -> int:
    messages = [tr(code, key, detail=detail) for code in languages(lang)]
    if as_json:
        print(json.dumps({"ok": False, "exit_code": 2, "error": messages}, ensure_ascii=False))
    for message in messages:
        print(f"check_device_access: {message}", file=sys.stderr)
    return 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(None if argv is None else list(argv))
    except SystemExit as err:
        return 0 if err.code in (0, None) else 2
    lang = args.lang
    as_json = bool(args.json)
    if not (args.enable or os.environ.get(ENABLE_ENV) == "1"):
        return emit_error("off", lang, as_json)
    if len(args.files) > 1 or (args.files and args.path):
        return emit_error("input", lang, as_json, "give at most one fixture file")

    given = args.path if args.path else (args.files[0] if args.files else None)
    try:
        root = Path(args.root) if args.root else ROOT
        if given is None:
            path = root / DEFAULT_FILE
        else:
            if "\0" in given:
                raise InputError("a file name cannot hold a NUL byte")
            candidate = Path(given)
            path = candidate if candidate.is_absolute() or args.root is None else root / candidate
        forbid_system_path(path)
        label = common.show(str(path), 300)
        text = common.decode(common.read_file(path, label), label)
        snapshot = evaluate(parse(text))
    except InputError as err:
        return emit_error("input", lang, as_json, str(err))
    except (OSError, ValueError, RecursionError, MemoryError) as err:
        return emit_error("input", lang, as_json, type(err).__name__)

    code = 1 if any(not f.warning for f in snapshot.findings) else 0
    if as_json:
        reports = {
            code_lang: [
                {
                    "category": f.category,
                    "code": f.code,
                    "detail": f.detail,
                    "warning": f.warning,
                    "message": tr(code_lang, f.code, detail=f.detail),
                }
                for f in snapshot.findings
            ]
            for code_lang in languages(lang)
        }
        print(
            json.dumps(
                {"ok": code == 0, "exit_code": code, "user": snapshot.user, "findings": reports},
                indent=2,
                ensure_ascii=False,
            )
        )
    else:
        print("\n\n".join(render(snapshot, code_lang) for code_lang in languages(lang)))
    return code


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.stderr.reconfigure(errors="backslashreplace")  # type: ignore[union-attr]
    sys.exit(main())
