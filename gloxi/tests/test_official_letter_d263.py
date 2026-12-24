# SPDX-License-Identifier: GPL-3.0-or-later
"""gloxi.official_letter (D263): IBANs of many countries, a tampered IBAN, deadline wordings.

What the "explain this letter" mode promises: an IBAN is checked by its checksum
(ISO 13616 / ISO 7064 mod 97-10) and never corrected; a deadline is quoted as the
letter writes it, and no end date is counted or made up.

Every letter, name and account number here is invented. The IBANs are built in
code: a country code, a synthetic BBAN from a seeded generator, and the check
digits computed from them, so no account number is written in this file.

Cases that fail on the current main are marked xfail(strict=True); each is a
real gap, not a weakened check.
"""

from __future__ import annotations

import json
import random
import re
from datetime import date

import pytest

from gloxi import official_letter as ol

# --- invented IBANs ---------------------------------------------------------------------

# ISO 13616 length of the IBAN by country (the countries the mode knows).
LENGTHS = {
    "AD": 24, "AT": 20, "BE": 16, "BG": 22, "CH": 21, "CY": 28, "CZ": 24, "DE": 22, "DK": 18,
    "EE": 20, "ES": 24, "FI": 18, "FR": 27, "GB": 22, "GR": 27, "HR": 21, "HU": 28, "IE": 22,
    "IS": 26, "IT": 27, "LI": 21, "LT": 20, "LU": 20, "LV": 21, "MT": 31, "NL": 18, "NO": 15,
    "PL": 28, "PT": 25, "RO": 24, "SE": 24, "SI": 19, "SK": 24, "UA": 29,
}  # fmt: skip

# Where the BBAN starts with letters in the national format.
LETTER_BANK = {"AD", "BG", "CH", "CY", "FR", "GB", "GR", "IE", "IT", "LI", "LU", "LV", "MT", "NL",
               "RO"}  # fmt: skip

COUNTRIES = sorted(LENGTHS)


def _digits_as_text(text: str) -> str:
    return "".join(str(int(c, 36)) for c in text)


def mod97_ok(iban: str) -> bool:
    """The reference check, written apart from the program under test."""
    moved = iban[4:] + iban[:4]
    return int(_digits_as_text(moved)) % 97 == 1


def bban(country: str, seed: int = 0) -> str:
    rng = random.Random(f"{country}-{seed}")
    size = LENGTHS[country] - 4
    head = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(4))
    if country not in LETTER_BANK:
        head = "".join(rng.choice("0123456789") for _ in range(4))
    return head + "".join(rng.choice("0123456789") for _ in range(size - 4))


def iban(country: str, seed: int = 0) -> str:
    body = bban(country, seed)
    check = 98 - int(_digits_as_text(body + country + "00")) % 97
    return f"{country}{check:02d}{body}"


def groups(text: str, sep: str = " ") -> str:
    return sep.join(text[i : i + 4] for i in range(0, len(text), 4))


def flip_digit(text: str, at: int) -> str:
    """One digit of the BBAN changed: the checksum no longer fits."""
    old = text[at]
    new = str((int(old) + 1) % 10) if old.isdigit() else "7"
    return text[:at] + new + text[at + 1 :]


def swap_digits(text: str) -> str:
    """Two neighbouring, different digits of the BBAN exchanged."""
    for at in range(6, len(text) - 1):
        if text[at].isdigit() and text[at + 1].isdigit() and text[at] != text[at + 1]:
            return text[:at] + text[at + 1] + text[at] + text[at + 2 :]
    raise AssertionError("no pair to swap")


# --- letters and answers ----------------------------------------------------------------

ASK = {
    "uk": "Поясни цей лист:",
    "en": "Explain this letter:",
    "es": "Explica esta carta:",
    "pl": "Wyjaśnij to pismo:",
}
HEAD = {
    "uk": "Шановний платнику! Це повідомлення установи щодо вашої справи, просимо уважно "
    "прочитати його.",
    "en": "Dear reader, this is a notice from the office about your case, please read it "
    "carefully.",
    "es": "Estimado contribuyente: esta es una comunicación del organismo sobre su expediente, "
    "léala con atención.",
    "pl": "Szanowny podatniku! To jest pismo urzędu w sprawie Pana sprawy, prosimy o uważne "
    "przeczytanie.",
}
PAY = {
    "uk": "Сплатіть 100 грн на рахунок",
    "en": "Please pay 100 EUR to the account",
    "es": "Debe ingresar 100 EUR en la cuenta",
    "pl": "Prosimy o wpłatę 100 zł na konto",
}
THANKS = {"uk": "Дякуємо.", "en": "Thank you.", "es": "Gracias.", "pl": "Dziękujemy."}

