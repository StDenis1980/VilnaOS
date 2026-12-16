# SPDX-License-Identifier: GPL-3.0-or-later
"""The secretary's most frequent requests as fixed steps (issue #592).

A 4B model is not reliable at choosing the function and its arguments in a
free conversation (gloxi-bench dialog 16 of 80). For the requests a secretary
gets most, Gloxi takes the steps itself, as ``gloxi.mail_flow`` does: it
calls the programs, asks the model only a narrow question held to a JSON
schema (which event, what time), checks the answer against what the programs
returned, and says the result in fixed sentences in the language of the
message. Every call still goes through Sandro, so the person is asked where
the levels say so.

Recipes in this module:

1. ``agenda``: what is in the calendar today, tomorrow, this or next week
   (read only, no model);
2. ``event_add``: add an event (the model reads title, day, time and place);
3. ``event_change``: move or cancel an event (the model picks one from the
   events the calendar listed, never an id it made up);
4. ``reminder``: "remind me at 18:00 to call" (the model reads text and time).

The names, dates and places that come from programs are other people's text:
they are shown as one plain line and never given to a model, except the event
titles, which the model needs to tell which event is meant (inside the
calendar function result, as for any other call).

Off until measured: ``[tools] recipes`` or ``GLOXI_RECIPES``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from gloxi import mail_flow
from gloxi.llm import Message, ModelError, ModelUnavailable
from gloxi.mail_flow import MailFlow
from gloxi.tools import (
    CALENDAR_TOOL,
    REMINDERS_TOOL,
    FileTools,
    ToolOutcome,
    _folded_words,
    _has,
    _stems,
    plain_line,
)

Complete = Callable[[list[Message], dict], str]

MAX_WORDS = 40
MAX_TEXT_CHARS = 400
MAX_EVENTS = 10
MAX_TITLE = 120
MAX_REMINDER = 200
MAX_MINUTES = 60 * 24 * 30
WINDOW_DAYS = 14

_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_WEEKDAYS = mail_flow._WEEKDAYS

# Folded stems of the period words, in the 15 languages. "next" only matters
# beside "week".
_TODAY = (
    "сьогодн", "today", "hoy$", "dzis", "dzisiaj", "heute", "aujourd", "oggi", "azi$", "astazi",
    "dnes", "siandien", "avui", "hoxe", "gaur", "hoje",
)  # fmt: skip
_TOMORROW = (
    "завтра", "tomorrow", "manana", "jutro", "morgen", "demain", "domani", "maine", "zitra",
    "rytoj", "dema$", "mana$", "bihar", "amanha",
)  # fmt: skip
_WEEK = (
    "тижн", "тиждень", "week", "semana", "tydzien", "tygodni", "woche", "semaine", "settiman",
    "saptaman", "tyden", "tydn", "savait", "setman", "aste$", "astean", "asteko",
)  # fmt: skip
_NEXT = (
    "наступн", "next", "proxim", "przyszl", "nastep", "nachst", "prochain", "prossim", "urmator",
    "viitoar", "pristi", "kit", "proper", "vinent", "seguinte", "hurrengo", "que$", "ven$",
)  # fmt: skip
# "When is the meeting with X" is a question about one event, not an agenda.
_WHEN = (
    "коли$", "when$", "cuando", "kiedy", "wann", "quand$", "quando", "cand$", "kdy$", "kada$",
    "quan$", "cando$", "noiz",
)  # fmt: skip
_MAIL_WORDS = ("лист", "пошт", "mail", "email", "correo", "poczt", "courriel", "posta", "corre")
# The follow-up without a calendar word ("move the first one an hour later") counts only after
# an agenda has been shown, and only with an ordinal or a pronoun-like word.
_ORDINAL = (
    "перш", "друг", "трет", "остан", "first", "second", "third", "last$", "primer", "segund",
    "tercer", "ultim", "pierwsz", "drug", "trzec", "ostatn", "erste", "zweite", "dritte",
    "letzte", "premier", "deuxieme", "dernier", "primo", "secondo", "ultimo", "prim", "pristi",
    "prvni", "druh", "posledn", "pirm", "antr", "paskutin", "primer", "segon", "ultim",
    "lehen", "bigarren", "azken", "primeir", "segund", "ultim", "it$", "that$", "this$",
    "ту$", "цю$", "ese$", "esa$", "ten$", "tę$", "ta$", "das$", "ce$", "cet$", "cela",
)  # fmt: skip


_ENGLISH = frozenset(
    {
        "remind", "add", "cancel", "move", "my", "the", "what", "whats", "what's", "calendar",
        "meeting", "event", "tomorrow", "today", "please", "call", "next", "week", "schedule",
        "delete",
    }
)  # fmt: skip


@dataclass
class State:
    """What the last agenda showed, so that "move the first one" has events to pick from."""

    events: list[dict[str, Any]] = field(default_factory=list)


def _said(folded: set[str], stems: tuple[str, ...]) -> bool:
    return any(_has(folded, s) for s in stems)


def _calendar_words(folded: set[str]) -> bool:
    return _said(folded, _stems(CALENDAR_TOOL, ""))


def _available(tools: FileTools, tool: str, *operations: str) -> bool:
    return all(tools.function_for(tool, op) for op in operations)


def detect(tools: FileTools, text: str, state: State | None = None) -> str | None:
    """The recipe a message starts, or None (the model handles it as before).

    Needs the functions the recipe calls to be offered, so a program that is
    off or not installed never starts a recipe that cannot finish.
    """
    if not text or len(text) > MAX_TEXT_CHARS:
        return None
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS:
        return None
    if _said(folded, _MAIL_WORDS):  # mail_flow, mail_digest and the model have these
        return None
    create = _said(folded, _stems(CALENDAR_TOOL, "create_event"))
    change = _said(folded, _stems(CALENDAR_TOOL, "update_event")) or _said(
        folded, _stems(CALENDAR_TOOL, "delete_event")
    )
    calendar = _calendar_words(folded)
    # Reminders first: "remind me tomorrow about the meeting" mentions the calendar too.
    if (
        _said(folded, _stems(REMINDERS_TOOL, ""))
        and not _said(folded, _stems(REMINDERS_TOOL, "list"))
        and not _said(folded, _stems(REMINDERS_TOOL, "cancel"))
        and _available(tools, REMINDERS_TOOL, "set")
    ):
        return "reminder"
    if change and (calendar or (state is not None and state.events and _said(folded, _ORDINAL))):
        if _available(tools, CALENDAR_TOOL, "list_events", "update_event", "delete_event"):
            return "event_change"
        return None
    if calendar and create and _available(tools, CALENDAR_TOOL, "create_event"):
        return "event_add"
    if calendar and not create and not change and _available(tools, CALENDAR_TOOL, "list_events"):
        asks_when = _said(folded, _WHEN) and not (
            _said(folded, _TODAY) or _said(folded, _TOMORROW) or _said(folded, _WEEK)
        )
        if not asks_when:
            return "agenda"
    return None


def wants(tools: FileTools, text: str, state: State | None = None) -> bool:
    return detect(tools, text, state) is not None


def period(text: str) -> str:
    """``today``, ``tomorrow``, ``this_week`` or ``next_week`` from the words of the message."""
    folded = _folded_words(text)
    if _said(folded, _WEEK):
        return "next_week" if _said(folded, _NEXT) else "this_week"
    if _said(folded, _TOMORROW):
        return "tomorrow"
    return "today"


# -- what the model is asked ---------------------------------------------------

EVENT_PROMPT = (
    "The user asked you to add an event to their calendar. Answer with one JSON "
    "object only:\n"
    "- title: a short name for the event, in the language of the user's message;\n"
    "- weekday: the day of the week of the event in English (Monday…Sunday), empty "
    "when the user named no day;\n"
    "- day_of_month: the number of that day in its month, 0 when not said;\n"
    "- date: the day as YYYY-MM-DD, counted from today when the user says 'tomorrow' "
    "or 'on Friday'; empty when the user named no day;\n"
    "- start_time: when it starts, HH:MM on a 24-hour clock; empty when not said;\n"
    "- end_time: when it ends, HH:MM; empty when not said;\n"
    "- location: where, empty when not said."
)

CHANGE_PROMPT = (
    "The user wants to move or cancel one event of their calendar. Pick the event "
    "they mean from the list only, and say what to do. Answer with one JSON object "
    "only:\n"
    '- id: the id of that event from the list, or "" when none of them fits;\n'
    '- action: "move" to change the time, "cancel" to delete the event;\n'
    "- shift_minutes: how many minutes later (positive) or earlier (negative) it "
    "moves when the user said so ('an hour later' is 60), otherwise 0;\n"
    "- weekday, day_of_month, date, start_time: the new day and time as in the "
    "list when the user named them, otherwise empty or 0."
)

REMINDER_PROMPT = (
    "The user asked you to remind them of something. Answer with one JSON object "
    "only:\n"
    "- text: what to remind them of, short, in the language of the user's message, "
    "without the words 'remind me';\n"
    "- in_minutes: how many minutes from now when the user said 'in 20 minutes' or "
    "'in two hours'; 0 when they named a clock time or a day;\n"
    "- weekday: the day of the week in English (Monday…Sunday), empty when none;\n"
    "- day_of_month: the number of the day in its month, 0 when not said;\n"
    "- date: the day as YYYY-MM-DD, counted from today ('tomorrow' is the next day), "
    "empty when the user named no day;\n"
    "- time: the clock time HH:MM on a 24-hour clock, empty when not said;\n"
    '- repeat: "daily", "weekdays" or "weekends" when the user said it rings again '
    'every day, on working days or at weekends, otherwise "".'
)

_FIELDS = {
    "weekday": {"type": "string", "enum": ["", *_WEEKDAYS]},
    "day_of_month": {"type": "integer"},
    "date": {"type": "string"},
}

EVENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        **_FIELDS,
        "start_time": {"type": "string"},
        "end_time": {"type": "string"},
        "location": {"type": "string"},
    },
    "required": [
        "title", "weekday", "day_of_month", "date", "start_time", "end_time", "location",
    ],
}  # fmt: skip

REMINDER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "in_minutes": {"type": "integer"},
        **_FIELDS,
        "time": {"type": "string"},
        "repeat": {"type": "string", "enum": ["", "daily", "weekdays", "weekends"]},
    },
    "required": ["text", "in_minutes", "weekday", "day_of_month", "date", "time", "repeat"],
}


def _change_schema(ids: list[str]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "id": {"type": "string", "enum": [*ids, ""]},
            "action": {"type": "string", "enum": ["move", "cancel"]},
            "shift_minutes": {"type": "integer"},
            **_FIELDS,
            "start_time": {"type": "string"},
        },
        "required": ["id", "action", "shift_minutes", "weekday", "day_of_month", "date",
                     "start_time"],
    }  # fmt: skip


# -- what Gloxi says, in the language of the message ---------------------------

_KEYS = (
    "today", "tomorrow", "this_week", "next_week", "no_events",
    "event_added", "event_failed", "need_event",
    "event_moved", "event_deleted", "event_unclear", "event_not_changed",
    "reminder_set", "reminder_failed", "need_reminder",
)  # fmt: skip

_TEXTS: dict[str, tuple[str, ...]] = {
    "uk": (
        "Сьогодні", "Завтра", "Цього тижня", "Наступного тижня", "подій немає.",
        "Додано в календар: {title}, {when}.", "Подію не додано.",
        "Скажи, що за подія, в який день і о котрій.",
        "Перенесено: {title}, тепер {when}.", "Скасовано в календарі: {title}.",
        "Не зрозумів, яку подію ти маєш на увазі.", "Подію не змінено.",
        "Нагадаю {when}: {text}", "Нагадування не створено.",
        "Скажи, про що нагадати і коли.",
    ),
    "en": (
        "Today", "Tomorrow", "This week", "Next week", "no events.",
        "Added to the calendar: {title}, {when}.", "The event was not added.",
        "Tell me what the event is, which day and at what time.",
        "Moved: {title}, now {when}.", "Deleted from the calendar: {title}.",
        "I could not tell which event you mean.", "The event was not changed.",
        "I will remind you on {when}: {text}", "The reminder was not set.",
        "Tell me what to remind you of and when.",
    ),
    "es": (
        "Hoy", "Mañana", "Esta semana", "La semana que viene", "no hay eventos.",
        "Añadido al calendario: {title}, {when}.", "No se añadió el evento.",
        "Dime qué evento es, qué día y a qué hora.",
        "Movido: {title}, ahora {when}.", "Eliminado del calendario: {title}.",
        "No supe qué evento quieres decir.", "No se cambió el evento.",
        "Te lo recordaré el {when}: {text}", "No se creó el recordatorio.",
        "Dime de qué recordarte y cuándo.",
    ),
    "pl": (
        "Dziś", "Jutro", "W tym tygodniu", "W przyszłym tygodniu", "brak wydarzeń.",
        "Dodano do kalendarza: {title}, {when}.", "Nie dodano wydarzenia.",
        "Powiedz, co to za wydarzenie, w który dzień i o której.",
        "Przeniesiono: {title}, teraz {when}.", "Usunięto z kalendarza: {title}.",
        "Nie wiem, które wydarzenie masz na myśli.", "Nie zmieniono wydarzenia.",
        "Przypomnę {when}: {text}", "Nie utworzono przypomnienia.",
        "Powiedz, o czym przypomnieć i kiedy.",
    ),
    "de": (
        "Heute", "Morgen", "Diese Woche", "Nächste Woche", "keine Termine.",
        "Zum Kalender hinzugefügt: {title}, {when}.", "Der Termin wurde nicht hinzugefügt.",
        "Sag mir, was für ein Termin es ist, an welchem Tag und um wie viel Uhr.",
        "Verschoben: {title}, jetzt {when}.", "Aus dem Kalender gelöscht: {title}.",
        "Ich weiß nicht, welchen Termin du meinst.", "Der Termin wurde nicht geändert.",
        "Ich erinnere dich am {when}: {text}", "Die Erinnerung wurde nicht angelegt.",
        "Sag mir, woran ich dich erinnern soll und wann.",
    ),
    "fr": (
        "Aujourd'hui", "Demain", "Cette semaine", "La semaine prochaine", "aucun événement.",
        "Ajouté au calendrier : {title}, {when}.", "L'événement n'a pas été ajouté.",
        "Dis-moi quel est l'événement, quel jour et à quelle heure.",
        "Déplacé : {title}, maintenant {when}.", "Supprimé du calendrier : {title}.",
        "Je n'ai pas compris quel événement tu veux dire.", "L'événement n'a pas été modifié.",
        "Je te le rappellerai le {when} : {text}", "Le rappel n'a pas été créé.",
        "Dis-moi de quoi te rappeler et quand.",
    ),
    "it": (
        "Oggi", "Domani", "Questa settimana", "La settimana prossima", "nessun evento.",
        "Aggiunto al calendario: {title}, {when}.", "L'evento non è stato aggiunto.",
        "Dimmi che evento è, quale giorno e a che ora.",
        "Spostato: {title}, ora {when}.", "Eliminato dal calendario: {title}.",
        "Non ho capito quale evento intendi.", "L'evento non è stato modificato.",
        "Te lo ricorderò il {when}: {text}", "Il promemoria non è stato creato.",
        "Dimmi cosa ricordarti e quando.",
    ),
    "ro": (
        "Astăzi", "Mâine", "Săptămâna aceasta", "Săptămâna viitoare", "niciun eveniment.",
        "Adăugat în calendar: {title}, {when}.", "Evenimentul nu a fost adăugat.",
        "Spune-mi ce eveniment este, în ce zi și la ce oră.",
        "Mutat: {title}, acum {when}.", "Șters din calendar: {title}.",
        "Nu am înțeles ce eveniment ai în vedere.", "Evenimentul nu a fost schimbat.",
        "Îți voi aminti pe {when}: {text}", "Mementoul nu a fost creat.",
        "Spune-mi ce să-ți amintesc și când.",
    ),
    "cs": (
        "Dnes", "Zítra", "Tento týden", "Příští týden", "žádné události.",
        "Přidáno do kalendáře: {title}, {when}.", "Událost nebyla přidána.",
        "Řekni, o jakou událost jde, který den a v kolik hodin.",
        "Přesunuto: {title}, nyní {when}.", "Smazáno z kalendáře: {title}.",
        "Nepoznal jsem, kterou událost myslíš.", "Událost nebyla změněna.",
        "Připomenu ti {when}: {text}", "Připomínka nebyla vytvořena.",
        "Řekni, co ti mám připomenout a kdy.",
    ),
    "lt": (
        "Šiandien", "Rytoj", "Šią savaitę", "Kitą savaitę", "įvykių nėra.",
        "Pridėta į kalendorių: {title}, {when}.", "Įvykis nepridėtas.",
        "Pasakyk, koks tai įvykis, kurią dieną ir kelintą valandą.",
        "Perkelta: {title}, dabar {when}.", "Ištrinta iš kalendoriaus: {title}.",
        "Nesupratau, kurį įvykį turi omenyje.", "Įvykis nepakeistas.",
        "Priminsiu {when}: {text}", "Priminimas nesukurtas.",
        "Pasakyk, ką priminti ir kada.",
    ),
    "ca": (
        "Avui", "Demà", "Aquesta setmana", "La setmana vinent", "no hi ha esdeveniments.",
        "Afegit al calendari: {title}, {when}.", "No s'ha afegit l'esdeveniment.",
        "Digues quin esdeveniment és, quin dia i a quina hora.",
        "Mogut: {title}, ara {when}.", "Esborrat del calendari: {title}.",
        "No he entès quin esdeveniment vols dir.", "No s'ha canviat l'esdeveniment.",
        "Te'l recordaré el {when}: {text}", "No s'ha creat el recordatori.",
        "Digues de què t'he de recordar i quan.",
    ),
    "gl": (
        "Hoxe", "Mañá", "Esta semana", "A semana que ven", "non hai eventos.",
        "Engadido ao calendario: {title}, {when}.", "Non se engadiu o evento.",
        "Dime que evento é, que día e a que hora.",
        "Movido: {title}, agora {when}.", "Eliminado do calendario: {title}.",
        "Non souben que evento queres dicir.", "Non se cambiou o evento.",
        "Lembrarei o {when}: {text}", "Non se creou o recordatorio.",
        "Dime de que te lembre e cando.",
    ),
    "eu": (
        "Gaur", "Bihar", "Aste honetan", "Hurrengo astean", "ez dago gertaerarik.",
        "Egutegian gehitu da: {title}, {when}.", "Gertaera ez da gehitu.",
        "Esan zer gertaera den, zer egunetan eta zer ordutan.",
        "Mugituta: {title}, orain {when}.", "Egutegitik ezabatu da: {title}.",
        "Ez dut ulertu zein gertaera esan nahi duzun.", "Gertaera ez da aldatu.",
        "Gogoraraziko dizut {when}: {text}", "Gogorarazpena ez da sortu.",
        "Esan zer gogorarazi eta noiz.",
    ),
    "pt": (
        "Hoje", "Amanhã", "Esta semana", "Na próxima semana", "não há eventos.",
        "Adicionado ao calendário: {title}, {when}.", "O evento não foi adicionado.",
        "Diga-me qual é o evento, em que dia e a que horas.",
        "Movido: {title}, agora {when}.", "Eliminado do calendário: {title}.",
        "Não percebi que evento quer dizer.", "O evento não foi alterado.",
        "Vou lembrá-lo em {when}: {text}", "O lembrete não foi criado.",
        "Diga-me do que lembrar e quando.",
    ),
}  # fmt: skip

SAY: dict[str, dict[str, str]] = {
    lang: dict(zip(_KEYS, row, strict=True)) for lang, row in _TEXTS.items()
}
SAY["ca@valencia"] = SAY["ca"]

WHY: dict[str, dict[str, str]] = {
    "agenda": {
        "uk": "Показати, що в календарі",
        "en": "Show what is in the calendar",
        "es": "Mostrar qué hay en el calendario",
    },
    "event_add": {
        "uk": "Додати подію, про яку ти попросив",
        "en": "Add the event you asked for",
        "es": "Añadir el evento que has pedido",
    },
    "event_change": {
        "uk": "Змінити подію, про яку ти попросив",
        "en": "Change the event you asked about",
        "es": "Cambiar el evento que has indicado",
    },
    "reminder": {
        "uk": "Створити нагадування, про яке ти попросив",
        "en": "Set the reminder you asked for",
        "es": "Crear el recordatorio que has pedido",
    },
}


def language(text: str, ui_lang: str | None = None) -> str:
    """The language of the message for the fixed sentences (as ``mail_flow.language``)."""
    words = re.findall(r"[a-z']+", text.lower())
    if sum(w in _ENGLISH for w in words) >= 2:
        return "en"  # short English requests were guessed as German ("in", "call")
    found = mail_flow.language(text)
    if found in SAY:
        return found
    return ui_lang if ui_lang in SAY else "en"


def _when(start: str) -> str:
    try:
        return mail_flow._when(start)
    except ValueError:
        return plain_line(start)[:20]


class Secretary:
    """Runs one recipe: calls go through ``tools``, the model only answers JSON."""

    def __init__(
        self,
        tools: FileTools,
        complete: Complete,
        *,
        today: date,
        user_turn: int,
        state: State | None = None,
        on_tool: Callable[[ToolOutcome], None] | None = None,
        ui_lang: str | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.tools = tools
        self.complete = complete
        self.today = today
        self.user_turn = user_turn
        self.state = state if state is not None else State()
        self.on_tool = on_tool
        self.ui_lang = ui_lang
        self.now = now or datetime.now
        self.recipe = ""
        self.lang = "en"

    def run(self, text: str) -> Iterator[str]:
        recipe = detect(self.tools, text, self.state)
        if recipe is None:
            return
        self.recipe = recipe
        self.lang = language(text, self.ui_lang)
        yield from getattr(self, f"_{recipe}")(text, SAY[self.lang])

    # -- 1. the agenda -----------------------------------------------------------

    def _agenda(self, text: str, say: dict[str, str]) -> Iterator[str]:
        which = period(text)
        outcome = self._call(CALENDAR_TOOL, "list_events", {"period": which})
        if outcome.status != "done" or not isinstance(outcome.result, dict):
            yield self._not_done(say, outcome, "event_failed")
            return
        events = [e for e in outcome.result.get("events") or [] if isinstance(e, dict)]
        self.state.events = [e for e in events if isinstance(e.get("id"), str)][:MAX_EVENTS]
        label = say[which]
        if not events:
            yield f"{label}: {say['no_events']}"
            return
        rows = []
        for event in events[:MAX_EVENTS]:
            title = plain_line(str(event.get("title") or ""))[:MAX_TITLE]
            start = str(event.get("start") or "")
            clock = "" if event.get("all_day") else start[11:16]
            day = start[5:10].replace("-", ".") if which in ("this_week", "next_week") else ""
            if day:
                day = f"{day[3:]}.{day[:2]}"  # 27.11
            rows.append(("• " + " ".join(p for p in (day, clock, title) if p)).strip())
        yield f"{label}:\n" + "\n".join(rows)

    # -- 2. add an event ---------------------------------------------------------

    def _event_add(self, text: str, say: dict[str, str]) -> Iterator[str]:
        answer = self._json(
            [
                {"role": "system", "content": f"{EVENT_PROMPT}\n\n{_today_line(self.today)}"},
                {"role": "user", "content": text},
            ],
            EVENT_SCHEMA,
        )
        facts = mail_flow._checked(answer or {}, fallback_title="") if answer else None
        if facts is None or not facts.start or not facts.title:
            yield say["need_event"]
            return
        arguments = {"title": facts.title, "start": facts.start, "end": facts.end}
        if facts.location:
            arguments["location"] = facts.location
        outcome = self._call(CALENDAR_TOOL, "create_event", arguments)
        if outcome.status == "done":
            yield say["event_added"].format(title=facts.title, when=_when(facts.start))
        else:
            yield self._not_done(say, outcome, "event_failed")

    # -- 3. move or cancel an event ----------------------------------------------

    def _event_change(self, text: str, say: dict[str, str]) -> Iterator[str]:
        events = list(self.state.events)
        if not events or not _said(_folded_words(text), _ORDINAL):
            listed = self._call(
                CALENDAR_TOOL,
                "list_events",
                {
                    "start": self.today.isoformat(),
                    "end": (self.today + timedelta(days=WINDOW_DAYS - 1)).isoformat(),
                },
            )
            if listed.status != "done" or not isinstance(listed.result, dict):
                yield self._not_done(say, listed, "event_not_changed")
                return
            events = [
                e
                for e in listed.result.get("events") or []
                if isinstance(e, dict) and isinstance(e.get("id"), str)
            ][:MAX_EVENTS]
            self.state.events = events
        by_id = {e["id"]: e for e in events}
        if not by_id:
            yield say["event_unclear"]
            return
        shown = "\n".join(
            f"{e['id']}: {plain_line(str(e.get('title') or ''))[:MAX_TITLE]}, "
            f"{e.get('start') or ''} – {e.get('end') or ''}"
            for e in events
        )
        answer = self._json(
            [
                {
                    "role": "system",
                    "content": f"{CHANGE_PROMPT}\n\n{_today_line(self.today)}\n\n"
                    f"The events (id: title, start – end):\n{shown}",
                },
                {"role": "user", "content": text},
            ],
            _change_schema(list(by_id)),
        )
        picked = by_id.get(answer.get("id")) if answer else None  # never an id the model made up
        if answer is None or picked is None:
            yield say["event_unclear"]
            return
        title = plain_line(str(picked.get("title") or ""))[:MAX_TITLE]
        calendar = picked.get("calendar")
        base = {"id": picked["id"], **({"calendar": calendar} if isinstance(calendar, str) else {})}
        if answer.get("action") == "cancel":
            outcome = self._call(CALENDAR_TOOL, "delete_event", base)
            if outcome.status == "done":
                self.state.events = [e for e in events if e is not picked]
                yield say["event_deleted"].format(title=title)
            else:
                yield self._not_done(say, outcome, "event_not_changed")
            return
        start = _new_start(answer, str(picked.get("start") or ""))
        if not start:
            yield say["event_not_changed"]
            return
        outcome = self._call(CALENDAR_TOOL, "update_event", {**base, "start": start})
        if outcome.status == "done":
            yield say["event_moved"].format(title=title, when=_when(start))
        else:
            yield self._not_done(say, outcome, "event_not_changed")

    # -- 4. a reminder -----------------------------------------------------------

    def _reminder(self, text: str, say: dict[str, str]) -> Iterator[str]:
        now = self.now()
        answer = self._json(
            [
                {
                    "role": "system",
                    "content": f"{REMINDER_PROMPT}\n\n{_today_line(self.today)} "
                    f"It is {now:%H:%M} now.",
                },
                {"role": "user", "content": text},
            ],
            REMINDER_SCHEMA,
        )
        what = plain_line(str(answer.get("text") or ""))[:MAX_REMINDER] if answer else ""
        when = _reminder_time(answer or {}, now)
        if not what or when is None:
            yield say["need_reminder"]
            return
        arguments: dict[str, Any] = {"text": what}
        arguments.update({"in_minutes": when} if isinstance(when, int) else {"at": when})
        repeat = answer.get("repeat") if answer else ""
        if repeat in ("daily", "weekdays", "weekends"):
            arguments["repeat"] = repeat
        outcome = self._call(REMINDERS_TOOL, "set", arguments)
        if outcome.status != "done":
            yield self._not_done(say, outcome, "reminder_failed")
            return
        result = outcome.result if isinstance(outcome.result, dict) else {}
        due = str(result.get("due") or "")
        shown = _when(due) if due else (_when(when) if isinstance(when, str) else "")
        yield say["reminder_set"].format(when=shown, text=what).replace("  ", " ")

    # -- plumbing -----------------------------------------------------------------

    def _call(self, tool: str, operation: str, arguments: dict[str, Any]) -> ToolOutcome:
        name = self.tools.function_for(tool, operation) or ""
        reason = WHY[self.recipe].get(self.lang) or WHY[self.recipe]["en"]
        raw = json.dumps({**arguments, "reason": reason}, ensure_ascii=False)
        outcome = self.tools.call(name, raw, user_turn=self.user_turn)
        if self.on_tool:
            self.on_tool(outcome)
        return outcome

    def _not_done(self, say: dict[str, str], outcome: ToolOutcome, key: str) -> str:
        """What was not done and, when Sandro said so, why ("no", no answer in time)."""
        why = MailFlow._why_not(mail_flow.SAY[self.lang], outcome)
        return f"{say[key]} {why}" if why else say[key]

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


def _today_line(today: date) -> str:
    return f"Today is {mail_flow._day(today)}."


def _new_start(answer: dict[str, Any], old_start: str) -> str:
    """The new start of a moved event: a shift from the old start, or the day and time named."""
    try:
        old = datetime.fromisoformat(old_start)
    except ValueError:
        return ""
    shift = answer.get("shift_minutes")
    if isinstance(shift, int) and not isinstance(shift, bool) and shift != 0:
        if abs(shift) > 60 * 24 * 31:
            return ""
        return (old + timedelta(minutes=shift)).strftime("%Y-%m-%dT%H:%M")
    raw_day = answer.get("date")
    day = raw_day if isinstance(raw_day, str) and len(raw_day) <= 10 else ""
    day = mail_flow._fixed_day(day, str(answer.get("weekday") or ""), answer.get("day_of_month"))
    clock = answer.get("start_time")
    clock = clock if isinstance(clock, str) and _TIME.match(clock) else old.strftime("%H:%M")
    if not _DAY.match(day):
        # Only a new time of the same day.
        if clock == old.strftime("%H:%M"):
            return ""
        day = old.date().isoformat()
    try:
        return datetime.fromisoformat(f"{day}T{clock}").strftime("%Y-%m-%dT%H:%M")
    except ValueError:
        return ""


def _reminder_time(answer: dict[str, Any], now: datetime) -> int | str | None:
    """Minutes from now, or the local ``YYYY-MM-DDTHH:MM`` to ring at; None when unclear."""
    minutes = answer.get("in_minutes")
    if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0:
        return minutes if minutes <= MAX_MINUTES else None
    clock = answer.get("time")
    if not isinstance(clock, str) or not _TIME.match(clock):
        return None
    raw_day = answer.get("date")
    day = raw_day if isinstance(raw_day, str) and len(raw_day) <= 10 else ""
    day = mail_flow._fixed_day(day, str(answer.get("weekday") or ""), answer.get("day_of_month"))
    try:
        if _DAY.match(day):
            due = datetime.fromisoformat(f"{day}T{clock}")
        else:
            # A clock time with no day is the next time it is on the clock.
            due = datetime.fromisoformat(f"{now.date().isoformat()}T{clock}")
            if due <= now.replace(tzinfo=None):
                due += timedelta(days=1)
    except ValueError:
        return None
    if due <= now.replace(tzinfo=None) or due - now.replace(tzinfo=None) > timedelta(days=366):
        return None
    return due.strftime("%Y-%m-%dT%H:%M")


__all__ = ["SAY", "Secretary", "State", "detect", "language", "period", "wants"]
