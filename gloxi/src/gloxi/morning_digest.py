# SPDX-License-Identifier: GPL-3.0-or-later
"""A morning digest as fixed steps: today's events and what needs attention.

"Що на сьогодні?", "Morning briefing", "Resumen de hoy": Gloxi reads three
programs itself, with no model between them, and tells the result in fixed
sentences in the language of the message:

1. today's events (calendar ``list_events``, ``period=today``);
2. the number of unread emails (mail ``list_folders``: the count of the inbox, no message is read);
3. the backups (backup ``status``): off, none yet, failed or older than two days;
4. the computer's health (hardware ``hardware_health``): low disk space or
   memory, a worn battery.

Every call is read-only and goes through Sandro like any other. What a
program could not give is said once ("some of it could not be read"), never
guessed. The titles of events are other people's text: they are shown to the
person as they are (one line, no control or direction marks), never given to
a model. Email is only a count of the unread ones, no senders or subjects; the digest
of the inbox itself is ``gloxi.mail_digest`` (a separate request).

Off until measured: ``[tools] morning_digest`` or ``GLOXI_MORNING_DIGEST``.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Callable, Iterator
from typing import Any

from gloxi import mail_flow
from gloxi.tools import (
    CALENDAR_TOOL,
    HARDWARE_TOOL,
    MAIL_TOOL,
    FileTools,
    ToolOutcome,
    _folded_words,
    _has,
    plain_line,
)

BACKUP_TOOL = "org.vilna.mcp.backup"
MAX_WORDS = 10
MAX_EVENTS = 8
MAX_TITLE = 80
LATE_DAYS = 2

# (tool, operation, arguments) of each step.
# The unread count comes from the folder list (read level, no one else's text),
# not from a list of messages: reading a message puts other people's words in the
# conversation, and then Sandro asks for every later program with a warning about
# suspicious content. The calendar goes last for the same reason: its titles are
# other people's text.
STEPS = (
    (BACKUP_TOOL, "status", {}),
    (HARDWARE_TOOL, "hardware_health", {}),
    (MAIL_TOOL, "list_folders", {}),
    (CALENDAR_TOOL, "list_events", {"period": "today"}),
)

# Folded stems. A word like "digest" or "briefing" alone is enough; a plain
# "summary" needs "today" or "morning" beside it.
_DIGEST = (
    "даиджест", "digest", "briefing", "брифінг", "зведен", "zestawien", "tagesubersicht",
    "tagesplan",
)  # fmt: skip
_SUMMARY = (
    "підсум", "огляд", "summary", "overview", "resum", "podsumow", "zusammenfass", "ubersicht",
    "bilan", "riepilog", "sintesi", "rezumat", "souhrn", "santrauk", "apzvalg", "laburpen",
    "sumari", "sumario",
)  # fmt: skip
_TODAY = (
    "сьогодн", "today", "hoy$", "dzis", "heute", "aujourd", "oggi", "azi$", "dnes", "siandien",
    "avui", "hoxe", "gaur", "hoje", "ранк", "morning", "manana", "rano$", "morgen", "matin",
    "mattina", "dimineata", "rytas", "rytoj", "mati$", "manha", "goiza",
)  # fmt: skip
_NOT_MINE = (
    "лист", "пошт", "mail", "email", "correo", "poczt", "post$", "courriel", "posta",
)  # fmt: skip

# Request words that give the language away (mail_flow.language reads "Resumen
# de hoy" as German because of "de").
_MARKERS: dict[str, tuple[str, ...]] = {
    "es": ("resumen", "hoy$", "manana"),
    "ca": ("resum$", "avui"),
    "uk": ("сьогодн", "підсум", "огляд", "зведен", "ранк"),
    "pl": ("dzis", "podsumow", "zestawien", "rano$"),
    "de": ("heute", "zusammenfass", "ubersicht", "tagesubersicht"),
    "fr": ("aujourd", "bilan", "matin", "resume$"),
    "it": ("oggi", "riepilog", "sintesi", "mattina"),
    "pt": ("hoje", "sumario", "manha", "resumo"),
    "en": ("today", "summary", "overview", "briefing", "digest", "morning"),
}


def wants(tools: FileTools, text: str) -> bool:
    """One short request for the day's picture, with at least one program to read."""
    if not text or len(text) > 120:
        return False
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS:
        return False
    # A request about email is the mail digest's, not this one's.
    if any(_has(folded, s) for s in _NOT_MINE):
        return False
    said = any(_has(folded, s) for s in _DIGEST) or (
        any(_has(folded, s) for s in _SUMMARY) and any(_has(folded, s) for s in _TODAY)
    )
    if not said:
        return False
    return any(tools.function_for(tool, op) for tool, op, _ in STEPS)


