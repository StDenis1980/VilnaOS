#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Explain printing problems from recorded lpstat, lsusb and journalctl output (D355).

Only the files named on the command line are read, with English command output
(LC_ALL=C). journalctl may be short, short-iso, cat or JSON lines. lpstat should
contain only unfinished jobs, as lpstat -t does. The report is assembled only
from fixed templates. This tool never runs commands or uses the network.

Switched off by default unless VILNA_PRINT_REPORT=1 or --enable.

Exit codes:
    0 - no known problem found in a recognised printer status
    1 - a problem was found, or the cause is unknown
    2 - usage error, feature flag off, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import stat
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

sys.dont_write_bytecode = True

ENABLE_ENV = "VILNA_PRINT_REPORT"
SUPPORTED_LANGS = ("uk", "en", "es")
MAX_FILE_BYTES = 2 * 1024 * 1024
MAX_LINES = 20_000
MAX_LINE_CHARS = 16_384
STUCK_AFTER = dt.timedelta(minutes=10)

# code -> (uk, en, es), each a pair of (explanation, action).
TEMPLATES: dict[str, tuple[tuple[str, str], tuple[str, str], tuple[str, str]]] = {
    "cups_down": (
        (
            "Служба друку CUPS не працює або недоступна.",
            "Перезавантажте комп’ютер і спробуйте надрукувати ще раз. "
            "Якщо це не допоможе, зверніться до адміністратора.",
        ),
        (
            "The CUPS printing service is not running or cannot be reached.",
            "Restart the computer and try printing again. "
            "If this does not help, ask the administrator for help.",
        ),
        (
            "El servicio de impresión CUPS no está en ejecución o no está disponible.",
            "Reinicie el equipo e intente imprimir de nuevo. "
            "Si no sirve, pida ayuda a la persona que administra el equipo.",
        ),
    ),
    "no_printer": (
        (
            "У системі не налаштовано жодного принтера.",
            "Увімкніть принтер і додайте його в «Параметри» → «Принтери». "
            "Принтери з IPP Everywhere або AirPrint зазвичай працюють без додаткових драйверів.",
        ),
        (
            "No printer is set up on this system.",
            "Turn on the printer and add it in Settings → Printers. "
            "Printers with IPP Everywhere or AirPrint usually work without extra drivers.",
        ),
        (
            "No hay ninguna impresora configurada en este sistema.",
            "Encienda la impresora y agréguela en Configuración → Impresoras. "
            "Las impresoras con IPP Everywhere o AirPrint suelen funcionar sin controladores "
            "adicionales.",
        ),
    ),
    "paused": (
        (
            "Чергу друку призупинено.",
            "Перевірте, чи не показує принтер помилку, і відновіть його роботу "
            "в «Параметри» → «Принтери».",
        ),
        (
            "A print queue is paused.",
            "Check the printer for an error and resume it in Settings → Printers.",
        ),
        (
            "Una cola de impresión está en pausa.",
            "Compruebe si la impresora muestra un error y reanúdela en Configuración → Impresoras.",
        ),
    ),
    "rejecting": (
        (
            "Черга друку не приймає нові завдання.",
            "Відкрийте «Параметри» → «Принтери» та перевірте, чи ввімкнено принтер. "
            "Якщо налаштування недоступні, зверніться до адміністратора.",
        ),
        (
            "A print queue is not accepting new jobs.",
            "Open Settings → Printers and check that the printer is enabled. "
            "If you cannot change its settings, ask the administrator.",
        ),
        (
            "Una cola de impresión no acepta trabajos nuevos.",
            "Abra Configuración → Impresoras y compruebe que la impresora esté activada. "
            "Si no puede cambiar su configuración, pida ayuda a la persona que administra "
            "el equipo.",
        ),
    ),
    "usb_missing": (
        (
            "Система не бачить принтера, підключеного через USB.",
            "Увімкніть принтер і підключіть кабель безпосередньо до комп’ютера, "
            "краще до іншого порту. Потім перевірте «Параметри» → «Принтери».",
        ),
        (
            "The system does not see the USB printer.",
            "Turn on the printer and connect its cable directly to the computer, "
            "preferably to another port. Then check Settings → Printers.",
        ),
        (
            "El sistema no detecta la impresora USB.",
            "Encienda la impresora y conecte el cable directamente al equipo, "
            "preferiblemente a otro puerto. Después compruebe Configuración → Impresoras.",
        ),
    ),
    "network_unreachable": (
        (
            "Не вдається з’єднатися з принтером через мережу.",
            "Увімкніть принтер і перевірте, чи він і комп’ютер в одній локальній мережі. "
            "Якщо увімкнено VPN, перевірте дозвіл на доступ до локальної мережі. "
            "Не вимикайте брандмауер. Принтер, підключений кабелем, також перепідключіть.",
        ),
        (
            "The printer cannot be reached over the network.",
            "Turn on the printer and check that it and the computer are on the same local "
            "network. If a VPN is on, check that local network access is allowed. "
            "Do not turn off the firewall. If the printer uses a cable, reconnect it as well.",
        ),
        (
            "No se puede conectar con la impresora a través de la red.",
            "Encienda la impresora y compruebe que ella y el equipo estén en la misma red "
            "local. Si usa una VPN, compruebe que permita el acceso a la red local. "
            "No desactive el cortafuegos. Si la impresora usa un cable, vuelva a conectarlo.",
        ),
    ),
    "paper": (
        (
            "У принтері немає паперу або він застряг.",
            "Додайте папір у лоток або обережно вийміть зім’ятий аркуш "
            "відповідно до інструкції принтера.",
        ),
        (
            "The printer is out of paper or has a paper jam.",
            "Load paper into the tray, or gently remove the jammed sheet "
            "according to the printer's instructions.",
        ),
        (
            "La impresora no tiene papel o el papel se ha atascado.",
            "Ponga papel en la bandeja o retire con cuidado la hoja atascada "
            "siguiendo las instrucciones de la impresora.",
        ),
    ),
    "toner": (
        (
            "Принтер повідомляє про проблему з тонером, чорнилом або контейнером відходів.",
            "Перевірте повідомлення на принтері та замініть або очистіть "
            "відповідний картридж чи контейнер.",
        ),
        (
            "The printer reports a problem with toner, ink or the waste container.",
            "Check the printer's message and replace or empty the indicated cartridge "
            "or container.",
        ),
        (
            "La impresora indica un problema con el tóner, la tinta o el depósito de residuos.",
            "Compruebe el mensaje de la impresora y cambie el cartucho o vacíe el depósito "
            "indicado.",
        ),
    ),
    "cover": (
        (
            "Кришка принтера відкрита або лоток не встановлено.",
            "Закрийте кришку та вставте лоток до кінця.",
        ),
        (
            "A printer cover is open or a paper tray is missing.",
            "Close the cover and push the tray fully into place.",
        ),
        (
            "Una tapa de la impresora está abierta o falta una bandeja.",
            "Cierre la tapa e introduzca la bandeja por completo.",
        ),
    ),
    "processing": (
        (
            "Система друку не змогла підготувати документ до друку.",
            "Спробуйте надрукувати інший документ. Якщо помилка повторюється, "
            "встановіть оновлення Vilna OS і знову додайте принтер у «Параметри» → «Принтери».",
        ),
        (
            "The printing system could not prepare the document for printing.",
            "Try printing another document. If the error persists, install Vilna OS updates "
            "and add the printer again in Settings → Printers.",
        ),
        (
            "El sistema de impresión no pudo preparar el documento para imprimir.",
            "Pruebe a imprimir otro documento. Si el error persiste, instale las "
            "actualizaciones de Vilna OS y vuelva a agregar la impresora en "
            "Configuración → Impresoras.",
        ),
    ),
    "stuck_jobs": (
        (
            "У черзі є завдання, яке давно чекає або затримане.",
            "Відкрийте список завдань у «Параметри» → «Принтери». "
            "Відновіть затримане завдання або скасуйте те, яке вже не потрібне.",
        ),
        (
            "The queue contains a job that has waited a long time or is on hold.",
            "Open the job list in Settings → Printers. "
            "Resume a held job or cancel one that you no longer need.",
        ),
        (
            "La cola contiene un trabajo que lleva mucho tiempo esperando o está retenido.",
            "Abra la lista de trabajos en Configuración → Impresoras. "
            "Reanude el trabajo retenido o cancele el que ya no necesite.",
        ),
    ),
    "unknown": (
        (
            "За наданими записами не вдалося визначити, чому принтер не друкує.",
            "Перевірте живлення принтера та його стан у «Параметри» → «Принтери», "
            "потім збережіть нові записи діагностики й повторіть перевірку.",
        ),
        (
            "The supplied records do not show why the printer is not printing.",
            "Check that the printer is powered on and look at its status in Settings → Printers, "
            "then save fresh diagnostic records and check again.",
        ),
        (
            "Los registros proporcionados no muestran por qué no imprime la impresora.",
            "Compruebe que la impresora esté encendida y revise su estado en "
            "Configuración → Impresoras; después guarde registros nuevos y repita la comprobación.",
        ),
    ),
    "no_problem": (
        (
            "У наданих записах відомих проблем із друком не знайдено.",
            "Якщо документ усе одно не друкується, перевірте, чи вибрано потрібний принтер, "
            "і спробуйте надрукувати інший документ.",
        ),
        (
            "No known printing problem was found in the supplied records.",
            "If the document still does not print, check that the right printer is selected "
            "and try printing another document.",
        ),
        (
            "No se ha encontrado ningún problema de impresión conocido en los registros.",
            "Si el documento sigue sin imprimirse, compruebe que haya elegido la impresora "
            "correcta y pruebe con otro documento.",
        ),
    ),
}

