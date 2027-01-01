#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explain how the previous boot ended, from a recorded journal and saved pstore logs (D372, #485).

Reads a recorded output of `journalctl -b -1` (JSON lines from
journalctl -o json, the export format, or the plain short / short-iso format)
and, optionally, the kernel logs that the persistent store kept
(/sys/fs/pstore, or the copy that systemd-pstore saved under
/var/lib/systemd/pstore). It explains in plain Ukrainian (uk), English (en)
or Spanish (es) whether the previous boot ended with a normal shutdown, a
kernel panic, a lockup or hang caught by a watchdog, an out-of-memory
situation, or without any trace, which most often means a sudden power loss
or a hard reset.

Recognised records, only when the kernel, systemd or a pstore log wrote them:
  * a normal end: "Reached target System Power Off/Reboot/Halt/Kexec.",
    "System is powering down/rebooting/halting.", "Journal stopped" from
    systemd-journald, and the messages of systemd-shutdown;
  * a kernel panic: "Kernel panic - not syncing: ...", "Kernel panic:",
    "end Kernel panic";
  * a lockup or hang: "watchdog: BUG: soft lockup", "Watchdog detected hard
    LOCKUP", "NMI watchdog: ...", "rcu_sched self-detected stall", "hung
    task" reports ("INFO: task ... blocked for more than N seconds");
  * out of memory: the out-of-memory stops that tools/oom_report.py already
    recognises, and the kernel's "Out of memory and no killable processes".

Privacy: the report never copies raw log text. It names no program, no
person, no path, no host and no network. Panic reasons, task names, SSIDs and
file names stay in the input.

Strictly read-only and offline: never runs journalctl or any other command,
never uses the network, never needs root and never changes anything.

The journal reader, the safe file reader and the output escaping are reused
from tools/oom_report.py; out-of-memory stops are recognised by that tool too.

Stdlib only, Python 3.11+.
Switched off by default unless VILNA_FREEZE_REPORT=1 or --enable.

Exit codes:
    0 - report generated, the previous boot ended with a normal shutdown
    1 - report generated, the previous boot did not end normally, or the end
        is unknown
    2 - usage error, feature flag off, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.dont_write_bytecode = True

_TOOLS_DIR = Path(__file__).resolve().parent
if str(_TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(_TOOLS_DIR))

import oom_report as journal  # noqa: E402  (shared journal reader, D337)

ENV_FLAG = "VILNA_FREEZE_REPORT"
SCHEMA_VERSION = 1

SUPPORTED_LANGS = ("uk", "en", "es")
DEFAULT_LANG = "en"

MAX_PSTORE_FILES = 20  # the same limit as vilna-reportd pstore
MAX_PSTORE_FILE_BYTES = 8 * 1024 * 1024
MAX_DIR_ENTRIES = 2_000
# Only the end of a saved kernel log tells how the boot ended.
PSTORE_TAIL_LINES = 4_000

# Journal sources whose records are trusted.
KERNEL_IDENTS = frozenset({"kernel"})
SYSTEMD_IDENTS = frozenset(
    {"systemd", "systemd-shutdown", "systemd-journald", "systemd-oomd", "init"}
)

# Verdicts.
CLEAN = "clean_shutdown"
PANIC = "kernel_panic"
LOCKUP = "watchdog_lockup"
OOM = "out_of_memory"
POWER = "unknown_power"
TRUNCATED = "unknown_truncated"
NO_DATA = "unknown_no_data"
ABNORMAL = frozenset({PANIC, LOCKUP, OOM, POWER, TRUNCATED, NO_DATA})

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_LEVEL_RE = re.compile(r"^\s*(?:<\d{1,2}>|\w{3}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+kernel:\s*)")
_UPTIME_RE = re.compile(r"^\s*\[\s*\d+\.\d+\]\s?")

