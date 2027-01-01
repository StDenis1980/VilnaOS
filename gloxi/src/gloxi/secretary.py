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
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from gloxi import (
    city_cases,
    file_read,
    lite_refusal,
    mail_flow,
    morning_digest,
    news_choice,
    recipes,
    saved_place,
    secretary_find,
    secretary_mute,
    secretary_quick,
    secretary_settings,
    secretary_toggles,
    weather_card,
    when_words,
)
from gloxi import sources as source_list
from gloxi.howto import asks_how_to
from gloxi.llm import Message, ModelError, ModelUnavailable
from gloxi.mail_flow import MailFlow
from gloxi.recipes import function_for
from gloxi.request_guard import negated, own_words, request_part
from gloxi.tools import (
    CALENDAR_TOOL,
    FILES_TOOL,
    MAIL_TOOL,
    NEWS_TOOL,
    REMINDERS_TOOL,
    SYSTEM_TOOL,
    WEATHER_TOOL,
    FileTools,
    ToolOutcome,
    _fold,
    _folded_words,
    _has,
    _latin,
    _same_word,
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
def _folded(stems: tuple[str, ...]) -> tuple[str, ...]:
    """Stems folded like the messages ("й" is "и" with a mark: "знайд" is "знаид")."""
    return tuple(_fold(stem) for stem in stems)


_TODAY = _folded((
    "сьогодн", "today", "hoy$", "dzis", "dzisiaj", "heute", "aujourd", "oggi", "azi$", "astazi",
    "dnes", "siandien", "avui", "hoxe", "gaur", "hoje",
))  # fmt: skip
_TOMORROW = _folded((
    "завтра", "tomorrow", "manana", "jutro", "morgen", "demain", "domani", "maine", "zitra",
    "rytoj", "dema$", "mana$", "bihar", "amanha",
))  # fmt: skip
_WEEK = _folded((
    "тижн", "тиждень", "week", "semana", "tydzien", "tygodni", "woche", "semaine", "settiman",
    "saptaman", "tyden", "tydn", "savait", "setman", "aste$", "astean", "asteko",
))  # fmt: skip
_NEXT = _folded((
    "наступн", "next", "proxim", "przyszl", "nastep", "nachst", "prochain", "prossim", "urmator",
    "viitoar", "pristi", "kit", "proper", "vinent", "seguinte", "hurrengo", "que$", "ven$",
))  # fmt: skip
# "When is the meeting with X" is a question about one event, not an agenda.
_WHEN = _folded((
    "коли$", "when$", "cuando", "kiedy", "wann", "quand$", "quando", "cand$", "kdy$", "kada$",
    "quan$", "cando$", "noiz",
))  # fmt: skip
_MAIL_WORDS = _folded(
    ("лист", "пошт", "mail", "email", "correo", "poczt", "courriel", "posta", "corre")
)
# The follow-up without a calendar word ("move the first one an hour later") counts only after
# an agenda has been shown, and only with an ordinal or a pronoun-like word.
_ORDINAL = _folded((
    "перш", "друг", "трет", "остан", "first", "second", "third", "last$", "primer", "segund",
    "tercer", "ultim", "pierwsz", "drug", "trzec", "ostatn", "erste", "zweite", "dritte",
    "letzte", "premier", "deuxieme", "dernier", "primo", "secondo", "ultimo", "prim", "pristi",
    "prvni", "druh", "posledn", "pirm", "antr", "paskutin", "primer", "segon", "ultim",
    "lehen", "bigarren", "azken", "primeir", "segund", "ultim", "it$", "that$", "this$",
    "ту$", "цю$", "ese$", "esa$", "ten$", "tę$", "ta$", "das$", "ce$", "cet$", "cela",
    "її$", "його$", "her$", "him$", "lo$", "la$", "ja$", "go$", "te$", "il$", "ji$", "ho$",
    "tuto", "tento", "aquest", "hori$", "hau$", "essa", "esse", "esta", "este", "quel", "quest",
    "acest", "sie$", "ihn$", "elle$", "cette", "diese", "dieses", "je$",
))  # fmt: skip


_ENGLISH = frozenset(
    {
        "remind", "add", "cancel", "move", "my", "the", "what", "whats", "what's", "calendar",
        "meeting", "event", "tomorrow", "today", "please", "call", "next", "week", "schedule",
        "delete",
    }
)  # fmt: skip


BACKUP_TOOL = "org.vilna.mcp.backup"
SETTINGS_TOOL = "org.vilna.mcp.settings"
APPS_TOOL = "org.vilna.mcp.apps"
LAUNCHER_TOOL = "org.vilna.mcp.launcher"
ATSPI_TOOL = "org.vilna.mcp.atspi"
VOLUME_STEP = 10
FOLLOW_UPS = frozenset({
    "theme", "settings_undo", "denied_again", "backup_size", "backup_copy",
    "dnd", "night", "text_scale", "rollback_last", "settings_state",
})  # fmt: skip
# "Go back to the last one", after the list of saved states.
_ROLL_BACK = tuple(_fold(w) for w in (*recipes._RETURN, "wroc$", "wracaj"))
TEXT_STEP = 0.25
TEXT_RANGE = (0.5, 3.0)  # as mcp/settings allows
QUICK = frozenset(
    {"volume", "apps_list", "apps_open", "windows_list", "windows_read", "windows_press"}
)
MAX_REPLY = 2000
MAX_EMAIL_CHARS = 4000
MAX_LISTED = 8
MAX_FOUND = 5  # apps offered for one purpose
MAX_LINE = 120
MAX_EXCERPT = 240
MAX_PLACE = 80
MAX_SOURCES = 3
MAX_HEADLINES = 5

# Folded stems. "Reply" in the 15 languages: only these make a mail request a reply
# ("write" would also match a new letter).
_REPLY = _folded((
    "відповід", "відпиш", "reply", "answer", "respond", "respuest", "contest", "odpowied",
    "odpisz", "antwort", "beantwort", "repon", "rispond", "rispost", "raspun", "odpoved",
    "odpovez", "atsak", "resposta", "erantzun", "erantzut",
))  # fmt: skip
# "File", "document", "folder" in the 15 languages.
_FILE = _folded((
    "файл", "документ", "тек$", "file", "document", "archivo", "fichero", "plik", "dokument",
    "datei", "fichier", "fisier", "soubor", "failas", "failus", "dokumentas", "fitxer", "ficheiro",
    "arquivo", "fitxategi", "carpeta",
))  # fmt: skip
_FIND = _folded((
    "знайд", "пошук", "шука", "find", "search", "look", "busca", "encuentr", "znajdz", "szuk",
    "wyszuk", "such", "cherch", "trouv", "recherch", "cerca", "trova", "caut", "gases", "najdi",
    "najit", "hled", "rask", "surask", "iesk", "troba", "atopa", "bilatu", "aurkitu", "procur",
    "encontr", "pesquis", "де$", "where", "donde", "gdzie", "wo$", "ou$", "dove", "unde", "kde$",
    "kur$", "onde", "non$", "nun$",
))  # fmt: skip


FRESH_TURNS = 4  # a list shown this many messages ago is still what "the first one" means


@dataclass
class State:
    """What the last answers showed, so that a follow-up ("move the first one", "reply to her")
    has something to pick from. Kept by the conversation, one per person; forgotten after a
    few messages."""

    events: list[dict[str, Any]] = field(default_factory=list)
    mails: list[dict[str, Any]] = field(default_factory=list)
    turn: int = 0
    events_at: int = 0
    mails_at: int = 0
    shown: dict[str, tuple[int, Any]] = field(default_factory=dict)  # apps, windows, ...

    def next_turn(self) -> None:
        self.turn += 1

    def recent_events(self) -> list[dict[str, Any]]:
        return self.events if self.turn - self.events_at <= FRESH_TURNS else []

    def recent_mails(self) -> list[dict[str, Any]]:
        return self.mails if self.turn - self.mails_at <= FRESH_TURNS else []

    def remember(self, key: str, value: Any) -> None:
        self.shown[key] = (self.turn, value)

    def recent(self, key: str) -> Any:
        """What was shown under ``key`` in the last few messages, or None."""
        turn, value = self.shown.get(key, (-99, None))
        return value if self.turn - turn <= FRESH_TURNS else None

    def newer(self, key: str, than: str) -> bool:
        """``key`` was shown lately, and not before ``than``."""
        if self.recent(key) is None:
            return False
        return self.recent(than) is None or self.shown[key][0] >= self.shown[than][0]

    def remember_events(self, events: list[dict[str, Any]]) -> None:
        self.events, self.events_at = events, self.turn

    def remember_mails(self, mails: list[dict[str, Any]]) -> None:
        self.mails, self.mails_at = mails, self.turn


def _said(folded: set[str], stems: tuple[str, ...]) -> bool:
    return any(_has(folded, s) for s in stems)


def _mail_words(folded: set[str]) -> bool:
    return _said(folded, _MAIL_WORDS) or _said(folded, _stems(MAIL_TOOL, ""))


def _calendar_words(folded: set[str]) -> bool:
    return _said(folded, _stems(CALENDAR_TOOL, ""))


def _available(tools: FileTools, tool: str, *operations: str) -> bool:
    return all(tools.function_for(tool, op) for op in operations)


def _backup_words(folded: set[str]) -> bool:
    """A backup word. The bare "back" ("put it back as it was") is not one; "back up" is."""
    stems = tuple(x for x in _stems(BACKUP_TOOL, "") if x != "back$")
    return _said(folded, stems) or {"back", "up"} <= folded


def _index(folded: set[str]) -> int | None:
    """0 for "the first", 1 for "the second", -1 for "the last"; None when none is said."""
    for index, stems in secretary_quick.INDEX:
        if _said(folded, stems):
            return index
    return None


def _quick(tools: FileTools, text: str, folded: set[str], state: State | None) -> str | None:
    """The small desktop recipes: volume, installed programs, open windows."""
    q = secretary_quick
    words = len(text.split())
    if words > 8:
        return None
    volume = _said(folded, q.VOLUME)
    lower, higher = _said(folded, q.QUIETER), _said(folded, q.LOUDER)
    if (
        _available(tools, SETTINGS_TOOL, "get", "set_volume")
        and not _said(folded, q.MUTE)
        and (
            (volume and (lower or higher or re.search(r"\b\d{1,3}\s*%", text)))
            or ((lower != higher) and state is not None and state.recent("volume") is not None)
            or (volume and words <= 5 and not (lower or higher))
        )
    ):
        return "volume"
    shown_apps = state.recent("apps") if state is not None else None
    if (
        state is not None
        and state.recent("elements")
        and _said(folded, q.PRESS_WORD)
        and _said(folded, q.BUTTON_WORD)
        and _available(tools, ATSPI_TOOL, "activate")
    ):
        return "windows_press"
    if (
        state is not None
        and state.recent("windows")
        and _said(folded, q.READ_WORD)
        and _available(tools, ATSPI_TOOL, "read_window")
    ):
        return "windows_read"
    listing = _said(folded, q.LISTING) and not _said(folded, q.OPEN_WORD)
    if (
        _said(folded, q.LISTING)
        and _said(folded, q.WINDOW_WORD)
        and _available(tools, ATSPI_TOOL, "list_windows")
    ):
        return "windows_list"
    if (
        shown_apps
        and _said(folded, q.OPEN_WORD)
        and (_index(folded) is not None or _app_named(folded, shown_apps) is not None)
        and _available(tools, LAUNCHER_TOOL, "launch")
    ):
        return "apps_open"
    if listing and _said(folded, q.APPS_WORD) and _available(tools, APPS_TOOL, "list_installed"):
        return "apps_list"
    return None


# A negation at the very start of the message ("don't ...", "не ...", "no actives ...").
_OPENING_NEGATION = re.compile(
    r"^\W*(?:don'?t|do not|never|не|ні|no|non|não|nicht|nie)\s+"
    r"(?!molest|incomod|perturb|disturb|dérang|stör)",
    re.IGNORECASE,
)


def _settings_follow(tools: FileTools, folded: set[str], state: State | None) -> str | None:
    """The theme, "put it back", "try again" after a no, and the size of the backup."""
    w = secretary_settings
    if len(folded) > 10:
        return None
    if state is not None and state.recent("denied") and _said(folded, w.RETRY):
        return "denied_again"  # a refused action is not tried again unasked
    if (
        state is not None
        and state.recent("settings_undo")
        and _said(folded, w.UNDO)
        and not _backup_words(folded)
        and _available(tools, SETTINGS_TOOL, "restore")
    ):
        return "settings_undo"
    dark, light = _said(folded, w.DARK), _said(folded, w.LIGHT)
    if (
        dark != light
        and _said(folded, w.THEME)
        and not _said(folded, w.NIGHT)
        and _available(tools, SETTINGS_TOOL, "set_color_scheme")
    ):
        return "theme"
    if (
        _said(folded, w.COPY)
        and _said(folded, w.MAKE)
        and _said(folded, w.FOLDER)
        and not _said(folded, w.ELSEWHERE)
        and _available(tools, BACKUP_TOOL, "run_now")
    ):
        return "backup_copy"
    recent_backup = state is not None and state.recent("backup") is not None
    if (
        (recent_backup or _backup_words(folded))
        and _said(folded, w.SIZE)
        and _available(tools, BACKUP_TOOL, "status")
    ):
        return "backup_size"
    return None


def _toggles(tools: FileTools, text: str, folded: set[str], state: State | None) -> str | None:
    """Do Not Disturb, night light, the text size, and "roll back to the last one"."""
    t = secretary_toggles
    if len(folded) > 10:
        return None
    if (
        state is not None
        and state.recent("snapshots")
        and _index(folded) == -1
        and _said(folded, _ROLL_BACK)
        and _available(tools, SYSTEM_TOOL, "rollback")
    ):
        return "rollback_last"
    switch = t.named_switch(text, folded)
    if switch is None and state is not None and t.switch_follow_up(folded):
        switch = state.recent("switch")
    if switch == "dnd" and _available(tools, SETTINGS_TOOL, "set_do_not_disturb"):
        return "dnd"
    if switch == "night" and _available(tools, SETTINGS_TOOL, "set_night_light"):
        return "night"
    sized = t.names_text_size(text, folded) or (
        state is not None and state.newer("text_size", "volume") and t.size_follow_up(folded)
    )
    if sized and _available(tools, SETTINGS_TOOL, "get", "set_text_scale"):
        return "text_scale"
    return None


def _state_asked(tools: FileTools, text: str, folded: set[str], state: State | None) -> str | None:
    """The setting a question is about: ``dnd``, ``night``, ``text_size`` or ``theme``."""
    w = secretary_settings
    if len(folded) > 10 or not _available(tools, SETTINGS_TOOL, "get"):
        return None
    if _said(folded, secretary_toggles.HOW):
        return None
    thing = secretary_toggles.named_thing(text, folded)
    if thing:
        return thing
    if _said(folded, w.THEME) and _said(folded, w.DARK + w.LIGHT) and not _said(folded, w.NIGHT):
        return "theme"
    return None


def _app_named(folded: set[str], apps: list[dict[str, Any]]) -> dict[str, Any] | None:
    for app in apps:
        name = _fold(str(app.get("name") or ""))
        if name and name in folded:
            return app
    return None


def _pick(items: list[Any], folded: set[str]) -> Any | None:
    """The item "the first one" / "the last one" means; the only one when there is one."""
    index = _index(folded)
    if index is None:
        return items[0] if len(items) == 1 else None
    try:
        return items[index]
    except IndexError:
        return None


# The recipes that change something: a question about how things are starts none of them.
_CHANGES = frozenset({
    "dnd", "night", "text_scale", "theme", "settings_undo", "backup_copy", "rollback_last",
})  # fmt: skip


# The recipes that act: a question about how to do something starts none of them (#1074).
_ACTS = _CHANGES | {
    "mute", "apps_open", "windows_press", "reminder", "event_add", "event_change",
    "mail_reply",
}  # fmt: skip


def detect(tools: FileTools, text: str, state: State | None = None) -> str | None:
    """The recipe a message starts, or None; a question only reads, it changes nothing."""
    # "meeting.docx" names a file, it is not about a meeting (#1111).
    recipe = _detect_asked(tools, file_read.without_names(text), state)
    if recipe is None or not asks_how_to(text):
        return recipe
    folded = _folded_words(text)
    if (
        recipe in _ACTS
        or (recipe == "backup" and _runs_backup(tools, folded))
        or (recipe == "volume" and _sets_volume(text, folded))
    ):
        return None  # the model explains it and offers to do it
    return recipe


def _runs_backup(tools: FileTools, folded: set[str]) -> bool:
    """Whether the backup recipe would start a copy rather than tell about the last one."""
    return (
        _said(folded, tuple(x for x in _stems(BACKUP_TOOL, "run_now") if x != "back$"))
        and not _said(folded, _stems(BACKUP_TOOL, "status"))
        and bool(tools.function_for(BACKUP_TOOL, "run_now"))
    )


def _sets_volume(text: str, folded: set[str]) -> bool:
    """Whether the volume recipe would change the volume rather than tell it."""
    q = secretary_quick
    return _said(folded, q.QUIETER) or _said(folded, q.LOUDER) or "%" in text


def _detect_asked(tools: FileTools, text: str, state: State | None) -> str | None:
    """``_detect``, where a question about a setting only reads it."""
    if not secretary_toggles.asks_state(text) or len(text) > MAX_TEXT_CHARS:
        return _detect(tools, text, state)
    if _state_asked(tools, text, _folded_words(text), state):
        return "settings_state"
    recipe = _detect(tools, text, state)
    if recipe == "volume":
        folded = _folded_words(text)
        q = secretary_quick
        if _said(folded, q.QUIETER) or _said(folded, q.LOUDER) or "%" in text:
            return None  # "is the volume at 50%?" must not set it
    return None if recipe in _CHANGES else recipe


def _app_wanted(tools: FileTools, text: str) -> str | None:
    """What a request for an app says it is for (``secretary_find.query``), or None."""
    # A search changes nothing, so a question is a request too ("which app can I use…?"):
    # only quoted or reported words and a "no" keep the recipe away.
    asked = own_words(text)
    if not asked or negated(asked):
        return None
    folded = _folded_words(asked)
    if not _available(tools, APPS_TOOL, "search") or _said(folded, secretary_find.ALREADY):
        return None
    # "Чим відкрити djvu?" asks for a program, although "open" is in it.
    wanted = secretary_find.with_what(asked)
    if wanted:
        return wanted
    if _said(folded, secretary_quick.OPEN_WORD):
        return None
    return secretary_find.query(asked)


# "What do I have today?", the first button of the empty window (gloxi.gui.cards.STARTERS)
# and its translations in po/: none of them names the calendar. Only these whole sentences.
_TODAY_STARTERS = frozenset(
    tuple(re.findall(r"\w+", _fold(phrase)))
    for phrase in (
        "Що в мене на сьогодні?", "Що в мене сьогодні?", "What do I have today?",
        "¿Qué tengo hoy?", "Co mam dzisiaj?", "Was steht heute an?",
        "Qu'est-ce que j'ai aujourd'hui ?", "Cosa ho oggi?", "Ce am azi?", "Co mám dnes?",
        "Ką šiandien turiu?", "Què tinc avui?", "Què tinc hui?", "Que teño hoxe?",
        "Zer daukat gaur?", "O que tenho hoje?",
    )
)  # fmt: skip


def _detect(tools: FileTools, text: str, state: State | None) -> str | None:
    """The recipe a message starts, or None (the model handles it as before).

    Needs the functions the recipe calls to be offered, so a program that is
    off or not installed never starts a recipe that cannot finish.
    """
    if not text or len(text) > MAX_TEXT_CHARS:
        return None
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS:
        return None
    if (
        state is not None
        and state.recent_mails()
        and not _mail_words(folded)
        and not _calendar_words(folded)
        and _said(folded, _REPLY)
        and _available(tools, MAIL_TOOL, "read_message", "save_draft")
    ):
        return "mail_reply"  # "reply to her that I agree", right after a search
    if secretary_mute.language(text) and _available(tools, SETTINGS_TOOL, "set_mute"):
        return "mute"
    if _app_wanted(tools, text) is not None:
        return "apps_find"  # before mail and weather: "an app for the weather" is an app
    if tuple(re.findall(r"\w+", _fold(text))) in _TODAY_STARTERS and _available(
        tools, CALENDAR_TOOL, "list_events"
    ):
        return "agenda"
    if _mail_words(folded):
        # The mail and calendar scenario is mail_flow's, "what is new" is mail_digest's.
        if _calendar_words(folded):
            return None
        if _said(folded, _REPLY) and _available(
            tools, MAIL_TOOL, "list_messages", "read_message", "save_draft"
        ):
            return "mail_reply"
        if _said(folded, _stems(MAIL_TOOL, "search_messages")) and _available(
            tools, MAIL_TOOL, "search_messages"
        ):
            return "mail_search"
        return None
    low = text.lower()
    weather = _said(folded, _stems(WEATHER_TOOL, ""))
    if (weather or _ORAS.search(low) or _WEATHER_OR_TIME.search(low)) and (
        _available(tools, WEATHER_TOOL, "weather_now")
        or _available(tools, WEATHER_TOOL, "weather_forecast")
    ):
        return "weather"
    if _said(folded, _stems(NEWS_TOOL, "")) and _available(
        tools, NEWS_TOOL, "news_sources", "news_headlines"
    ):
        return "news"
    asked = request_part(text)
    follow = _toggles(tools, text, folded, state)
    # A change needs a request: "don't turn on Do Not Disturb" is not one. The name
    # "Do Not Disturb" itself holds "not", so only a negation that opens the message counts.
    if follow in ("dnd", "night", "text_scale") and _OPENING_NEGATION.match(text.replace("’", "'")):
        follow = None
    if not follow:
        follow = _settings_follow(tools, folded, state)
        # A change needs a request: "don't switch to dark" is not one.
        if follow in ("theme", "backup_copy", "settings_undo") and (
            _settings_follow(tools, _folded_words(asked), state) != follow
        ):
            follow = None
    if follow:
        return follow
    if _backup_words(folded) and _available(tools, BACKUP_TOOL, "status"):
        return "backup"
    if (
        _said(folded, _FILE)
        and _said(folded, _FIND)
        and not _calendar_words(folded)
        and getattr(tools, "roots", None)
        and "search" in _offered_files(tools)
    ):
        return "files"
    quick = _quick(tools, asked, _folded_words(asked), state) if asked else None
    if quick:
        return quick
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
    recent = state.recent_events() if state is not None else []
    if change and (calendar or (recent and _said(folded, _ORDINAL))):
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
    if not (calendar or _mail_words(folded) or _backup_words(folded)) and _weather_follow(
        text, state
    ):
        return "weather"  # "and in Valencia?", right after the weather
    return None


# "а в Валенсії?", "and tomorrow?": the start of a follow-up, and what may stand in it.
_AND = re.compile(r"^\W*(?:а|і|та|and|what about|how about|y|e|i|a|und|et|și|si|dar|o|ir)\b")
_IN_PLACE = re.compile(r"\b(?:в|у|во|до|in|en|w|we|à|au|a|em|în|v|ve)\s+(\w{3,})")
_NOT_PLACES = _folded((
    "понеділ", "вівтор", "середу", "четвер", "п'ятниц", "субот", "неділ", "вихідн", "тижн",
    "ранку", "вечор", "ночі", "обід", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday", "weekend", "week", "morning", "evening",
))  # fmt: skip

# Polish and Czech weekdays and their case forms, folded (no accents), as whole words:
# "piatek", "sobote", "srode", "patek". Exact words, not stems, so that a town whose
# name merely starts like a weekday is still a place.
_NOT_PLACES_PL_CS = _folded((
    "poniedziałek$", "poniedziałku$", "poniedziałkiem$", "wtorek$", "wtorku$", "wtorkiem$",
    "sroda$", "srody$", "srode$", "srodzie$", "czwartek$", "czwartku$", "czwartkiem$",
    "piatek$", "piatku$", "piatkiem$", "sobota$", "soboty$", "sobote$", "sobocie$",
    "niedziela$", "niedzieli$", "niedziele$", "niedziela$",
    "pondeli$", "pondelim$", "utery$", "uterym$", "streda$", "stredy$", "stredu$", "strede$",
    "ctvrtek$", "ctvrtku$", "ctvrtkem$", "patek$", "patku$", "patkem$", "sobotu$", "sobote$",
    "nedele$", "nedeli$",
))  # fmt: skip


# Lithuanian "weather" in "koks oras": alone, "oras" is also the Romanian for a town.
_ORAS = re.compile(r"\bkoks\s+(?:\w+\s+)?oras\b")
# "What is the weather" where the word for weather is also the word for time, so it cannot
# be a stem: only the question about what the weather does, not "how long" or "what time".
_WEATHER_OR_TIME = re.compile(
    r"\b(?:qu[eé] tiempo (?:hace|har[aá]|va a hacer|hay|habr[aá])"
    r"|quin temps (?:fa|far[aà])"
    r"|que tempo (?:fai|faz|far[aá]|vai fazer|vai facer)"
    r"|che tempo (?:fa|far[aà])"
    r"|quel temps (?:fait|fera)(?:-t)?(?:[- ]il)?)\b"
    r"(?! (?:que|falta|falla)\b)"
)
# The words before the name of a town, and the weather itself where no preposition is used.
_BEFORE_PLACE = re.compile(r"\b(?:(?i:в|у|во|w|we|v|ve|in|en|orai|oras|eguraldia))\s+")
_WEATHER_WORDS = frozenset(("orai", "oras", "eguraldia", "pogoda", "počasí", "weather", "погода"))


# Polish words for a day relative to today, as whole words. After the conjunction
# "a" ("a jutro?", "a dzisiaj?") the preposition pattern reads them as a place.
_POLISH_DAY_WORDS = frozenset(
    _fold(w) for w in ("jutro", "dzisiaj", "dziś", "dzis", "wczoraj", "pojutrze", "przedwczoraj")
)
# Words that may stand beside such a day word in the model's place ("jutro rano").
_POLISH_DAY_BESIDE = frozenset(
    _fold(w) for w in ("rano", "wieczorem", "wieczór", "nocą", "w", "we", "na", "od", "do", "po")
)


def _polish_day_place(place: str) -> bool:
    """Whether ``place`` is only a Polish day word, which is never the town asked about."""
    words = [_fold(w) for w in re.findall(r"[^\W\d_]+", place)]
    if not words or not any(w in _POLISH_DAY_WORDS for w in words):
        return False
    return all(w in _POLISH_DAY_WORDS or w in _POLISH_DAY_BESIDE for w in words)


def _not_a_place(word: str) -> bool:
    folded = _folded_words(word)
    return (
        _said(folded, _NOT_PLACES)
        or _said(folded, _NOT_PLACES_PL_CS)
        or _fold(word) in _POLISH_DAY_WORDS
    )


def _place_named(text: str) -> bool:
    return any(not _not_a_place(word) for word in _IN_PLACE.findall(text.lower()))


# Weekday names in the ten interface languages, nominative and the forms a message uses.
_DAY_WORD_PLACE = frozenset(
    _fold(w).replace("’", "'").replace("ʼ", "'")
    for w in [
        "понеділок",
        "понеділка",
        "понеділку",
        "вівторок",
        "вівторка",
        "вівторку",
        "середа",
        "середи",
        "середу",
        "середі",
        "четвер",
        "четверга",
        "четвергу",
        "п'ятниця",
        "п'ятниці",
        "п'ятницю",
        "субота",
        "суботи",
        "суботу",
        "суботі",
        "неділя",
        "неділі",
        "неділю",
        "monday",
        "tuesday",
        "wednesday",
        "thursday",
        "friday",
        "saturday",
        "sunday",
        "lunes",
        "martes",
        "miércoles",
        "miercoles",
        "jueves",
        "viernes",
        "sábado",
        "sabado",
        "domingo",
        "poniedziałek",
        "poniedziałku",
        "poniedziałkiem",
        "wtorek",
        "wtorku",
        "wtorkiem",
        "środa",
        "środy",
        "środę",
        "środzie",
        "czwartek",
        "czwartku",
        "czwartkiem",
        "piątek",
        "piątku",
        "piątkiem",
        "sobota",
        "soboty",
        "sobotę",
        "sobocie",
        "niedziela",
        "niedzieli",
        "niedzielę",
        "niedzielą",
        "montag",
        "dienstag",
        "mittwoch",
        "donnerstag",
        "freitag",
        "samstag",
        "sonnabend",
        "sonntag",
        "lundi",
        "mardi",
        "mercredi",
        "jeudi",
        "vendredi",
        "samedi",
        "dimanche",
        "lunedì",
        "lunedi",
        "martedì",
        "martedi",
        "mercoledì",
        "mercoledi",
        "giovedì",
        "giovedi",
        "venerdì",
        "venerdi",
        "sabato",
        "domenica",
        "luni",
        "marți",
        "marti",
        "miercuri",
        "joi",
        "vineri",
        "sâmbătă",
        "sambata",
        "duminică",
        "duminica",
        "pondělí",
        "pondeli",
        "úterý",
        "utery",
        "středa",
        "streda",
        "středy",
        "stredy",
        "středu",
        "stredu",
        "středě",
        "strede",
        "čtvrtek",
        "ctvrtek",
        "čtvrtku",
        "ctvrtku",
        "pátek",
        "patek",
        "pátku",
        "patku",
        "sobotu",
        "sobotě",
        "sobote",
        "neděle",
        "nedele",
        "neděli",
        "nedeli",
        "pirmadienis",
        "pirmadienį",
        "antradienis",
        "antradienį",
        "trečiadienis",
        "trečiadienį",
        "ketvirtadienis",
        "ketvirtadienį",
        "penktadienis",
        "penktadienį",
        "šeštadienis",
        "šeštadienį",
        "sekmadienis",
        "sekmadienį",
        "dilluns",
        "dimarts",
        "dimecres",
        "dijous",
        "divendres",
        "dissabte",
        "diumenge",
    ]
)


def _day_word_place(place: str) -> bool:
    """Whether ``place`` is only a weekday name, which is never the town asked about."""
    return _apostrophes(_fold(place)).strip(" ?!.,;:") in _DAY_WORD_PLACE


def _day_word_said(place: str, text: str) -> bool:
    """Whether the weekday ``place`` is a word of the message ``text`` itself."""
    wanted = _apostrophes(_fold(place)).strip(" ?!.,;:")
    words = re.findall(r"[^\W\d_]+(?:['\u2019\u02bc][^\W\d_]+)*", _apostrophes(text))
    return any(_apostrophes(_fold(word)) == wanted for word in words)


def _only_day_words(text: str) -> bool:
    """Every "in X" of the message names a day, not a place: "a w sobote?"."""
    found = _IN_PLACE.findall(text.lower())
    return bool(found) and all(_not_a_place(word) for word in found)


def _weather_follow(text: str, state: State | None, today: date | None = None) -> bool:
    """A short "and in X?", "and tomorrow?" or "and on the 27th?" right after the weather."""
    if state is None or not state.recent("weather"):
        return False
    low = text.lower()
    words = len(low.split())
    # Whether a day is named does not hang on which day it is.
    when = (
        bool(_days_ahead(text))
        or _said(_folded_words(text), _TODAY)
        or weather_card.named_day(text, today or date.today()) is not None
        or weather_card.week_named(text)
    )
    if when and weather_card.only_a_day(text):  # "27 грудня?" needs no "and"
        return True
    if words > 6 or not _AND.search(low):
        return False
    # "a w sobote?": a weekday the day rules do not read is still a weather follow-up.
    return when or _place_named(text) or _only_day_words(text)


def _offered_files(tools: FileTools) -> tuple[str, ...]:
    offered = tools.offered() if hasattr(tools, "offered") else ()
    return tuple(offered)


def note_outcome(state: State, outcome: ToolOutcome) -> None:
    """What a call the model made leaves for the next message: "how much space did it take"
    after a backup, "put it back as it was" after a change of the settings."""
    if outcome.status != "done":
        return
    if outcome.label == "backup":
        state.remember("backup", True)
    elif outcome.label == "settings" and isinstance(outcome.result, dict):
        before = outcome.result.get("before")
        if isinstance(before, dict) and before:
            state.remember("settings_undo", dict(before))
        changed = outcome.result.get("changed")
        if isinstance(changed, dict):
            switches = (("show_banners", "dnd"), ("night_light", "night"),
                        ("night_light_enabled", "night"))  # fmt: skip
            for key, switch in switches:
                if key in changed:
                    state.remember("switch", switch)
            if "text_scale" in changed:
                state.remember("text_size", True)
    elif outcome.label == "system" and outcome.operation == "list_snapshots":
        listed = recipes.snapshots_from(outcome.result)
        if listed:
            state.remember("snapshots", listed)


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

REPLY_PROMPT = (
    "The user asked you to prepare an answer to an email. Answer with one JSON "
    "object only: reply: the answer written as the user to the sender, in the "
    "language of the email, short and friendly, saying what the user asked "
    "(yes unless they said otherwise); no subject line, no placeholders like [Name]."
)

SEARCH_PROMPT = (
    "The user wants to find an email. Answer with one JSON object only: from: part of "
    "the sender's name or address, empty when the user named nobody; query: one or two "
    "words the email is about, empty when the user said none. Use words of the user's "
    "message only."
)

FILES_PROMPT = (
    "The user wants to find a file. Answer with one JSON object only: query: one word or "
    "a short name that is in the file's name or text, taken from the user's message only."
)

WEATHER_PROMPT = (
    "The user asks about the weather. Answer with one JSON object only: place: the "
    "name of the place in its nominative form, empty when the user named none; days: 0 "
    "for the weather now, otherwise how many days of forecast (1 for tomorrow, 3, 7 "
    "for a week), at most 7."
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


REPLY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"reply": {"type": "string"}},
    "required": ["reply"],
}
SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"from": {"type": "string"}, "query": {"type": "string"}},
    "required": ["from", "query"],
}
FILES_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": ["query"],
}
WEATHER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"place": {"type": "string"}, "days": {"type": "integer"}},
    "required": ["place", "days"],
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


