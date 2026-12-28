# SPDX-License-Identifier: GPL-3.0-or-later
"""Frequent requests as fixed steps: the model only reads and writes.

Like ``gloxi.mail_flow``, a small local model is not left to choose the
functions or their arguments for a few everyday requests: Gloxi takes the
steps itself and asks the model only a narrow question, held to a JSON
schema. What the person is told at the end is a fixed sentence in the
language of their message. Every call still goes through the security
layer, so a return of the system or an install is not done until the
person says yes there.

Three recipes, each described as data (a call, a question to the model,
or a fixed sentence):

1. What changed after an update, or put the system back as it was: list
   the saved states, let the model pick the one that matches the date the
   person named (only from that list), show that choice, and roll back
   only when they asked to go back, and only after the security layer
   confirms it.
2. Make a copy of a file or folder: check the place, copy, and summarise
   with the numbers the program returned, never with numbers the model
   invented.
3. Install a program: search the catalogue, show the list when several
   match, and install only a single exact match.

A message that is only a greeting, thanks or a joke must not start any
recipe. The steps are off until the person turns them on
(``[tools] recipes`` in the config).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from gloxi import mail_flow
from gloxi.llm import Message, ModelError, ModelUnavailable
from gloxi.request_guard import request_part
from gloxi.tools import (
    FILES_TOOL,
    SYSTEM_TOOL,
    FileTools,
    ToolOutcome,
    _folded_words,
    _has,
    _stems,
    plain_line,
)

APPS_TOOL = "org.vilna.mcp.apps"

Complete = Callable[[list[Message], dict], str]

# A relative name joined to the first allowed folder must stay short.
MAX_PATH = 1024
MAX_QUERY = 120
MAX_NAME = 200
MAX_DESCRIPTION = 200

# -- stems: each group is OR; every required group must match ----------------

# Starts of words that mean "go back" or "what changed", in the 15 languages.
_RETURN = (
    "поверн",
    "відкот",
    "відкат",
    "віднов",
    "rollback",
    "roll$",
    "revert",
    "restore",
    "return",
    "volv",
    "vuelv",
    "restaur",
    "przywroc",
    "cofn",
    "zuruck",
    "wiederherstell",
    "revenir",
    "remet",
    "ripristin",
    "revin",
    "readu",
    "vrat",
    "obnov",
    "grazin",
    "atkurt",
    "itzuli",
    "lehengoratu",
    "volt",
    "torn",
    "reponh",
    "repor$",
    "repoe",
    "devolv",
    "devuelv",
    "reviert",
    "back$",
    "annul",
    "anul",
    "deshaz",
    "desfes",
    "desfai",
    "desegin",
    "riport",
    "atsauk",
    "pune$",
    "ruckgangig",
    "скасу",
    "анулю",
    "undo$",
    "retroced",
    "regres",
)
# Explicit snapshot nouns (uk/en/es), used to gate weak rollback verbs.
_SNAPSHOT = (
    "знімок",
    "знімку",
    "знімк",
    "snapshot",
    "instantanea",
)
# Weak verbs that mean rollback only when paired with an explicit snapshot.
_SNAPSHOT_RETURN = (
    "завантаж",
    "перемкн",
    "boot$",
    "arranc",
    "pon$",
)
_CHANGED = (
    "що$",
    "змін",
    "changed",
    "happened",
    "cambio",
    "cambio$",
    "paso$",
    "zmienil",
    "zmienił",
    "stalo$",
    "geandert",
    "passiert",
    "change$",
    "passe$",
    "cambiato",
    "successo",
    "schimbat",
    "intamplat",
    "zmenil",
    "stalo$",
    "pasikeit",
    "atsitiko",
    "canviat",
    "passat",
    "cambiad",
    "pasou",
    "aldatu",
    "gertatu",
    "mudou",
    "aconteceu",
)
_COPY = (
    "скопію",
    "копіюва",
    "копію$",
    "копіі$",
    "копія$",
    "копіюи",
    "copy",
    "copie$",
    "copiar",
    "copia$",
    "copial",
    "kopiu",
    "kopie$",
    "kopi$",
    "kopier",
    "copiaz",
    "kopirov",
    "kopiju",
    "copieu",
    "copiar",
    "kopiatu",
    "copiar",
)
# Colloquial copy verbs/nouns that require a file, folder, or path cue.
_COPY_SYNONYM = (
    "здублю",
    "продублю",
    "дублікат",
    "склону",
    "duplicat",
    "duplic",
    "clone$",
    "clona$",
    "clonar",
    "replicat",
    "replica$",
    "replicar",
)
_COPY_TARGET = (
    "фаил",
    "тек",
    "папк",
    "каталог",
    "диск",
    "флешк",
    "документ",
    "архів",
    "file",
    "folder",
    "director",
    "drive",
    "document",
    "archive",
    "archivo",
    "carpeta",
    "directorio",
    "disco",
    "documento",
)
# A backup is a different program; "зроби резервну копію" must not start a copy.
_BACKUP = (
    "резерв",
    "backup",
    "sicherung",
    "sauvegard",
    "zapasow",
    "zaloh",
    "atsargin",
    "seguridad",
    "seguranca",
    "segurtasun",
    "seguretat",
    "seguridade",
    "rezerv",
)
_INSTALL = (
    "встанови",
    "встановлю",
    "інсталю",
    "постав$",
    "постави",
    "install$",
    "installing",
    "installe",
    "instal$",
    "instala",
    "zainstal",
    "installier",
    "instale",
    "installer",
    "installa",
    "instalovat",
    "nainstal",
    "idieg",
    "idie",
    "instal·l",
    "instalatu",
    "instalar",
)
# "постав гучність" is not "install a program"; need a program word too.
_WEAK_INSTALL = ("постав$", "постави")
# Colloquial install verbs (uk/en/es) that require an explicit program word.
_PROGRAM_INSTALL = (
    "завантаж",
    "додаи",
    "дістан",
    "add$",
    "grab$",
    "anad",
    "bajame$",
    "mete$",
    "consiguem",
)
# Weak install verbs that also accept an explicit computer/laptop cue when
# the message is not about settings, files, or hardware.
_DEVICE_INSTALL = ("постав$", "постави", "put$", "ponme$")
_DEVICE = (
    "комп",
    "ноутбук",
    "computer",
    "laptop",
    "ordenador",
    "equipo",
    "portatil",
)
_NOT_DEVICE_INSTALL = (
    "гучніст",
    "яскрав",
    "таимер",
    "будильник",
    "шпалер",
    "тему$",
    "фаил",
    "тек",
    "папк",
    "мереж",
    "принтер",
    "пошт",
    "volume",
    "brightness",
    "timer",
    "alarm",
    "wallpaper",
    "theme",
    "file",
    "folder",
    "wifi",
    "wi$",
    "fi$",
    "vpn$",
    "network",
    "printer",
    "email",
    "mail$",
    "account",
    "password",
    "backup",
    "volumen",
    "brillo",
    "temporizador",
    "alarma",
    "fondo",
    "tema$",
    "archivo",
    "carpeta",
    "red$",
    "impresora",
    "correo",
)
_INSTALL_QUERY_GUARD = ("what$", "know$", "see$", "check$", "tell$")
_PROGRAM = (
    "програм",
    "program",
    "app$",
    "apps$",
    "aplic",
    "anwend",
    "aplikac",
    "aplikazio",
)
# Already-installed (adjective/participle), not the verb "install".
_ALREADY = (
    "installed",
    "встановлен",
    "instalad",
    "zainstalowan",
    "installiert",
    "installees",
    "installes$",
    "installate",
    "installat",
    "instalate",
    "nainstalovan",
    "idiegt",
    "instalatut",
    "instalatuak",
    "lades$",
    "lats$",
)
# "which/show the list of installed programs" is not an install request.
_LISTING = (
    "які$",
    "який$",
    "яка$",
    "which",
    "show$",
    "list$",
    "покаж",
    "список",
    "lista$",
    "liste$",
    "elenco",
    "seznam",
    "saras",
    "welche",
    "quel",
    "quali$",
    "ce$",
    "jake$",
    "jaka",
    "kokios",
    "quins",
    "quines",
    "cual",
    "montre",
    "mostra",
    "muestra",
    "zeig",
    "ukaz",
    "arata",
    "pokaz",
    "amosa",
    "erakutsi",
    "parodyk",
    "zerenda",
)
# "install the update" is not "install a program".
_NOT_APP_INSTALL = (
    "оновлен",
    "update$",
    "aktualiz",
    "aktualisier",
    "aggiorn",
    "atnaujin",
    "eguneratz",
    "atualiz",
    "mise$",
    "jour$",
)

# -- phrases the person sees, in the language of their message ---------------

SAY: dict[str, dict[str, str]] = {
    "uk": {
        "denied_user": "Ти відмовив у вікні шару безпеки.",
        "denied_timeout": (
            "Ти не відповів у вікні шару безпеки вчасно, тож без тебе я нічого не робив."
        ),
        "denied_error": "Шар безпеки не зміг показати вікно із запитом, тож тебе ніхто не питав.",
        "tool_error": "Програма повідомила про помилку.",
        "no_snapshot": "Серед збережених станів системи немає того, про який ти пишеш.",
        "show_choice": "Йдеться про збережений стан {snapshot} ({date}{description}).",
        "rolled_back": "Систему буде повернуто до стану {snapshot} ({date}) після перезапуску.",
        "rollback_failed": "Систему не повернуто до збереженого стану.",
        "what_changed": (
            "Після оновлення система має збережений стан {snapshot} ({date}{description}). Нічого "
            "не відкатував."
        ),
        "need_paths": "Назви файл або теку, звідки копіювати, і місце, куди покласти копію.",
        "place_missing": "Це місце перевірити не вдалося, тож копію не зроблено.",
        "copy_done": "Скопійовано: {files} файл(ів), {bytes} байт, з {source} до {destination}.",
        "copy_failed": "Копію не зроблено.",
        "need_app": "Назви програму, яку встановити.",
        "no_app": "У каталозі немає програми «{query}».",
        "several_apps": "У каталозі кілька програм. Обери одну й напиши ще раз: {names}",
        "installed": "Програму «{name}» встановлено.",
        "install_failed": "Програму не встановлено.",
    },
    "en": {
        "denied_user": "You said no in the security layer window.",
        "denied_timeout": (
            "Nobody answered the security layer window in time, so I did nothing without you."
        ),
        "denied_error": "The security layer could not show its window, so nobody asked you.",
        "tool_error": "The program reported an error.",
        "no_snapshot": "I did not find the saved system state you mean among those that are kept.",
        "show_choice": "This is saved state {snapshot} ({date}{description}).",
        "rolled_back": "The system will go back to state {snapshot} ({date}) after a restart.",
        "rollback_failed": "The system was not returned to a saved state.",
        "what_changed": (
            "After the update, the system has saved state {snapshot} ({date}{description}). I did "
            "not roll anything back."
        ),
        "need_paths": "Name the file or folder to copy, and where to put the copy.",
        "place_missing": "I could not check that place, so I did not make a copy.",
        "copy_done": "Copied: {files} file(s), {bytes} bytes, from {source} to {destination}.",
        "copy_failed": "The copy was not made.",
        "need_app": "Name the program to install.",
        "no_app": "There is no program “{query}” in the catalogue.",
        "several_apps": "Several programs match. Pick one and ask again: {names}",
        "installed": "“{name}” is installed.",
        "install_failed": "The program was not installed.",
    },
    "es": {
        "denied_user": "Has dicho que no en la ventana de la capa de seguridad.",
        "denied_timeout": (
            "Nadie ha respondido a tiempo en la ventana de la capa de seguridad, así que no he "
            "hecho nada sin ti."
        ),
        "denied_error": (
            "La capa de seguridad no ha podido mostrar su ventana, así que nadie te ha preguntado."
        ),
        "tool_error": "El programa ha dado un error.",
        "no_snapshot": "No he encontrado el estado guardado del sistema del que hablas.",
        "show_choice": "Se trata del estado guardado {snapshot} ({date}{description}).",
        "rolled_back": "El sistema volverá al estado {snapshot} ({date}) después de reiniciar.",
        "rollback_failed": "El sistema no se ha devuelto a un estado guardado.",
        "what_changed": (
            "Tras la actualización, el sistema tiene el estado guardado {snapshot} "
            "({date}{description}). No he deshecho nada."
        ),
        "need_paths": "Di el archivo o la carpeta que hay que copiar y el lugar de la copia.",
        "place_missing": "No he podido comprobar ese lugar, así que no he hecho la copia.",
        "copy_done": "Copiado: {files} archivo(s), {bytes} bytes, de {source} a {destination}.",
        "copy_failed": "No se ha hecho la copia.",
        "need_app": "Di el programa que hay que instalar.",
        "no_app": "No hay ningún programa «{query}» en el catálogo.",
        "several_apps": "Hay varios programas. Elige uno y vuelve a pedirlo: {names}",
        "installed": "Se ha instalado «{name}».",
        "install_failed": "El programa no se ha instalado.",
    },
    "pl": {
        "denied_user": "Odmówiłeś w oknie warstwy bezpieczeństwa.",
        "denied_timeout": (
            "Nikt nie odpowiedział na czas w oknie warstwy bezpieczeństwa, więc nic nie zrobiłem "
            "bez ciebie."
        ),
        "denied_error": "Warstwa bezpieczeństwa nie mogła pokazać okna, więc nikt cię nie zapytał.",
        "tool_error": "Program zgłosił błąd.",
        "no_snapshot": "Nie znalazłem zapisanego stanu systemu, o który pytasz.",
        "show_choice": "Chodzi o zapisany stan {snapshot} ({date}{description}).",
        "rolled_back": "System wróci do stanu {snapshot} ({date}) po ponownym uruchomieniu.",
        "rollback_failed": "Systemu nie przywrócono do zapisanego stanu.",
        "what_changed": (
            "Po aktualizacji system ma zapisany stan {snapshot} ({date}{description}). Niczego nie "
            "cofałem."
        ),
        "need_paths": "Podaj plik lub folder do skopiowania i miejsce kopii.",
        "place_missing": "Nie udało się sprawdzić tego miejsca, więc nie zrobiłem kopii.",
        "copy_done": "Skopiowano: {files} plik(ów), {bytes} bajtów, z {source} do {destination}.",
        "copy_failed": "Kopii nie zrobiono.",
        "need_app": "Podaj program do zainstalowania.",
        "no_app": "W katalogu nie ma programu „{query}”.",
        "several_apps": "W katalogu jest kilka programów. Wybierz jeden i poproś ponownie: {names}",
        "installed": "Zainstalowano „{name}”.",
        "install_failed": "Programu nie zainstalowano.",
    },
    "de": {
        "denied_user": "Du hast im Fenster der Sicherheitsschicht nein gesagt.",
        "denied_timeout": (
            "Im Fenster der Sicherheitsschicht hat niemand rechtzeitig geantwortet, also habe ich "
            "ohne dich nichts getan."
        ),
        "denied_error": (
            "Die Sicherheitsschicht konnte ihr Fenster nicht zeigen, also hat dich niemand gefragt."
        ),
        "tool_error": "Das Programm hat einen Fehler gemeldet.",
        "no_snapshot": "Den gespeicherten Systemzustand, den du meinst, habe ich nicht gefunden.",
        "show_choice": "Es geht um den gespeicherten Zustand {snapshot} ({date}{description}).",
        "rolled_back": (
            "Das System kehrt nach einem Neustart zum Zustand {snapshot} ({date}) zurück."
        ),
        "rollback_failed": "Das System wurde nicht auf einen gespeicherten Zustand zurückgesetzt.",
        "what_changed": (
            "Nach der Aktualisierung hat das System den gespeicherten Zustand {snapshot} "
            "({date}{description}). Ich habe nichts zurückgesetzt."
        ),
        "need_paths": "Nenne die Datei oder den Ordner zum Kopieren und den Ort der Kopie.",
        "place_missing": "Diesen Ort konnte ich nicht prüfen, also habe ich keine Kopie gemacht.",
        "copy_done": "Kopiert: {files} Datei(en), {bytes} Byte, von {source} nach {destination}.",
        "copy_failed": "Die Kopie wurde nicht gemacht.",
        "need_app": "Nenne das zu installierende Programm.",
        "no_app": "Im Katalog gibt es kein Programm „{query}“.",
        "several_apps": "Mehrere Programme passen. Wähle eines und bitte noch einmal: {names}",
        "installed": "„{name}“ wurde installiert.",
        "install_failed": "Das Programm wurde nicht installiert.",
    },
    "fr": {
        "denied_user": "Tu as dit non dans la fenêtre de la couche de sécurité.",
        "denied_timeout": (
            "Personne n’a répondu à temps dans la fenêtre de la couche de sécurité, donc je n’ai "
            "rien fait sans toi."
        ),
        "denied_error": (
            "La couche de sécurité n’a pas pu montrer sa fenêtre, donc personne ne t’a demandé."
        ),
        "tool_error": "Le programme a signalé une erreur.",
        "no_snapshot": "Je n’ai pas trouvé l’état enregistré du système dont tu parles.",
        "show_choice": "Il s’agit de l’état enregistré {snapshot} ({date}{description}).",
        "rolled_back": "Le système reviendra à l’état {snapshot} ({date}) après un redémarrage.",
        "rollback_failed": "Le système n’a pas été ramené à un état enregistré.",
        "what_changed": (
            "Après la mise à jour, le système a l’état enregistré {snapshot} "
            "({date}{description}). Je n’ai rien annulé."
        ),
        "need_paths": "Indique le fichier ou le dossier à copier, et l’endroit de la copie.",
        "place_missing": "Je n’ai pas pu vérifier cet endroit, donc je n’ai pas fait de copie.",
        "copy_done": "Copié : {files} fichier(s), {bytes} octets, de {source} vers {destination}.",
        "copy_failed": "La copie n’a pas été faite.",
        "need_app": "Indique le programme à installer.",
        "no_app": "Il n’y a pas de programme « {query} » dans le catalogue.",
        "several_apps": "Plusieurs programmes correspondent. Choisis-en un et redemande : {names}",
        "installed": "« {name} » a été installé.",
        "install_failed": "Le programme n’a pas été installé.",
    },
    "it": {
        "denied_user": "Hai detto no nella finestra dello strato di sicurezza.",
        "denied_timeout": (
            "Nessuno ha risposto in tempo nella finestra dello strato di sicurezza, quindi non ho "
            "fatto nulla senza di te."
        ),
        "denied_error": (
            "Lo strato di sicurezza non ha potuto mostrare la sua finestra, quindi nessuno ti ha "
            "chiesto."
        ),
        "tool_error": "Il programma ha segnalato un errore.",
        "no_snapshot": "Non ho trovato lo stato salvato del sistema di cui parli.",
        "show_choice": "Si tratta dello stato salvato {snapshot} ({date}{description}).",
        "rolled_back": "Il sistema tornerà allo stato {snapshot} ({date}) dopo un riavvio.",
        "rollback_failed": "Il sistema non è stato riportato a uno stato salvato.",
        "what_changed": (
            "Dopo l’aggiornamento, il sistema ha lo stato salvato {snapshot} "
            "({date}{description}). Non ho annullato nulla."
        ),
        "need_paths": "Indica il file o la cartella da copiare e il posto della copia.",
        "place_missing": "Non ho potuto controllare quel posto, quindi non ho fatto la copia.",
        "copy_done": "Copiati: {files} file, {bytes} byte, da {source} a {destination}.",
        "copy_failed": "La copia non è stata fatta.",
        "need_app": "Indica il programma da installare.",
        "no_app": "Nel catalogo non c’è il programma «{query}».",
        "several_apps": "Ci sono più programmi. Scegline uno e chiedi di nuovo: {names}",
        "installed": "«{name}» è stato installato.",
        "install_failed": "Il programma non è stato installato.",
    },
    "ro": {
        "denied_user": "Ai refuzat în fereastra stratului de securitate.",
        "denied_timeout": (
            "Nimeni nu a răspuns la timp în fereastra stratului de securitate, deci nu am făcut "
            "nimic fără tine."
        ),
        "denied_error": (
            "Stratul de securitate nu a putut arăta fereastra, deci nimeni nu te-a întrebat."
        ),
        "tool_error": "Programul a raportat o eroare.",
        "no_snapshot": "Nu am găsit starea salvată a sistemului despre care vorbești.",
        "show_choice": "Este vorba de starea salvată {snapshot} ({date}{description}).",
        "rolled_back": "Sistemul va reveni la starea {snapshot} ({date}) după repornire.",
        "rollback_failed": "Sistemul nu a fost readus la o stare salvată.",
        "what_changed": (
            "După actualizare, sistemul are starea salvată {snapshot} ({date}{description}). Nu am "
            "anulat nimic."
        ),
        "need_paths": "Spune fișierul sau dosarul de copiat și locul copiei.",
        "place_missing": "Nu am putut verifica locul, deci nu am făcut copia.",
        "copy_done": "Copiate: {files} fișier(e), {bytes} octeți, din {source} în {destination}.",
        "copy_failed": "Copia nu a fost făcută.",
        "need_app": "Spune programul de instalat.",
        "no_app": "În catalog nu există programul „{query}”.",
        "several_apps": "Sunt mai multe programe. Alege unul și cere din nou: {names}",
        "installed": "Programul „{name}” a fost instalat.",
        "install_failed": "Programul nu a fost instalat.",
    },
    "cs": {
        "denied_user": "Odmítl jsi v okně bezpečnostní vrstvy.",
        "denied_timeout": (
            "V okně bezpečnostní vrstvy nikdo včas neodpověděl, takže jsem bez tebe nic neudělal."
        ),
        "denied_error": "Bezpečnostní vrstva nemohla ukázat okno, takže se tě nikdo nezeptal.",
        "tool_error": "Program ohlásil chybu.",
        "no_snapshot": "Nenašel jsem uložený stav systému, o který jdeš.",
        "show_choice": "Jde o uložený stav {snapshot} ({date}{description}).",
        "rolled_back": "Systém se po restartu vrátí do stavu {snapshot} ({date}).",
        "rollback_failed": "Systém nebyl vrácen do uloženého stavu.",
        "what_changed": (
            "Po aktualizaci má systém uložený stav {snapshot} ({date}{description}). Nic jsem "
            "nevracel."
        ),
        "need_paths": "Uveď soubor nebo složku ke zkopírování a místo kopie.",
        "place_missing": "Toto místo se nepodařilo zkontrolovat, takže jsem kopii neudělal.",
        "copy_done": "Zkopírováno: {files} soubor(ů), {bytes} bajtů, z {source} do {destination}.",
        "copy_failed": "Kopie nebyla vytvořena.",
        "need_app": "Uveď program k instalaci.",
        "no_app": "V katalogu není program „{query}“.",
        "several_apps": "V katalogu je několik programů. Vyber jeden a zeptej se znovu: {names}",
        "installed": "Program „{name}“ byl nainstalován.",
        "install_failed": "Program nebyl nainstalován.",
    },
    "lt": {
        "denied_user": "Atsisakei saugumo sluoksnio lange.",
        "denied_timeout": (
            "Saugumo sluoksnio lange niekas laiku neatsakė, todėl be tavęs nieko nedariau."
        ),
        "denied_error": "Saugumo sluoksnis negalėjo parodyti lango, todėl niekas tavęs neklausė.",
        "tool_error": "Programa pranešė apie klaidą.",
        "no_snapshot": "Neradau išsaugotos sistemos būsenos, apie kurią kalbi.",
        "show_choice": "Kalba eina apie išsaugotą būseną {snapshot} ({date}{description}).",
        "rolled_back": "Sistema po paleidimo iš naujo grįš į būseną {snapshot} ({date}).",
        "rollback_failed": "Sistema nebuvo grąžinta į išsaugotą būseną.",
        "what_changed": (
            "Po naujinimo sistema turi išsaugotą būseną {snapshot} ({date}{description}). Nieko "
            "negrąžinau."
        ),
        "need_paths": "Nurodyk failą ar aplanką, kurį kopijuoti, ir kopijos vietą.",
        "place_missing": "Šios vietos patikrinti nepavyko, todėl kopijos nedariau.",
        "copy_done": (
            "Nukopijuota: {files} failas(-ai), {bytes} baitų, iš {source} į {destination}."
        ),
        "copy_failed": "Kopija nepadaryta.",
        "need_app": "Nurodyk programą, kurią įdiegti.",
        "no_app": "Kataloge nėra programos „{query}“.",
        "several_apps": "Kataloge yra kelios programos. Pasirink vieną ir prašyk iš naujo: {names}",
        "installed": "Programa „{name}“ įdiegta.",
        "install_failed": "Programa neįdiegta.",
    },
    "ca": {
        "denied_user": "Has dit que no a la finestra de la capa de seguretat.",
        "denied_timeout": (
            "Ningú no ha respost a temps a la finestra de la capa de seguretat, així que no he fet "
            "res sense tu."
        ),
        "denied_error": (
            "La capa de seguretat no ha pogut mostrar la finestra, així que ningú no t’ha "
            "preguntat."
        ),
        "tool_error": "El programa ha donat un error.",
        "no_snapshot": "No he trobat l’estat desat del sistema del qual parles.",
        "show_choice": "Es tracta de l’estat desat {snapshot} ({date}{description}).",
        "rolled_back": "El sistema tornarà a l’estat {snapshot} ({date}) després de reiniciar.",
        "rollback_failed": "El sistema no s’ha tornat a un estat desat.",
        "what_changed": (
            "Després de l’actualització, el sistema té l’estat desat {snapshot} "
            "({date}{description}). No he desfet res."
        ),
        "need_paths": "Digues el fitxer o la carpeta que cal copiar i el lloc de la còpia.",
        "place_missing": "No he pogut comprovar aquest lloc, així que no he fet la còpia.",
        "copy_done": "Copiat: {files} fitxer(s), {bytes} bytes, de {source} a {destination}.",
        "copy_failed": "No s’ha fet la còpia.",
        "need_app": "Digues el programa que cal instal·lar.",
        "no_app": "Al catàleg no hi ha el programa «{query}».",
        "several_apps": "Hi ha diversos programes. Tria’n un i torna-ho a demanar: {names}",
        "installed": "S’ha instal·lat «{name}».",
        "install_failed": "El programa no s’ha instal·lat.",
    },
    "ca@valencia": {
        "denied_user": "Has dit que no en la finestra de la capa de seguretat.",
        "denied_timeout": (
            "Ningú no ha respost a temps en la finestra de la capa de seguretat, així que no he "
            "fet res sense tu."
        ),
        "denied_error": (
            "La capa de seguretat no ha pogut mostrar la finestra, així que ningú no t’ha "
            "preguntat."
        ),
        "tool_error": "El programa ha donat un error.",
        "no_snapshot": "No he trobat l’estat guardat del sistema del qual parles.",
        "show_choice": "Es tracta de l’estat guardat {snapshot} ({date}{description}).",
        "rolled_back": "El sistema tornarà a l’estat {snapshot} ({date}) després de reiniciar.",
        "rollback_failed": "El sistema no s’ha tornat a un estat guardat.",
        "what_changed": (
            "Després de l’actualització, el sistema té l’estat guardat {snapshot} "
            "({date}{description}). No he desfet res."
        ),
        "need_paths": "Digues el fitxer o la carpeta que cal copiar i el lloc de la còpia.",
        "place_missing": "No he pogut comprovar este lloc, així que no he fet la còpia.",
        "copy_done": "Copiat: {files} fitxer(s), {bytes} bytes, de {source} a {destination}.",
        "copy_failed": "No s’ha fet la còpia.",
        "need_app": "Digues el programa que cal instal·lar.",
        "no_app": "En el catàleg no hi ha el programa «{query}».",
        "several_apps": "Hi ha diversos programes. Tria’n un i torna-ho a demanar: {names}",
        "installed": "S’ha instal·lat «{name}».",
        "install_failed": "El programa no s’ha instal·lat.",
    },
    "gl": {
        "denied_user": "Diches que non na xanela da capa de seguridade.",
        "denied_timeout": (
            "Ninguén respondeu a tempo na xanela da capa de seguridade, así que non fixen nada sen "
            "ti."
        ),
        "denied_error": (
            "A capa de seguridade non puido amosar a xanela, así que ninguén che preguntou."
        ),
        "tool_error": "O programa informou dun erro.",
        "no_snapshot": "Non atopei o estado gardado do sistema do que falas.",
        "show_choice": "Trátase do estado gardado {snapshot} ({date}{description}).",
        "rolled_back": "O sistema volverá ao estado {snapshot} ({date}) despois de reiniciar.",
        "rollback_failed": "O sistema non se devolveu a un estado gardado.",
        "what_changed": (
            "Tras a actualización, o sistema ten o estado gardado {snapshot} "
            "({date}{description}). Non desfín nada."
        ),
        "need_paths": "Di o ficheiro ou o cartafol que hai que copiar e o lugar da copia.",
        "place_missing": "Non puiden comprobar ese lugar, así que non fixen a copia.",
        "copy_done": "Copiado: {files} ficheiro(s), {bytes} bytes, de {source} a {destination}.",
        "copy_failed": "Non se fixo a copia.",
        "need_app": "Di o programa que hai que instalar.",
        "no_app": "No catálogo non hai o programa «{query}».",
        "several_apps": "Hai varios programas. Escolle un e pídeo de novo: {names}",
        "installed": "Instalouse «{name}».",
        "install_failed": "O programa non se instalou.",
    },
    "eu": {
        "denied_user": "Ezetz esan duzu segurtasun geruzaren leihoan.",
        "denied_timeout": (
            "Ez du inork garaiz erantzun segurtasun geruzaren leihoan, beraz ez dut ezer egin zu "
            "gabe."
        ),
        "denied_error": (
            "Segurtasun geruzak ezin izan du leihoa erakutsi, beraz ez dizu inork galdetu."
        ),
        "tool_error": "Programak errore bat jakinarazi du.",
        "no_snapshot": "Ez dut aurkitu aipatzen duzun sistemaren gordetako egoera.",
        "show_choice": "Gordetako {snapshot} egoeraz ari da ({date}{description}).",
        "rolled_back": "Sistema {snapshot} egoerara itzuliko da ({date}) berrabiarazi ondoren.",
        "rollback_failed": "Sistema ez da gordetako egoera batera itzuli.",
        "what_changed": (
            "Eguneratu ondoren, sistemak {snapshot} gordetako egoera du ({date}{description}). Ez "
            "dut ezer desegin."
        ),
        "need_paths": "Esan kopiatu beharreko fitxategia edo karpeta, eta kopiaren lekua.",
        "place_missing": "Ezin izan dut leku hori egiaztatu, beraz ez dut kopiarik egin.",
        "copy_done": (
            "Kopiatuta: {files} fitxategi, {bytes} byte, {source}(e)tik {destination}(e)ra."
        ),
        "copy_failed": "Kopia ez da egin.",
        "need_app": "Esan instalatu beharreko programa.",
        "no_app": "Katalogoan ez dago «{query}» programarik.",
        "several_apps": "Programa batzuk daude. Aukeratu bat eta eskatu berriro: {names}",
        "installed": "«{name}» instalatu da.",
        "install_failed": "Programa ez da instalatu.",
    },
    "pt": {
        "denied_user": "Disseste que não na janela da camada de segurança.",
        "denied_timeout": (
            "Ninguém respondeu a tempo na janela da camada de segurança, por isso não fiz nada sem "
            "ti."
        ),
        "denied_error": (
            "A camada de segurança não conseguiu mostrar a janela, por isso ninguém te perguntou."
        ),
        "tool_error": "O programa comunicou um erro.",
        "no_snapshot": "Não encontrei o estado guardado do sistema de que falas.",
        "show_choice": "Trata-se do estado guardado {snapshot} ({date}{description}).",
        "rolled_back": "O sistema voltará ao estado {snapshot} ({date}) depois de reiniciar.",
        "rollback_failed": "O sistema não foi reposto num estado guardado.",
        "what_changed": (
            "Após a atualização, o sistema tem o estado guardado {snapshot} ({date}{description}). "
            "Não desfiz nada."
        ),
        "need_paths": "Indica o ficheiro ou a pasta a copiar e o sítio da cópia.",
        "place_missing": "Não consegui verificar esse sítio, por isso não fiz a cópia.",
        "copy_done": "Copiado: {files} ficheiro(s), {bytes} bytes, de {source} para {destination}.",
        "copy_failed": "A cópia não foi feita.",
        "need_app": "Indica o programa a instalar.",
        "no_app": "Não há o programa «{query}» no catálogo.",
        "several_apps": "Há vários programas. Escolhe um e pede outra vez: {names}",
        "installed": "«{name}» foi instalado.",
        "install_failed": "O programa não foi instalado.",
    },
}

# Reasons sent with each call, in the language of the message (the window shows them).
WHY: dict[str, dict[str, str]] = {
    "uk": {
        "list": "Побачити збережені стани системи",
        "rollback": "Повернути систему до збереженого стану, який ти назвав",
        "place": "Перевірити місце, куди класти копію",
        "copy": "Зробити копію названого файлу чи теки",
        "search": "Знайти в каталозі програму, яку ти назвав",
        "install": "Встановити програму, яку ти назвав",
    },
    "en": {
        "list": "See the saved states of the system",
        "rollback": "Return the system to the saved state you named",
        "place": "Check the place where the copy should go",
        "copy": "Make a copy of the file or folder you named",
        "search": "Find the program you named in the catalogue",
        "install": "Install the program you named",
    },
    "es": {
        "list": "Ver los estados guardados del sistema",
        "rollback": "Devolver el sistema al estado guardado que indicas",
        "place": "Comprobar el lugar de la copia",
        "copy": "Hacer una copia del archivo o la carpeta que indicas",
        "search": "Buscar en el catálogo el programa que indicas",
        "install": "Instalar el programa que indicas",
    },
    "pl": {
        "list": "Zobaczyć zapisane stany systemu",
        "rollback": "Przywrócić system do zapisanego stanu, o który prosisz",
        "place": "Sprawdzić miejsce kopii",
        "copy": "Zrobić kopię wskazanego pliku lub folderu",
        "search": "Znaleźć w katalogu wskazany program",
        "install": "Zainstalować wskazany program",
    },
    "de": {
        "list": "Die gespeicherten Systemzustände ansehen",
        "rollback": "Das System auf den gespeicherten Zustand zurücksetzen, den du nennst",
        "place": "Den Ort der Kopie prüfen",
        "copy": "Eine Kopie der genannten Datei oder des Ordners machen",
        "search": "Das genannte Programm im Katalog finden",
        "install": "Das genannte Programm installieren",
    },
    "fr": {
        "list": "Voir les états enregistrés du système",
        "rollback": "Ramener le système à l’état enregistré que tu nommes",
        "place": "Vérifier l’endroit de la copie",
        "copy": "Faire une copie du fichier ou du dossier que tu nommes",
        "search": "Trouver dans le catalogue le programme que tu nommes",
        "install": "Installer le programme que tu nommes",
    },
    "it": {
        "list": "Vedere gli stati salvati del sistema",
        "rollback": "Riportare il sistema allo stato salvato che indichi",
        "place": "Controllare il posto della copia",
        "copy": "Fare una copia del file o della cartella che indichi",
        "search": "Trovare nel catalogo il programma che indichi",
        "install": "Installare il programma che indichi",
    },
    "ro": {
        "list": "Vezi stările salvate ale sistemului",
        "rollback": "Readu sistemul la starea salvată pe care o numești",
        "place": "Verifică locul copiei",
        "copy": "Fă o copie a fișierului sau dosarului pe care îl numești",
        "search": "Găsește în catalog programul pe care îl numești",
        "install": "Instalează programul pe care îl numești",
    },
    "cs": {
        "list": "Zobrazit uložené stavy systému",
        "rollback": "Vrátit systém do uloženého stavu, který uvádíš",
        "place": "Zkontrolovat místo kopie",
        "copy": "Udělat kopii uvedeného souboru nebo složky",
        "search": "Najít v katalogu uvedený program",
        "install": "Nainstalovat uvedený program",
    },
    "lt": {
        "list": "Pamatyti išsaugotas sistemos būsenas",
        "rollback": "Grąžinti sistemą į išsaugotą būseną, kurią nurodai",
        "place": "Patikrinti kopijos vietą",
        "copy": "Padaryti nurodyto failo ar aplanko kopiją",
        "search": "Rasti kataloge nurodytą programą",
        "install": "Įdiegti nurodytą programą",
    },
    "ca": {
        "list": "Veure els estats desats del sistema",
        "rollback": "Tornar el sistema a l’estat desat que indiques",
        "place": "Comprovar el lloc de la còpia",
        "copy": "Fer una còpia del fitxer o la carpeta que indiques",
        "search": "Trobar al catàleg el programa que indiques",
        "install": "Instal·lar el programa que indiques",
    },
    "ca@valencia": {
        "list": "Veure els estats guardats del sistema",
        "rollback": "Tornar el sistema a l’estat guardat que indiques",
        "place": "Comprovar el lloc de la còpia",
        "copy": "Fer una còpia del fitxer o la carpeta que indiques",
        "search": "Trobar en el catàleg el programa que indiques",
        "install": "Instal·lar el programa que indiques",
    },
    "gl": {
        "list": "Ver os estados gardados do sistema",
        "rollback": "Devolver o sistema ao estado gardado que indicas",
        "place": "Comprobar o lugar da copia",
        "copy": "Facer unha copia do ficheiro ou cartafol que indicas",
        "search": "Atopar no catálogo o programa que indicas",
        "install": "Instalar o programa que indicas",
    },
    "eu": {
        "list": "Sistemaren gordetako egoerak ikusi",
        "rollback": "Sistema zuk izendatutako gordetako egoerara itzuli",
        "place": "Kopiaren lekua egiaztatu",
        "copy": "Zuk izendatutako fitxategiaren edo karpetaren kopia egin",
        "search": "Katalogoan zuk izendatutako programa aurkitu",
        "install": "Zuk izendatutako programa instalatu",
    },
    "pt": {
        "list": "Ver os estados guardados do sistema",
        "rollback": "Repor o sistema no estado guardado que indicas",
        "place": "Verificar o sítio da cópia",
        "copy": "Fazer uma cópia do ficheiro ou da pasta que indicas",
        "search": "Encontrar no catálogo o programa que indicas",
        "install": "Instalar o programa que indicas",
    },
}

CHOOSE_SNAPSHOT_PROMPT = (
    "The user wants a saved state of the system (a snapshot). "
    "Pick the one that matches the date or moment they named, from the list "
    'only. Answer with JSON only: {"snapshot": <the snapshot value from the '
    'list>}, or {"snapshot": 0} when none of them fits. Never invent a value.'
)

CHOOSE_PATHS_PROMPT = (
    "The user asked to copy a file or folder. From the path tokens taken from "
    "their message only, pick the source and the destination. Answer with JSON "
    'only: {"source": <one token>, "destination": <one other token>}. '
    "Never invent a path that is not in the list."
)

CHOOSE_APP_PROMPT = (
    "The user asked to install a program. Pick the matching app from the "
    'search results only. Answer with JSON only: {"app_id": <an app_id from '
    'the list>}, or {"app_id": ""} when none of them fits. Never invent '
    "an id."
)


@dataclass(frozen=True)
class Ref:
    """A value taken from a previous step, never from the model unless checked."""

    path: str


@dataclass(frozen=True)
class Step:
    """One step of a recipe: a call, a question to the model, a sentence, or a guard."""

    kind: str
    tool: str = ""
    operation: str = ""
    arguments: Mapping[str, Any] = field(default_factory=dict)
    why: str = ""
    save: str = ""
    key: str = ""
    prompt: str = ""
    schema: str = ""
    check: str = ""
    otherwise: str = ""
    when: str = ""
    compute: str = ""
    done_key: str = ""
    fail_key: str = ""


@dataclass(frozen=True)
class Recipe:
    name: str
    needed: tuple[tuple[str, str], ...]
    steps: tuple[Step, ...]


def _word_matches(word: str, stem: str) -> bool:
    if stem.endswith("$"):
        return word == stem[:-1]
    return word.startswith(stem)


def _said(folded: set[str], stems: Sequence[str]) -> bool:
    return any(_has(folded, s) for s in stems)


def _said_except(folded: set[str], stems: Sequence[str], excepted: Sequence[str] = ()) -> bool:
    """Like ``_said``, but a word that is only the past/adjective form is skipped."""
    for word in folded:
        if any(_word_matches(word, e) for e in excepted):
            continue
        if any(_word_matches(word, s) for s in stems):
            return True
    return False


def _available(tools: FileTools, tool: str, operation: str) -> bool:
    return function_for(tools, tool, operation) is not None


def function_for(tools: FileTools, tool: str, operation: str) -> str | None:
    """The function name to call: a program's, or ``files_<operation>``."""
    name = tools.function_for(tool, operation)
    if name:
        return name
    if tool != FILES_TOOL:
        return None
    offered = tools.offered() if hasattr(tools, "offered") else ()
    if operation in offered:
        return f"files_{operation}"
    return None


