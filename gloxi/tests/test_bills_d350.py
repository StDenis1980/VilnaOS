# SPDX-License-Identifier: GPL-3.0-or-later
"""A sum before tax is never shown as the amount to pay (D350).

The fallback labels ("IMPORTE TOTAL", a bare "Разом" or "Razem") are read only
when no line with the words of the total is there. On many bills they are the
sum before tax. The larger-sum check does not see that when the total with the
tax is lost or misread, or when only the tax itself is printed.

* ``BEFORE_TAX``: invented bills where the bill shows that the fallback sum is
  before tax (a tax added, or a sum with the tax named). The total must stay
  undetermined (""), never the sum before tax.
* ``STILL_TOTAL``: invented bills where the fallback sum is the amount to pay
  (no tax, a tax of zero, a tax that is part of the sum, no tax at all). It
  stays shown as written.
* ``READ_TOTAL``: invented bills whose total line is readable; the total is
  shown as written, whatever else the bill says about tax.

All companies, people and numbers are invented. Nothing here uses the network.
"""

from __future__ import annotations

import time

import pytest

from gloxi import bill_block


def read(text: str) -> tuple[str, str]:
    """(total, due) shown for ``text`` as a photo read by files_read."""
    found = bill_block.find({"format": "image", "text": text})
    return (found.total, found.due) if found else ("", "")


# (id, text, sums before tax that must not be shown)
BEFORE_TAX = [
    # Ukrainian: "Всього із ПДВ" is there, but its sum is lost or misread.
    ("uk-gross-empty", "ТОВ «ВИГАДАНА ФІРМА»\nРазом:  10 000,00\nВсього із ПДВ:", ["10 000,00"]),
    (
        "uk-gross-damaged",
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом:  10 000,00\nВсього із ПДВ: l2 000,00",
        ["10 000,00"],
    ),
    (
        "uk-gross-next-line-damaged",
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом\n10 000,00\nВсього із ПДВ\nl2 000,00",
        ["10 000,00"],
    ),
    ("uk-gross-z-pdv-empty",
     "ФОП Вигаданий Продавець\nРазом: 3 500,00\nРазом з ПДВ:", ["3 500,00"]),
    (
        "uk-gross-label-damaged",
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом:  10 000,00\nBcьoгo із ПДВ: l2 000,00",
        ["10 000,00"],
    ),
    ("uk-gross-pipe",
     "ТОВ «ВИГАДАНА ФІРМА»\nРазом | 10 000,00\nВсього із ПДВ | l2 000,00", ["10 000,00"]),
    # Ukrainian: only the VAT is printed besides the bare "Разом".
    ("uk-vat-only", "КП «ВИГАДАНА ВОДА»\nРазом: 384,00 грн\nПДВ 20%: 76,80 грн", ["384,00 грн"]),
    ("uk-vat-damaged", "КП «ВИГАДАНА ВОДА»\nРазом: 384,00 грн\nПДВ 20%: 7b,8O грн", ["384,00 грн"]),
    ("uk-vat-next-line",
     "КП «ВИГАДАНА ВОДА»\nРазом: 384,00 грн\nПДВ 20%\n76,80 грн", ["384,00 грн"]),
    ("uk-vat-rate-only", "КП «ВИГАДАНА ВОДА»\nРазом: 384,00 грн\nСтавка ПДВ 20%", ["384,00 грн"]),
    (
        "uk-vat-label-latin",
        "КП «ВИГАДАНА ВОДА»\nРазом: 384,00 грн\nПДB 20%: 76,80 грн",
        ["384,00 грн"],
    ),
    # Polish: a bare "Razem" before VAT, the "Do zapłaty" line lost.
    (
        "pl-vat-only",
        "ZMYŚLONE CIEPŁO S.A.\nRazem: 254,02 zł\nVAT 23%: 58,43 zł\nTermin płatności: 10.01.2027",
        ["254,02 zł"],
    ),
    ("pl-vat-damaged", "ZMYŚLONE CIEPŁO S.A.\nRazem: 254,02 zł\nVAT 23%: 5B,43 zł", ["254,02 zł"]),
    (
        "pl-vat-label-lookalike",
        "ZMYŚLONE CIEPŁO S.A.\nRazem: 254,02 zł\nVАT 23%: 58,43 zł",
        ["254,02 zł"],
    ),
    ("pl-brutto-empty",
     "ZMYŚLONE USŁUGI sp. z o.o.\nRazem: 254,02 zł\nRazem brutto:", ["254,02 zł"]),
    (
        "pl-brutto-damaged",
        "ZMYŚLONE USŁUGI sp. z o.o.\nRazem: 254,02 zł\nRazem brutto: 3l2,45 zł",
        ["254,02 zł"],
    ),
    # Spanish: "IMPORTE TOTAL" is the sum before tax when an IVA line is there.
    (
        "es-iva-only",
        "LUZ INVENTADA S.A.U.\nIMPORTE TOTAL 40,00 €\nIVA 21% 8,40 €\nFecha de cargo: 3/03/2027",
        ["40,00 €"],
    ),
    ("es-iva-damaged", "LUZ INVENTADA S.A.U.\nIMPORTE TOTAL 40,00 €\nIVA 21% B,4O €", ["40,00 €"]),
    ("es-iva-label-damaged",
     "LUZ INVENTADA S.A.U.\nIMPORTE TOTAL 40,00 €\n1VA 21% 8,40 €", ["40,00 €"]),
    ("es-igic", "LUZ INVENTADA S.A.U.\nIMPORTE TOTAL 40,00 €\nIGIC 7% 2,80 €", ["40,00 €"]),
]  # fmt: skip