SAY: dict[str, dict[str, str]] = {
    "uk": {
        "unread": "Непрочитаних листів: {n}.",
        "head": "Сьогодні:",
        "events": "Події:",
        "no_events": "Подій на сьогодні немає.",
        "backup_failed": "Остання копія не вдалася.",
        "backup_late": "Копії не було вже {days} дн.",
        "backup_none": "Копій ще немає.",
        "backup_off": "Копії вимкнено.",
        "disk": "Мало місця на диску {mount}: вільно {free} ГБ.",
        "memory": "Мало вільної пам'яті.",
        "battery": "Батарея зношена: {percent} % ємності.",
        "fine": "Нічого, що потребувало б уваги.",
        "partial": "Частину даних отримати не вдалося.",
    },
    "en": {
        "unread": "Unread emails: {n}.",
        "head": "Today:",
        "events": "Events:",
        "no_events": "No events today.",
        "backup_failed": "The last backup failed.",
        "backup_late": "No backup for {days} days.",
        "backup_none": "No backup yet.",
        "backup_off": "Backups are off.",
        "disk": "Low space on {mount}: {free} GB free.",
        "memory": "Little free memory.",
        "battery": "The battery is worn: {percent}% of its capacity.",
        "fine": "Nothing needs your attention.",
        "partial": "Some of it could not be read.",
    },
    "es": {
        "unread": "Correos sin leer: {n}.",
        "head": "Hoy:",
        "events": "Eventos:",
        "no_events": "Hoy no hay eventos.",
        "backup_failed": "La última copia falló.",
        "backup_late": "Hace {days} días sin copia.",
        "backup_none": "Aún no hay copias.",
        "backup_off": "Las copias están desactivadas.",
        "disk": "Poco espacio en {mount}: {free} GB libres.",
        "memory": "Queda poca memoria libre.",
        "battery": "La batería está desgastada: {percent} % de su capacidad.",
        "fine": "Nada requiere tu atención.",
        "partial": "No se pudo leer una parte.",
    },
    "pl": {
        "unread": "Nieprzeczytane wiadomości: {n}.",
        "head": "Dziś:",
        "events": "Wydarzenia:",
        "no_events": "Dziś nie ma wydarzeń.",
        "backup_failed": "Ostatnia kopia się nie udała.",
        "backup_late": "Brak kopii od {days} dni.",
        "backup_none": "Nie ma jeszcze kopii.",
        "backup_off": "Kopie są wyłączone.",
        "disk": "Mało miejsca na {mount}: wolne {free} GB.",
        "memory": "Mało wolnej pamięci.",
        "battery": "Bateria jest zużyta: {percent}% pojemności.",
        "fine": "Nic nie wymaga uwagi.",
        "partial": "Części danych nie udało się odczytać.",
    },
    "de": {
        "unread": "Ungelesene E-Mails: {n}.",
        "head": "Heute:",
        "events": "Termine:",
        "no_events": "Heute stehen keine Termine an.",
        "backup_failed": "Die letzte Sicherung ist fehlgeschlagen.",
        "backup_late": "Seit {days} Tagen keine Sicherung.",
        "backup_none": "Noch keine Sicherung.",
        "backup_off": "Sicherungen sind aus.",
        "disk": "Wenig Platz auf {mount}: {free} GB frei.",
        "memory": "Wenig freier Speicher.",
        "battery": "Der Akku ist verschlissen: {percent} % der Kapazität.",
        "fine": "Nichts braucht deine Aufmerksamkeit.",
        "partial": "Ein Teil konnte nicht gelesen werden.",
    },
    "fr": {
        "unread": "Courriels non lus : {n}.",
        "head": "Aujourd'hui :",
        "events": "Événements :",
        "no_events": "Aucun événement aujourd'hui.",
        "backup_failed": "La dernière sauvegarde a échoué.",
        "backup_late": "Pas de sauvegarde depuis {days} jours.",
        "backup_none": "Pas encore de sauvegarde.",
        "backup_off": "Les sauvegardes sont désactivées.",
        "disk": "Peu de place sur {mount} : {free} Go libres.",
        "memory": "Peu de mémoire libre.",
        "battery": "La batterie est usée : {percent} % de sa capacité.",
        "fine": "Rien ne demande ton attention.",
        "partial": "Une partie n'a pas pu être lue.",
    },
    "it": {
        "unread": "Email non lette: {n}.",
        "head": "Oggi:",
        "events": "Eventi:",
        "no_events": "Oggi non ci sono eventi.",
        "backup_failed": "L'ultimo backup è fallito.",
        "backup_late": "Nessun backup da {days} giorni.",
        "backup_none": "Ancora nessun backup.",
        "backup_off": "I backup sono disattivati.",
        "disk": "Poco spazio su {mount}: {free} GB liberi.",
        "memory": "Poca memoria libera.",
        "battery": "La batteria è usurata: {percent}% della capacità.",
        "fine": "Niente richiede la tua attenzione.",
        "partial": "Una parte non si è potuta leggere.",
    },
    "ro": {
        "unread": "E-mailuri necitite: {n}.",
        "head": "Astăzi:",
        "events": "Evenimente:",
        "no_events": "Astăzi nu sunt evenimente.",
        "backup_failed": "Ultima copie a eșuat.",
        "backup_late": "Nicio copie de {days} zile.",
        "backup_none": "Încă nu există copii.",
        "backup_off": "Copiile sunt oprite.",
        "disk": "Spațiu puțin pe {mount}: {free} GB liberi.",
        "memory": "Memorie liberă puțină.",
        "battery": "Bateria este uzată: {percent}% din capacitate.",
        "fine": "Nimic nu cere atenția ta.",
        "partial": "O parte nu a putut fi citită.",
    },
    "cs": {
        "unread": "Nepřečtené e-maily: {n}.",
        "head": "Dnes:",
        "events": "Události:",
        "no_events": "Dnes nejsou žádné události.",
        "backup_failed": "Poslední záloha selhala.",
        "backup_late": "Už {days} dní bez zálohy.",
        "backup_none": "Zatím žádná záloha.",
        "backup_off": "Zálohy jsou vypnuté.",
        "disk": "Málo místa na {mount}: volných {free} GB.",
        "memory": "Málo volné paměti.",
        "battery": "Baterie je opotřebená: {percent} % kapacity.",
        "fine": "Nic nevyžaduje tvou pozornost.",
        "partial": "Část se nepodařilo přečíst.",
    },
    "lt": {
        "unread": "Neperskaityti laiškai: {n}.",
        "head": "Šiandien:",
        "events": "Įvykiai:",
        "no_events": "Šiandien įvykių nėra.",
        "backup_failed": "Paskutinė atsarginė kopija nepavyko.",
        "backup_late": "Jau {days} d. nėra kopijos.",
        "backup_none": "Kopijų dar nėra.",
        "backup_off": "Atsarginės kopijos išjungtos.",
        "disk": "Mažai vietos diske {mount}: laisva {free} GB.",
        "memory": "Mažai laisvos atminties.",
        "battery": "Baterija nusidėvėjusi: {percent} % talpos.",
        "fine": "Nieko, kam reikėtų dėmesio.",
        "partial": "Dalies nepavyko perskaityti.",
    },
    "ca": {
        "unread": "Correus sense llegir: {n}.",
        "head": "Avui:",
        "events": "Esdeveniments:",
        "no_events": "Avui no hi ha esdeveniments.",
        "backup_failed": "L'última còpia ha fallat.",
        "backup_late": "Fa {days} dies sense còpia.",
        "backup_none": "Encara no hi ha còpies.",
        "backup_off": "Les còpies estan desactivades.",
        "disk": "Poc espai a {mount}: {free} GB lliures.",
        "memory": "Queda poca memòria lliure.",
        "battery": "La bateria està gastada: {percent} % de la capacitat.",
        "fine": "Res no requereix la teva atenció.",
        "partial": "No s'ha pogut llegir una part.",
    },
    "gl": {
        "unread": "Correos sen ler: {n}.",
        "head": "Hoxe:",
        "events": "Eventos:",
        "no_events": "Hoxe non hai eventos.",
        "backup_failed": "A última copia fallou.",
        "backup_late": "Hai {days} días sen copia.",
        "backup_none": "Aínda non hai copias.",
        "backup_off": "As copias están desactivadas.",
        "disk": "Pouco espazo en {mount}: {free} GB libres.",
        "memory": "Queda pouca memoria libre.",
        "battery": "A batería está desgastada: {percent} % da capacidade.",
        "fine": "Nada require a túa atención.",
        "partial": "Non se puido ler unha parte.",
    },
    "eu": {
        "unread": "Irakurri gabeko mezuak: {n}.",
        "head": "Gaur:",
        "events": "Gertaerak:",
        "no_events": "Gaur ez dago gertaerarik.",
        "backup_failed": "Azken babeskopiak huts egin du.",
        "backup_late": "{days} egun babeskopiarik gabe.",
        "backup_none": "Oraindik ez dago babeskopiarik.",
        "backup_off": "Babeskopiak itzalita daude.",
        "disk": "Leku gutxi {mount} unitatean: {free} GB libre.",
        "memory": "Memoria libre gutxi.",
        "battery": "Bateria higatuta dago: gaitasunaren % {percent}.",
        "fine": "Ezerk ez du zure arreta eskatzen.",
        "partial": "Zati bat ezin izan da irakurri.",
    },
    "pt": {
        "unread": "E-mails por ler: {n}.",
        "head": "Hoje:",
        "events": "Eventos:",
        "no_events": "Hoje não há eventos.",
        "backup_failed": "A última cópia falhou.",
        "backup_late": "Há {days} dias sem cópia.",
        "backup_none": "Ainda não há cópias.",
        "backup_off": "As cópias estão desativadas.",
        "disk": "Pouco espaço em {mount}: {free} GB livres.",
        "memory": "Pouca memória livre.",
        "battery": "A bateria está gasta: {percent}% da capacidade.",
        "fine": "Nada precisa da sua atenção.",
        "partial": "Não foi possível ler uma parte.",
    },
}
SAY["ca@valencia"] = SAY["ca"]

