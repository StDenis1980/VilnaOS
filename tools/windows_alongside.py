#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tell from recorded lsblk and blkid output whether Windows is installed alongside,
and give plain advice about the hardware clock and the boot menu (D374, issue #510).

Reads recorded output of "lsblk -J" (--lsblk FILE) and, optionally, of "blkid" or
"blkid -o export" (--blkid FILE). It answers whether an internal disk holds an
installed Windows, how sure that answer is, and what it means for the clock
(Windows keeps the hardware clock in local time, Linux usually in UTC) and for
the boot menu (Windows on another EFI partition is not listed by systemd-boot).
The advice is printed in Ukrainian, English or Spanish.

Relation to other tools: tools/dualboot_report.py (D217, same issue #510) reads
efibootmgr, bootctl, lsblk and timedatectl and reports the boot menu and the RTC
setting as they are recorded; tools/drive_report.py (D306) judges whether a drive
may be overwritten; mcp/installer/machine.py surveys disks for the installer and
marks partitions that belong to Windows. This tool answers a narrower question
from lsblk and blkid alone, and reuses the lsblk and blkid readers of
drive_report.py and the Windows partition rules of machine.py instead of
parsing again.

Strictly read-only: it never runs lsblk or blkid, never opens a block device,
never mounts anything, never changes disks, firmware or the clock, needs no root
and uses no network. Input files are untrusted: only regular files are read.

The output names disks only as "disk 1", "disk 2" in the order lsblk lists them.
It never prints device names, paths, labels, serial numbers, UUIDs or models.

Switched off by default: it runs only with VILNA_WINDOWS_ALONGSIDE=1 or --enable.
Exit codes: 0 Windows is not installed alongside (or only a leftover recovery
partition was found); 1 Windows is installed alongside, or no internal disk
could be seen; 2 switched off, wrong call, or the input cannot
be read or parsed.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import drive_report as dr  # noqa: E402

ENABLE_ENV = "VILNA_WINDOWS_ALONGSIDE"
VERSION = 1
LANGUAGES = ("uk", "en", "es")

# MBR partition types used by Windows.
MBR_HIDDEN_NTFS = frozenset({"0x17", "0x27", "17", "27"})
MBR_RECOVERY = frozenset({"0x27", "27"})
# A legacy "System Reserved" partition is small (100-500 MiB); allow some slack.
SMALL_BOOT_MAX = 1024**3
# Below this an NTFS partition is not taken for a Windows system volume.
SYSTEM_MIN = 10 * 1024**3
NOT_DISKS = frozenset({"loop", "rom", "ram"})

# blkid names the partition type PART_ENTRY_TYPE; drive_report.enrich does not copy it.
PARTTYPE_TAGS = ("PART_ENTRY_TYPE", "PARTTYPE")


@dataclass
class Part:
    number: int
    role: str  # efi | msr | recovery | bitlocker | ntfs | linux | other
    size: int | None
    mbr_type: str | None = None


@dataclass
class DiskView:
    index: int
    external: bool
    table: str | None
    parts: list[Part] = field(default_factory=list)
    verdict: str = "none"  # windows | recovery_only | none | external
    reasons: list[str] = field(default_factory=list)
    whole_disk_fs: str | None = None


@dataclass
class Report:
    status: str  # yes | recovery_only | no | unknown
    confidence: str  # high | medium | low
    disks: list[DiskView]
    linux_seen: bool
    esp_count: int
    windows_disks: list[int]
    separate_esp: bool
    legacy: bool
    bitlocker: bool


def _norm_type(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    if v.startswith("0x"):
        try:
            return hex(int(v, 16))
        except ValueError:
            return v
    if len(v) <= 2 and all(c in "0123456789abcdef" for c in v):
        return hex(int(v, 16))
    return v.strip("{}")


def fill_parttypes(tops: Sequence[dr.Node], tags: Mapping[str, Mapping[str, str]]) -> None:
    """Take the partition type from blkid when lsblk did not print PARTTYPE."""
    for top in tops:
        for n in top.walk():
            t = tags.get(dr.dev_key(n.name))
            if not t or n.parttype:
                continue
            for tag in PARTTYPE_TAGS:
                val = t.get(tag)
                if val:
                    n.parttype = dr.shown(val).lower()
                    break


def _is_external(d: dr.Node) -> bool:
    if d.rm is True or d.hotplug is True:
        return True
    return (d.tran or "") in dr.EXTERNAL_TRAN


def _role(n: dr.Node) -> str:
    pt = _norm_type(n.parttype) or ""
    fs = (n.fstype or "").lower()
    sec = (n.sec_type or "").lower()
    if pt == dr.ESP_GUID or pt in dr.ESP_MBR or dr.is_esp(n):
        return "efi"
    if pt == dr.MSR_GUID:
        return "msr"
    if pt == dr.WIN_RECOVERY_GUID or pt in MBR_RECOVERY:
        return "recovery"
    if fs in dr.BITLOCKER_FS or sec in dr.BITLOCKER_FS:
        return "bitlocker"
    if fs == "ntfs" or pt in MBR_HIDDEN_NTFS:
        return "ntfs"
    if fs in dr.LINUX_FS or fs in dr.LUKS_FS or fs in dr.LVM_FS:
        return "linux"
    return "other"


def _parts(d: dr.Node) -> list[Part]:
    out: list[Part] = []
    for n in d.walk()[1:]:
        if n.kind != "part":
            continue
        pt = _norm_type(n.parttype)
        out.append(
            Part(
                number=len(out) + 1,
                role=_role(n),
                size=n.size,
                mbr_type=pt if pt and pt.startswith("0x") else None,
            )
        )
    return out


def classify(d: DiskView) -> None:
    """Decide for one disk whether it holds an installed Windows."""
    if d.external:
        d.verdict = "external"
        d.reasons.append("external")
        return
    roles = [p.role for p in d.parts]
    ntfs = [p for p in d.parts if p.role == "ntfs"]
    big_ntfs = [p for p in ntfs if p.size is None or p.size >= SYSTEM_MIN]
    small_ntfs = [p for p in ntfs if p.size is not None and p.size < SMALL_BOOT_MAX]
    has_msr = "msr" in roles
    has_rec = "recovery" in roles
    has_bit = "bitlocker" in roles
    has_efi = "efi" in roles
    mbr = d.table == "dos" or any(p.mbr_type for p in d.parts)

    if has_msr:
        d.reasons.append("msr")
    if has_bit:
        d.reasons.append("bitlocker")
    if has_rec and (ntfs or has_bit or has_msr):
        d.reasons.append("recovery_with_system")
    if mbr and small_ntfs and big_ntfs and not has_efi:
        d.reasons.append("legacy_reserved_with_ntfs")
    if d.reasons:
        d.verdict = "windows"
        return
    if has_rec:
        d.verdict = "recovery_only"
        d.reasons.append("recovery_only")
        return
    if big_ntfs or has_bit or ntfs:
        # NTFS alone is also a plain data disk: not counted as Windows.
        d.reasons.append("ntfs_without_windows_layout")
    d.verdict = "none"


def analyse(tops: Sequence[dr.Node]) -> Report:
    disks: list[DiskView] = []
    for top in tops:
        if top.kind in NOT_DISKS or top.kind not in ("disk", ""):
            continue
        if top.name.startswith(("loop", "zram", "ram", "sr")):
            continue
        view = DiskView(
            index=len(disks) + 1,
            external=_is_external(top),
            table=(top.pttype or None),
            parts=_parts(top),
            whole_disk_fs=(top.fstype or None) if not top.children else None,
        )
        if view.whole_disk_fs == "ntfs" and not view.external:
            view.parts.append(Part(1, "ntfs", top.size))
        classify(view)
        disks.append(view)

    internal = [d for d in disks if not d.external]
    windows = [d for d in internal if d.verdict == "windows"]
    recovery = [d for d in internal if d.verdict == "recovery_only"]
    linux_seen = any(p.role == "linux" for d in internal for p in d.parts)
    esp_disks = {d.index for d in internal if any(p.role == "efi" for p in d.parts)}
    esp_count = sum(1 for d in internal for p in d.parts if p.role == "efi")

    if windows:
        status = "yes"
        strong = any(
            r in ("msr", "bitlocker", "recovery_with_system", "legacy_reserved_with_ntfs")
            for d in windows
            for r in d.reasons
        )
        confidence = "high" if strong else "medium"
        chosen = windows
    elif recovery:
        status, confidence, chosen = "recovery_only", "medium", recovery
    elif internal:
        status, confidence, chosen = "no", "medium", []
    else:
        status, confidence, chosen = "unknown", "low", []

    win_idx = [d.index for d in windows]
    separate = bool(windows) and (
        esp_count > 1 or any(i not in esp_disks and esp_disks for i in win_idx)
    )
    legacy = any(d.table == "dos" or any(p.mbr_type for p in d.parts) for d in chosen) and not any(
        p.role == "efi" for d in chosen for p in d.parts
    )
    bitlocker = any(p.role == "bitlocker" for d in chosen for p in d.parts)
    return Report(
        status=status,
        confidence=confidence,
        disks=disks,
        linux_seen=linux_seen,
        esp_count=esp_count,
        windows_disks=win_idx,
        separate_esp=separate,
        legacy=legacy,
        bitlocker=bitlocker,
    )


# --- texts -------------------------------------------------------------------------------

T: dict[str, dict[str, str]] = {
    "title": {
        "uk": "Windows поруч: звіт за записаним виводом lsblk і blkid (лише читання)",
        "en": "Windows alongside: report from recorded lsblk and blkid output (read-only)",
        "es": "Windows al lado: informe según la salida guardada de lsblk y blkid (solo lectura)",
    },
    "yes": {
        "uk": "Так, на внутрішньому диску є встановлена Windows.",
        "en": "Yes, an internal disk holds an installed Windows.",
        "es": "Sí, un disco interno tiene Windows instalado.",
    },
    "recovery_only": {
        "uk": "Ні: знайдено лише розділ відновлення Windows, самої Windows поруч не видно.",
        "en": "No: only a Windows recovery partition was found; Windows itself is not seen.",
        "es": "No: solo se encontró una partición de recuperación de Windows; no se ve Windows.",
    },
    "no": {
        "uk": "Ні, встановленої Windows на внутрішніх дисках не видно.",
        "en": "No, no installed Windows is seen on the internal disks.",
        "es": "No, no se ve Windows instalado en los discos internos.",
    },
    "unknown": {
        "uk": "Невідомо: у виводі немає жодного внутрішнього диска.",
        "en": "Unknown: the output lists no internal disk.",
        "es": "Desconocido: la salida no muestra ningún disco interno.",
    },
    "confidence": {"uk": "Впевненість", "en": "Confidence", "es": "Confianza"},
    "high": {"uk": "висока", "en": "high", "es": "alta"},
    "medium": {"uk": "середня", "en": "medium", "es": "media"},
    "low": {"uk": "низька", "en": "low", "es": "baja"},
    "disk": {"uk": "Диск", "en": "Disk", "es": "Disco"},
    "external": {
        "uk": "зовнішній або знімний, не враховується",
        "en": "external or removable, not counted",
        "es": "externo o extraíble, no se tiene en cuenta",
    },
    "d_windows": {"uk": "ознаки Windows", "en": "signs of Windows", "es": "señales de Windows"},
    "d_recovery_only": {
        "uk": "лише розділ відновлення",
        "en": "only a recovery partition",
        "es": "solo una partición de recuperación",
    },
    "d_none": {
        "uk": "без ознак Windows",
        "en": "no signs of Windows",
        "es": "sin señales de Windows",
    },
    "linux_yes": {
        "uk": "Linux на внутрішньому диску: так.",
        "en": "Linux on an internal disk: yes.",
        "es": "Linux en un disco interno: sí.",
    },
    "linux_no": {
        "uk": "Linux на внутрішньому диску: не видно (можливо, його ще не встановлено).",
        "en": "Linux on an internal disk: not seen (it may not be installed yet).",
        "es": "Linux en un disco interno: no se ve (puede que aún no esté instalado).",
    },
    "clock_title": {"uk": "Годинник", "en": "Clock", "es": "Reloj"},
    "clock_win": {
        "uk": (
            "Windows зазвичай вважає, що апаратний годинник іде за місцевим часом, а Linux "
            "зазвичай тримає його в UTC. Тоді після переходу між системами час може зсунутися на "
            "різницю часового поясу. Щоб цього не було, є два шляхи: сказати Linux вважати "
            "годинник місцевим (timedatectl set-local-rtc 1) або сказати Windows "
            "тримати його в UTC (запис реєстру RealTimeIsUniversal). Цей звіт нічого не змінює."
        ),
        "en": (
            "Windows usually assumes the hardware clock runs in local time, while Linux usually "
            "keeps it in UTC. Then the time may jump by the time zone offset after switching "
            "systems. There are two ways to avoid this: tell Linux to treat the clock as local "
            "(timedatectl set-local-rtc 1), or tell Windows to keep it in UTC (the "
            "RealTimeIsUniversal registry value). This report changes nothing."
        ),
        "es": (
            "Windows suele suponer que el reloj del hardware va en hora local, mientras que Linux "
            "suele mantenerlo en UTC. Entonces la hora puede saltar según la diferencia de zona "
            "horaria al cambiar de sistema. Hay dos formas de evitarlo: decir a Linux que trate el "
            "reloj como local (timedatectl set-local-rtc 1), o decir a Windows que lo mantenga en "
            "UTC (el valor RealTimeIsUniversal del registro). Este informe no cambia nada."
        ),
    },
    "clock_none": {
        "uk": "Порада про годинник не потрібна: Windows поруч не видно.",
        "en": "No clock advice is needed: Windows is not seen alongside.",
        "es": "No hace falta consejo sobre el reloj: no se ve Windows.",
    },
    "boot_title": {"uk": "Меню завантаження", "en": "Boot menu", "es": "Menú de arranque"},
    "boot_win": {
        "uk": (
            "Щоб вибрати Windows, під час увімкнення відкрийте меню завантаження прошивки "
            "(часто F12, F11, Esc або F9, залежить від комп'ютера). Якщо Windows не видно в меню "
            "systemd-boot, натисніть там клавішу зі стрілкою або пробіл, щоб побачити всі записи."
        ),
        "en": (
            "To choose Windows, open the firmware boot menu when the computer starts (often F12, "
            "F11, Esc or F9, depending on the computer). If Windows is not listed in the "
            "systemd-boot menu, press an arrow key or Space there to see all entries."
        ),
        "es": (
            "Para elegir Windows, abra el menú de arranque del firmware al encender el equipo (a "
            "menudo F12, F11, Esc o F9, según el equipo). Si Windows no aparece en el menú de "
            "systemd-boot, pulse allí una flecha o la barra espaciadora para ver todas "
            "las entradas."
        ),
    },
    "boot_separate": {
        "uk": (
            "Windows стоїть на іншому диску або на окремому розділі EFI. systemd-boot сам показує "
            "лише Windows із того самого розділу EFI, тому в його меню Windows може не бути. Це не "
            "означає, що Windows зникла: її можна вибрати в меню завантаження прошивки."
        ),
        "en": (
            "Windows is on another disk or on its own EFI partition. systemd-boot only lists "
            "Windows from the same EFI partition by itself, so Windows may be missing from its "
            "menu. This does not mean Windows is gone: it can be chosen in the firmware boot menu."
        ),
        "es": (
            "Windows está en otro disco o en su propia partición EFI. systemd-boot solo muestra "
            "por sí mismo el Windows de la misma partición EFI, así que Windows puede faltar en su "
            "menú. Esto no significa que Windows haya desaparecido: se puede elegir en el menú de "
            "arranque del firmware."
        ),
    },
    "boot_legacy": {
        "uk": (
            "Диск Windows розмічено в старому стилі MBR. Якщо Linux завантажується через UEFI, а "
            "Windows у режимі BIOS, меню systemd-boot Windows не покаже; вибирайте систему в меню "
            "завантаження прошивки."
        ),
        "en": (
            "The Windows disk uses the old MBR layout. If Linux boots through UEFI and Windows in "
            "BIOS mode, the systemd-boot menu will not list Windows; choose the system in the "
            "firmware boot menu."
        ),
        "es": (
            "El disco de Windows usa el formato antiguo MBR. Si Linux arranca por UEFI y Windows "
            "en modo BIOS, el menú de systemd-boot no mostrará Windows; elija el sistema "
            "en el menú de arranque del firmware."
        ),
    },
    "boot_none": {
        "uk": "Порада про меню завантаження не потрібна: Windows поруч не видно.",
        "en": "No boot menu advice is needed: Windows is not seen alongside.",
        "es": "No hace falta consejo sobre el menú de arranque: no se ve Windows.",
    },
    "bitlocker": {
        "uk": (
            "Розділ Windows зашифровано BitLocker. Збережіть ключ відновлення BitLocker до того, як"
            " щось змінювати в завантаженні: після змін Windows може його попросити."
        ),
        "en": (
            "The Windows partition is encrypted with BitLocker. Keep the BitLocker recovery key "
            "before changing anything about booting: Windows may ask for it after changes."
        ),
        "es": (
            "La partición de Windows está cifrada con BitLocker. Guarde la clave de recuperación "
            "de BitLocker antes de cambiar algo del arranque: Windows puede pedirla "
            "después de cambios."
        ),
    },
    "limits_title": {
        "uk": "Чого lsblk і blkid не кажуть",
        "en": "What lsblk and blkid cannot tell",
        "es": "Lo que lsblk y blkid no pueden decir",
    },
    "limits": {
        "uk": (
            "Вони не показують файлів на розділі EFI (чи є там завантажувач Microsoft), записів "
            "меню завантаження, режиму завантаження (UEFI чи BIOS) і того, як налаштовано "
            "апаратний годинник. Розділ NTFS може бути й просто диском для даних. Тому це порада, "
            "а не доказ."
        ),
        "en": (
            "They do not show the files on the EFI partition (whether the Microsoft boot loader is "
            "there), the boot menu entries, the boot mode (UEFI or BIOS), or how the hardware "
            "clock is set. An NTFS partition can also be just a data disk. So this is advice, not "
            "proof."
        ),
        "es": (
            "No muestran los archivos de la partición EFI (si está allí el cargador de Microsoft), "
            "las entradas del menú de arranque, el modo de arranque (UEFI o BIOS) ni cómo está "
            "configurado el reloj del hardware. Una partición NTFS también puede ser solo un disco "
            "de datos. Por eso esto es un consejo, no una prueba."
        ),
    },
}

ERRORS = {
    "off": {
        "uk": "вимкнено; увімкніть {flag}=1 або --enable",
        "en": "switched off; set {flag}=1 or pass --enable",
        "es": "desactivado; use {flag}=1 o --enable",
    },
    "no_input": {
        "uk": "потрібен --lsblk FILE",
        "en": "--lsblk FILE is required",
        "es": "se necesita --lsblk FILE",
    },
    "bad_input": {
        "uk": "не вдалося прочитати або розібрати вхідні дані ({why})",
        "en": "the input cannot be read or parsed ({why})",
        "es": "no se pueden leer o analizar los datos de entrada ({why})",
    },
}


def _disk_line(d: DiskView, lang: str) -> str:
    name = f"{T['disk'][lang]} {d.index}"
    if d.external:
        return f"  {name}: {T['external'][lang]}"
    key = {
        "windows": "d_windows",
        "recovery_only": "d_recovery_only",
    }.get(d.verdict, "d_none")
    return f"  {name}: {T[key][lang]}"


def render(r: Report, lang: str) -> str:
    lines = [T["title"][lang], "", T[r.status][lang]]
    lines.append(f"{T['confidence'][lang]}: {T[r.confidence][lang]}")
    lines.extend(_disk_line(d, lang) for d in r.disks)
    lines.append(T["linux_yes" if r.linux_seen else "linux_no"][lang])
    lines += ["", T["clock_title"][lang] + ":"]
    if r.status == "yes":
        lines.append(T["clock_win"][lang])
    else:
        lines.append(T["clock_none"][lang])
    lines += ["", T["boot_title"][lang] + ":"]
    if r.status == "yes":
        lines.append(T["boot_win"][lang])
        if r.separate_esp:
            lines.append(T["boot_separate"][lang])
        if r.legacy:
            lines.append(T["boot_legacy"][lang])
    else:
        lines.append(T["boot_none"][lang])
    if r.bitlocker:
        lines += ["", T["bitlocker"][lang]]
    lines += ["", T["limits_title"][lang] + ":", T["limits"][lang]]
    return "\n".join(lines) + "\n"


def as_json(r: Report, lang: str, code: int) -> dict[str, Any]:
    return {
        "schema": VERSION,
        "language": lang,
        "status": r.status,
        "confidence": r.confidence,
        "exit": code,
        "linux_seen": r.linux_seen,
        "efi_partitions": r.esp_count,
        "windows_disks": r.windows_disks,
        "windows_on_separate_efi": r.separate_esp,
        "legacy_mbr": r.legacy,
        "bitlocker": r.bitlocker,
        "read_only": True,
        "disks": [
            {
                "disk": d.index,
                "external": d.external,
                "verdict": d.verdict,
                "reasons": list(d.reasons),
            }
            for d in r.disks
        ],
        "advice": {
            "summary": T[r.status][lang],
            "clock": T["clock_win" if r.status == "yes" else "clock_none"][lang],
            "boot": T["boot_win" if r.status == "yes" else "boot_none"][lang],
        },
        "text": render(r, lang),
    }


def exit_code(status: str) -> int:
    return 0 if status in ("no", "recovery_only") else 1


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{self.prog}: {dr.shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="windows_alongside.py",
        description=(
            "Tell from recorded lsblk -J and blkid output whether Windows is installed"
            " alongside, with advice about the clock and the boot menu (uk, en, es)."
            f" Runs no commands and changes nothing. Switched off unless {ENABLE_ENV}=1"
            " or --enable."
        ),
    )
    p.add_argument("--enable", action="store_true", help="run even if the environment flag is off")
    p.add_argument("--lsblk", metavar="FILE", help="recorded output of lsblk -J (JSON)")
    p.add_argument("--blkid", metavar="FILE", help="recorded output of blkid or blkid -o export")
    p.add_argument("--lang", choices=LANGUAGES, default="en")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    return p


def flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENABLE_ENV, "").strip().lower() in ("1", "true", "yes", "on")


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

    def fail(key: str, **params: Any) -> int:
        msg = ERRORS[key][lang].format(**params)
        print(f"windows_alongside: {msg}", file=sys.stderr)
        return 2

    if not args.enable and not flag_on(env):
        return fail("off", flag=ENABLE_ENV)
    if not args.lsblk:
        return fail("no_input")
    try:
        tops = dr.parse_lsblk(dr.read_regular(args.lsblk))
        if args.blkid:
            tags = dr.parse_blkid(dr.read_regular(args.blkid))
            dr.enrich(tops, tags)
            fill_parttypes(tops, tags)
    except dr.InputError as e:
        return fail("bad_input", why=e.key)
    except RecursionError:
        return fail("bad_input", why="too_deep")
    report = analyse(tops)
    code = exit_code(report.status)
    if args.json:
        print(json.dumps(as_json(report, lang, code), ensure_ascii=False, sort_keys=True, indent=2))
    else:
        sys.stdout.write(render(report, lang))
    return code


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    sys.exit(main())