# (id, text, total shown as written)
STILL_TOTAL = [
    ("uk-bare-only", "КП «ВИГАДАНА ВОДА»\nРазом: 460,80 грн\nСплатити до 15.01.2027", "460,80 грн"),
    ("uk-vat-zero", "КП «ВИГАДАНА ВОДА»\nРазом: 460,80 грн\nПДВ 0%: 0,00 грн", "460,80 грн"),
    (
        "uk-vat-included",
        "КП «ВИГАДАНА ВОДА»\nРазом: 460,80 грн\nу тому числі ПДВ 20%: 76,80 грн",
        "460,80 грн",
    ),
    ("uk-vat-included-short",
     "КП «ВИГАДАНА ВОДА»\nРазом: 460,80 грн\nв т.ч. ПДВ: 76,80 грн", "460,80 грн"),
    ("uk-no-vat", "ФОП Вигаданий Продавець\nБез ПДВ\nРазом: 384,00 грн", "384,00 грн"),
    ("uk-not-vat-payer",
     "ФОП Вигаданий Продавець\nНе є платником ПДВ\nРазом: 384,00 грн", "384,00 грн"),
    ("uk-item-without-vat", "Послуга без ПДВ\nРазом: 384,00 грн", "384,00 грн"),
    (
        "pl-vat-included",
        "ZMYŚLONE USŁUGI sp. z o.o.\nLp. Nazwa  Ilość  Cena netto  VAT  Wartość brutto\n"
        "1  Usługa przykładowa  1  200,00  23%  246,00\nRazem: 246,00 zł\n"
        "W tym VAT: 46,00 zł\nTermin płatności: 10.01.2027",
        "246,00 zł",
    ),
    ("pl-vat-exempt", "ZMYŚLONE USŁUGI sp. z o.o.\nZwolniony z VAT\nRazem: 254,02 zł", "254,02 zł"),
    ("es-loose-alone",
     "AGUA INVENTADA, S.L.\nIMPORTE TOTAL 40,00 €\nLectura actual 1234,00", "40,00 €"),
    ("es-iva-included",
     "AGUA INVENTADA, S.L.\nIMPORTE TOTAL 48,40 €\nIVA incluido 8,40 €", "48,40 €"),
]  # fmt: skip

# (id, text, total shown as written)
READ_TOTAL = [
    (
        "uk-total-read",
        "КП «ВИГАДАНА ВОДА»\nРазом: 384,00 грн\nПДВ 20%: 76,80 грн\nРазом до сплати: 460,80 грн",
        "460,80 грн",
    ),
    (
        "uk-invoice-read",
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом:  10 000,00\nВсього із ПДВ: 12 000,00\n"
        "Всього найменувань 1, на суму 12 000,00 грн.",
        "12 000,00 грн.",
    ),
    (
        "pl-total-read",
        "ZMYŚLONE CIEPŁO S.A.\nRazem: 254,02 zł\nVAT 23%: 58,43 zł\nDo zapłaty: 312,45 zł",
        "312,45 zł",
    ),
    (
        "es-total-read",
        "LUZ INVENTADA S.A.U.\nIMPORTE FACTURA: 48,40 €\nIMPORTE TOTAL 40,00\nIVA 21% 8,40",
        "48,40 €",
    ),
    (
        "en-total-read",
        "INVENTED HOSTING LTD\nSubtotal 40.00 EUR\nVAT 21% 8.40 EUR\nTotal due: 48.40 EUR",
        "48.40 EUR",
    ),
]  # fmt: skip

# The total line is there but lost its sum: undetermined already on origin/main.
UNDETERMINED = [
    (
        "es-total-line-lost-sum",
        "LUZ INVENTADA S.A.U.\nIMPORTE FACTURA:\nIMPORTE TOTAL 40,00\nIVA 21% 8,40",
    ),
    (
        "uk-total-line-lost-sum",
        "ТОВ «ВИГАДАНА ФІРМА»\nРазом:  10 000,00\nВсього найменувань 1, на суму",
    ),
]