DEADLINE_TITLE = {
    "uk": "**Строк, як написано в листі**",
    "en": "**Deadline, as the letter words it**",
    "es": "**Plazo, tal como lo dice la carta**",
    "pl": "**Termin, tak jak w piśmie**",
}
DATA_TITLE = {
    "uk": "**Дані з листа (звір з оригіналом)**",
    "en": "**Data from the letter (compare with the original)**",
    "es": "**Datos de la carta (compara con el original)**",
    "pl": "**Dane z pisma (porównaj z oryginałem)**",
}


def letter(body: str, lang: str = "uk") -> str:
    return f"{HEAD[lang]}\n{body}\n{THANKS[lang]}"


def explain(body: str, lang: str = "uk", complete=None) -> str:
    return ol.answer(f"{ASK[lang]}\n{letter(body, lang)}", complete=complete)


def block(told: str, title: str) -> str:
    for part in told.split("\n\n"):
        if part.startswith(title):
            return part
    raise AssertionError(f"no block {title!r} in the answer")


def deadline_block(told: str, lang: str = "uk") -> str:
    return block(told, DEADLINE_TITLE[lang])


def data_block(told: str, lang: str = "uk") -> str:
    return block(told, DATA_TITLE[lang])


def iban_lines(told: str, lang: str = "uk") -> list[str]:
    return [line for line in data_block(told, lang).splitlines() if line.startswith("- IBAN ")]


def found(text: str) -> list[tuple[str, bool]]:
    return [(re.sub(r"[ \u00a0-]", "", i.shown).upper(), i.ok) for i in ol.ibans(text)]


GAP = "gap on origin/main, see the delivery notes"


def gap(reason: str):
    return pytest.mark.xfail(strict=True, reason=f"{GAP}: {reason}")


# --- valid IBANs of many countries ------------------------------------------------------


@pytest.mark.parametrize("country", COUNTRIES)
def test_a_valid_iban_of_every_known_country_passes_its_checksum(country):
    number = iban(country)
    assert len(number) == LENGTHS[country]
    assert mod97_ok(number)
    assert found(f"IBAN {number}.") == [(number, True)]


FORMATS = {
    "compact": lambda s: s,
    "groups of four": groups,
    "hyphens": lambda s: groups(s, "-"),
    "no-break spaces": lambda s: groups(s, "\u00a0"),
    "in brackets": lambda s: f"({s})",
    "after a colon": lambda s: f"IBAN:{s}",
}


@pytest.mark.parametrize("country", ["UA", "ES", "PL", "DE", "FR", "GB", "NL", "IT", "NO", "MT"])
@pytest.mark.parametrize("form", sorted(FORMATS))
def test_a_valid_iban_is_read_in_every_usual_written_form(country, form):
    number = iban(country, 1)
    written = FORMATS[form](number)
    assert found(f"{PAY['en']} {written}.") == [(number, True)]


@pytest.mark.parametrize("lang", sorted(ASK))
@pytest.mark.parametrize("country", ["UA", "ES", "PL", "DE", "FR", "GB"])
def test_the_answer_says_the_checksum_of_a_valid_iban_is_right(lang, country):
    number = iban(country, 2)
    lines = iban_lines(explain(f"{PAY[lang]} {groups(number)}.", lang), lang)
    assert len(lines) == 1
    assert groups(number) in lines[0]
    assert ol.SAY[lang]["iban_ok"].split("{iban}")[1].strip() in lines[0]
    assert ol.SAY[lang]["iban_bad"].split("{iban}")[1].strip() not in lines[0]


# --- wrong IBANs ------------------------------------------------------------------------