_KEYS_MORE = (
    "mail_found", "mail_none", "need_search", "files_found", "files_none", "need_files",
    "sky_clear", "sky_cloudy", "sky_fog", "sky_rain", "sky_snow", "sky_storm",
    "weather_now", "weather_day", "weather_none", "need_place", "news_head", "news_none",
    "backup_ok", "backup_started", "backup_start_failed", "news_unavailable",
)  # fmt: skip

_MORE: dict[str, tuple[str, ...]] = {
    "uk": (
        "Знайдено {n}:", "Таких листів не знайшов.", "Скажи, від кого лист або про що він.",
        "Знайдено {n}:", "У дозволених теках таких файлів не знайшов.",
        "Скажи назву файлу або слово з нього.",
        "ясно", "хмарно", "туман", "дощ", "сніг", "гроза",
        "{place}: зараз {t} °C (відчувається як {f} °C), {sky}, вітер {w} км/год, опади {p} мм.",
        "{date}: {lo}…{hi} °C, {sky}, вітер {w} км/год, опади {p} мм.",
        "Не можу дізнатися погоду: місце невідоме або служба прогнозу недоступна.",
        "Назви місце, для якого потрібна погода.", "Останні заголовки:",
        "Для твоєї мови ще немає джерел новин.",
        "Остання копія — {when}.", "Копію запущено.", "Копію не запущено.",
        "Не можу отримати новини зараз: немає дозволу на мережу або джерела не відповідають.",
    ),
    "en": (
        "Found {n}:", "I found no emails like that.",
        "Say who the email is from or what it is about.",
        "Found {n}:", "I found no such files in the allowed folders.",
        "Say the name of the file or a word from it.",
        "clear", "cloudy", "fog", "rain", "snow", "thunderstorm",
        "{place}: now {t} °C (feels like {f} °C), {sky}, wind {w} km/h, rain {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, wind {w} km/h, rain {p} mm.",
        (
            "I cannot get the weather now: the place is unknown or the forecast service cannot "
            "be reached."
        ),
        "Name the place you want the weather for.", "Latest headlines:",
        "There are no news sources for your language yet.",
        "The last backup was on {when}.", "A backup has started.", "The backup was not started.",
        "I cannot get the news now: there is no network permission or the sources do not answer.",
    ),
    "es": (
        "Encontrados {n}:", "No encontré correos así.",
        "Dime de quién es el correo o de qué trata.",
        "Encontrados {n}:", "No encontré esos archivos en las carpetas permitidas.",
        "Dime el nombre del archivo o una palabra suya.",
        "despejado", "nublado", "niebla", "lluvia", "nieve", "tormenta",
        "{place}: ahora {t} °C (sensación {f} °C), {sky}, viento {w} km/h, lluvia {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, viento {w} km/h, lluvia {p} mm.",
        (
            "Ahora no puedo obtener el tiempo: el lugar es desconocido o el servicio de "
            "previsión no responde."
        ),
        "Dime de qué lugar quieres el tiempo.", "Últimos titulares:",
        "Aún no hay fuentes de noticias para tu idioma.",
        "La última copia fue el {when}.", "Se ha iniciado una copia.", "No se inició la copia.",
        "Ahora no puedo obtener las noticias: falta el permiso de red o las fuentes no responden.",
    ),
    "pl": (
        "Znaleziono {n}:", "Nie znalazłem takich wiadomości.",
        "Powiedz, od kogo jest wiadomość lub czego dotyczy.",
        "Znaleziono {n}:", "Nie znalazłem takich plików w dozwolonych folderach.",
        "Podaj nazwę pliku lub słowo z niego.",
        "bezchmurnie", "pochmurno", "mgła", "deszcz", "śnieg", "burza",
        "{place}: teraz {t} °C (odczuwalna {f} °C), {sky}, wiatr {w} km/h, opady {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, wiatr {w} km/h, opady {p} mm.",
        (
            "Nie mogę teraz sprawdzić pogody: miejsce jest nieznane albo usługa prognozy nie "
            "odpowiada."
        ),
        "Podaj miejsce, dla którego chcesz pogodę.", "Najnowsze nagłówki:",
        "Nie ma jeszcze źródeł wiadomości dla twojego języka.",
        "Ostatnia kopia: {when}.", "Kopia została uruchomiona.", "Nie uruchomiono kopii.",
        "Nie mogę teraz pobrać wiadomości: brak zgody na sieć albo źródła nie odpowiadają.",
    ),
    "de": (
        "{n} gefunden:", "Ich habe keine solchen E-Mails gefunden.",
        "Sag mir, von wem die E-Mail ist oder worum es geht.",
        "{n} gefunden:", "Ich habe solche Dateien in den erlaubten Ordnern nicht gefunden.",
        "Sag mir den Dateinamen oder ein Wort daraus.",
        "klar", "bewölkt", "Nebel", "Regen", "Schnee", "Gewitter",
        "{place}: jetzt {t} °C (gefühlt {f} °C), {sky}, Wind {w} km/h, Niederschlag {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, Wind {w} km/h, Niederschlag {p} mm.",
        (
            "Ich kann das Wetter gerade nicht abrufen: Der Ort ist unbekannt oder der "
            "Vorhersagedienst ist nicht erreichbar."
        ),
        "Nenne den Ort, für den du das Wetter willst.", "Neueste Schlagzeilen:",
        "Für deine Sprache gibt es noch keine Nachrichtenquellen.",
        "Die letzte Sicherung war am {when}.", "Eine Sicherung wurde gestartet.",
        "Die Sicherung wurde nicht gestartet.",
        (
            "Ich kann die Nachrichten gerade nicht abrufen: Es fehlt die Netzwerkerlaubnis oder "
            "die Quellen antworten nicht."
        ),
    ),
    "fr": (
        "{n} trouvé(s) :", "Je n'ai trouvé aucun courriel de ce genre.",
        "Dis-moi de qui est le courriel ou de quoi il parle.",
        "{n} trouvé(s) :", "Je n'ai pas trouvé de tels fichiers dans les dossiers autorisés.",
        "Dis-moi le nom du fichier ou un mot qu'il contient.",
        "dégagé", "nuageux", "brouillard", "pluie", "neige", "orage",
        (
            "{place} : maintenant {t} °C (ressenti {f} °C), {sky}, vent {w} km/h, précipitations "
            "{p} mm."
        ),
        "{date} : {lo}…{hi} °C, {sky}, vent {w} km/h, précipitations {p} mm.",
        (
            "Je ne peux pas obtenir la météo maintenant : le lieu est inconnu ou le service de "
            "prévisions est injoignable."
        ),
        "Dis-moi pour quel lieu tu veux la météo.", "Derniers titres :",
        "Il n'y a pas encore de sources d'actualités pour ta langue.",
        "La dernière sauvegarde date du {when}.", "Une sauvegarde a démarré.",
        "La sauvegarde n'a pas démarré.",
        (
            "Je ne peux pas obtenir les actualités maintenant : pas d'autorisation réseau ou les "
            "sources ne répondent pas."
        ),
    ),
    "it": (
        "Trovati {n}:", "Non ho trovato email del genere.",
        "Dimmi da chi è l'email o di cosa parla.",
        "Trovati {n}:", "Non ho trovato questi file nelle cartelle consentite.",
        "Dimmi il nome del file o una parola al suo interno.",
        "sereno", "nuvoloso", "nebbia", "pioggia", "neve", "temporale",
        "{place}: ora {t} °C (percepita {f} °C), {sky}, vento {w} km/h, precipitazioni {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vento {w} km/h, precipitazioni {p} mm.",
        (
            "Non riesco a ottenere il meteo ora: il luogo è sconosciuto o il servizio di "
            "previsioni non risponde."
        ),
        "Dimmi per quale luogo vuoi il meteo.", "Ultimi titoli:",
        "Non ci sono ancora fonti di notizie per la tua lingua.",
        "L'ultimo backup è del {when}.", "Un backup è stato avviato.",
        "Il backup non è stato avviato.",
        (
            "Non riesco a ottenere le notizie ora: manca il permesso di rete o le fonti non "
            "rispondono."
        ),
    ),
    "ro": (
        "Găsite {n}:", "Nu am găsit astfel de e-mailuri.",
        "Spune-mi de la cine este e-mailul sau despre ce e.",
        "Găsite {n}:", "Nu am găsit astfel de fișiere în dosarele permise.",
        "Spune-mi numele fișierului sau un cuvânt din el.",
        "senin", "înnorat", "ceață", "ploaie", "ninsoare", "furtună",
        "{place}: acum {t} °C (se simte ca {f} °C), {sky}, vânt {w} km/h, precipitații {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vânt {w} km/h, precipitații {p} mm.",
        "Nu pot afla vremea acum: locul este necunoscut sau serviciul de prognoză nu răspunde.",
        "Spune-mi pentru ce loc vrei vremea.", "Ultimele titluri:",
        "Nu există încă surse de știri pentru limba ta.",
        "Ultima copie a fost pe {when}.", "O copie a pornit.", "Copia nu a pornit.",
        "Nu pot obține știrile acum: lipsește permisiunea de rețea sau sursele nu răspund.",
    ),
    "cs": (
        "Nalezeno {n}:", "Takové e-maily jsem nenašel.", "Řekni, od koho e-mail je nebo o čem je.",
        "Nalezeno {n}:", "V povolených složkách jsem takové soubory nenašel.",
        "Řekni název souboru nebo slovo z něj.",
        "jasno", "oblačno", "mlha", "déšť", "sníh", "bouřka",
        "{place}: nyní {t} °C (pocitově {f} °C), {sky}, vítr {w} km/h, srážky {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vítr {w} km/h, srážky {p} mm.",
        "Počasí teď nezjistím: místo je neznámé nebo služba předpovědi není dostupná.",
        "Řekni, pro které místo chceš počasí.", "Nejnovější titulky:",
        "Pro tvůj jazyk zatím nejsou zdroje zpráv.",
        "Poslední záloha byla {when}.", "Záloha byla spuštěna.", "Zálohu se nepodařilo spustit.",
        "Zprávy teď nezískám: chybí povolení k síti nebo zdroje neodpovídají.",
    ),
    "lt": (
        "Rasta {n}:", "Tokių laiškų nerasta.", "Pasakyk, nuo ko laiškas arba apie ką jis.",
        "Rasta {n}:", "Leidžiamuose aplankuose tokių failų nerasta.",
        "Pasakyk failo pavadinimą arba žodį iš jo.",
        "giedra", "debesuota", "rūkas", "lietus", "sniegas", "perkūnija",
        "{place}: dabar {t} °C (jaučiasi kaip {f} °C), {sky}, vėjas {w} km/h, krituliai {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vėjas {w} km/h, krituliai {p} mm.",
        "Dabar negaliu sužinoti oro: vieta nežinoma arba prognozių paslauga nepasiekiama.",
        "Pasakyk vietą, kurios orų nori.", "Naujausios antraštės:",
        "Tavo kalbai dar nėra naujienų šaltinių.",
        "Paskutinė kopija buvo {when}.", "Kopija paleista.", "Kopija nepaleista.",
        "Dabar negaliu gauti naujienų: nėra tinklo leidimo arba šaltiniai neatsako.",
    ),
    "ca": (
        "Trobats {n}:", "No he trobat correus així.", "Digues de qui és el correu o de què tracta.",
        "Trobats {n}:", "No he trobat aquests fitxers a les carpetes permeses.",
        "Digues el nom del fitxer o una paraula seva.",
        "serè", "ennuvolat", "boira", "pluja", "neu", "tempesta",
        "{place}: ara {t} °C (sensació {f} °C), {sky}, vent {w} km/h, precipitació {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vent {w} km/h, precipitació {p} mm.",
        "Ara no puc obtenir el temps: el lloc és desconegut o el servei de previsió no respon.",
        "Digues de quin lloc vols el temps.", "Últims titulars:",
        "Encara no hi ha fonts de notícies per a la teva llengua.",
        "L'última còpia va ser el {when}.", "S'ha iniciat una còpia.",
        "No s'ha iniciat la còpia.",
        "Ara no puc obtenir les notícies: falta el permís de xarxa o les fonts no responen.",
    ),
    "gl": (
        "Atopados {n}:", "Non atopei correos así.", "Dime de quen é o correo ou de que trata.",
        "Atopados {n}:", "Non atopei eses ficheiros nos cartafoles permitidos.",
        "Dime o nome do ficheiro ou unha palabra del.",
        "despexado", "nubrado", "néboa", "choiva", "neve", "treboada",
        "{place}: agora {t} °C (sensación {f} °C), {sky}, vento {w} km/h, choiva {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vento {w} km/h, choiva {p} mm.",
        (
            "Agora non podo obter o tempo: o lugar é descoñecido ou o servizo de previsión non "
            "responde."
        ),
        "Dime de que lugar queres o tempo.", "Últimos titulares:",
        "Aínda non hai fontes de novas para o teu idioma.",
        "A última copia foi o {when}.", "Iniciouse unha copia.", "Non se iniciou a copia.",
        "Agora non podo obter as novas: falta o permiso de rede ou as fontes non responden.",
    ),
    "eu": (
        "{n} aurkitu da:", "Ez dut halako mezurik aurkitu.",
        "Esan noren mezua den edo zertaz doan.",
        "{n} aurkitu da:", "Ez dut halako fitxategirik aurkitu baimendutako karpetetan.",
        "Esan fitxategiaren izena edo bertako hitz bat.",
        "garbi", "hodeitsu", "lainoa", "euria", "elurra", "ekaitza",
        "{place}: orain {t} °C (sentsazioa {f} °C), {sky}, haizea {w} km/h, euria {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, haizea {w} km/h, euria {p} mm.",
        (
            "Orain ezin dut eguraldia lortu: lekua ezezaguna da edo iragarpen-zerbitzua ez dago "
            "eskuragarri."
        ),
        "Esan zein lekutako eguraldia nahi duzun.", "Azken titularrak:",
        "Oraindik ez dago albiste-iturririk zure hizkuntzarako.",
        "Azken babeskopia {when} egunekoa da.", "Babeskopia abiarazi da.",
        "Babeskopia ez da abiarazi.",
        (
            "Orain ezin ditut albisteak lortu: sareko baimenik ez dago edo iturriek ez dute "
            "erantzuten."
        ),
    ),
    "pt": (
        "Encontrados {n}:", "Não encontrei e-mails assim.",
        "Diga-me de quem é o e-mail ou de que trata.",
        "Encontrados {n}:", "Não encontrei esses ficheiros nas pastas permitidas.",
        "Diga-me o nome do ficheiro ou uma palavra dele.",
        "limpo", "nublado", "nevoeiro", "chuva", "neve", "trovoada",
        "{place}: agora {t} °C (sensação {f} °C), {sky}, vento {w} km/h, chuva {p} mm.",
        "{date}: {lo}…{hi} °C, {sky}, vento {w} km/h, chuva {p} mm.",
        (
            "Agora não consigo obter o tempo: o local é desconhecido ou o serviço de previsão "
            "não responde."
        ),
        "Diga-me de que local quer o tempo.", "Últimos títulos:",
        "Ainda não há fontes de notícias para o seu idioma.",
        "A última cópia foi em {when}.", "Foi iniciada uma cópia.", "A cópia não foi iniciada.",
        (
            "Agora não consigo obter as notícias: falta a permissão de rede ou as fontes não "
            "respondem."
        ),
    ),
}  # fmt: skip

