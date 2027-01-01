# SPDX-License-Identifier: Apache-2.0
"""D347: city case forms restored without new false transformations.

The change to ``vilna_mcp_weather.cities`` restores some case forms that the strict
xfails of test_city_directory_d267.py describe, and prefers the Ukrainian spelling
when the list also holds another spelling of the town. These tests check the restored
forms and, as negative cases, ordinary words, other spellings and other place names
that must stay as they are today. No network: the list is in the package.
"""

from __future__ import annotations

import pytest

from vilna_mcp_weather.cities import fold, is_city, nominative

BT = chr(96)

RESTORED = [
    ("Самборі", "uk", "Самбір"),
    ("Добротворі", "uk", "Добротвір"),
    ("Хмельнику", "uk", "Хмільник"),
    ("Відні", "uk", "Відень"),
    ("Горішніх Плавнях", "uk", "Горішні Плавні"),
    ("Жовтих Водах", "uk", "Жовті Води"),
    ("Кам" + BT + "янці-Подільському", "uk", "Кам'янець-Подільський"),
    ("Кам" + BT + "янському", "uk", "Кам'янське"),
    ("Zamościu", "pl", "Zamość"),
    ("Brześciu", "pl", "Brześć"),
    ("Pakościu", "pl", "Pakość"),
]


@pytest.mark.parametrize(("written", "language", "town"), RESTORED)
def test_case_form_is_restored(written: str, language: str, town: str) -> None:
    found = nominative(written, language)
    assert found is not None and found[0] == town, (written, found)


def test_small_letters_of_the_message_stay() -> None:
    assert nominative("самборі", "uk") == ("самбір", "uk")
    assert nominative("жовтих водах", "uk") == ("жовті води", "uk")


# Names that are listed as written are never rewritten, whatever their ending.
LISTED = [
    "Самбір", "Самбор", "Хмільник", "Хмельник", "Відень", "Горішні Плавні", "Жовті Води",
    "Нікополь", "Нікопіль", "Тернопіль", "Тернополь", "Яремче", "Яремча", "Суми", "Черкаси",
    "Чернівці", "Рівне", "Бровари", "Zamość", "Gniezno", "qal" + BT + "eh khusrauabad",
    "dar" + BT + "a",
]  # fmt: skip


@pytest.mark.parametrize("name", LISTED)
def test_listed_name_is_left_as_written(name: str) -> None:
    assert is_city(name), name
    assert nominative(name) is None, name


# Ordinary words and other forms: the result must be exactly what origin/main gives.
# None means the word is not turned into a town; a pair is a mapping that main already
# makes and that the change must not alter.
UNCHANGED = [
    ("дні", ("дно", "uk")),
    ("сьогодні", None),
    ("вихідні", None),
    ("будні", None),
    ("три дні", None),
    ("усіх", None),
    ("всіх", None),
    ("великих", None),
    ("інших", None),
    ("останніх", None),
    ("горішніх", None),
    ("жовтих", None),
    ("наших", None),
    ("цих", None),
    ("їх", None),
    ("вихідних", None),
    ("усіх інших", None),
    ("великих містах", None),
    ("добрих людей", None),
    ("чорних днів", None),
    ("останніх днів", None),
    ("білих ночей", None),
    ("Рівного", None),
    ("малого", None),
    ("нового", None),
    ("доброго", None),
    ("білого", None),
    ("того", None),
    ("високого", None),
    ("Сум", None),
    ("сум", None),
    ("Черкас", None),
    ("Чернівців", ("Чернівці", "uk")),
    ("Броварів", None),
    ("тих", None),
    ("низ", None),
    ("морі", ("мора", "uk")),
    ("лорі", ("лора", "uk")),
    ("ворі", ("вора", "uk")),
    ("Нікополі", ("Нікополь", "uk")),
    ("Тернополя", ("Тернопіль", "uk")),
    ("Яремчі", ("Яремче", "uk")),
    ("Тернополі", ("Тернопіль", "uk")),
    ("хмільнику", ("хмільник", "uk")),
    ("мельнику", ("мельник", "uk")),
    ("groźnie", None),
    ("Gnieźnie", ("Gniezno", "pl")),
    ("wyraźnie", None),
    ("radości", None),
    ("miłości", None),
    ("qal" + BT + "eh", None),
    ("вранці", None),
    ("ввечері", None),
    ("у п'ятницю", None),
    ("березні", None),
    ("липні", None),
    ("monday", None),
    ("today", None),
    ("środy", None),
    ("Львові", ("Львів", "uk")),
    ("Рівному", ("Рівне", "uk")),
    ("Сумах", ("Суми", "uk")),
    ("Чернівцях", ("Чернівці", "uk")),
    ("Кривому Розі", ("Кривий Ріг", "uk")),
    ("Кам'янці-Подільському", ("Кам'янець-Подільський", "uk")),
    ("Кам’янському", ("Кам'янське", "uk")),
    ("Wrocławiu", ("Wrocław", "pl")),
    ("gnieznie", ("gniezno", "pl")),
]


@pytest.mark.parametrize(("text", "expected"), UNCHANGED)
def test_other_words_keep_the_result_of_main(text: str, expected: tuple[str, str] | None) -> None:
    assert nominative(text) == expected, text


def test_backtick_is_an_apostrophe_only_next_to_cyrillic() -> None:
    assert fold("qal" + BT + "eh") == "qal" + BT + "eh"
    assert fold("Кам" + BT + "янець") == "кам'янець"