@pytest.mark.parametrize("country", COUNTRIES)
def test_one_changed_digit_breaks_the_checksum(country):
    bad = flip_digit(iban(country), 9)
    assert not mod97_ok(bad)
    assert found(f"IBAN {bad}.") == [(bad, False)]


@pytest.mark.parametrize("country", COUNTRIES)
def test_two_swapped_digits_break_the_checksum(country):
    good = iban(country, 3)
    bad = swap_digits(good)
    assert bad != good and sorted(bad) == sorted(good)
    if mod97_ok(bad):
        pytest.skip("this swap happens to keep mod 97")
    assert found(f"IBAN {bad}.") == [(bad, False)]


@pytest.mark.parametrize("country", ["UA", "ES", "PL", "DE", "FR", "GB", "NO"])
@pytest.mark.parametrize("check", ["00", "01"])
def test_check_digits_00_and_01_are_never_right(country, check):
    number = iban(country, 4)
    bad = number[:2] + check + number[4:]
    assert found(f"IBAN {bad}.") == [(bad, False)]


@pytest.mark.parametrize("country", ["UA", "ES", "PL", "DE", "NO"])
@pytest.mark.parametrize("cut", [1, 2, 3])
def test_an_iban_with_digits_missing_is_not_called_right(country, cut):
    short = iban(country, 5)[:-cut]
    got = found(f"IBAN {short}.")
    assert all(not ok for _, ok in got)


@pytest.mark.parametrize("country", ["UA", "ES", "PL", "DE", "NO"])
def test_an_iban_with_one_digit_too_many_is_not_called_right(country):
    number = iban(country, 6)
    got = found(f"IBAN {number}7.")
    assert got and all(not ok for _, ok in got)


@pytest.mark.parametrize("country", ["ES", "DE", "PL"])
def test_the_letter_o_or_l_in_place_of_a_digit_is_not_called_right(country):
    number = iban(country, 7)
    at = next(i for i in range(4, len(number)) if number[i].isdigit())
    bad = number[:at] + ("O" if int(number[at]) % 2 == 0 else "l") + number[at + 1 :]
    got = found(f"IBAN {bad}.")
    assert got and all(not ok for _, ok in got)


@pytest.mark.parametrize("lang", sorted(ASK))
def test_the_answer_warns_about_a_wrong_iban_and_does_not_correct_it(lang):
    bad = flip_digit(iban("ES", 8), 12)
    told = explain(f"{PAY[lang]} {groups(bad)}.", lang)
    lines = iban_lines(told, lang)
    assert len(lines) == 1
    assert groups(bad) in lines[0]
    assert ol.SAY[lang]["iban_bad"].split("{iban}")[1].strip() in lines[0]
    # never corrected: the right number is not written anywhere in the answer
    assert iban("ES", 8) not in told.replace(" ", "")


# --- a tampered IBAN --------------------------------------------------------------------


@pytest.mark.parametrize("country", ["UA", "ES", "PL", "DE"])
def test_a_country_code_put_on_another_countrys_account_is_not_called_right(country):
    number = iban(country, 9)
    other = "FR" if country != "FR" else "DE"
    swapped = other + number[2:]
    got = found(f"IBAN {swapped}.")
    assert all(not ok for _, ok in got)


def test_two_different_ibans_in_one_letter_are_both_reported():
    first, second = iban("ES", 10), iban("UA", 10)
    told = explain(f"{PAY['uk']} {first}. Старий рахунок: {second}.")
    lines = iban_lines(told)
    assert len(lines) == 2
    assert first in lines[0] and second in lines[1]


def test_a_right_and_a_tampered_iban_in_one_letter_are_told_apart():
    good = iban("ES", 11)
    bad = flip_digit(good, 14)
    told = explain(f"{PAY['uk']} {good}. Новий рахунок для оплати: {bad}.")
    lines = iban_lines(told)
    assert len(lines) == 2
    ok_text = ol.SAY["uk"]["iban_ok"].split("{iban}")[1].strip()
    bad_text = ol.SAY["uk"]["iban_bad"].split("{iban}")[1].strip()
    assert good in lines[0] and ok_text in lines[0]
    assert bad in lines[1] and bad_text in lines[1]


def test_the_same_iban_written_twice_is_reported_once():
    number = iban("PL", 12)
    assert found(f"IBAN {number}. Again: {groups(number)}.") == [(number, True)]