_SHUTDOWN_TARGET_RE = re.compile(
    r"^(?:Reached target|Finished) (?:System Power Off|System Reboot|System Halt|System Kexec)\b"
)
_SHUTDOWN_START_RE = re.compile(
    r"^(?:System is powering down|System is rebooting|System is halting|"
    r"System is rebooting \(kexec\))\.?$"
)
_JOURNAL_STOPPED_RE = re.compile(r"^Journal stopped$")
_SHUTDOWN_HELPER_RE = re.compile(
    r"^(?:Syncing filesystems and block devices|Sending SIGTERM to remaining processes|"
    r"Sending SIGKILL to remaining processes|Unmounting file systems|"
    r"All filesystems unmounted|Deactivating swaps|All swaps deactivated|"
    r"Powering off|Rebooting|Halting)\.?$"
)
_BOOT_START_RE = re.compile(
    r"^(?:Linux version \d|Journal started|systemd \d+ running in system mode|"
    r"Detected architecture)"
)

_PANIC_RE = re.compile(r"^(?:Kernel panic - not syncing\b|Kernel panic:|end Kernel panic\b)")
_PANIC_OOM_RE = re.compile(r"^Kernel panic - not syncing: Out of memory\b", re.IGNORECASE)
_PANIC_HUNG_RE = re.compile(r"^Kernel panic - not syncing: hung_task", re.IGNORECASE)
_LOCKUP_RES = (
    ("soft_lockup", re.compile(r"\bBUG: soft lockup\b")),
    ("hard_lockup", re.compile(r"\bWatchdog detected hard LOCKUP\b|\bhard LOCKUP\b")),
    ("nmi_watchdog", re.compile(r"^NMI watchdog: (?:Watchdog detected hard LOCKUP|BUG:)")),
    ("rcu_stall", re.compile(r"\brcu[_a-z]* (?:self-)?detected stall")),
    ("hung_task", re.compile(r"^INFO: task .{1,200} blocked for more than \d+ seconds")),
)
_OOPS_RE = re.compile(r"^(?:Oops: |BUG: kernel NULL pointer|general protection fault)")
_OOM_NO_KILL_RE = re.compile(r"^Out of memory and no killable processes")
_OOM_KILL_RE = re.compile(r"^(?:Memory cgroup out of memory|Out of memory): Killed process \d")

_CORRUPT_RE = re.compile(
    r"(?:Journal file .{0,300} corrupted|\bcorrupted or uncleanly shut down\b|"
    r"\buncleanly shut down\b)",
    re.IGNORECASE,
)


def _strip_kernel_prefix(line: str) -> str:
    text = _LEVEL_RE.sub("", line, count=1)
    text = _UPTIME_RE.sub("", text, count=1)
    return text.strip()


# ---------------------------------------------------------------------------
# Evidence
# ---------------------------------------------------------------------------


@dataclass
class Evidence:
    clean_end: bool = False
    shutdown_started: bool = False
    panic: bool = False
    panic_oom: bool = False
    panic_hung: bool = False
    lockups: set[str] = field(default_factory=set)
    oops: bool = False
    oom_stops: int = 0
    oom_no_kill: bool = False
    corrupt: bool = False
    boots_seen: int = 0
    records: int = 0
    pstore_files: int = 0
    pstore_empty: bool = False
    pstore_given: bool = False
    journal_given: bool = False
    journal_partial: bool = False
    journal_cut: bool = False
    last_source: str = ""


def _trusted(rec: journal.Record) -> str:
    """'kernel', 'systemd' or '' for a journal record."""
    if rec.transport == "kernel" or rec.ident in KERNEL_IDENTS:
        return "kernel"
    if rec.ident in SYSTEMD_IDENTS:
        return "systemd"
    return ""


def _scan_kernel_text(text: str, ev: Evidence) -> None:
    if _PANIC_RE.match(text):
        ev.panic = True
        if _PANIC_OOM_RE.match(text):
            ev.panic_oom = True
        if _PANIC_HUNG_RE.match(text):
            ev.panic_hung = True
        return
    for kind, rx in _LOCKUP_RES:
        if rx.search(text):
            ev.lockups.add(kind)
            return
    if _OOPS_RE.match(text):
        ev.oops = True
    if _OOM_NO_KILL_RE.match(text):
        ev.oom_no_kill = True