LABELS = {
    "uk": (
        "Звіт про друк",
        "Що зробити",
        "Журнал може містити давні помилки, які вже зникли.",
        "Не вдалося прочитати час деяких завдань друку.",
    ),
    "en": (
        "Printing report",
        "What to do",
        "The journal may contain earlier errors that have already been resolved.",
        "The time of some print jobs could not be read.",
    ),
    "es": (
        "Informe de impresión",
        "Qué hacer",
        "El registro puede contener errores anteriores que ya se han resuelto.",
        "No se pudo leer la hora de algunos trabajos de impresión.",
    ),
}


class InputError(Exception):
    """Fixed, non-private description of an input problem."""


def read_input(path: str) -> list[str]:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise InputError("the input is not a regular file")
            chunks: list[bytes] = []
            size = 0
            while size <= MAX_FILE_BYTES:
                chunk = os.read(fd, min(65536, MAX_FILE_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
        finally:
            os.close(fd)
    except (OSError, ValueError):
        raise InputError("cannot read the input file") from None
    data = b"".join(chunks)
    if len(data) > MAX_FILE_BYTES:
        raise InputError("the input exceeds the size limit")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InputError("the input is not UTF-8 text") from None
    if "\x00" in text:
        raise InputError("binary NUL character in the input")
    lines = text.splitlines()
    if len(lines) > MAX_LINES or any(len(line) > MAX_LINE_CHARS for line in lines):
        raise InputError("the input exceeds the line limits")
    return lines


def pattern(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.IGNORECASE)


PAPER = pattern(
    r"media-(?:empty|needed|jam)",
    r"\bout of paper\b",
    r"\bno paper\b",
    r"\bpaper (?:jam|jammed|empty)\b",
    r"\bload paper\b",
)
TONER = pattern(
    r"(?:toner|marker-supply)-(?:empty|low|missing)",
    r"marker-waste-full",
    r"\b(?:toner|ink)(?: cartridge)? (?:is )?(?:low|empty|missing)\b",
    r"\b(?:low|no) (?:toner|ink)\b",
    r"\bout of (?:toner|ink)\b",
    r"\breplace (?:the )?(?:toner|ink|cartridge)\b",
)
COVER = pattern(
    r"(?:cover|door)-open",
    r"input-tray-missing",
    r"\b(?:cover|door) (?:is )?open\b",
)
PROCESSING = pattern(
    r"\bfilter (?:failed|errors?)\b",
    r"\bunable to open ppd\b",
    r"client-error-document-format-not-supported",
    r"server-error-internal-error",
)
NETWORK = pattern(
    r"\bunable to (?:connect to|locate|resolve|find) (?:the )?(?:printer|host)\b",
    r"\b(?:the )?printer (?:is )?(?:not responding|unreachable)\b",
    r"\bunable to resolve host\b",
    r"\b(?:connection refused|connection timed out|no route to host)\b",
    r"\b(?:host|network) is (?:unreachable|down)\b",
    r"\bhost is down\b",
    r"server-error-connecting",
)
OFFLINE = pattern(
    r"\boffline-(?:error|report|warning)\b",
    r"\btimed-out-error\b",
    r"\bprinter (?:is )?(?:offline or unplugged|not connected)\b",
    r"\bunable to open (?:usb )?device\b",
)
HELD = pattern(r"job-hold-until-specified", r"\bjob (?:is )?held\b", r"\bheld for authentication\b")

URI = re.compile(r"(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*:/\S+", re.IGNORECASE)
PATH = re.compile(r"(?:~[/\\]|/|\b[a-z]:\\)\S*", re.IGNORECASE)
TOKEN = re.compile(r"[\w-]+")

JOB = re.compile(r"^(\S+)-(\d+)\s+(\S+)\s+(\d+)\s+(.+)$")
DEVICE = re.compile(r"^device for (\S+):\s+(\S.*)$", re.IGNORECASE)
ACCEPT = re.compile(r"^(\S+) (accepting requests|not accepting requests) since\b", re.IGNORECASE)
PRINTER = re.compile(r"^printer (\S+)\s+(.*)$", re.IGNORECASE)
CUPS_ERROR = pattern(
    r"^lpstat:\s*(?:unable to connect to server|bad file descriptor|connection refused|"
    r"no such file or directory|scheduler is not running|.*service unavailable)",
)
NO_PRINTER = pattern(r"^lpstat:\s*no (?:destinations added|printers(?: found)?)\.?$")

USB_HEAD = re.compile(r"^Bus\s+\d+\s+Device\s+\d+:\s+ID\s+[0-9a-fA-F]{4}:[0-9a-fA-F]{4}\b(.*)$")
USB_NAME = pattern(
    r"\b(?:printer|laserjet|deskjet|officejet|pagewide|inkjet|pixma|ecotank|workforce|"
    r"ecosys|mfp)\b"
)
USB_CLASS = re.compile(r"^\s*bInterfaceClass\s+0?7\s*(?:Printer)?\s*$", re.IGNORECASE)
USB_SERIAL = re.compile(r"^\s*iSerial\s+\d+\s+(.+?)\s*$")
USB_TREE = re.compile(r"(?:^/:[ \t]+Bus\s+\d+|\|__\s+Port\s+\d+).*\bClass=([\w+()/-]+)")

SYSLOG = re.compile(
    r"^(?:[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}|"
    r"\d{4}-\d{2}-\d{2}T\S+)\s+\S+\s+([^\s:\[]+)(?:\[\d+\])?:\s?(.*)$"
)
PRINT_SOURCE = re.compile(
    r"(?:cupsd?|cups-.+|cups_.+|ipp-usb|ippusbxd|usb|ipp|ipps|socket|lpd|dnssd|smb|hp|"
    r"hpcups|foomatic.+|pdftopdf|gstoraster)(?:\.service|\.socket)?",
    re.IGNORECASE,
)
CUPS_STOP = pattern(
    r"^cups\.service: (?:failed|deactivated successfully)",
    r"^cups\.socket: failed",
    r"^failed to start (?:the )?cups",
    r"^stopped cups scheduler",
    r"^stopping cups scheduler",
    r"^cups\.service: consumed",
)
CUPS_START = pattern(r"^started cups scheduler", r"^scheduler is running$")

MONTHS = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"),
        1,
    )
}
CLOCK = r"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})(?P<rest>.*)"
DAY_FIRST = re.compile(r"\b(?P<day>\d{1,2})\s+(?P<mon>[a-z]{3})\s+(?P<year>\d{4})\s+" + CLOCK, re.I)
MONTH_FIRST = re.compile(
    r"\b(?P<mon>[a-z]{3})\s+(?P<day>\d{1,2})\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d{2}):(?P<second>\d{2})(?P<ampm>\s*[ap]m)?\s+(?P<year>\d{4})(?P<rest>.*)",
    re.I,
)
ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?")


