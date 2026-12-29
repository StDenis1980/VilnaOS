#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""D241: shorter uk/es/ca (and ca@valencia) UI translations flagged by tools/po_ui_length.py.

The test reads the repository .po catalogues (read-only, offline, no root) and checks,
for every translation that tools/po_ui_length.py flags as too long in uk, es, ca and
ca@valencia:

* the entry is either still the flagged original or the shorter D241 wording
  (no third, unexpected wording);
* the shorter wording, when present, keeps every placeholder and escape of the
  original, keeps the leading/trailing whitespace and the trailing punctuation,
  and fits the length limit of tools/po_ui_length.py (2.0x for sources up to 15
  characters, 1.6x above);
* the shorter wording proposed for the diff is present (strict xfail while the
  proposed diff is not applied, pass once it is).

Strings whose shorter variant is only offered in the table (not confident) or
that have no shorter natural variant are listed too, so the full flagged set is
covered.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent
REPO = TOOLS.parent
sys.path.insert(0, str(TOOLS))

import po_ui_length as pul  # noqa: E402

LANGS = ("uk", "es", "ca", "ca@valencia")

# (language, file, msgid, original msgstr, shorter msgstr or None, status)
# status: "diff" = confident, in the proposed diff; "table" = offered in the table only;
# "keep" = no shorter natural variant.
PROPOSALS: tuple[tuple[str, str, str, str, str | None, str], ...] = (
    (
        "uk",
        "backup/src/vilna_backup/locale/uk.po",
        "Block",
        "Заблокувати",
        "Блокувати",
        "table",
    ),
    (
        "uk",
        "backup/src/vilna_backup/locale/uk.po",
        "Cannot list the devices",
        "Не вдалося прочитати перелік пристроїв",
        "Не вдалося перелічити пристрої",
        "diff",
    ),
    (
        "uk",
        "cloudfolders/src/vilna_cloudfolders/locale/uk.po",
        "Sync",
        "Синхронізація",
        None,
        "keep",
    ),
    (
        "uk",
        "cloudfolders/src/vilna_cloudfolders/locale/uk.po",
        "Sync paused",
        "Синхронізацію призупинено",
        "Синхронізація на паузі",
        "diff",
    ),
    (
        "uk",
        "gloxi/po/uk.po",
        "Please answer 1 or 2.",
        "Відповідайте, будь ласка, 1 або 2.",
        "Дайте відповідь 1 або 2.",
        "diff",
    ),
    (
        "uk",
        "gloxi/po/uk.po",
        "Folders Gloxi may use",
        "Теки, з якими може працювати Gloxi",
        "Теки, доступні для Gloxi",
        "diff",
    ),
    (
        "uk",
        "gloxi/po/uk.po",
        "It starts the next time Sandro starts.",
        "Програма запуститься, коли Sandro запуститься наступного разу.",
        "Запуститься, коли Sandro запуститься наступного разу.",
        "diff",
    ),
    ("uk", "gloxi/po/uk.po", "Send", "Надіслати", None, "keep"),
    (
        "uk",
        "gloxi/po/uk.po",
        "Off: Gloxi cannot use it",
        "Вимкнено: Gloxi не може нею користуватися",
        "Вимкнено: Gloxi не може її використати",
        "diff",
    ),
    ("uk", "gloxi/po/uk.po", "link", "посилання", None, "keep"),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Install Vilna",
        "Встановлення системи Вільна",
        "Встановлення Вільна",
        "table",
    ),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Send",
        "Надіслати",
        None,
        "keep",
    ),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Account",
        "Обліковий запис",
        None,
        "keep",
    ),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Note",
        "Зверніть увагу",
        "Примітка",
        "diff",
    ),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Installing Vilna",
        "Встановлення системи Вільна",
        "Встановлення Вільна",
        "table",
    ),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Skip",
        "Пропустити",
        None,
        "keep",
    ),
    (
        "uk",
        "installer/src/vilna_installer/locale/uk.po",
        "Stay",
        "Залишитися",
        "Лишитися",
        "diff",
    ),
    (
        "uk",
        "reports/feedback/src/vilna_feedback/locale/uk.po",
        "Read",
        "Прочитати",
        "Читати",
        "table",
    ),
    (
        "uk",
        "reports/feedback/src/vilna_feedback/locale/uk.po",
        "Send",
        "Надіслати",
        None,
        "keep",
    ),
    (
        "uk",
        "reports/feedback/src/vilna_feedback/locale/uk.po",
        "Sent",
        "Надіслано",
        None,
        "keep",
    ),
    (
        "uk",
        "reports/feedback/src/vilna_feedback/locale/uk.po",
        "Fixed in {version}",
        "Виправлено у версії {version}",
        "Виправлено у {version}",
        "diff",
    ),
    (
        "uk",
        "reports/feedback/src/vilna_feedback/locale/uk.po",
        "View",
        "Переглянути",
        "Перегляд",
        "table",
    ),
    ("uk", "sandro/src/sandro/locale/uk.po", "Deny", "Відхилити", None, "keep"),
    ("uk", "sandro/src/sandro/locale/uk.po", "Undo", "Скасувати", None, "keep"),
    (
        "uk",
        "sandro/src/sandro/locale/uk.po",
        "List the calendars",
        "Переглянути список календарів",
        "Показати список календарів",
        "diff",
    ),
    (
        "uk",
        "sandro/src/sandro/locale/uk.po",
        "a Vilna app",
        "програма системи Вільна",
        "програма Вільна",
        "table",
    ),
    (
        "es",
        "backup/src/vilna_backup/locale/es.po",
        "No folder chosen yet",
        "Aún no se ha elegido ninguna carpeta",
        "Aún no se ha elegido carpeta",
        "diff",
    ),
    ("es", "backup/src/vilna_backup/locale/es.po", "Next", "Siguiente", None, "keep"),
    (
        "es",
        "backup/src/vilna_backup/locale/es.po",
        "Cannot list the devices",
        "No se puede mostrar la lista de dispositivos",
        "No se pueden listar los dispositivos",
        "diff",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "invalid config key name: {key}",
        "nombre de clave de configuración no válido: {key}",
        "clave de configuración no válida: {key}",
        "diff",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "a personal ID number",
        "un número de identificación personal",
        "un número de identificación",
        "table",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "an e-mail address",
        "una dirección de correo electrónico",
        "un correo electrónico",
        "table",
    ),
    ("es", "gloxi/po/es.po", "Auto", "Automático", "Auto", "table"),
    (
        "es",
        "gloxi/po/es.po",
        "Read answers aloud",
        "Leer las respuestas en voz alta",
        "Leer respuestas en voz alta",
        "diff",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "archives",
        "archivos comprimidos",
        "comprimidos",
        "table",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "Ukrainian word stress",
        "Acentuación de las palabras ucranianas",
        "Acento de palabras ucranianas",
        "table",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "The kill switch is off.",
        "El interruptor de emergencia está apagado.",
        "Interruptor de emergencia apagado.",
        "table",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "The kill switch is on.",
        "El interruptor de emergencia está activado.",
        "Interruptor de emergencia activado.",
        "table",
    ),
    (
        "es",
        "gloxi/po/es.po",
        "Turn on the VPN kill switch",
        "Activar el interruptor de emergencia de la VPN",
        "Activar el interruptor de emergencia VPN",
        "table",
    ),
    (
        "es",
        "installer/src/vilna_installer/locale/es.po",
        "Welcome to Vilna",
        "Te damos la bienvenida a Vilna",
        "Bienvenida a Vilna",
        "table",
    ),
    (
        "es",
        "installer/src/vilna_installer/locale/es.po",
        "Cloud model off until the first login",
        "Modelo en la nube desactivado hasta el primer inicio de sesión",
        "Modelo en la nube desactivado hasta iniciar sesión",
        "diff",
    ),
    (
        "es",
        "installer/src/vilna_installer/locale/es.po",
        "Next",
        "Siguiente",
        None,
        "keep",
    ),
    (
        "es",
        "installer/src/vilna_installer/locale/es.po",
        "Swap",
        "Intercambio (swap)",
        "Swap",
        "table",
    ),
    (
        "es",
        "installer/src/vilna_installer/locale/es.po",
        "swap",
        "el intercambio (swap)",
        "el swap",
        "table",
    ),
    (
        "es",
        "reports/feedback/src/vilna_feedback/locale/es.po",
        "E-mail address",
        "Dirección de correo electrónico",
        "Correo electrónico",
        "diff",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Turn on the VPN kill switch",
        "Activar el interruptor de emergencia de la VPN",
        "Activar el interruptor de emergencia VPN",
        "table",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Turn off the VPN kill switch",
        "Desactivar el interruptor de emergencia de la VPN",
        "Desactivar el interruptor de emergencia VPN",
        "table",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Update apps",
        "Actualizar aplicaciones",
        "Actualizar apps",
        "table",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Add a source of apps",
        "Añadir una fuente de aplicaciones",
        "Añadir fuente de aplicaciones",
        "diff",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "a Vilna app",
        "una aplicación de Vilna",
        "aplicación de Vilna",
        "diff",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Stop syncing build folders",
        "Dejar de sincronizar las carpetas de compilación",
        "No sincronizar carpetas de compilación",
        "diff",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Sync build folders too",
        "Sincronizar también las carpetas de compilación",
        None,
        "keep",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Agents you let in",
        "Agentes a los que has dejado entrar",
        "Agentes que dejaste entrar",
        "diff",
    ),
    (
        "es",
        "sandro/src/sandro/locale/es.po",
        "Let other AI agents ask Sandro",
        "Permitir que otros agentes de IA pidan acceso a Sandro",
        "Permitir que otros agentes de IA pidan a Sandro",
        "diff",
    ),
    (
        "es",
        "windisk/src/vilna_windisk/locale/es.po",
        "No cloud folders found.",
        "No se han encontrado carpetas en la nube.",
        "No hay carpetas en la nube.",
        "diff",
    ),
    ("ca", "backup/src/vilna_backup/locale/ca.po", "July", "de juliol", None, "keep"),
    (
        "ca",
        "backup/src/vilna_backup/locale/ca.po",
        "Keep system secrets in backups?",
        "Vols guardar els secrets del sistema a les còpies?",
        "Guardar els secrets del sistema a les còpies?",
        "diff",
    ),
    (
        "ca",
        "backup/src/vilna_backup/locale/ca.po",
        "Cannot list the devices",
        "No es pot mostrar la llista de dispositius",
        "No es poden llistar els dispositius",
        "diff",
    ),
    (
        "ca",
        "gloxi/po/ca.po",
        "How often?",
        "Amb quina freqüència?",
        "Cada quant?",
        "table",
    ),
    (
        "ca",
        "gloxi/po/ca.po",
        "a personal ID number",
        "un número d'identificació personal",
        "un número d'identificació",
        "table",
    ),
    ("ca", "gloxi/po/ca.po", "Auto", "Automàtic", "Auto", "table"),
    (
        "ca",
        "gloxi/po/ca.po",
        "Gloxi is ready",
        "Gloxi espera la teva pregunta",
        "Gloxi espera la pregunta",
        "diff",
    ),
    (
        "ca",
        "gloxi/po/ca.po",
        "Read answers aloud",
        "Llegeix les respostes en veu alta",
        "Llegir respostes en veu alta",
        "diff",
    ),
    ("ca", "gloxi/po/ca.po", "archives", "arxius comprimits", "comprimits", "table"),
    (
        "ca",
        "gloxi/po/ca.po",
        "Ukrainian word stress",
        "Accentuació de les paraules ucraïneses",
        "Accent de les paraules ucraïneses",
        "table",
    ),
    (
        "ca",
        "gloxi/po/ca.po",
        "The kill switch is off.",
        "L'interruptor d'emergència està apagat.",
        "Interruptor d'emergència apagat.",
        "table",
    ),
    (
        "ca",
        "gloxi/po/ca.po",
        "The kill switch is on.",
        "L'interruptor d'emergència està activat.",
        "Interruptor d'emergència activat.",
        "table",
    ),
    (
        "ca",
        "installer/src/vilna_installer/locale/ca.po",
        "Welcome to Vilna",
        "Et donem la benvinguda a Vilna",
        "Benvinguda a Vilna",
        "table",
    ),
    (
        "ca",
        "installer/src/vilna_installer/locale/ca.po",
        "Swap",
        "Intercanvi (swap)",
        "Swap",
        "table",
    ),
    (
        "ca",
        "installer/src/vilna_installer/locale/ca.po",
        "swap",
        "l'intercanvi (swap)",
        "el swap",
        "table",
    ),
    (
        "ca",
        "installer/src/vilna_installer/locale/ca.po",
        "Quit the installer?",
        "Voleu sortir de l'instal·lador?",
        "Sortir de l'instal·lador?",
        "diff",
    ),
    (
        "ca",
        "reports/feedback/src/vilna_feedback/locale/ca.po",
        "No crash reports.",
        "No hi ha informes de fallades.",
        "Cap informe de fallades.",
        "diff",
    ),
    ("ca", "sandro/src/sandro/locale/ca.po", "July", "de juliol", None, "keep"),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "No answer recorded",
        "No hi ha cap resposta registrada",
        "No hi ha resposta registrada",
        "diff",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Let Gloxi reach only this computer",
        "Deixa que Gloxi es comuniqui només amb aquest ordinador",
        "Deixa que Gloxi es connecti només amb aquest ordinador",
        "table",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Turn off the VPN kill switch",
        "Desactiva l'interruptor d'emergència de la VPN",
        None,
        "keep",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "only its own files",
        "només els seus propis fitxers",
        "només els seus fitxers",
        "table",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Pause cloud folders",
        "Posar en pausa les carpetes al núvol",
        "Pausar les carpetes al núvol",
        "diff",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Stop syncing build folders",
        "Deixar de sincronitzar les carpetes de compilació",
        "No sincronitzar carpetes de compilació",
        "diff",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Stop syncing a cloud folder",
        "Deixar de sincronitzar una carpeta del núvol",
        "No sincronitzar una carpeta del núvol",
        "diff",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Sync build folders too",
        "Sincronitzar també les carpetes de compilació",
        None,
        "keep",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Agents you let in",
        "Agents que has deixat entrar",
        "Agents amb accés",
        "table",
    ),
    (
        "ca",
        "sandro/src/sandro/locale/ca.po",
        "Let other AI agents ask Sandro",
        "Permet que altres agents d’IA demanin accés a Sandro",
        "Permet que altres agents d’IA demanin a Sandro",
        "diff",
    ),
    (
        "ca@valencia",
        "backup/src/vilna_backup/locale/ca@valencia.po",
        "July",
        "de juliol",
        None,
        "keep",
    ),
    (
        "ca@valencia",
        "backup/src/vilna_backup/locale/ca@valencia.po",
        "Keep system secrets in backups?",
        "Vols guardar els secrets del sistema a les còpies?",
        "Guardar els secrets del sistema a les còpies?",
        "diff",
    ),
    (
        "ca@valencia",
        "backup/src/vilna_backup/locale/ca@valencia.po",
        "Cannot list the devices",
        "No es pot mostrar la llista de dispositius",
        "No es poden llistar els dispositius",
        "diff",
    ),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "How often?",
        "Amb quina freqüència?",
        "Cada quant?",
        "table",
    ),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "a personal ID number",
        "un número d'identificació personal",
        "un número d'identificació",
        "table",
    ),
    ("ca@valencia", "gloxi/po/ca@valencia.po", "Auto", "Automàtic", "Auto", "table"),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "Gloxi is ready",
        "Gloxi espera la teua pregunta",
        "Gloxi espera la pregunta",
        "diff",
    ),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "Read answers aloud",
        "Llig les respostes en veu alta",
        "Llig respostes en veu alta",
        "diff",
    ),
    ("ca@valencia", "gloxi/po/ca@valencia.po", "Size", "Grandària", "Mida", "table"),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "archives",
        "arxius comprimits",
        "comprimits",
        "table",
    ),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "Ukrainian word stress",
        "Accentuació de les paraules ucraïneses",
        "Accent de les paraules ucraïneses",
        "table",
    ),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "The kill switch is off.",
        "L'interruptor d'emergència està apagat.",
        "Interruptor d'emergència apagat.",
        "table",
    ),
    (
        "ca@valencia",
        "gloxi/po/ca@valencia.po",
        "The kill switch is on.",
        "L'interruptor d'emergència està activat.",
        "Interruptor d'emergència activat.",
        "table",
    ),
    (
        "ca@valencia",
        "installer/src/vilna_installer/locale/ca@valencia.po",
        "Welcome to Vilna",
        "Et donem la benvinguda a Vilna",
        "Benvinguda a Vilna",
        "table",
    ),
    (
        "ca@valencia",
        "installer/src/vilna_installer/locale/ca@valencia.po",
        "Swap",
        "Intercanvi (swap)",
        "Swap",
        "table",
    ),
    (
        "ca@valencia",
        "installer/src/vilna_installer/locale/ca@valencia.po",
        "swap",
        "l'intercanvi (swap)",
        "el swap",
        "table",
    ),
    (
        "ca@valencia",
        "reports/feedback/src/vilna_feedback/locale/ca@valencia.po",
        "No crash reports.",
        "No hi ha informes de fallades.",
        "Cap informe de fallades.",
        "diff",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "July",
        "de juliol",
        None,
        "keep",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "No answer recorded",
        "No hi ha cap resposta registrada",
        "No hi ha resposta registrada",
        "diff",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Turn off the VPN kill switch",
        "Desactiva l'interruptor d'emergència de la VPN",
        None,
        "keep",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "only its own files",
        "només els seus propis fitxers",
        "només els seus fitxers",
        "table",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Pause cloud folders",
        "Posar en pausa les carpetes al núvol",
        "Pausar les carpetes al núvol",
        "diff",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Stop syncing build folders",
        "Deixar de sincronitzar les carpetes de compilació",
        "No sincronitzar carpetes de compilació",
        "diff",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Stop syncing a cloud folder",
        "Deixar de sincronitzar una carpeta del núvol",
        "No sincronitzar una carpeta del núvol",
        "diff",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Sync build folders too",
        "Sincronitzar també les carpetes de compilació",
        None,
        "keep",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Agents you let in",
        "Agents que has deixat entrar",
        "Agents amb accés",
        "table",
    ),
    (
        "ca@valencia",
        "sandro/src/sandro/locale/ca@valencia.po",
        "Let other AI agents ask Sandro",
        "Permet que altres agents d’IA demanen accés a Sandro",
        "Permet que altres agents d’IA demanen a Sandro",
        "diff",
    ),
    (
        "ca@valencia",
        "windisk/src/vilna_windisk/locale/ca@valencia.po",
        "No cloud folders found.",
        "No s’han trobat carpetes en el núvol.",
        "No s’han trobat carpetes al núvol.",
        "diff",
    ),
    (
        "uk",
        "gloxi/po/uk.po",
        "Copy",
        "Копіювати",
        None,
        "keep",
    ),
)