def _system_stems() -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(
            [
                *_stems(SYSTEM_TOOL, ""),
                *_stems(SYSTEM_TOOL, "list_snapshots"),
                *_stems(SYSTEM_TOOL, "rollback"),
            ]
        )
    )


_UPDATE = (
    "оновлен",
    "update",
    "aktualiz",
    "aktualisier",
    "aggiorn",
    "atnaujin",
    "naujin",
    "eguneratz",
    "egunerat",
    "atualiz",
    "actualiz",
    "actualitz",
    "mise$",
    "jour$",
)


def _ordered_folded_words(text: str) -> list[str]:
    """Folded words in surface order, for breaking copy/install ties."""
    words: list[str] = []
    for token in re.findall(r"[^\W\d_]+", text):
        folded = _folded_words(token)
        if folded:
            words.append(next(iter(folded)))
    return words


def _first_stem_pos(
    words: Sequence[str], stems: Sequence[str], excepted: Sequence[str] = ()
) -> int | None:
    for idx, word in enumerate(words):
        if excepted and any(_word_matches(word, e) for e in excepted):
            continue
        if any(_word_matches(word, s) for s in stems):
            return idx
    return None


def _intent_rollback(text: str) -> str | None:
    """``restore``, ``changed``, or None. Needs a system/update/snapshot word."""
    folded = _folded_words(text)
    # A return word alone ("put it back as it was") is not about the system.
    system = tuple(x for x in _system_stems() if x not in _RETURN)
    about_system = _said(folded, system) or _said(folded, _UPDATE)
    if not about_system:
        return None
    if _said(folded, _RETURN):
        return "restore"
    if _said(folded, _SNAPSHOT) and _said(folded, _SNAPSHOT_RETURN):
        return "restore"
    if _said(folded, _UPDATE):
        if _said(folded, ("скинь", "скинут")) and _said(folded, ("точк", *_SNAPSHOT)):
            return "restore"
        if _said(folded, ("echa", "ech")) and _said(folded, ("atras$",)):
            return "restore"
        if _said(folded, ("quita$", "quitar")):
            return "restore"
    if _said(folded, _CHANGED) and _said(folded, _UPDATE):
        return "changed"
    return None