def _before_tax_params() -> list:
    return [pytest.param(text, pretax, id=name) for name, text, pretax in BEFORE_TAX]


@pytest.mark.parametrize("text", [t for _, t in UNDETERMINED], ids=[c[0] for c in UNDETERMINED])
def test_a_total_line_without_its_sum_stays_undetermined(text: str) -> None:
    assert read(text)[0] == ""


def test_the_cases_are_invented_and_distinct() -> None:
    ids = (
        [c[0] for c in BEFORE_TAX]
        + [c[0] for c in STILL_TOTAL]
        + [c[0] for c in READ_TOTAL]
        + [c[0] for c in UNDETERMINED]
    )
    assert len(ids) == len(set(ids))
    for _, text, pretax in BEFORE_TAX:
        assert pretax and all(p in text for p in pretax)
    for _, text, total in [*STILL_TOTAL, *READ_TOTAL]:
        assert total in text


@pytest.mark.parametrize("text, pretax", _before_tax_params())
def test_a_sum_before_tax_is_never_the_total(text: str, pretax: list[str]) -> None:
    total = read(text)[0]
    assert total == "", f"total {total!r}"
    assert total not in pretax


@pytest.mark.parametrize(
    "text, pretax", [(t, p) for _, t, p in BEFORE_TAX], ids=[c[0] for c in BEFORE_TAX]
)
def test_the_block_does_not_show_a_sum_before_tax(text: str, pretax: list[str]) -> None:
    found = bill_block.find({"format": "image", "text": text})
    if found is None:
        # Nothing read at all: no block, so no sum is shown.
        return
    for lang in ("uk", "en", "es", "pl"):
        shown = bill_block.block([found], lang)
        label = bill_block.WORDS[lang][4]
        for p in pretax:
            assert f"{label}: {p}" not in shown


@pytest.mark.parametrize(
    "text, total", [(t, v) for _, t, v in STILL_TOTAL], ids=[c[0] for c in STILL_TOTAL]
)
def test_a_fallback_sum_that_is_the_total_stays_shown(text: str, total: str) -> None:
    assert read(text)[0] == total


@pytest.mark.parametrize(
    "text, total", [(t, v) for _, t, v in READ_TOTAL], ids=[c[0] for c in READ_TOTAL]
)
def test_a_readable_total_is_shown_as_written(text: str, total: str) -> None:
    assert read(text)[0] == total


# --- D381: further uncertain totals --------------------------------------------
D381_DUE = "Due date: 03/03/2027"

# (bill lines) whose total the bill itself shows to be uncertain.
D381_UNCERTAIN = [
    # The total line itself names a sum before tax.
    "До сплати без ПДВ: 100,00 грн\nПДВ 20%: 20,00 грн",
    "До сплати: 100,00 грн (без ПДВ)\nПДВ 20%: 20,00 грн",
    "Amount due excluding VAT: 100.00 EUR",
    "Total due before tax: 100.00 EUR",
    "Total due: 100.00 EUR + VAT",
    "Total due: 100.00 EUR (net)",
    "Amount due excluding VAT:\n100.00 EUR",
    "Total a pagar sin IVA: 100,00 €\nIVA 21%: 21,00 €",
    "Total a pagar neto: 100,00 €",
    "Do zapłaty netto: 100,00 zł",
    "IMPORTE TOTAL 100,00 € (neto)",
    # A separate Ukrainian summary line is damaged, empty or different.
    "Разом: 10 000,00 грн\nВсього: l2 000,00 грн",
    "Разом: 10 000,00 грн\nВсього:",
    "Разом: 10 000,00 грн\nУсього | ???",
    "Разом: 10 000,00 грн\nBcьoгo: ???",
    "Разом: 10 000,00 грн\nВсьго: ???",
    "Разом: 10 000,00 грн\nВсього:\n???",
    "Разом: 10 000,00 грн\nВсього найменування 1, на суму ???",
    "Разом: 10 000,00 грн\nВсього: 8 000,00 грн",
    "IMPORTE TOTAL 100,00 €\nВсього: ???",
    "До сплати: 12 000,00 грн\nВсього найменувань 1, на суму l5 000,00 грн",
    "Amount due: 120.00 EUR\nTotal due: 15O.00 EUR",
    # Unread characters next to the amount.
    "До сплати: ??? 120,00 грн",
    "До сплати: 1? 120,00 грн",
    "Total due: 120.00? EUR",
    "Total due: \ufffd120.00 EUR",
    "Разом: ??? 120,00 грн",
    # The same digits with different signs.
    "Amount due: -120.00 EUR\nTotal due: 120.00 EUR",
]