PLACEHOLDER_RE = re.compile(
    r"\\.|"
    r"\{\{|\}\}|\{[^\{\}]*\}|"
    r"%(?:\([^)]+\))?[#0\- +]?(?:\d+|\*)?(?:\.(?:\d+|\*))?[hlL]?[diouxXeEfFgGcrsa%]"
)


def _ids(rows: list[tuple[str, str, str, str, str | None, str]]) -> list[str]:
    return [f"{lang}:{Path(path).parts[0]}:{mid}" for lang, path, mid, _, _, _ in rows]


def _msgstr(path: str, msgid: str) -> str:
    catalog = pul.parse_po(pul.read_safe_text(REPO / path))
    found = [e for e in catalog.entries if e.msgid == msgid and e.msgctxt is None]
    assert len(found) == 1, (
        f"{path}: expected one entry for {msgid!r}, found {len(found)}"
    )
    return found[0].msgstr.get(0, "")


def _placeholders(text: str) -> list[str]:
    return sorted(PLACEHOLDER_RE.findall(text))


def _max_len(msgid: str) -> int:
    src = len(pul.strip_mnemonics(msgid))
    limit = (
        pul.DEFAULT_SHORT_MAX_RATIO
        if src <= pul.DEFAULT_SHORT_LIMIT
        else pul.DEFAULT_MAX_RATIO
    )
    best = 0
    for n in range(src, 10 * src + 2):
        if n / src <= limit:
            best = n
    return best