def parse_now(value: str) -> dt.datetime:
    try:
        result = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError
        result.astimezone(dt.UTC)
    except (ValueError, OverflowError):
        raise InputError("the reference time needs a date, time and timezone") from None
    return result


def job_age(value: str, now: dt.datetime) -> dt.timedelta | None:
    try:
        iso = ISO.search(value)
        if iso:
            parsed = dt.datetime.fromisoformat(iso.group().replace("Z", "+00:00"))
            rest = ""
        else:
            match = DAY_FIRST.search(value) or MONTH_FIRST.search(value)
            if not match:
                return None
            hour, minute, second = (int(match.group(i)) for i in ("hour", "minute", "second"))
            rest = match.group("rest").strip()
            ampm = (match.groupdict().get("ampm") or "").strip().lower()
            am = re.match(r"([ap]m)\b\s*(.*)", rest, re.I)
            if am:
                ampm, rest = am.group(1).lower(), am.group(2)
            if ampm:
                if not 1 <= hour <= 12:
                    return None
                hour = hour % 12 + (12 if ampm == "pm" else 0)
            parsed = dt.datetime(
                int(match.group("year")),
                MONTHS[match.group("mon").lower()],
                int(match.group("day")),
                hour,
                minute,
                second,
            )
        if parsed.tzinfo is None:
            zone = rest.split()[0] if rest.split() else ""
            if zone.upper() in ("UTC", "GMT", "Z"):
                parsed = parsed.replace(tzinfo=dt.UTC)
            elif re.fullmatch(r"[+-]\d{4}", zone):
                parsed = dt.datetime.fromisoformat(parsed.isoformat() + zone)
            else:
                parsed = parsed.replace(tzinfo=now.tzinfo)
        return now.astimezone(dt.UTC) - parsed.astimezone(dt.UTC)
    except (ValueError, KeyError, OverflowError):
        return None


