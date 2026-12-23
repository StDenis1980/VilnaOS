# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi import helpdocs, lang_hint
from gloxi.chat import extras


@pytest.mark.parametrize(
    ("raw", "lang"),
    [
        ("ca_ES.UTF-8@valencia", "ca@valencia"),
        ("ca_ES.UTF-8", "ca"),
        ("pt_BR.UTF-8", "pt"),
        ("uk_UA.UTF-8", "uk"),
        ("en", "en"),
        ("gl:es:en", "gl"),
        ("ru_RU.UTF-8", None),  # not one of Gloxi's languages
        ("C", None),
        ("", None),
    ],
)
def test_locale_names_become_gloxi_languages(raw, lang):
    assert lang_hint.normalise(raw) == lang


def test_the_first_locale_variable_that_names_a_gloxi_language_wins():
    env = {"LANGUAGE": "", "LC_ALL": "C", "LC_MESSAGES": "eu_ES.UTF-8", "LANG": "en_US.UTF-8"}
    assert lang_hint.ui_language(env) == "eu"
    assert lang_hint.ui_language({}) is None


@pytest.mark.parametrize(
    ("guessed", "ui", "chosen"),
    [
        ("es", "ca", "ca"),  # look-alikes: the interface knows better
        ("es", "gl", "gl"),
        ("pt", "gl", "gl"),
        ("pl", "cs", "cs"),
        ("ca", "ca@valencia", "ca@valencia"),
        ("en", "uk", "en"),  # the person wrote in another language on purpose
        ("de", "es", "de"),
        (None, "lt", "lt"),
        ("fr", None, "fr"),
        (None, None, None),
    ],
)
def test_a_likely_mix_up_gives_way_to_the_interface_language(guessed, ui, chosen):
    assert lang_hint.choose(guessed, ui) == chosen


def test_every_language_gets_its_own_reminder():
    hints = {lang: lang_hint.hint(lang) for lang in lang_hint.LANGUAGE_NAMES}
    assert all(hints.values())
    assert len(set(hints.values())) == len(hints)
    for lang, text in hints.items():
        assert lang_hint.LANGUAGE_NAMES[lang] in text
    assert lang_hint.hint("ru") is None
    assert lang_hint.hint(None) is None


UK_TRACEBACK = """Що означає ця помилка і як її виправити? Коротко.

Traceback (most recent call last):
  File "contacts.py", line 12, in <module>
    print(person["email"])
KeyError: 'email'"""


def test_pasted_error_output_does_not_decide_the_language():
    # iapc 14.12: the whole text was guessed as German, and four models of four
    # answered a Ukrainian question in German.
    from gloxi.chat import extras

    added = extras(UK_TRACEBACK, help_mode="inline", language_hint="inline")
    assert lang_hint.hint("uk") in added
    assert "German" not in added


def test_a_message_that_is_only_code_is_still_guessed_from_all_of_it():
    code = "```python\ndef f():\n    return 1\n```"
    assert lang_hint.prose(code) == code


def test_an_error_quoted_inside_a_sentence_does_not_decide_the_language():
    from gloxi import helpdocs

    asked = "Запускаю скрипт і бачу: ModuleNotFoundError: No module named 'requests'. Що робити?"
    assert helpdocs.guess_language(lang_hint.prose(asked)) == "uk"


def test_a_long_spanish_quote_does_not_change_the_language_of_the_answer():
    """#779: the letter is longer than the question about it."""
    letter = (
        "«Estimado cliente, le informamos de que su factura de la luz está pendiente "
        "de pago. Dispone de diez días para abonarla»"
    )
    asked = f"Мені прийшов лист: {letter}. Чого від мене хочуть?"
    assert helpdocs.guess_language(lang_hint.own_words(asked)) == "uk"
    # A message that is only the quote is still guessed from it.
    assert lang_hint.own_words(letter) == letter


@pytest.mark.parametrize("lang", ["ca", "ca@valencia"])
def test_spanish_quote_reminds_a_catalan_message_in_later_turns_too(lang):
    text = (
        "He rebut aquest correu: «Estimado cliente, le informamos de que su factura "
        "está pendiente de pago». Què em demanen?"
    )
    first = extras(text, language_hint="inline", ui_lang=lang)
    later = extras(text, language_hint="off", quote_hint=True, ui_lang=lang)
    assert "no en castellà" in first
    assert later == first
    assert "castellà" not in extras(text, language_hint="off", ui_lang=lang)


def test_quote_reminder_needs_a_spanish_quote_and_a_catalan_message():
    catalan = "Què vol dir «bon dia i bona hora, que tinguis una bona setmana»?"
    ukrainian = "Що означає «No hay mal que por bien no venga»?"
    assert "castellà" not in extras(catalan, language_hint="inline", ui_lang="ca")
    assert "castellà" not in extras(ukrainian, language_hint="inline", ui_lang="ca")