def _edge(text: str) -> tuple[str, str, str]:
    lead = text[: len(text) - len(text.lstrip())]
    trail = text[len(text.rstrip()) :]
    stripped = text.rstrip()
    punct = stripped[-1] if stripped and stripped[-1] in ".:?!" else ""
    if stripped.endswith("…"):
        punct = "…"
    return lead, trail, punct


DIFF_ROWS = [r for r in PROPOSALS if r[5] == "diff"]
SHORTER_ROWS = [r for r in PROPOSALS if r[4] is not None]


def test_every_flagged_string_is_listed() -> None:
    """The proposal table covers exactly the uk/es/ca/ca@valencia length findings."""
    config = pul.CheckConfig()
    flagged: set[tuple[str, str, str]] = set()
    for path in pul.discover_po_files([REPO]):
        lang = pul.language_of(path, None)
        if lang not in LANGS:
            continue
        rel = path.relative_to(REPO).as_posix()
        catalog = pul.parse_po(pul.read_safe_text(path))
        _, findings = pul.check_catalog(
            catalog,
            file=rel,
            component=pul.component_of(rel),
            language=lang,
            config=config,
        )
        for f in findings:
            if f.rule in {"length_ratio", "hard_limit"}:
                flagged.add((lang, rel, f.msgid))
    listed_now = set()
    for lang, path, mid, before, after, _ in PROPOSALS:
        current = _msgstr(path, mid)
        if current == before:
            listed_now.add((lang, path, mid))
        elif after is None or current != after:
            pytest.fail(f"{path}: {mid!r} has an unexpected translation {current!r}")
    assert flagged == listed_now, (
        f"unlisted flagged: {sorted(flagged - listed_now)}; "
        f"listed but not flagged: {sorted(listed_now - flagged)}"
    )