@dataclass
class UsbDevice:
    printer: bool = False
    serial: str = ""


@dataclass
class State:
    found: set[str] = field(default_factory=set)
    identifiers: set[str] = field(default_factory=set)
    usb_queues: list[str] = field(default_factory=list)
    network: bool = False
    scheduler: bool | None = None
    printer_seen: bool = False
    journal_seen: bool = False
    time_unknown: bool = False
    disconnected: bool = False

    def clean(self, text: str) -> str:
        text = URI.sub(" ", text)
        text = PATH.sub(" ", text)

        def replace(match: re.Match[str]) -> str:
            return " " if match.group().casefold() in self.identifiers else match.group()

        return TOKEN.sub(replace, text)

    def symptoms(self, raw: str) -> None:
        text = self.clean(raw)
        for code, regex in (
            ("paper", PAPER),
            ("toner", TONER),
            ("cover", COVER),
            ("processing", PROCESSING),
        ):
            if regex.search(text):
                self.found.add(code)
        local_usb_only = bool(self.usb_queues) and not self.network
        if NETWORK.search(text):
            if local_usb_only:
                self.disconnected = True
            else:
                self.found.add("network_unreachable")
        if OFFLINE.search(text):
            if self.usb_queues:
                self.disconnected = True
            else:
                self.found.add("network_unreachable")
        if HELD.search(text):
            self.found.add("stuck_jobs")


