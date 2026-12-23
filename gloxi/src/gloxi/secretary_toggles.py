# SPDX-License-Identifier: GPL-3.0-or-later
"""Words and fixed sentences of the switches, the text size and "roll back to the last one".

Four dialogs the model got wrong in the bench (issue #700): Do Not Disturb, night light,
larger or smaller text, and going back to the newest saved system state after its list was
shown. ``gloxi.secretary`` makes the calls itself and answers in fixed sentences.

A message is taken only when it names the thing and what to do with it, or, as a follow-up,
has nothing but that verb and small words ("now turn it off"): "turn off Wi-Fi" after
Do Not Disturb stays with the model. Stems are folded when the module is imported.
"""

from __future__ import annotations

import re

from gloxi.tools import _fold


def _folded(stems: str) -> tuple[str, ...]:
    return tuple(_fold(stem) for stem in stems.split())


_DND = re.compile(
    "|".join(
        _fold(p)
        for p in (
            r"do not disturb", r"\bdnd\b", r"не турбува", r"no molest", r"non molest",
            r"nie przeszkadza", r"netrukdy", r"nicht stören", r"ne pas déranger",
            r"non disturb", r"nu deranj", r"neruši", r"nerusit", r"ez molestatu",
            r"não (incomod|perturb)",
        )
    )
)  # fmt: skip
NIGHT = _folded(
    "night ніч нічн noche noct nocn nuit notte notturn noapte noční nakt nit$ gau noite noturn "
    "nacht"
)
GLOW = _folded(
    "light світл підсвіч освітл luz światł apšviet švies licht éclairage lumièr luce lumin "
    "světl llum argi"
)
ON = _folded(
    "увімк включ on$ enable activ ativ włącz įjunk ein$ an$ einschalt aktivier attiv accendi "
    "allume zapn encend enciend piztu aktibatu liga$ ligar$ porn"
)
OFF = _folded(
    "вимк off$ disable desactiv desativ deactiv apag wyłącz išjunk aus$ ausschalt deaktivier "
    "désactiv étein disattiv spegn dezactiv opreș vypn itzali desaktibatu deslig"
)
TEXT = _folded(
    "текст шрифт text testo font fuente letra schrift caract police$ tekst pism písm czcionk "
    "šrift lletr testu hizki"
)
BIGGER = _folded(
    "збільш більш larg bigger increas grand agrand augment aument amplia powiększ więks groß "
    "größ vergröß ingrand mare$ măre mărim zvětš větš padidin padidėk didesn gran$ maior handi"
)
SMALLER = _folded(
    "зменш менш дрібн smaller decreas reduc reduz pequeñ pomniejsz zmniejsz mniejsz klein "
    "verklein petit rédui rapetiss riduc piccol mic$ mică$ micșor zmenš menší sumažin mažesn "
    "menor txiki diminu"
)
# Small words a follow-up may carry beside the verb.
FILLER = frozenset(
    _folded(
        "turn it them now then and the please make switch a bit even more still "
        "тепер а його її це ще трохи будь ласка зроби постав "
        "ahora la lo ya y por favor aún más poco un haz hazlo ponlo "
        "teraz je go już i proszę jeszcze trochę zrób ustaw "
        "jetzt es wieder mach schalte noch etwas bitte und "
        "maintenant le les encore plus peu et fais s'il te plaît "
        "ora adesso ancora di più po e fallo "
        "acum mai și pune "
        "teď ho ji ještě trochu udělej a "
        "dabar jį ją dar truputį padaryk ir "
        "ara encara més una mica fes-ho fes i "
        "agora aínda máis un pouco fai e "
        "orain oraindik pixka bat egin eta "
        "ainda mais pouco faz"
    )
)
# "How do I turn on night light?" is a question, and a time or a number is a schedule.
HOW = _folded("how$ як$ cómo como$ jak$ kaip$ wie$ comment$ come$ cum$ nola$ why$ чому")


