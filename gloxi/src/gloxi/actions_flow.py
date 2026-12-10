# SPDX-License-Identifier: GPL-3.0-or-later
"""«What did you do?» and «undo that» from Gloxi's own list of changes (gloxi.actionlog).

Fixed sentences in the language of the message, no model: the list is what
Gloxi told Sandro each change was for. «Undo» takes back the newest change that
can be taken back, through ``sandro.undo``; Sandro asks the person first. What
Sandro itself recorded is in its journal (``sandro journal show``).

Off until measured: ``[tools] action_log`` or ``GLOXI_ACTION_LOG``.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from datetime import datetime

from gloxi import mail_flow
from gloxi.actionlog import ActionLog
from gloxi.tools import FileTools, _folded_words, _has, plain_line

MAX_WORDS = 8
SHOWN = 8

# Folded stems. A question needs a "what" word and a "did / changed" word.
_WHAT = (
    "що$", "шо$", "what", "que$", "qué$", "co$", "ko$", "was$", "quoi", "cosa", "ce$", "kas$",
    "què$", "zer$", "oque$", "o$",
)  # fmt: skip
_DID = (
    "зроби", "зміни", "роби", "did", "done", "changed", "hiciste", "hecho", "cambiaste",
    "zrobi", "zmieni", "gemacht", "getan", "geandert", "fait", "change", "fatto", "cambiato",
    "facut", "schimbat", "udelal", "zmenil", "padare", "pakeit", "has fet", "fet$", "canviat",
    "fixeches", "feito", "cambiaches", "egin", "aldatu", "fizeste", "mudaste",
)  # fmt: skip
_YOU = (
    "ти$", "ви$", "you", "tu$", "usted", "ty$", "wy$", "du$", "sie$", "vous", "voi$", "tu$",
    "dumneavoastra", "vy$", "jus$", "vostè", "vos$", "zuk", "voce", "hiciste", "zrobil",
    "gemacht", "hai$", "ai$", "udelal", "padarei", "has$", "fixeches", "egin", "fizeste",
)  # fmt: skip
_UNDO = (
    "скасу", "поверн", "undo", "revert", "deshaz", "deshac", "anuluj", "cofnij", "ruckgangig",
    "annule", "annulla", "anuleaz", "vrat", "zrus", "atsauk", "desf", "desegin", "desfaz",
)  # fmt: skip
_THIS = (
    "останн", "це$", "його", "last", "that", "it$", "ultim", "eso", "esto", "ostatni", "to$",
    "letzte", "das$", "dernier", "ca$", "cela", "ultimo", "quello", "ultima", "poslednii",
    "posledni", "paskutin", "darrer", "ultim", "azken", "isso",
)  # fmt: skip


def wants_list(text: str) -> bool:
    folded = _words(text)
    if not folded:
        return False
    return (
        any(_has(folded, s) for s in _WHAT)
        and any(_has(folded, s) for s in _DID)
        and any(_has(folded, s) for s in _YOU)
        and not any(_has(folded, s) for s in _UNDO)
    )


def wants_undo(text: str) -> bool:
    folded = _words(text)
    return (
        bool(folded) and any(_has(folded, s) for s in _UNDO) and any(_has(folded, s) for s in _THIS)
    )


def wants(tools: FileTools, text: str) -> bool:
    if getattr(tools, "actions", None) is None:
        return False
    return wants_list(text) or wants_undo(text)


def _words(text: str) -> set[str]:
    if not text or len(text) > 100:
        return set()
    folded = _folded_words(text)
    return folded if folded and len(folded) <= MAX_WORDS else set()


SAY: dict[str, dict[str, str]] = {
    "uk": {
        "head": "Ось що я змінював останнім часом:",
        "none": "Я ще нічого не змінював на цьому комп'ютері.",
        "undoable": "можна скасувати",
        "undone": "скасовано",
        "hint": "Скажіть «скасуй останнє», і я поверну останню зміну, яку можна повернути.",
        "did": "Скасовано: {what}",
        "failed": "Не вдалося скасувати, нічого не змінено.",
        "nothing": "Нема чого скасовувати: серед останніх змін немає такої, яку можна повернути.",
    },
    "en": {
        "head": "Here is what I changed lately:",
        "none": "I have not changed anything on this computer yet.",
        "undoable": "can be undone",
        "undone": "undone",
        "hint": 'Say "undo the last one" and I take back the latest change that can be undone.',
        "did": "Undone: {what}",
        "failed": "It could not be undone; nothing was changed.",
        "nothing": "Nothing to undo: none of the latest changes can be taken back.",
    },
    "es": {
        "head": "Esto es lo que he cambiado últimamente:",
        "none": "Todavía no he cambiado nada en este ordenador.",
        "undoable": "se puede deshacer",
        "undone": "deshecho",
        "hint": "Di «deshaz lo último» y devuelvo el último cambio que se pueda deshacer.",
        "did": "Deshecho: {what}",
        "failed": "No se pudo deshacer; no se cambió nada.",
        "nothing": "Nada que deshacer: ninguno de los últimos cambios se puede revertir.",
    },
    "pl": {
        "head": "Oto co ostatnio zmieniłem:",
        "none": "Nic jeszcze nie zmieniłem na tym komputerze.",
        "undoable": "można cofnąć",
        "undone": "cofnięto",
        "hint": "Powiedz «cofnij ostatnie», a cofnę ostatnią zmianę, którą można cofnąć.",
        "did": "Cofnięto: {what}",
        "failed": "Nie udało się cofnąć; nic nie zmieniono.",
        "nothing": "Nie ma czego cofać: żadnej z ostatnich zmian nie da się cofnąć.",
    },
    "de": {
        "head": "Das habe ich zuletzt geändert:",
        "none": "Ich habe auf diesem Computer noch nichts geändert.",
        "undoable": "kann rückgängig gemacht werden",
        "undone": "rückgängig gemacht",
        "hint": (
            "Sag «mach das letzte rückgängig», dann nehme ich die letzte "
            "Änderung zurück, die sich zurücknehmen lässt."
        ),
        "did": "Rückgängig gemacht: {what}",
        "failed": "Es ließ sich nicht rückgängig machen; nichts wurde geändert.",
        "nothing": (
            "Nichts rückgängig zu machen: keine der letzten Änderungen lässt sich zurücknehmen."
        ),
    },
    "fr": {
        "head": "Voici ce que j'ai changé récemment :",
        "none": "Je n'ai encore rien changé sur cet ordinateur.",
        "undoable": "peut être annulé",
        "undone": "annulé",
        "hint": (
            "Dis « annule le dernier » et je reviens sur le dernier changement qui peut l'être."
        ),
        "did": "Annulé : {what}",
        "failed": "Impossible d'annuler ; rien n'a été changé.",
        "nothing": "Rien à annuler : aucun des derniers changements ne peut être annulé.",
    },
    "it": {
        "head": "Ecco cosa ho cambiato di recente:",
        "none": "Non ho ancora cambiato nulla su questo computer.",
        "undoable": "si può annullare",
        "undone": "annullato",
        "hint": "Di' «annulla l'ultimo» e annullo l'ultima modifica che si può annullare.",
        "did": "Annullato: {what}",
        "failed": "Non è stato possibile annullare; non è cambiato nulla.",
        "nothing": "Niente da annullare: nessuna delle ultime modifiche si può annullare.",
    },
    "ro": {
        "head": "Iată ce am schimbat recent:",
        "none": "Încă nu am schimbat nimic pe acest calculator.",
        "undoable": "poate fi anulat",
        "undone": "anulat",
        "hint": "Spune «anulează ultima» și anulez ultima schimbare care se poate anula.",
        "did": "Anulat: {what}",
        "failed": "Nu s-a putut anula; nu s-a schimbat nimic.",
        "nothing": "Nimic de anulat: niciuna dintre ultimele schimbări nu poate fi anulată.",
    },
    "cs": {
        "head": "Tohle jsem v poslední době změnil:",
        "none": "Na tomto počítači jsem zatím nic nezměnil.",
        "undoable": "jde vrátit",
        "undone": "vráceno",
        "hint": "Řekni «vrať poslední» a vrátím poslední změnu, kterou jde vrátit.",
        "did": "Vráceno: {what}",
        "failed": "Nepodařilo se vrátit; nic se nezměnilo.",
        "nothing": "Není co vracet: žádnou z posledních změn nejde vrátit.",
    },
    "lt": {
        "head": "Štai ką neseniai pakeičiau:",
        "none": "Šiame kompiuteryje dar nieko nepakeičiau.",
        "undoable": "galima atšaukti",
        "undone": "atšaukta",
        "hint": (
            "Pasakyk «atšauk paskutinį», ir atšauksiu paskutinį pakeitimą, kurį galima atšaukti."
        ),
        "did": "Atšaukta: {what}",
        "failed": "Atšaukti nepavyko; nieko nepakeista.",
        "nothing": "Nėra ko atšaukti: nė vieno iš paskutinių pakeitimų atšaukti negalima.",
    },
    "ca": {
        "head": "Això és el que he canviat darrerament:",
        "none": "Encara no he canviat res en aquest ordinador.",
        "undoable": "es pot desfer",
        "undone": "desfet",
        "hint": "Digues «desfés l'últim» i desfaig l'últim canvi que es pugui desfer.",
        "did": "Desfet: {what}",
        "failed": "No s'ha pogut desfer; no s'ha canviat res.",
        "nothing": "No hi ha res a desfer: cap dels darrers canvis es pot revertir.",
    },
    "gl": {
        "head": "Isto é o que cambiei ultimamente:",
        "none": "Aínda non cambiei nada neste ordenador.",
        "undoable": "pódese desfacer",
        "undone": "desfeito",
        "hint": "Di «desfai o último» e desfaigo o último cambio que se poida desfacer.",
        "did": "Desfeito: {what}",
        "failed": "Non se puido desfacer; non se cambiou nada.",
        "nothing": "Nada que desfacer: ningún dos últimos cambios se pode reverter.",
    },
    "eu": {
        "head": "Hau da duela gutxi aldatu dudana:",
        "none": "Oraindik ez dut ezer aldatu ordenagailu honetan.",
        "undoable": "desegin daiteke",
        "undone": "desegina",
        "hint": "Esan «desegin azkena» eta desegin daitekeen azken aldaketa desegingo dut.",
        "did": "Desegina: {what}",
        "failed": "Ezin izan da desegin; ez da ezer aldatu.",
        "nothing": "Ez dago desegiteko ezer: azken aldaketetako bat ere ezin da desegin.",
    },
    "pt": {
        "head": "Isto é o que alterei recentemente:",
        "none": "Ainda não alterei nada neste computador.",
        "undoable": "pode ser desfeito",
        "undone": "desfeito",
        "hint": "Diga «desfaz o último» e desfaço a última alteração que possa ser desfeita.",
        "did": "Desfeito: {what}",
        "failed": "Não foi possível desfazer; nada foi alterado.",
        "nothing": "Nada para desfazer: nenhuma das últimas alterações pode ser revertida.",
    },
}
SAY["ca@valencia"] = SAY["ca"]


def _lang(text: str, ui_lang: str | None) -> str:
    lang = mail_flow.language(text)
    return lang if lang in SAY else (ui_lang if ui_lang in SAY else "en")


def _when(stamp: float, now: float) -> str:
    moment, today = datetime.fromtimestamp(stamp), datetime.fromtimestamp(now)
    if moment.date() == today.date():
        return moment.strftime("%H:%M")
    return moment.strftime("%d.%m %H:%M")


class ActionsFlow:
    """Tells the list, or takes the newest undoable change back."""

    def __init__(
        self,
        tools: FileTools,
        log: ActionLog,
        *,
        ui_lang: str | None = None,
        now: Callable[[], float] = time.time,
    ) -> None:
        self.tools = tools
        self.log = log
        self.ui_lang = ui_lang
        self.now = now

    def run(self, text: str) -> Iterator[str]:
        say = SAY[_lang(text, self.ui_lang)]
        if wants_undo(text):
            yield self._undo(say)
            return
        actions = self.log.recent(SHOWN)
        if not actions:
            yield say["none"]
            return
        lines = [say["head"]]
        now = self.now()
        for a in actions:
            note = say["undone"] if a.undone else (say["undoable"] if a.undoable else "")
            what = plain_line(a.what) or f"{a.program}: {a.operation}"
            lines.append(f"• {_when(a.when, now)} {what}" + (f" ({note})" if note else ""))
        if self.log.last_undoable() is not None:
            lines.append(say["hint"])
        yield "\n".join(lines)

    def _undo(self, say: dict[str, str]) -> str:
        action = self.log.last_undoable()
        if action is None:
            return say["nothing"]
        if not self.tools.undo(action.action_id):
            return say["failed"]
        self.log.mark_undone(action.action_id)
        return say["did"].format(what=plain_line(action.what) or action.operation)
