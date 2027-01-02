# SPDX-License-Identifier: GPL-3.0-or-later
"""Recognise a request to set up a VPN, as the button of the empty panel makes it.

Only a message that is entirely one of the known requests counts. Questions about
VPNs, refusals, quotations and longer texts are left to the usual conversation.
The window and the terminal send such a request to the same talk as /vpn.
"""

from __future__ import annotations

import gettext
import re
import unicodedata
from functools import lru_cache

from gloxi import i18n

STARTER = "Set up a VPN"
MAX_LENGTH = 200

# Language: direct requests beside the button's own words, polite questions,
# polite endings, answer of a conversation that cannot open the VPN talk.
_RULES: dict[str, tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], str]] = {
    "en": (
        (
            "set up vpn",
            "set up the vpn",
            "setup a vpn",
            "configure a vpn",
            "install a vpn",
            "i want to set up a vpn",
            "help me set up a vpn",
        ),
        ("can you set up a vpn", "could you set up a vpn"),
        ("please",),
        "To set up, connect or disconnect a VPN, type /vpn.",
    ),
    "ca": (
        (
            "configura una vpn",
            "configura la vpn",
            "instal·la una vpn",
            "vull configurar una vpn",
            "ajuda'm a configurar una vpn",
            "ajudeu-me a configurar una vpn",
        ),
        ("pots configurar una vpn", "podeu configurar una vpn"),
        ("si us plau", "per favor"),
        "Per configurar, connectar o desconnectar una VPN, escriviu /vpn.",
    ),
    "ca@valencia": (
        (
            "configura una vpn",
            "configura la vpn",
            "instal·la una vpn",
            "vull configurar una vpn",
            "ajuda'm a configurar una vpn",
            "ajudeu-me a configurar una vpn",
        ),
        ("pots configurar una vpn", "podeu configurar una vpn"),
        ("per favor", "si us plau"),
        "Per a configurar, connectar o desconnectar una VPN, escriviu /vpn.",
    ),
    "cs": (
        (
            "nastav vpn",
            "nastavte vpn",
            "nastav mi vpn",
            "nastavte mi vpn",
            "chci nastavit vpn",
            "pomoz mi nastavit vpn",
            "pomozte mi nastavit vpn",
        ),
        ("můžeš nastavit vpn", "můžete nastavit vpn"),
        ("prosím",),
        "Chcete-li nastavit, připojit nebo odpojit VPN, napište /vpn.",
    ),
    "de": (
        (
            "ein vpn einrichten",
            "richte ein vpn ein",
            "richten sie ein vpn ein",
            "richte mir ein vpn ein",
            "vpn konfigurieren",
            "hilf mir ein vpn einzurichten",
            "hilf mir, ein vpn einzurichten",
        ),
        ("kannst du ein vpn einrichten", "können sie ein vpn einrichten"),
        ("bitte",),
        "Geben Sie /vpn ein, um ein VPN einzurichten, zu verbinden oder zu trennen.",
    ),
    "es": (
        (
            "configura una vpn",
            "configúrame una vpn",
            "instala una vpn",
            "quiero configurar una vpn",
            "ayúdame a configurar una vpn",
        ),
        ("puedes configurar una vpn", "podrías configurar una vpn"),
        ("por favor",),
        "Para configurar, conectar o desconectar una VPN, escribe /vpn.",
    ),
    "eu": (
        (
            "konfiguratu vpn bat",
            "vpn bat konfiguratu nahi dut",
            "vpn-a konfiguratu",
            "vpn bat instalatu",
            "lagundu vpn bat konfiguratzen",
        ),
        ("vpn bat konfiguratu dezakezu",),
        ("mesedez",),
        "VPN bat konfiguratzeko, konektatzeko edo deskonektatzeko, idatzi /vpn.",
    ),
    "fr": (
        (
            "configure un vpn",
            "configurez un vpn",
            "installer un vpn",
            "installe un vpn",
            "je veux configurer un vpn",
            "aide-moi à configurer un vpn",
            "aidez-moi à configurer un vpn",
        ),
        ("peux-tu configurer un vpn", "pouvez-vous configurer un vpn"),
        ("s'il vous plaît", "s'il te plaît"),
        "Pour configurer, connecter ou déconnecter un VPN, tapez /vpn.",
    ),
    "gl": (
        (
            "configura unha vpn",
            "instala unha vpn",
            "quero configurar unha vpn",
            "axúdame a configurar unha vpn",
        ),
        ("podes configurar unha vpn",),
        ("por favor",),
        "Para configurar, conectar ou desconectar unha VPN, escribe /vpn.",
    ),
    "it": (
        (
            "configurare una vpn",
            "configurami una vpn",
            "installa una vpn",
            "voglio configurare una vpn",
            "aiutami a configurare una vpn",
        ),
        ("puoi configurare una vpn", "potresti configurare una vpn"),
        ("per favore", "per piacere"),
        "Per configurare, connettere o disconnettere una VPN, scrivi /vpn.",
    ),
    "lt": (
        (
            "nustatyk vpn",
            "nustatykite vpn",
            "sukonfigūruoti vpn",
            "įdiegti vpn",
            "noriu nustatyti vpn",
            "padėk man nustatyti vpn",
            "padėkite nustatyti vpn",
        ),
        ("ar gali nustatyti vpn", "ar galite nustatyti vpn"),
        ("prašau",),
        "Norėdami nustatyti, prijungti arba atjungti VPN, įveskite /vpn.",
    ),
    "pl": (
        (
            "skonfiguruj vpn",
            "ustaw vpn",
            "ustawić vpn",
            "zainstaluj vpn",
            "chcę skonfigurować vpn",
            "pomóż mi skonfigurować vpn",
        ),
        ("czy możesz skonfigurować vpn", "możesz skonfigurować vpn"),
        ("proszę",),
        "Aby skonfigurować, połączyć lub rozłączyć VPN, wpisz /vpn.",
    ),
    "pt": (
        (
            "configure uma vpn",
            "configura uma vpn",
            "instalar uma vpn",
            "quero configurar uma vpn",
            "ajuda-me a configurar uma vpn",
            "ajude-me a configurar uma vpn",
        ),
        ("podes configurar uma vpn", "pode configurar uma vpn"),
        ("por favor",),
        "Para configurar, ligar ou desligar uma VPN, escreva /vpn.",
    ),
    "ro": (
        (
            "configurează vpn",
            "configurează vpn-ul",
            "configurați un vpn",
            "vreau să configurez un vpn",
            "ajută-mă să configurez un vpn",
        ),
        ("poți configura un vpn", "puteți configura un vpn"),
        ("te rog", "vă rog"),
        "Pentru a configura, conecta sau deconecta un VPN, introduceți /vpn.",
    ),
    "uk": (
        (
            "налаштуй vpn",
            "налаштуйте vpn",
            "налаштуй мені vpn",
            "налаштуйте мені vpn",
            "встанови vpn",
            "встановити vpn",
            "хочу налаштувати vpn",
            "я хочу налаштувати vpn",
            "допоможи налаштувати vpn",
            "допоможіть налаштувати vpn",
        ),
        ("можеш налаштувати vpn", "можете налаштувати vpn"),
        ("будь ласка",),
        "Щоб налаштувати, під'єднати або від'єднати VPN, введіть /vpn.",
    ),
}