def device_serial(uri: str) -> str:
    try:
        query = urlsplit(uri).query
        return parse_qs(query).get("serial", [""])[0]
    except ValueError:
        return ""


def parse_lpstat(lines: list[str], state: State, now: dt.datetime) -> None:
    # Collect identifiers first so that names are not mistaken for diagnostic words.
    for raw in lines:
        line = raw.strip()
        if raw[:1].isspace():
            continue
        device = DEVICE.match(line)
        if device:
            name, uri = device.groups()
            state.identifiers.add(name.casefold())
            state.printer_seen = True
            low = uri.lower()
            if low.startswith(("usb:", "hp:/usb/")):
                state.usb_queues.append(device_serial(uri))
            elif low.startswith(
                ("ipp:", "ipps:", "http:", "https:", "socket:", "lpd:", "dnssd:", "smb:", "bjnp:")
            ):
                state.network = True
            serial = device_serial(uri)
            if serial:
                state.identifiers.add(unquote(serial).casefold())
            try:
                host = urlsplit(uri).hostname
            except ValueError:
                host = None
            if host:
                state.identifiers.add(host.casefold())
            continue
        printer = PRINTER.match(line)
        if printer:
            state.identifiers.add(printer.group(1).casefold())
            continue
        accept = ACCEPT.match(line)
        if accept:
            state.identifiers.add(accept.group(1).casefold())
            continue
        job = JOB.match(line)
        if job:
            state.identifiers.update((job.group(1).casefold(), job.group(3).casefold()))

    context = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        low = line.lower()
        if raw[:1].isspace():
            if context in ("job", "printer"):
                if low.startswith(
                    ("description:", "location:", "interface:", "queued for", "form mounted:")
                ):
                    continue
                state.symptoms(line)
            continue
        context = ""
        if low == "scheduler is running":
            if state.scheduler is not False:
                state.scheduler = True
        elif low == "scheduler is not running" or CUPS_ERROR.search(line):
            state.scheduler = False
            state.found.add("cups_down")
        elif NO_PRINTER.match(line):
            state.found.add("no_printer")
        elif DEVICE.match(line) or low.startswith(
            ("system default destination:", "no system default destination")
        ):
            continue
        elif accept := ACCEPT.match(line):
            state.printer_seen = True
            context = "printer"
            if accept.group(2).lower().startswith("not"):
                state.found.add("rejecting")
        elif (printer := PRINTER.match(line)) and re.match(
            r"(?:is idle\b|now printing\b|disabled\b|enabled\b)", printer.group(2), re.I
        ):
            state.printer_seen = True
            context = "printer"
            if printer.group(2).lower().startswith("disabled"):
                state.found.add("paused")
        elif job := JOB.match(line):
            context = "job"
            age = job_age(job.group(5), now)
            if age is None:
                state.time_unknown = True
            elif age >= STUCK_AFTER:
                state.found.add("stuck_jobs")