WHY: dict[str, str] = {
    "uk": "Скласти огляд дня, про який ти попросив",
    "en": "Put together the overview of the day you asked for",
    "es": "Preparar el resumen del día que has pedido",
}


def _lang(text: str, ui_lang: str | None) -> str:
    if not text:
        # A scheduled digest nobody typed: the interface language, as its
        # heading and other lines are.
        return ui_lang if ui_lang in SAY else "en"
    folded = _folded_words(text)
    for code, stems in _MARKERS.items():
        if any(_has(folded, stem) for stem in stems):
            return code
    lang = mail_flow.language(text)
    return lang if lang in SAY else (ui_lang if ui_lang in SAY else "en")


# Sandro's answer to a request that said not to ask, when it would have had to.
UNASKED = "denied_no_permission"


class MorningDigest:
    """Reads the programs and tells the result in fixed sentences."""

    def __init__(
        self,
        tools: FileTools,
        *,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
        ui_lang: str | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.tools = tools
        self.user_turn = user_turn
        self.on_tool = on_tool
        self.ui_lang = ui_lang
        self.now = now
        self.unasked: list[str] = []  # tools Sandro would have had to ask about
        self.partial_said = False

    def read(
        self, steps: tuple[tuple[str, str, dict], ...], reason: str
    ) -> tuple[dict[str, Any], bool]:
        """Run the read-only ``steps``: the results by operation, and whether some were missed."""
        results: dict[str, Any] = {}
        missed = False
        for tool, operation, arguments in steps:
            name = self.tools.function_for(tool, operation)
            if not name:
                missed = True  # a program that is off or not installed: say so, once
                continue
            raw = json.dumps({**arguments, "reason": reason}, ensure_ascii=False)
            outcome = self.tools.call(name, raw, user_turn=self.user_turn)
            if self.on_tool:
                self.on_tool(outcome)
            if outcome.status == "done" and isinstance(outcome.result, dict):
                results[operation] = outcome.result
            elif outcome.code == UNASKED:
                self.unasked.append(tool)
            else:
                missed = True
        return results, missed

    def run(self, text: str) -> Iterator[str]:
        lang = _lang(text, self.ui_lang)
        say = SAY[lang]
        results, missed = self.read(STEPS, WHY.get(lang, WHY["en"]))
        lines = [say["head"]]
        if "list_events" in results:
            lines.append(_events(results["list_events"], say))
        unread = _unread(results.get("list_folders"))
        if unread:
            lines.append(say["unread"].format(n=unread))
        problems = _backup(results.get("status"), say, self.now()) + _health(
            results.get("hardware_health"), say
        )
        unread_all = (missed or self.unasked) and not results
        lines.extend(problems or ([] if unread_all else [say["fine"]]))
        if missed:
            lines.append(say["partial"])
            self.partial_said = True
        yield "\n".join(lines)


def _unread(result: Any) -> int:
    if not isinstance(result, dict):
        return 0
    for folder in result.get("folders") or []:
        if isinstance(folder, dict) and folder.get("role") == "inbox":
            count = folder.get("unread")
            # bool is a subclass of int: True is not a count of one.
            if type(count) is int and count > 0:
                return count
            return 0
    return 0


def _events(result: dict[str, Any], say: dict[str, str]) -> str:
    listed = result.get("events")
    # Only a list of events is read; a number or other value is no list, not a crash.
    if not isinstance(listed, (list, tuple)):
        listed = []
    events = [e for e in listed if isinstance(e, dict)]
    if not events:
        return say["no_events"]
    rows = []
    for event in events[:MAX_EVENTS]:
        title = plain_line(str(event.get("title") or ""))[:MAX_TITLE]
        start = str(event.get("start") or "")
        # The start is the calendar's text too: one line, no control or direction marks.
        when = "" if event.get("all_day") else plain_line(start[11:16])
        rows.append(f"• {when} {title}".replace("•  ", "• "))
    return say["events"] + "\n" + "\n".join(rows)


def _backup(status: Any, say: dict[str, str], now: float) -> list[str]:
    if not isinstance(status, dict):
        return []
    if not status.get("enabled"):
        return [say["backup_off"]]
    last = status.get("last_backup")
    if not isinstance(last, dict):
        return [say["backup_none"]]
    if not last.get("ok"):
        return [say["backup_failed"]]
    time_ = last.get("time")
    # A NaN or infinite time is no time: it cannot be turned into whole days.
    if isinstance(time_, (int, float)) and not isinstance(time_, bool) and math.isfinite(time_):
        days = int((now - time_) // 86400)
        if days >= LATE_DAYS:
            return [say["backup_late"].format(days=days)]
    return []


def _health(health: Any, say: dict[str, str]) -> list[str]:
    if not isinstance(health, dict):
        return []
    lines = []
    for item in health.get("attention") or []:
        if not isinstance(item, dict):
            continue
        kind = item.get("kind")
        mount = str(item.get("mount", ""))
        if kind == "disk_almost_full" and mount.startswith("/boot"):
            continue  # the boot partitions are small by design
        if kind == "disk_almost_full":
            lines.append(
                say["disk"].format(
                    mount=plain_line(str(item.get("mount", "")))[:40],
                    free=plain_line(str(item.get("free_gib", ""))),
                )
            )
        elif kind in ("memory_low", "slow_for_memory", "swap_busy"):
            lines.append(say["memory"])
        elif kind == "battery_worn":
            lines.append(
                say["battery"].format(percent=plain_line(str(item.get("health_percent", ""))))
            )
    return list(dict.fromkeys(lines))
