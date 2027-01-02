# SPDX-License-Identifier: GPL-3.0-or-later
"""Find the encrypted home partition of a previous installation (#1194, first step).

Reads only recorded text: "lsblk -J -b" (with NAME, PATH, TYPE, SIZE, START,
FSTYPE, FSVER, LABEL, PARTLABEL, PARTTYPE, UUID, PARTUUID, RO, MOUNTPOINTS),
"cryptsetup luksDump" in the C locale, and optionally fstab and crypttab of
the previous system. It runs no program, opens no device and changes nothing.
A positive answer is only a suggestion: the person still has to unlock the
partition with the recovery key and confirm keeping it.

The installer survey (vilna_mcp_installer.machine.parse_lsblk) keeps only
whether a partition is mounted; this module needs the decrypted device below
it, so it keeps the whole tree and reuses the survey's filesystem and
encryption types and the names the installer gives to its partitions.
"""

from __future__ import annotations

import argparse
import json
import os
import posixpath
import re
import stat
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from vilna_mcp_installer import machine

from vilna_installer import encryption, engine

ENABLE_ENV = "VILNA_ENCRYPTED_HOME"
MAX_LSBLK_BYTES = 2 * 1024 * 1024
MAX_OTHER_BYTES = 256 * 1024
MAX_DEVICES = 4096
MAX_DEPTH = 16
MAX_DUMPS = 64
MAX_LINE_CHARS = 8192
MiB = 1 << 20
MIN_HOME = 64 * MiB
SUPPORTED_LUKS = frozenset({1, 2})
SUPPORTED_FS = machine.LINUX_FS - {"jfs", "reiserfs"}
SUPPORTED_CIPHERS = frozenset(
    {"aes-xts-plain64", "aes-xts-plain", "aes-cbc-essiv:sha256", "aes-cbc-plain64"}
)
HOME_LABELS = frozenset(
    {
        "home",
        "vilna-home",
        encryption.HOME_MAPPER,
        "luks-home",
        "luks_home",
        "encrypted-home",
        "home-encrypted",
        "домашні теки",
    }
)
SYSTEM_LABELS = frozenset({encryption.MAPPER, encryption.SWAP_MAPPER})
HARDWARE_TOKENS = frozenset({"systemd-tpm2", "systemd-fido2", "systemd-pkcs11", "clevis"})
ENCRYPTED = {k.lower(): v for k, v in machine.ENCRYPTED.items()}

# code -> (English, Ukrainian)
TEXTS: dict[str, tuple[str, str]] = {
    "keep": (
        "This encrypted partition is the home partition and can be kept without formatting.",
        "Цей зашифрований розділ — домашній, його можна залишити без форматування.",
    ),
    "cannot_keep": (
        "This encrypted partition cannot be confirmed as a home partition to keep.",
        "Не вдалося підтвердити, що цей зашифрований розділ можна зберегти як домашній.",
    ),
    "not_found": (
        "No encrypted home partition was found.",
        "Зашифрованого домашнього розділу не знайдено.",
    ),
    "ambiguous": (
        "Several devices may be the home partition; provide the previous fstab.",
        "Домашнім може бути кілька пристроїв; надайте попередній fstab.",
    ),
    "unresolved_home": (
        "The home entry of the previous system does not identify one encrypted device.",
        "Запис домашньої теки попередньої системи не вказує на один зашифрований пристрій.",
    ),
    "mount": ("It is mounted for home folders.", "Він змонтований для домашніх тек."),
    "fstab": (
        "The previous fstab mounts it for home folders.",
        "Попередній fstab монтує його для домашніх тек.",
    ),
    "crypttab": (
        "The previous crypttab names it as home.",
        "Попередній crypttab називає його домашнім.",
    ),
    "mapper": (
        "Its opened device has the name of a home partition.",
        "Його відкритий пристрій має назву домашнього розділу.",
    ),
    "label": (
        "Its label says that it is for home folders.",
        "Його мітка вказує на домашні теки.",
    ),
    "parttype": (
        "Its partition type is the home partition type.",
        "Тип цього розділу — домашній розділ.",
    ),
    "target_missing": (
        "The device for the new system was not specified.",
        "Не вказано пристрій для нової системи.",
    ),
    "target_overlap": (
        "It overlaps a device that the new installation will overwrite.",
        "Він перетинається з пристроєм, який нове встановлення перезапише.",
    ),
    "system": (
        "It also holds the previous system or swap.",
        "Він також містить попередню систему або розділ підкачки.",
    ),
    "not_partition": (
        "It is not a partition on a known disk.",
        "Це не розділ на відомому диску.",
    ),
    "not_luks": (
        "This kind of encryption is not supported; only LUKS is.",
        "Цей вид шифрування не підтримується; підтримується лише LUKS.",
    ),
    "dump_missing": (
        "The cryptsetup luksDump output for this partition is missing.",
        "Немає виводу cryptsetup luksDump для цього розділу.",
    ),
    "dump_mismatch": (
        "The LUKS header does not match this partition.",
        "Заголовок LUKS не відповідає цьому розділу.",
    ),
    "luks_version": ("This LUKS version is not supported.", "Ця версія LUKS не підтримується."),
    "luks1": (
        "It uses the older LUKS1 format; it can be kept as it is.",
        "Він використовує старіший формат LUKS1; його можна залишити як є.",
    ),
    "cipher": ("The encryption method is not supported.", "Метод шифрування не підтримується."),
    "reencrypt": (
        "The partition has several data segments or requires special handling, "
        "for example unfinished re-encryption.",
        "Розділ має кілька сегментів даних або потребує особливої обробки, "
        "наприклад незавершене перешифрування.",
    ),
    "no_keyslots": (
        "The partition has no usable key slot.",
        "У розділі немає придатного слота для ключа.",
    ),
    "hardware_only": (
        "Every key slot is bound to hardware; opening it with a recovery key is not known.",
        "Усі слоти ключів прив'язані до обладнання; невідомо, чи відкриє його ключ відновлення.",
    ),
    "closed": (
        "The partition is closed, so its filesystem is unknown. Open it read-only "
        "with the recovery key and check again.",
        "Розділ закритий, тому файлова система невідома. Відкрийте його лише для читання "
        "ключем відновлення та перевірте ще раз.",
    ),
    "filesystem": (
        "The filesystem inside is unknown or not supported.",
        "Файлова система всередині невідома або не підтримується.",
    ),
    "fs_conflict": (
        "The previous fstab records a different filesystem.",
        "Попередній fstab записує іншу файлову систему.",
    ),
    "layout": (
        "The opened partition has an unusual layout, for example LVM or nested encryption.",
        "Відкритий розділ має незвичну будову, наприклад LVM або вкладене шифрування.",
    ),
    "size": (
        "The size of the partition or of its contents is missing or not reasonable.",
        "Розмір розділу або його вмісту не вказано чи він неправдоподібний.",
    ),
    "read_only": (
        "The disk or the partition is read-only.",
        "Диск або розділ доступний лише для читання.",
    ),
    "shared": (
        "Another device has the same identifier, such as a cloned or multi-device filesystem.",
        "Інший пристрій має такий самий ідентифікатор, наприклад клон або файлова система "
        "на кількох пристроях.",
    ),
    "verify": (
        "Check that the recovery key opens it, and keep a backup of important files.",
        "Перевірте, що ключ відновлення відкриває його, "
        "і збережіть резервну копію важливих файлів.",
    ),
    "mounted_now": ("The partition is mounted now.", "Розділ зараз змонтовано."),
}