def test_four_ibans_are_all_reported_even_when_the_last_is_tampered():
    numbers = [iban(c, 13) for c in ("ES", "UA", "DE")]
    bad = flip_digit(iban("PL", 13), 10)
    lines = iban_lines(explain("Рахунки: " + ". ".join([*numbers, bad]) + "."))
    assert len(lines) == 4
    assert ol.SAY["uk"]["iban_bad"].split("{iban}")[1].strip() in lines[3]


@gap("only the first MAX_QUOTES (4) IBANs are shown; a tampered fifth one gets no warning")
def test_a_fifth_tampered_iban_is_not_silently_dropped():
    numbers = [iban(c, 14) for c in ("ES", "UA", "DE", "PL")]
    bad = flip_digit(iban("FR", 14), 10)
    told = explain("Рахунки: " + ". ".join([*numbers, bad]) + ".")
    assert bad in data_block(told)


INVISIBLE = {
    "zero width space": "\u200b",
    "zero width non-joiner": "\u200c",
    "word joiner": "\u2060",
    "byte order mark": "\ufeff",
    "left-to-right mark": "\u200e",
    "soft hyphen": "\u00ad",
}


@pytest.mark.parametrize("name", sorted(INVISIBLE))
@gap("an IBAN with an invisible character is not found, while the quote shows it cleaned up")
def test_a_tampered_iban_hidden_by_an_invisible_character_is_still_checked(name):
    bad = flip_digit(iban("ES", 15), 11)
    hidden = bad[:8] + INVISIBLE[name] + bad[8:]
    told = explain(f"{PAY['uk']} {hidden}.")
    lines = iban_lines(told)
    assert lines and ol.SAY["uk"]["iban_bad"].split("{iban}")[1].strip() in lines[0]


LOOKALIKES = {
    "cyrillic capital O for zero": ("0", "\u041e"),
    "cyrillic capital E in the country code": ("E", "\u0415"),
    "full-width digit": ("1", "\uff11"),
}


@pytest.mark.parametrize("name", sorted(LOOKALIKES))
@gap("an IBAN with a look-alike character from another script is not found and not warned about")
def test_a_tampered_iban_with_a_lookalike_character_is_still_checked(name):
    old, new = LOOKALIKES[name]
    good = iban("DE" if old == "E" else "ES", 16)
    bad = flip_digit(good, 12)
    at = bad.index(old)
    lookalike = bad[:at] + new + bad[at + 1 :]
    told = explain(f"{PAY['uk']} {lookalike}.")
    assert iban_lines(told), "the look-alike IBAN is not mentioned at all"


@pytest.mark.parametrize("form", ["lower case", "lower case country code"])
@gap("an IBAN written in lower case is not found, so a wrong one gets no warning")
def test_a_wrong_iban_in_lower_case_is_still_checked(form):
    bad = flip_digit(iban("ES", 17), 13)
    written = bad.lower() if form == "lower case" else bad[:2].lower() + bad[2:]
    told = explain(f"{PAY['uk']} {written}.")
    lines = iban_lines(told)
    assert lines and ol.SAY["uk"]["iban_bad"].split("{iban}")[1].strip() in lines[0]


@gap("an IBAN broken by a line break is not found")
def test_an_iban_broken_by_a_line_break_is_still_checked():
    bad = flip_digit(iban("ES", 18), 13)
    told = explain(f"IBAN: {bad[:12]}\n{bad[12:]}.")
    assert iban_lines(told)


@pytest.mark.parametrize("sep", ["\u2009", "."])
def test_an_iban_grouped_with_thin_spaces_or_dots_is_not_called_right(sep):
    # Not found at all is acceptable; called right is not.
    number = iban("DE", 19)
    assert all(not ok or code == number for code, ok in found(f"IBAN {groups(number, sep)}."))


def test_a_wrong_iban_is_still_warned_about_in_a_later_question():
    bad = flip_digit(iban("PL", 20), 10)
    lines = ol.facts(letter(f"{PAY['pl']} {bad} w terminie 7 dni.", "pl"))
    told = ol.follow_up("Ile mam zapłacić?", lines)
    assert ol.SAY["pl"]["iban_bad"].split("{iban}")[1].strip() in told