SAY: dict[str, dict[str, str]] = {
    lang: {
        **dict(zip(_KEYS, row, strict=True)),
        **dict(zip(_KEYS_MORE, _MORE[lang], strict=True)),
    }
    for lang, row in _TEXTS.items()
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
    "mail_reply": {
        "uk": "Підготувати відповідь на лист, про який ти попросив",
        "en": "Prepare the answer to the email you asked about",
        "es": "Preparar la respuesta al correo que has indicado",
    },
    "mail_search": {
        "uk": "Знайти лист, про який ти питаєш",
        "en": "Find the email you asked about",
        "es": "Buscar el correo que has indicado",
    },
    "files": {
        "uk": "Знайти файл, про який ти питаєш",
        "en": "Find the file you asked about",
        "es": "Buscar el archivo que has indicado",
    },
    "weather": {
        "uk": "Дізнатися погоду, про яку ти питаєш",
        "en": "Get the weather you asked about",
        "es": "Obtener el tiempo que has pedido",
    },
    "news": {
        "uk": "Показати заголовки новин",
        "en": "Show the news headlines",
        "es": "Mostrar los titulares de noticias",
    },
    "backup": {
        "uk": "Показати стан копій або зробити копію, як ти просиш",
        "en": "Show the backups or make one, as you asked",
        "es": "Mostrar las copias o hacer una, como has pedido",
    },
}


