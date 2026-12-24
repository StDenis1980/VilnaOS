# SPDX-License-Identifier: GPL-3.0-or-later
"""The amount to pay and the due date read from 120 synthetic bills in uk, es and pl (D262).

The bills are in ``tests/data/bills_d262.json``: 40 per language, all companies,
people, accounts and references invented. They cover several amounts on one bill
(subtotal, VAT, previous balance, prepayment, penalty), number formats (comma or
dot as the decimal mark, space, no-break space, narrow no-break space or dot as
the thousands separator, currency before or after the sum), date formats
(DD.MM.YYYY, DD/MM/YYYY, DD-MM-YYYY, YYYY-MM-DD, two-digit years, month names),
issue date against due date, relative due terms, layouts and wordings.

The expected values are what a person reads in the document, as written. Where
``gloxi.bill_block`` on origin/main does not read them, the case asserts the
right value and is marked ``xfail(strict=True)``, so a fix shows up as XPASS.
``report()`` lists every bill whose amount or due date was not read or was misread.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from gloxi import bill_block

DATA = Path(__file__).parent / "data" / "bills_d262.json"
LANGS = ("uk", "es", "pl")
PER_LANG = 40
CATEGORIES = frozenset(
    {"simple", "vat", "previous_balance", "number_format", "date_format",
     "issue_vs_due", "relative_due", "layout", "wording", "edge"}
)  # fmt: skip

# Bills that origin/main does not read as a person does: id -> why (strict xfail).
KNOWN_GAPS = {
    "uk-14": "an amount with one decimal digit (460,8 грн) is not read",
    "uk-19": "a date with spaces around the dots (15. 01. 2027) is not read",
    "uk-23": "a relative due term (до кінця місяця) is not read",
    "uk-24": "a relative due term (до 10 числа наступного місяця) is not read",
    "uk-29": "the due cue «Останній день оплати» is not known",
    "uk-30": "the due cue «Оплатіть, будь ласка, до» is not known",
    "es-19": "a date with spaces around the slashes (15 / 01 / 2027) is not read",
    "es-24": "a relative due term (antes de fin de mes) is not read",
    "es-25": "a relative due term (30 días desde la fecha de la factura) is not read",
    "es-30": "the cues «Importe a pagar» and «Fecha de pago» are not known",
    "es-31": "the due cue «Domiciliación bancaria el» is not known",
    "es-37": "the minus sign of a refund (-12,00 €) is dropped",
    "pl-21": "a relative due term (w ciągu 14 dni) is not read",
    "pl-22": "a relative due term (do końca miesiąca) is not read",
    "pl-26": "the due cue «Termin zapłaty» is not known",
    "pl-27": "the total cue «Należność ogółem» is not known",
    "pl-34": "the minus sign of a correction (-23,00 zł) is dropped",
}

_SPACES = str.maketrans({"\u00a0": " ", "\u202f": " "})
_NUMERIC_DATE = re.compile(r"\d{1,4}\s*[./-]\s*\d{1,2}\s*[./-]\s*\d{2,4}")


def load() -> list[dict[str, str]]:
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    bills = doc["bills"]
    assert isinstance(bills, list)
    return bills


BILLS = load()


def _norm(value: str) -> str:
    return " ".join(value.translate(_SPACES).split())


def same_amount(expected: str, got: str) -> bool:
    """As written, spaces of any kind counted as one; the sign is part of the amount."""
    return _norm(expected) == _norm(got)


def same_due(expected: str, got: str) -> bool:
    """As written; the same numeric date in another separator style counts as read."""
    if _norm(expected) == _norm(got):
        return True
    if _NUMERIC_DATE.fullmatch(_norm(expected)) and _NUMERIC_DATE.fullmatch(_norm(got)):
        return re.sub(r"\D", "", expected) == re.sub(r"\D", "", got)
    return False


def read(bill: dict[str, str]) -> tuple[str, str]:
    """(total, due) that the program shows for the bill, as a PDF read by files_read."""
    found = bill_block.find({"format": "pdf", "text": bill["text"]})
    return (found.total, found.due) if found else ("", "")


def verdict(expected: str, got: str, same: bool) -> str:
    """ok, not_read, misread, invented (a value where the bill has none) or absent."""
    if same:
        return "ok" if expected else "absent"
    if not got:
        return "not_read"
    if not expected:
        return "invented"
    return "misread"


def evaluate(bill: dict[str, str]) -> dict[str, str]:
    total, due = read(bill)
    return {
        "total_got": total,
        "due_got": due,
        "total": verdict(bill["total"], total, same_amount(bill["total"], total)),
        "due": verdict(bill["due"], due, same_due(bill["due"], due)),
    }


def report(bills: list[dict[str, str]] | None = None) -> str:
    """A Markdown table of the bills whose amount or due date was not read right."""
    rows = []
    for bill in BILLS if bills is None else bills:
        got = evaluate(bill)
        if got["total"] in ("ok", "absent") and got["due"] in ("ok", "absent"):
            continue
        rows.append(
            f"| {bill['id']} | {bill['category']} | {got['total']} | "
            f"{bill['total'] or '—'} | {got['total_got'] or '—'} | {got['due']} | "
            f"{bill['due'] or '—'} | {got['due_got'] or '—'} | {bill['note'] or ''} |"
        )
    head = (
        "| id | category | total | expected total | read total | due | expected due | "
        "read due | note |\n| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    )
    return "\n".join([head, *rows])


def _params() -> list[object]:
    params = []
    for bill in BILLS:
        marks = []
        if bill["id"] in KNOWN_GAPS:
            marks.append(pytest.mark.xfail(strict=True, reason=KNOWN_GAPS[bill["id"]]))
        params.append(pytest.param(bill, marks=marks, id=bill["id"]))
    return params


def test_the_set_has_forty_bills_per_language() -> None:
    counts = Counter(bill["lang"] for bill in BILLS)
    assert counts == Counter(dict.fromkeys(LANGS, PER_LANG))
    ids = [bill["id"] for bill in BILLS]
    assert len(ids) == len(set(ids)) == PER_LANG * len(LANGS)
    assert {bill["category"] for bill in BILLS} <= CATEGORIES
    # Every language covers every category of the task.
    for lang in LANGS:
        cats = {bill["category"] for bill in BILLS if bill["lang"] == lang}
        assert cats == CATEGORIES, lang


def test_the_expected_values_are_written_in_the_bill() -> None:
    """The ground truth is in the document: no expected value is made up by the set."""
    for bill in BILLS:
        text = _norm(bill["text"])
        for field in ("total", "due"):
            value = _norm(bill[field])
            if not value:
                continue
            if field == "due" and value not in text:
                # The same date may be written twice in two styles.
                digits = re.sub(r"\D", "", value)
                assert digits and any(
                    re.sub(r"\D", "", m) == digits for m in re.findall(r"[\d./\s-]+", text)
                ), bill["id"]
            else:
                assert value in text, (bill["id"], field)


def test_the_known_gaps_are_bills_of_the_set() -> None:
    ids = {bill["id"] for bill in BILLS}
    assert set(KNOWN_GAPS) <= ids


@pytest.mark.parametrize("bill", _params())
def test_amount_to_pay_and_due_date(bill: dict[str, str]) -> None:
    total, due = read(bill)
    assert same_amount(bill["total"], total), (
        f"{bill['id']}: total {total!r}, expected {bill['total']!r}"
    )
    assert same_due(bill["due"], due), f"{bill['id']}: due {due!r}, expected {bill['due']!r}"


@pytest.mark.parametrize("lang", LANGS)
def test_the_block_shows_what_was_read_in_the_language(lang: str) -> None:
    """Whatever is read is shown as written, and a missing value is said to be missing."""
    unknown = bill_block.WORDS[lang][3]
    for bill in BILLS:
        if bill["lang"] != lang:
            continue
        found = bill_block.find({"format": "pdf", "text": bill["text"]})
        if found is None:
            continue
        shown = bill_block.block([found], lang)
        assert f": {found.total or unknown}" in shown, bill["id"]
        assert f": {found.due or unknown}" in shown, bill["id"]


def test_no_bill_shows_a_value_that_is_not_in_it() -> None:
    """Nothing is guessed: every value shown is written in the document."""
    for bill in BILLS:
        total, due = read(bill)
        text = _norm(bill["text"])
        if total:
            bare = _norm(total).lstrip("-−")
            assert bare in text or _norm(total).replace(" ", "\u00a0") in bill["text"], bill["id"]
        if due:
            assert _norm(due) in text, bill["id"]


def test_the_report_lists_exactly_the_known_gaps() -> None:
    listed = {line.split("|")[1].strip() for line in report().splitlines()[2:]}
    assert listed == set(KNOWN_GAPS)