class InputError(ValueError):
    """The recorded input cannot be read or parsed."""


class DisabledError(RuntimeError):
    """The feature is switched off."""


@dataclass(eq=False)
class Node:
    name: str
    kind: str
    size: int | None
    fields: dict[str, str] = field(default_factory=dict)
    mounts: list[str] = field(default_factory=list)
    start: int | None = None
    used: int | None = None
    ro: bool = False
    parent: Node | None = None
    children: list[Node] = field(default_factory=list)

    def get(self, key: str) -> str:
        return self.fields.get(key, "")

    def walk(self) -> list[Node]:
        out = [self]
        for child in self.children:
            out.extend(child.walk())
        return out

    def ancestors(self) -> list[Node]:
        out: list[Node] = []
        p = self.parent
        while p is not None:
            out.append(p)
            p = p.parent
        return out

    @property
    def short(self) -> str:
        if self.name.startswith("/dev/mapper/"):
            return self.name[len("/dev/mapper/") :]
        return self.name[5:] if self.name.startswith("/dev/") else self.name

    @property
    def device(self) -> str:
        path = self.get("path")
        if path:
            return path
        if self.name.startswith("/dev/"):
            return self.name
        if self.kind in ("crypt", "lvm"):
            return f"/dev/mapper/{self.name}"
        return f"/dev/{self.name}"


@dataclass
class Luks:
    version: int
    uuid: str = ""
    label: str = ""
    header_device: str = ""
    offset: int | None = None
    length: int | None = None
    problems: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FstabEntry:
    source: str
    mount: str
    fstype: str


@dataclass(frozen=True)
class CrypttabEntry:
    name: str
    source: str
    options: frozenset[str]