def test_a_wrong_iban_hidden_by_an_invisible_character_is_warned_about_later():
    # facts() quotes through plain_line(), which removes invisible characters.
    bad = flip_digit(iban("PL", 21), 10)
    hidden = bad[:8] + "\u200b" + bad[8:]
    lines = ol.facts(letter(f"{PAY['pl']} {hidden} w terminie 7 dni.", "pl"))
    told = ol.follow_up("Ile mam zapłacić?", lines)
    assert ol.SAY["pl"]["iban_bad"].split("{iban}")[1].strip() in told


# --- deadline wordings ------------------------------------------------------------------

DEADLINES = {
    "uk": [
        "Сплатіть протягом 10 робочих днів з дня отримання.",
        "Сплатіть протягом 10 календарних днів.",
        "Сплатіть до 15.01.2027.",
        "Сплатіть до 15/01/2027.",
        "Сплатіть до 15 січня 2027 року.",
        "Сплатити необхідно не пізніше 20 грудня 2026 року.",
        "Термін оплати — 15.12.2026.",
        "Строк сплати спливає 15.01.2027.",
        "Сплатіть до 15.01.",
    ],
    "en": [
        "Please pay within 10 working days of receipt.",
        "The amount must be paid within 30 days.",
        "Pay by 15/01/2027.",
        "Payment is due by 2027-01-15.",
        "Please pay no later than 15 January 2027.",
        "The payment deadline is 15 December 2026.",
        "Due date: 15/01/2027.",
        "Please pay by Friday.",
    ],
    "es": [
        "Debe pagar en el plazo de 10 días hábiles.",
        "El plazo para el pago es de 10 días hábiles desde la notificación.",
        "Pague antes del 15 de enero de 2027.",
        "El pago deberá realizarse antes de 20 días.",
        "Debe pagar antes del 15/01/2027.",
    ],
    "pl": [
        "Prosimy o zapłatę w terminie 14 dni roboczych.",
        "Zapłać w ciągu 7 dni od otrzymania pisma.",
        "Prosimy o wpłatę do dnia 15 stycznia 2027 r.",
        "Termin płatności: 15.01.2027.",
        "Od tej decyzji przysługuje odwołanie w terminie miesiąca od dnia doręczenia.",
    ],
}

DEADLINE_CASES = [(lang, phrase) for lang, items in DEADLINES.items() for phrase in items]


@pytest.mark.parametrize(("lang", "phrase"), DEADLINE_CASES)
def test_a_deadline_sentence_is_quoted_as_written_and_not_counted(lang, phrase):
    told = explain(f"{PAY[lang]} 1. {phrase}", lang)
    said = deadline_block(told, lang)
    assert f"«{phrase}»" in said
    assert ol.SAY[lang]["count"] in said
    assert ol.SAY[lang]["no_deadline"] not in said


MISSED_DEADLINES = [
    ("uk", "Сплатіть впродовж 10 робочих днів."),
    ("uk", "Впродовж 10 днів з дня вручення подайте документи."),
    ("uk", "Маєте 10 днів на оплату."),
    ("uk", "Оплатіть протягом місяця."),
    ("en", "You have 10 days to pay."),
    ("en", "Please pay within a month."),
    ("en", "Payment due: 15 January 2027."),
    ("es", "Tiene 10 días para pagar."),
    ("es", "Fecha límite: 15/01/2027."),
    ("es", "Fecha de vencimiento: 15/01/2027."),
    ("pl", "Masz 10 dni na zapłatę."),
    ("pl", "Należy zapłacić w ciągu 14 dni."),
]


@pytest.mark.parametrize(("lang", "phrase"), MISSED_DEADLINES)
@gap("a common deadline wording is not recognised; the answer says no deadline sentence was found")
def test_other_common_deadline_wordings_are_quoted_too(lang, phrase):
    said = deadline_block(explain(f"{PAY[lang]} 1. {phrase}", lang), lang)
    assert f"«{phrase}»" in said


def test_a_deadline_sentence_wrapped_over_two_lines_is_quoted_whole():
    said = deadline_block(explain("Сплатіть протягом 10 робочих\nднів з дня отримання."))
    assert "«Сплатіть протягом 10 робочих днів з дня отримання.»" in said


