#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Privacy labels in plain words for the store, from the permissions of a Flatpak app (D184).

The permissions are read from text that is given to the tool, never downloaded and never
taken from a running flatpak:

* a manifest of flatpak-builder (YAML, or JSON), of which only the top-level
  `finish-args:` list is read;
* the metadata of an installed app or the output of `flatpak override --show`
  (a key file with `[Context]`, `[Session Bus Policy]`, `[System Bus Policy]` and
  `[Environment]`);
* a plain list of finish-args, one per line.

With `--overrides FILE` the user or system overrides are applied on top of the manifest,
as Flatpak applies them when the app starts (a `!` entry in the overrides removes a
permission).

The labels say what the app CAN do (the limit of its sandbox), not what it does. Each label
has a level from 0 to 3 and a word for the level ("OK", "Note", "Caution", "Warning"), so
that the level does not depend on a colour alone. The most serious label comes first. A
wider permission hides a narrower one (full access to the home folder hides "reads the home
folder"). An argument the tool does not know is never dropped: it becomes the label
"Could not be explained", and a known argument with a value that weakens the sandbox in a
way that is easy to miss is marked "Needs a closer look".

Commands:
    labels FILE|-     the labels of one manifest, metadata, overrides file or list
    explain ARGS...   the labels of finish-args given on the command line
    list              the labels the tool knows, in the three languages

Languages: the labels are written in uk, en and es. The messages of the command line are
English gettext keys (domain `vilna-privacy-labels`).

Limits: a file of at most 1 MiB, a line of at most 8 KiB, at most 5000 finish-args, JSON
nested at most 32 levels, at most 200 labels shown. Symbolic links, folders and FIFOs are
not read. Nothing is written, nothing is run, nothing is read from the network.

The command line works only with VILNA_PRIVACY_LABELS=1 (off by default); --help works
always.

Run: python3 tools/privacy_labels.py labels FILE|- [--overrides FILE] [--lang uk|en|es|all]
         [--json] [--strict]
     python3 tools/privacy_labels.py explain [--lang ...] [--json] [--strict] -- ARGS...
     python3 tools/privacy_labels.py list [--lang ...] [--json]
Exit code: 0 every permission is explained, 1 some permission could not be explained or
needs a closer look, or --strict and a label of level 3, 2 wrong call, switched off, or an
input that cannot be read or parsed.
"""

from __future__ import annotations

import argparse
import gettext
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = [
    "LABELS",
    "InputError",
    "Label",
    "Permissions",
    "Report",
    "labels_for",
    "main",
    "metadata_ops",
    "parse_args_list",
    "parse_manifest",
    "parse_text",
    "render",
]

ENV_FLAG = "VILNA_PRIVACY_LABELS"
DOMAIN = "vilna-privacy-labels"
LANGS = ("uk", "en", "es")

MAX_BYTES = 1024 * 1024
MAX_LINE = 8 * 1024
MAX_ARGS = 5000
MAX_JSON_DEPTH = 32
MAX_LABELS = 200
MAX_SHOWN = 60
MAX_FINISH_INDENT = 16

OK, NOTE, CAUTION, WARNING = 0, 1, 2, 3


def N_(text: str) -> str:
    """Marks a sentence for gettext without translating it."""
    return text


class Translator:
    """gettext of the domain; without a catalogue the English key is used."""

    def __init__(self, lang: str | None = None, localedir: str | None = None) -> None:
        try:
            self._t: gettext.NullTranslations = gettext.translation(
                DOMAIN,
                localedir=localedir,
                languages=[lang] if lang else None,
                fallback=True,
            )
        except (OSError, ValueError):
            self._t = gettext.NullTranslations()

    def __call__(self, text: str) -> str:
        got = self._t.gettext(text)
        if not isinstance(got, str):
            return text
        if sorted(_PLACEHOLDER.findall(got)) != sorted(_PLACEHOLDER.findall(text)):
            return text
        return got


_PLACEHOLDER = re.compile(r"\{[a-z_]+\}")
ENGLISH = Translator()

M: dict[str, str] = {
    "bad_utf8": N_("the input is not UTF-8."),
    "bom": N_("the input starts with a byte order mark."),
    "nul": N_("the input contains a NUL byte."),
    "too_big": N_("the input is larger than {limit} bytes."),
    "long_line": N_("line {line} is longer than {limit} bytes."),
    "deep": N_("the JSON is nested deeper than {limit}."),
    "bad_json": N_("the manifest is not valid JSON ({why})."),
    "json_manifest": N_("the JSON manifest must be an object."),
    "json_args": N_("finish-args in the JSON manifest must be a list of strings."),
    "json_duplicate": N_("the key {key} is written twice in the JSON manifest."),
    "too_many_args": N_("more than {limit} finish-args."),
    "unknown_format": N_(
        "the input is neither a manifest, nor Flatpak metadata or overrides, nor a list of "
        "finish-args."
    ),
    "tabs": N_("line {line}: a tab is used for indentation."),
    "bad_item": N_("line {line}: a finish-args item must be one string."),
    "yaml_feature": N_("line {line}: anchors, aliases and tags are not read in finish-args."),
    "nested_item": N_("line {line}: a nested list or mapping in finish-args."),
    "args_not_list": N_("line {line}: finish-args must be a list."),
    "duplicate_finish": N_("line {line}: finish-args is written twice."),
    "block_scalar": N_("line {line}: a block scalar in finish-args."),
    "unterminated": N_("line {line}: a quoted string is not closed."),
    "keyfile_line": N_("line {line}: not a group header, a key=value line or a comment."),
    "keyfile_group": N_("line {line}: a key outside any group."),
    "duplicate_group": N_("line {line}: the group [{group}] is written twice."),
    "duplicate_key": N_("line {line}: the key {key} is written twice in [{group}]."),
    "bad_key": N_("line {line}: a key that is not a name."),
    "missing": N_("the file does not exist."),
    "denied": N_("the file cannot be read: permission denied."),
    "not_regular": N_("not a regular file (a folder, a pipe, a device or a symbolic link)."),
    "cannot_read": N_("the file cannot be read ({why})."),
    "bad_stdin": N_("standard input cannot be read ({why})."),
    "switched_off": N_(
        "The privacy labels tool is switched off. Set VILNA_PRIVACY_LABELS=1 to use it."
    ),
    "bad_lang": N_("--lang must be uk, en, es or all."),
    "no_input": N_("give exactly one file (or - for standard input) for labels."),
    "no_args": N_("give finish-args after explain, for example: explain -- --share=network"),
    "options_after_ddash": N_(
        "options such as --lang must come before --; after -- everything is a finish-arg."
    ),
    "overrides_format": N_("--overrides must be Flatpak metadata or an overrides file."),
}

# --- the labels ----------------------------------------------------------------------------

# id -> (level, {lang: text}, {lang: explanation})
LABELS: dict[str, tuple[int, dict[str, str], dict[str, str]]] = {
    "host-access": (
        3,
        {
            "en": "Can run commands outside its sandbox, on your system",
            "uk": "Може запускати команди поза пісочницею, у вашій системі",
            "es": "Puede ejecutar órdenes fuera de su aislamiento, en su sistema",
        },
        {
            "en": "It may talk to the Flatpak service, which can start programs on the system "
            "itself (flatpak-spawn --host). The sandbox then no longer limits it.",
            "uk": "Може звертатися до служби Flatpak, яка вміє запускати програми в самій "
            "системі (flatpak-spawn --host). Тоді пісочниця його більше не обмежує.",
            "es": "Puede hablar con el servicio Flatpak, que puede iniciar programas en el "
            "propio sistema (flatpak-spawn --host). Entonces el aislamiento ya no lo limita.",
        },
    ),
    "system-bus": (
        3,
        {
            "en": "Has full access to system services",
            "uk": "Має повний доступ до служб системи",
            "es": "Tiene acceso completo a los servicios del sistema",
        },
        {
            "en": "It can talk to every service of the system bus, not only the ones it needs.",
            "uk": "Може звертатися до всіх служб системної шини, а не лише до потрібних йому.",
            "es": "Puede hablar con todos los servicios del bus del sistema, no solo con los "
            "que necesita.",
        },
    ),
    "session-bus": (
        3,
        {
            "en": "Has full access to the services of your session",
            "uk": "Має повний доступ до служб вашого сеансу",
            "es": "Tiene acceso completo a los servicios de su sesión",
        },
        {
            "en": "It can talk to every program and service of your session, including the "
            "password store.",
            "uk": "Може звертатися до всіх програм і служб вашого сеансу, зокрема до сховища "
            "паролів.",
            "es": "Puede hablar con todos los programas y servicios de su sesión, incluido el "
            "almacén de contraseñas.",
        },
    ),
    "filesystem-full": (
        3,
        {
            "en": "Sees all your files: can read and change files across the whole system",
            "uk": "Бачить усі ваші файли: читає й змінює файли в усій системі",
            "es": "Ve todos sus archivos: puede leer y cambiar archivos en todo el sistema",
        },
        {
            "en": "It sees all your files and the files of the system, and can change them.",
            "uk": "Бачить усі ваші файли й файли системи та може їх змінювати.",
            "es": "Ve todos sus archivos y los del sistema, y puede cambiarlos.",
        },
    ),
    "home-full": (
        3,
        {
            "en": "Sees all your files: can read and change all files in your home folder",
            "uk": "Бачить усі ваші файли: читає й змінює все у вашій домашній теці",
            "es": "Ve todos sus archivos: puede leer y cambiar todo en su carpeta personal",
        },
        {
            "en": "Your documents, photos and the settings other apps keep in your home folder "
            "are open to it.",
            "uk": "Йому відкриті ваші документи, фото й налаштування, які інші програми "
            "зберігають у домашній теці.",
            "es": "Sus documentos, fotos y los ajustes que otras aplicaciones guardan en su "
            "carpeta personal quedan a su alcance.",
        },
    ),
    "ssh-keys": (
        3,
        {
            "en": "Can use your SSH keys",
            "uk": "Може користуватися вашими ключами SSH",
            "es": "Puede usar sus claves SSH",
        },
        {
            "en": "Through the SSH agent it can sign in to servers with your keys, without "
            "seeing the keys themselves.",
            "uk": "Через агент SSH може входити на сервери вашими ключами, не бачачи самих ключів.",
            "es": "A través del agente SSH puede entrar en servidores con sus claves, sin ver "
            "las claves mismas.",
        },
    ),
    "gpg-keys": (
        3,
        {
            "en": "Can use your GnuPG keys",
            "uk": "Може користуватися вашими ключами GnuPG",
            "es": "Puede usar sus claves GnuPG",
        },
        {
            "en": "Through the GnuPG agent it can sign or decrypt with your keys.",
            "uk": "Через агент GnuPG може підписувати чи розшифровувати вашими ключами.",
            "es": "A través del agente GnuPG puede firmar o descifrar con sus claves.",
        },
    ),
    "keyring": (
        3,
        {
            "en": "Can reach the stored passwords of your keyring",
            "uk": "Може дістатися до паролів у вашій зв'язці ключів",
            "es": "Puede acceder a las contraseñas guardadas en su depósito de claves",
        },
        {
            "en": "It may talk to the secret service, where apps keep saved passwords.",
            "uk": "Може звертатися до служби секретів, де програми зберігають паролі.",
            "es": "Puede hablar con el servicio de secretos, donde las aplicaciones guardan "
            "las contraseñas.",
        },
    ),
    "system-devices": (
        3,
        {
            "en": "Uses system devices such as disks",
            "uk": "Користується пристроями системи, як-от диски",
            "es": "Usa dispositivos del sistema, como los discos",
        },
        {
            "en": "It sees the devices of the system directly, including disks.",
            "uk": "Бачить пристрої системи безпосередньо, зокрема диски.",
            "es": "Ve directamente los dispositivos del sistema, incluidos los discos.",
        },
    ),
    "filesystem-read": (
        2,
        {
            "en": "Sees all your files: can read files across the whole system",
            "uk": "Бачить усі ваші файли: читає файли в усій системі",
            "es": "Ve todos sus archivos: puede leer archivos en todo el sistema",
        },
        {
            "en": "It sees all your files and the files of the system, but cannot change them.",
            "uk": "Бачить усі ваші файли й файли системи, але не може їх змінювати.",
            "es": "Ve todos sus archivos y los del sistema, pero no puede cambiarlos.",
        },
    ),
    "home-read": (
        2,
        {
            "en": "Sees all your files: can read files in your home folder",
            "uk": "Бачить усі ваші файли: читає файли у вашій домашній теці",
            "es": "Ve todos sus archivos: puede leer archivos de su carpeta personal",
        },
        {
            "en": "It sees your documents and photos, but cannot change them.",
            "uk": "Бачить ваші документи й фото, але не може їх змінювати.",
            "es": "Ve sus documentos y fotos, pero no puede cambiarlos.",
        },
    ),
    "owns-name": (
        2,
        {
            "en": "Can pose as a service for other programs",
            "uk": "Може видавати себе за службу для інших програм",
            "es": "Puede hacerse pasar por un servicio ante otros programas",
        },
        {
            "en": "It may own a name on the session or system bus, so other programs may talk "
            "to it thinking it is another service: {names}.",
            "uk": "Може володіти ім'ям на шині сеансу чи системи, тож інші програми можуть "
            "звертатися до нього, вважаючи його іншою службою: {names}.",
            "es": "Puede poseer un nombre en el bus de sesión o del sistema, así que otros "
            "programas pueden hablar con ella creyendo que es otro servicio: {names}.",
        },
    ),
    "microphone": (
        2,
        {
            "en": "Can listen to the microphone and play sound",
            "uk": "Може слухати мікрофон і відтворювати звук",
            "es": "Puede escuchar el micrófono y reproducir sonido",
        },
        {
            "en": "Through the sound service it can record from the microphone and play sound.",
            "uk": "Через звукову службу може записувати з мікрофона й відтворювати звук.",
            "es": "A través del servicio de sonido puede grabar desde el micrófono y "
            "reproducir sonido.",
        },
    ),
    "audio-devices": (
        2,
        {
            "en": "Uses the microphone and speakers directly",
            "uk": "Напряму користується мікрофоном і динаміками",
            "es": "Usa directamente el micrófono y los altavoces",
        },
        {
            "en": "It sees the sound devices of the system, not only through the sound service.",
            "uk": "Бачить звукові пристрої системи, а не лише через звукову службу.",
            "es": "Ve los dispositivos de sonido del sistema, no solo a través del servicio "
            "de sonido.",
        },
    ),
    "devices": (
        2,
        {
            "en": "Uses devices such as a camera or USB",
            "uk": "Користується пристроями, як-от камера й USB",
            "es": "Usa dispositivos como una cámara o USB",
        },
        {
            "en": "It sees devices such as cameras, scanners and USB devices.",
            "uk": "Бачить пристрої, як-от камери, сканери й пристрої USB.",
            "es": "Ve dispositivos como cámaras, escáneres y dispositivos USB.",
        },
    ),
    "bluetooth": (
        2,
        {
            "en": "Can use Bluetooth devices nearby",
            "uk": "Може користуватися пристроями Bluetooth поруч",
            "es": "Puede usar dispositivos Bluetooth cercanos",
        },
        {
            "en": "It can find and connect to Bluetooth devices around the computer.",
            "uk": "Може знаходити пристрої Bluetooth навколо комп'ютера й підключатися до них.",
            "es": "Puede encontrar dispositivos Bluetooth alrededor del equipo y conectarse "
            "a ellos.",
        },
    ),
    "smart-cards": (
        2,
        {
            "en": "Can use smart cards and security keys",
            "uk": "Може користуватися смарт-картками й ключами безпеки",
            "es": "Puede usar tarjetas inteligentes y llaves de seguridad",
        },
        {
            "en": "It can talk to smart cards and security keys plugged into the computer.",
            "uk": "Може звертатися до смарт-карток і ключів безпеки, підключених до комп'ютера.",
            "es": "Puede comunicarse con tarjetas inteligentes y llaves de seguridad "
            "conectadas al equipo.",
        },
    ),
    "screen": (
        2,
        {
            "en": "Can see what is on your screen and read keys typed in other apps",
            "uk": "Бачить вміст екрана й може читати клавіші, набрані в інших програмах",
            "es": "Puede ver lo que hay en su pantalla y leer las teclas escritas en otras "
            "aplicaciones",
        },
        {
            "en": "It draws its windows the old way (X11). On X11 any program can watch the "
            "other windows and the keyboard.",
            "uk": "Показує вікна старим способом (X11). В X11 будь-яка програма може "
            "спостерігати за іншими вікнами й клавіатурою.",
            "es": "Dibuja sus ventanas a la manera antigua (X11). En X11 cualquier programa "
            "puede observar las otras ventanas y el teclado.",
        },
    ),
    "downloads-full": (
        2,
        {
            "en": "Can read and change files in Downloads",
            "uk": "Читає й змінює файли в Завантаженнях",
            "es": "Puede leer y cambiar archivos en Descargas",
        },
        {
            "en": "It can open and change the files you downloaded.",
            "uk": "Може відкривати й змінювати файли, які ви завантажили.",
            "es": "Puede abrir y cambiar los archivos que ha descargado.",
        },
    ),
    "folders-full": (
        2,
        {
            "en": "Can read and change files in some of your folders",
            "uk": "Читає й змінює файли в деяких ваших теках",
            "es": "Puede leer y cambiar archivos en algunas de sus carpetas",
        },
        {
            "en": "The folders its author chose are open to it: {paths}.",
            "uk": "Йому відкриті теки, які вибрав його автор: {paths}.",
            "es": "Tiene acceso a las carpetas que eligió su autor: {paths}.",
        },
    ),
    "folders-read": (
        2,
        {
            "en": "Can read files in some of your folders",
            "uk": "Читає файли в деяких ваших теках",
            "es": "Puede leer archivos en algunas de sus carpetas",
        },
        {
            "en": "It can open, but not change, the folders its author chose: {paths}.",
            "uk": "Може відкривати, але не змінювати, теки, які вибрав його автор: {paths}.",
            "es": "Puede abrir, pero no cambiar, las carpetas que eligió su autor: {paths}.",
        },
    ),
    "system-files": (
        2,
        {
            "en": "Can reach folders outside your home folder",
            "uk": "Має доступ до тек поза вашою домашньою текою",
            "es": "Puede acceder a carpetas fuera de su carpeta personal",
        },
        {
            "en": "It sees folders of the system or removable drives: {paths}.",
            "uk": "Бачить теки системи чи знімні носії: {paths}.",
            "es": "Ve carpetas del sistema o unidades extraíbles: {paths}.",
        },
    ),
    "system-service": (
        2,
        {
            "en": "Can talk to some services of the system",
            "uk": "Може звертатися до деяких служб системи",
            "es": "Puede hablar con algunos servicios del sistema",
        },
        {
            "en": "It may talk only to the system services named by its author: {names}.",
            "uk": "Може звертатися лише до системних служб, які назвав його автор: {names}.",
            "es": "Solo puede hablar con los servicios del sistema que nombró su autor: {names}.",
        },
    ),
    "look-closer": (
        2,
        {
            "en": "Needs a closer look",
            "uk": "Потребує уважнішої перевірки",
            "es": "Necesita una revisión más atenta",
        },
        {
            "en": "This permission is known, but its value can weaken the sandbox in a way "
            "that is easy to miss: {items}.",
            "uk": "Цей дозвіл відомий, але його значення може послабити пісочницю так, що це "
            "легко пропустити: {items}.",
            "es": "Este permiso es conocido, pero su valor puede debilitar el aislamiento de "
            "una forma fácil de pasar por alto: {items}.",
        },
    ),
    "unexplained": (
        2,
        {
            "en": "Could not be explained",
            "uk": "Не вдалося пояснити",
            "es": "No se pudo explicar",
        },
        {
            "en": "The tool does not know this permission, so it does not say that it is "
            "harmless: {items}.",
            "uk": "Інструмент не знає цього дозволу, тому не каже, що він нешкідливий: {items}.",
            "es": "La herramienta no conoce este permiso, así que no dice que sea inofensivo: "
            "{items}.",
        },
    ),
    "session-service": (
        1,
        {
            "en": "Can talk to some programs and services of your session",
            "uk": "Може звертатися до деяких програм і служб вашого сеансу",
            "es": "Puede hablar con algunos programas y servicios de su sesión",
        },
        {
            "en": "It may talk only to the services named by its author: {names}.",
            "uk": "Може звертатися лише до служб, які назвав його автор: {names}.",
            "es": "Solo puede hablar con los servicios que nombró su autor: {names}.",
        },
    ),
    "downloads-read": (
        1,
        {
            "en": "Can read files in Downloads",
            "uk": "Читає файли в Завантаженнях",
            "es": "Puede leer archivos en Descargas",
        },
        {
            "en": "It can open, but not change, the files you downloaded.",
            "uk": "Може відкривати, але не змінювати, файли, які ви завантажили.",
            "es": "Puede abrir, pero no cambiar, los archivos que ha descargado.",
        },
    ),
    "settings": (
        1,
        {
            "en": "Can read or change desktop settings",
            "uk": "Може читати чи змінювати налаштування стільниці",
            "es": "Puede leer o cambiar los ajustes del escritorio",
        },
        {
            "en": "It reaches the settings store of the desktop (dconf), not your documents.",
            "uk": "Дістається до сховища налаштувань стільниці (dconf), а не до ваших документів.",
            "es": "Accede al almacén de ajustes del escritorio (dconf), no a sus documentos.",
        },
    ),
    "network": (
        1,
        {
            "en": "Can use the internet",
            "uk": "Може ходити в інтернет",
            "es": "Puede acceder a internet",
        },
        {
            "en": "It can connect to servers on the internet and in the local network.",
            "uk": "Може з'єднуватися із серверами в інтернеті та в локальній мережі.",
            "es": "Puede conectarse a servidores en internet y en la red local.",
        },
    ),
    "devel": (
        1,
        {
            "en": "Runs in developer mode, which weakens its sandbox",
            "uk": "Працює в режимі розробника, який послаблює пісочницю",
            "es": "Funciona en modo de desarrollo, que debilita su aislamiento",
        },
        {
            "en": "Developer mode lets the app watch and change its own processes.",
            "uk": "Режим розробника дозволяє програмі стежити за власними процесами й "
            "змінювати їх.",
            "es": "El modo de desarrollo permite a la aplicación observar y cambiar sus "
            "propios procesos.",
        },
    ),
    "environment": (
        1,
        {
            "en": "Starts with environment variables set by its author",
            "uk": "Запускається зі змінними середовища, які задав його автор",
            "es": "Se inicia con variables de entorno definidas por su autor",
        },
        {
            "en": "Environment variables change how the app and its libraries behave: {names}.",
            "uk": "Змінні середовища змінюють поведінку програми та її бібліотек: {names}.",
            "es": "Las variables de entorno cambian cómo se comportan la aplicación y sus "
            "bibliotecas: {names}.",
        },
    ),
    "persist": (
        0,
        {
            "en": "Keeps its own data in a hidden folder in your home folder",
            "uk": "Зберігає власні дані в прихованій теці у вашій домашній теці",
            "es": "Guarda sus propios datos en una carpeta oculta de su carpeta personal",
        },
        {
            "en": "The folder belongs to the app; it does not open your other files: {paths}.",
            "uk": "Тека належить програмі; інші ваші файли вона не відкриває: {paths}.",
            "es": "La carpeta pertenece a la aplicación; no abre sus otros archivos: {paths}.",
        },
    ),
    "display": (
        0,
        {
            "en": "Shows windows on the screen",
            "uk": "Показує вікна на екрані",
            "es": "Muestra ventanas en la pantalla",
        },
        {
            "en": "It draws its windows the Wayland way, which keeps other windows and the "
            "keyboard out of its reach.",
            "uk": "Показує вікна способом Wayland, який не дає йому доступу до інших вікон "
            "і клавіатури.",
            "es": "Dibuja sus ventanas con Wayland, que mantiene las otras ventanas y el "
            "teclado fuera de su alcance.",
        },
    ),
    "graphics": (
        0,
        {
            "en": "Uses the graphics card",
            "uk": "Користується відеокартою",
            "es": "Usa la tarjeta gráfica",
        },
        {
            "en": "It uses the graphics card to draw faster.",
            "uk": "Використовує відеокарту, щоб малювати швидше.",
            "es": "Usa la tarjeta gráfica para dibujar más rápido.",
        },
    ),
    "printing": (
        0,
        {
            "en": "Can print",
            "uk": "Може друкувати",
            "es": "Puede imprimir",
        },
        {
            "en": "It can send documents to the printers of the system.",
            "uk": "Може надсилати документи на принтери системи.",
            "es": "Puede enviar documentos a las impresoras del sistema.",
        },
    ),
    "shared-memory": (
        0,
        {
            "en": "Shares memory with programs outside its sandbox",
            "uk": "Спільно використовує пам'ять із програмами поза пісочницею",
            "es": "Comparte memoria con programas fuera de su aislamiento",
        },
        {
            "en": "Shared memory is used by older window systems and some libraries.",
            "uk": "Спільну пам'ять використовують старіші віконні системи й деякі бібліотеки.",
            "es": "La memoria compartida la usan sistemas de ventanas antiguos y algunas "
            "bibliotecas.",
        },
    ),
    "no-network": (
        0,
        {
            "en": "Cannot use the internet",
            "uk": "Не має доступу до інтернету",
            "es": "No tiene acceso a internet",
        },
        {
            "en": "It has no network permission and no way around it through system services.",
            "uk": "Не має дозволу на мережу й не може обійти це через служби системи.",
            "es": "No tiene permiso de red ni forma de evitarlo a través de servicios del sistema.",
        },
    ),
    "isolated": (
        0,
        {
            "en": "Runs in isolation: no internet, none of your files, no devices",
            "uk": "Працює в ізоляції: без інтернету, ваших файлів і пристроїв",
            "es": "Funciona aislada: sin internet, sin sus archivos, sin dispositivos",
        },
        {
            "en": "The app asks for no permission that reaches your data.",
            "uk": "Програма не просить жодного дозволу, що сягає ваших даних.",
            "es": "La aplicación no pide ningún permiso que alcance sus datos.",
        },
    ),
}

LEVEL_WORDS: dict[str, tuple[str, str, str, str]] = {
    "en": ("OK", "Note", "Caution", "Warning"),
    "uk": ("Гаразд", "До відома", "Обережно", "Увага"),
    "es": ("Correcto", "Nota", "Precaución", "Atención"),
}

ORDER = list(LABELS)

# --- safe display --------------------------------------------------------------------------

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def shown(value: Any, limit: int = MAX_SHOWN) -> str:
    """A value from the input, safe to print: no control, hidden or bidi characters, short."""
    text = value if isinstance(value, str) else str(value)
    out = []
    for ch in text[: limit + 1]:
        if ch != " " and (unicodedata.category(ch) in _HIDDEN_CATEGORIES or ch.isspace()):
            out.append(f"\\u{ord(ch):04x}" if ord(ch) <= 0xFFFF else f"\\U{ord(ch):08x}")
        else:
            out.append(ch)
    s = "".join(out)
    if len(text) > limit:
        s = s[:limit] + "..."
    return s


def _join(items: Iterable[str]) -> str:
    seen: list[str] = []
    for item in items:
        s = shown(item, 40)
        if s not in seen:
            seen.append(s)
    if len(seen) > 8:
        return ", ".join(seen[:8]) + ", ..."
    return ", ".join(seen)


class InputError(Exception):
    """The input cannot be read or parsed at all. Exit code 2."""

    def __init__(self, code: str, /, **params: Any) -> None:
        super().__init__(code)
        self.key = code
        self.params = params


def format_input_error(e: InputError, t: Translator = ENGLISH) -> str:
    key = M.get(e.key, e.key)
    params = {k: (shown(v, 200) if isinstance(v, str) else v) for k, v in e.params.items()}
    try:
        return t(key).format(**params)
    except (KeyError, IndexError, ValueError):
        return key


# --- reading -------------------------------------------------------------------------------


def _open_regular(path: str) -> int:
    """Open a regular file without following a link and without blocking on a FIFO."""
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    flags |= getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        raise InputError("missing") from None
    except PermissionError:
        raise InputError("denied") from None
    except OSError as e:
        if getattr(e, "errno", None) in (40, 62):  # ELOOP: a symbolic link
            raise InputError("not_regular") from None
        raise InputError("cannot_read", why=type(e).__name__) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise InputError("not_regular")
    except BaseException:
        os.close(fd)
        raise
    return fd


def read_bytes(path: str, limit: int = MAX_BYTES) -> bytes:
    if path == "-":
        return _read_stdin(limit)
    fd = _open_regular(path)
    try:
        chunks = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise InputError("too_big", limit=limit)
            chunks.append(chunk)
        return b"".join(chunks)
    except OSError as e:
        raise InputError("cannot_read", why=type(e).__name__) from None
    finally:
        os.close(fd)


def _read_stdin(limit: int) -> bytes:
    try:
        data = sys.stdin.buffer.read(limit + 1)
    except (OSError, ValueError, AttributeError) as e:
        raise InputError("bad_stdin", why=type(e).__name__) from None
    if len(data) > limit:
        raise InputError("too_big", limit=limit)
    return data


def decode(data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise InputError("too_big", limit=MAX_BYTES)
    if b"\x00" in data:
        raise InputError("nul")
    if data.startswith(b"\xef\xbb\xbf"):
        raise InputError("bom")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise InputError("bad_utf8") from None
    for number, line in enumerate(text.split("\n"), 1):
        if len(line.encode("utf-8")) > MAX_LINE:
            raise InputError("long_line", line=number, limit=MAX_LINE)
    return text


# --- permissions as a state ------------------------------------------------------------------

_FS_MODES = ("rw", "ro", "create")
_BUS_POLICIES = ("none", "see", "talk", "own")


@dataclass
class Permissions:
    """The effective permissions after all finish-args or metadata keys are applied."""

    shared: set[str] = field(default_factory=set)
    sockets: set[str] = field(default_factory=set)
    devices: set[str] = field(default_factory=set)
    features: set[str] = field(default_factory=set)
    filesystems: dict[str, str] = field(default_factory=dict)
    persist: list[str] = field(default_factory=list)
    session_bus: dict[str, str] = field(default_factory=dict)
    system_bus: dict[str, str] = field(default_factory=dict)
    env: dict[str, str] = field(default_factory=dict)
    unexplained: list[str] = field(default_factory=list)
    look_closer: list[str] = field(default_factory=list)


_SHARES = frozenset({"network", "ipc"})
_SOCKETS = frozenset(
    {
        "x11",
        "wayland",
        "fallback-x11",
        "pulseaudio",
        "session-bus",
        "system-bus",
        "ssh-auth",
        "pcsc",
        "cups",
        "gpg-agent",
        "inherit-wayland-socket",
    }
)
_DEVICES = frozenset({"dri", "kvm", "shm", "all", "input", "usb"})
_FEATURES = frozenset({"devel", "multiarch", "bluetooth", "canbus", "per-app-dev-shm"})
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_BUS_NAME = re.compile(r":?[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*(\.\*)?")
_FLATPAK_SERVICE = "org.freedesktop.Flatpak"


def _ascii_plain(text: str) -> bool:
    return all(0x20 < ord(ch) < 0x7F for ch in text)


def _unknown(p: Permissions, item: str) -> None:
    if len(p.unexplained) < MAX_LABELS:
        p.unexplained.append(item)


def _closer(p: Permissions, item: str) -> None:
    if len(p.look_closer) < MAX_LABELS:
        p.look_closer.append(item)


def _split_fs(value: str) -> tuple[str, str]:
    path, mode = value, "rw"
    if ":" in value:
        head, _, tail = value.rpartition(":")
        if tail in _FS_MODES and head:
            path, mode = head, tail
    return path, mode


def apply_finish_arg(p: Permissions, arg: str) -> None:
    """Apply one finish-arg to the state. Unknown or odd arguments are recorded, not dropped."""
    raw = arg
    arg = arg.strip()
    if not arg:
        return
    if not _ascii_plain(arg) or not arg.startswith("--") or "=" not in arg:
        _unknown(p, raw)
        return
    option, _, value = arg[2:].partition("=")
    if option in ("share", "unshare"):
        if value in _SHARES:
            (p.shared.add if option == "share" else p.shared.discard)(value)
        else:
            _unknown(p, raw)
    elif option in ("socket", "nosocket"):
        if value in _SOCKETS:
            (p.sockets.add if option == "socket" else p.sockets.discard)(value)
        else:
            _unknown(p, raw)
    elif option in ("device", "nodevice"):
        if value in _DEVICES:
            (p.devices.add if option == "device" else p.devices.discard)(value)
        else:
            _unknown(p, raw)
    elif option in ("allow", "disallow"):
        if value in _FEATURES:
            (p.features.add if option == "allow" else p.features.discard)(value)
        else:
            _unknown(p, raw)
    elif option == "filesystem":
        _add_fs(p, value, raw)
    elif option == "nofilesystem":
        path, _mode = _split_fs(value)
        if not path:
            _unknown(p, raw)
        else:
            p.filesystems.pop(path, None)
    elif option == "persist":
        if value and value not in p.persist:
            p.persist.append(value)
    elif option == "unset-env":
        if _NAME.fullmatch(value):
            p.env.pop(value, None)
        else:
            _unknown(p, raw)
    elif option == "env":
        name, eq, val = value.partition("=")
        if not eq or not _NAME.fullmatch(name):
            _unknown(p, raw)
            return
        p.env[name] = val
    elif option in (
        "talk-name",
        "own-name",
        "system-talk-name",
        "system-own-name",
        "no-talk-name",
        "no-own-name",
        "no-system-talk-name",
        "no-system-own-name",
    ):
        _bus(p, option, value, raw)
    else:
        _unknown(p, raw)


def _add_fs(p: Permissions, value: str, raw: str) -> None:
    path, mode = _split_fs(value)
    if not path or path.startswith("!") or ":" in path:
        _unknown(p, raw)
        return
    if path.startswith("~") and path != "~" and not path.startswith("~/"):
        # ~other-user: another person's home folder
        _closer(p, raw)
    p.filesystems[path] = mode


def _bus(p: Permissions, option: str, value: str, raw: str) -> None:
    remove = option.startswith("no-")
    system = "system" in option
    own = "own-name" in option
    table = p.system_bus if system else p.session_bus
    if not value or not _BUS_NAME.fullmatch(value):
        _unknown(p, raw)
        return
    if remove:
        current = table.get(value)
        if own and current == "own":
            table[value] = "talk"
        elif not own:
            table.pop(value, None)
        return
    if own:
        table[value] = "own"
    elif table.get(value) != "own":
        table[value] = "talk"
    if value.startswith(_FLATPAK_SERVICE + ".") or value == _FLATPAK_SERVICE + ".*":
        _closer(p, raw)


def parse_args_list(args: Iterable[str]) -> Permissions:
    p = Permissions()
    apply_args(p, args)
    return p


def apply_args(p: Permissions, args: Iterable[str]) -> None:
    count = 0
    for arg in args:
        if not arg.strip() or arg.strip().startswith("#"):
            continue
        count += 1
        if count > MAX_ARGS:
            raise InputError("too_many_args", limit=MAX_ARGS)
        apply_finish_arg(p, arg)


# --- manifests (YAML subset and JSON) -----------------------------------------------------

_FINISH = re.compile(r"^finish-args\s*:(.*)$")
_TOP_KEY = re.compile(r"^(id|app-id|runtime|sdk|command|modules)\s*:")


def _strip_comment(text: str) -> str:
    out = []
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            out.append(ch)
            if quote == '"' and ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif ch == "#" and (i == 0 or text[i - 1] in " \t"):
            break
        else:
            out.append(ch)
        i += 1
    if quote:
        raise ValueError("unterminated")
    return "".join(out).rstrip()


def _scalar(text: str, line: int) -> str:
    text = text.strip()
    if not text:
        raise InputError("bad_item", line=line)
    if text[0] in "&*!":
        raise InputError("yaml_feature", line=line)
    if text[0] in "|>":
        raise InputError("block_scalar", line=line)
    if text[0] in "[{":
        raise InputError("nested_item", line=line)
    if text[0] == '"':
        try:
            value = json.loads(text)
        except ValueError:
            raise InputError("bad_item", line=line) from None
        if not isinstance(value, str):
            raise InputError("bad_item", line=line)
        return value
    if text[0] == "'":
        if len(text) < 2 or text[-1] != "'":
            raise InputError("bad_item", line=line)
        inner = text[1:-1]
        if "'" in inner.replace("''", ""):
            raise InputError("bad_item", line=line)
        return inner.replace("''", "'")
    if text[-1] in "\"'":
        raise InputError("bad_item", line=line)
    if ": " in text or text.endswith(":"):
        raise InputError("nested_item", line=line)  # a plain scalar that is a mapping
    return text


def _flow_list(text: str, line: int) -> list[str]:
    text = text.strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise InputError("args_not_list", line=line)
    inner = text[1:-1]
    items: list[str] = []
    buf = ""
    quote = ""
    for ch in inner:
        if quote:
            buf += ch
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
            buf += ch
        elif ch == ",":
            items.append(buf)
            buf = ""
        elif ch in "[]{}":
            raise InputError("nested_item", line=line)
        else:
            buf += ch
    if quote:
        raise InputError("unterminated", line=line)
    if buf.strip() or items:
        items.append(buf)
    result = []
    for item in items:
        if not item.strip():
            if len(items) == 1:
                return []
            raise InputError("bad_item", line=line)
        result.append(_scalar(item, line))
    return result


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def parse_manifest(text: str) -> list[str]:
    """The top-level finish-args of a YAML manifest. Other keys are not read."""
    lines = text.split("\n")
    found: list[str] | None = None
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i].rstrip("\r")
        m = _FINISH.match(line)
        if not m:
            i += 1
            continue
        if found is not None:
            raise InputError("duplicate_finish", line=i + 1)
        try:
            rest = _strip_comment(m.group(1)).strip()
        except ValueError:
            raise InputError("unterminated", line=i + 1) from None
        items: list[str] = []
        if rest:
            if rest[0] in "|>":
                raise InputError("block_scalar", line=i + 1)
            if rest[0] in "&*!":
                raise InputError("yaml_feature", line=i + 1)
            items = _flow_list(rest, i + 1)
            found = items
            i += 1
            continue
        i += 1
        item_indent: int | None = None
        while i < n:
            cur = lines[i].rstrip("\r")
            stripped = cur.strip()
            if not stripped or stripped.startswith("#"):
                i += 1
                continue
            lead = cur[: len(cur) - len(cur.lstrip(" \t"))]
            if "\t" in lead:
                raise InputError("tabs", line=i + 1)
            ind = _indent(cur)
            is_item = stripped.startswith("- ") or stripped == "-"
            if ind == 0 and not is_item:
                break
            if not is_item:
                raise InputError("bad_item", line=i + 1)
            if item_indent is None:
                item_indent = ind
                if ind > MAX_FINISH_INDENT:
                    raise InputError("nested_item", line=i + 1)
            if ind != item_indent:
                raise InputError("nested_item", line=i + 1)
            body = stripped[1:]
            try:
                body = _strip_comment(body)
            except ValueError:
                raise InputError("unterminated", line=i + 1) from None
            items.append(_scalar(body, i + 1))
            i += 1
        found = items
    return found or []


def looks_like_manifest(text: str) -> bool:
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if _FINISH.match(line) or _TOP_KEY.match(line):
            return True
    return False


def _json_depth(text: str) -> int:
    depth = best = 0
    quote = False
    esc = False
    for ch in text:
        if quote:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                quote = False
            continue
        if ch == '"':
            quote = True
        elif ch in "[{":
            depth += 1
            best = max(best, depth)
        elif ch in "]}":
            depth -= 1
    return best


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise InputError("json_duplicate", key=key)
        out[key] = value
    return out


def parse_json_manifest(text: str) -> list[str]:
    if _json_depth(text) > MAX_JSON_DEPTH:
        raise InputError("deep", limit=MAX_JSON_DEPTH)
    try:
        doc = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except InputError:
        raise
    except (ValueError, RecursionError) as e:
        raise InputError("bad_json", why=type(e).__name__) from None
    if not isinstance(doc, dict):
        raise InputError("json_manifest")
    args = doc.get("finish-args", [])
    if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
        raise InputError("json_args")
    return list(args)


# --- metadata and overrides (key files) ---------------------------------------------------

_GROUP = re.compile(r"^\[([^\[\]]+)\]$")
_KV = re.compile(r"^([A-Za-z0-9_.:+@/-]+)\s*=(.*)$")
_CONTEXT_NEGATIVE = {
    "shared": "unshare",
    "sockets": "nosocket",
    "devices": "nodevice",
    "features": "disallow",
}
_CONTEXT_POSITIVE = {
    "shared": "share",
    "sockets": "socket",
    "devices": "device",
    "features": "allow",
}


def _split_list(value: str) -> list[str]:
    parts = value.split(";")
    if parts and parts[-1] == "":
        parts = parts[:-1]
    return [x for x in parts if x != ""]


def metadata_ops(text: str) -> list[str]:
    """Flatpak metadata or overrides as an equivalent list of finish-args, in file order."""
    groups: dict[str, list[tuple[str, str, int]]] = {}
    current: str | None = None
    for number, raw in enumerate(text.split("\n"), 1):
        line = raw.rstrip("\r")
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        g = _GROUP.match(stripped)
        if g:
            name = g.group(1)
            if name in groups:
                raise InputError("duplicate_group", line=number, group=shown(name))
            groups[name] = []
            current = name
            continue
        if stripped.startswith("["):
            raise InputError("keyfile_line", line=number)
        if current is None:
            raise InputError("keyfile_group", line=number)
        kv = _KV.match(line)
        if not kv:
            if "=" not in line:
                raise InputError("keyfile_line", line=number)
            raise InputError("bad_key", line=number)
        key = kv.group(1)
        if any(k == key for k, _v, _n in groups[current]):
            raise InputError("duplicate_key", line=number, key=shown(key), group=shown(current))
        groups[current].append((key, kv.group(2), number))

    ops: list[str] = []
    unknown: list[str] = []
    for key, value, _line in groups.get("Context", []):
        if key in _CONTEXT_POSITIVE:
            for item in _split_list(value):
                if item.startswith("!"):
                    ops.append(f"--{_CONTEXT_NEGATIVE[key]}={item[1:]}")
                else:
                    ops.append(f"--{_CONTEXT_POSITIVE[key]}={item}")
        elif key == "filesystems":
            for item in _split_list(value):
                if item.startswith("!"):
                    ops.append(f"--nofilesystem={item[1:]}")
                else:
                    ops.append(f"--filesystem={item}")
        elif key == "persistent":
            for item in _split_list(value):
                ops.append(f"--persist={item}")
        elif key == "unset-environment":
            for item in _split_list(value):
                ops.append(f"--unset-env={item}")
        else:
            unknown.append(f"[Context] {key}")
    for group, prefix in (("Session Bus Policy", ""), ("System Bus Policy", "system-")):
        for name, value, _line in groups.get(group, []):
            policy = value.strip()
            if policy not in _BUS_POLICIES or not _BUS_NAME.fullmatch(name):
                unknown.append(f"[{group}] {name}={value}")
                continue
            if policy == "none":
                ops.append(f"--no-{prefix}talk-name={name}")
                ops.append(f"--no-{prefix}own-name={name}")
            elif policy == "see":
                continue
            elif policy == "talk":
                ops.append(f"--{prefix}talk-name={name}")
            else:
                ops.append(f"--{prefix}own-name={name}")
    for key, value, _line in groups.get("Environment", []):
        ops.append(f"--env={key}={value}")
    known_other = ("Application", "Runtime", "Extension ")
    for group in groups:
        if group in ("Context", "Session Bus Policy", "System Bus Policy", "Environment"):
            continue
        if group.startswith(known_other) or group in ("Build", "Instance", "Extra Data"):
            continue
        unknown.append(f"[{group}]")
    return ops + unknown


def looks_like_metadata(text: str) -> bool:
    for raw in text.split("\n"):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        return bool(_GROUP.match(stripped))
    return False


def looks_like_args(text: str) -> bool:
    seen = False
    for raw in text.split("\n"):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        seen = True
        if not stripped.startswith("--"):
            return False
    return seen


def parse_text(text: str) -> tuple[Permissions, str]:
    """Detect the kind of the input and return (permissions, kind)."""
    start = text.lstrip()
    if start.startswith("{"):
        return parse_args_list(parse_json_manifest(text)), "manifest-json"
    if looks_like_metadata(text):
        return parse_args_list(metadata_ops(text)), "metadata"
    if looks_like_manifest(text):
        return parse_args_list(parse_manifest(text)), "manifest"
    if looks_like_args(text):
        return parse_args_list(text.split("\n")), "args"
    if not start:
        return Permissions(), "empty"
    raise InputError("unknown_format")


# --- from permissions to labels -------------------------------------------------------------


@dataclass
class Label:
    id: str
    level: int
    sources: list[str] = field(default_factory=list)
    params: dict[str, str] = field(default_factory=dict)


@dataclass
class Report:
    kind: str
    labels: list[Label]
    unexplained: list[str]
    look_closer: list[str]

    @property
    def max_level(self) -> int:
        return max((lb.level for lb in self.labels), default=0)

    @property
    def unclear(self) -> bool:
        return bool(self.unexplained or self.look_closer)


_HOME_WORDS = frozenset({"home", "~"})
_DOWNLOADS = "xdg-download"
_USER_XDG = frozenset(
    {
        "xdg-desktop",
        "xdg-documents",
        "xdg-music",
        "xdg-pictures",
        "xdg-videos",
        "xdg-templates",
        "xdg-public-share",
        "xdg-config",
        "xdg-cache",
        "xdg-data",
    }
)
_SETTINGS_PATHS = ("xdg-run/dconf", "xdg-config/dconf")
_SECRETS = frozenset(
    {"org.freedesktop.secrets", "org.kde.kwalletd", "org.kde.kwalletd5", "org.kde.kwalletd6"}
)


def _writable(mode: str) -> bool:
    return mode in ("rw", "create")


def _under(path: str, base: str) -> bool:
    return path == base or path.startswith(base + "/")


def _fs_source(path: str, mode: str) -> str:
    return f"--filesystem={path}" + ("" if mode == "rw" else f":{mode}")


def labels_for(p: Permissions) -> Report:
    found: dict[str, Label] = {}

    def add(label_id: str, source: str = "", **params: str) -> None:
        lb = found.get(label_id)
        if lb is None:
            lb = found[label_id] = Label(label_id, LABELS[label_id][0])
        if source and source not in lb.sources and len(lb.sources) < 20:
            lb.sources.append(source)
        for k, v in params.items():
            if not v:
                continue
            old = lb.params.get(k, "")
            lb.params[k] = v if not old else old + ", " + v

    fs = dict(p.filesystems)
    host_mode = fs.pop("host", None)
    host_full = host_mode is not None and _writable(host_mode)
    host_read = host_mode is not None
    if host_mode is not None:
        add("filesystem-full" if host_full else "filesystem-read", _fs_source("host", host_mode))
    home_items = [(k, m) for k, m in fs.items() if k in _HOME_WORDS]
    home_full = host_full or any(_writable(m) for _k, m in home_items)
    home_read = host_read or bool(home_items)
    if (
        home_items
        and not host_full
        and (not host_read or any(_writable(m) for _k, m in home_items))
    ):
        writable = any(_writable(m) for _k, m in home_items)
        k0, m0 = home_items[0]
        if writable:
            add("home-full", _fs_source(k0, m0))
        elif not host_read:
            add("home-read", _fs_source(k0, m0))

    folders_full: list[str] = []
    folders_read: list[str] = []
    system_paths: list[str] = []
    dl: list[tuple[str, str]] = []
    for path, mode in fs.items():
        if path in _HOME_WORDS:
            continue
        src = _fs_source(path, mode)
        if any(_under(path, s) for s in _SETTINGS_PATHS):
            add("settings", src)
            continue
        if _under(path, _DOWNLOADS):
            dl.append((src, mode))
            continue
        in_home = (
            path.startswith("~/")
            or path.startswith("home/")
            or path in _USER_XDG
            or any(path.startswith(x + "/") for x in _USER_XDG)
        )
        if in_home:
            if home_full or (home_read and not _writable(mode)):
                continue
            (folders_full if _writable(mode) else folders_read).append(src)
            continue
        if host_full or (host_read and not _writable(mode)):
            continue
        system_paths.append(src)
    if dl and not (home_full or (home_read and not any(_writable(m) for _s, m in dl))):
        if any(_writable(m) for _s, m in dl):
            for s, _m in dl:
                add("downloads-full", s)
        else:
            for s, _m in dl:
                add("downloads-read", s)
    for label_id, items in (
        ("folders-full", folders_full),
        ("folders-read", folders_read),
        ("system-files", system_paths),
    ):
        if items:
            add(label_id, paths=_join(items))
            for s in items:
                add(label_id, s)

    if "all" in p.devices:
        add("devices", "--device=all")
        add("audio-devices", "--device=all")
        add("system-devices", "--device=all")
    if p.devices & {"usb", "input", "kvm"}:
        for d in sorted(p.devices & {"usb", "input", "kvm"}):
            add("devices", f"--device={d}")
    if "shm" in p.devices:
        add("shared-memory", "--device=shm")
    if "dri" in p.devices:
        add("graphics", "--device=dri")

    leaky = False
    escape = False
    if "system-bus" in p.sockets:
        add("system-bus", "--socket=system-bus")
        leaky = True
    if "session-bus" in p.sockets:
        add("session-bus", "--socket=session-bus")
        leaky = True
    if "pulseaudio" in p.sockets:
        add("microphone", "--socket=pulseaudio")
    if "ssh-auth" in p.sockets:
        add("ssh-keys", "--socket=ssh-auth")
    if "gpg-agent" in p.sockets:
        add("gpg-keys", "--socket=gpg-agent")
    if "pcsc" in p.sockets:
        add("smart-cards", "--socket=pcsc")
    if "cups" in p.sockets:
        add("printing", "--socket=cups")
    if p.sockets & {"x11", "fallback-x11"}:
        add("screen", "--socket=x11" if "x11" in p.sockets else "--socket=fallback-x11")
    if p.sockets & {"wayland", "inherit-wayland-socket"}:
        add("display", "--socket=wayland")
    if "bluetooth" in p.features:
        add("bluetooth", "--allow=bluetooth")
    if "devel" in p.features:
        add("devel", "--allow=devel")

    session_names: list[str] = []
    system_names: list[str] = []
    own_names: list[str] = []
    for name, policy in p.session_bus.items():
        if policy in ("none", "see"):
            continue
        if name == _FLATPAK_SERVICE:
            escape = True
            add("host-access", f"--talk-name={name}")
            continue
        if policy == "own":
            own_names.append(name)
        if name in _SECRETS or name.startswith("org.freedesktop.secrets."):
            add("keyring", f"--talk-name={name}")
            continue
        if name == "ca.desrt.dconf":
            add("settings", f"--talk-name={name}")
            continue
        session_names.append(name)
    for name, policy in p.system_bus.items():
        if policy in ("none", "see"):
            continue
        if policy == "own":
            own_names.append(name)
        system_names.append(name)
    if "session-bus" in p.sockets:
        session_names = []
    if "system-bus" in p.sockets:
        system_names = []
    if session_names:
        add("session-service", names=_join(session_names))
        for nm in session_names:
            add("session-service", f"--talk-name={nm}")
    if system_names:
        add("system-service", names=_join(system_names))
        for nm in system_names:
            add("system-service", f"--system-talk-name={nm}")
    if own_names:
        add("owns-name", names=_join(own_names))
        for nm in own_names:
            add("owns-name", f"--own-name={nm}")

    if p.env:
        add("environment", names=_join(p.env))
        for nm in p.env:
            add("environment", f"--env={nm}")
    if p.persist:
        add("persist", paths=_join(p.persist))

    if "network" in p.shared:
        add("network", "--share=network")
    if "ipc" in p.shared:
        add("shared-memory", "--share=ipc")

    if escape:
        leaky = True
    if p.unexplained:
        add("unexplained", items=_join(p.unexplained))
        for s in p.unexplained:
            add("unexplained", s)
    if p.look_closer:
        add("look-closer", items=_join(p.look_closer))
        for s in p.look_closer:
            add("look-closer", s)

    if not found:
        add("isolated")
    elif "network" not in p.shared and not leaky:
        add("no-network")

    labels = sorted(found.values(), key=lambda lb: (-lb.level, ORDER.index(lb.id)))
    return Report("", labels[:MAX_LABELS], list(p.unexplained), list(p.look_closer))


# --- output ---------------------------------------------------------------------------------


def label_text(lb: Label, lang: str) -> tuple[str, str]:
    _level, texts, expl = LABELS[lb.id]
    explanation = expl[lang]
    for k, v in lb.params.items():
        explanation = explanation.replace("{" + k + "}", v)
    return texts[lang], explanation


def render(report: Report, langs: Sequence[str]) -> str:
    out = []
    for lang in langs:
        words = LEVEL_WORDS[lang]
        out.append(f"== {lang} ==")
        for lb in report.labels:
            text, explanation = label_text(lb, lang)
            out.append(f"[{lb.level} {words[lb.level]}] {text}")
            out.append(f"    {explanation}")
    return "\n".join(out) + "\n"


def report_json(report: Report, langs: Sequence[str]) -> dict[str, Any]:
    labels = []
    for lb in report.labels:
        item: dict[str, Any] = {
            "id": lb.id,
            "level": lb.level,
            "level_word": {lang: LEVEL_WORDS[lang][lb.level] for lang in langs},
            "text": {},
            "explanation": {},
            "sources": [shown(s, 120) for s in lb.sources],
        }
        for lang in langs:
            text, explanation = label_text(lb, lang)
            item["text"][lang] = text
            item["explanation"][lang] = explanation
        labels.append(item)
    return {
        "kind": report.kind,
        "max_level": report.max_level,
        "labels": labels,
        "unexplained": [shown(s, 120) for s in report.unexplained],
        "look_closer": [shown(s, 120) for s in report.look_closer],
    }


# --- command line ---------------------------------------------------------------------------


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Any:
        self.print_usage(sys.stderr)
        print(f"{shown(self.prog, 80)}: error: {shown(message, 300)}", file=sys.stderr)
        raise SystemExit(2)


def _flag_on(env: Mapping[str, str]) -> bool:
    return env.get(ENV_FLAG, "").strip().lower() in ("1", "true", "yes", "on")


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="privacy_labels.py",
        description=(
            "Privacy labels in plain words (uk, en, es) from the permissions of a Flatpak "
            "app: a manifest, metadata, an overrides file or a list of finish-args. "
            "Switched off unless VILNA_PRIVACY_LABELS=1. Only reads the given text."
        ),
    )
    p.add_argument("command", choices=("labels", "explain", "list"))
    p.add_argument("items", nargs="*", help="FILE or - for labels; finish-args for explain")
    p.add_argument("--overrides", help="user or system overrides applied on top (labels)")
    p.add_argument("--lang", default="all", help="uk, en, es or all (default)")
    p.add_argument("--json", action="store_true", help="machine-readable output")
    p.add_argument("--localedir", help="where the gettext catalogues of the messages are")
    p.add_argument(
        "--strict", action="store_true", help="a label of level 3 also gives exit code 1"
    )
    return p


def main(argv: Sequence[str] | None = None, env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    argv_list = list(sys.argv[1:] if argv is None else argv)
    try:
        args = build_parser().parse_args(argv_list)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    if not _flag_on(env) and not ("-h" in argv_list or "--help" in argv_list):
        print(ENGLISH(M["switched_off"]), file=sys.stderr)
        return 2
    if args.lang not in (*LANGS, "all"):
        print(ENGLISH(M["bad_lang"]), file=sys.stderr)
        return 2
    langs = LANGS if args.lang == "all" else (args.lang,)
    t = Translator(None if args.lang == "all" else args.lang, args.localedir)
    items = list(args.items)
    if args.command == "explain" and "--" in argv_list:
        ours = ("--lang", "--json", "--strict", "--overrides", "--localedir", "--help", "-h")
        for word in argv_list[argv_list.index("--") + 1 :]:
            if word.split("=", 1)[0] in ours:
                print(ENGLISH(M["options_after_ddash"]), file=sys.stderr)
                return 2
    try:
        if args.command == "list":
            if items or args.overrides:
                raise InputError("no_input")
            report = Report("list", [Label(i, LABELS[i][0]) for i in ORDER], [], [])
        elif args.command == "explain":
            if args.overrides:
                raise InputError("no_args")
            if items and items[0] == "--":
                items = items[1:]
            if not items:
                raise InputError("no_args")
            for a in items:
                if len(a.encode("utf-8", "surrogateescape")) > MAX_LINE:
                    raise InputError("long_line", line=1, limit=MAX_LINE)
            report = labels_for(parse_args_list(items))
            report.kind = "args"
        else:
            if len(items) != 1:
                raise InputError("no_input")
            perms, kind = parse_text(decode(read_bytes(items[0])))
            if args.overrides:
                over_text = decode(read_bytes(args.overrides))
                if not looks_like_metadata(over_text):
                    raise InputError("overrides_format")
                apply_args(perms, metadata_ops(over_text))
                kind += "+overrides"
            report = labels_for(perms)
            report.kind = kind
    except InputError as e:
        if args.json:
            print(
                json.dumps(
                    {"ok": False, "input_error": e.key, "message": format_input_error(e, t)},
                    ensure_ascii=False,
                )
            )
        else:
            print(f"privacy_labels.py: {format_input_error(e, t)}", file=sys.stderr)
        return 2
    code = 1 if report.unclear or (args.strict and report.max_level >= 3) else 0
    if args.json:
        out = report_json(report, langs)
        out["ok"] = code == 0
        print(json.dumps(out, ensure_ascii=False, indent=1))
    else:
        sys.stdout.write(render(report, langs))
        for s in report.unexplained:
            print(f"could not be explained: {shown(s, 120)}", file=sys.stderr)
        for s in report.look_closer:
            print(f"needs a closer look: {shown(s, 120)}", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