_SPACES = re.compile(r"[ \t\u00a0\u202f]+")


def _normal(text: str) -> str:
    value = unicodedata.normalize("NFC", text).casefold().replace("’", "'")
    return _SPACES.sub(" ", value).strip()


@lru_cache(maxsize=1)
def _index() -> tuple[dict[str, tuple[str, ...]], dict[str, tuple[str, ...]]]:
    direct: dict[str, list[str]] = {}
    asking: dict[str, list[str]] = {}
    for lang, (extra, questions, polite, _hint) in _RULES.items():
        if lang == "en":
            shown = STARTER
        else:
            catalogue = gettext.translation(
                i18n.DOMAIN, str(i18n.LOCALE_DIR), languages=[lang], fallback=True
            )
            shown = catalogue.gettext(STARTER)
        prefixes = ["", "gloxi, ", "gloxi "]
        suffixes = [""]
        for word in polite:
            prefixes += [word + " ", word + ", "]
            suffixes += [" " + word, ", " + word]
        for table, phrases in ((direct, (shown, *extra)), (asking, questions)):
            for phrase in phrases:
                for prefix in prefixes:
                    for suffix in suffixes:
                        langs = table.setdefault(_normal(prefix + phrase + suffix), [])
                        if lang not in langs:
                            langs.append(lang)
    return (
        {key: tuple(value) for key, value in direct.items()},
        {key: tuple(value) for key, value in asking.items()},
    )


def matched(text: object, ui_lang: str | None = None) -> str | None:
    """The language of the request when the whole message asks to set up a VPN."""
    if not isinstance(text, str) or len(text) > MAX_LENGTH:
        return None
    value = text.strip()
    if not value or "vpn" not in value.casefold():
        return None
    # A message of several lines is not the button's request.
    if any(ch != "\t" and unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in value):
        return None
    value = _normal(value)
    direct, asking = _index()
    langs = direct.get(value) or asking.get(value)
    if langs is None:
        if value.endswith((".", "!")):
            base = value[:-1].rstrip()
            langs = direct.get(base) or asking.get(base)
        elif value.endswith("?"):
            base = value[:-1].rstrip().removeprefix("¿")
            langs = asking.get(base)
    if not langs:
        return None
    if ui_lang:
        if ui_lang in langs:
            return ui_lang
        short = ui_lang.split("@")[0]
        if short in langs:
            return short
    return langs[0]


def wants(text: object) -> bool:
    return matched(text) is not None


def answer(text: object, ui_lang: str | None = None) -> str | None:
    """Fixed answer of a conversation that cannot open the VPN talk itself."""
    lang = matched(text, ui_lang)
    return _RULES[lang][3] if lang else None
