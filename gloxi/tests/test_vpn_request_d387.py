# SPDX-License-Identifier: GPL-3.0-or-later
"""D387: only a whole request to set up a VPN is recognised, in every language."""

from __future__ import annotations

import unicodedata
from gettext import gettext as _
from pathlib import Path

import pytest

from gloxi import i18n, vpn_request

LANGUAGES = [
    "en",
    *sorted(p.name for p in Path(i18n.LOCALE_DIR).iterdir() if (p / "LC_MESSAGES").is_dir()),
]

# Language: typed request, polite request, what is a VPN, is a VPN safe, refusal.
PHRASES = {
    "en": (
        "Set up VPN",
        "Can you set up a VPN?",
        "What is a VPN?",
        "Is a VPN safe?",
        "Do not set up a VPN",
    ),
    "ca": (
        "Configura la VPN",
        "Pots configurar una VPN?",
        "Què és una VPN?",
        "És segura una VPN?",
        "No configuris una VPN",
    ),
    "ca@valencia": (
        "Ajuda'm a configurar una VPN",
        "Podeu configurar una VPN?",
        "Què és una VPN?",
        "Una VPN és segura?",
        "No configures una VPN",
    ),
    "cs": ("Nastav VPN", "Můžeš nastavit VPN?", "Co je VPN?", "Je VPN bezpečná?", "Nenastavuj VPN"),
    "de": (
        "Richte ein VPN ein",
        "Kannst du ein VPN einrichten?",
        "Was ist ein VPN?",
        "Ist ein VPN sicher?",
        "Richte kein VPN ein",
    ),
    "es": (
        "Configúrame una VPN",
        "¿Puedes configurar una VPN?",
        "¿Qué es una VPN?",
        "¿Es segura una VPN?",
        "No configures una VPN",
    ),
    "eu": (
        "VPN bat konfiguratu nahi dut",
        "VPN bat konfiguratu dezakezu?",
        "Zer da VPN bat?",
        "VPN bat segurua al da?",
        "Ez konfiguratu VPN bat",
    ),
    "fr": (
        "Configurez un VPN",
        "Peux-tu configurer un VPN ?",
        "Qu'est-ce qu'un VPN ?",
        "Un VPN est-il sûr ?",
        "Ne configure pas de VPN",
    ),
    "gl": (
        "Quero configurar unha VPN",
        "Podes configurar unha VPN?",
        "Que é unha VPN?",
        "É segura unha VPN?",
        "Non configures unha VPN",
    ),
    "it": (
        "Configurare una VPN",
        "Puoi configurare una VPN?",
        "Che cos'è una VPN?",
        "Una VPN è sicura?",
        "Non configurare una VPN",
    ),
    "lt": (
        "Nustatyk VPN",
        "Ar gali nustatyti VPN?",
        "Kas yra VPN?",
        "Ar VPN saugus?",
        "Nenustatyk VPN",
    ),
    "pl": (
        "Skonfiguruj VPN",
        "Czy możesz skonfigurować VPN?",
        "Co to jest VPN?",
        "Czy VPN jest bezpieczny?",
        "Nie konfiguruj VPN",
    ),
    "pt": (
        "Quero configurar uma VPN",
        "Podes configurar uma VPN?",
        "O que é uma VPN?",
        "Uma VPN é segura?",
        "Não configures uma VPN",
    ),
    "ro": (
        "Vreau să configurez un VPN",
        "Poți configura un VPN?",
        "Ce este un VPN?",
        "Este sigur un VPN?",
        "Nu configura un VPN",
    ),
    "uk": (
        "Налаштуй VPN",
        "Можеш налаштувати VPN?",
        "Що таке VPN?",
        "Чи безпечний VPN?",
        "Не налаштовуй VPN",
    ),
}


@pytest.fixture
def language(monkeypatch):
    def use(lang: str) -> None:
        monkeypatch.setenv("LANGUAGE", lang)
        i18n.setup()

    yield use
    monkeypatch.setenv("LANGUAGE", "en")
    i18n.setup()


def test_every_interface_language_is_covered():
    assert len(LANGUAGES) == 15
    assert set(PHRASES) == set(LANGUAGES) == set(vpn_request._RULES)


@pytest.mark.parametrize("lang", LANGUAGES)
def test_requests_in_each_language_are_recognised(language, lang):
    language(lang)
    button = _(vpn_request.STARTER)
    typed, polite = PHRASES[lang][:2]
    expected = vpn_request.answer(button, lang)
    assert expected and "/vpn" in expected
    assert vpn_request.matched(button, lang) == lang
    for text in (button, button.upper(), "  " + button + "!  ", button + ".", typed, polite):
        assert vpn_request.wants(text), text
        assert vpn_request.answer(text, lang) == expected, text
    language("en")
    for text in (button, typed, polite):
        assert vpn_request.wants(text), (lang, text)


@pytest.mark.parametrize("lang", LANGUAGES)
def test_questions_refusals_quotations_and_longer_texts_do_not_trigger(language, lang):
    language(lang)
    button = _(vpn_request.STARTER)
    questions = PHRASES[lang][2:4]
    examples = [
        *PHRASES[lang][2:],
        *[q.strip(" ¿?") for q in questions],
        "«" + button + "»",
        '"' + button + '"',
        button + "\nExample text pasted by the person.",
        button + ". Example text about another subject.",
        "Example: " + button,
        button + "?",
        "VPN",
        "VPN?",
        "/vpn",
    ]
    for text in examples:
        assert not vpn_request.wants(text), text
        assert vpn_request.answer(text, lang) is None


@pytest.mark.parametrize(
    "text",
    [
        None,
        3,
        [],
        b"Set up a VPN",
        "",
        " ",
        "Set up a VPN" + " " * 200,
        "Set up a VPN" + chr(0),
        "Set up" + chr(10) + "a VPN",
        "Set up" + chr(13) + "a VPN",
        "Set up a " + chr(0x202E) + "VPN",
        "Set up a VP" + chr(0x200B) + "N",
        "Set up" + chr(0x2028) + "a VPN",
        "Set up a VPN??",
        "Set up a VPN!.",
        "Set up backups",
        "Set up a VP",
    ],
)
def test_odd_input_does_not_trigger(text):
    assert not vpn_request.wants(text)
    assert vpn_request.answer(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "Please set up a VPN",
        "Set up a VPN, please.",
        "Gloxi, Налаштуй VPN",
        "Будь ласка, налаштуй VPN!",
        unicodedata.normalize("NFD", "Configurează un VPN"),
        "Set   up" + chr(9) + "a" + chr(0xA0) + "VPN",
        "Set up a VPN" + chr(10),
        "Set up a VPN" + " " * (vpn_request.MAX_LENGTH - len("Set up a VPN")),
    ],
)
def test_polite_forms_and_unicode_forms(text):
    assert vpn_request.wants(text)


def test_length_limit():
    text = "Set up a VPN" + " " * (vpn_request.MAX_LENGTH - len("Set up a VPN") + 1)
    assert len(text) == vpn_request.MAX_LENGTH + 1
    assert not vpn_request.wants(text)


@pytest.mark.parametrize(
    ("lang", "expected"),
    [("es", "es"), ("ca", "ca"), ("ca@valencia", "ca@valencia"), ("de", "ca"), (None, "ca")],
)
def test_shared_phrase_prefers_the_interface_language(lang, expected):
    assert vpn_request.matched("Configurar una VPN", lang) == expected