def _any(folded: set[str], stems: tuple[str, ...]) -> bool:
    return any(
        word == stem[:-1] if stem.endswith("$") else word.startswith(stem)
        for word in folded
        for stem in stems
    )


def _only(folded: set[str], *stems: tuple[str, ...]) -> bool:
    """Nothing in the message but these verbs and small words."""
    return all(word in FILLER or any(_any({word}, s) for s in stems) for word in folded)


def switch_on(folded: set[str]) -> bool | None:
    """True for "turn on", False for "turn off", None when neither or both are said."""
    on, off = _any(folded, ON), _any(folded, OFF)
    return None if on == off else on


def larger(folded: set[str]) -> bool | None:
    up, down = _any(folded, BIGGER), _any(folded, SMALLER)
    return None if up == down else up


def named_switch(text: str, folded: set[str]) -> str | None:
    """``dnd`` or ``night`` when the message names that switch and says on or off."""
    if switch_on(folded) is None or _any(folded, HOW) or any(c.isdigit() for c in text):
        return None
    if _DND.search(_fold(text)):
        return "dnd"
    if "nachtlicht" in folded or (_any(folded, NIGHT) and _any(folded, GLOW)):
        return "night"
    return None


def names_text_size(text: str, folded: set[str]) -> bool:
    if larger(folded) is None or _any(folded, HOW) or any(c.isdigit() for c in text):
        return False
    return _any(folded, TEXT)


def switch_follow_up(folded: set[str]) -> bool:
    return switch_on(folded) is not None and _only(folded, ON, OFF)


def size_follow_up(folded: set[str]) -> bool:
    return larger(folded) is not None and _only(folded, BIGGER, SMALLER)


_KEYS = ("dnd_on", "dnd_off", "night_on", "night_off", "text_size", "text_limit")

