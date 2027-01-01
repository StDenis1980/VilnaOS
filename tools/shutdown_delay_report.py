#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Name the service that delayed a shutdown or a logout, from a recorded journal (D365, #776).

Reads a recorded journalctl output (JSON lines from journalctl -o json, the
export format, or the plain short / short-iso format) from a local file and
explains in plain Ukrainian (uk), English (en) or Spanish (es) which service
or program kept the computer from turning off, or the session from ending,
and for how long.

Recognised records, only when systemd itself logged them:
  * "A stop job is running for <unit> (<elapsed> / <limit>)" and
    "Job <unit>/stop running (<elapsed> / <limit>)": systemd is waiting for
    the unit to stop;
  * "<unit>: State 'stop-sigterm' timed out. Killing." and the other
    "Stopping timed out" / "State 'stop-...' timed out" messages: the stop
    limit (TimeoutStopSec, 15 s by default on Vilna) ran out;
  * "<unit>: Killing process <pid> (<comm>) with signal SIGKILL." after one
    of the messages above;
  * systemd-shutdown: "Sending SIGKILL to remaining processes...": the final
    stage of the shutdown had to kill processes that were still running.

Privacy: the report never copies raw journal text. A unit is named only when
its name is on a fixed list of known system services and desktop programs;
any other unit is shown as "another service" or "an application". User names
in "Session 3 of User <name>", UIDs in user@<uid>.service and in slices, host
names, process ids and paths are therefore never printed, in text, in --json
or in errors. A log line quoted inside a message of another program (a chat,
a mail, a note) is not a systemd record and is ignored.

Strictly read-only and offline: never runs journalctl or any other command,
never uses the network, never needs root and never changes any timeout.

The journal reader, the safe file reader and the output escaping are reused
from tools/oom_report.py.

Stdlib only, Python 3.11+.
Switched off by default unless VILNA_SHUTDOWN_DELAY_REPORT=1 or --enable.

Exit codes:
    0 - report generated, no delayed stop found
    1 - report generated, at least one delayed stop found
    2 - usage error, feature flag off, or unreadable/invalid/oversized input