def parse_usb(lines: list[str]) -> list[UsbDevice]:
    devices: list[UsbDevice] = []
    current: UsbDevice | None = None
    for line in lines:
        head = USB_HEAD.match(line)
        if head:
            current = UsbDevice(printer=bool(USB_NAME.search(head.group(1))))
            devices.append(current)
            continue
        tree = USB_TREE.search(line)
        if tree:
            current = None
            devices.append(UsbDevice(printer=tree.group(1).lower() == "printer"))
            continue
        if current is not None:
            if USB_CLASS.match(line):
                current.printer = True
            serial = USB_SERIAL.match(line)
            if serial:
                current.serial = serial.group(1)
    return devices


def journal_records(lines: list[str]) -> list[tuple[str, str]]:
    records: list[tuple[str, str]] = []
    for line in lines:
        if line.startswith("{"):
            try:
                obj: Any = json.loads(line)
            except (ValueError, RecursionError):
                raise InputError("invalid JSON in the journal input") from None
            if not isinstance(obj, dict):
                raise InputError("invalid JSON in the journal input")
            message = obj.get("MESSAGE", "")
            if isinstance(message, list):
                if not all(type(b) is int and 0 <= b <= 255 for b in message):
                    raise InputError("invalid message in the journal input")
                message = bytes(message).decode("utf-8", errors="replace")
            if not isinstance(message, str):
                raise InputError("invalid message in the journal input")
            source = ""
            candidates = [
                value
                for key in ("SYSLOG_IDENTIFIER", "_SYSTEMD_UNIT", "_COMM")
                if isinstance(value := obj.get(key), str) and value
            ]
            for candidate in candidates:
                if PRINT_SOURCE.fullmatch(candidate):
                    source = candidate
                    break
            else:
                if candidates:
                    source = candidates[0]
            records.append((source, message))
            continue
        match = SYSLOG.match(line)
        if match:
            records.append((match.group(1), match.group(2)))
        else:
            records.append(("", line))
    return records


def parse_journal(lines: list[str], state: State) -> None:
    stopped = False
    before = len(state.found)
    disconnected_before = state.disconnected
    for source, message in journal_records(lines):
        if source:
            src = source.lower()
            if src in ("systemd", "systemd.service") or src.startswith("systemd"):
                value = message.strip()
                if CUPS_STOP.search(value):
                    stopped = True
                elif CUPS_START.search(value):
                    stopped = False
                continue
            if src == "kernel":
                if re.match(r"^usblp\b", message, re.I) and re.search(
                    r"unregister|disconnect", message, re.I
                ):
                    state.disconnected = state.disconnected or bool(state.usb_queues)
                continue
            if not PRINT_SOURCE.fullmatch(source):
                continue
        if not source:
            value = message.strip()
            if CUPS_STOP.search(value):
                stopped = True
                continue
            if CUPS_START.search(value):
                stopped = False
                continue
        state.symptoms(message)
    if stopped and state.scheduler is None:
        state.found.add("cups_down")
    state.journal_seen = (
        len(state.found) > before
        or state.disconnected != disconnected_before
        or (stopped and state.scheduler is None)
    )