def _add(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _has(items: Sequence[Node], node: Node) -> bool:
    return any(item is node for item in items)


def _check_text(text: str, what: str, limit: int = MAX_OTHER_BYTES) -> str:
    if not isinstance(text, str):
        raise InputError(f"{what}: expected text")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise InputError(f"{what}: not valid UTF-8 text") from None
    if size > limit:
        raise InputError(f"{what}: larger than {limit} bytes")
    if "\x00" in text:
        raise InputError(f"{what}: contains NUL characters")
    return text


def _lines(text: str, what: str) -> list[str]:
    out = _check_text(text, what).splitlines()
    if any(len(line) > MAX_LINE_CHARS for line in out):
        raise InputError(f"{what}: a line is too long")
    return out


def _number(value: Any) -> int | None:
    if type(value) is int:
        return value if 0 <= value < 1 << 64 else None
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        n = int(value)
        return n if n < 1 << 64 else None
    return None


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise InputError("lsblk: duplicate JSON key")
        out[key] = value
    return out


def _string(value: Any, key: str, limit: int = 1024) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise InputError(f"lsblk: invalid {key}")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise InputError(f"lsblk: invalid {key}") from None
    if "\x00" in value:
        raise InputError(f"lsblk: invalid {key}")
    return value


def parse_lsblk(text: str) -> list[Node]:
    """The whole tree of "lsblk -J -b", with the decrypted devices."""
    _check_text(text, "lsblk", MAX_LSBLK_BYTES)
    try:
        data = json.loads(text, object_pairs_hook=_pairs)
    except InputError:
        raise
    except (ValueError, RecursionError):
        raise InputError("lsblk: not valid JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("blockdevices"), list):
        raise InputError("lsblk: no list of block devices")
    count = 0

    def node(raw: Any, parent: Node | None, depth: int) -> Node:
        nonlocal count
        count += 1
        if depth > MAX_DEPTH or count > MAX_DEVICES:
            raise InputError("lsblk: too many or too deeply nested devices")
        if not isinstance(raw, dict):
            raise InputError("lsblk: a device is not an object")
        fields: dict[str, str] = {}
        for key in (
            "path",
            "fstype",
            "fsver",
            "label",
            "partlabel",
            "parttype",
            "uuid",
            "partuuid",
            "maj:min",
        ):
            if raw.get(key) is not None:
                fields[key] = _string(raw[key], key)
        name = _string(raw.get("name"), "name")
        kind = _string(raw.get("type"), "type")
        if not name or not kind:
            raise InputError("lsblk: a device has no valid name or type")
        listed = raw.get("mountpoints")
        if listed is None:
            listed = []
        if not isinstance(listed, list):
            raise InputError("lsblk: invalid mountpoints")
        mounts: list[str] = []
        for mp in [*listed, raw.get("mountpoint")]:
            if mp is None or mp == "":
                continue
            _add(mounts, _string(mp, "mountpoint", 4096))
        ro = raw.get("ro")
        if ro is None or ro in (False, 0, "0", "false"):
            read_only = False
        elif ro in (True, 1, "1", "true"):
            read_only = True
        else:
            raise InputError("lsblk: invalid ro")
        n = Node(
            name=name,
            kind=kind.lower(),
            size=_number(raw.get("size")),
            fields=fields,
            mounts=mounts,
            start=_number(raw.get("start")),
            used=_number(raw.get("fsused")),
            ro=read_only,
            parent=parent,
        )
        if raw.get("fsused") not in (None, "") and n.used is None:
            raise InputError("lsblk: invalid fsused; use -b for bytes")
        children = raw.get("children")
        if children is None:
            children = []
        if not isinstance(children, list):
            raise InputError("lsblk: invalid children")
        n.children = [node(c, n, depth + 1) for c in children]
        return n

    return [node(d, None, 1) for d in data["blockdevices"]]


def _aliases(n: Node) -> set[str]:
    out = {n.name, n.device, n.short}
    for key, tag, directory in (
        ("uuid", "UUID", "by-uuid"),
        ("partuuid", "PARTUUID", "by-partuuid"),
        ("label", "LABEL", "by-label"),
        ("partlabel", "PARTLABEL", "by-partlabel"),
    ):
        value = n.get(key)
        if value:
            out.add(f"{tag}={value}")
            encoded = "".join(
                chr(b) if chr(b).isascii() and chr(b).isalnum() else f"\\x{b:02x}"
                for b in value.encode("utf-8")
            )
            out.add(f"/dev/disk/{directory}/{encoded}")
            if re.fullmatch(r"[A-Za-z0-9._:+,-]+", value):
                out.add(f"/dev/disk/{directory}/{value}")
    if n.get("fstype").lower() == "crypto_luks" and n.get("uuid"):
        out.add(f"/dev/mapper/luks-{n.get('uuid')}")
    if n.kind == "part" and n.get("partuuid") and n.get("fstype").lower() == "crypto_luks":
        out.add(f"/dev/mapper/luks-{n.get('partuuid')}")
    return out


class Inventory:
    def __init__(self, tops: list[Node]):
        self.tops = tops
        self.nodes = [n for top in tops for n in top.walk()]
        self.index: dict[str, list[Node]] = {}
        for n in self.nodes:
            for alias in _aliases(n):
                self.index.setdefault(alias, []).append(n)

    def find(self, ref: str) -> list[Node]:
        key, sep, value = ref.partition("=")
        if sep and key in ("UUID", "PARTUUID", "LABEL", "PARTLABEL"):
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            if key in ("UUID", "PARTUUID"):
                return [
                    n
                    for n in self.nodes
                    if n.get(key.lower()) and n.get(key.lower()).lower() == value.lower()
                ]
            ref = f"{key}={value}"
        return list(self.index.get(ref, []))

    def one(self, ref: str, what: str) -> Node:
        found = self.find(ref)
        if len(found) != 1:
            raise InputError(f"{what}: the device is unknown or ambiguous")
        return found[0]


def _unescape(value: str) -> str:
    def decode(m: re.Match[str]) -> str:
        n = int(m.group(1), 8)
        return chr(n) if n <= 255 else m.group(0)

    return re.sub(r"\\([0-7]{3})", decode, value)


def parse_fstab(text: str) -> list[FstabEntry]:
    out = []
    for number, line in enumerate(_lines(text, "fstab"), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        f = s.split()
        if len(f) < 3:
            raise InputError(f"fstab: invalid line {number}")
        out.append(FstabEntry(_unescape(f[0]), _unescape(f[1]), f[2]))
    return out


def parse_crypttab(text: str) -> list[CrypttabEntry]:
    """Name, device and options; the key file field is not kept."""
    out = []
    for number, line in enumerate(_lines(text, "crypttab"), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        f = s.split()
        if len(f) < 2 or len(f) > 4:
            raise InputError(f"crypttab: invalid line {number}")
        options = frozenset(f[3].split(",")) if len(f) == 4 else frozenset()
        out.append(CrypttabEntry(f[0], f[1], options))
    return out


def _bytes_field(value: str | None, what: str) -> int:
    m = re.fullmatch(r"([0-9]{1,20})\s*\[bytes\]", value or "")
    n = _number(m.group(1)) if m else None
    if n is None:
        raise InputError(f"luksDump: invalid {what}")
    return n


def _put(target: dict[str, str], key: str, value: str) -> None:
    if key in target:
        raise InputError("luksDump: duplicate field")
    target[key] = value


def _check_uuid(value: str) -> None:
    if not re.fullmatch(r"[0-9A-Fa-f][0-9A-Fa-f-]{7,63}", value):
        raise InputError("luksDump: invalid UUID")


def parse_luksdump(text: str) -> Luks:
    """Plain text of "LC_ALL=C cryptsetup luksDump"; salts and digests are not kept."""
    lines = _lines(text, "luksDump")
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        raise InputError("luksDump: empty")
    first = lines[0].strip()
    header_device = ""
    if first.startswith("LUKS header information for "):
        header_device = first[len("LUKS header information for ") :].strip()
    elif first != "LUKS header information":
        raise InputError("luksDump: no LUKS header")
    body = lines[1:]
    if any(line.strip().startswith("LUKS header information") for line in body):
        raise InputError("luksDump: more than one header")

    header: dict[str, str] = {}
    versions = [m.group(1) for line in body if (m := re.fullmatch(r"Version:\s*(\S+)\s*", line))]
    if len(versions) != 1 or not re.fullmatch(r"[0-9]{1,4}", versions[0]):
        raise InputError("luksDump: no single version")
    version = int(versions[0])
    if version not in SUPPORTED_LUKS:
        return Luks(version=version, header_device=header_device, problems=["luks_version"])

    if version == 1:
        slots: dict[str, str] = {}
        wanted = {"Cipher name", "Cipher mode", "Payload offset", "UUID"}
        for line in body:
            if not line.strip():
                continue
            slot = re.fullmatch(r"Key Slot ([0-9]+):\s*(\S+)\s*", line)
            if slot:
                _put(slots, slot.group(1), slot.group(2))
                if not 0 <= int(slot.group(1)) <= 7 or slot.group(2) not in (
                    "ENABLED",
                    "DISABLED",
                ):
                    raise InputError("luksDump: invalid LUKS1 key slot")
                continue
            if not slots and not line[0].isspace():
                m = re.match(r"([^:]+):\s*(.*)", line)
                if m and m.group(1) in wanted:
                    _put(header, m.group(1), m.group(2).strip())
        if not wanted <= header.keys():
            raise InputError("luksDump: incomplete LUKS1 header")
        payload = _number(header["Payload offset"])
        if payload is None:
            raise InputError("luksDump: invalid payload offset")
        out = Luks(
            version=1, uuid=header["UUID"], header_device=header_device, offset=payload * 512
        )
        if f"{header['Cipher name']}-{header['Cipher mode']}" not in SUPPORTED_CIPHERS:
            out.problems.append("cipher")
        if "ENABLED" not in slots.values():
            out.problems.append("no_keyslots")
        _check_uuid(out.uuid)
        return out

    sections: dict[str, dict[str, dict[str, str]]] = {}
    section = ""
    entry: dict[str, str] | None = None
    kept = {
        "offset",
        "length",
        "cipher",
        "Priority",
        "PBKDF",
        "Digest ID",
        "Keyslot",
        "Keyslots",
    }
    for line in body:
        if not line.strip():
            continue
        if not line[0].isspace():
            s = line.strip()
            if s.endswith(":") and ":" not in s[:-1]:
                section = s[:-1]
                if section in sections:
                    raise InputError("luksDump: duplicate section")
                sections[section] = {}
                entry = None
                continue
            if section:
                raise InputError("luksDump: unexpected line")
            m2 = re.match(r"([^:]+):\s*(.*)", line)
            if not m2:
                raise InputError("luksDump: unexpected line")
            _put(header, m2.group(1).strip(), m2.group(2).strip())
            continue
        if not section:
            continue  # continuation of a header requirement
        indent = len(line) - len(line.lstrip(" "))
        s = line.strip()
        item = re.fullmatch(r"([0-9]+):\s*(\S+)", s)
        if indent == 2 and item:
            if item.group(1) in sections[section]:
                raise InputError("luksDump: duplicate entry")
            entry = {"type": item.group(2)}
            sections[section][item.group(1)] = entry
        elif entry is not None and indent > 2:
            m3 = re.match(r"([^:]+):\s*(.*)", s)
            if m3 and section in ("Data segments", "Keyslots", "Tokens"):
                key = m3.group(1).strip()
                if key in kept:
                    _put(entry, key, m3.group(2).strip())

    if "UUID" not in header or "Data segments" not in sections or "Keyslots" not in sections:
        raise InputError("luksDump: incomplete LUKS2 header")
    _check_uuid(header["UUID"])
    label = header.get("Label", "")
    out = Luks(
        version=2,
        uuid=header["UUID"],
        label="" if label == "(no label)" else label,
        header_device=header_device,
    )
    segments = sections["Data segments"]
    if not segments:
        raise InputError("luksDump: no data segment")
    first_segment = next(iter(segments.values()))
    out.offset = _bytes_field(first_segment.get("offset"), "data offset")
    length = first_segment.get("length")
    if length != "(whole device)":
        out.length = _bytes_field(length, "data length")
    if len(segments) != 1 or "Requirements" in header:
        out.problems.append("reencrypt")
    if any(
        seg["type"] != "crypt" or seg.get("cipher") not in SUPPORTED_CIPHERS
        for seg in segments.values()
    ):
        out.problems.append("cipher")

    usable: set[str] = set()
    for sid, data in sections["Keyslots"].items():
        digest = data.get("Digest ID")
        if (
            data["type"] in ("luks1", "luks2")
            and data.get("PBKDF") in ("pbkdf2", "argon2i", "argon2id")
            and digest is not None
            and re.fullmatch(r"[0-9]+", digest)
            and data.get("Priority", "normal") != "ignore"
        ):
            digests = sections.get("Digests")
            if digests is None or digest in digests:
                usable.add(sid)
    if not usable:
        out.problems.append("no_keyslots")
    else:
        bound: set[str] = set()
        for token in sections.get("Tokens", {}).values():
            if token["type"] in HARDWARE_TOKENS:
                for key in ("Keyslot", "Keyslots"):
                    bound.update(re.findall(r"[0-9]+", token.get(key, "")))
        if usable <= bound:
            out.problems.append("hardware_only")
    return out


def _encrypted(n: Node) -> bool:
    return n.get("fstype").lower() in ENCRYPTED


def _container(n: Node) -> Node | None:
    """The outermost encrypted device at or above n."""
    found = [x for x in [n, *n.ancestors()] if _encrypted(x)]
    return found[-1] if found else None


def _role(mount: str, *, live: bool = False) -> str | None:
    """What a mount point says about its device: home, system or swap."""
    if mount == "[SWAP]":
        return "swap"
    if not mount.startswith("/"):
        return None
    p = posixpath.normpath(mount)
    if p.startswith("//"):
        p = "/" + p.lstrip("/")
    candidates = [p]
    if live and p == "/sysroot":
        candidates.append("/")
    if live:
        for prefix in ("/sysroot", "/mnt"):
            if p.startswith(prefix + "/"):
                rest = p[len(prefix) :]
                candidates.append(rest)
                if prefix == "/mnt":
                    m = re.fullmatch(r"/[^/]+(/.*)", rest)
                    if m:
                        candidates.append(m.group(1))
    roles = []
    for c in candidates:
        if c in ("/home", "/var/home"):
            roles.append("home")
        elif c in ("/", "/usr", "/etc", "/boot", "/boot/efi"):
            roles.append("system")
    if "system" in roles:
        return "system"
    return roles[0] if roles else None


def _is_home_name(value: str) -> bool:
    return value.strip().casefold() in HOME_LABELS


def _same(a: Node, b: Node) -> bool:
    if a is b or a.device == b.device or a.short == b.short:
        return True
    if a.get("maj:min") and a.get("maj:min") == b.get("maj:min"):
        return True
    return bool(a.get("partuuid") and a.get("partuuid").lower() == b.get("partuuid").lower())


def _extent(n: Node) -> Node:
    """The partition (or disk) that carries a mapped device."""
    for current in [n, *n.ancestors()]:
        if current.kind in ("part", "disk"):
            return current
    return n


def _ranges_overlap(a: Node, b: Node) -> bool:
    a, b = _extent(a), _extent(b)
    if a.kind != "part" or b.kind != "part":
        return False
    da = [x for x in a.ancestors() if x.kind == "disk"]
    db = [x for x in b.ancestors() if x.kind == "disk"]
    if not da or not db or not _same(da[0], db[0]):
        return False
    if a.start is None or b.start is None or not a.size or not b.size:
        return False
    a0, b0 = a.start * machine.SECTOR, b.start * machine.SECTOR
    return a0 < b0 + b.size and b0 < a0 + a.size


def _overlaps(a: Node, b: Node) -> bool:
    """Whether overwriting b would also overwrite a, or the other way round."""
    if any(_same(x, y) for x in a.walk() for y in [*b.walk(), *b.ancestors()]):
        return True
    if any(_same(x, y) for x in a.ancestors() for y in b.walk()):
        return True
    return _ranges_overlap(a, b)


@dataclass
class Result:
    status: str  # found, not_found, ambiguous, unresolved_home
    partition: str | None = None
    can_keep: bool = False
    luks_version: int | None = None
    filesystem: str | None = None
    size: int | None = None
    evidence: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    candidates: list[str] = field(default_factory=list)

    def messages(self, lang: str = "en") -> list[str]:
        if lang not in ("en", "uk"):
            raise ValueError("language must be en or uk")
        i = 0 if lang == "en" else 1
        if self.status == "found":
            codes = ["keep" if self.can_keep else "cannot_keep"]
        else:
            codes = [self.status]
        codes += [*self.evidence, *self.problems, *self.warnings]
        return [TEXTS[c][i] for c in codes]

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "partition": self.partition,
            "can_keep": self.can_keep,
            "luks_version": self.luks_version,
            "filesystem": self.filesystem,
            "size": self.size,
            "evidence": self.evidence,
            "problems": self.problems,
            "warnings": self.warnings,
            "candidates": self.candidates,
            "messages": {"en": self.messages("en"), "uk": self.messages("uk")},
        }


def enabled(env: Mapping[str, str] | None = None) -> bool:
    return (os.environ if env is None else env).get(ENABLE_ENV) == "1"


def analyze(
    lsblk: str,
    dumps: Mapping[str, str] | None = None,
    *,
    target_root: str | None = None,
    overwrite: Sequence[str] = (),
    fstab: str | None = None,
    crypttab: str | None = None,
    enable: bool = False,
    env: Mapping[str, str] | None = None,
) -> Result:
    """Identify the encrypted home partition and say whether it can be kept.

    "dumps" maps a device reference to its luksDump text. "overwrite" names
    other devices that the installation will erase.
    """
    if not (enable or enabled(env)):
        raise DisabledError(f"switched off; set {ENABLE_ENV}=1 or use --enable")
    inv = Inventory(parse_lsblk(lsblk))
    mounts = parse_fstab(fstab) if fstab is not None else []
    crypts = parse_crypttab(crypttab) if crypttab is not None else []
    dumps = dumps or {}
    if len(dumps) > MAX_DUMPS or len(overwrite) > MAX_DEVICES:
        raise InputError("too many devices given")

    parsed: dict[int, Luks] = {}
    for ref, text in dumps.items():
        n = inv.one(ref, "luksDump")
        attached = _container(n)
        if attached is None or (
            n is not attached and not (n.parent is attached and n.kind == "crypt")
        ):
            raise InputError("luksDump: the device is not an encrypted device")
        if id(attached) in parsed:
            raise InputError("luksDump: two dumps for one device")
        parsed[id(attached)] = parse_luksdump(text)

    targets: list[Node] = []
    if target_root is not None:
        targets.append(inv.one(target_root, "target root"))
    targets.extend(inv.one(ref, "overwrite") for ref in overwrite)

    mapper_names: dict[str, list[Node]] = {}
    crypt_for: dict[int, list[CrypttabEntry]] = {}
    for entry in crypts:
        found = inv.find(entry.source)
        mapper_names.setdefault(entry.name, []).extend(found)
        for n in found:
            c0 = _container(n)
            if c0 is not None and entry not in crypt_for.get(id(c0), []):
                crypt_for.setdefault(id(c0), []).append(entry)

    def recorded(e: FstabEntry) -> list[Node]:
        """The devices of an fstab line; a closed mapper is found through crypttab."""
        found = inv.find(e.source)
        if e.source.startswith("/dev/mapper/"):
            for n in mapper_names.get(e.source[len("/dev/mapper/") :], []):
                # lsblk names the opened mapper after the crypttab entry. If the
                # closed container is the source, it stands for that mapper.
                c1 = _container(n)
                if not any(_container(x) is c1 and c1 is not None for x in found) and not _has(
                    found, n
                ):
                    found.append(n)
        return found

    containers = [
        n for n in inv.nodes if _encrypted(n) and not any(_encrypted(a) for a in n.ancestors())
    ]
    evidence: dict[int, list[str]] = {id(c): [] for c in containers}

    strong: list[Node] = []
    strong_plain = False
    unresolved = False

    def strong_node(n: Node, why: str) -> None:
        nonlocal strong_plain
        c2 = _container(n)
        if c2 is None:
            strong_plain = True
        else:
            _add(evidence[id(c2)], why)
            if not _has(strong, c2):
                strong.append(c2)

    for e in mounts:
        if _role(e.mount) == "home":
            found = recorded(e)
            owner_ids: set[int] = set()
            for n in found:
                owner = _container(n)
                owner_ids.add(id(owner) if owner is not None else id(n))
            if not found or len(owner_ids) > 1:
                unresolved = True
            else:
                strong_node(found[0], "fstab")
    for c in containers:
        if any(_role(mp, live=True) == "home" for n in c.walk() for mp in n.mounts):
            strong_node(c, "mount")

    system: set[int] = set()
    for c in containers:
        tree = c.walk()
        roles = {_role(mp, live=True) for n in tree for mp in n.mounts}
        for e in mounts:
            if any(_has(tree, x) for x in recorded(e)):
                roles.add("swap" if e.fstype == "swap" else _role(e.mount))
        if roles & {"system", "swap"} or any(n.get("fstype") == "swap" for n in tree):
            system.add(id(c))
        if any(n.short in SYSTEM_LABELS for n in tree if n.kind == "crypt"):
            system.add(id(c))
        if c.get("parttype").lower() in (
            engine.ROOT_TYPE,
            "b921b045-1df0-41c3-af44-4c6f280d3fae",
            engine.SWAP_TYPE,
        ):
            system.add(id(c))
        for entry in crypt_for.get(id(c), []):
            names = {o.split("=", 1)[0] for o in entry.options}
            if entry.name in SYSTEM_LABELS or names & {"swap", "plain", "tcrypt"}:
                system.add(id(c))
            if _is_home_name(entry.name):
                _add(evidence[id(c)], "crypttab")

        for n in tree:
            if n.kind == "crypt" and _is_home_name(n.short):
                _add(evidence[id(c)], "mapper")
            if _is_home_name(n.get("label")) or _is_home_name(n.get("partlabel")):
                _add(evidence[id(c)], "label")
        d = parsed.get(id(c))
        if d is not None and _is_home_name(d.label):
            _add(evidence[id(c)], "label")
        if c.get("parttype").lower() in (engine.HOME_TYPE, encryption.NEW_HOME_TYPE):
            _add(evidence[id(c)], "parttype")

    if unresolved:
        return Result("unresolved_home", candidates=[c.device for c in strong])
    if strong_plain:
        if strong:
            return Result("ambiguous", candidates=[c.device for c in strong])
        return Result("unresolved_home")
    if strong:
        chosen = strong
    else:
        chosen = [c for c in containers if evidence[id(c)]]
        # A system or swap volume with a stray home label does not compete with a
        # separate home partition; alone it is still reported, with the reason.
        separate = [c for c in chosen if id(c) not in system]
        if separate:
            chosen = separate
    if not chosen:
        return Result("not_found")
    if len(chosen) > 1:
        return Result("ambiguous", candidates=[c.device for c in chosen])

    c = chosen[0]
    tree = c.walk()
    problems: list[str] = []
    warnings: list[str] = []

    def problem(code: str) -> None:
        _add(problems, code)

    if target_root is None:
        problem("target_missing")
    if any(_overlaps(c, t) for t in targets):
        problem("target_overlap")
    if id(c) in system:
        problem("system")

    disk = next((a for a in c.ancestors() if a.kind == "disk"), None)
    if c.kind != "part" or disk is None:
        problem("not_partition")
    if ENCRYPTED.get(c.get("fstype").lower()) != "luks":
        problem("not_luks")

    # A filesystem on another device with the same UUID is a clone or spans
    # several devices; overwriting that other device could damage this one too.
    ids = {v.lower() for n in tree for v in (n.get("uuid"), n.get("partuuid")) if v}
    for other in inv.nodes:
        if _has(tree, other):
            continue
        other_ids = {v.lower() for v in (other.get("uuid"), other.get("partuuid")) if v}
        if ids & other_ids or any(_same(n, other) for n in tree):
            problem("shared")

    # The decrypted device may be read-only only because the live system opened
    # it with --read-only for this check; the partition and the disk decide.
    if any(n.ro for n in [c, *c.ancestors()]):
        problem("read_only")

    dump = parsed.get(id(c))
    luks_version = None
    offset = 0
    if dump is None:
        problem("dump_missing")
    else:
        luks_version = dump.version
        for code in dump.problems:
            problem(code)
        if dump.version in SUPPORTED_LUKS:
            if not c.get("uuid") or dump.uuid.lower() != c.get("uuid").lower():
                problem("dump_mismatch")
            if c.get("fsver") and c.get("fsver") != str(dump.version):
                problem("dump_mismatch")
        if dump.header_device:
            found = inv.find(dump.header_device)
            if len(found) != 1 or not _has(tree, found[0]):
                problem("dump_mismatch")
        if dump.version == 1:
            _add(warnings, "luks1")
        offset = dump.offset or 0

    size = c.size
    if size is None or size < MIN_HOME or size % machine.SECTOR:
        problem("size")
    else:
        if offset >= size:
            problem("size")
        for a in c.ancestors():
            if a.size is None or size > a.size:
                problem("size")
        if (
            c.parent is not None
            and c.parent.kind == "disk"
            and c.parent.size is not None
            and c.start is not None
            and c.start * machine.SECTOR + size > c.parent.size
        ):
            problem("size")
        if (
            dump is not None
            and dump.length is not None
            and (dump.length <= 0 or offset + dump.length > size)
        ):
            problem("size")
        for other in inv.nodes:
            if (
                c.kind == "part"
                and other.kind == "part"
                and not _has([*tree, *c.ancestors()], other)
                and _ranges_overlap(c, other)
            ):
                problem("size")

    filesystem = None
    if not c.children:
        problem("closed")
    elif len(c.children) != 1 or c.children[0].kind != "crypt":
        problem("layout")
    else:
        inner = c.children[0]
        if inner.children:
            problem("layout")
        filesystem = inner.get("fstype") or None
        if filesystem not in SUPPORTED_FS:
            problem("filesystem")
        if inner.size is None or inner.size <= 0:
            problem("size")
        elif size is not None:
            if inner.size > size - offset:
                problem("size")
            if inner.used is not None and inner.used > inner.size:
                problem("size")

    for e in mounts:
        if (
            _role(e.mount) == "home"
            and filesystem is not None
            and e.fstype not in ("auto", filesystem)
            and any(_has(tree, x) for x in recorded(e))
        ):
            problem("fs_conflict")

    if any(n.mounts for n in tree):
        _add(warnings, "mounted_now")
    _add(warnings, "verify")
    return Result(
        status="found",
        partition=c.device,
        can_keep=not problems,
        luks_version=luks_version,
        filesystem=filesystem,
        size=size,
        evidence=evidence[id(c)],
        problems=problems,
        warnings=warnings,
        candidates=[c.device],
    )


def read_recorded(path: str, limit: int = MAX_OTHER_BYTES) -> str:
    """Read a recorded regular file; never a device, a link or a FIFO."""
    absolute = os.path.abspath(path)
    resolved = os.path.join(os.path.realpath(os.path.dirname(absolute)), os.path.basename(absolute))
    for p in (absolute, resolved):
        if any(p == d or p.startswith(d + "/") for d in ("/dev", "/proc", "/sys")):
            raise InputError("only recorded files are read, not devices or system files")
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:
        raise InputError("cannot open the recorded file") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("the input is not a regular file")
        if st.st_size > limit:
            raise InputError(f"the input is larger than {limit} bytes")
        chunks: list[bytes] = []
        total = 0
        while total <= limit:
            chunk = os.read(fd, min(65536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError:
        raise InputError("cannot read the recorded file") from None
    finally:
        os.close(fd)
    if total > limit:
        raise InputError(f"the input is larger than {limit} bytes")
    try:
        text = b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("the input is not UTF-8") from None
    return _check_text(text, "input", limit)


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="python -m vilna_installer.encrypted_home",
        description="Read recorded lsblk and luksDump output and find the encrypted home "
        "partition. Nothing on any disk is changed.",
        allow_abbrev=False,
    )
    p.add_argument("--enable", action="store_true", help=f"run even without {ENABLE_ENV}=1")
    p.add_argument("--lsblk", required=True, metavar="FILE", help="recorded lsblk -J -b")
    p.add_argument(
        "--luks",
        nargs=2,
        action="append",
        default=[],
        metavar=("DEVICE", "FILE"),
        help="recorded cryptsetup luksDump of DEVICE; repeat for each device",
    )
    p.add_argument("--target-root", metavar="DEVICE", help="device that will hold the new system")
    p.add_argument(
        "--overwrite",
        action="append",
        default=[],
        metavar="DEVICE",
        help="another device the installation will overwrite",
    )
    p.add_argument("--fstab", metavar="FILE", help="fstab of the previous system")
    p.add_argument("--crypttab", metavar="FILE", help="crypttab of the previous system")
    p.add_argument("--lang", choices=("en", "uk", "both"), default="en")
    p.add_argument("--json", action="store_true", help="print JSON with both languages")
    return p


def _shown(value: str) -> str:
    return "".join(ch if ch.isprintable() else " " for ch in value)[:300]


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    on = "--enable" in args_list or enabled(env)
    if not on and not any(a in ("-h", "--help") for a in args_list):
        print(f"switched off; set {ENABLE_ENV}=1 or use --enable", file=sys.stderr)
        return 2
    try:
        args = parser.parse_args(args_list)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    try:
        if len(args.luks) > MAX_DUMPS:
            raise InputError("too many LUKS dumps")
        lsblk = read_recorded(args.lsblk, MAX_LSBLK_BYTES)
        dumps: dict[str, str] = {}
        for ref, path in args.luks:
            if ref in dumps:
                raise InputError("luksDump: two dumps for one device")
            dumps[ref] = read_recorded(path)
        result = analyze(
            lsblk,
            dumps,
            target_root=args.target_root,
            overwrite=args.overwrite,
            fstab=read_recorded(args.fstab) if args.fstab is not None else None,
            crypttab=read_recorded(args.crypttab) if args.crypttab is not None else None,
            enable=args.enable,
            env=env,
        )
    except InputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result.as_dict(), ensure_ascii=True, indent=2))
    else:
        for device in result.candidates:
            print(_shown(device))
        for lang in ("en", "uk") if args.lang == "both" else (args.lang,):
            for message in result.messages(lang):
                print(f"- {message}")
    return 0 if result.can_keep else 1


if __name__ == "__main__":
    sys.exit(main())