"""

from __future__ import annotations

import argparse
import json
import os
import re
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

ENV_FLAG = "VILNA_SHUTDOWN_DELAY_REPORT"
SCHEMA_VERSION = 1

SUPPORTED_LANGS = ("uk", "en", "es")
DEFAULT_LANG = "en"

MAX_DELAYS = 5_000  # delayed stops kept in the report; the rest are only counted
MAX_SHOWN = 50

# A stop job that systemd reports with less elapsed time than this is not a delay.
MIN_WAIT_SECONDS = 5.0
# Records about the same unit this close together belong to one delayed stop.
SAME_STOP_SECONDS = 600.0
# Without timestamps, records this many lines apart still belong to one stop.
SAME_STOP_LINES = 400

# Only systemd and its own helpers are trusted as the source of these messages.
TRUSTED_IDENTS = frozenset({"systemd", "systemd-shutdown", "init"})

# Known units: unit name (lower case) -> (display key). Only these are named.
KNOWN_UNITS: dict[str, str] = {
    "cups.service": "cups",
    "cups-browsed.service": "cups",
    "bluetooth.service": "bluetooth",
    "NetworkManager.service": "networkmanager",
    "wpa_supplicant.service": "networkmanager",
    "avahi-daemon.service": "avahi",
    "ModemManager.service": "modemmanager",
    "firewalld.service": "firewalld",
    "docker.service": "docker",
    "podman.service": "podman",
    "libvirtd.service": "libvirt",
    "virtqemud.service": "libvirt",
    "snapd.service": "snapd",
    "fwupd.service": "fwupd",
    "upower.service": "upower",
    "udisks2.service": "udisks",
    "accounts-daemon.service": "accounts",
    "systemd-journald.service": "journald",
    "systemd-udevd.service": "udev",
    "systemd-resolved.service": "resolved",
    "systemd-timesyncd.service": "timesyncd",
    "chronyd.service": "timesyncd",
    "plymouth-quit.service": "plymouth",
    "plymouth-quit-wait.service": "plymouth",
    "gnome-initial-setup.service": "initialsetup",
    "distrobox-upgrade-all.service": "distrobox",
    "transactional-update.service": "transactional",
    "nfs-client.target": "networkmounts",
    "remote-fs.target": "networkmounts",
    "umount.target": "networkmounts",
    # Desktop programs of the user session.
    "org.gnome.Shell@wayland.service": "gnomeshell",
    "org.gnome.Shell@x11.service": "gnomeshell",
    "gnome-session-service.service": "gnomesession",
    "gnome-session-manager.service": "gnomesession",
    "gnome-session-monitor.service": "gnomesession",
    "org.gnome.SettingsDaemon.MediaKeys.service": "gnomesettings",
    "evolution-data-server.service": "evolution",
    "tracker-miner-fs-3.service": "tracker",
    "localsearch-3.service": "tracker",
    "pipewire.service": "pipewire",
    "wireplumber.service": "pipewire",
    "xdg-desktop-portal.service": "portal",
    "xdg-document-portal.service": "portal",
    "gloxi.service": "gloxi",
    "vilna-llm.service": "gloxi",
}
_KNOWN_LOWER = {k.lower(): v for k, v in KNOWN_UNITS.items()}

# Known desktop applications, by the application id inside app-<id>-<pid>.scope
# or app-flatpak-<id>-<pid>.scope, and by the process name in a kill message.
KNOWN_APPS: dict[str, str] = {
    "firefox": "Firefox",
    "org.mozilla.firefox": "Firefox",
    "chromium": "Chromium",
    "org.chromium.chromium": "Chromium",
    "thunderbird": "Thunderbird",
    "org.mozilla.thunderbird": "Thunderbird",
    "libreoffice": "LibreOffice",
    "org.libreoffice.libreoffice": "LibreOffice",
    "nautilus": "Files",
    "org.gnome.nautilus": "Files",
    "gnome-text-editor": "Text Editor",
    "org.gnome.texteditor": "Text Editor",
    "vlc": "VLC",
    "org.videolan.vlc": "VLC",
    "gimp": "GIMP",
    "inkscape": "Inkscape",
}
_KNOWN_APPS_LOWER = {k.lower(): v for k, v in KNOWN_APPS.items()}

_UNIT_RE = re.compile(r"^[A-Za-z0-9_.@:\\-]{1,255}\.[a-z]{3,12}$")
_APP_SCOPE_RE = re.compile(
    r"^app-(?:flatpak-|gnome-|KDE-)?(?P<app>[A-Za-z0-9_.@:+\\-]{1,200})-[0-9]{1,12}\.scope$"
)
_SESSION_RE = re.compile(r"^Session (?:\S{1,32} )?of [Uu]ser(?: \S{1,64})?\.?$")
_USER_MANAGER_RE = re.compile(r"^User Manager for UID \d{1,10}$")
_USER_UNIT_RE = re.compile(r"^user@\d{1,10}\.service$")
_SESSION_SCOPE_RE = re.compile(r"^session-\S{1,32}\.scope$")
_PREFIX_RE = re.compile(r"^(?P<unit>[A-Za-z0-9_.@:\\-]{1,255}\.[a-z]{3,12}): (?P<rest>.+)$")

_STOP_JOB_A_RE = re.compile(
    r"^A stop job is running for (?P<name>.{1,255}?) "
    r"\((?P<elapsed>[^()/]{1,32}) / (?P<limit>[^()/]{1,32})\)\.?$"
)
_STOP_JOB_B_RE = re.compile(
    r"^(?:User job|Job) (?P<name>\S{1,255})/stop running "
    r"\((?P<elapsed>[^()/]{1,32}) / (?P<limit>[^()/]{1,32})\)"
)
_TIMEOUT_RE = re.compile(
    r"^(?:State '(?P<state>stop-[a-z-]{1,32}|final-[a-z-]{1,32})' timed out"
    r"|Stopping timed out)\. ?(?P<action>Killing|Terminating|Aborting|Skipping SIGKILL)?.*$"
)
_KILL_RE = re.compile(
    r"^Killing (?:process )?(?P<pid>\d{1,10})(?: \((?P<comm>[^)]{0,64})\))?"
    r" with signal (?P<sig>SIG[A-Z0-9]{1,10})\.$"
)
_FINAL_KILL_RE = re.compile(r"^Sending SIGKILL to remaining processes\.{0,3}$")

_SHUTDOWN_MARKERS = (
    "reached target system power off",
    "reached target system reboot",
    "reached target system halt",
    "reached target system shutdown",
    "starting power-off",
    "starting reboot",
    "system is powering down",
    "system is rebooting",
    "the system will power off",
    "the system will reboot",
    "shutting down.",
)
_LOGOUT_MARKERS = (
    "stopped target main user target",
    "stopping user manager",
    "reached target exit the session",
    "stopping session ",
    "removed session ",
    "session terminated",
)

_DURATION_PART_RE = re.compile(r"(?P<num>\d{1,9}(?:\.\d{1,6})?)\s*(?P<unit>ms|us|s|min|h|d|w)?")
_DURATION_FACTORS = {
    None: 1.0,
    "us": 1e-6,
    "ms": 1e-3,
    "s": 1.0,
    "min": 60.0,
    "h": 3600.0,
    "d": 86400.0,
    "w": 604800.0,
}


def parse_duration(text: str) -> float | None:
    """Seconds in a systemd time span such as '1min 30s', '15s' or '500ms'."""
    text = text.strip()
    if not text or text in ("infinity", "0"):
        return None if text != "0" else 0.0
    total = 0.0
    pos = 0
    matched = False
    for m in _DURATION_PART_RE.finditer(text):
        if text[pos : m.start()].strip():
            return None
        total += float(m.group("num")) * _DURATION_FACTORS[m.group("unit")]
        pos = m.end()
        matched = True
    if not matched or text[pos:].strip():
        return None
    return total


# ---------------------------------------------------------------------------
# Naming: only known units and applications are shown
# ---------------------------------------------------------------------------

# name kinds: known (a known unit), app (a known application), session,
# usermanager, service (unknown system unit), application (unknown app scope)


@dataclass(frozen=True)
class Name:
    kind: str
    key: str  # stable key for grouping; never printed unless kind is known/app
    display: str  # known display key or application name, else ""


def classify_name(raw: str) -> Name:
    """Turn a unit name or description from the journal into a safe name."""
    name = raw.strip()
    if _SESSION_RE.match(name) or _SESSION_SCOPE_RE.match(name):
        return Name("session", "session", "")
    if _USER_MANAGER_RE.match(name) or _USER_UNIT_RE.match(name):
        return Name("usermanager", "usermanager", "")
    m = _APP_SCOPE_RE.match(name)
    if m:
        app = _KNOWN_APPS_LOWER.get(m.group("app").lower())
        if app:
            return Name("app", "app:" + app, app)
        return Name("application", "application", "")
    known = _KNOWN_LOWER.get(name.lower())
    if known:
        return Name("known", "unit:" + known, known)
    if name.endswith(".scope"):
        return Name("application", "application", "")
    if name.endswith(".mount") or name.endswith(".automount"):
        return Name("mount", "mount", "")
    return Name("service", "service", "")


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@dataclass
class Event:
    index: int
    when: float | None
    clock: str | None
    kind: str  # stopjob | timeout | kill | finalkill
    name: Name | None
    unit_key: str  # raw unit or description, used only for grouping, never printed
    elapsed: float | None = None
    limit: float | None = None
    sigkill: bool = False
    comm: str = ""


def _trusted(rec: journal.Record) -> bool:
    return rec.ident in TRUSTED_IDENTS


def _split_prefix(message: str, rec: journal.Record) -> tuple[str, str]:
    m = _PREFIX_RE.match(message)
    if m:
        return m.group("unit"), m.group("rest")
    return rec.unit, message


def classify(rec: journal.Record) -> Event | None:
    if not _trusted(rec):
        return None
    msg = rec.message.strip()
    if rec.ident == "systemd-shutdown" or msg.startswith("Sending SIGKILL to remaining"):
        if _FINAL_KILL_RE.match(msg):
            return Event(rec.index, rec.when, rec.clock, "finalkill", None, "")
        return None
    for rx in (_STOP_JOB_A_RE, _STOP_JOB_B_RE):
        m = rx.match(msg)
        if m:
            raw = m.group("name")
            return Event(
                rec.index,
                rec.when,
                rec.clock,
                "stopjob",
                classify_name(raw),
                raw.lower(),
                elapsed=parse_duration(m.group("elapsed")),
                limit=parse_duration(m.group("limit")),
            )
    unit, rest = _split_prefix(msg, rec)
    m = _TIMEOUT_RE.match(rest)
    if m and unit:
        state = m.group("state") or ""
        if state.startswith("final-"):
            return None  # the final SIGTERM stage is covered by the shutdown helper
        action = m.group("action") or ""
        return Event(
            rec.index,
            rec.when,
            rec.clock,
            "timeout",
            classify_name(unit),
            unit.lower(),
            sigkill=action == "Killing",
        )
    m = _KILL_RE.match(rest)
    if m and unit and m.group("sig") == "SIGKILL":
        return Event(
            rec.index,
            rec.when,
            rec.clock,
            "kill",
            classify_name(unit),
            unit.lower(),
            sigkill=True,
            comm=m.group("comm"),
        )
    return None


def detect_context(records: list[journal.Record]) -> str:
    shutdown = False
    logout = False
    for rec in records:
        ident_ok = rec.ident in TRUSTED_IDENTS or rec.ident == "systemd-logind"
        if not ident_ok:
            continue
        low = rec.message.lower()
        if rec.ident == "systemd-shutdown" or any(k in low for k in _SHUTDOWN_MARKERS):
            shutdown = True
        elif any(k in low for k in _LOGOUT_MARKERS):
            logout = True
    if shutdown:
        return "shutdown"
    if logout:
        return "logout"
    return "unknown"


# ---------------------------------------------------------------------------
# Delayed stops
# ---------------------------------------------------------------------------


@dataclass
class Delay:
    name: Name
    unit_key: str
    first_index: int
    last_index: int
    when: float | None
    clock: str | None
    waited: float | None = None
    limit: float | None = None
    stop_job: bool = False
    timed_out: bool = False
    sigkill: bool = False
    kinds: set[str] = field(default_factory=set)


def _same_stop(d: Delay, ev: Event) -> bool:
    if d.when is not None and ev.when is not None:
        return abs(ev.when - d.when) <= SAME_STOP_SECONDS or (
            ev.index - d.last_index <= SAME_STOP_LINES and abs(ev.when - d.when) <= 3600
        )
    return ev.index - d.last_index <= SAME_STOP_LINES


def build_delays(events: list[Event]) -> tuple[list[Delay], bool]:
    """Group events into delayed stops. Returns (delays, final SIGKILL seen)."""
    delays: list[Delay] = []
    final_kill = False
    for ev in events:
        if ev.kind == "finalkill":
            final_kill = True
            continue
        assert ev.name is not None
        if ev.kind == "kill":
            # A SIGKILL counts only for a unit that was already waiting or timed out.
            target = None
            for d in reversed(delays):
                if d.unit_key == ev.unit_key and _same_stop(d, ev):
                    target = d
                    break
            if target is not None:
                target.sigkill = True
                target.last_index = ev.index
            continue
        current = None
        for d in reversed(delays):
            if d.unit_key == ev.unit_key and _same_stop(d, ev):
                current = d
                break
        if current is None:
            current = Delay(
                name=ev.name,
                unit_key=ev.unit_key,
                first_index=ev.index,
                last_index=ev.index,
                when=ev.when,
                clock=ev.clock,
            )
            delays.append(current)
        current.last_index = ev.index
        current.kinds.add(ev.kind)
        if ev.kind == "stopjob":
            current.stop_job = True
            if ev.elapsed is not None:
                current.waited = max(current.waited or 0.0, ev.elapsed)
            if ev.limit is not None:
                current.limit = ev.limit
        elif ev.kind == "timeout":
            current.timed_out = True
            current.sigkill = current.sigkill or ev.sigkill
    kept: list[Delay] = []
    for d in delays:
        if (
            d.timed_out
            or d.sigkill
            or (d.stop_job and (d.waited is None or d.waited >= MIN_WAIT_SECONDS))
        ):
            kept.append(d)
    # systemd-shutdown sends SIGKILL to remaining processes on every shutdown,
    # so that line alone is not a delay; it is reported only next to a delay.
    return kept[:MAX_DELAYS], final_kill and bool(kept)


# ---------------------------------------------------------------------------
# Texts
# ---------------------------------------------------------------------------

TEXTS: dict[str, dict[str, str]] = {
    "en": {
        "title": "Shutdown delay report",
        "disabled": (
            "shutdown delay report is switched off (set "
            "VILNA_SHUTDOWN_DELAY_REPORT=1 or pass --enable)"
        ),
        "none": "No service delayed the shutdown or the logout in this journal.",
        "summary_shutdown": "What delayed the shutdown: {items}.",
        "summary_logout": "What delayed the logout: {items}.",
        "summary_unknown": "What delayed the shutdown or logout: {items}.",
        "ctx_shutdown": "The journal shows that the computer was turning off or restarting.",
        "ctx_logout": "The journal shows that a session was ending (logout).",
        "ctx_unknown": "The journal does not show whether this was a shutdown or a logout.",
        "item_waited": "{name}: the system waited {waited} for it to stop (limit {limit})",
        "item_waited_nolimit": "{name}: the system waited {waited} for it to stop",
        "item_timeout": "{name}: it did not stop within its time limit",
        "item_sigkill": "{name}: it did not stop in time and was stopped by force",
        "outcome_sigkill": "In the end it was stopped by force (SIGKILL).",
        "outcome_timeout": "Its time limit ran out.",
        "outcome_waited": "It stopped by itself after the wait.",
        "final_kill": (
            "At the very end of the shutdown, the system still had to stop some processes by force."
        ),
        "explain": (
            "When you turn the computer off or log out, the system asks every service and "
            "program to stop and waits a short time for each. If one of them does not answer, "
            "the system waits until its time limit and then stops it by force. That is why "
            "turning off can take longer than usual."
        ),
        "advice_title": "What you can do",
        "advice_1": "Usually nothing is broken: the next start works as normal.",
        "advice_2": (
            "If this happens often with the same program, update it or close it before turning off."
        ),
        "advice_3": "Do not change the time limits yourself; show this report to support instead.",
        "names_note": (
            "Services and programs that are not on the list of known names are "
            "shown without a name, to keep private names out of the report."
        ),
        "service": "another service",
        "application": "an application",
        "mount": "a mounted folder or disk",
        "session": "a login session",
        "usermanager": "the services of a user session",
        "seconds": "{n} s",
        "minutes": "{m} min {s} s",
    },
    "uk": {
        "title": "Звіт про затримку вимкнення",
        "disabled": (
            "shutdown delay report is switched off (set "
            "VILNA_SHUTDOWN_DELAY_REPORT=1 or pass --enable)"
        ),
        "none": "У цьому журналі жодна служба не затримувала вимкнення чи вихід із сеансу.",
        "summary_shutdown": "Що затримало вимкнення: {items}.",
        "summary_logout": "Що затримало вихід із сеансу: {items}.",
        "summary_unknown": "Що затримало вимкнення або вихід із сеансу: {items}.",
        "ctx_shutdown": "Із журналу видно, що комп'ютер вимикався або перезавантажувався.",
        "ctx_logout": "Із журналу видно, що завершувався сеанс (вихід).",
        "ctx_unknown": "Із журналу не видно, чи це було вимкнення, чи вихід із сеансу.",
        "item_waited": "{name}: система чекала, поки вона зупиниться, {waited} (межа {limit})",
        "item_waited_nolimit": "{name}: система чекала, поки вона зупиниться, {waited}",
        "item_timeout": "{name}: вона не зупинилася за відведений час",
        "item_sigkill": "{name}: вона не зупинилася вчасно, і її зупинили примусово",
        "outcome_sigkill": "Зрештою її зупинили примусово (SIGKILL).",
        "outcome_timeout": "Відведений їй час вичерпався.",
        "outcome_waited": "Після очікування вона зупинилася сама.",
        "final_kill": (
            "На самому прикінці вимкнення системі все ж довелося примусово зупинити деякі процеси."
        ),
        "explain": (
            "Коли ви вимикаєте комп'ютер або виходите із сеансу, система просить кожну службу "
            "й програму зупинитися і трохи чекає на кожну. Якщо котрась не відповідає, система "
            "чекає до відведеної межі, а потім зупиняє її примусово. Тому вимкнення може тривати "
            "довше, ніж звичайно."
        ),
        "advice_title": "Що можна зробити",
        "advice_1": "Зазвичай нічого не зламано: наступний запуск працює як завжди.",
        "advice_2": (
            "Якщо це часто повторюється з тією самою програмою, оновіть її або "
            "закривайте перед вимкненням."
        ),
        "advice_3": "Не змінюйте межі часу самостійно; краще покажіть цей звіт підтримці.",
        "names_note": (
            "Служби й програми, яких немає у списку відомих назв, показано без "
            "назви, щоб у звіт не потрапили приватні імена."
        ),
        "service": "інша служба",
        "application": "якась програма",
        "mount": "підключена тека або диск",
        "session": "сеанс входу",
        "usermanager": "служби сеансу користувача",
        "seconds": "{n} с",
        "minutes": "{m} хв {s} с",
    },
    "es": {
        "title": "Informe de retraso del apagado",
        "disabled": (
            "shutdown delay report is switched off (set "
            "VILNA_SHUTDOWN_DELAY_REPORT=1 or pass --enable)"
        ),
        "none": "En este registro ningún servicio retrasó el apagado ni el cierre de sesión.",
        "summary_shutdown": "Qué retrasó el apagado: {items}.",
        "summary_logout": "Qué retrasó el cierre de sesión: {items}.",
        "summary_unknown": "Qué retrasó el apagado o el cierre de sesión: {items}.",
        "ctx_shutdown": "El registro muestra que el equipo se estaba apagando o reiniciando.",
        "ctx_logout": "El registro muestra que se estaba cerrando una sesión.",
        "ctx_unknown": "El registro no muestra si fue un apagado o un cierre de sesión.",
        "item_waited": "{name}: el sistema esperó {waited} a que se detuviera (límite {limit})",
        "item_waited_nolimit": "{name}: el sistema esperó {waited} a que se detuviera",
        "item_timeout": "{name}: no se detuvo dentro de su límite de tiempo",
        "item_sigkill": "{name}: no se detuvo a tiempo y se detuvo por la fuerza",
        "outcome_sigkill": "Al final se detuvo por la fuerza (SIGKILL).",
        "outcome_timeout": "Se agotó su límite de tiempo.",
        "outcome_waited": "Después de la espera se detuvo por sí solo.",
        "final_kill": (
            "Al final del apagado, el sistema todavía tuvo que detener algunos "
            "procesos por la fuerza."
        ),
        "explain": (
            "Cuando apagas el equipo o cierras la sesión, el sistema pide a cada servicio y "
            "programa que se detenga y espera un poco a cada uno. Si alguno no responde, el "
            "sistema espera hasta su límite de tiempo y luego lo detiene por la fuerza. Por eso "
            "el apagado puede tardar más de lo normal."
        ),
        "advice_title": "Qué puedes hacer",
        "advice_1": "Normalmente no hay nada roto: el siguiente arranque funciona como siempre.",
        "advice_2": (
            "Si pasa a menudo con el mismo programa, actualízalo o ciérralo antes de apagar."
        ),
        "advice_3": (
            "No cambies los límites de tiempo por tu cuenta; mejor muestra este informe al soporte."
        ),
        "names_note": (
            "Los servicios y programas que no están en la lista de nombres "
            "conocidos se muestran sin nombre, para que no aparezcan nombres "
            "privados."
        ),
        "service": "otro servicio",
        "application": "una aplicación",
        "mount": "una carpeta o disco montado",
        "session": "una sesión de inicio",
        "usermanager": "los servicios de una sesión de usuario",
        "seconds": "{n} s",
        "minutes": "{m} min {s} s",
    },
}

KNOWN_DISPLAY: dict[str, dict[str, str]] = {
    "en": {
        "cups": "the printing service (CUPS)",
        "bluetooth": "the Bluetooth service",
        "networkmanager": "the network service (NetworkManager)",
        "avahi": "the local network discovery service (Avahi)",
        "modemmanager": "the mobile broadband service",
        "firewalld": "the firewall",
        "docker": "Docker",
        "podman": "Podman",
        "libvirt": "the virtual machine service",
        "snapd": "Snap",
        "fwupd": "the firmware update service",
        "upower": "the power management service",
        "udisks": "the disk service",
        "accounts": "the user accounts service",
        "journald": "the system log service",
        "udev": "the device service",
        "resolved": "the name lookup service",
        "timesyncd": "the clock synchronisation service",
        "plymouth": "the startup and shutdown screen",
        "initialsetup": "the first-time setup",
        "distrobox": "the Distrobox update",
        "transactional": "the system update",
        "networkmounts": "network folders",
        "gnomeshell": "the desktop (GNOME Shell)",
        "gnomesession": "the session manager (GNOME)",
        "gnomesettings": "the desktop settings service",
        "evolution": "the calendar and contacts service (Evolution)",
        "tracker": "the file search indexer",
        "pipewire": "the sound service",
        "portal": "the desktop portal",
        "gloxi": "Gloxi",
    },
    "uk": {
        "cups": "служба друку (CUPS)",
        "bluetooth": "служба Bluetooth",
        "networkmanager": "служба мережі (NetworkManager)",
        "avahi": "служба пошуку пристроїв у локальній мережі (Avahi)",
        "modemmanager": "служба мобільного інтернету",
        "firewalld": "мережевий екран (firewalld)",
        "docker": "Docker",
        "podman": "Podman",
        "libvirt": "служба віртуальних машин",
        "snapd": "Snap",
        "fwupd": "служба оновлення прошивок",
        "upower": "служба керування живленням",
        "udisks": "служба дисків",
        "accounts": "служба облікових записів",
        "journald": "служба системного журналу",
        "udev": "служба пристроїв",
        "resolved": "служба визначення імен",
        "timesyncd": "служба синхронізації годинника",
        "plymouth": "екран запуску й вимкнення",
        "initialsetup": "початкове налаштування",
        "distrobox": "оновлення Distrobox",
        "transactional": "оновлення системи",
        "networkmounts": "мережеві теки",
        "gnomeshell": "стільниця (GNOME Shell)",
        "gnomesession": "менеджер сеансу (GNOME)",
        "gnomesettings": "служба налаштувань стільниці",
        "evolution": "служба календаря й контактів (Evolution)",
        "tracker": "індексатор пошуку файлів",
        "pipewire": "служба звуку",
        "portal": "портал стільниці",
        "gloxi": "Gloxi",
    },
    "es": {
        "cups": "el servicio de impresión (CUPS)",
        "bluetooth": "el servicio Bluetooth",
        "networkmanager": "el servicio de red (NetworkManager)",
        "avahi": "el servicio de detección en la red local (Avahi)",
        "modemmanager": "el servicio de banda ancha móvil",
        "firewalld": "el cortafuegos",
        "docker": "Docker",
        "podman": "Podman",
        "libvirt": "el servicio de máquinas virtuales",
        "snapd": "Snap",
        "fwupd": "el servicio de actualización de firmware",
        "upower": "el servicio de gestión de energía",
        "udisks": "el servicio de discos",
        "accounts": "el servicio de cuentas de usuario",
        "journald": "el servicio de registro del sistema",
        "udev": "el servicio de dispositivos",
        "resolved": "el servicio de resolución de nombres",
        "timesyncd": "el servicio de sincronización del reloj",
        "plymouth": "la pantalla de arranque y apagado",
        "initialsetup": "la configuración inicial",
        "distrobox": "la actualización de Distrobox",
        "transactional": "la actualización del sistema",
        "networkmounts": "las carpetas de red",
        "gnomeshell": "el escritorio (GNOME Shell)",
        "gnomesession": "el gestor de sesiones (GNOME)",
        "gnomesettings": "el servicio de ajustes del escritorio",
        "evolution": "el servicio de calendario y contactos (Evolution)",
        "tracker": "el indexador de búsqueda de archivos",
        "pipewire": "el servicio de sonido",
        "portal": "el portal del escritorio",
        "gloxi": "Gloxi",
    },
}


def display_name(name: Name, lang: str) -> str:
    t = TEXTS[lang]
    if name.kind == "known":
        return KNOWN_DISPLAY[lang].get(name.display, t["service"])
    if name.kind == "app":
        return name.display
    return t.get(name.kind, t["service"])


def format_seconds(value: float, lang: str) -> str:
    t = TEXTS[lang]
    secs = int(round(value))
    if secs < 60:
        return t["seconds"].format(n=secs)
    return t["minutes"].format(m=secs // 60, s=secs % 60)


def _item_text(d: Delay, lang: str) -> str:
    t = TEXTS[lang]
    name = display_name(d.name, lang)
    if d.waited is not None and d.limit is not None:
        return t["item_waited"].format(
            name=name,
            waited=format_seconds(d.waited, lang),
            limit=format_seconds(d.limit, lang),
        )
    if d.waited is not None:
        return t["item_waited_nolimit"].format(name=name, waited=format_seconds(d.waited, lang))
    if d.sigkill:
        return t["item_sigkill"].format(name=name)
    return t["item_timeout"].format(name=name)


def _outcome(d: Delay) -> str:
    if d.sigkill:
        return "outcome_sigkill"
    if d.timed_out:
        return "outcome_timeout"
    return "outcome_waited"


def build_report(
    records: list[journal.Record], stats: journal.ParseStats, lang: str
) -> dict[str, Any]:
    events = [ev for ev in (classify(r) for r in records) if ev is not None]
    delays, final_kill = build_delays(events)
    context = detect_context(records)
    items = []
    for d in delays[:MAX_SHOWN]:
        items.append(
            {
                "name": display_name(d.name, lang),
                "kind": d.name.kind,
                "waited_seconds": d.waited,
                "limit_seconds": d.limit,
                "stop_job_seen": d.stop_job,
                "timed_out": d.timed_out,
                "stopped_by_force": d.sigkill,
                "text": _item_text(d, lang),
                "outcome": TEXTS[lang][_outcome(d)],
            }
        )
    notes: list[str] = []
    if stats.malformed or stats.truncated_lines or stats.invalid_utf8:
        notes.append("input_partial")
    return {
        "schema": SCHEMA_VERSION,
        "lang": lang,
        "context": context,
        "delayed": bool(delays) or final_kill,
        "delays": items,
        "delay_count": len(delays),
        "final_sigkill": final_kill,
        "records": stats.records,
        "notes": notes,
    }


def render_text(report: dict[str, Any]) -> str:
    lang = report["lang"]
    t = TEXTS[lang]
    lines = [f"# {t['title']}", ""]
    if not report["delayed"]:
        lines.append(t["none"])
    else:
        names: list[str] = []
        for item in report["delays"]:
            if item["name"] not in names:
                names.append(item["name"])
        lines.append(t["summary_" + report["context"]].format(items=", ".join(names)))
        lines.append(t["ctx_" + report["context"]])
        if report["delays"]:
            lines.append("")
            for item in report["delays"]:
                lines.append(f"- {item['text']}. {item['outcome']}")
        if report["final_sigkill"]:
            lines.extend(["", t["final_kill"]])
        lines.extend(["", t["explain"], "", f"## {t['advice_title']}", ""])
        for i in (1, 2, 3):
            lines.append(f"{i}. {t['advice_' + str(i)]}")
        if any(item["kind"] in ("service", "application", "mount") for item in report["delays"]):
            lines.extend(["", t["names_note"]])
    return journal.escape_controls("\n".join(lines) + "\n")


def render_json(report: dict[str, Any]) -> str:
    return journal.escape_controls(json.dumps(report, ensure_ascii=False, indent=2) + "\n")


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        # Do not echo arguments back: they may contain private paths.
        self.exit(2, "error: invalid command line (see --help)\n")


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="shutdown_delay_report.py",
        description=(
            "Name the service that delayed a shutdown or logout, from a recorded journal (D365)."
        ),
    )
    parser.add_argument(
        "--enable", action="store_true", help="Enable without VILNA_SHUTDOWN_DELAY_REPORT=1."
    )
    parser.add_argument(
        "journal_file",
        nargs="?",
        default=None,
        help=(
            "Recorded journal output (journalctl -o json, export, short or short-iso); "
            "'-' or omitted reads standard input."
        ),
    )
    parser.add_argument(
        "--lang", choices=SUPPORTED_LANGS, default=DEFAULT_LANG, help="Output language."
    )
    parser.add_argument("--json", action="store_true", help="Print the report as JSON.")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    if not (args.enable or os.environ.get(ENV_FLAG) == "1"):
        print(TEXTS["en"]["disabled"], file=sys.stderr)
        return 2
    path = None if args.journal_file in (None, "-") else Path(args.journal_file)
    try:
        data = journal.read_input_bytes(path)
        records, stats = journal.parse_journal(data)
    except journal.InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError:
        print("error: cannot read the input", file=sys.stderr)
        return 2
    report = build_report(records, stats, args.lang)
    sys.stdout.write(render_json(report) if args.json else render_text(report))
    return 1 if report["delayed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
