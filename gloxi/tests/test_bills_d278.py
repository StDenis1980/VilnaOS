# SPDX-License-Identifier: GPL-3.0-or-later
"""Amounts and due dates of bills that origin/main does not read yet (D278).

Four gaps of the D262 set (``tests/test_bills_d262.py``, not in origin/main) are
covered here with new invented bills in uk, es, pl and en:

* relative due terms ("протягом 14 днів", "within 14 days", "en un plazo de
  15 días", "w terminie 14 dni", "до кінця місяця"), shown as written, never
  turned into a calendar date;
* labels of the amount ("Importe a pagar", "Należność ogółem", a bare "Разом"
  or "Razem") and of the due date ("Останній день оплати", "Fecha de pago",
  "Termin zapłaty");
* numeric dates with spaces around the separators ("15 . 01 . 2027",
  "15 / 01 / 2027") or written with spaces only ("15 01 2027");
* amounts with one decimal digit and a currency ("460,8 грн", "12.5 EUR").

The cases that origin/main does not read are marked ``xfail(strict=True)``: they
assert the right value, so the proposed change to ``gloxi.bill_block`` shows up
as a strict XPASS. The other cases guard against new false values: meter
readings, percentages, versions, phone and account numbers, impossible dates,
durations that are not deadlines, and lines that disagree must stay unread.
All companies, people and numbers are invented. Nothing here uses the network.
"""

from __future__ import annotations

import pytest

from gloxi import bill_block

RELATIVE = "relative due term is not read on origin/main"
LABEL = "label is not known on origin/main"
SPACED = "date with spaces is not read on origin/main"
ONE_DECIMAL = "amount with one decimal digit is not read on origin/main"


def read(text: str) -> tuple[str, str]:
    """(total, due) shown for ``text`` as a PDF read by files_read."""
    found = bill_block.find({"format": "pdf", "text": text})
    return (found.total, found.due) if found else ("", "")


def gap(reason: str) -> tuple[pytest.MarkDecorator, ...]:
    return (pytest.mark.xfail(strict=True, reason=reason),)


