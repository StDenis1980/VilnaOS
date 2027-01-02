# SPDX-License-Identifier: GPL-3.0-or-later
""" "Are the latest updates installed?" as fixed steps.

Gloxi calls ``check_updates`` of the system tool itself and says what it found in
fixed words, in the language of the message. Left to the model, it listed the
saved states instead, which says nothing about new updates, and the long list
left no room for an answer (reference laptop, 2027-01-02).

Read-only, through Sandro like any other call. Without the function (an older
sandrod, Sandro-lite) the model answers as before.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator

from gloxi import lang_hint, mail_flow
from gloxi.howto import asks_how_to
from gloxi.tools import SYSTEM_TOOL, FileTools, ToolOutcome, _folded_words, _has

OPERATION = "check_updates"
MAX_WORDS = 14

# Folded stems ("$" at the end: the whole word).
_UPDATE = (
    "оновлен", "оновил", "update", "upgrade", "actualiz", "aktualiz", "aktualis",
    "mise$", "mises$", "aggiorn", "aktualizac", "atnaujin", "actualitz", "eguneratz", "eguneraket",
    "atualiz",
)  # fmt: skip
# "Is it current?" is said of a clock or a temperature too: these count only
# for a message that names the computer or the system.
_CURRENT = ("aktuell", "aktualn", "eguneratu")
_UP_TO_DATE = re.compile(r"\b(?:up[ -]to[ -]date|[aà] jour)\b", re.IGNORECASE)
# An "update on" something is its news, unless that something is the computer.
_NEWS_OF = re.compile(
    r"\bupdates? (?:on|about|from) (?!(?:my |this |the )?(?:computer|laptop|system|pc)\b)",
    re.IGNORECASE,
)
# The words of a bare question, "чи є оновлення?", which needs no word for the computer.
_FILLER_WORDS = (
    "є чи нові нових якісь ще a an any are there is new for the do i have some of de del hay "
    "alguna algún las los jakieś są nowe es neue irgendwelche des les y il ci sono dei gli "
    "nuovi există sunt noi jsou nějaké ar yra naujų hi ha noves hai novas ba al dago há novos"
)
_FILLER = frozenset(_FILLER_WORDS.split())
# "Are the latest updates installed?" is about the computer without naming it.
_INSTALLED = ("встановлен", "install", "instal", "zainstalow", "nainstalov", "idiegt")
_SYSTEM = (
    "систем", "комп", "ноутбук", "вільн", "system", "sistem", "computer", "laptop", "pc$",
    "vilna", "equipo", "ordenador", "rechner", "ordinateur", "komputer", "pocitac", "kompiuter",
    "ordinador", "ordenagailu",
)  # fmt: skip
_ASKS = (
    "чи$", "переві", "глянь", "подивись", "останн", "нові$", "свіж", "актуальн",
    "check", "any$", "latest", "installed", "available", "pending", "up$",
    "compru", "revisa", "mira$", "hay$", "ultim", "instalad",
    "czy$", "sprawdz", "ostatni", "najnowsz", "zainstalow",
    "prufe", "pruf$", "gibt", "neueste", "installiert", "sind$", "ist$",
    "verifie", "est$", "derniere", "installee", "jour$",
    "controlla", "verifica", "ci$", "installat",
    "verificat", "exista", "instalate",
    "zkontroluj", "jsou$", "posledni", "nainstalov",
    "patikrink", "ar$", "naujaus", "idiegt",
    "comprova", "hi$", "darrer", "instal",
    "hai$", "egiaztatu", "dago", "azken", "atualizad",
)  # fmt: skip
# The message is about something else: a program's updates, going back, what an
# update broke, a schedule, or how to switch updates off.
_OTHER = (
    "програм", "застосун", "firefox", "flatpak", "прилож", "app$", "apps$", "program",
    "aplicaci", "aplikac", "applica", "anwendung", "logiciel",
    "новин", "news", "чат", "chat", "проєкт", "проект", "project", "noticia", "nachricht",
    "wiadomos", "nouvelle", "notizi", "projekt", "proyecto", "progetto", "projet",
    "годин", "time$", "clock", "uhrzeit", "godzin", "czas", "температур", "temperat", "hora$",
    "heure", "orario", "чому", "why", "коли", "when", "cuando", "warum", "pourquoi", "perche",
    "dlaczego",
    "відко", "поверн", "знімк", "після", "перед", "пiсля", "вимк", "щодня", "нагада",
    "rollback", "snapshot", "undo", "after", "before", "disable", "remind", "every",
    "despues", "antes", "nach", "apres", "avant", "dopo", "prima$",
    "лист", "пошт", "mail", "календар", "calendar", "file", "файл", "документ", "document",
)  # fmt: skip


SAY: dict[str, dict[str, str]] = {
    "uk": {
        "done": "Так, система має останні оновлення: нових пакунків немає.",
        "waiting": "Ще не все. Пакунків, що чекають на встановлення: {n}{size}. Вони "
        "встановляться під час автоматичного оновлення й запрацюють після перезапуску.",
        "size": " (завантажити близько {mb} МБ)",
        "restart": "Оновлення вже встановлено, але воно ще не працює. Перезапустіть комп'ютер.",
        "running": "Перевірка ще триває. Запитайте за хвилину.",
        "failed": "Не вдалося перевірити оновлення. Можливо, немає інтернету або саме зараз "
        "система оновлюється. Спробуйте трохи пізніше.",
        "unavailable": "На цьому комп'ютері я не можу перевірити оновлення.",
        "version": "Версія системи: {version}.",
    },
    "en": {
        "done": "Yes, the system has the latest updates: there are no new packages.",
        "waiting": "Not all of them yet. Packages waiting to be installed: {n}{size}. The "
        "automatic update will install them, and they take effect after a restart.",
        "size": " (about {mb} MB to download)",
        "restart": "An update is installed but not in use yet. Restart the computer.",
        "running": "The check is still running. Ask again in a minute.",
        "failed": "I could not check for updates. There may be no internet, or the system is "
        "updating right now. Try again a little later.",
        "unavailable": "I cannot check for updates on this computer.",
        "version": "System version: {version}.",
    },
    "es": {
        "done": "Sí, el sistema tiene las últimas actualizaciones: no hay paquetes nuevos.",
        "waiting": "Todavía no todas. Paquetes pendientes de instalar: {n}{size}. La "
        "actualización automática los instalará y se aplicarán al reiniciar.",
        "size": " (unos {mb} MB por descargar)",
        "restart": "Hay una actualización instalada que aún no está en uso. Reinicia el equipo.",
        "running": "La comprobación sigue en marcha. Vuelve a preguntar en un minuto.",
        "failed": "No he podido comprobar las actualizaciones. Puede que no haya internet o que "
        "el sistema se esté actualizando ahora. Inténtalo un poco más tarde.",
        "unavailable": "En este equipo no puedo comprobar las actualizaciones.",
        "version": "Versión del sistema: {version}.",
    },
    "pl": {
        "done": "Tak, system ma najnowsze aktualizacje: nie ma nowych pakietów.",
        "waiting": "Jeszcze nie wszystkie. Pakiety czekające na instalację: {n}{size}. "
        "Zainstaluje je automatyczna aktualizacja, a zaczną działać po ponownym uruchomieniu.",
        "size": " (do pobrania około {mb} MB)",
        "restart": "Aktualizacja jest zainstalowana, ale jeszcze nie działa. Uruchom komputer "
        "ponownie.",
        "running": "Sprawdzanie jeszcze trwa. Zapytaj za minutę.",
        "failed": "Nie udało się sprawdzić aktualizacji. Może nie ma internetu albo system "
        "właśnie się aktualizuje. Spróbuj trochę później.",
        "unavailable": "Na tym komputerze nie mogę sprawdzić aktualizacji.",
        "version": "Wersja systemu: {version}.",
    },
    "de": {
        "done": "Ja, das System hat die neuesten Updates: Es gibt keine neuen Pakete.",
        "waiting": "Noch nicht alle. Pakete, die auf die Installation warten: {n}{size}. Das "
        "automatische Update installiert sie, wirksam werden sie nach einem Neustart.",
        "size": " (etwa {mb} MB herunterzuladen)",
        "restart": "Ein Update ist installiert, aber noch nicht aktiv. Starten Sie den Computer "
        "neu.",
        "running": "Die Prüfung läuft noch. Fragen Sie in einer Minute noch einmal.",
        "failed": "Ich konnte nicht nach Updates suchen. Vielleicht gibt es kein Internet, oder "
        "das System wird gerade aktualisiert. Versuchen Sie es etwas später.",
        "unavailable": "Auf diesem Computer kann ich nicht nach Updates suchen.",
        "version": "Systemversion: {version}.",
    },
    "fr": {
        "done": "Oui, le système a les dernières mises à jour : il n'y a pas de nouveaux paquets.",
        "waiting": "Pas encore toutes. Paquets en attente d'installation : {n}{size}. La mise à "
        "jour automatique les installera ; ils prendront effet après un redémarrage.",
        "size": " (environ {mb} Mo à télécharger)",
        "restart": "Une mise à jour est installée mais pas encore active. Redémarrez l'ordinateur.",
        "running": "La vérification est encore en cours. Redemandez dans une minute.",
        "failed": "Je n'ai pas pu vérifier les mises à jour. Il n'y a peut-être pas d'internet, "
        "ou le système est en train de se mettre à jour. Réessayez un peu plus tard.",
        "unavailable": "Je ne peux pas vérifier les mises à jour sur cet ordinateur.",
        "version": "Version du système : {version}.",
    },
    "it": {
        "done": "Sì, il sistema ha gli ultimi aggiornamenti: non ci sono pacchetti nuovi.",
        "waiting": "Non ancora tutti. Pacchetti in attesa di installazione: {n}{size}. Li "
        "installerà l'aggiornamento automatico e avranno effetto dopo un riavvio.",
        "size": " (circa {mb} MB da scaricare)",
        "restart": "Un aggiornamento è installato ma non è ancora in uso. Riavvia il computer.",
        "running": "Il controllo è ancora in corso. Richiedi tra un minuto.",
        "failed": "Non sono riuscita a controllare gli aggiornamenti. Forse manca internet o il "
        "sistema si sta aggiornando proprio ora. Riprova un po' più tardi.",
        "unavailable": "Su questo computer non posso controllare gli aggiornamenti.",
        "version": "Versione del sistema: {version}.",
    },
    "ro": {
        "done": "Da, sistemul are cele mai noi actualizări: nu există pachete noi.",
        "waiting": "Încă nu toate. Pachete care așteaptă instalarea: {n}{size}. Actualizarea "
        "automată le va instala și vor avea efect după o repornire.",
        "size": " (aproximativ {mb} MB de descărcat)",
        "restart": "O actualizare este instalată, dar nu este încă folosită. Reporniți "
        "calculatorul.",
        "running": "Verificarea încă rulează. Întrebați din nou peste un minut.",
        "failed": "Nu am putut verifica actualizările. Poate nu există internet sau sistemul se "
        "actualizează chiar acum. Încercați puțin mai târziu.",
        "unavailable": "Pe acest calculator nu pot verifica actualizările.",
        "version": "Versiunea sistemului: {version}.",
    },
    "cs": {
        "done": "Ano, systém má nejnovější aktualizace: žádné nové balíčky nejsou.",
        "waiting": "Ještě ne všechny. Balíčky čekající na instalaci: {n}{size}. Nainstaluje je "
        "automatická aktualizace a projeví se po restartu.",
        "size": " (ke stažení asi {mb} MB)",
        "restart": "Aktualizace je nainstalovaná, ale ještě se nepoužívá. Restartujte počítač.",
        "running": "Kontrola ještě běží. Zeptejte se za minutu.",
        "failed": "Aktualizace se nepodařilo zkontrolovat. Možná není internet nebo se systém "
        "právě aktualizuje. Zkuste to o něco později.",
        "unavailable": "Na tomto počítači aktualizace zkontrolovat nemohu.",
        "version": "Verze systému: {version}.",
    },
    "lt": {
        "done": "Taip, sistema turi naujausius atnaujinimus: naujų paketų nėra.",
        "waiting": "Dar ne visus. Diegimo laukiantys paketai: {n}{size}. Juos įdiegs "
        "automatinis atnaujinimas, o veikti jie pradės paleidus kompiuterį iš naujo.",
        "size": " (reikės atsisiųsti apie {mb} MB)",
        "restart": "Atnaujinimas įdiegtas, bet dar nenaudojamas. Paleiskite kompiuterį iš naujo.",
        "running": "Tikrinimas dar vyksta. Paklauskite po minutės.",
        "failed": "Nepavyko patikrinti atnaujinimų. Gal nėra interneto arba sistema kaip tik "
        "dabar atnaujinama. Pabandykite kiek vėliau.",
        "unavailable": "Šiame kompiuteryje negaliu patikrinti atnaujinimų.",
        "version": "Sistemos versija: {version}.",
    },
    "ca": {
        "done": "Sí, el sistema té les últimes actualitzacions: no hi ha paquets nous.",
        "waiting": "Encara no totes. Paquets pendents d'instal·lar: {n}{size}. L'actualització "
        "automàtica els instal·larà i tindran efecte després de reiniciar.",
        "size": " (uns {mb} MB per baixar)",
        "restart": "Hi ha una actualització instal·lada que encara no s'usa. Reinicieu "
        "l'ordinador.",
        "running": "La comprovació encara continua. Torneu a preguntar d'aquí a un minut.",
        "failed": "No he pogut comprovar les actualitzacions. Potser no hi ha internet o el "
        "sistema s'està actualitzant ara. Torneu-ho a provar una mica més tard.",
        "unavailable": "En aquest ordinador no puc comprovar les actualitzacions.",
        "version": "Versió del sistema: {version}.",
    },
    "gl": {
        "done": "Si, o sistema ten as últimas actualizacións: non hai paquetes novos.",
        "waiting": "Aínda non todas. Paquetes pendentes de instalar: {n}{size}. A actualización "
        "automática instalaraos e terán efecto despois de reiniciar.",
        "size": " (uns {mb} MB por descargar)",
        "restart": "Hai unha actualización instalada que aínda non está en uso. Reinicia o "
        "computador.",
        "running": "A comprobación segue en marcha. Volve preguntar nun minuto.",
        "failed": "Non puiden comprobar as actualizacións. Pode que non haxa internet ou que o "
        "sistema se estea actualizando agora. Téntao un pouco máis tarde.",
        "unavailable": "Neste computador non podo comprobar as actualizacións.",
        "version": "Versión do sistema: {version}.",
    },
    "eu": {
        "done": "Bai, sistemak azken eguneraketak ditu: ez dago pakete berririk.",
        "waiting": "Oraindik ez guztiak. Instalatzeko zain dauden paketeak: {n}{size}. "
        "Eguneratze automatikoak instalatuko ditu, eta berrabiarazi ondoren izango dute "
        "eragina.",
        "size": " ({mb} MB inguru deskargatzeko)",
        "restart": "Eguneraketa bat instalatuta dago, baina oraindik ez da erabiltzen. "
        "Berrabiarazi ordenagailua.",
        "running": "Egiaztapena oraindik martxan da. Galdetu berriro minutu batean.",
        "failed": "Ezin izan ditut eguneraketak egiaztatu. Agian ez dago internetik, edo "
        "sistema orain bertan eguneratzen ari da. Saiatu pixka bat geroago.",
        "unavailable": "Ordenagailu honetan ezin ditut eguneraketak egiaztatu.",
        "version": "Sistemaren bertsioa: {version}.",
    },
    "pt": {
        "done": "Sim, o sistema tem as últimas atualizações: não há pacotes novos.",
        "waiting": "Ainda não todas. Pacotes à espera de instalação: {n}{size}. A atualização "
        "automática vai instalá-los e terão efeito depois de reiniciar.",
        "size": " (cerca de {mb} MB por transferir)",
        "restart": "Há uma atualização instalada que ainda não está em uso. Reinicie o computador.",
        "running": "A verificação ainda está a decorrer. Pergunte de novo daqui a um minuto.",
        "failed": "Não consegui verificar as atualizações. Talvez não haja internet ou o "
        "sistema esteja a atualizar-se agora. Tente um pouco mais tarde.",
        "unavailable": "Neste computador não posso verificar as atualizações.",
        "version": "Versão do sistema: {version}.",
    },
}
SAY["ca@valencia"] = SAY["ca"]

WHY: dict[str, str] = {
    "uk": "Перевірити оновлення системи, як ти запитав",
    "en": "Check for system updates, as you asked",
    "es": "Comprobar las actualizaciones del sistema, como has pedido",
}


def asks(text: str) -> bool:
    """A short question about whether the system has its updates."""
    if not text or len(text) > 140 or asks_how_to(text):
        return False
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS:
        return False
    updates = any(_has(folded, s) for s in _UPDATE)
    current = bool(_UP_TO_DATE.search(text)) or any(_has(folded, s) for s in _CURRENT)
    if not (updates or current) or _NEWS_OF.search(text):
        return False
    if any(_has(folded, s) for s in _OTHER):
        return False
    if "?" not in text and not any(_has(folded, s) for s in _ASKS):
        return False
    if any(_has(folded, s) for s in _SYSTEM):
        return True
    return updates and (any(_has(folded, s) for s in _INSTALLED) or _bare(text))


def _bare(text: str) -> bool:
    """Only words that ask and the word for updates."""
    words = re.findall(r"\w+", text.casefold())
    return all(
        w in _FILLER or any(_has(_folded_words(w), s) for s in (*_UPDATE, *_ASKS)) for w in words
    )


def wants(tools: FileTools, text: str) -> bool:
    return asks(text) and tools.function_for(SYSTEM_TOOL, OPERATION) is not None


def say(result: object, lang: str) -> str:
    """The answer for what ``check_updates`` returned; anything else is "failed"."""
    words = SAY.get(lang) or SAY["en"]
    result = result if isinstance(result, dict) else {}
    check = result.get("check")
    if check == "done":
        packages, size = result.get("packages"), result.get("bytes")
        if not isinstance(packages, int) or packages < 0:
            told = words["failed"]
        elif packages == 0:
            told = words["done"]
        else:
            mb = round(size / 1_000_000) if isinstance(size, int) and size > 0 else 0
            shown = words["size"].format(mb=mb) if mb else ""
            told = words["waiting"].format(n=packages, size=shown)
    elif check in ("restart", "running", "unavailable"):
        told = words[check]
    else:
        told = words["failed"]
    version = result.get("version")
    if isinstance(version, str) and version.isascii() and version.isprintable() and version:
        told += " " + words["version"].format(version=version[:40])
    return told


class UpdateCheck:
    def __init__(
        self,
        tools: FileTools,
        *,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
        ui_lang: str | None = None,
    ) -> None:
        self.tools = tools
        self.user_turn = user_turn
        self.on_tool = on_tool
        self.ui_lang = ui_lang

    def run(self, text: str) -> Iterator[str]:
        guessed = mail_flow.language(text)
        lang = lang_hint.choose(guessed, self.ui_lang)
        lang = lang if lang in SAY else "en"
        name = self.tools.function_for(SYSTEM_TOOL, OPERATION)
        raw = json.dumps({"reason": WHY.get(lang, WHY["en"])}, ensure_ascii=False)
        outcome = self.tools.call(name, raw, user_turn=self.user_turn)
        if self.on_tool:
            self.on_tool(outcome)
        yield say(outcome.result if outcome.status == "done" else None, lang)