_ONLY_SPANISH = frozenset({"una", "unas", "aplicación", "aplicaciones", "necesito", "recomiéndame"})


def language(text: str, ui_lang: str | None = None, previous: str | None = None) -> str:
    """The language of the message for the fixed sentences (as ``mail_flow.language``).

    A short follow-up ("quieter", "más bajo") has no common words to go by: it is answered in
    the language of the last recipe answer, when there was one a moment ago."""
    from gloxi.bench import guess_language

    words = re.findall(r"[a-z']+", text.lower())
    if sum(w in _ENGLISH for w in words) >= 2:
        return "en"  # short English requests were guessed as German ("in", "call")
    if previous in SAY and not (guess_language(text) or mail_flow._by_request_words(text)):
        return previous
    found = mail_flow.language(text)
    # "Busca una aplicación…" is guessed as Portuguese, which says "uma", never "una".
    if found == "pt" and _ONLY_SPANISH.intersection(re.findall(r"\w+", text.lower())):
        found = "gl" if ui_lang == "gl" else "es"
    if found in SAY:
        return found
    return ui_lang if ui_lang in SAY else "en"


def _when(start: str) -> str:
    try:
        return mail_flow._when(start)
    except ValueError:
        return plain_line(start)[:20]


WHY["volume"] = {
    "uk": "Змінити гучність, як ти просиш",
    "en": "Change the volume as you asked",
    "es": "Cambiar el volumen como has pedido",
}
WHY["theme"] = {
    "uk": "Змінити тему, як ти просиш",
    "en": "Change the theme as you asked",
    "es": "Cambiar el tema como has pedido",
}
WHY["settings_undo"] = {
    "uk": "Повернути налаштування, як було",
    "en": "Put the settings back as they were",
    "es": "Devolver los ajustes a como estaban",
}
WHY["backup_size"] = {
    "uk": "Дізнатися, скільки місця займає копія",
    "en": "Find out how much space the backup takes",
    "es": "Saber cuánto espacio ocupa la copia",
}
WHY["denied_again"] = WHY["backup_size"]
WHY["backup_copy"] = {
    "uk": "Зробити копію, як ти просиш",
    "en": "Make the backup you asked for",
    "es": "Hacer la copia que has pedido",
}
WHY["settings_state"] = {
    "uk": "Подивитися, як зараз стоїть налаштування",
    "en": "Look at how the setting is now",
    "es": "Ver cómo está ahora el ajuste",
}
WHY["mute"] = {
    "uk": "Вимкнути звук, як ти просиш",
    "en": "Mute the sound as you asked",
    "es": "Silenciar el sonido como has pedido",
}
WHY["dnd"] = {
    "uk": "Увімкнути чи вимкнути «Не турбувати», як ти просиш",
    "en": "Turn Do Not Disturb on or off as you asked",
    "es": "Activar o desactivar No molestar como has pedido",
}
WHY["night"] = {
    "uk": "Увімкнути чи вимкнути нічне світло, як ти просиш",
    "en": "Turn night light on or off as you asked",
    "es": "Activar o desactivar la luz nocturna como has pedido",
}
WHY["text_scale"] = {
    "uk": "Змінити розмір тексту, як ти просиш",
    "en": "Change the text size as you asked",
    "es": "Cambiar el tamaño del texto como has pedido",
}
WHY["rollback_last"] = {
    "uk": "Повернути систему до останнього збереженого стану, як ти просиш",
    "en": "Return the system to the latest saved state as you asked",
    "es": "Devolver el sistema al último estado guardado como has pedido",
}
WHY["apps_list"] = {
    "uk": "Показати встановлені програми",
    "en": "Show the installed programs",
    "es": "Mostrar los programas instalados",
}
WHY["apps_find"] = secretary_find.WHY
WHY["apps_open"] = {
    "uk": "Відкрити програму, про яку ти просиш",
    "en": "Open the program you asked for",
    "es": "Abrir el programa que has pedido",
}
WHY["windows_list"] = {
    "uk": "Показати відкриті вікна",
    "en": "Show the open windows",
    "es": "Mostrar las ventanas abiertas",
}
WHY["windows_read"] = {
    "uk": "Прочитати вікно, про яке ти просиш",
    "en": "Read the window you asked about",
    "es": "Leer la ventana que has indicado",
}
WHY["windows_press"] = {
    "uk": "Натиснути кнопку, про яку ти просиш",
    "en": "Press the button you asked for",
    "es": "Pulsar el botón que has pedido",
}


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
        show_card: Callable[[dict[str, Any]], None] | None = None,
        facts: Sequence[str] = (),
    ) -> None:
        self.show_card = show_card
        self.facts = facts  # what the person asked to remember (news_choice)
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
        hinted = secretary_quick.hinted_language(text) if recipe in QUICK | FOLLOW_UPS else None
        if recipe == "mute":
            hinted = secretary_mute.language(text)  # the whole phrase names its language
        self.lang = hinted or language(text, self.ui_lang, self.state.recent("lang"))
        self.state.remember("lang", self.lang)
        say = {
            **SAY[self.lang],
            **secretary_quick.SAY[self.lang],
            **secretary_settings.SAY[self.lang],
            **secretary_toggles.SAY[self.lang],
            **secretary_find.SAY[self.lang],
            **secretary_mute.SAY[self.lang],
        }
        yield from getattr(self, f"_{recipe}")(text, say)

    # -- 1. the agenda -----------------------------------------------------------

    def _agenda(self, text: str, say: dict[str, str]) -> Iterator[str]:
        which = period(text)
        outcome = self._call(CALENDAR_TOOL, "list_events", {"period": which})
        if outcome.status != "done" or not isinstance(outcome.result, dict):
            yield self._not_done(say, outcome, "event_failed")
            return
        events = [e for e in outcome.result.get("events") or [] if isinstance(e, dict)]
        self.state.remember_events([e for e in events if isinstance(e.get("id"), str)][:MAX_EVENTS])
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
        # When the event is, read by rules; the model says what it is.
        now = datetime.combine(self.today, self.now().time())
        ruled = when_words.read(text, now, self.lang)
        if ruled and ruled.ask:
            yield when_words.question(ruled, self.lang)
            return
        if ruled and ruled.rrule:
            yield when_words.no_repeat(self.lang)
            return
        facts = None
        mails = self.state.recent_mails()
        if (
            mails
            and not re.search(r"\d", text)
            and self.tools.function_for(MAIL_TOOL, "read_message")
        ):
            # "Add that meeting to the calendar" after an email was found: the day and the
            # time are in the email.
            facts = self._facts_from_mail(text, mails[0])
        else:
            answer = self._json(
                [
                    {"role": "system", "content": f"{EVENT_PROMPT}\n\n{_today_line(self.today)}"},
                    {"role": "user", "content": text},
                ],
                EVENT_SCHEMA,
            )
            if answer and ruled:
                answer = _ruled_event(answer, ruled, now)
            facts = mail_flow._checked(answer, fallback_title="") if answer else None
        if facts is None or not facts.start or not facts.title:
            yield say["need_event"]
            return
        arguments = {"title": facts.title, "start": facts.start, "end": facts.end}
        if facts.location:
            arguments["location"] = facts.location
        outcome = self._call(CALENDAR_TOOL, "create_event", arguments)
        if outcome.status == "done":
            result = outcome.result if isinstance(outcome.result, dict) else {}
            if isinstance(result.get("id"), str):
                made = {**arguments, "id": result["id"]}
                if isinstance(result.get("calendar"), str):
                    made["calendar"] = result["calendar"]
                self.state.remember_events([made])
            when = self._shown(facts.start)
            yield say["event_added"].format(title=facts.title, when=when)
        else:
            yield self._not_done(say, outcome, "event_failed")

    def _facts_from_mail(self, text: str, mail: dict[str, Any]) -> mail_flow.Facts | None:
        flow = self._mail_flow()
        arguments: dict[str, Any] = {"uid": mail["uid"]}
        if isinstance(mail.get("account"), str):
            arguments["account"] = mail["account"]
        read = flow._call(MAIL_TOOL, "read_message", arguments, flow.why["read"])
        if read.status != "done" or not isinstance(read.result, dict):
            return None
        return flow._facts(text, read)

    def _mail_flow(self) -> MailFlow:
        flow = MailFlow(
            self.tools,
            self.complete,
            today=self.today,
            user_turn=self.user_turn,
            on_tool=self.on_tool,
        )
        flow.why = mail_flow.WHY[self.lang]
        return flow

    def _shown(self, start: str) -> str:
        """ "18.12.2026 (Friday), 10:00": the person checks the day by its name."""
        shown = _when(start)
        day, comma, clock = shown.partition(",")
        try:
            name = when_words.weekday_name(date.fromisoformat(start[:10]), self.lang)
        except ValueError:
            return shown
        return f"{day} ({name}){comma}{clock}"

    # -- 3. move or cancel an event ----------------------------------------------

    def _event_change(self, text: str, say: dict[str, str]) -> Iterator[str]:
        events = list(self.state.recent_events())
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
            self.state.remember_events(events)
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
                self.state.remember_events([e for e in events if e is not picked])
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
        ruled = when_words.read(text, datetime.combine(self.today, now.time()), self.lang)
        if ruled and ruled.ask:
            yield when_words.question(ruled, self.lang)
            return
        if ruled and ruled.rrule and not (ruled.repeat or ruled.every):
            yield when_words.no_repeat(self.lang, ruled.need)
            return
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
        repeat = answer.get("repeat") if answer else ""
        if answer and ruled:
            answer = _ruled_reminder(answer, ruled, now)
            repeat = ruled.repeat or ruled.every or repeat
        when = _reminder_time(answer or {}, now)
        if not what or when is None:
            yield say["need_reminder"]
            return
        arguments: dict[str, Any] = {"text": what}
        arguments.update({"in_minutes": when} if isinstance(when, int) else {"at": when})
        # Weekly and longer repeats come only from the rules: they need the right first day.
        if repeat in ("daily", "weekdays", "weekends") or (ruled and repeat == ruled.every != ""):
            arguments["repeat"] = repeat
        outcome = self._call(REMINDERS_TOOL, "set", arguments)
        if outcome.status != "done":
            yield self._not_done(say, outcome, "reminder_failed")
            return
        result = outcome.result if isinstance(outcome.result, dict) else {}
        due = str(result.get("due") or "")
        shown = self._shown(due) if due else (self._shown(when) if isinstance(when, str) else "")
        told = say["reminder_set"].format(when=shown, text=what).replace("  ", " ")
        if "repeat" in arguments:
            told += "\n" + when_words.repeats(arguments["repeat"], self.lang)
        yield told

    # -- 5. an answer to an email (a draft, nothing is sent) -----------------------

    def _mail_reply(self, text: str, say: dict[str, str]) -> Iterator[str]:
        mail = mail_flow.SAY[self.lang]
        flow = self._mail_flow()
        mails = self.state.recent_mails()
        if mails and not _mail_words(_folded_words(text)):
            # "Reply to her that I agree", right after the email was found.
            arguments: dict[str, Any] = {"uid": mails[0]["uid"]}
            if isinstance(mails[0].get("account"), str):
                arguments["account"] = mails[0]["account"]
            read = flow._call(MAIL_TOOL, "read_message", arguments, flow.why["read"])
            if read.status != "done" or not isinstance(read.result, dict):
                read = None
        else:
            read = flow._find(text)
        if read is None:
            why = flow._why_not(mail, flow.stopped)
            yield f"{mail['not_read']} {why}" if why else mail["no_mail"]
            return
        letter = read.for_model[: MAX_EMAIL_CHARS + 1000]
        answer = self._json(
            [
                {"role": "system", "content": REPLY_PROMPT},
                {"role": "user", "content": f"The user asked: {text}\n\nThe email:\n{letter}"},
            ],
            REPLY_SCHEMA,
        )
        reply = str(answer.get("reply") or "").strip()[:MAX_REPLY] if answer else ""
        draft = flow._draft(read.result, reply) if reply else None
        if draft is not None and draft.status == "done":
            to = mail_flow._draft_to(draft) or mail_flow._reply_address(read.result)
            yield mail["draft"].format(to=to) + "\n\n" + reply
        else:
            yield mail_flow._joined(mail["draft_failed"], flow._why_not(mail, draft))

    # -- 6. find an email ----------------------------------------------------------

    def _mail_search(self, text: str, say: dict[str, str]) -> Iterator[str]:
        answer = self._json(
            [{"role": "system", "content": SEARCH_PROMPT}, {"role": "user", "content": text}],
            SEARCH_SCHEMA,
        )
        arguments: dict[str, Any] = {"limit": MAX_LISTED}
        for key in ("from", "query"):
            value = plain_line(str(answer.get(key) or ""))[:80].replace('"', "") if answer else ""
            if value:
                arguments[key] = value
        if len(arguments) == 1:
            yield say["need_search"]
            return
        outcome = self._call(MAIL_TOOL, "search_messages", arguments)
        if outcome.status != "done" or not isinstance(outcome.result, dict):
            yield self._not_done(say, outcome, "mail_none")
            return
        found = [m for m in outcome.result.get("messages") or [] if isinstance(m, dict)]
        if not found:
            yield say["mail_none"]
            return
        account = outcome.result.get("account")
        self.state.remember_mails(
            [
                {"uid": m["uid"], **({"account": account} if isinstance(account, str) else {})}
                for m in found
                if isinstance(m.get("uid"), int) and m["uid"] > 0
            ][:MAX_LISTED]
        )
        rows = [
            f"• {plain_line(str(m.get('from') or ''))[:50]}: "
            f"{plain_line(str(m.get('subject') or '')) or '—'}"[:MAX_LINE]
            for m in found[:MAX_LISTED]
        ]
        shown = say["mail_found"].format(n=len(found[:MAX_LISTED])) + "\n" + "\n".join(rows)
        if len(found) == 1 and self.state.mails:
            # One email is the one meant: read it, so that "reply to her" has it to answer.
            # Its words are shown as they are, as one line; the model does not see them here.
            arguments = {"uid": self.state.mails[0]["uid"]}
            if isinstance(self.state.mails[0].get("account"), str):
                arguments["account"] = self.state.mails[0]["account"]
            read = self._call(MAIL_TOOL, "read_message", arguments)
            body = read.result.get("text") if isinstance(read.result, dict) else None
            if read.status == "done" and isinstance(body, str) and body.strip():
                shown += "\n> " + plain_line(body)[:MAX_EXCERPT]
        yield shown

    # -- 7. find a file --------------------------------------------------------------

    def _files(self, text: str, say: dict[str, str]) -> Iterator[str]:
        answer = self._json(
            [{"role": "system", "content": FILES_PROMPT}, {"role": "user", "content": text}],
            FILES_SCHEMA,
        )
        query = plain_line(str(answer.get("query") or ""))[:60] if answer else ""
        if not query:
            yield say["need_files"]
            return
        found: list[str] = []
        failed: ToolOutcome | None = None
        for root in list(getattr(self.tools, "roots", ()))[:3]:
            outcome = self._call(FILES_TOOL, "search", {"path": str(root), "query": query})
            if outcome.status != "done":
                failed = failed or outcome
                continue
            matches = outcome.result.get("matches") if isinstance(outcome.result, dict) else None
            for match in matches if isinstance(matches, list) else []:
                path = match.get("path") if isinstance(match, dict) else None
                if isinstance(path, str) and path not in found:
                    found.append(path)
        if not found and failed is not None:
            yield self._not_done(say, failed, "files_none")
            return
        if not found:
            yield say["files_none"]
            return
        shown = found[:MAX_LISTED]
        rows = [f"• {plain_line(path)[:MAX_LINE]}" for path in shown]
        yield say["files_found"].format(n=len(shown)) + "\n" + "\n".join(rows)

    # -- 8. the weather ---------------------------------------------------------------

    def _ask_weather(self, where: dict[str, Any], days: int) -> ToolOutcome:
        if self.show_card:  # one request: the conditions now and the days for the card
            return self._call(
                WEATHER_TOOL, "weather_forecast", {**where, "days": weather_card.DAYS}
            )
        if days == 0:
            return self._call(WEATHER_TOOL, "weather_now", where)
        return self._call(WEATHER_TOOL, "weather_forecast", {**where, "days": days})

    def _weather(self, text: str, say: dict[str, str]) -> Iterator[str]:
        follow = _weather_follow(text, self.state, self.today)
        previous = self.state.recent("weather") if follow else None
        named = weather_card.named_day(text, self.today)
        if named and not 0 <= (named - self.today).days < weather_card.DAYS:
            # Another day's weather must not pass for it, and the model must not make one up.
            if previous:
                self.state.remember("weather", previous)
            until = self.today + timedelta(days=weather_card.DAYS - 1)
            yield WEATHER_FAR[self.lang].format(first=self.today, last=until)
            return
        today_said = named == self.today or _said(_folded_words(text), _TODAY)
        here = bool(_HERE.search(text.lower()))
        other = ""  # a second name for the same town
        if here and not _place_named(_HERE.sub(" ", text)):
            place, days = "", 0
            if previous:
                days = previous["days"]
            else:
                answer = self._json(
                    [
                        {"role": "system", "content": WEATHER_PROMPT},
                        {"role": "user", "content": text},
                    ],
                    WEATHER_SCHEMA,
                )
                days = answer.get("days") if answer else 0
                days = days if isinstance(days, int) and not isinstance(days, bool) else 0
                days = max(0, min(days, 7))
        elif previous and not _place_named(text):
            place, days = previous["place"], 0  # "and tomorrow?": the model has nothing to add
            other = previous.get("other", "")
        else:
            answer = self._json(
                [{"role": "system", "content": WEATHER_PROMPT}, {"role": "user", "content": text}],
                WEATHER_SCHEMA,
            )
            place = plain_line(str(answer.get("place") or ""))[:MAX_PLACE] if answer else ""
            if answer is None and not (_place_named(text) and _named_after(text)):
                yield say["need_place"]
                return
            days = answer.get("days") if answer else 0
            days = days if isinstance(days, int) and not isinstance(days, bool) else 0
            days = max(0, min(days, 7))
            # No place named: the weather where the person is, which Sandro asks about.
            modelled = _nominative(_as_written(place, text), lang=self.lang)
            wrote = getattr(self.tools, "wrote", None)
            if modelled and (not _names(modelled) or wrote and not wrote(modelled)):
                modelled = ""  # "яка погода?": the model made up "Kyiv" (KLX, 22.12.2026)
            # The person's own form first, the model's rewrite when that finds nothing.
            own = _own_words(place, text)
            if not _names(place) and (place or _place_named(text)):  # "w Łodzi" and no name
                own = _named_after(text)
            if not (own or modelled) and _place_named(text):
                yield say["need_place"]  # they named a town the model rewrote: not "here"
                return
            place = _nominative(own, lang=self.lang) if own else modelled
            other = modelled if modelled.casefold() != place.casefold() else ""
        if place and _day_word_place(place) and _day_word_said(place, text):
            # The model echoed a weekday of the message as the place ("pogoda w piątek" ->
            # "piątek"). A weekday kept from the previous question is left alone.
            place = previous["place"] if previous else ""
            other = ""
        elif place and _polish_day_place(place) and _day_word_said(place.split()[0], text):
            # The model echoed a Polish day word of the message as the place
            # ("pogoda jutro" -> "jutro"). The town written after "w"/"we" is used when
            # there is one, else the town of the previous weather answer.
            named = _named_after(text)
            if named and not _polish_day_place(named):
                place = named
            else:
                place = previous["place"] if previous else ""
            other = ""
        # "Tomorrow" is read here: the model asked for one day, which is today (KLX 22.12.2026).
        ahead = weather_card.days_until(text, self.today) or (_days_ahead(text) if days <= 2 else 0)
        if previous and not ahead and weather_card.week_named(text):
            days = 7
        elif previous and not ahead and not today_said:
            ahead, days = previous["ahead"], previous["days"]  # "and in Valencia?": same day
        elif previous and not ahead:
            days = 0
        if ahead:
            days = ahead + 1
        stored = None if place else saved_place.read()
        if place:
            where: dict[str, Any] = {"place": place}
        elif stored:
            where = {"latitude": stored[1], "longitude": stored[2]}
        else:
            where = {}
        outcome = self._ask_weather(where, days)
        if other and outcome.status == "done" and not _available_weather(outcome):
            place = other
            outcome = self._ask_weather({"place": place}, days)
        self.state.remember(
            "weather", {"place": place, "other": other, "days": days, "ahead": ahead}
        )
        result = outcome.result if isinstance(outcome.result, dict) else {}
        if outcome.status == "denied":
            why = MailFlow._why_not(mail_flow.SAY[self.lang], outcome)
            yield " ".join(filter(None, (WEATHER_DENIED[self.lang], why)))
            return
        if outcome.status != "done" or not result.get("available"):
            yield say["weather_none"]
            return
        full = result
        if self.show_card and days == 0:
            current = full.get("current")
            if not isinstance(current, dict):
                yield say["weather_none"]
                return
            result = {**current, "place_name": full.get("place_name")}
        if not place:
            # Say which town it is: without a stored place it is the capital of the zone.
            name = stored[0] if stored else str(result.get("place_name") or "")
            name = plain_line(name)[:MAX_PLACE]
            place = f"{WEATHER_HERE[self.lang]} ({name})" if name else WEATHER_HERE[self.lang]
        elif result.get("place_name"):  # "Львові" was looked up as "Львів": show the town
            place = plain_line(str(result["place_name"]))[:MAX_PLACE] or place
        elif other:  # the model's spelling reads better than the case form
            place = other
        credit = "Weather data by Open-Meteo.com (https://open-meteo.com/, CC BY 4.0)"
        card = weather_card.card(full, place, ahead) if self.show_card else None
        if card:
            self.show_card(card)
        if days == 0:
            yield (
                say["weather_now"].format(
                    place=place,
                    t=_deg(result.get("temperature_c")),
                    f=_deg(result.get("feels_like_c")),
                    sky=_sky(say, result.get("weather_code")),
                    w=_deg(result.get("wind_kmh")),
                    p=_deg(result.get("precipitation_mm")),
                )
                + f"\n{credit}"
            )
            return
        rows = []
        listed = [d for d in result.get("days") or [] if isinstance(d, dict)]
        if ahead:
            listed = listed[ahead : ahead + 1]
            if not listed:
                yield say["weather_none"]
                return
        else:
            listed = listed[: min(days, 7)]
        for day in listed:
            rows.append(
                say["weather_day"].format(
                    date=plain_line(str(day.get("date") or ""))[:10],
                    lo=_deg(day.get("temperature_min_c")),
                    hi=_deg(day.get("temperature_max_c")),
                    sky=_sky(say, day.get("weather_code")),
                    w=_deg(day.get("wind_kmh")),
                    p=_deg(day.get("precipitation_mm")),
                )
            )
        yield f"{place}\n" + "\n".join(rows) + f"\n{credit}"

    # -- 9. the news ---------------------------------------------------------------------

    def _news(self, text: str, say: dict[str, str]) -> Iterator[str]:
        # A remembered choice may be in another language, so then the whole catalogue is asked.
        choice = news_choice.about_news(self.facts)
        listed = self._call(NEWS_TOOL, "news_sources", {} if choice else {"language": self.lang})
        if listed.status != "done" or not isinstance(listed.result, dict):
            yield self._not_done(say, listed, "news_unavailable")
            return
        raw = listed.result.get("sources")
        rows = raw if isinstance(raw, list) else []
        sources = [r for r in rows if isinstance(r, dict) and isinstance(r.get("id"), str)]
        chosen, refused = news_choice.chosen(sources, choice, self.lang)
        # What the message names wins over what was remembered; then the person's language.
        local = [r for r in sources if not choice or r.get("language") == self.lang]
        named = _named_sources(local, text)
        usual = [r for r in local if r["id"] not in refused]
        ids = [r["id"] for r in (named or chosen or usual)][:MAX_SOURCES]
        if not ids:
            yield say["news_none"]
            return
        outcome = self._call(
            NEWS_TOOL, "news_headlines", {"source_ids": ids, "limit": MAX_HEADLINES}
        )
        result = outcome.result if isinstance(outcome.result, dict) else {}
        items = result.get("headlines")
        if outcome.status != "done" or not result.get("available") or not isinstance(items, list):
            yield self._not_done(say, outcome, "news_unavailable")
            return
        rows = []
        for item in [i for i in items if isinstance(i, dict)][:MAX_HEADLINES]:
            title = plain_line(str(item.get("title") or ""))[:MAX_LINE]
            if not title:
                continue
            found = source_list.from_result("news_headlines", {"headlines": [item]})[0]
            rows.append(f"• {title} ({source_list.about(found, self.lang)})")
        yield say["news_head"] + "\n" + "\n".join(rows) if rows else say["news_none"]

    # -- 10. the backups --------------------------------------------------------------------

    def _backup(self, text: str, say: dict[str, str]) -> Iterator[str]:
        folded = _folded_words(text)
        if _runs_backup(self.tools, folded):
            outcome = self._call(BACKUP_TOOL, "run_now", {})
            self.state.remember("backup", True)
            if outcome.status == "done":
                yield say["backup_started"]
            else:
                yield self._not_done(say, outcome, "backup_start_failed")
            return
        outcome = self._call(BACKUP_TOOL, "status", {})
        self.state.remember("backup", True)
        status = outcome.result if isinstance(outcome.result, dict) else None
        if outcome.status != "done" or status is None:
            mail = mail_flow.SAY[self.lang]
            yield flow_why if (flow_why := MailFlow._why_not(mail, outcome)) else mail["tool_error"]
            return
        digest = morning_digest.SAY[self.lang]
        if not status.get("enabled"):
            yield digest["backup_off"]
            return
        last = status.get("last_backup")
        if not isinstance(last, dict):
            yield digest["backup_none"]
            return
        when = last.get("time")
        shown = (
            datetime.fromtimestamp(when).strftime("%d.%m.%Y, %H:%M")
            if isinstance(when, int | float) and not isinstance(when, bool)
            else ""
        )
        line = say["backup_ok"].format(when=shown) if shown else ""
        yield digest["backup_failed"] if not last.get("ok") else line or digest["backup_none"]

    # -- 12. the theme, "put it back", "try again" after a no, the size of a backup ---------

    def _remember_undo(self, outcome: ToolOutcome) -> None:
        result = outcome.result if isinstance(outcome.result, dict) else {}
        before = result.get("before")
        if isinstance(before, dict) and before:
            self.state.remember("settings_undo", dict(before))

    def _theme(self, text: str, say: dict[str, str]) -> Iterator[str]:
        w = secretary_settings
        scheme = "dark" if _said(_folded_words(text), w.DARK) else "light"
        outcome = self._call(SETTINGS_TOOL, "set_color_scheme", {"scheme": scheme})
        if outcome.status == "denied":
            self.state.remember("denied", (SETTINGS_TOOL, "set_color_scheme"))
        if outcome.status != "done":
            yield self._not_done(say, outcome, "not_changed")
            return
        self.state.shown.pop("denied", None)
        self._remember_undo(outcome)
        yield say[f"scheme_{scheme}"]

    def _settings_undo(self, text: str, say: dict[str, str]) -> Iterator[str]:
        before = self.state.recent("settings_undo")
        if not isinstance(before, dict) or not before:
            yield say["need_undo"]
            return
        outcome = self._call(SETTINGS_TOOL, "restore", {"values": before})
        if outcome.status == "denied":
            self.state.remember("denied", (SETTINGS_TOOL, "restore"))
        if outcome.status != "done":
            yield self._not_done(say, outcome, "not_changed")
            return
        self.state.shown.pop("settings_undo", None)
        yield say["settings_restored"]

    def _switch(self, text: str, say: dict[str, str], switch: str) -> Iterator[str]:
        on = secretary_toggles.switch_on(_folded_words(text))
        operation = {"dnd": "set_do_not_disturb", "night": "set_night_light"}[switch]
        outcome = self._call(SETTINGS_TOOL, operation, {"enabled": bool(on)})
        if outcome.status == "denied":
            self.state.remember("denied", (SETTINGS_TOOL, operation))
        if outcome.status != "done":
            yield self._not_done(say, outcome, "not_changed")
            return
        self.state.shown.pop("denied", None)
        self.state.remember("switch", switch)
        self._remember_undo(outcome)
        yield say[f"{switch}_{'on' if on else 'off'}"]

    def _settings_state(self, text: str, say: dict[str, str]) -> Iterator[str]:
        thing = _state_asked(self.tools, text, _folded_words(text), self.state)
        read = self._call(SETTINGS_TOOL, "get", {})
        values = read.result.get("values") if isinstance(read.result, dict) else None
        key = {"dnd": "show_banners", "night": "night_light", "theme": "color_scheme",
               "text_size": "text_scale"}[str(thing)]  # fmt: skip
        value = values.get(key) if read.status == "done" and isinstance(values, dict) else None
        if thing in ("dnd", "night") and isinstance(value, bool):
            on = not value if thing == "dnd" else value
            self.state.remember("switch", thing)  # "turn it off" means this one
            yield say[f"{thing}_{'on' if on else 'off'}"]
        elif thing == "theme" and isinstance(value, str):
            yield say["scheme_dark" if value == "prefer-dark" else "scheme_light"]
        elif thing == "text_size" and isinstance(value, (int, float)) and 0 < value < 100:
            self.state.remember("text_size", True)
            yield say["text_size"].format(percent=round(value * 100))
        else:
            yield self._not_done(say, read, "settings_unread")

    def _dnd(self, text: str, say: dict[str, str]) -> Iterator[str]:
        yield from self._switch(text, say, "dnd")

    def _night(self, text: str, say: dict[str, str]) -> Iterator[str]:
        yield from self._switch(text, say, "night")

    def _text_scale(self, text: str, say: dict[str, str]) -> Iterator[str]:
        read = self._call(SETTINGS_TOOL, "get", {})
        values = read.result.get("values") if isinstance(read.result, dict) else None
        if read.status != "done" or not isinstance(values, dict):
            yield self._not_done(say, read, "not_changed")
            return
        current = values.get("text_scale")
        current = float(current) if isinstance(current, (int, float)) else 1.0
        step = TEXT_STEP if secretary_toggles.larger(_folded_words(text)) else -TEXT_STEP
        low, high = TEXT_RANGE
        scale = round(min(high, max(low, current + step)), 2)
        if (scale - current) * step <= 0:
            yield say["text_limit"].format(percent=round(current * 100))
            return
        outcome = self._call(SETTINGS_TOOL, "set_text_scale", {"scale": scale})
        if outcome.status == "denied":
            self.state.remember("denied", (SETTINGS_TOOL, "set_text_scale"))
        if outcome.status != "done":
            yield self._not_done(say, outcome, "not_changed")
            return
        self.state.shown.pop("denied", None)
        self.state.remember("text_size", True)
        self._remember_undo(outcome)
        yield say["text_size"].format(percent=round(scale * 100))

    def _rollback_last(self, text: str, say: dict[str, str]) -> Iterator[str]:
        """The newest saved state that is neither the running one nor already chosen for
        the next start. Sandro asks the person before anything happens."""
        said = recipes.SAY[self.lang]
        listed = self.state.recent("snapshots") or []
        kept = [s for s in listed if not (s.get("current") or s.get("next"))]
        if not kept:
            yield said["no_snapshot"]
            return
        chosen = max(reversed(kept), key=lambda s: str(s.get("date") or ""))
        outcome = self._call(SYSTEM_TOOL, "rollback", {"snapshot": chosen["snapshot"]})
        if outcome.status == "denied":
            self.state.remember("denied", (SYSTEM_TOOL, "rollback"))
        if outcome.status != "done":
            yield self._not_done(said, outcome, "rollback_failed")
            return
        self.state.shown.pop("snapshots", None)
        yield said["rolled_back"].format(snapshot=chosen["snapshot"], date=chosen.get("date") or "")

    def _denied_again(self, text: str, say: dict[str, str]) -> Iterator[str]:
        yield say["denied_again"]

    def _backup_copy(self, text: str, say: dict[str, str]) -> Iterator[str]:
        outcome = self._call(BACKUP_TOOL, "run_now", {})
        if outcome.status == "denied":
            self.state.remember("denied", (BACKUP_TOOL, "run_now"))
        if outcome.status != "done":
            yield self._not_done(say, outcome, "backup_start_failed")
            return
        self.state.remember("backup", True)
        yield say["copy_started"]

    def _backup_size(self, text: str, say: dict[str, str]) -> Iterator[str]:
        outcome = self._call(BACKUP_TOOL, "status", {})
        status = outcome.result if isinstance(outcome.result, dict) else None
        if outcome.status != "done" or status is None:
            yield self._not_done(say, outcome, "quick_failed")
            return
        last = status.get("last_backup") or status.get("last")
        size = None
        if isinstance(last, dict):
            for key in ("bytes", "size_bytes"):
                value = last.get(key)
                if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
                    size = int(value)
                    break
        if size is None and self.tools.function_for(BACKUP_TOOL, "overview"):
            more = self._call(BACKUP_TOOL, "overview", {})
            result = more.result if isinstance(more.result, dict) else {}
            value = result.get("total_bytes")
            if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
                size = int(value)
        if size is None:
            yield say["backup_size_none"]
            return
        yield say["backup_size"].format(size=_human_size(size))

    # -- 11. the volume, the programs and the windows ----------------------------------

    def _volume(self, text: str, say: dict[str, str]) -> Iterator[str]:
        q = secretary_quick
        folded = _folded_words(text)
        outcome = self._call(SETTINGS_TOOL, "get", {})
        values = outcome.result.get("values") if isinstance(outcome.result, dict) else None
        current = values.get("volume") if isinstance(values, dict) else None
        if outcome.status != "done" or not isinstance(current, int) or isinstance(current, bool):
            yield self._not_done(say, outcome, "quick_failed")
            return
        self.state.remember("volume", current)
        lower, higher = _said(folded, q.QUIETER), _said(folded, q.LOUDER)
        number = re.search(r"\b(\d{1,3})\s*%", text)
        if number and lower == higher:
            target = min(100, int(number.group(1)))
        elif lower and not higher:
            target = max(0, current - VOLUME_STEP)
        elif higher and not lower:
            target = min(100, current + VOLUME_STEP)
        else:
            yield say["volume_now"].format(percent=current)
            return
        outcome = self._call(SETTINGS_TOOL, "set_volume", {"percent": target})
        if outcome.status != "done":
            yield self._not_done(say, outcome, "quick_failed")
            return
        self.state.remember("volume", target)
        self._remember_undo(outcome)
        yield say["volume_set"].format(percent=target)

    def _mute(self, text: str, say: dict[str, str]) -> Iterator[str]:
        outcome = self._call(SETTINGS_TOOL, "set_mute", {"muted": True})
        if outcome.status != "done":
            yield self._not_done(say, outcome, "quick_failed")
            return
        self._remember_undo(outcome)
        yield say["muted"]

    def _apps_list(self, text: str, say: dict[str, str]) -> Iterator[str]:
        outcome = self._call(APPS_TOOL, "list_installed", {})
        listed = outcome.result.get("apps") if isinstance(outcome.result, dict) else None
        if outcome.status != "done" or not isinstance(listed, list):
            yield self._not_done(say, outcome, "quick_failed")
            return
        apps = [
            {
                "app_id": a["app_id"],
                "name": plain_line(str(a.get("name") or a["app_id"]))[:MAX_LINE],
            }
            for a in listed
            if isinstance(a, dict) and isinstance(a.get("app_id"), str)
        ][:MAX_LISTED]
        self.state.remember("apps", apps)
        if not apps:
            yield say["apps_none"]
            return
        yield say["apps_head"] + "\n" + "\n".join(f"• {a['name']}" for a in apps)

    def _apps_find(self, text: str, say: dict[str, str]) -> Iterator[str]:
        wanted = _app_wanted(self.tools, text)
        if not wanted:
            yield say["find_need"]
            return
        arguments = {"query": wanted, "limit": MAX_FOUND, "language": self.lang.split("@")[0]}
        outcome = self._call(APPS_TOOL, "search", arguments)
        listed = outcome.result.get("apps") if isinstance(outcome.result, dict) else None
        if outcome.status != "done" or not isinstance(listed, list):
            yield self._not_done(say, outcome, "find_failed")
            return
        # Nothing fits: what only shares words with the request is listed apart, as such.
        close = outcome.result.get("close") if not listed else None
        if isinstance(close, list):
            listed = close
        fits = close is None or not close
        rows, offer, names, offered = [], None, [], []
        for app in [a for a in listed if isinstance(a, dict)][:MAX_FOUND]:
            name = plain_line(str(app.get("name") or app.get("app_id") or ""))[:MAX_TITLE]
            if not name:
                continue
            names.append(name.casefold())
            summary = plain_line(str(app.get("summary") or ""))[:MAX_LINE]
            marks = [say["find_pick"]] if app.get("pick") else []
            if app.get("installed") is True:
                marks.append(say["find_installed"])
            else:
                offer = offer or (name, plain_line(str(app.get("app_id") or name))[:MAX_LINE])
                if isinstance(app.get("app_id"), str):
                    offered.append({"name": name, "app_id": app["app_id"]})
            row = f"• {name} — {summary}" if summary else f"• {name}"
            rows.append(f"{row} ({', '.join(marks)})" if marks else row)
        # "Install HandBrake" after this answer means the HandBrake that was shown.
        self.state.remember("found_apps", offered)
        if not rows:
            yield say["find_none"].format(query=plain_line(wanted))
            return
        if not fits:
            none = say["find_none"].format(query=plain_line(wanted))
            yield none + "\n\n" + say["find_close"] + "\n" + "\n".join(rows)
            return
        answer = say["find_head"] + "\n" + "\n".join(rows)
        if offer:
            name, app_id = offer
            # "Firefox" also finds "Firefox ESR", and the install would ask which: the id then.
            if sum(name.casefold() in other for other in names) > 1:
                name = app_id
            answer += "\n\n" + say["find_how"].format(name=name)
        yield answer

    def _apps_open(self, text: str, say: dict[str, str]) -> Iterator[str]:
        folded = _folded_words(text)
        apps = self.state.recent("apps") or []
        app = _app_named(folded, apps) or _pick(apps, folded)
        if app is None:
            yield say["need_pick"]
            return
        outcome = self._call(LAUNCHER_TOOL, "launch", {"app_id": app["app_id"]})
        if outcome.status != "done":
            yield self._not_done(say, outcome, "quick_failed")
            return
        yield say["app_opened"].format(name=app["name"])

    def _windows_list(self, text: str, say: dict[str, str]) -> Iterator[str]:
        outcome = self._call(ATSPI_TOOL, "list_windows", {})
        listed = outcome.result.get("windows") if isinstance(outcome.result, dict) else None
        if outcome.status != "done" or not isinstance(listed, list):
            yield self._not_done(say, outcome, "quick_failed")
            return
        windows = [
            {
                "id": w["id"],
                "title": plain_line(str(w.get("title") or w.get("app") or ""))[:MAX_LINE],
            }
            for w in listed
            if isinstance(w, dict) and isinstance(w.get("id"), str)
        ][:MAX_LISTED]
        self.state.remember("windows", windows)
        if not windows:
            yield say["windows_none"]
            return
        yield say["windows_head"] + "\n" + "\n".join(f"• {w['title']}" for w in windows)

    def _windows_read(self, text: str, say: dict[str, str]) -> Iterator[str]:
        windows = self.state.recent("windows") or []
        window = _pick(windows, _folded_words(text))
        if window is None:
            yield say["need_pick"]
            return
        outcome = self._call(ATSPI_TOOL, "read_window", {"window": window["id"]})
        listed = outcome.result.get("elements") if isinstance(outcome.result, dict) else None
        if outcome.status != "done" or not isinstance(listed, list):
            yield self._not_done(say, outcome, "quick_failed")
            return
        elements = [
            {
                "id": e["id"],
                "name": plain_line(str(e.get("name") or ""))[:MAX_LINE],
                "role": str(e.get("role") or ""),
            }
            for e in listed
            if isinstance(e, dict) and isinstance(e.get("id"), str) and e.get("name")
        ][: MAX_LISTED * 3]
        self.state.remember("elements", elements)
        if not elements:
            yield say["window_empty"]
            return
        head = say["window_read"].format(title=window["title"])
        yield head + "\n" + "\n".join(f"• {e['name']} ({e['role']})" for e in elements)

    def _windows_press(self, text: str, say: dict[str, str]) -> Iterator[str]:
        elements = self.state.recent("elements") or []
        buttons = [e for e in elements if e["role"] == "button"] or elements
        element = _pick(buttons, _folded_words(text)) if buttons else None
        if element is None:
            yield say["need_pick"] if buttons else say["window_empty"]
            return
        outcome = self._call(
            ATSPI_TOOL, "activate", {"element": element["id"], "name": element["name"]}
        )
        if outcome.status != "done":
            yield self._not_done(say, outcome, "quick_failed")
            return
        yield say["pressed"].format(name=element["name"])

    # -- plumbing -----------------------------------------------------------------

    def _call(self, tool: str, operation: str, arguments: dict[str, Any]) -> ToolOutcome:
        name = function_for(self.tools, tool, operation) or ""
        reason = WHY[self.recipe].get(self.lang) or WHY[self.recipe]["en"]
        raw = json.dumps({**arguments, "reason": reason}, ensure_ascii=False)
        outcome = self.tools.call(name, raw, user_turn=self.user_turn)
        if self.on_tool:
            self.on_tool(outcome)
        return outcome

    def _not_done(self, say: dict[str, str], outcome: ToolOutcome, key: str) -> str:
        """What was not done and, when Sandro said so, why ("no", no answer in time)."""
        if lite_refusal.applies(outcome):
            return lite_refusal.say(self.lang)
        why = MailFlow._why_not(mail_flow.SAY[self.lang], outcome)
        if outcome.status == "error" and outcome.label not in ("mail", "calendar"):
            why = ""  # the sentence for an error names the mail and calendar program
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