def scan_journal(records: list[journal.Record], ev: Evidence) -> None:
    """Collect evidence from trusted journal records of the previous boot.

    If the journal holds more than one boot, only the records after the last
    boot start are used: they are the end of that boot.
    """
    trusted = [(rec, _trusted(rec)) for rec in records]
    start = 0
    boots = 0
    running = False  # a boot start was seen and the boot went on after it
    for i, (rec, src) in enumerate(trusted):
        if not src:
            continue
        if _BOOT_START_RE.match(rec.message.strip()):
            if boots == 0 or running:
                boots += 1
                if boots > 1:
                    start = i
            running = False
        elif boots:
            running = True
    ev.boots_seen = boots
    tail = trusted[start:]
    kept: list[journal.Record] = []
    for rec, src in tail:
        msg = rec.message.strip()
        if src == "systemd" and _CORRUPT_RE.search(msg):
            ev.corrupt = True
        if not src:
            continue
        ev.records += 1
        kept.append(rec)
        if src == "systemd":
            if _SHUTDOWN_TARGET_RE.match(msg) or (
                rec.ident == "systemd-shutdown" and _SHUTDOWN_HELPER_RE.match(msg)
            ):
                ev.clean_end = True
                ev.last_source = "systemd"
            elif _SHUTDOWN_START_RE.match(msg):
                ev.shutdown_started = True
            elif rec.ident == "systemd-journald" and _JOURNAL_STOPPED_RE.match(msg):
                ev.clean_end = True
            continue
        _scan_kernel_text(_strip_kernel_prefix(msg), ev)
        if _SHUTDOWN_HELPER_RE.match(msg):
            ev.clean_end = True
    # Out-of-memory stops: recognised by oom_report, on trusted records only.
    if kept:
        sub_stats = journal.ParseStats(records=len(kept))
        report = journal.build_report(kept, sub_stats, "en")
        stops = report.get("stops")
        ev.oom_stops = stops if isinstance(stops, int) else len(stops or [])
        for rec in kept:
            if _OOM_KILL_RE.match(rec.message.strip()):
                ev.oom_stops = max(ev.oom_stops, 1)


def scan_pstore(texts: list[str], ev: Evidence) -> None:
    for text in texts:
        lines = text.splitlines()[-PSTORE_TAIL_LINES:]
        for line in lines:
            body = _strip_kernel_prefix(line)
            if body:
                _scan_kernel_text(body, ev)


def decide(ev: Evidence) -> str:
    if ev.clean_end:
        # A clean end in the journal wins over an older saved kernel log.
        return CLEAN
    if ev.panic:
        if ev.panic_oom:
            return OOM
        return PANIC
    if ev.oom_no_kill or (ev.oom_stops and not ev.shutdown_started):
        return OOM
    if ev.lockups:
        return LOCKUP
    if not ev.journal_given and not ev.pstore_files:
        return NO_DATA
    if ev.journal_given and ev.records == 0 and not ev.pstore_files:
        return NO_DATA
    if ev.journal_cut or ev.journal_partial:
        return TRUNCATED
    if ev.corrupt:
        return POWER
    return POWER


# ---------------------------------------------------------------------------
# Reading pstore
# ---------------------------------------------------------------------------


def _plain_name(name: str) -> bool:
    return (
        bool(name)
        and len(name) <= 64
        and not name.startswith(".")
        and all(c.isascii() and (c.isalnum() or c in "-_.") for c in name)
    )


def _is_plain_file(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode)


def _list_dir(path: Path) -> list[os.DirEntry[str]]:
    out: list[os.DirEntry[str]] = []
    try:
        with os.scandir(path) as it:
            for n, entry in enumerate(it):
                if n >= MAX_DIR_ENTRIES:
                    break
                out.append(entry)
    except OSError as exc:
        raise journal.InputError("cannot read the pstore folder") from exc
    return sorted(out, key=lambda e: e.name)


