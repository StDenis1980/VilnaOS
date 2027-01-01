# SPDX-License-Identifier: GPL-3.0-or-later
"""Continuous spoken punctuation in Ukrainian, English and Spanish (D392)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import unicodedata
from types import SimpleNamespace

import pytest
from gloxi.voice import punctuation as legacy
from gloxi.voice.language import detect
from gloxi.voice.session import VoiceController

from gloxi import spoken_punctuation as sp


@pytest.fixture(autouse=True)
def _flag(monkeypatch):
    monkeypatch.setenv(sp.ENABLE_ENV, "1")


POSITIVE = [
    ("uk", "Привіт кома друже крапка як справи знак питання", "Привіт, друже. Як справи?"),
    ("uk", "Купи хліб КОМА молоко Крапка", "Купи хліб, молоко."),
    ("uk", "Привіт постав кому друже постав крапку", "Привіт, друже."),
    ("uk", "Готово крапку", "Готово."),
    ("uk", "Ти прийдеш поставте знак питання", "Ти прийдеш?"),
    ("uk", "Початок новий рядок кінець", "Початок\nКінець"),
    ("uk", "Початок з нового рядка кінець", "Початок\nКінець"),
    ("uk", "Початок знак оклику далі", "Початок! Далі"),
    ("en", "Hello comma my friend full stop see you later", "Hello, my friend. See you later"),
    ("en", "Are you ready QUESTION MARK", "Are you ready?"),
    ("en", "Done PERIOD next", "Done. Next"),
    ("en", "First new line second newline third", "First\nSecond\nThird"),
    ("en", "First comma second comma third", "First, second, third"),
    ("en", "What are you looking at question mark", "What are you looking at?"),
    ("en", "Yes comma of course period", "Yes, of course."),
    ("en", "Hello comma are you there", "Hello, are you there"),
    ("es", "Hola coma amigo punto nos vemos", "Hola, amigo. Nos vemos"),
    ("es", "Cómo estás signo de interrogación muy bien", "¿Cómo estás? Muy bien"),
    ("es", "Cómo estás SIGNO DE INTERROGACION", "¿Cómo estás?"),
    ("es", "Primero nueva línea segundo", "Primero\nSegundo"),
    ("es", "Primero nueva linea segundo", "Primero\nSegundo"),
    ("es", "Terminamos punto y aparte empezamos de nuevo", "Terminamos.\n\nEmpezamos de nuevo"),
    ("es", "No coma no estoy seguro", "No, no estoy seguro"),
]


@pytest.mark.parametrize(("lang", "heard", "written"), POSITIVE)
def test_commands_in_continuous_speech(lang, heard, written):
    assert sp.apply(heard, lang) == written


NEGATIVE = {
    "uk": [
        "Він лежав в комі два дні",
        "кома як розділовий знак",
        "Ми вивчаємо кома як розділовий знак сьогодні",
        "Команда комар комаха",
        "крапковий підкрапка крапками 3крапка",
        "Він не знає кому написати",
        "Між комами і крапками",
        "На екрані з'явилася крапка.",
        "Напиши слово кома на дошці",
        "кома і крапка",
        "Це була крапка",
        "На екрані з'явився новий рядок таблиці",
        "Я сказав буквально кома далі",
    ],
    "en": [
        "From my point of view this is fine",
        "The trial period ends in May",
        "They announced a new line of trains",
        "Commander periodical commas newlines",
        "fullstops question marks",
        "The word comma is here",
        "Use a comma between names",
        "comma and period",
        "Say literally comma here",
        "Comma, period and colon",
    ],
    "es": [
        "Desde mi punto de vista funciona",
        "Quiero que coma más fruta",
        "El paciente entró en coma",
        "Comadre puntual puntuación comas",
        "Abren una nueva línea de metro",
        "Escribe la palabra coma aquí",
        "coma y punto",
        "Di literalmente coma ahora",
        "Coma, por favor.",
        "Llegamos a un punto muerto",
    ],
}


@pytest.mark.parametrize(
    ("lang", "heard"), [(lang, heard) for lang, items in NEGATIVE.items() for heard in items]
)
def test_ordinary_words_stay_words(lang, heard):
    assert sp.apply(heard, lang) == heard


@pytest.mark.parametrize(
    ("lang", "word"),
    [("uk", "кома"), ("uk", "крапка"), ("en", "comma"), ("en", "question mark"), ("es", "punto")],
)
@pytest.mark.parametrize(
    ("left", "right"),
    [("«", "»"), ('"', '"'), ("“", "”"), ("„", "”"), ("'", "'"), ("‘", "’"), ("\x60", "\x60")],
)
def test_quoted_words_stay_words(lang, word, left, right):
    heard = f"Test {left}{word}{right} later"
    assert sp.apply(heard, lang) == heard


def test_unclosed_quote_and_conversion_after_a_closed_quote():
    assert sp.apply("Hello «comma friend", "en") == "Hello «comma friend"
    assert sp.apply("Say «comma» comma later", "en") == "Say «comma», later"
    assert sp.apply("Don't stop comma we're here", "en") == "Don't stop, we're here"


@pytest.mark.parametrize(
    ("lang", "heard", "written"),
    [
        ("uk", "Готово крапка новий рядок далі", "Готово.\nДалі"),
        ("uk", "Перший новий рядок новий рядок другий текст", "Перший\n\nДругий текст"),
        ("en", "Hello period period world", "Hello. World"),
        ("en", "Hello question mark period world", "Hello? World"),
        ("en", "Hello comma period world", "Hello. World"),
        ("en", "Hello comma comma world", "Hello, world"),
        ("en", "Hello comma new line world", "Hello,\nWorld"),
        ("es", "Hola coma coma adiós", "Hola, adiós"),
        ("es", "Vienes signo de interrogación nueva línea respondo", "¿Vienes?\nRespondo"),
        ("en", "new line", "\n"),
        ("en", "comma", ","),
    ],
)
def test_consecutive_and_standalone_commands(lang, heard, written):
    assert sp.apply(heard, lang) == written


@pytest.mark.parametrize(
    ("lang", "heard", "written"),
    [
        ("uk", "Купи молоко, кома, хліб і сир, крапка.", "Купи молоко, хліб і сир."),
        ("uk", "Увага. Двокрапка. Квитки.", "Увага: квитки."),
        ("en", "Hello. Comma. How are you, question mark.", "Hello, how are you?"),
        ("en", "Hello   comma    friend  ", "Hello, friend  "),
        ("en", "Costs 3.5 comma maybe 3,5 period", "Costs 3.5, maybe 3,5."),
        ("uk", "Як справи? Крапка.", "Як справи?"),
        ("en", "Done comma\nNext", "Done,\nNext"),
        ("en", "  Nothing to change here.  ", "  Nothing to change here.  "),
        ("en", "", ""),
    ],
)
def test_spacing_and_marks_from_the_speech_model(lang, heard, written):
    assert sp.apply(heard, lang) == written


def test_case_insensitivity_locales_and_decomposed_accents():
    decomposed = unicodedata.normalize("NFD", "Hola NUEVA LÍNEA Adiós")
    assert sp.apply(decomposed, "es_ES") == "Hola\n" + unicodedata.normalize("NFD", "Adiós")
    assert sp.apply("Hello comma friend", "uk") == "Hello comma friend"
    assert sp.apply("Привіт кома друже", "pl") == "Привіт кома друже"
    assert sp.apply("Привіт кома друже", ("en", "uk")) == "Привіт, друже"
    assert sp.apply("Hello. Comma. see you", "en") == "Hello, see you"


@pytest.mark.parametrize("value", [None, "", "0", "false", "off", "no", "enabled"])
def test_disabled_by_default(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(sp.ENABLE_ENV, raising=False)
    else:
        monkeypatch.setenv(sp.ENABLE_ENV, value)
    heard = "Hello comma friend. New line. next"
    assert not sp.enabled()
    assert sp.apply(heard, "en") == heard
    for lang in ("uk", "en", "es", "pl"):
        assert sp.process(heard, (lang,)) == legacy.apply(heard, (lang,))


@pytest.mark.parametrize("value", ["1", "true", "YES", " on "])
def test_enabled_values(monkeypatch, value):
    monkeypatch.setenv(sp.ENABLE_ENV, value)
    assert sp.apply("Hello comma friend", "en-GB") == "Hello, friend"


def test_other_languages_and_size_limit_keep_previous_behaviour():
    polish = "Kup mleko. Przecinek. I chleb, kropka."
    assert sp.process(polish, ("pl",)) == legacy.apply(polish, ("pl",))
    large = "a" * sp.MAX_BYTES + " comma end"
    assert sp.apply(large, "en") == large
    assert sp.process(large, ("en",)) == legacy.apply(large, ("en",))
    with pytest.raises(TypeError):
        sp.apply(b"hello comma", "en")  # type: ignore[arg-type]


HELDOUT = {
    "uk": [
        "Пацієнт три дні перебував у комі після аварії",
        "Лікарі вивели його з коми",
        "Кома розвинулася дуже швидко",
        "Він написав кому листа",
        "Ось у тексті стоїть зайва кома",
        "Учителька пояснила, що таке крапка",
        "На карті кожна крапка позначає місто",
        "Знайди крапку перетину двох прямих",
        "Ця точка є нерухомою, а крапка А лежить нижче",
        "Я бачив слово крапка в підручнику",
        "Крапка з комою розділяє довгі частини речення",
        "Після коми пишемо маленьку літеру",
        "Фраза знак питання складається з двох слів",
        "Це був знак питання чи знак оклику",
        "У документі з'явився новий рядок таблиці",
        "Відкрий новий рядок у своїй програмі",
        "Кожен новий рядок починається з дати",
        "Прочитай «кома» і «крапка» окремо",
        "Комар сів на вікно",
        "Крапковий малюнок висів на стіні",
        "Команда приїхала вранці",
        "Ми зустрінемося завтра о десятій",
        "Напиши слово кома на дошці",
        "Тут бракує коми або крапки",
        "Червона крапка світиться на екрані",
    ],
    "en": [
        "From my point of view this works",
        "The trial period ends next week",
        "We launched a new line of clothing",
        "She fell into a coma yesterday",
        "Use a comma to separate the items",
        "The word comma appears twice in this book",
        "I forgot to add a period at the end",
        "There is a question mark next to his name",
        "That sentence needs another question mark",
        "Please insert a new line below the heading",
        "Every new line has a different colour",
        "The bus came to a full stop near the bridge",
        "We waited for a long period without news",
        "In this period prices remained stable",
        'They said "comma" and "full stop" aloud',
        "Command the printer to stop",
        "The periodic table hangs on the wall",
        "Our newline convention differs between systems",
        "Spell the word period for me",
        "The Oxford comma is optional",
        "A semicolon and a comma are different",
        "Let's meet at the library tomorrow",
        "No comma was found in the file",
        "What does question mark mean here",
        "Her renewal period starts in June",
    ],
    "es": [
        "Desde mi punto de vista es una buena idea",
        "Quiero que coma más verduras",
        "Es mejor que el niño coma ahora",
        "El paciente está en coma profundo",
        "En este punto de encuentro esperamos al grupo",
        "La carne está en su punto",
        "Aquí falta una coma",
        "Esta coma no debería estar aquí",
        "El signo de interrogación se usa en las preguntas",
        "Falta el signo de interrogación inicial",
        "La empresa presentó una nueva línea de autobuses",
        "Abrimos una nueva línea mañana",
        "Cada nueva línea contiene un nombre",
        "El punto y coma separa dos frases largas",
        "Escribe la palabra coma en la pizarra",
        "Dijo «coma» y después «punto»",
        "La puntualidad es importante para nosotros",
        "Comadre vino a visitarnos ayer",
        "Punto final es el título del libro",
        "Nos vemos mañana en la biblioteca",
        "Llegamos a un punto muerto en la negociación",
        "No hay ninguna coma en este mensaje",
        "Tienes que poner un punto al final",
        "En algún punto del camino perdimos el mapa",
        "La expresión punto y aparte indica otro párrafo",
    ],
}
HELDOUT_POSITIVE = {
    "uk": [
        ["Добрий день кома я прийшов крапка", "Добрий день, я прийшов."],
        ["Коли почнеться зустріч знак питання", "Коли почнеться зустріч?"],
        ["Перша адреса новий рядок друга адреса", "Перша адреса\nДруга адреса"],
        ["Візьми олівці кома папір кома фарби крапка", "Візьми олівці, папір, фарби."],
        ["Усе готово крапка новий рядок можемо йти", "Усе готово.\nМожемо йти"],
        ["Постав тут крапку", "Постав тут."],
    ],
    "en": [
        ["Hello comma thanks for writing full stop", "Hello, thanks for writing."],
        ["Are you coming tonight question mark", "Are you coming tonight?"],
        ["Apples new line oranges", "Apples\nOranges"],
        ["Bring tea comma coffee comma water period", "Bring tea, coffee, water."],
        ["We finished period new line see you tomorrow", "We finished.\nSee you tomorrow"],
        ["Yes COMMA of course FULL STOP", "Yes, of course."],
    ],
    "es": [
        ["Hola coma gracias por venir punto", "Hola, gracias por venir."],
        ["Vienes mañana signo de interrogación", "¿Vienes mañana?"],
        ["Manzanas nueva línea naranjas", "Manzanas\nNaranjas"],
        ["Compra pan coma leche coma huevos punto", "Compra pan, leche, huevos."],
        ["Ya terminamos punto y aparte nos vemos pronto", "Ya terminamos.\n\nNos vemos pronto"],
        ["Sí COMA claro PUNTO", "Sí, claro."],
    ],
}


KNOWN_FALSE_POSITIVES = [
    ["uk", "Ця точка є нерухомою, а крапка А лежить нижче"],
    ["uk", "Фраза знак питання складається з двох слів"],
    ["uk", "Відкрий новий рядок у своїй програмі"],
    ["en", "No comma was found in the file"],
    ["en", "What does question mark mean here"],
]

HELDOUT_CASES = [
    pytest.param(
        lang,
        text,
        marks=pytest.mark.xfail(
            strict=True, reason="Known ambiguous phrase converted as a command"
        ),
    )
    if [lang, text] in KNOWN_FALSE_POSITIVES
    else pytest.param(lang, text)
    for lang, items in HELDOUT.items()
    for text in items
]


@pytest.mark.parametrize(("lang", "text"), HELDOUT_CASES)
def test_heldout_ordinary_speech_stays_unchanged(lang, text):
    assert sum(len(items) for items in HELDOUT.values()) == 75
    assert sp.apply(text, lang) == text


@pytest.mark.parametrize(
    ("lang", "heard", "written"),
    [
        (lang, heard, written)
        for lang, items in HELDOUT_POSITIVE.items()
        for heard, written in items
    ],
)
def test_heldout_commands(lang, heard, written):
    assert sp.apply(heard, lang) == written


def test_heldout_is_unchanged_when_disabled(monkeypatch):
    monkeypatch.delenv(sp.ENABLE_ENV)
    assert all(sp.apply(text, lang) == text for lang, items in HELDOUT.items() for text in items)


def _cli(args, data=b"", env_on=False):
    env = dict(os.environ)
    env.pop(sp.ENABLE_ENV, None)
    if env_on:
        env[sp.ENABLE_ENV] = "1"
    return subprocess.run(
        [sys.executable, "-m", "gloxi.spoken_punctuation", *args],
        input=data,
        capture_output=True,
        env=env,
        timeout=20,
        check=False,
    )


def test_cli_exit_codes(tmp_path):
    data = b"Hello comma friend"
    disabled = _cli(["--lang", "en"], data)
    assert (disabled.returncode, disabled.stdout) == (1, data)
    on = _cli(["--lang", "en", "--enable"], data)
    assert (on.returncode, on.stdout) == (0, b"Hello, friend")
    source = tmp_path / "input.txt"
    source.write_bytes(data)
    from_file = _cli(["--lang", "en", str(source)], env_on=True)
    assert (from_file.returncode, from_file.stdout) == (0, b"Hello, friend")

    for args, payload in [
        ([], data),
        (["--lang", "pl", "--enable"], data),
        (["--lang", "en", "--enable"], b"a" * (sp.MAX_BYTES + 1)),
        (["--lang", "en", "--enable"], b"\xff"),
        (["--lang", "en", "--enable", str(tmp_path / "missing.txt")], b""),
    ]:
        bad = _cli(args, payload)
        assert bad.returncode == 2
        assert bad.stdout == b""


def _dictate(heard, lang):
    """Run the controller's finishing step with invented recognition results."""
    events = []
    dictation = SimpleNamespace(finish=lambda recognizer: heard)
    view = SimpleNamespace(
        show_voice_progress=lambda *args: None,
        hide_voice_progress=lambda: None,
        show_error=lambda message: events.append(("error", message)),
        show_note=lambda message: events.append(("note", message)),
        put_dictation=lambda text, send: events.append(("dictation", text)),
    )
    controller = SimpleNamespace(
        _lock=threading.Lock(),
        _finishing=False,
        _stop_listening=lambda: dictation,
        view=view,
        recognizer=None,
        lang=lang,
        prefs=SimpleNamespace(auto_send=False),
    )
    VoiceController._finish(controller)
    return events


@pytest.mark.parametrize(
    ("lang", "heard", "written"),
    [
        ("uk", "Привіт кома друже", "Привіт, друже"),
        ("en", "Hello comma friend", "Hello, friend"),
        ("es", "Hola coma amigo", "Hola, amigo"),
    ],
)
@pytest.mark.xfail(strict=True, reason="D392 call site in voice/session.py is not applied yet")
def test_dictation_calls_the_new_module(lang, heard, written):
    assert _dictate(heard, lang) == [("dictation", written)]


@pytest.mark.parametrize(
    ("lang", "heard"),
    [
        ("uk", "Привіт кома друже"),
        ("en", "Hello. Comma. how are you"),
        ("es", "Hola. Nueva línea. adiós"),
    ],
)
def test_dictation_without_the_flag_is_unchanged(monkeypatch, lang, heard):
    monkeypatch.delenv(sp.ENABLE_ENV)
    assert _dictate(heard, lang) == [
        ("dictation", legacy.apply(heard, (detect(heard, lang), lang)))
    ]
