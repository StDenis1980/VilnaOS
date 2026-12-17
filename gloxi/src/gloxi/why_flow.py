# SPDX-License-Identifier: GPL-3.0-or-later
""" "Why does it not work?" as fixed steps: what the computer itself can tell.

"Чому щось не працює?", "Why is my computer slow?", "Algo va mal": Gloxi reads
three programs itself, with no model between them, and tells what it found in
fixed sentences in the language of the message:

1. the services that failed to start (hardware ``hardware_services``);
2. the health of the computer (hardware ``hardware_health``): low disk space or
   memory, a worn battery;
3. the backups (backup ``status``): failed, older than two days, off.

Every call is read-only and goes through Sandro like any other. What a program
could not give is said once, never guessed; when nothing is found Gloxi says so
and asks what exactly does not work, instead of inventing a cause. The unit
names come from the system and are shown as plain one-line text, never given to
a model. This is a first look, not a diagnosis: it does not read logs.

Off until measured: ``[tools] why_flow`` or ``GLOXI_WHY_FLOW``.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from typing import Any

from gloxi import mail_flow, morning_digest
from gloxi.tools import HARDWARE_TOOL, FileTools, ToolOutcome, _folded_words, _has, plain_line

MAX_WORDS = 12
MAX_UNITS = 5
MAX_UNIT = 60

# (tool, operation, arguments); the failed services come first.
STEPS = (
    (HARDWARE_TOOL, "hardware_services", {}),
    (HARDWARE_TOOL, "hardware_health", {}),
    (morning_digest.BACKUP_TOOL, "status", {}),
)

# Folded stems ("$" at the end: the whole word).
_WHY = (
    "чому", "why", "por que", "porque", "dlaczego", "warum", "pourquoi", "perche", "de ce",
    "proc$", "kodel", "perque", "zergatik", "por$",
)  # fmt: skip
_BROKEN = (
    "працю", "зламал", "зламан", "глюч", "повільн", "гальму", "not work", "doesn", "isn", "broken",
    "slow", "wrong", "problem", "fail", "funciona", "roto", "lent", "dziala", "zepsu", "wolno",
    "funktionier", "kaputt", "langsam", "fonctionn", "marche", "casse", "funziona", "rotto",
    "functioneaza", "stricat", "funguje", "pomal", "nefunguoj", "lėt", "let$", "ez dabil",
    "motel", "lento", "avaria", "nao func", "non fun",
)  # fmt: skip
_VAGUE = (
    "щось", "something", "algo$", "alguna", "cos$", "cos nie", "etwas", "quelque", "qualcosa",
    "ceva", "neco", "kazkas", "zerbait", "algum", "my computer", "mi ordenador", "komputer",
    "rechner", "ordinateur", "computer", "комп",
)  # fmt: skip
_NOT_MINE = ("лист", "пошт", "mail", "email", "correo", "poczt", "courriel", "posta", "file$")

_MARKERS: dict[str, tuple[str, ...]] = {
    "es": ("algo va", "por que", "porque", "ordenador", "funciona"),
    "uk": ("чому", "щось", "працю", "зламал", "повільн", "комп"),
    "pl": ("dlaczego", "komputer", "dziala", "zepsu", "wolno"),
    "de": ("warum", "etwas", "funktionier", "langsam", "rechner", "kaputt"),
    "fr": ("pourquoi", "ordinateur", "fonctionn", "marche pas", "casse"),
    "it": ("perche", "qualcosa", "funziona", "rotto", "lento"),
    "pt": ("por que", "algum", "nao funciona", "lento"),
    "en": ("why", "something", "not work", "slow", "broken", "wrong"),
}

SAY: dict[str, dict[str, str]] = {
    "uk": {
        "head": "Ось що видно:",
        "failed": "Не запустилися служби: {units}.",
        "more": "і ще {n}",
        "fine": "Нічого явно зламаного не знайшла. Скажи, що саме не працює.",
    },
    "en": {
        "head": "Here is what I can see:",
        "failed": "Services that failed to start: {units}.",
        "more": "and {n} more",
        "fine": "I found nothing obviously broken. Tell me what exactly does not work.",
    },
    "es": {
        "head": "Esto es lo que veo:",
        "failed": "Servicios que no arrancaron: {units}.",
        "more": "y {n} más",
        "fine": "No he encontrado nada roto a simple vista. Dime qué es lo que no funciona.",
    },
    "pl": {
        "head": "Oto, co widać:",
        "failed": "Usługi, które się nie uruchomiły: {units}.",
        "more": "i jeszcze {n}",
        "fine": "Nie znalazłam nic wyraźnie zepsutego. Powiedz, co dokładnie nie działa.",
    },
    "de": {
        "head": "Das ist zu sehen:",
        "failed": "Dienste, die nicht gestartet sind: {units}.",
        "more": "und {n} weitere",
        "fine": "Ich habe nichts offensichtlich Kaputtes gefunden. Sag mir, was nicht geht.",
    },
    "fr": {
        "head": "Voici ce que je vois :",
        "failed": "Services qui n'ont pas démarré : {units}.",
        "more": "et {n} autres",
        "fine": "Je n'ai rien trouvé d'évidemment cassé. Dis-moi ce qui ne marche pas exactement.",
    },
    "it": {
        "head": "Ecco cosa vedo:",
        "failed": "Servizi che non si sono avviati: {units}.",
        "more": "e altri {n}",
        "fine": "Non ho trovato nulla di evidentemente rotto. Dimmi cosa non funziona esattamente.",
    },
    "ro": {
        "head": "Iată ce se vede:",
        "failed": "Servicii care nu au pornit: {units}.",
        "more": "și încă {n}",
        "fine": "Nu am găsit nimic evident stricat. Spune-mi ce anume nu funcționează.",
    },
    "cs": {
        "head": "Tohle je vidět:",
        "failed": "Služby, které se nespustily: {units}.",
        "more": "a dalších {n}",
        "fine": "Nenašla jsem nic zjevně rozbitého. Řekni mi, co přesně nefunguje.",
    },
    "lt": {
        "head": "Štai ką matau:",
        "failed": "Nepasileido paslaugos: {units}.",
        "more": "ir dar {n}",
        "fine": "Nieko akivaizdžiai sugedusio neradau. Pasakyk, kas tiksliai neveikia.",
    },
    "ca": {
        "head": "Això és el que es veu:",
        "failed": "Serveis que no s'han iniciat: {units}.",
        "more": "i {n} més",
        "fine": "No he trobat res evidentment espatllat. Digues-me què no funciona exactament.",
    },
    "gl": {
        "head": "Isto é o que se ve:",
        "failed": "Servizos que non arrincaron: {units}.",
        "more": "e {n} máis",
        "fine": "Non atopei nada evidentemente roto. Dime que é exactamente o que non funciona.",
    },
    "eu": {
        "head": "Hau da ikusten dena:",
        "failed": "Abiarazi ez diren zerbitzuak: {units}.",
        "more": "eta beste {n}",
        "fine": "Ez dut ageriko ezer hautsirik aurkitu. Esan zer ez dabilen zehazki.",
    },
    "pt": {
        "head": "Isto é o que se vê:",
        "failed": "Serviços que não arrancaram: {units}.",
        "more": "e mais {n}",
        "fine": "Não encontrei nada evidentemente avariado. Diz-me o que exatamente não funciona.",
    },
}
SAY["ca@valencia"] = SAY["ca"]

WHY: dict[str, str] = {
    "uk": "Подивитися, що в системі не працює, як ти запитав",
    "en": "Look at what is not working in the system, as you asked",
    "es": "Mirar qué no funciona en el sistema, como has pedido",
}


def wants(tools: FileTools, text: str) -> bool:
    """A short "why does it not work" with at least one program to read."""
    if not text or len(text) > 120:
        return False
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS:
        return False
    if any(_has(folded, s) for s in _NOT_MINE):
        return False
    broken = any(_has(folded, s) for s in _BROKEN)
    asked = any(_has(folded, s) for s in _WHY) or any(_has(folded, s) for s in _VAGUE)
    if not (broken and asked):
        return False
    return any(tools.function_for(tool, op) for tool, op, _ in STEPS)


def _lang(text: str, ui_lang: str | None) -> str:
    folded = _folded_words(text)
    for code, stems in _MARKERS.items():
        if any(_has(folded, stem) for stem in stems):
            return code
    lang = mail_flow.language(text)
    return lang if lang in SAY else (ui_lang if ui_lang in SAY else "en")


def _services(result: Any, say: dict[str, str]) -> list[str]:
    if not isinstance(result, dict):
        return []
    units = []
    for item in result.get("failed") or []:
        if isinstance(item, dict) and item.get("unit"):
            units.append(plain_line(str(item["unit"]))[:MAX_UNIT])
    if not units:
        return []
    shown = ", ".join(units[:MAX_UNITS])
    count = result.get("count")
    total = count if isinstance(count, int) and count >= len(units) else len(units)
    if total > MAX_UNITS:
        shown += " " + say["more"].format(n=total - MAX_UNITS)
    return [say["failed"].format(units=shown)]


class WhyFlow:
    """Reads the programs and tells what it found in fixed sentences."""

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

    def run(self, text: str) -> Iterator[str]:
        lang = _lang(text, self.ui_lang)
        say = SAY[lang]
        digest_say = morning_digest.SAY[lang]
        reason = WHY.get(lang, WHY["en"])
        results: dict[str, Any] = {}
        missed = False
        for tool, operation, arguments in STEPS:
            name = self.tools.function_for(tool, operation)
            if not name:
                missed = True
                continue
            raw = json.dumps({**arguments, "reason": reason}, ensure_ascii=False)
            outcome = self.tools.call(name, raw, user_turn=self.user_turn)
            if self.on_tool:
                self.on_tool(outcome)
            if outcome.status == "done" and isinstance(outcome.result, dict):
                results[operation] = outcome.result
            else:
                missed = True
        found = (
            _services(results.get("hardware_services"), say)
            + morning_digest._health(results.get("hardware_health"), digest_say)
            + morning_digest._backup(results.get("status"), digest_say, self.now())
        )
        lines = [say["head"], *found] if found else [say["fine"]]
        if missed:
            lines.append(digest_say["partial"])
        yield "\n".join(lines)
