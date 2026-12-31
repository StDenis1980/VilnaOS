# SPDX-License-Identifier: GPL-3.0-or-later
"""A daily morning digest at a time the person chose.

"Щоранку о 8:00 показуй мені дайджест", "Every morning at 8 give me the
briefing", "Cada mañana a las 8 el resumen del día": Gloxi keeps the time in a
small file of its own and, once a day after that time, tells the person the
morning digest (``gloxi.morning_digest``) in the open window, with no model in
between. "Stop the daily digest" turns it off. Nothing is set by itself: the
schedule exists only after the person asked for it, in their own words.

The request is read with fixed word lists, like the digest's own; the digest
is only read-only calls through Sandro, so a scheduled one asks for nothing
the person has not already allowed.

Off until measured: ``[tools] schedule`` or ``GLOXI_SCHEDULE``.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path

from gloxi import morning_digest
from gloxi.tools import _fold, _folded_words, _has

FILE_NAME = "schedule.json"
# A digest missed because the computer was off is still told until this hour
# after its time, then it waits for tomorrow: a "good morning" at night is noise.
GRACE_HOURS = 5
MAX_WORDS = 16

# Folded stems; "$" = the whole word.
_EVERY = (
    "щоранк", "щодня", "кожн", "every", "daily", "each", "cada", "todos$", "todas$", "codzien",
    "jeden$", "jede$", "taglich", "chaque", "tous$", "ogni", "tutti$", "tutte$", "cada$",
)  # fmt: skip
_OFF = (
    "не$", "більше", "скасуй", "вимкн", "прибер", "перестан", "припин", "stop", "cancel",
    "disable", "remove", "no$", "dejar", "desactiv", "cancela", "quita", "przestan", "wylacz",
    "anuluj", "nicht$", "nie$", "abbestell", "deaktiv", "arret", "annul", "desactiv", "smetti",
    "annulla", "disattiv", "deten", "pare", "cancele", "desativ", "atura", "cancel",
)  # fmt: skip
_EVERY = tuple(_fold(s) for s in _EVERY)
_OFF = tuple(_fold(s) for s in _OFF)
_HOUR = re.compile(r"(?<![\d:.])([01]?\d|2[0-3])(?:[:.h]([0-5]\d))?(?![\d])")
_HOUR_WORDS = (
    "о$", "об$", "at$", "a$", "las$", "la$", "um$", "à$", "alle$", "às$", "o$", "godz$",
    "godzinie$", "uhr$", "h$", "les$", "kl$",
)  # fmt: skip

SAY: dict[str, dict[str, str]] = {
    "uk": {
        "set": (
            "Гаразд, щодня о {time} розкажу, що на сьогодні. Вимкнути: «скасуй щоденний дайджест»."
        ),
        "off": "Щоденний дайджест вимкнено.",
        "none": "Щоденного дайджесту й не було.",
        "head": "Ранковий дайджест, {time}.",
    },
    "en": {
        "set": (
            "Done: every day at {time} I will tell you what is on today. "
            'Turn it off: "stop the daily digest".'
        ),
        "off": "The daily digest is off.",
        "none": "There was no daily digest.",
        "head": "Morning digest, {time}.",
    },
    "es": {
        "set": (
            "Hecho: cada día a las {time} te contaré lo de hoy. Para "
            "quitarlo: «cancela el resumen diario»."
        ),
        "off": "El resumen diario está desactivado.",
        "none": "No había ningún resumen diario.",
        "head": "Resumen de la mañana, {time}.",
    },
    "pl": {
        "set": (
            "Dobrze: codziennie o {time} powiem, co jest na dziś. "
            "Wyłączenie: „wyłącz codzienne podsumowanie”."
        ),
        "off": "Codzienne podsumowanie jest wyłączone.",
        "none": "Nie było codziennego podsumowania.",
        "head": "Poranne podsumowanie, {time}.",
    },
    "de": {
        "set": (
            "Gut: jeden Tag um {time} sage ich dir, was heute ansteht. "
            "Ausschalten: „tägliche Übersicht abbestellen“."
        ),
        "off": "Die tägliche Übersicht ist aus.",
        "none": "Es gab keine tägliche Übersicht.",
        "head": "Morgenübersicht, {time}.",
    },
    "fr": {
        "set": (
            "C'est fait : chaque jour à {time} je te dirai ce qu'il y a "
            "aujourd'hui. Pour l'arrêter : « arrête le bilan quotidien »."
        ),
        "off": "Le bilan quotidien est désactivé.",
        "none": "Il n'y avait pas de bilan quotidien.",
        "head": "Bilan du matin, {time}.",
    },
    "it": {
        "set": (
            "Fatto: ogni giorno alle {time} ti dirò cosa c'è oggi. Per "
            "toglierlo: «annulla il riepilogo giornaliero»."
        ),
        "off": "Il riepilogo giornaliero è disattivato.",
        "none": "Non c'era nessun riepilogo giornaliero.",
        "head": "Riepilogo del mattino, {time}.",
    },
    "pt": {
        "set": (
            "Feito: todos os dias às {time} digo-te o que há hoje. Para "
            "tirar: «cancela o resumo diário»."
        ),
        "off": "O resumo diário está desativado.",
        "none": "Não havia resumo diário.",
        "head": "Resumo da manhã, {time}.",
    },
    "ca": {
        "set": (
            "Fet: cada dia a les {time} t'explicaré què hi ha avui. Per "
            "treure'l: «cancel·la el resum diari»."
        ),
        "off": "El resum diari està desactivat.",
        "none": "No hi havia cap resum diari.",
        "head": "Resum del matí, {time}.",
    },
}


@dataclass(frozen=True)
class Request:
    action: str  # "set" or "off"
    at: time | None = None


def _wants_digest(folded: set[str]) -> bool:
    return any(_has(folded, s) for s in morning_digest._DIGEST) or (
        any(_has(folded, s) for s in morning_digest._SUMMARY)
        and any(
            _has(folded, s)
            for s in morning_digest._TODAY
            + (
                "щоден",
                "daily",
                "diari",
                "taglich",
                "quotidien",
                "giornalier",
                "codzienn",
                "diario",
            )
        )  # noqa: E501
    )


def _clock(text: str) -> time | None:
    """The first hour in the message: ``8``, ``8:30``, ``8.30``, ``08h15``; 24-hour, or am/pm."""
    lowered = text.lower()
    for found in _HOUR.finditer(lowered):
        hour, minute = int(found.group(1)), int(found.group(2) or 0)
        has_minutes = found.group(2) is not None
        before = " ".join(lowered[: found.start()].split()[-2:])
        tail = lowered[found.end() : found.end() + 4].strip()
        marked = has_minutes or any(
            re.search(rf"(^|\s){re.escape(w[:-1])}$", before)
            for w in _HOUR_WORDS
            if w.endswith("$")
        )
        if not marked and not tail.startswith(("am", "pm", "h", "год", "uhr")):
            continue
        if tail.startswith("pm") and hour < 12:
            hour += 12
        if tail.startswith("am") and hour == 12:
            hour = 0
        return time(hour, minute)
    return None


def parse(text: str) -> Request | None:
    """What the person asked of the daily digest, or ``None`` if the message is not about it."""
    if not text or len(text) > 160:
        return None
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS or not _wants_digest(folded):
        return None
    if any(_has(folded, s) for s in _OFF):
        return Request("off")
    if not any(_has(folded, s) for s in _EVERY):
        return None
    at = _clock(text)
    return Request("set", at) if at else None


def wants(text: str) -> bool:
    return parse(text) is not None


def _lang(text: str, ui_lang: str | None) -> str:
    lang = morning_digest._lang(text, ui_lang)
    return lang if lang in SAY else "en"


def schedule_path(env: dict[str, str] | None = None) -> Path:
    """``$XDG_STATE_HOME/gloxi/schedule.json`` (or ``~/.local/state/gloxi/schedule.json``)."""
    environ = os.environ if env is None else env
    base = environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "gloxi" / FILE_NAME


class Store:
    """The one daily digest: its time and the day it was last told. Private to the owner."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or schedule_path()

    def load(self) -> dict | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            text = str(data["at"])
            if "\x00" in text:  # time.fromisoformat() stops at a NUL and accepts the rest
                return None
            at = time.fromisoformat(text)
            # A hand-edited time with an offset ("08:00+02:00") is read as that wall time.
            at = at.replace(tzinfo=None)
            last = data.get("last")
            return {"at": at, "last": date.fromisoformat(last) if last else None}
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return None

    def save(self, at: time, last: date | None) -> None:
        body = {"at": at.strftime("%H:%M"), "last": last.isoformat() if last else None}
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".schedule-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as out:
                json.dump(body, out)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            Path(tmp).unlink(missing_ok=True)
            raise

    def clear(self) -> bool:
        try:
            self.path.unlink()
        except FileNotFoundError:
            return False
        return True