# (text, total, due): the values as written in the bill.
POSITIVE = [
    # 1. Relative due terms, quoted as written.
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити протягом 14 днів",
        "460,80 грн", "протягом 14 днів", marks=gap(RELATIVE), id="uk-relative-within-days",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до кінця місяця",
        "460,80 грн", "кінця місяця", marks=gap(RELATIVE), id="uk-relative-end-of-month",
    ),
    pytest.param(
        "ТОВ «ВИГАДАНИЙ СЕРВІС»\nРазом до сплати: 1 200,00 грн\n"
        "Оплатити до 10 числа наступного місяця",
        "1 200,00 грн", "10 числа наступного місяця",
        marks=gap(RELATIVE), id="uk-relative-day-of-next-month",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСтрок оплати: до кінця місяця",
        "460,80 грн", "кінця місяця", marks=gap(RELATIVE), id="uk-relative-after-label",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nPagar antes de fin de mes",
        "51,00 €", "fin de mes", marks=gap(RELATIVE), id="es-relative-end-of-month",
    ),
    pytest.param(
        "SERVICIOS INVENTADOS, S.L.\nTotal a pagar: 51,00 €\n"
        "Fecha límite de pago: 30 días desde la fecha de la factura",
        "51,00 €", "30 días desde la fecha de la factura",
        marks=gap(RELATIVE), id="es-relative-days-from-invoice",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\n"
        "Plazo de pago: en un plazo de 15 días",
        "51,00 €", "en un plazo de 15 días", marks=gap(RELATIVE), id="es-relative-plazo",
    ),
    pytest.param(
        "ZMYŚLONE USŁUGI sp. z o.o.\nDo zapłaty: 123,00 zł\n"
        "Termin płatności: w ciągu 14 dni",
        "123,00 zł", "w ciągu 14 dni", marks=gap(RELATIVE), id="pl-relative-within-days",
    ),
    pytest.param(
        "ZMYŚLONE USŁUGI sp. z o.o.\nDo zapłaty: 123,00 zł\nZapłacić do końca miesiąca",
        "123,00 zł", "końca miesiąca", marks=gap(RELATIVE), id="pl-relative-end-of-month",
    ),
    pytest.param(
        "ZMYŚLONE CIEPŁO S.A.\nDo zapłaty: 312,45 zł\nPłatne w terminie 14 dni",
        "312,45 zł", "w terminie 14 dni", marks=gap(RELATIVE), id="pl-relative-termin",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 10.00 EUR\nPlease pay within 14 days",
        "10.00 EUR", "within 14 days", marks=gap(RELATIVE), id="en-relative-within-days",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 10.00 EUR\nPayment due within 30 days",
        "10.00 EUR", "within 30 days", marks=gap(RELATIVE), id="en-relative-payment-due",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 10.00 EUR\nPay by end of month",
        "10.00 EUR", "end of month", marks=gap(RELATIVE), id="en-relative-end-of-month",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до:\nпротягом 14 днів",
        "460,80 грн", "протягом 14 днів", marks=gap(RELATIVE), id="uk-relative-next-line",
    ),
    # 2. Labels of the amount and of the due date.
    pytest.param(
        "LUZ INVENTADA, S.A.\nImporte a pagar: 51,00 €\nFecha de pago: 15/01/2027",
        "51,00 €", "15/01/2027", marks=gap(LABEL), id="es-label-importe-a-pagar",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar (IVA incluido): 51,00 €\n"
        "Domiciliación bancaria el 15/01/2027",
        "51,00 €", "15/01/2027", marks=gap(LABEL), id="es-label-domiciliacion",
    ),
    pytest.param(
        "ZMYŚLONE CIEPŁO S.A.\nNależność ogółem: 312,45 zł\nTermin płatności: 10.01.2027",
        "312,45 zł", "10.01.2027", marks=gap(LABEL), id="pl-label-naleznosc-ogolem",
    ),
    pytest.param(
        "ZMYŚLONE CIEPŁO S.A.\nKwota do zapłaty: 312,45 zł\nTermin zapłaty: 10.01.2027",
        "312,45 zł", "10.01.2027", marks=gap(LABEL), id="pl-label-termin-zaplaty",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nСума до сплати: 460,80 грн\nОстанній день оплати: 15.01.2027",
        "460,80 грн", "15.01.2027", marks=gap(LABEL), id="uk-label-last-day",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nВсього до сплати: 460,80 грн\n"
        "Оплатіть, будь ласка, до 15.01.2027",
        "460,80 грн", "15.01.2027", marks=gap(LABEL), id="uk-label-please-pay-by",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом: 460,80 грн\nСплатити до 15.01.2027",
        "460,80 грн", "15.01.2027", marks=gap(LABEL), id="uk-label-bare-razom",
    ),
    pytest.param(
        "ZMYŚLONE USŁUGI sp. z o.o.\nRazem: 123,00 zł\nTermin płatności: 10.01.2027",
        "123,00 zł", "10.01.2027", marks=gap(LABEL), id="pl-label-bare-razem",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount payable: 10.00 EUR\nLast day to pay: 20/01/2027",
        "10.00 EUR", "20/01/2027", marks=gap(LABEL), id="en-label-amount-payable",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nTotal payable: 10.00 EUR\nDue date: 2027-01-20",
        "10.00 EUR", "2027-01-20", marks=gap(LABEL), id="en-label-total-payable",
    ),
    # 3. Dates with spaces.
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до: 15. 01. 2027",
        "460,80 грн", "15. 01. 2027", marks=gap(SPACED), id="uk-spaced-dots",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до 15 . 01 . 2027",
        "460,80 грн", "15 . 01 . 2027", marks=gap(SPACED), id="uk-spaced-dots-both-sides",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nVencimiento: 15 / 01 / 2027",
        "51,00 €", "15 / 01 / 2027", marks=gap(SPACED), id="es-spaced-slashes",
    ),
    pytest.param(
        "ZMYŚLONE CIEPŁO S.A.\nDo zapłaty: 312,45 zł\nTermin płatności: 10 - 01 - 2027",
        "312,45 zł", "10 - 01 - 2027", marks=gap(SPACED), id="pl-spaced-dashes",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до 15 01 2027",
        "460,80 грн", "15 01 2027", marks=gap(SPACED), id="uk-spaces-only",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 10.00 EUR\nDue date: 2027 - 01 - 15",
        "10.00 EUR", "2027 - 01 - 15", marks=gap(SPACED), id="en-spaced-iso",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nVencimiento:\n15 / 01 / 2027",
        "51,00 €", "15 / 01 / 2027", marks=gap(SPACED), id="es-spaced-next-line",
    ),
    # 4. Amounts with one decimal digit and a currency.
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,8 грн\nСплатити до 15.01.2027",
        "460,8 грн", "15.01.2027", marks=gap(ONE_DECIMAL), id="uk-one-decimal-comma",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 1 234,5 грн",
        "1 234,5 грн", "", marks=gap(ONE_DECIMAL), id="uk-one-decimal-thousands",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 12,5 €\nVencimiento: 15/01/2027",
        "12,5 €", "15/01/2027", marks=gap(ONE_DECIMAL), id="es-one-decimal",
    ),
    pytest.param(
        "ZMYŚLONE USŁUGI sp. z o.o.\nDo zapłaty: 45,5 zł\nTermin płatności: 10.01.2027",
        "45,5 zł", "10.01.2027", marks=gap(ONE_DECIMAL), id="pl-one-decimal",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 45.5 EUR\nPay by 2027-01-20",
        "45.5 EUR", "2027-01-20", marks=gap(ONE_DECIMAL), id="en-one-decimal-dot",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nTotal due: EUR 12.5",
        "EUR 12.5", "", marks=gap(ONE_DECIMAL), id="en-one-decimal-currency-first",
    ),
]  # fmt: skip