def _intent_copy(text: str) -> bool:
    folded = _folded_words(text)
    if _said(folded, _BACKUP):
        return False
    if _said(folded, _COPY):
        return True
    if _said(folded, _COPY_SYNONYM):
        return _said(folded, _COPY_TARGET) or any(
            "." in tok or "/" in tok for tok in path_tokens(text)
        )
    return False


def _intent_install(text: str) -> bool:
    folded = _folded_words(text)
    if _said(folded, _LISTING) and _said(folded, _ALREADY):
        return False
    strong_stems = tuple(s for s in _INSTALL if s not in _WEAK_INSTALL)
    has_strong = _said_except(folded, strong_stems, _ALREADY)
    has_weak = _said_except(folded, _WEAK_INSTALL, _ALREADY)
    has_program_install = _said(folded, _PROGRAM) and _said(folded, _PROGRAM_INSTALL)
    has_device_install = (
        _said(folded, _DEVICE)
        and not _said(folded, _NOT_DEVICE_INSTALL)
        and (
            _said(folded, _DEVICE_INSTALL) or (_said(folded, ("set$",)) and _said(folded, ("up$",)))
        )
    )
    has_want_installed = (
        _said(folded, ("want$",))
        and _said(folded, ("installed$",))
        and not _said(folded, _LISTING)
        and not _said(folded, _INSTALL_QUERY_GUARD)
    )
    if not (
        has_strong
        or (has_weak and _said(folded, _PROGRAM))
        or has_program_install
        or has_device_install
        or has_want_installed
    ):
        return False
    if _said(folded, _NOT_APP_INSTALL):
        return bool(_leftover_query(text, _INSTALL + _NOT_APP_INSTALL))
    return True