def _named_sources(sources: list[dict[str, Any]], text: str) -> list[dict[str, Any]]:
    """The sources the message names ("news from BBC"), in the order of the list; none when it
    names none. Names are matched as in a remembered choice, Cyrillic spellings too."""
    said = _folded_words(text)
    return [source for source in sources if news_choice.names(source, said)]


def _human_size(n: int) -> str:
    size = float(max(n, 0))
    if size < 1000:
        return f"{int(size)} B"
    for unit in ("kB", "MB", "GB", "TB"):
        size /= 1000
        if size < 1000 or unit == "TB":
            return (
                f"{size:.1f}".rstrip("0").rstrip(".") + f" {unit}"
                if size < 10
                else f"{size:.0f} {unit}"
            )
    return ""  # pragma: no cover


_PLACE_WORD = re.compile(r"[^\W\d_]+(?:[-'][^\W\d_]+)*")
_AFTER_TOMORROW = re.compile(r"\b(?:післязавтра|day after tomorrow|pasado mañana|pojutrze)\b")
# "This morning", not "tomorrow".
_MORNING = re.compile(r"\b(?:(?:por|de) la mañana|esta mañana|heute morgen|guten morgen)\b")


def _days_ahead(text: str) -> int:
    """1 for "tomorrow", 2 for the day after, 0 when the message names neither."""
    low = _MORNING.sub(" ", text.lower())
    if _AFTER_TOMORROW.search(low):
        return 2
    return 1 if _said(_folded_words(low), _TOMORROW) else 0