def test_the_issue_date_is_not_quoted_as_the_deadline():
    said = deadline_block(explain("Дата складання: 01.12.2026. Строк сплати: 15.12.2026."))
    assert "«Строк сплати: 15.12.2026.»" in said
    assert "01.12.2026" not in said


def test_a_letter_without_a_deadline_says_none_was_found():
    for lang, body in [
        ("uk", "Дякуємо за співпрацю, гарного дня вам і вашій родині."),
        ("en", "Thank you for your cooperation and have a good day."),
        ("es", "Gracias por su colaboración, que tenga un buen día."),
        ("pl", "Dziękujemy za współpracę i życzymy miłego dnia."),
    ]:
        said = deadline_block(explain(body, lang), lang)
        assert ol.SAY[lang]["no_deadline"] in said
        assert ol.SAY[lang]["count"] not in said


# --- no invented date -------------------------------------------------------------------

MONTHS = [
    "січня",
    "лютого",
    "березня",
    "квітня",
    "травня",
    "червня",
    "липня",
    "серпня",
    "вересня",
    "жовтня",
    "листопада",
    "грудня",
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
    "enero",
    "febrero",
    "marzo",
    "abril",
    "mayo",
    "junio",
    "julio",
    "agosto",
    "septiembre",
    "octubre",
    "noviembre",
    "diciembre",
    "stycznia",
    "lutego",
    "marca",
    "kwietnia",
    "maja",
    "czerwca",
    "lipca",
    "sierpnia",
    "września",
    "października",
    "listopada",
    "grudnia",
]
WEEKDAYS = [
    "понеділок",
    "вівторок",
    "середа",
    "середу",
    "четвер",
    "п'ятниця",
    "п'ятницю",
    "субота",
    "суботу",
    "неділя",
    "неділю",
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
    "lunes",
    "martes",
    "miércoles",
    "jueves",
    "viernes",
    "sábado",
    "domingo",
    "poniedziałek",
    "wtorek",
    "środa",
    "środę",
    "czwartek",
    "piątek",
    "sobota",
    "sobotę",
    "niedziela",
    "niedzielę",
]

_NUMERIC_DATE = re.compile(r"\b\d{1,4}[./-]\d{1,2}(?:[./-]\d{1,4})?\b")
_WORD_DATE = re.compile(
    r"\b\d{1,2}\s+(?:de\s+)?(?:" + "|".join(MONTHS) + r")\b"
    r"|\b(?:" + "|".join(MONTHS) + r")\s+\d{1,2}\b",
    re.IGNORECASE,
)
_WEEKDAY = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in WEEKDAYS) + r")\b", re.IGNORECASE)


def dates_in(text: str) -> set[str]:
    found_dates = {m.group(0) for m in _NUMERIC_DATE.finditer(text)}
    found_dates |= {" ".join(m.group(0).lower().split()) for m in _WORD_DATE.finditer(text)}
    found_dates |= {m.group(0).lower() for m in _WEEKDAY.finditer(text)}
    return found_dates


def assert_no_invented_date(source: str, told: str) -> None:
    invented = dates_in(told) - dates_in(source)
    assert not invented, f"dates not in the letter: {sorted(invented)}"


NO_ANCHOR = [
    ("uk", "Сплатіть протягом 10 робочих днів з дня отримання."),
    ("uk", "Сплатіть впродовж 10 робочих днів."),
    ("en", "Please pay within 10 working days of receipt."),
    ("es", "Debe pagar en el plazo de 10 días hábiles desde la notificación."),
    ("pl", "Prosimy o zapłatę w terminie 14 dni roboczych od doręczenia."),
    ("uk", "Оплатіть до кінця місяця."),
    ("en", "Pay by the end of the month."),
    ("en", "Please pay by Friday."),
    ("uk", "Сплатіть до 03/04/2027."),
    ("en", "Please pay by 03/04/2027."),
    ("uk", "Дата складання: 01.12.2026. Сума 100 грн."),
    ("en", "Date of issue: 1 December 2026. Amount 50 EUR."),
    ("uk", "Дякуємо за співпрацю, гарного дня вам і вашій родині."),
    ("es", "Fecha de emisión: 01/12/2026. Gracias por su colaboración."),
]


