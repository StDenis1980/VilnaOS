# SPDX-License-Identifier: Apache-2.0
"""D368: exact city case forms restored without new false transformations.

The change to ``vilna_mcp_weather.cities`` gives five exact case forms of
test_city_directory_d267.py (D267-2 and part of D267-3) their Ukrainian or Polish
nominative. The forms that need the change carry pytest.mark.xfail(strict=True)
until it is applied. The other tests are negative cases that hold before and after:
ordinary words, surnames, names that are already in the nominative, foreign names,
ambiguous forms left as they are, and a held-out set of fresh city forms.
No network: the list is in the package.
"""

from __future__ import annotations

import pytest

from vilna_mcp_weather.cities import is_city, nominative

# Fixed by the D368 change.
FIXED = [
    ("Нікополі", "uk", "Нікополь"),
    ("нікополі", "uk", "нікополь"),
    ("НІКОПОЛІ", "uk", "Нікополь"),
    ("Тернополя", "uk", "Тернопіль"),
    ("тернополя", "uk", "тернопіль"),
    ("Яремчі", "uk", "Яремче"),
    ("яремчі", "uk", "яремче"),
    ("Чернівців", "uk", "Чернівці"),
    ("чернівців", "uk", "чернівці"),
    ("Gnieźnie", "pl", "Gniezno"),
    ("gnieźnie", "pl", "gniezno"),
    ("  Яремчі  ", "uk", "Яремче"),
]


@pytest.mark.parametrize(("written", "language", "town"), FIXED)
def test_exact_case_form_gets_its_nominative(written: str, language: str, town: str) -> None:
    found = nominative(written, language)
    assert found is not None and found[0] == town, (written, found)


# Listed nominatives are never rewritten, including both spellings of one town.
LISTED = [
    "Нікополь", "Нікопіль", "Тернопіль", "Тернополь", "Яремче", "Яремча", "Чернівці",
    "Gniezno", "Суми", "Черкаси", "Рівне", "Арча", "Арче", "Бориспіль", "Костопіль",
]  # fmt: skip


@pytest.mark.parametrize("name", LISTED)
def test_listed_name_is_left_as_written(name: str) -> None:
    assert is_city(name), name
    assert nominative(name) is None, name


# Must NOT trigger: ordinary words, surnames and ambiguous forms keep the result of
# origin/main. None means the text is not turned into a town.
MUST_NOT_TRIGGER = [
    # ordinary words and surnames that look like a genitive plural
    ("сум", None),
    ("Сум", None),
    ("черкас", None),
    ("Черкас", None),
    ("Бондарів", None),
    ("бондарів", None),
    ("Ковалів", None),
    ("Шевченків", None),
    ("Гончарів", None),
    ("днів", None),
    ("років", None),
    ("Броварів", None),
    # ordinary adjectives in the genitive, lower and upper case
    ("рівного", None),
    ("Рівного", None),
    ("малого", None),
    ("Малого", None),
    ("нового", None),
    ("доброго", None),
    # Polish adverbs close to "Gnieźnie"
    ("groźnie", None),
    ("Groźnie", None),
    ("wyraźnie", None),
    ("późnie", None),
    # the same endings in other towns keep the spelling the rules give today
    ("Арчі", ("Арча", "uk")),
    ("Борисполі", ("Бориспіль", "uk")),
    ("Костополі", ("Костопіль", "uk")),
    ("Борисполя", ("Борисполь", "uk")),
    ("Тернополі", ("Тернопіль", "uk")),
    ("Нікополя", ("Нікополь", "uk")),
    ("Мельників", ("Мельники", "uk")),
    # forms that merely contain an exact form are not exact forms
    ("Нікополів", None),
    ("Яремчін", None),
]  # fmt: skip


@pytest.mark.parametrize(("text", "expected"), MUST_NOT_TRIGGER)
def test_must_not_trigger(text: str, expected: tuple[str, str] | None) -> None:
    assert nominative(text) == expected, text


# Foreign city names that do not change their form stay as written.
FOREIGN = [
    "Tokyo", "Paris", "Madrid", "Berlin", "Lisboa", "Oslo", "Helsinki", "Praha",
    "Wien", "Roma", "London", "Amsterdam", "Dublin", "Tallinn", "Rīga", "Vilnius",
]  # fmt: skip


@pytest.mark.parametrize("name", FOREIGN)
def test_foreign_nominative_stays_as_written(name: str) -> None:
    assert nominative(name) is None, name


# Held-out: fresh case forms that are not in the D267 or D347 lists.
HELD_OUT = [
    ("Конотопі", "uk", "Конотоп"),
    ("Ніжині", "uk", "Ніжин"),
    ("Дрогобичі", "uk", "Дрогобич"),
    ("Стрию", "uk", "Стрий"),
    ("Бориславі", "uk", "Борислав"),
    ("Шостці", "uk", "Шостка"),
    ("Ізмаїлі", "uk", "Ізмаїл"),
    ("Бердянську", "uk", "Бердянськ"),
    ("Кременчуці", "uk", "Кременчук"),
    ("Умані", "uk", "Умань"),
    ("Миргороді", "uk", "Миргород"),
    ("Лубнах", "uk", "Лубни"),
    ("Прилуках", "uk", "Прилуки"),
    ("Ковелі", "uk", "Ковель"),
    ("Самборі", "uk", "Самбір"),
    ("Хмільнику", "uk", "Хмільник"),
    ("Відні", "uk", "Відень"),
    ("Кракові", "uk", "Краків"),
    ("Любліні", "uk", "Люблін"),
    ("Вільнюсі", "uk", "Вільнюс"),
    ("Таллінні", "uk", "Таллінн"),
    ("Гельсінкі", "uk", None),
    ("Токіо", "uk", None),
    ("Gdańsku", "pl", "Gdańsk"),
    ("Toruniu", "pl", "Toruń"),
    ("Legnicy", "pl", "Legnica"),
    ("Kaliszu", "pl", "Kalisz"),
    ("Sopocie", "pl", "Sopot"),
    ("Gdyni", "pl", "Gdynia"),
    ("Olsztynie", "pl", "Olsztyn"),
    ("Koszalinie", "pl", "Koszalin"),
    ("Słupsku", "pl", "Słupsk"),
    ("Ełku", "pl", "Ełk"),
    ("Lesznie", "pl", "Leszno"),
]  # fmt: skip


@pytest.mark.parametrize(("written", "language", "town"), HELD_OUT)
def test_held_out_case_form(written: str, language: str, town: str | None) -> None:
    found = nominative(written, language)
    if town is None:
        assert found is None, (written, found)
    else:
        assert found is not None and found[0].casefold() == town.casefold(), (written, found)