def _as_written(place: str, text: str) -> str:
    """The person's own word when the model dropped a letter or two inside the name.

    KLX, 22.12.2026: "Сагуно" for "сагунто", 4 times of 9. The first letters and the last
    one must agree, so a nominative the model made ("Валенсії" to "Валенсія") stays.
    """
    name = place.casefold()
    words = _PLACE_WORD.findall(text)
    if len(name) < 4 or name in (w.casefold() for w in words):
        return place
    for word in words:
        low = word.casefold()
        if not 0 < len(low) - len(name) <= 2 or low[:3] != name[:3] or low[-1] != name[-1]:
            continue
        rest = iter(low)
        if all(letter in rest for letter in name):
            return word[0].upper() + word[1:]
    return place


def _names(place: str) -> list[str]:
    """The words of the model's ``place`` without the word for the weather itself."""
    skip = {_latin(w) for w in _WEATHER_WORDS}
    names = [_latin(w) for w in _PLACE_WORD.findall(_apostrophes(place).casefold())]
    while names and names[0] in skip:
        names.pop(0)
    return names


def _own_words(place: str, text: str) -> str:
    """The words of the message that the model's ``place`` rewrites, or "".

    KLX, 24.12.2026: "Львов" for «у Львові», "Londyn" for "w Londynie". The person's
    own form is what the weather tool knows how to read (#836).
    """
    names = _names(place)
    words = _PLACE_WORD.findall(_apostrophes(text))
    said = [_latin(w.casefold()) for w in words]
    for start in range(len(words) - len(names) + 1 if names else 0):
        if all(_same_word(name, said[start + i]) for i, name in enumerate(names)):
            return " ".join(words[start : start + len(names)])
    return ""


