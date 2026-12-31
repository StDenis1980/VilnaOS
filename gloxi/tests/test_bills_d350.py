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

import pytest

from gloxi import bill_block

# On origin/main these fallback sums are shown although the bill shows a tax.
FIXED = "_fallback_before_tax" in dir(bill_block)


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
    params = []
    for name, text, pretax in BEFORE_TAX:
        marks = ()
        if not FIXED:
            marks = pytest.mark.xfail(strict=True, reason="sum before tax shown as the total")
        params.append(pytest.param(text, pretax, marks=marks, id=name))
    return params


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
    if found is None or not FIXED and found.total in pretax:
        # Nothing read, or the known gap of origin/main checked above.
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