@pytest.mark.parametrize("row", SHORTER_ROWS, ids=_ids(SHORTER_ROWS))
def test_shorter_wording_keeps_placeholders_and_edges(
    row: tuple[str, str, str, str, str | None, str],
) -> None:
    _, _, msgid, before, after, _ = row
    assert after is not None
    assert _placeholders(after) == _placeholders(before)
    assert _placeholders(after) == _placeholders(msgid)
    assert _edge(after)[2] == _edge(before)[2]
    assert _edge(after)[:2] == _edge(before)[:2]
    assert len(after) < len(before)


@pytest.mark.parametrize("row", SHORTER_ROWS, ids=_ids(SHORTER_ROWS))
def test_shorter_wording_fits_the_limit(
    row: tuple[str, str, str, str, str | None, str],
) -> None:
    _, _, msgid, before, after, _ = row
    assert after is not None
    limit = _max_len(msgid)
    assert len(before) > limit, "the original must be one of the flagged strings"
    assert len(pul.strip_mnemonics(after)) <= limit


def _xfail_until_applied(row: tuple[str, str, str, str, str | None, str]) -> object:
    lang, path, mid, _, _, _ = row
    return pytest.param(
        row,
        id=f"{lang}:{Path(path).parts[0]}:{mid}",
    )


@pytest.mark.parametrize("row", [_xfail_until_applied(r) for r in DIFF_ROWS])
def test_confident_shorter_wording_is_in_the_catalogue(
    row: tuple[str, str, str, str, str | None, str],
) -> None:
    _, path, mid, _, after, _ = row
    assert _msgstr(path, mid) == after


def test_proposal_table_has_no_duplicates() -> None:
    keys = [(lang, path, mid) for lang, path, mid, _, _, _ in PROPOSALS]
    assert len(keys) == len(set(keys))
    assert {r[0] for r in PROPOSALS} == set(LANGS)
    assert all(r[5] in {"diff", "table", "keep"} for r in PROPOSALS)
    assert all((r[4] is None) == (r[5] == "keep") for r in PROPOSALS)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q", "-p", "no:cacheprovider"]))