def _named_after(text: str) -> str:
    """The capitalised words after "in" and the like: the town the model left out."""
    text = _apostrophes(text)
    for before in _BEFORE_PLACE.finditer(text):
        name: list[str] = []
        end = before.end()
        while len(name) < 3:
            word = _PLACE_WORD.match(text, end)
            if not word or not word[0][0].isupper():
                break
            name.append(word[0])
            end = word.end()
            while text[end : end + 1] == " ":
                end += 1
        if name:
            return " ".join(name)
    return ""


def _apostrophes(text: str) -> str:
    return text.replace("’", "'").replace("ʼ", "'")


def _available_weather(outcome: ToolOutcome) -> bool:
    return isinstance(outcome.result, dict) and bool(outcome.result.get("available"))


def _nominative(place: str, *, lang: str | None = None) -> str:
    """Turn "Валенсії" into "Валенсія": the model keeps the case of the message (KLX, 22.12.2026).

    Only this ending: no Ukrainian place name is called "…ії", while "…і" may be its own.
    """
    if city_cases.enabled():
        return city_cases.to_nominative(place, lang=lang, force=True)
    return place[:-2] + "ія" if place.endswith("ії") else place


_HERE = re.compile(
    r"\b(?:тут|у мене|в мене|моєму міст\w*|моєму місц\w*|here|near me|where i am|my (?:city|town"
    r"|location|place)|aquí|aqui|tutaj|hier|ici|qui|aici|tady|zde|čia|hemen)\b"
)
WEATHER_HERE = {
    "uk": "Там, де ви",
    "en": "Where you are",
    "es": "Donde estás",
    "pl": "U ciebie",
    "de": "Bei dir",
    "fr": "Chez vous",
    "it": "Dove sei",
    "ro": "Unde sunteți",
    "cs": "U vás",
    "lt": "Pas jus",
    "ca": "On ets",
    "ca@valencia": "On eres",
    "gl": "Onde estás",
    "eu": "Zauden lekuan",
    "pt": "Onde está",
}