_TEXTS: dict[str, tuple[str, ...]] = {
    "uk": (
        "Режим «Не турбувати» увімкнено.", "Режим «Не турбувати» вимкнено.",
        "Нічне світло увімкнено.", "Нічне світло вимкнено.",
        "Розмір тексту тепер {percent} %.", "Далі вже нікуди: розмір тексту {percent} %.",
    ),
    "en": (
        "Do Not Disturb is on.", "Do Not Disturb is off.",
        "Night light is on.", "Night light is off.",
        "The text size is now {percent}%.", "It cannot go further: the text size is {percent}%.",
    ),
    "es": (
        "No molestar está activado.", "No molestar está desactivado.",
        "La luz nocturna está activada.", "La luz nocturna está desactivada.",
        "El tamaño del texto es ahora {percent} %.",
        "No se puede más: el tamaño del texto es {percent} %.",
    ),
    "pl": (
        "Tryb „Nie przeszkadzać” jest włączony.", "Tryb „Nie przeszkadzać” jest wyłączony.",
        "Światło nocne jest włączone.", "Światło nocne jest wyłączone.",
        "Rozmiar tekstu to teraz {percent}%.", "Dalej się nie da: rozmiar tekstu to {percent}%.",
    ),
    "de": (
        "„Nicht stören“ ist an.", "„Nicht stören“ ist aus.",
        "Das Nachtlicht ist an.", "Das Nachtlicht ist aus.",
        "Die Textgröße ist jetzt {percent} %.", "Weiter geht es nicht: Textgröße {percent} %.",
    ),
    "fr": (
        "« Ne pas déranger » est activé.", "« Ne pas déranger » est désactivé.",
        "L'éclairage nocturne est activé.", "L'éclairage nocturne est désactivé.",
        "La taille du texte est maintenant de {percent} %.",
        "Impossible d'aller plus loin : la taille du texte est de {percent} %.",
    ),
    "it": (
        "«Non disturbare» è attivo.", "«Non disturbare» è disattivato.",
        "La luce notturna è attiva.", "La luce notturna è disattivata.",
        "La dimensione del testo è ora {percent} %.",
        "Non si può andare oltre: la dimensione del testo è {percent} %.",
    ),
    "ro": (
        "„Nu deranja” este activat.", "„Nu deranja” este dezactivat.",
        "Lumina de noapte este activată.", "Lumina de noapte este dezactivată.",
        "Dimensiunea textului este acum {percent} %.",
        "Nu se poate mai mult: dimensiunea textului este {percent} %.",
    ),
    "cs": (
        "Režim Nerušit je zapnutý.", "Režim Nerušit je vypnutý.",
        "Noční světlo je zapnuté.", "Noční světlo je vypnuté.",
        "Velikost textu je nyní {percent} %.", "Dál už to nejde: velikost textu je {percent} %.",
    ),
    "lt": (
        "Režimas „Netrukdyti“ įjungtas.", "Režimas „Netrukdyti“ išjungtas.",
        "Naktinis apšvietimas įjungtas.", "Naktinis apšvietimas išjungtas.",
        "Teksto dydis dabar {percent} %.", "Daugiau nebegalima: teksto dydis {percent} %.",
    ),
    "ca": (
        "No molestar està activat.", "No molestar està desactivat.",
        "La llum nocturna està activada.", "La llum nocturna està desactivada.",
        "La mida del text ara és del {percent} %.",
        "No es pot anar més enllà: la mida del text és del {percent} %.",
    ),
    "gl": (
        "Non molestar está activado.", "Non molestar está desactivado.",
        "A luz nocturna está activada.", "A luz nocturna está desactivada.",
        "O tamaño do texto é agora do {percent} %.",
        "Non se pode máis: o tamaño do texto é do {percent} %.",
    ),
    "eu": (
        "Ez molestatu modua aktibatuta dago.", "Ez molestatu modua desaktibatuta dago.",
        "Gaueko argia aktibatuta dago.", "Gaueko argia desaktibatuta dago.",
        "Testuaren tamaina % {percent} da orain.",
        "Ezin da gehiago: testuaren tamaina % {percent} da.",
    ),
    "pt": (
        "Não incomodar está ativado.", "Não incomodar está desativado.",
        "A luz noturna está ativada.", "A luz noturna está desativada.",
        "O tamanho do texto é agora {percent} %.",
        "Não dá para ir mais longe: o tamanho do texto é {percent} %.",
    ),
}  # fmt: skip

SAY: dict[str, dict[str, str]] = {
    lang: dict(zip(_KEYS, row, strict=True)) for lang, row in _TEXTS.items()
}
SAY["ca@valencia"] = SAY["ca"]

# See ``secretary_settings.HINT_WORDS``.
HINT_WORDS = {
    "uk": "не турбувати нічне світло текст більше тепер вимкни відкоти останнього",
    "en": "do not disturb night light text larger even now",
    "es": "activa la no molestar luz nocturna texto más grande aún desactívalo "
    "apágala vuelve última",
    "pl": "nie przeszkadzać światło nocne powiększ tekst jeszcze większy teraz wyłącz "
    "wróć ostatniego",
    "de": "nicht stören nachtlicht text größer noch jetzt",
    "fr": "ne pas déranger éclairage nocturne texte plus grand encore maintenant",
    "it": "non disturbare luce notturna testo più grande ancora adesso",
    "ro": "nu deranja lumina de noapte textul mai mare acum",
    "cs": "nerušit noční světlo text větší ještě teď",
    "lt": "netrukdyti naktinį apšvietimą tekstą padidink dar didesnį dabar išjunk",
    "ca": "no molesteu llum nocturna text més gran encara ara",
    "gl": "non molestar luz nocturna texto máis grande aínda agora",
    "eu": "ez molestatu gaueko argia testua handiago orain",
    "pt": "não incomodar luz noturna texto maior ainda agora",
}