# (bill lines, total): similar words that must NOT trigger the new rules.
D381_UNCHANGED = [
    ("Total due: 120.00 EUR", "120.00 EUR"),
    ("Total due (VAT included): 120.00 EUR", "120.00 EUR"),
    ("Total due: 120.00 EUR (including VAT 20.00 EUR)", "120.00 EUR"),
    ("Total due: 120.00 EUR\nSubtotal excluding VAT: 100.00 EUR", "120.00 EUR"),
    ("Subtotal before tax: 100.00 EUR\nTotal due: 120.00 EUR", "120.00 EUR"),
    ("Total due for Internet service: 120.00 EUR", "120.00 EUR"),
    ("Total due: 120.00 EUR (network fee)", "120.00 EUR"),
    ("Total due: 100.00 EUR (without VAT)", "100.00 EUR"),
    ("До сплати: 100,00 грн (без ПДВ)\nПДВ 0%: 0,00 грн", "100,00 грн"),
    ("До сплати (з ПДВ): 120,00 грн", "120,00 грн"),
    ("Total a pagar (IVA incluido): 121,00 €", "121,00 €"),
    ("Do zapłaty (brutto): 123,00 zł", "123,00 zł"),
    ("Разом: 120,00 грн\nВсього позицій: 2", "120,00 грн"),
    ("Разом: 120,00 грн\nВсього найкращого!", "120,00 грн"),
    ("Разом: 120,00 грн\nДякуємо за все від усіх", "120,00 грн"),
    ("Разом: 120,00 грн\nВсього: 120,00 грн", "120,00 грн"),
    ("Разом: 120,00 грн\nВсього:\n120,00 грн", "120,00 грн"),
    ("Разом: 120,00 грн\nУсього днів користування: 30", "120,00 грн"),
    ("До сплати: 120,00 грн\nВсього позицій: 3", "120,00 грн"),
    (
        "До сплати: 120,00 грн\nВсього найменувань 1, на суму 120,00 грн",
        "120,00 грн",
    ),
    ("До сплати: 120,00 грн\nДо сплати:", "120,00 грн"),
    ("Показання лічильника: ???\nДо сплати: 120,00 грн", "120,00 грн"),
    ("Спожито 12 м?\nДо сплати: 120,00 грн", "120,00 грн"),
    ("Total due? 120.00 EUR", "120.00 EUR"),
    ("Total due: 120.00 EUR. Questions?", "120.00 EUR"),
    ("Amount due: -120.00 EUR\nTotal due: -120.00 EUR", "-120.00 EUR"),
    ("Total due: -120.00 EUR", "-120.00 EUR"),
    ("Do zapłaty:\n312,45 zł", "312,45 zł"),
]


def _d381_text(lines: str) -> str:
    return f"INVENTED SUPPLY LTD\n{lines}\n{D381_DUE}"


def _d381_bill(lines: str) -> bill_block.Bill:
    found = bill_block.find({"format": "pdf", "text": _d381_text(lines)})
    assert found is not None
    return found


@pytest.mark.parametrize("lines", D381_UNCERTAIN)
def test_an_uncertain_total_is_not_shown_as_a_number(lines: str) -> None:
    found = _d381_bill(lines)
    assert found.total == ""
    assert found.due == "03/03/2027"
    for lang, words in bill_block.WORDS.items():
        shown = bill_block.block([found], lang)
        expected = f"{words[4]}: {words[3]} ({bill_block.UNCERTAIN_TOTAL[lang]})"
        assert expected in shown.splitlines()


@pytest.mark.parametrize("lines, total", D381_UNCHANGED)
def test_similar_wording_keeps_a_certain_total(lines: str, total: str) -> None:
    found = _d381_bill(lines)
    assert found.total == total
    shown = bill_block.block([found], "en")
    assert bill_block.UNCERTAIN_TOTAL["en"] not in shown


def test_uncertain_text_is_in_every_language_of_the_block() -> None:
    assert set(bill_block.UNCERTAIN_TOTAL) == set(bill_block.WORDS)
    bill = bill_block.Bill("", "03/03/2027")
    assert "до сплати: не визначено (підсумок непевний)" in bill_block.block([bill], "uk")
    assert "a pagar: no encontrado (el total es incierto)" in bill_block.block([bill], "es")
    assert "to pay: not found (the total is uncertain)" in bill_block.block([bill], "xx")
    other = bill_block.block([bill_block.Bill("1,00 грн", "")], "uk")
    assert "строк оплати: не визначено" in other.splitlines()


@pytest.mark.parametrize(
    "line",
    ["Всього: " + "?" * 20_000, "Всього " * 5_000, "Total due: " + "net " * 5_000 + "1.00 EUR"],
    ids=["masks", "summaries", "words"],
)
def test_long_lines_are_read_quickly(line: str) -> None:
    start = time.process_time()
    bill_block.from_text(_d381_text("Разом: 120,00 грн\n" + line))
    assert time.process_time() - start < 10