@pytest.mark.parametrize("text, total, due", POSITIVE)
def test_amount_and_due_date_are_read_as_written(text: str, total: str, due: str) -> None:
    assert read(text) == (total, due)


# Cases that are read today and must stay read the same way.
UNCHANGED = [
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до 15.01.2027",
        "460,80 грн", "15.01.2027", id="uk-plain",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nVencimiento: 15 de enero de 2027",
        "51,00 €", "15 de enero de 2027", id="es-month-name",
    ),
    pytest.param(
        "ТОВ «ВИГАДАНА ФІРМА»\nРахунок на оплату № 5 від 15 січня 2027 р.\n"
        "Разом:  10 000,00\nВсього із ПДВ: 12 000,00\n"
        "Всього найменувань 1, на суму 12 000,00 грн.",
        "12 000,00 грн.", "", id="uk-invoice-issue-date-is-not-due",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nПоточні показання від 01.12.2026: 132\n"
        "Разом до сплати: 460,80 грн\nСплатити до 15.12.2026\n"
        "Дата останньої оплати: 10.11.2026",
        "460,80 грн", "15.12.2026", id="uk-last-payment-date-is-not-due",
    ),
    pytest.param(
        "ТОВ «ВИГАДАНИЙ СЕРВІС»\nРахунок на оплату № 17 від 01.12.2026\n"
        "Разом без ПДВ: 1 000,00\nПДВ 20%: 200,00\nРазом до сплати: 1 200,00 грн\n"
        "Сплатити до 10.12.2026",
        "1 200,00 грн", "10.12.2026", id="uk-issue-date-beside-due",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nTotal due: 12.50 EUR\nPay by 2027-01-20",
        "12.50 EUR", "2027-01-20", id="en-two-decimals",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 27 000 грн. 50 коп.",
        "27 000 грн. 50 коп.", "", id="uk-kopecks",
    ),
    pytest.param(
        "ZMYŚLONE USŁUGI sp. z o.o.\nRazem: 246,00 zł\nW tym VAT: 46,00 zł\n"
        "Do zapłaty: 246,00 zł\nTermin płatności: 10.01.2027",
        "246,00 zł", "10.01.2027", id="pl-razem-and-do-zaplaty",
    ),
]  # fmt: skip


@pytest.mark.parametrize("text, total, due", UNCHANGED)
def test_values_read_today_stay_the_same(text: str, total: str, due: str) -> None:
    assert read(text) == (total, due)