def _install_leads_copy(text: str) -> bool:
    """True when an explicit install request merely describes a copy app."""
    folded = _folded_words(text)
    if not _said(folded, _PROGRAM):
        return False
    strong_stems = tuple(s for s in _INSTALL if s not in _WEAK_INSTALL)
    words = _ordered_folded_words(text)
    install_pos = _first_stem_pos(words, strong_stems, _ALREADY)
    copy_pos = _first_stem_pos(words, _COPY + _COPY_SYNONYM)
    return install_pos is not None and (copy_pos is None or install_pos < copy_pos)


def which(tools: FileTools, text: str) -> Recipe | None:
    """The recipe this message starts, or None. Needed functions must be listed."""
    asked = request_part(text)
    if not asked:
        return None
    copy_intent = _intent_copy(asked)
    install_intent = _intent_install(asked)
    copy_and_install = (
        ((install_intent, INSTALL, ()), (copy_intent, COPY, ()))
        if copy_intent and install_intent and _install_leads_copy(asked)
        else ((copy_intent, COPY, ()), (install_intent, INSTALL, ()))
    )
    for intent, recipe, needed_extra in (
        (_intent_rollback(asked), ROLLBACK, ()),
        *copy_and_install,
    ):
        if not intent:
            continue
        if recipe is ROLLBACK and intent == "changed":
            needed = ((SYSTEM_TOOL, "list_snapshots"),)
        else:
            needed = recipe.needed
        if all(_available(tools, t, op) for t, op in (*needed, *needed_extra)):
            return recipe
    return None