def handle(
    store: Store, text: str, ui_lang: str | None = None, now: datetime | None = None
) -> str | None:
    """Carry out a request to set or turn off the daily digest; ``None`` if it is not one."""
    request = parse(text)
    if request is None:
        return None
    say = SAY[_lang(text, ui_lang)]
    if request.action == "off":
        return say["off"] if store.clear() else say["none"]
    assert request.at is not None
    now = now or datetime.now()
    # Asked after today's time: the first one is tomorrow's, not an immediate one.
    last = now.date() if now.time() >= request.at else None
    if last is None and _in_grace(
        datetime.combine(now.date() - timedelta(days=1), request.at), now
    ):
        # Just after midnight, within the grace of yesterday's late time: not at once either.
        last = now.date() - timedelta(days=1)
    store.save(request.at, last)
    return say["set"].format(time=request.at.strftime("%H:%M"))


def _wall(moment: datetime) -> datetime:
    """The clock time as shown, without a zone: an aware moment keeps its own wall time."""
    return moment.replace(tzinfo=None) if moment.tzinfo is not None else moment


def _in_grace(start: datetime, now: datetime) -> bool:
    return 0 <= (now - start).total_seconds() <= GRACE_HOURS * 3600


def told_day(at: time, now: datetime) -> date:
    """The day the digest told at ``now`` belongs to.

    A late time (after 24:00 minus the grace) can still be told after midnight;
    that digest is yesterday's, so today keeps its own.
    """
    at = at.replace(tzinfo=None)
    now = _wall(now)
    if now.time() < at and _in_grace(datetime.combine(now.date() - timedelta(days=1), at), now):
        return now.date() - timedelta(days=1)
    return now.date()


def due(at: time, last: date | None, now: datetime) -> bool:
    """Whether the digest is to be told now: after its time, not yet today, within the grace.

    The grace hours go on past midnight: a late time missed yesterday is still
    told early today, unless yesterday's was already told.
    """
    at = at.replace(tzinfo=None)
    now = _wall(now)
    today = now.date()
    if last == today:
        return False
    if _in_grace(datetime.combine(today, at), now):
        return True
    yesterday = today - timedelta(days=1)
    if last == yesterday:
        return False
    return now.time() < at and _in_grace(datetime.combine(yesterday, at), now)


def head(at: time, ui_lang: str | None) -> str:
    lang = ui_lang if ui_lang in SAY else "en"
    return SAY[lang]["head"].format(time=at.strftime("%H:%M"))