def pstore_files(path: Path) -> list[Path]:
    """Saved kernel logs at a pstore path: a file, or a folder in one of its shapes."""
    try:
        st = os.lstat(path)
    except OSError as exc:
        raise journal.InputError("cannot open the pstore input") from exc
    if stat.S_ISLNK(st.st_mode):
        raise journal.InputError("refusing to follow a symlink as pstore input")
    if stat.S_ISREG(st.st_mode):
        return [path]
    if not stat.S_ISDIR(st.st_mode):
        raise journal.InputError("the pstore input is not a regular file or folder")
    found: list[Path] = []
    for entry in _list_dir(path):
        if not _plain_name(entry.name):
            continue
        p = Path(entry.path)
        if (
            entry.is_file(follow_symlinks=False)
            and entry.name.startswith("dmesg")
            and not entry.name.endswith(".license")
        ):
            found.append(p)
        elif entry.is_dir(follow_symlinks=False):
            direct = p / "dmesg.txt"
            if _is_plain_file(direct):
                found.append(direct)
            for sub in _list_dir(p):
                if _plain_name(sub.name) and sub.is_dir(follow_symlinks=False):
                    f = Path(sub.path) / "dmesg.txt"
                    if _is_plain_file(f):
                        found.append(f)
    return found[:MAX_PSTORE_FILES]


def read_pstore(path: Path) -> list[str]:
    texts: list[str] = []
    for f in pstore_files(path):
        data = journal.read_input_bytes(f)
        if len(data) > MAX_PSTORE_FILE_BYTES:
            raise journal.InputError("a pstore log exceeds the maximum size")
        texts.append(data.decode("utf-8", errors="replace"))
    return texts


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