def analyse(
    lpstat: list[str] | None,
    lsusb: list[str] | None,
    journal: list[str] | None,
    now: dt.datetime,
) -> State:
    state = State()
    if lpstat is not None:
        parse_lpstat(lpstat, state, now)
    lp_found = set(state.found)
    lp_disconnected = state.disconnected
    if journal is not None:
        parse_journal(journal, state)
    devices = parse_usb(lsusb) if lsusb is not None else []
    printers = [d for d in devices if d.printer]
    missing = False
    if devices and state.usb_queues:
        for serial in state.usb_queues:
            if not printers or (
                serial
                and all(d.serial for d in printers)
                and serial not in {d.serial for d in printers}
            ):
                missing = True
    if missing:
        state.found.add("usb_missing")
    if state.disconnected and (not printers or lp_disconnected):
        state.found.add("usb_missing")

    # Note only when a finding comes from the journal rather than current status.
    extra = set(state.found) - lp_found
    if missing:
        extra.discard("usb_missing")
    state.journal_seen = bool(extra and state.journal_seen)
    return state


def build_report(state: State, lang: str) -> dict[str, Any]:
    codes = [code for code in TEMPLATES if code in state.found]
    if not codes:
        known = state.printer_seen and not state.time_unknown
        codes = ["no_problem" if known else "unknown"]
    index = SUPPORTED_LANGS.index(lang)
    labels = LABELS[lang]
    notes: list[str] = []
    if state.journal_seen:
        notes.append(labels[2])
    if state.time_unknown:
        notes.append(labels[3])
    return {
        "lang": lang,
        "findings": [
            {
                "code": code,
                "explanation": TEMPLATES[code][index][0],
                "action": TEMPLATES[code][index][1],
            }
            for code in codes
        ],
        "notes": notes,
    }


def render_text(report: dict[str, Any]) -> str:
    labels = LABELS[report["lang"]]
    lines = [labels[0]]
    for finding in report["findings"]:
        lines.extend(["", finding["explanation"], f"{labels[1]}: {finding['action']}"])
    if report["notes"]:
        lines.extend(["", *report["notes"]])
    return "\n".join(lines) + "\n"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.exit(2, "error: invalid command line (see --help)\n")


def main(argv: Sequence[str] | None = None) -> int:
    parser = _Parser(
        prog="print_report.py",
        description="Explain printing problems from recorded diagnostic files (D355).",
        allow_abbrev=False,
    )
    parser.add_argument("--enable", action="store_true", help=f"Enable without {ENABLE_ENV}=1.")
    parser.add_argument("--lpstat", help="Recorded lpstat -t -l or combined lpstat output.")
    parser.add_argument("--lsusb", help="Recorded lsusb, lsusb -v or lsusb -t output.")
    parser.add_argument("--journal", help="Recorded recent journalctl output.")
    parser.add_argument("--lang", choices=SUPPORTED_LANGS, default="en", help="Output language.")
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    parser.add_argument("--now", help="Reference ISO time with a timezone (default: current time).")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if not (args.enable or os.environ.get(ENABLE_ENV) == "1"):
        print(f"print_report: switched off (use --enable or set {ENABLE_ENV}=1)", file=sys.stderr)
        return 2
    try:
        if not any(v is not None for v in (args.lpstat, args.lsusb, args.journal)):
            raise InputError("give at least one of --lpstat, --lsusb or --journal")
        now = parse_now(args.now) if args.now is not None else dt.datetime.now().astimezone()
        inputs = [
            read_input(value) if value is not None else None
            for value in (args.lpstat, args.lsusb, args.journal)
        ]
        state = analyse(inputs[0], inputs[1], inputs[2], now)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    report = build_report(state, args.lang)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        sys.stdout.write(render_text(report))
    return 0 if report["findings"][0]["code"] == "no_problem" else 1


if __name__ == "__main__":
    raise SystemExit(main())