def wants(tools: FileTools, text: str) -> bool:
    """Whether a message starts one of the recipes, in any of the 15 languages."""
    return which(tools, text) is not None


def language(text: str) -> str:
    """The language of the person's message, for the fixed sentences.

    Same idea as ``mail_flow.language``: a short message like "Встанови
    Firefox" is mixed, so a lone Ukrainian (or other Cyrillic) word is
    enough. The result is always a key of ``SAY``.
    """
    from gloxi.bench import guess_language

    found = guess_language(text)
    letters = [c for c in text if c.isalpha()]
    cyrillic = sum(1 for c in letters if "\u0400" <= c <= "\u04ff")
    russian_only = any(c in "ыэъёЫЭЪЁ" for c in text)
    if found is None and letters and 2 * cyrillic > len(letters) and not russian_only:
        found = "uk"
    if found is None or (found == "ca" and mail_flow._interface_language() == "ca@valencia"):
        found = mail_flow._interface_language() or found
    if found == "ca" and mail_flow._interface_language() == "ca@valencia":
        found = "ca@valencia"
    return found if found in SAY else "en"


def _joined(first: str, second: str) -> str:
    return f"{first} {second}" if second else first


def _why_not(say: Mapping[str, str], outcome: ToolOutcome | None) -> str:
    if outcome is None:
        return ""
    if outcome.status == "error":
        return say["tool_error"]
    if outcome.status != "denied":
        return ""
    return say.get(outcome.code, "")