TEXTS: dict[str, dict[str, str]] = {
    "uk": {
        "disabled": "Звіт про попередній запуск вимкнено. Увімкніть його прапорцем.",
        "title": "Чим закінчився попередній запуск",
        CLEAN: "Попередній запуск закінчився звичайним вимкненням або перезавантаженням.",
        PANIC: "Попередній запуск закінчився аварійною зупинкою ядра (kernel panic).",
        LOCKUP: "Попередній запуск, найімовірніше, завис: система перестала відповідати.",
        OOM: "Попередній запуск закінчився через нестачу пам'яті.",
        POWER: (
            "Невідомо, чим закінчився попередній запуск. Журнал обривається без запису про "
            "вимкнення, а збережених журналів ядра немає. Найімовірніше, зникло живлення, "
            "комп'ютер вимкнули кнопкою або він завис так, що нічого не встиг записати."
        ),
        TRUNCATED: (
            "Невідомо, чим закінчився попередній запуск: журнал неповний або обірваний, "
            "тому його кінця не видно."
        ),
        NO_DATA: "Невідомо, чим закінчився попередній запуск: у переданих даних немає записів.",
        "detail_panic_hung": "Перед цим ядро помітило, що якась задача довго не відповідала.",
        "detail_lockup": "У журналі є запис сторожового таймера або ядра про зависання.",
        "detail_hung": "Ядро повідомляло, що якась задача довго не відповідала.",
        "detail_oom_then": (
            "Перед кінцем система зупиняла програми через нестачу пам'яті, а потім перестала "
            "відповідати."
        ),
        "detail_oops": "У журналі ядра є також запис про внутрішню помилку ядра (oops).",
        "detail_shutdown_started": "Вимкнення почалося, але запису про його завершення немає.",
        "detail_corrupt": "Журнал попереднього запуску позначено як некоректно закритий.",
        "detail_pstore_empty": "Збережених журналів ядра немає: сховище pstore порожнє.",
        "detail_pstore_quiet": (
            "У збережених журналах ядра немає запису про аварійну зупинку чи зависання."
        ),
        "detail_no_pstore": "Збережені журнали ядра (pstore) не передано.",
        "detail_old_pstore": (
            "У збережених журналах ядра є запис про аварійну зупинку, але журнал показує звичайне "
            "вимкнення. Найімовірніше, той запис лишився від ранішого запуску."
        ),
        "detail_boots": "У журналі кілька запусків; враховано лише останній із них.",
        "advice_title": "Що можна зробити",
        "advice_clean": "Нічого робити не треба.",
        "advice_panic": (
            "Якщо це повторюється, збережіть звіт і зверніться по допомогу: причиною може бути "
            "драйвер, оновлення ядра або обладнання."
        ),
        "advice_lockup": (
            "Якщо це повторюється, перевірте оновлення системи й зверніться по допомогу зі звітом."
        ),
        "advice_oom": (
            "Закривайте непотрібні програми й вкладки. Докладніше про нестачу пам'яті розповідає "
            "окремий звіт про нестачу пам'яті."
        ),
        "advice_power": (
            "Якщо комп'ютер вимкнувся сам, перевірте живлення й батарею. Якщо він завис, "
            "перезавантажте його і зверніть увагу, чи це повторюється."
        ),
        "advice_unknown": "Якщо це повторюється, збережіть журнали й зверніться по допомогу.",
    },
    "en": {
        "disabled": "The previous boot report is switched off. Enable it with the flag.",
        "title": "How the previous boot ended",
        CLEAN: "The previous boot ended with a normal shutdown or restart.",
        PANIC: "The previous boot ended with a kernel panic.",
        LOCKUP: "The previous boot most likely froze: the system stopped responding.",
        OOM: "The previous boot ended because memory ran out.",
        POWER: (
            "It is unknown how the previous boot ended. The journal stops without a shutdown "
            "record, and there are no saved kernel logs. Most likely the power was lost, the "
            "computer was switched off with the button, or it froze before it could write anything."
        ),
        TRUNCATED: (
            "It is unknown how the previous boot ended: the journal is incomplete or cut off, "
            "so its end cannot be seen."
        ),
        NO_DATA: "It is unknown how the previous boot ended: the given data has no records.",
        "detail_panic_hung": (
            "Before that, the kernel noticed that a task did not respond for long."
        ),
        "detail_lockup": "The log has a watchdog or kernel record about a freeze.",
        "detail_hung": "The kernel reported that a task did not respond for a long time.",
        "detail_oom_then": (
            "Before the end, the system stopped programs because memory ran out, and then it "
            "stopped responding."
        ),
        "detail_oops": "The kernel log also has a record of an internal kernel error (oops).",
        "detail_shutdown_started": "The shutdown started, but there is no record that it finished.",
        "detail_corrupt": "The journal of the previous boot is marked as not cleanly closed.",
        "detail_pstore_empty": "There are no saved kernel logs: the pstore is empty.",
        "detail_pstore_quiet": (
            "The saved kernel logs have no record of a kernel panic or a freeze."
        ),
        "detail_no_pstore": "No saved kernel logs (pstore) were given.",
        "detail_old_pstore": (
            "The saved kernel logs have a kernel panic record, but the journal shows a normal "
            "shutdown. Most likely that record is left over from an earlier boot."
        ),
        "detail_boots": "The journal holds several boots; only the last one was considered.",
        "advice_title": "What you can do",
        "advice_clean": "Nothing needs to be done.",
        "advice_panic": (
            "If this happens again, keep the report and ask for help: the cause may be a driver, "
            "a kernel update or the hardware."
        ),
        "advice_lockup": (
            "If this happens again, check for system updates and ask for help with the report."
        ),
        "advice_oom": (
            "Close programs and tabs you do not need. The separate out-of-memory report explains "
            "memory shortages in more detail."
        ),
        "advice_power": (
            "If the computer turned off by itself, check the power supply and the battery. If it "
            "froze, restart it and see whether this happens again."
        ),
        "advice_unknown": "If this happens again, keep the logs and ask for help.",
    },
    "es": {
        "disabled": "El informe del arranque anterior está desactivado. Actívelo con la opción.",
        "title": "Cómo terminó el arranque anterior",
        CLEAN: "El arranque anterior terminó con un apagado o reinicio normal.",
        PANIC: "El arranque anterior terminó con un pánico del núcleo (kernel panic).",
        LOCKUP: (
            "Lo más probable es que el arranque anterior se bloqueara: el sistema dejó de "
            "responder."
        ),
        OOM: "El arranque anterior terminó porque se agotó la memoria.",
        POWER: (
            "No se sabe cómo terminó el arranque anterior. El registro se corta sin una anotación "
            "de apagado y no hay registros del núcleo guardados. Lo más probable es que se cortara "
            "la corriente, que se apagara con el botón o que se bloqueara sin poder escribir nada."
        ),
        TRUNCATED: (
            "No se sabe cómo terminó el arranque anterior: el registro está incompleto o cortado, "
            "así que no se ve su final."
        ),
        NO_DATA: (
            "No se sabe cómo terminó el arranque anterior: los datos dados no tienen anotaciones."
        ),
        "detail_panic_hung": (
            "Antes de eso, el núcleo notó que una tarea no respondía desde hacía tiempo."
        ),
        "detail_lockup": (
            "El registro tiene una anotación del watchdog o del núcleo sobre un bloqueo."
        ),
        "detail_hung": "El núcleo informó de que una tarea no respondía desde hacía mucho tiempo.",
        "detail_oom_then": (
            "Antes del final, el sistema detuvo programas porque se agotó la memoria y luego dejó "
            "de responder."
        ),
        "detail_oops": (
            "El registro del núcleo también tiene una anotación de un error interno (oops)."
        ),
        "detail_shutdown_started": "El apagado empezó, pero no hay anotación de que terminara.",
        "detail_corrupt": (
            "El registro del arranque anterior está marcado como cerrado de forma incorrecta."
        ),
        "detail_pstore_empty": "No hay registros del núcleo guardados: el pstore está vacío.",
        "detail_pstore_quiet": (
            "Los registros del núcleo guardados no tienen anotaciones de pánico ni de bloqueo."
        ),
        "detail_no_pstore": "No se dieron registros del núcleo guardados (pstore).",
        "detail_old_pstore": (
            "Los registros del núcleo guardados tienen una anotación de pánico, pero el registro "
            "muestra un apagado normal. Lo más probable es que esa anotación sea de un arranque "
            "anterior."
        ),
        "detail_boots": "El registro contiene varios arranques; solo se tuvo en cuenta el último.",
        "advice_title": "Qué puede hacer",
        "advice_clean": "No hace falta hacer nada.",
        "advice_panic": (
            "Si vuelve a pasar, guarde el informe y pida ayuda: la causa puede ser un controlador, "
            "una actualización del núcleo o el hardware."
        ),
        "advice_lockup": (
            "Si vuelve a pasar, compruebe si hay actualizaciones del sistema y pida ayuda con "
            "el informe."
        ),
        "advice_oom": (
            "Cierre los programas y las pestañas que no necesite. El informe aparte sobre falta de "
            "memoria lo explica con más detalle."
        ),
        "advice_power": (
            "Si el equipo se apagó solo, compruebe la alimentación y la batería. Si se bloqueó, "
            "reinícielo y fíjese si vuelve a pasar."
        ),
        "advice_unknown": "Si vuelve a pasar, guarde los registros y pida ayuda.",
    },
}

