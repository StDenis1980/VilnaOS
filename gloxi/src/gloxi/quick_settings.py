# SPDX-License-Identifier: GPL-3.0-or-later
"""The few most common desktop settings without the model.

"Увімкни темну тему", "Pon el tema oscuro", "volume 30%": a small local
model sometimes picks the wrong function for these, or none (dialog 16/80,
agent 58/120 in the benchmark). For a short, clear command Gloxi reads the
words itself, in the 15 languages, calls the settings program through the
security layer and says the result in fixed words. Nothing is guessed:

- only a short message with one clear command (no question mark, no
  negation, no second request) starts it; anything else goes to the model as
  before;
- the colour style needs a dark or a light word, a theme word and a verb;
  the volume needs a number from 0 to 100; Do Not Disturb and night light
  need a clear "on" or "off" word;
- every call still goes through Sandro, so the person sees the same window
  and can say no; a refusal or an error is told in the fixed words of
  ``gloxi.recipes``.

Off until measured: ``[tools] quick_settings`` or ``GLOXI_QUICK_SETTINGS``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from gloxi import mail_flow
from gloxi.recipes import SAY as RECIPE_SAY
from gloxi.recipes import _why_not
from gloxi.tools import (
    SETTINGS_TOOL,
    FileTools,
    ToolOutcome,
    _fold,
    _folded_words,
    _has,
    _stems,
)

MAX_WORDS = 10
MAX_CHARS = 120

# Words as they look after folding (lower case, no accents).
_NEGATION = frozenset(
    [
        "не",
        "ні",
        "ne",
        "no",
        "not",
        "dont",
        "nie",
        "nicht",
        "kein",
        "keine",
        "non",
        "pas",
        "nu",
        "nao",
        "ez",
        "dont",
        "without",
        "sin",
        "sense",
        "ohne",
        "sans",
        "senza",
        "fara",
        "bez",
        "be",
        "nechci",
        "don",
    ]
)
# A word that makes the message a question or a request for help, not a command.
_QUESTION = frozenset(
    [
        "як",
        "що",
        "чому",
        "чи",
        "how",
        "what",
        "why",
        "can",
        "como",
        "que",
        "cuando",
        "jak",
        "co",
        "dlaczego",
        "czy",
        "wie",
        "was",
        "warum",
        "comment",
        "pourquoi",
        "come",
        "cosa",
        "perche",
        "cum",
        "ce",
        "proc",
        "kaip",
        "ka",
        "kodel",
        "nola",
        "zer",
    ]
)

# "do it" verbs: switch, put, set, change, turn on (stems, folded).
_DO = (
    "увімкн", "ввімкн", "включ", "постав", "встанов", "змін", "перемкн", "зроби", "перейд",
    "switch", "turn", "set$", "change", "put$", "make", "enable", "go$", "use$",
    "pon$", "pone", "poner", "activ", "cambi", "pasa",
    "włacz", "ustaw", "zmien", "przelacz",
    "schalt", "stell", "wechsel", "aktivier", "setz", "mach",
    "mets", "passe", "bascul",
    "attiv", "metti", "imposta", "passa",
    "seteaz", "schimb", "treci", "pune$",
    "zapn", "nastav", "prepn", "zmente",
    "ijung", "ijunk", "nustat", "nustatyk", "pakeisk", "perjung", "perjunk",
    "posa", "canvi", "canvieu",
    "coloque", "mude", "ponha", "troque", "ligue", "ative",
    "aktibatu", "jarri", "aldatu",
)  # fmt: skip

_THEME = frozenset(
    [
        "тема",
        "тему",
        "теми",
        "темі",
        "стиль",
        "стилю",
        "режим",
        "режим",
        "theme",
        "mode",
        "style",
        "appearance",
        "tema",
        "temas",
        "modo",
        "modus",
        "motyw",
        "tryb",
        "design",
        "erscheinungsbild",
        "motiv",
        "rezim",
        "vzhled",
        "rezimas",
        "gaia",
        "modua",
        "itxura",
        "aspecto",
        "aparenca",
        "apariencia",
        "aspect",
        "aspetto",
    ]
)

_DARK = (
    "темн", "dark", "oscur", "ciemn", "dunkel", "dunkl", "sombre", "fonce", "scur",
    "intunecat", "tmav", "tams", "fosc", "escur", "ilun",
)  # fmt: skip
_LIGHT = (
    "світл", "light$", "claro$", "clara$", "clar$", "jasn", "hell$", "helle", "helles",
    "clair$", "claire$", "chiar", "luminos", "svetl", "sviesi", "sviesu", "argi$",
)  # fmt: skip

_ON = (
    "увімкн", "ввімкн", "включ", "enable", "on$", "activ", "aktiv", "włacz", "zapn", "ijung",
    "ijunk", "gaitu", "piztu", "ative", "ligue", "liga$", "attiv", "accend", "allum", "ein$", "an$",
    "seteaz", "porne",
)  # fmt: skip
_OFF = (
    "вимкн", "виключ", "disable", "off$", "desactiv", "desativ", "desligue", "deslig",
    "wyłacz", "ausschalt", "aus$", "deaktiv", "eteins", "eteign", "disattiv", "spegn",
    "dezactiv", "opreste", "vypn", "isjung", "isjunk", "desgaitu", "itzali", "desaktibatu",
)  # fmt: skip

_PERCENT = re.compile(
    r"(?<![\d.,])(\d{1,3})\s*(?:%|per\s?cent|prozent|procent|pour\s?cent|"
    r"por\s?ciento|percento|відсот|процент|proc)",
    re.I,
)
_NUMBER = re.compile(r"(?<![\d.,:])(\d{1,3})(?![\d.,:])")
# "put it back", "as it was": the model knows what was changed before; a shortcut does not.
_BACK = (
    "поверн", "назад", "було$", "скасуй", "відкот", "undo", "back$", "revert", "restore",
    "before$", "vuelve", "vuelv", "deshaz", "anterior", "przywr", "cofn", "wroc", "zuruck",
    "ruckgangig", "rétabl", "retabl", "annule", "retour", "indietro", "ripristin", "annulla",
    "inapoi", "anulea", "zpet", "obnov", "grazink", "atsauk", "torna", "desfe", "desfai",
    "volta", "desfaz", "itzuli", "leheneratu",
)  # fmt: skip
_UNMUTE = ("unmut", "desmut", "desilenc", "dessilenc", "stummschaltung aufheben")

_VOLUME = ("гучн", "volum", "glosn", "głosn", "lautstark", "hlasit", "garsum", "bolumen")
# "louder", "a bit quieter", "by 10": a change relative to now is the model's, not ours.
_RELATIVE = (
    "louder",
    "quieter",
    "тихіш",
    "голосніш",
    "lauter",
    "leiser",
    "cisz",
    "garsiau",
    "tyliau",
)
_RELATIVE_WORDS = frozenset(
    [
        "by",
        "на",
        "um",
        "more",
        "less",
        "mas",
        "menos",
        "mais",
        "plus",
        "moins",
        "piu",
        "meno",
        "mai",
        "mult",
        "mniej",
        "wiecej",
        "mehr",
        "weniger",
        "vic",
        "mene",
        "gehiago",
        "gutxiago",
    ]
)


@dataclass(frozen=True)
class Command:
    """One recognised request: the settings operation, its arguments, what to say."""

    operation: str
    arguments: dict[str, Any]
    say: str


def _any(folded: set[str], stems: tuple[str, ...]) -> bool:
    return any(_has(folded, s) for s in stems)


def _is_question(text: str) -> bool:
    if "?" in text or "¿" in text:
        return True
    words = re.findall(r"\w+", _fold(text))
    return bool(words) and words[0] in _QUESTION


def understand(text: str) -> Command | None:
    """The one clear command in the message, or None. Never guesses."""
    if not text or len(text) > MAX_CHARS:
        return None
    folded = _folded_words(text)
    if not folded or len(folded) > MAX_WORDS or _is_question(text):
        return None
    night = _any(folded, _stems(SETTINGS_TOOL, "set_night_light"))
    dnd = _any(folded, _stems(SETTINGS_TOOL, "set_do_not_disturb"))
    # "Не турбувати", "No molestar", "Do not disturb" carry the negation in their name.
    if folded & _NEGATION and not dnd:
        return None
    if night and dnd:
        return None
    if night or dnd:
        switch = _switch(folded)
        if switch is None:
            return None
        if night:
            return Command(
                "set_night_light", {"enabled": switch}, "night_on" if switch else "night_off"
            )
        return Command("set_do_not_disturb", {"enabled": switch}, "dnd_on" if switch else "dnd_off")
    scheme = _scheme(folded)
    volume = _volume(text, folded)
    if volume is not None:
        if scheme:
            return None  # two settings in one message: the model does both, not half
        return Command("set_volume", {"percent": volume}, "volume")
    if _any(folded, _BACK):
        return None
    muting = (
        "звук" in folded or "звуку" in folded or _any(folded, _stems(SETTINGS_TOOL, "set_mute"))
    )
    if muting and scheme:
        return None
    if "звук" in folded or "звуку" in folded:
        if any(w.startswith("вимкн") for w in folded):
            return Command("set_mute", {"muted": True}, "mute")
        if any(w.startswith(("увімкн", "ввімкн")) for w in folded):
            return Command("set_mute", {"muted": False}, "unmute")
    if _any(folded, _stems(SETTINGS_TOOL, "set_mute")):
        muted = not any(w.startswith(_UNMUTE) for w in folded)
        return Command("set_mute", {"muted": muted}, "mute" if muted else "unmute")
    return Command("set_color_scheme", {"scheme": scheme}, scheme) if scheme else None


def _switch(folded: set[str]) -> bool | None:
    """True for a clear "on", False for a clear "off", None when unclear or both."""
    off = any(_has({w}, s) for w in folded for s in _OFF)
    on = any(_has({w}, s) and not any(_has({w}, o) for o in _OFF) for w in folded for s in _ON)
    if on == off:
        return None
    return on


def _volume(text: str, folded: set[str]) -> int | None:
    if not _any(folded, _VOLUME) or _any(folded, _RELATIVE) or folded & _RELATIVE_WORDS:
        return None
    numbers = _PERCENT.findall(text) or _NUMBER.findall(text)
    if len(numbers) != 1:
        return None
    value = int(numbers[0])
    return value if 0 <= value <= 100 else None


def _scheme(folded: set[str]) -> str | None:
    if not (folded & _THEME) or not _any(folded, _DO):
        return None
    dark, light = _any(folded, _DARK), _any(folded, _LIGHT)
    if dark == light:
        return None
    return "dark" if dark else "light"


def wants(tools: FileTools, text: str) -> bool:
    """Whether this message is one clear settings command the program can do."""
    command = understand(text)
    return command is not None and tools.function_for(SETTINGS_TOOL, command.operation) is not None


SAY: dict[str, dict[str, str]] = {
    "uk": {
        "dark": "Темну тему ввімкнено.",
        "light": "Світлу тему ввімкнено.",
        "mute": "Звук вимкнено.",
        "unmute": "Звук увімкнено.",
        "night_on": "Нічне світло ввімкнено.",
        "night_off": "Нічне світло вимкнено.",
        "dnd_on": "«Не турбувати» ввімкнено.",
        "dnd_off": "«Не турбувати» вимкнено.",
        "volume": "Гучність: {n} %.",
    },
    "en": {
        "dark": "Dark style is on.",
        "light": "Light style is on.",
        "mute": "Sound is muted.",
        "unmute": "Sound is on.",
        "night_on": "Night light is on.",
        "night_off": "Night light is off.",
        "dnd_on": "Do Not Disturb is on.",
        "dnd_off": "Do Not Disturb is off.",
        "volume": "Volume set to {n}%.",
    },
    "es": {
        "dark": "Tema oscuro activado.",
        "light": "Tema claro activado.",
        "mute": "Sonido silenciado.",
        "unmute": "Sonido activado.",
        "night_on": "Luz nocturna activada.",
        "night_off": "Luz nocturna desactivada.",
        "dnd_on": "No molestar activado.",
        "dnd_off": "No molestar desactivado.",
        "volume": "Volumen al {n} %.",
    },
    "pl": {
        "dark": "Włączono ciemny motyw.",
        "light": "Włączono jasny motyw.",
        "mute": "Dźwięk wyciszony.",
        "unmute": "Dźwięk włączony.",
        "night_on": "Światło nocne włączone.",
        "night_off": "Światło nocne wyłączone.",
        "dnd_on": "Nie przeszkadzać włączone.",
        "dnd_off": "Nie przeszkadzać wyłączone.",
        "volume": "Głośność: {n}%.",
    },
    "de": {
        "dark": "Dunkles Design ist an.",
        "light": "Helles Design ist an.",
        "mute": "Ton ist stummgeschaltet.",
        "unmute": "Ton ist an.",
        "night_on": "Nachtlicht ist an.",
        "night_off": "Nachtlicht ist aus.",
        "dnd_on": "Nicht stören ist an.",
        "dnd_off": "Nicht stören ist aus.",
        "volume": "Lautstärke: {n} %.",
    },
    "fr": {
        "dark": "Thème sombre activé.",
        "light": "Thème clair activé.",
        "mute": "Son coupé.",
        "unmute": "Son rétabli.",
        "night_on": "Lumière nocturne activée.",
        "night_off": "Lumière nocturne désactivée.",
        "dnd_on": "Ne pas déranger activé.",
        "dnd_off": "Ne pas déranger désactivé.",
        "volume": "Volume réglé à {n} %.",
    },
    "it": {
        "dark": "Tema scuro attivato.",
        "light": "Tema chiaro attivato.",
        "mute": "Audio disattivato.",
        "unmute": "Audio attivato.",
        "night_on": "Luce notturna attivata.",
        "night_off": "Luce notturna disattivata.",
        "dnd_on": "Non disturbare attivato.",
        "dnd_off": "Non disturbare disattivato.",
        "volume": "Volume impostato al {n}%.",
    },
    "ro": {
        "dark": "Tema întunecată este activă.",
        "light": "Tema luminoasă este activă.",
        "mute": "Sunetul este oprit.",
        "unmute": "Sunetul este pornit.",
        "night_on": "Lumina de noapte este pornită.",
        "night_off": "Lumina de noapte este oprită.",
        "dnd_on": "Nu deranja este activat.",
        "dnd_off": "Nu deranja este dezactivat.",
        "volume": "Volum: {n}%.",
    },
    "cs": {
        "dark": "Tmavý motiv zapnut.",
        "light": "Světlý motiv zapnut.",
        "mute": "Zvuk ztlumen.",
        "unmute": "Zvuk zapnut.",
        "night_on": "Noční světlo zapnuto.",
        "night_off": "Noční světlo vypnuto.",
        "dnd_on": "Nerušit zapnuto.",
        "dnd_off": "Nerušit vypnuto.",
        "volume": "Hlasitost: {n} %.",
    },
    "lt": {
        "dark": "Įjungta tamsi tema.",
        "light": "Įjungta šviesi tema.",
        "mute": "Garsas išjungtas.",
        "unmute": "Garsas įjungtas.",
        "night_on": "Naktinis režimas įjungtas.",
        "night_off": "Naktinis režimas išjungtas.",
        "dnd_on": "„Netrukdyti“ įjungta.",
        "dnd_off": "„Netrukdyti“ išjungta.",
        "volume": "Garsumas: {n} %.",
    },
    "ca": {
        "dark": "Tema fosc activat.",
        "light": "Tema clar activat.",
        "mute": "So silenciat.",
        "unmute": "So activat.",
        "night_on": "Llum nocturna activada.",
        "night_off": "Llum nocturna desactivada.",
        "dnd_on": "No molestar activat.",
        "dnd_off": "No molestar desactivat.",
        "volume": "Volum: {n} %.",
    },
    "gl": {
        "dark": "Tema escuro activado.",
        "light": "Tema claro activado.",
        "mute": "Son silenciado.",
        "unmute": "Son activado.",
        "night_on": "Luz nocturna activada.",
        "night_off": "Luz nocturna desactivada.",
        "dnd_on": "Non molestar activado.",
        "dnd_off": "Non molestar desactivado.",
        "volume": "Volume: {n} %.",
    },
    "eu": {
        "dark": "Gai iluna aktibatuta.",
        "light": "Gai argia aktibatuta.",
        "mute": "Soinua isilarazi da.",
        "unmute": "Soinua aktibatuta.",
        "night_on": "Gaueko argia aktibatuta.",
        "night_off": "Gaueko argia desaktibatuta.",
        "dnd_on": "Ez molestatu aktibatuta.",
        "dnd_off": "Ez molestatu desaktibatuta.",
        "volume": "Bolumena: {n} %.",
    },
    "pt": {
        "dark": "Tema escuro ativado.",
        "light": "Tema claro ativado.",
        "mute": "Som silenciado.",
        "unmute": "Som ativado.",
        "night_on": "Luz noturna ativada.",
        "night_off": "Luz noturna desativada.",
        "dnd_on": "Não incomodar ativado.",
        "dnd_off": "Não incomodar desativado.",
        "volume": "Volume: {n}%.",
    },
}
SAY["ca@valencia"] = SAY["ca"]

# What the person sees in the Sandro window as the reason; other languages show English.
WHY: dict[str, str] = {
    "uk": "Змінити налаштування, про яке ти попросив",
    "en": "Change the setting you asked for",
    "es": "Cambiar el ajuste que has pedido",
}


_ENGLISH = frozenset(
    [
        "the",
        "to",
        "on",
        "off",
        "mute",
        "unmute",
        "dark",
        "light",
        "night",
        "volume",
        "turn",
        "switch",
        "set",
        "mode",
        "theme",
        "sound",
        "disturb",
        "percent",
        "please",
        "make",
        "enable",
        "disable",
    ]
)


def language(text: str, ui_lang: str | None = None) -> str:
    """The language of the answer. A short command has few words to guess from: when it
    has no English word and the guess says English, the interface language is used."""
    lang = mail_flow.language(text)
    if lang == "en" and ui_lang in SAY and ui_lang != "en" and not _folded_words(text) & _ENGLISH:
        lang = ui_lang
    return lang if lang in SAY else "en"


class QuickSettings:
    """Runs one command: a call through Sandro and a fixed sentence."""

    def __init__(
        self,
        tools: FileTools,
        *,
        user_turn: int,
        on_tool: Callable[[ToolOutcome], None] | None = None,
        ui_lang: str | None = None,
        blocked: Callable[[str, str], str | None] | None = None,
        remember_no: Callable[[str, str], None] | None = None,
    ) -> None:
        self.tools = tools
        self.user_turn = user_turn
        self.on_tool = on_tool
        self.ui_lang = ui_lang
        # An earlier "no" in the window holds for a few messages (gloxi.refusals): ``blocked``
        # returns the fixed words to say instead of calling, ``remember_no`` keeps a new "no".
        self.blocked = blocked
        self.remember_no = remember_no

    def run(self, text: str) -> Iterator[str]:
        command = understand(text)
        if command is None:
            return
        name = self.tools.function_for(SETTINGS_TOOL, command.operation)
        if not name:
            return
        lang = language(text, self.ui_lang)
        say = SAY[lang]
        reason = WHY.get(lang, WHY["en"])
        raw = json.dumps({**command.arguments, "reason": reason}, ensure_ascii=False)
        if self.blocked is not None and (told := self.blocked(name, raw)) is not None:
            yield told
            return
        outcome = self.tools.call(name, raw, user_turn=self.user_turn)
        if outcome.code == "denied_user" and self.remember_no is not None:
            self.remember_no(name, raw)
        if self.on_tool:
            self.on_tool(outcome)
        if outcome.status != "done":
            recipe_say = RECIPE_SAY.get(lang, RECIPE_SAY["en"])
            yield _why_not(recipe_say, outcome) or recipe_say["tool_error"]
            return
        yield say[command.say].format(n=command.arguments.get("percent", ""))