def _resolve(ctx: Mapping[str, Any], value: Any) -> Any:
    if not isinstance(value, Ref):
        return value
    cur: Any = ctx
    for part in value.path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _as_list(value: Any, *keys: str) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, Mapping):
        for key in keys:
            got = value.get(key)
            if isinstance(got, list):
                return got
    return []


def snapshots_from(result: Any) -> list[dict[str, Any]]:
    """The saved states a ``list_snapshots`` result named, as dicts with a value."""
    found: list[dict[str, Any]] = []
    for item in _as_list(result, "snapshots", "states", "items"):
        if not isinstance(item, Mapping):
            continue
        value = item.get("snapshot", item.get("number", item.get("id", item.get("value"))))
        if value in (None, "", 0, "0"):
            continue
        date_ = item.get("date") or item.get("time") or item.get("created") or ""
        description = item.get("description") or item.get("summary") or ""
        found.append(
            {
                "snapshot": value,
                "date": str(date_)[:MAX_NAME],
                "description": plain_line(str(description))[:MAX_DESCRIPTION],
                "current": bool(item.get("current") or item.get("active")),
                "next": bool(item.get("next") or item.get("default")),
            }
        )
    return found


def snapshot_value_in(value: Any, listed: Sequence[Mapping[str, Any]]) -> Any | None:
    """The listed snapshot value that matches ``value``, or None if it was invented."""
    for item in listed:
        kept = item.get("snapshot")
        if kept == value or str(kept) == str(value):
            return kept
    return None