# (text, total, due): nothing new may be invented; "" is the right answer there.
NEGATIVE = [
    # One decimal without a currency, meter readings, percentages, versions.
    pytest.param("КП «ВИГАДАНА ВОДА»\nРазом до сплати: 12,5", "", "", id="one-decimal-no-currency"),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 3.5", "", "", id="one-decimal-version-like"
    ),
    pytest.param("INVENTED POWER LTD\nTotal due: 21.5%", "", "", id="percentage"),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nПоказання лічильника: 12,5 м³\nРазом до сплати: 460,80 грн",
        "460,80 грн", "", id="meter-reading-comma",
    ),
    pytest.param(
        "INVENTED POWER LTD\nConsumption 12.5 kWh\nAmount due: 30.00 EUR",
        "30.00 EUR", "", id="meter-reading-kwh",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nVersion 3.5\nAmount due: 10.00 EUR",
        "10.00 EUR", "", id="version-number",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 12.5.2027", "", "", id="date-is-not-amount"
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nТелефон 067 123 45 67\nРазом до сплати: 460,80 грн\n"
        "Сплатити до 15.01.2027",
        "460,80 грн", "15.01.2027", id="phone-number",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nОсобовий рахунок: 1234 56 7890\nРазом до сплати: 460,80 грн",
        "460,80 грн", "", id="account-number",
    ),
    # Impossible spaced dates.
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nVencimiento: 99 . 99 . 2026",
        "51,00 €", "", id="spaced-impossible-99",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nVencimiento: 31 . 02 . 2027",
        "51,00 €", "", id="spaced-impossible-31-february",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nTotal a pagar: 51,00 €\nVencimiento: 15 / 13 / 2027",
        "51,00 €", "", id="spaced-impossible-month-13",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до 00 01 2027",
        "460,80 грн", "", id="spaces-only-day-zero",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до 1 234 567",
        "460,80 грн", "", id="spaces-only-reference-number",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\n"
        "Дата останньої оплати: 10 . 11 . 2026",
        "460,80 грн", "", id="spaced-last-payment-date-is-not-due",
    ),
    # Durations that are not deadlines.
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nМи працюємо 14 днів на місяць",
        "460,80 грн", "", id="uk-duration-not-deadline",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\n"
        "Протягом 14 днів з дати отримання ви можете відмовитися від договору",
        "460,80 грн", "", id="uk-withdrawal-period",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\n"
        "Протягом 14 днів після оплати нараховується пеня",
        "460,80 грн", "", id="uk-penalty-after-payment",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до 15.01.2027\n"
        "Договір діє протягом 30 днів",
        "460,80 грн", "15.01.2027", id="uk-contract-duration-keeps-due",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nTotal due: 10.00 EUR\nWithin 30 days you may cancel",
        "10.00 EUR", "", id="en-cancellation-period",
    ),
    pytest.param(
        "INVENTED HOSTING LTD\nAmount due: 10.00 EUR\nOur office is open 5 days a week",
        "10.00 EUR", "", id="en-opening-days",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом: 460,80 грн\nРазом: 500,00 грн",
        "", "", id="bare-razom-disagree",
    ),
    # A bare "Разом" before VAT is not the amount to pay.
    pytest.param(
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом:  10 000,00\nВсього із ПДВ: 12 000,00",
        "", "", id="bare-razom-before-vat",
    ),
    pytest.param(
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом без ПДВ: 10 000,00 грн\nПДВ 20%: 2 000,00 грн",
        "", "", id="razom-before-vat-label",
    ),
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом 12 позицій\nСплатити до 15.01.2027",
        "", "15.01.2027", id="bare-razom-count",
    ),
]  # fmt: skip


@pytest.mark.parametrize("text, total, due", NEGATIVE)
def test_no_new_false_values(text: str, total: str, due: str) -> None:
    assert read(text) == (total, due)


# Lines that disagree once the new values are read. On origin/main the relative
# term or the new label is not read, so the one value it does read is shown;
# once the new value is read, the two disagree and neither may be chosen.
DISAGREE = [
    pytest.param(
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до кінця місяця\n"
        "Сплатити до 15.01.2027",
        "КП «ВИГАДАНА ВОДА»\nРазом до сплати: 460,80 грн\nСплатити до кінця місяця",
        1, "15.01.2027", id="relative-and-date-disagree",
    ),
    pytest.param(
        "ZMYŚLONE CIEPŁO S.A.\nDo zapłaty: 312,45 zł\nTermin płatności: w ciągu 14 dni\n"
        "Termin płatności: 10.01.2027",
        "ZMYŚLONE CIEPŁO S.A.\nDo zapłaty: 312,45 zł\nTermin płatności: w ciągu 14 dni",
        1, "10.01.2027", id="pl-relative-and-date-disagree",
    ),
    pytest.param(
        "LUZ INVENTADA, S.A.\nImporte a pagar: 51,00 €\nTotal a pagar: 48,00 €",
        "LUZ INVENTADA, S.A.\nImporte a pagar: 51,00 €",
        0, "48,00 €", id="amount-labels-disagree",
    ),
]  # fmt: skip


@pytest.mark.parametrize("text, alone, field, old", DISAGREE)
def test_values_that_disagree_are_not_chosen_between(
    text: str, alone: str, field: int, old: str
) -> None:
    got = read(text)[field]
    if read(alone)[field]:
        # The new value is read, so the bill gives two different values.
        assert got == ""
    else:
        assert got in ("", old)


def test_a_relative_term_is_never_turned_into_a_calendar_date() -> None:
    """Whatever is shown for a relative term is the term itself, not a computed date."""
    checked = 0
    for param in POSITIVE:
        if "relative" not in str(param.id):
            continue
        text, _, due = param.values
        got = read(text)[1]
        if got:
            checked += 1
            assert got == due, param.id
    if not checked:
        pytest.xfail(RELATIVE)


def test_every_value_shown_is_written_in_the_bill() -> None:
    for param in POSITIVE:
        text, _, _ = param.values
        total, due = read(text)
        for value in (total, due):
            assert not value or " ".join(value.split()) in " ".join(text.split()), param.id


def test_the_block_shows_a_relative_term_as_written() -> None:
    found = bill_block.find(
        {"format": "pdf", "text": "Amount due: 10.00 EUR\nPlease pay within 14 days"}
    )
    if found is None or not found.due:
        pytest.xfail(RELATIVE)
    assert "due date: within 14 days" in bill_block.block([found], "en")