WEATHER_FAR = {
    "uk": "Прогноз є лише з {first} до {last}.",
    "en": "The forecast covers only {first} to {last}.",
    "es": "La previsión solo cubre del {first} al {last}.",
    "pl": "Prognoza obejmuje tylko okres od {first} do {last}.",
    "de": "Die Vorhersage reicht nur von {first} bis {last}.",
    "fr": "Les prévisions couvrent seulement la période du {first} au {last}.",
    "it": "Le previsioni coprono solo dal {first} al {last}.",
    "ro": "Prognoza acoperă doar perioada {first} – {last}.",
    "cs": "Předpověď je jen od {first} do {last}.",
    "lt": "Prognozė yra tik nuo {first} iki {last}.",
    "ca": "La previsió només cobreix del {first} al {last}.",
    "ca@valencia": "La previsió només cobrix del {first} al {last}.",
    "gl": "A previsión só abrangue do {first} ao {last}.",
    "eu": "Iragarpena {first} eta {last} artean baino ez dago.",
    "pt": "A previsão só abrange de {first} a {last}.",
}


# Sandro refused the call: not "the place is unknown" (KLX, 22.12.2026).
WEATHER_DENIED = {
    "uk": "Sandro не дозволив запит про погоду, тож нічого не надіслано.",
    "en": "Sandro did not allow the weather request, so nothing was sent.",
    "es": "Sandro no ha permitido la consulta del tiempo, así que no se ha enviado nada.",
    "pl": "Sandro nie zezwolił na zapytanie o pogodę, więc nic nie zostało wysłane.",
    "de": "Sandro hat die Wetterabfrage nicht erlaubt, es wurde also nichts gesendet.",
    "fr": "Sandro n'a pas autorisé la demande météo : rien n'a été envoyé.",
    "it": "Sandro non ha consentito la richiesta del meteo, quindi non è stato inviato nulla.",
    "ro": "Sandro nu a permis cererea despre vreme, deci nu s-a trimis nimic.",
    "cs": "Sandro dotaz na počasí nepovolil, takže se nic neodeslalo.",
    "lt": "Sandro neleido orų užklausos, todėl niekas neišsiųsta.",
    "ca": "Sandro no ha permès la consulta del temps, així que no s'ha enviat res.",
    "ca@valencia": "Sandro no ha permés la consulta del temps, així que no s'ha enviat res.",
    "gl": "Sandro non permitiu a consulta do tempo, así que non se enviou nada.",
    "eu": "Sandrok ez du eguraldiaren eskaera onartu, beraz ez da ezer bidali.",
    "pt": "O Sandro não permitiu o pedido do tempo, por isso nada foi enviado.",
}


def _deg(value: Any) -> str:
    """A number from a program for a sentence: no more than one decimal, never text."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "?"
    return f"{value:.1f}".rstrip("0").rstrip(".")


def _sky(say: dict[str, str], code: Any) -> str:
    """The sky, in words, from a WMO weather code."""
    if isinstance(code, bool) or not isinstance(code, int):
        return ""
    if code in (0, 1):
        return say["sky_clear"]
    if code in (2, 3):
        return say["sky_cloudy"]
    if code in (45, 48):
        return say["sky_fog"]
    if 51 <= code <= 67 or 80 <= code <= 82:
        return say["sky_rain"]
    if 71 <= code <= 77 or code in (85, 86):
        return say["sky_snow"]
    if 95 <= code <= 99:
        return say["sky_storm"]
    return ""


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


def _ruled_reminder(
    answer: dict[str, Any], ruled: when_words.When, now: datetime
) -> dict[str, Any]:
    """The model's answer with what the rules read put over its own day and time."""
    if ruled.minutes is not None:
        return {**answer, "in_minutes": ruled.minutes}
    if ruled.day is None and ruled.clock is None:
        return answer
    minutes = answer.get("in_minutes")
    counted = isinstance(minutes, int) and not isinstance(minutes, bool) and minutes > 0
    out = {**answer, "in_minutes": 0}
    if ruled.clock is not None:
        out["time"] = f"{ruled.clock:%H:%M}"
    elif counted and not answer.get("time"):
        out["time"] = f"{now:%H:%M}"  # "in three days" keeps the time of day
    if ruled.day is not None:
        out.update(date=ruled.day.isoformat(), weekday="", day_of_month=0)
    return out


def _ruled_event(answer: dict[str, Any], ruled: when_words.When, now: datetime) -> dict[str, Any]:
    """The same for an event; an end the model gave moves with the start."""
    day, clock = ruled.day, ruled.clock
    if ruled.minutes is not None:
        begins = now + timedelta(minutes=ruled.minutes)
        day, clock = begins.date(), begins.time()
    out = dict(answer)
    if day is not None:
        out.update(date=day.isoformat(), weekday="", day_of_month=0)
    if clock is None:
        return out
    out["start_time"] = f"{clock:%H:%M}"
    try:
        old = datetime.strptime(str(answer.get("start_time")), "%H:%M")
        end = datetime.strptime(str(answer.get("end_time")), "%H:%M")
    except ValueError:
        out["end_time"] = ""
        return out
    moved = datetime.combine(old.date(), clock) + (end - old)
    out["end_time"] = f"{moved:%H:%M}" if end > old and moved.date() == old.date() else ""
    return out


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
