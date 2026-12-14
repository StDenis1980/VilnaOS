# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi import lang_hint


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