@pytest.mark.parametrize(("lang", "body"), NO_ANCHOR)
def test_no_calendar_date_is_invented(lang, body):
    source = f"{ASK[lang]}\n{letter(body, lang)}"
    assert_no_invented_date(source, ol.answer(source))


@pytest.mark.parametrize(("lang", "body"), NO_ANCHOR)
def test_a_relative_or_ambiguous_deadline_is_quoted_not_resolved(lang, body):
    told = explain(body, lang)
    said = deadline_block(told, lang)
    # Either the sentence is quoted as written, or the answer says none was found.
    assert "«" in said or ol.SAY[lang]["no_deadline"] in said
    for quoted in re.findall(r"«(.*?)»", said):
        assert quoted in body


def test_an_ambiguous_day_month_order_is_left_as_written():
    said = deadline_block(explain("Сплатіть до 03/04/2027."))
    assert "«Сплатіть до 03/04/2027.»" in said
    assert "3 квітня" not in said and "4 березня" not in said


def test_the_answer_does_not_depend_on_today():
    body = "Сплатіть протягом 10 робочих днів з дня отримання. Строк сплати: 15.12.2026."
    told = explain(body)
    assert str(date.today().year) not in told.replace("2026", "")
    assert_no_invented_date(letter(body), told)


def model_says(text: str):
    return lambda messages, schema: json.dumps({"text": text})


def test_a_model_sentence_with_a_numeric_date_is_dropped():
    told = explain(
        "Please read this letter and contact the office if needed.",
        "en",
        complete=model_says("The office asks for a copy. You must pay by 15 January 2027."),
    )
    assert "15 January 2027" not in told
    assert "The office asks for a copy." in told


MODEL_DATES = [
    ("en", "The office asks for a copy. The deadline is Friday."),
    ("en", "The office asks for a copy. You have until the end of the month to reply."),
    ("en", "The office asks for a copy. You must pay next week."),
    ("es", "El organismo pide una copia. El plazo termina el viernes."),
    ("es", "El organismo pide una copia. Debe responder antes de fin de mes."),
]


@pytest.mark.parametrize(("lang", "said"), MODEL_DATES)
@gap("the model may add a deadline in words (a weekday, 'next week') that the letter does not have")
def test_a_model_sentence_with_a_deadline_in_words_is_dropped(lang, said):
    body = {
        "en": "Please read this letter and contact the office if needed.",
        "es": "Lea esta carta y contacte con el organismo si lo necesita.",
    }[lang]
    source = f"{ASK[lang]}\n{letter(body, lang)}"
    told = ol.answer(source, complete=model_says(said))
    assert "asks for a copy" in told or "pide una copia" in told
    assert_no_invented_date(source + " " + body, told)
    for tail in ("Friday", "end of the month", "next week", "viernes", "fin de mes"):
        assert tail not in told


# --- impossible dates -------------------------------------------------------------------


@pytest.mark.parametrize(
    "written",
    [
        "31.02.2026",
        "31/02/2026",
        "31-04-2026",
        "30.02.2027",
        "29 lutego 2026",
        "30 de febrero de 2026",
        "31 April 2026",
        "00.01.2026",
        "32.01.2026",
        "15.13.2026",
    ],
)
def test_a_date_that_does_not_exist_is_named(written):
    assert ol.bad_dates(f"Fecha: {written}.") == (written,)


@pytest.mark.parametrize(
    "written",
    [
        "29.02.2028",
        "28.02.2026",
        "31.12.2026",
        "1 de marzo de 2026",
        "15 stycznia 2027",
        "3 March 2026",
    ],
)
def test_a_date_that_exists_is_not_called_impossible(written):
    assert ol.bad_dates(f"Fecha: {written}.") == ()


@pytest.mark.parametrize("written", ["2026-02-31", "2026-04-31", "2026-13-01"])
@gap("an impossible date in the ISO form YYYY-MM-DD is not noticed")
def test_an_impossible_iso_date_is_named(written):
    assert ol.bad_dates(f"Date: {written}.") == (written,)


@gap("an impossible date in the English order 'Month D, YYYY' is not noticed")
def test_an_impossible_english_month_first_date_is_named():
    assert ol.bad_dates("Date: February 31, 2026.") != ()