ADVICE = {
    CLEAN: "advice_clean",
    PANIC: "advice_panic",
    LOCKUP: "advice_lockup",
    OOM: "advice_oom",
    POWER: "advice_power",
    TRUNCATED: "advice_unknown",
    NO_DATA: "advice_unknown",
}


def build_report(ev: Evidence, lang: str) -> dict[str, Any]:
    verdict = decide(ev)
    details: list[str] = []
    if verdict == PANIC and ev.panic_hung:
        details.append("detail_panic_hung")
    if verdict == LOCKUP:
        if ev.lockups & {"hung_task"} and not (
            ev.lockups & {"soft_lockup", "hard_lockup", "nmi_watchdog", "rcu_stall"}
        ):
            details.append("detail_hung")
        else:
            details.append("detail_lockup")
    if verdict == OOM and ev.oom_stops and ev.lockups and not ev.oom_no_kill:
        details.append("detail_oom_then")
    if verdict == CLEAN and ev.panic:
        details.append("detail_old_pstore")
    if ev.oops and verdict != CLEAN:
        details.append("detail_oops")
    if verdict in (POWER, TRUNCATED) and ev.shutdown_started:
        details.append("detail_shutdown_started")
    if verdict == POWER and ev.corrupt:
        details.append("detail_corrupt")
    if ev.pstore_given:
        if not ev.pstore_files:
            details.append("detail_pstore_empty")
        elif not (ev.panic or ev.lockups) and verdict != CLEAN:
            details.append("detail_pstore_quiet")
    elif verdict != CLEAN:
        details.append("detail_no_pstore")
    if ev.boots_seen > 1:
        details.append("detail_boots")
    t = TEXTS[lang]
    return {
        "schema": SCHEMA_VERSION,
        "lang": lang,
        "verdict": verdict,
        "normal": verdict == CLEAN,
        "summary": t[verdict],
        "details": [t[d] for d in details],
        "detail_keys": details,
        "advice": t[ADVICE[verdict]],
        "evidence": {
            "clean_shutdown": ev.clean_end,
            "kernel_panic": ev.panic,
            "lockup": sorted(ev.lockups),
            "out_of_memory_stops": ev.oom_stops,
            "journal_records_trusted": ev.records,
            "journal_incomplete": ev.journal_cut or ev.journal_partial,
            "pstore_logs": ev.pstore_files,
        },
    }