def apps_from(result: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for item in _as_list(result, "apps", "results", "items"):
        if not isinstance(item, Mapping):
            continue
        app_id = item.get("app_id") or item.get("id")
        if not isinstance(app_id, str) or not app_id.strip():
            continue
        name = item.get("name") or app_id
        app = {
            "app_id": app_id.strip()[:MAX_NAME],
            "name": plain_line(str(name))[:MAX_NAME] or app_id.strip()[:MAX_NAME],
        }
        if isinstance(item.get("remote"), str) and item["remote"]:
            app["remote"] = item["remote"][:MAX_NAME]
        found.append(app)
    return found


def app_in(app_id: Any, listed: Sequence[Mapping[str, Any]]) -> dict[str, Any] | None:
    if not isinstance(app_id, str):
        return None
    for item in listed:
        if item.get("app_id") == app_id:
            return dict(item)
    return None


_PATH_TOKEN = re.compile(
    r'«([^»]{1,512})»|"([^"]{1,512})"|\'([^\']{1,512})\'|(~/[^\s]{1,512})'
    r"|(/[^\s]{1,512})|(\b[\w.-]+\.[\w]{1,8}\b)"
)
# "copy notes.txt to Archive": the folder after a preposition, when unquoted.
_PATH_AFTER = re.compile(
    r"(?i)\b(?:to|into|in|onto|у|в|до|на|do|na|nach|in|dans|vers|en|a|para|"
    r"per|în|į|hacia|per a)\s+([^\s,;:]+)"
)


def path_tokens(text: str) -> list[str]:
    """Path-like tokens taken from the person's message, in order, unique."""
    found: list[str] = []

    def add(token: str) -> None:
        token = token.strip().strip(".,;:)")
        if not token or len(token) > MAX_PATH or token in found:
            return
        found.append(token)

    for match in _PATH_TOKEN.finditer(text):
        add(next((g for g in match.groups() if g), ""))
    for match in _PATH_AFTER.finditer(text):
        token = match.group(1)
        looks_like_path = (
            "/" in token
            or "\\" in token
            or token.startswith("~")
            or "." in token
            or (token[:1].isalpha() and token[:1].isupper())
        )
        if looks_like_path and not _said(_folded_words(token), _COPY + _BACKUP + _INSTALL):
            add(token)
    # A short token that is already the end of a longer one is not a second place.
    kept: list[str] = []
    for token in found:
        if any(other != token and other.endswith(token) for other in found):
            continue
        kept.append(token)
    return kept


# Little words that are not a program name in a leftover query.
_SMALL = frozenset(
    {
        "a",
        "an",
        "the",
        "to",
        "of",
        "for",
        "and",
        "or",
        "on",
        "in",
        "at",
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "de",
        "del",
        "al",
        "y",
        "o",
        "le",
        "les",
        "du",
        "des",
        "et",
        "ou",
        "il",
        "lo",
        "gli",
        "i",
        "os",
        "as",
        "do",
        "da",
        "das",
        "e",
        "der",
        "die",
        "den",
        "dem",
        "und",
        "oder",
        "last",
        "latest",
        "letztes",
        "dernier",
        "ultima",
        "ostatni",
        "це",
        "цю",
        "цей",
        "та",
        "і",
        "й",
        "або",
        "програму",
        "program",
        "app",
        "aplicacion",
        "aplicacao",
        "anwendung",
        "programme",
        "please",
        "s'il",
        "sil",
        "te",
        "si",
        "pozhaluista",
    }
)


def _leftover_query(text: str, stems: Sequence[str]) -> str:
    """Words of the message that are not the intent stems, for a search query."""
    parts: list[str] = []
    for word in re.findall(r"\w+", text):
        one = _folded_words(word)
        if one and _said(one, stems):
            continue
        folded = next(iter(one), word.casefold())
        if folded in _SMALL or len(folded) <= 1:
            continue
        parts.append(word)
    return plain_line(" ".join(parts))[:MAX_QUERY]


# Words that may stand between "install" and the name of a shown app, and after it.
_AROUND_NAME = frozenset(
    {"the", "a", "app", "program", "please", "me", "програму", "застосунок", "мені"}
    | {"будь", "ласка", "el", "la", "programa", "por", "favor", "aplicación"}
)
# A whole app id written out ("org.telegram.desktop"): three or more dotted parts.
_APP_ID = re.compile(r"(?<![\w./-])[A-Za-z]\w*(?:\.[A-Za-z0-9_-]+){2,}(?![\w/])")


def _shown_app_asked(text: str, offered: Sequence[Mapping[str, str]]) -> str:
    """The id of the app of the last answer that the message names, or "".

    By its id, or by its name with nothing but the request around it: "Install Paint"
    after "Tux Paint" was shown is not Tux Paint.
    """
    written = {found.group() for found in _APP_ID.finditer(text)}
    for app in offered:
        if app["app_id"] in written:
            return app["app_id"]
    said = text.casefold().rstrip(" .!?…»”\"'")
    for polite in ("please", "будь ласка", "por favor"):
        said = said.removesuffix(polite).rstrip(" ,")
    for app in sorted(offered, key=lambda a: -len(a["name"])):
        name = app["name"].casefold().rstrip(".")
        if not name or not said.endswith(name):
            continue
        before = said[: -len(name)]
        if before and before[-1].isalnum():
            continue
        left = _leftover_query(before, _INSTALL).casefold().split()
        if all(word in _AROUND_NAME for word in left):
            return app["app_id"]
    return ""


def _format_desc(description: str) -> str:
    return f", {description}" if description else ""


def _count(value: Any) -> int:
    """A count taken from a program result: only a real int (bool is not a count)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _names(apps: Sequence[Mapping[str, Any]]) -> str:
    return ", ".join(f"{a['name']} ({a['app_id']})" for a in apps)


# -- the three recipes, as data ----------------------------------------------

ROLLBACK = Recipe(
    name="rollback",
    needed=((SYSTEM_TOOL, "list_snapshots"), (SYSTEM_TOOL, "rollback")),
    steps=(
        Step(kind="call", tool=SYSTEM_TOOL, operation="list_snapshots", why="list", save="listed"),
        Step(kind="guard", check="call_done:listed"),
        Step(kind="compute", compute="snapshots"),
        Step(kind="guard", check="has_snapshots", otherwise="no_snapshot"),
        Step(kind="ask", prompt=CHOOSE_SNAPSHOT_PROMPT, schema="snapshot_enum", save="choice"),
        Step(kind="guard", check="known_snapshot", otherwise="no_snapshot"),
        Step(kind="say", key="show_choice"),
        Step(
            kind="call",
            tool=SYSTEM_TOOL,
            operation="rollback",
            why="rollback",
            save="rolled",
            arguments={"snapshot": Ref("chosen")},
            when="intent_restore",
        ),
        Step(
            kind="say_outcome",
            save="rolled",
            done_key="rolled_back",
            fail_key="rollback_failed",
            when="intent_restore",
        ),
        Step(kind="say", key="what_changed", when="intent_changed"),
    ),
)

COPY = Recipe(
    name="copy",
    needed=((FILES_TOOL, "list"), (FILES_TOOL, "copy")),
    steps=(
        Step(kind="compute", compute="paths"),
        Step(kind="guard", check="has_two_paths", otherwise="need_paths"),
        Step(
            kind="ask",
            prompt=CHOOSE_PATHS_PROMPT,
            schema="paths_enum",
            save="choice",
            when="several_path_tokens",
        ),
        Step(kind="compute", compute="chosen_paths"),
        Step(kind="guard", check="paths_from_message", otherwise="need_paths"),
        Step(
            kind="call",
            tool=FILES_TOOL,
            operation="list",
            why="place",
            save="place",
            arguments={"path": Ref("place")},
        ),
        Step(kind="guard", check="place_ok", otherwise="place_missing"),
        Step(
            kind="call",
            tool=FILES_TOOL,
            operation="copy",
            why="copy",
            save="copied",
            arguments={"path": Ref("source"), "destination": Ref("destination")},
        ),
        Step(kind="say_outcome", save="copied", done_key="copy_done", fail_key="copy_failed"),
    ),
)

INSTALL = Recipe(
    name="install",
    needed=((APPS_TOOL, "search"), (APPS_TOOL, "install")),
    steps=(
        Step(kind="compute", compute="query"),
        Step(kind="guard", check="has_query", otherwise="need_app"),
        Step(
            kind="call",
            tool=APPS_TOOL,
            operation="search",
            why="search",
            save="found",
            arguments={"query": Ref("query")},
        ),
        Step(kind="guard", check="call_done:found"),
        Step(kind="compute", compute="apps"),
        Step(kind="guard", check="has_apps", otherwise="no_app"),
        Step(kind="say", key="several_apps", when="several_apps"),
        Step(kind="stop", when="several_apps"),
        Step(kind="ask", prompt=CHOOSE_APP_PROMPT, schema="app_enum", save="choice"),
        Step(kind="guard", check="known_app", otherwise="install_failed"),
        Step(
            kind="call",
            tool=APPS_TOOL,
            operation="install",
            why="install",
            save="done",
            arguments={"app_id": Ref("app_id"), "remote": Ref("remote")},
        ),
        Step(kind="say_outcome", save="done", done_key="installed", fail_key="install_failed"),
    ),
)

RECIPES: tuple[Recipe, ...] = (ROLLBACK, COPY, INSTALL)


class RecipeEngine:
    """Runs a recipe: calls go through ``tools``, the model only answers JSON."""

    def __init__(
        self,
        tools: FileTools,
        complete: Complete,
        *,
        today: date,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
        offered: Sequence[Mapping[str, str]] = (),
    ) -> None:
        self.offered = offered  # apps the last answer showed (name, app_id)
        self.tools = tools
        self.complete = complete
        self.today = today
        self.user_turn = user_turn
        self.on_tool = on_tool
        self.why = WHY["en"]
        self.stopped: ToolOutcome | None = None

    def run(self, text: str, recipe: Recipe | None = None) -> Iterator[str]:
        recipe = recipe or which(self.tools, text)
        if recipe is None:
            return
        lang = language(text)
        say, self.why = SAY[lang], WHY.get(lang, WHY["en"])
        self.stopped = None
        intent = (
            _intent_rollback(request_part(text))
            if recipe is ROLLBACK
            else ("copy" if recipe is COPY else "install")
        )
        ctx: dict[str, Any] = {
            "text": text,
            "lang": lang,
            "today": self.today,
            "recipe": recipe.name,
            "intent": intent,
            "say": say,
        }
        for step in recipe.steps:
            if ctx.get("stop"):
                return
            if step.when and not self._when(step.when, ctx):
                continue
            yield from self._step(step, ctx)

    def _when(self, name: str, ctx: Mapping[str, Any]) -> bool:
        if name == "intent_restore":
            return ctx.get("intent") == "restore"
        if name == "intent_changed":
            return ctx.get("intent") == "changed"
        if name == "several_path_tokens":
            return len(ctx.get("tokens") or ()) > 2
        if name == "several_apps":
            return len(ctx.get("apps") or ()) > 1
        return False

    def _step(self, step: Step, ctx: dict[str, Any]) -> Iterator[str]:
        if step.kind == "compute":
            self._compute(step.compute, ctx)
            return
        if step.kind == "guard":
            if step.check.startswith("call_done:"):
                name = step.check.split(":", 1)[1]
                outcome = ctx.get(name)
                if not isinstance(outcome, ToolOutcome) or outcome.status != "done":
                    say = ctx["say"]
                    told = _why_not(say, outcome if isinstance(outcome, ToolOutcome) else None)
                    yield told or say["tool_error"]
                    ctx["stop"] = True
                return
            if not self._check(step.check, ctx):
                yield self._say(ctx, step.otherwise)
                ctx["stop"] = True
            return
        if step.kind == "stop":
            ctx["stop"] = True
            return
        if step.kind == "say":
            yield self._say(ctx, step.key)
            return
        if step.kind == "say_outcome":
            yield self._say_outcome(ctx, step)
            return
        if step.kind == "ask":
            answer = self._ask(ctx, step)
            ctx[step.save or "choice"] = answer
            return
        if step.kind == "call":
            outcome = self._call(step, ctx)
            if step.save:
                ctx[step.save] = outcome
            return

    def _compute(self, name: str, ctx: dict[str, Any]) -> None:
        if name == "snapshots":
            listed = ctx.get("listed")
            result = listed.result if isinstance(listed, ToolOutcome) else None
            ctx["snapshots"] = snapshots_from(result)
            return
        if name == "paths":
            ctx["tokens"] = path_tokens(str(ctx.get("text") or ""))
            if len(ctx["tokens"]) == 2:
                ctx["source"], ctx["destination"] = ctx["tokens"]
            return
        if name == "chosen_paths":
            tokens = list(ctx.get("tokens") or [])
            if len(tokens) == 2 and "source" in ctx:
                ctx["place"] = _place_to_list(ctx["destination"])
                return
            choice = ctx.get("choice") if isinstance(ctx.get("choice"), Mapping) else {}
            source, dest = choice.get("source"), choice.get("destination")
            if source in tokens and dest in tokens and source != dest:
                ctx["source"], ctx["destination"] = source, dest
            else:
                ctx.pop("source", None)
                ctx.pop("destination", None)
            if "destination" in ctx:
                ctx["place"] = _place_to_list(ctx["destination"])
            return
        if name == "query":
            text = str(ctx.get("text") or "")
            shown = _shown_app_asked(text, self.offered)
            written = _APP_ID.search(text)  # may be a web address: it only narrows
            ctx["app_id_asked"] = shown or (written.group() if written else "")
            ctx["query"] = shown or _leftover_query(text, _INSTALL)
            return
        if name == "apps":
            found = ctx.get("found")
            result = found.result if isinstance(found, ToolOutcome) else None
            apps = apps_from(result)
            exact = app_in(ctx.get("app_id_asked"), apps)
            ctx["apps"] = [exact] if exact else apps
            return

    def _check(self, name: str, ctx: Mapping[str, Any]) -> bool:
        if name == "has_snapshots":
            return bool(ctx.get("snapshots"))
        if name == "known_snapshot":
            choice = ctx.get("choice") if isinstance(ctx.get("choice"), Mapping) else {}
            kept = snapshot_value_in(choice.get("snapshot"), ctx.get("snapshots") or ())
            if kept is None:
                return False
            # The value the call will use is the one the listing gave, not the model's.
            if isinstance(ctx, dict):
                item = next(i for i in ctx["snapshots"] if snapshot_value_in(kept, [i]) is not None)
                ctx["chosen"] = kept
                ctx["snapshot"] = kept
                ctx["date"] = item.get("date") or ""
                ctx["description"] = _format_desc(str(item.get("description") or ""))
            return True
        if name == "has_two_paths":
            tokens = ctx.get("tokens") or ()
            return len(tokens) >= 2
        if name == "paths_from_message":
            tokens = ctx.get("tokens") or ()
            return ctx.get("source") in tokens and ctx.get("destination") in tokens
        if name == "place_ok":
            place = ctx.get("place")
            return isinstance(place, ToolOutcome) and place.status == "done"
        if name == "has_query":
            return bool(str(ctx.get("query") or "").strip())
        if name == "has_apps":
            return bool(ctx.get("apps"))
        if name == "known_app":
            choice = ctx.get("choice") if isinstance(ctx.get("choice"), Mapping) else {}
            app = app_in(choice.get("app_id"), ctx.get("apps") or ())
            if app is None or not isinstance(ctx, dict):
                return False
            ctx["app_id"] = app["app_id"]
            ctx["name"] = app["name"]
            ctx["remote"] = app.get("remote")
            return True
        return False

    def _schema(self, name: str, ctx: Mapping[str, Any]) -> dict[str, Any]:
        if name == "snapshot_enum":
            values = [i["snapshot"] for i in ctx.get("snapshots") or ()]
            return {
                "type": "object",
                "properties": {"snapshot": {"enum": [*values, 0, "0"]}},
                "required": ["snapshot"],
            }
        if name == "paths_enum":
            tokens = list(ctx.get("tokens") or [])
            return {
                "type": "object",
                "properties": {
                    "source": {"type": "string", "enum": tokens},
                    "destination": {"type": "string", "enum": tokens},
                },
                "required": ["source", "destination"],
            }
        if name == "app_enum":
            ids = [a["app_id"] for a in ctx.get("apps") or ()]
            return {
                "type": "object",
                "properties": {"app_id": {"type": "string", "enum": [*ids, ""]}},
                "required": ["app_id"],
            }
        return {"type": "object"}

    def _ask(self, ctx: Mapping[str, Any], step: Step) -> dict[str, Any] | None:
        schema = self._schema(step.schema, ctx)
        extra = ""
        if step.schema == "snapshot_enum":
            listing = ctx.get("listed")
            body = (
                listing.for_model
                if isinstance(listing, ToolOutcome)
                else json.dumps({"snapshots": ctx.get("snapshots")}, ensure_ascii=False)
            )
            extra = (
                f"\n\nToday is {_weekday(self.today)}, {self.today.isoformat()}.\n"
                f"The user wrote: {ctx['text']}\n\nThe saved states:\n{body}"
            )
        elif step.schema == "paths_enum":
            extra = (
                f"\n\nThe user wrote: {ctx['text']}\n\n"
                "Path tokens from that message: "
                f"{json.dumps(ctx.get('tokens'), ensure_ascii=False)}"
            )
        elif step.schema == "app_enum":
            extra = (
                f"\n\nThe user wrote: {ctx['text']}\n\n"
                f"Search results: {json.dumps(ctx.get('apps'), ensure_ascii=False)}"
            )
        messages: list[Message] = [
            {"role": "system", "content": step.prompt + extra},
            {"role": "user", "content": str(ctx["text"])},
        ]
        return self._json(messages, schema)

    def _call(self, step: Step, ctx: Mapping[str, Any]) -> ToolOutcome:
        arguments: dict[str, Any] = {}
        for key, raw in step.arguments.items():
            value = _resolve(ctx, raw)
            if value is None or value == "":
                continue
            arguments[key] = value
        name = function_for(self.tools, step.tool, step.operation) or ""
        reason = self.why.get(step.why, step.why)
        raw = json.dumps({**arguments, "reason": reason}, ensure_ascii=False)
        outcome = self.tools.call(name, raw, user_turn=self.user_turn)
        if self.on_tool:
            self.on_tool(outcome)
        if outcome.status != "done" and self.stopped is None:
            self.stopped = outcome
        return outcome

    def _say(self, ctx: Mapping[str, Any], key: str) -> str:
        say = ctx["say"]
        template = say.get(key, "")
        values = {
            "snapshot": ctx.get("snapshot", ""),
            "date": ctx.get("date", ""),
            "description": ctx.get("description", ""),
            "query": ctx.get("query", ""),
            "names": _names(ctx.get("apps") or ()),
            "name": ctx.get("name", ""),
            "source": ctx.get("source", ""),
            "destination": ctx.get("destination", ""),
            "files": ctx.get("files", 0),
            "bytes": ctx.get("bytes", 0),
        }
        try:
            return template.format(**values)
        except (KeyError, ValueError, IndexError):
            return template

    def _say_outcome(self, ctx: Mapping[str, Any], step: Step) -> str:
        say = ctx["say"]
        outcome = ctx.get(step.save)
        if not isinstance(outcome, ToolOutcome):
            return _joined(say[step.fail_key], _why_not(say, None))
        if outcome.status == "done":
            result = outcome.result if isinstance(outcome.result, Mapping) else {}
            # Numbers come from the program, never from the model.
            ctx_out = dict(ctx)
            ctx_out["files"] = _count(result.get("files", result.get("count", 1 if result else 0)))
            ctx_out["bytes"] = _count(result.get("bytes", result.get("size", 0)))
            if isinstance(result.get("source"), str):
                ctx_out["source"] = result["source"]
            if isinstance(result.get("destination"), str):
                ctx_out["destination"] = result["destination"]
            if isinstance(result.get("name"), str):
                ctx_out["name"] = result["name"]
            return self._say(ctx_out, step.done_key)
        return _joined(say[step.fail_key], _why_not(say, outcome))

    def _json(self, messages: list[Message], schema: dict) -> dict | None:
        try:
            text = self.complete(messages, schema)
        except ModelUnavailable:
            raise
        except ModelError:
            return None
        try:
            value = json.loads(text.strip().removeprefix("```json").removesuffix("```"))
        except (ValueError, RecursionError):
            return None
        return value if isinstance(value, dict) else None


def _place_to_list(destination: str) -> str:
    """The folder to list to check the place: the destination if it looks like
    a folder, otherwise its parent."""
    text = destination.strip()
    if text.endswith("/") or text.endswith("\\"):
        return text.rstrip("/\\") or text
    parent = str(Path(text).parent)
    if parent in (".", ""):
        return text
    return parent


def _weekday(day: date) -> str:
    return ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")[
        day.weekday()
    ]