def render_text(report: dict[str, Any]) -> str:
    t = TEXTS[report["lang"]]
    lines = [f"# {t['title']}", "", report["summary"]]
    for d in report["details"]:
        lines.append(d)
    lines.extend(["", f"## {t['advice_title']}", "", report["advice"]])
    return journal.escape_controls("\n".join(lines) + "\n")


def render_json(report: dict[str, Any]) -> str:
    return journal.escape_controls(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        # Do not echo arguments back: they may contain private paths.
        self.exit(2, "error: invalid command line (see --help)\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="freeze_report.py",
        description=(
            "Explain how the previous boot ended, from a recorded journal and pstore logs (D372)."
        ),
    )
    parser.add_argument(
        "--enable", action="store_true", help="Enable without VILNA_FREEZE_REPORT=1."
    )
    parser.add_argument(
        "--journal",
        default=None,
        help=(
            "Recorded output of journalctl -b -1 (json, export, short or short-iso); "
            "'-' reads standard input."
        ),
    )
    parser.add_argument(
        "--pstore",
        default=None,
        help="A saved kernel log file, or a folder such as /sys/fs/pstore.",
    )
    parser.add_argument(
        "--lang", choices=SUPPORTED_LANGS, default=DEFAULT_LANG, help="Output language."
    )
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    return parser


def _journal_cut(data: bytes) -> bool:
    """True when the last line looks cut in the middle."""
    if not data or data.endswith(b"\n"):
        # A JSON line cut earlier is caught by the parser as malformed; see below.
        tail = data.rstrip(b"\r\n").rsplit(b"\n", 1)[-1].strip()
        return tail.startswith(b"{") and not tail.endswith(b"}")
    tail = data.rsplit(b"\n", 1)[-1].strip()
    if tail.startswith(b"{"):
        return not tail.endswith(b"}")
    # Plain format: a last line without a newline that has no "ident: " part.
    return b": " not in tail and not tail.endswith(b":")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if not (args.enable or os.environ.get(ENV_FLAG) == "1"):
        print(TEXTS["en"]["disabled"], file=sys.stderr)
        return 2
    if args.journal is None and args.pstore is None:
        print("error: give --journal, --pstore or both", file=sys.stderr)
        return 2
    ev = Evidence()
    try:
        if args.journal is not None:
            path = None if args.journal == "-" else Path(args.journal)
            data = journal.read_input_bytes(path)
            records, stats = journal.parse_journal(data)
            ev.journal_given = True
            ev.journal_partial = bool(
                stats.malformed or stats.truncated_lines or stats.invalid_utf8
            )
            ev.journal_cut = _journal_cut(data)
            scan_journal(records, ev)
        if args.pstore is not None:
            ev.pstore_given = True
            texts = read_pstore(Path(args.pstore))
            ev.pstore_files = sum(1 for t in texts if t.strip())
            ev.pstore_empty = ev.pstore_files == 0
            scan_pstore(texts, ev)
    except journal.InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("error: cannot read the input", file=sys.stderr)
        return 2
    report = build_report(ev, args.lang)
    sys.stdout.write(render_json(report) if args.json else render_text(report))
    return 0 if report["normal"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
