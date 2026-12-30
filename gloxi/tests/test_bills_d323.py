# SPDX-License-Identifier: GPL-3.0-or-later
"""A damaged total line leaves the total undetermined, never the sum before tax (D323, #863).

The bills are in ``tests/data/bills_d323.json``: invented bills in es, uk, pl and en
as OCR reads them from a skewed photo (broken spacing, merged columns, O/0, l/1,
S/5, B/8, broken diacritics, Latin look-alikes in Cyrillic words).

* ``correct``: the line of the total is readable; the amount to pay is shown as written.
* ``damaged``: the label or the sum of the total line is damaged; the total is
  undetermined (``Bill.total == ""``, shown as "не визначено" / "not found"), and no
  sum before tax ("IMPORTE TOTAL", a bare "Разом" or "Razem") is shown instead.

A damaged bill that ``origin/main`` still reads wrongly is listed in
``NEEDS_CHANGE`` and marked ``xfail(strict=True)`` while the module does not have
the proposed change of the delivery (``_total_lines``); with that change every
test passes. Nothing here uses the network.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from gloxi import bill_block

DATA = Path(__file__).parent / "data" / "bills_d323.json"
DOC = json.loads(DATA.read_text(encoding="utf-8"))
BILLS: list[dict] = DOC["bills"]
CORRECT = [b for b in BILLS if b["kind"] == "correct"]
DAMAGED = [b for b in BILLS if b["kind"] == "damaged"]

# The proposed change adds this helper; without it the gaps below are still open.
FIXED = hasattr(bill_block, "_total_lines")

# Damaged bills whose total origin/main does not yet leave undetermined.
NEEDS_CHANGE = frozenset(
    {
        "es-dmg-02", "es-dmg-03", "es-dmg-04", "es-dmg-05", "es-dmg-06", "es-dmg-07",
        "es-dmg-08", "es-dmg-09", "es-dmg-10", "es-dmg-11", "es-dmg-12", "es-dmg-13",
        "es-dmg-15", "uk-dmg-01", "uk-dmg-02", "uk-dmg-04", "uk-dmg-07", "uk-dmg-08",
        "pl-dmg-01", "pl-dmg-02", "en-dmg-01", "en-dmg-02",
    }
)  # fmt: skip
# Of NEEDS_CHANGE, these show a piece of the misread sum, not a sum before tax.
PIECE_ONLY = frozenset({"uk-dmg-02", "uk-dmg-07", "en-dmg-01", "en-dmg-02"})


def read(text: str) -> tuple[str, str]:
    """(total, due) shown for ``text`` as a photo read by files_read."""
    found = bill_block.find({"format": "image", "text": text})
    return (found.total, found.due) if found else ("", "")


def _damaged_params() -> list:
    params = []
    for bill in DAMAGED:
        marks = ()
        if bill["id"] in NEEDS_CHANGE and not FIXED:
            marks = pytest.mark.xfail(
                strict=True, reason="damaged total line: proposed change of D323"
            )
        params.append(pytest.param(bill, marks=marks, id=bill["id"]))
    return params


def test_the_fixture_set_is_consistent() -> None:
    assert DOC["spdx"] == "GPL-3.0-or-later"
    ids = [b["id"] for b in BILLS]
    assert len(ids) == len(set(ids))
    assert {b["kind"] for b in BILLS} == {"correct", "damaged"}
    assert {b["lang"] for b in BILLS} >= {"es", "uk"}
    assert {b["id"] for b in DAMAGED} >= NEEDS_CHANGE
    for bill in CORRECT:
        assert bill["total"], bill["id"]
        assert bill["total"] in bill["text"], bill["id"]
    for bill in DAMAGED:
        assert bill["total"] == "", bill["id"]


@pytest.mark.parametrize("bill", CORRECT, ids=[b["id"] for b in CORRECT])
def test_a_readable_total_is_still_shown_as_written(bill: dict) -> None:
    assert read(bill["text"])[0] == bill["total"]


@pytest.mark.parametrize("bill", _damaged_params())
def test_a_damaged_total_line_leaves_the_total_undetermined(bill: dict) -> None:
    assert read(bill["text"])[0] == ""


def _pretax_params() -> list:
    params = []
    for bill in DAMAGED:
        marks = ()
        # On origin/main these show the sum before tax (or a piece of the sum).
        if bill["id"] in NEEDS_CHANGE and bill["id"] not in PIECE_ONLY and not FIXED:
            marks = pytest.mark.xfail(
                strict=True, reason="sum before tax shown: proposed change of D323"
            )
        params.append(pytest.param(bill, marks=marks, id=bill["id"]))
    return params


@pytest.mark.parametrize("bill", _pretax_params())
def test_a_sum_before_tax_is_never_shown_as_the_total(bill: dict) -> None:
    """Even where the total is not yet undetermined, it must not be a sum before tax."""
    assert read(bill["text"])[0] not in bill["pretax"], bill["id"]


@pytest.mark.parametrize("bill", _damaged_params())
def test_the_block_says_the_total_is_not_determined(bill: dict) -> None:
    found = bill_block.find({"format": "image", "text": bill["text"]})
    if found is None:
        # Nothing read at all: no block, so no sum is shown.
        return
    lang = bill["lang"]
    shown = bill_block.block([found], lang)
    label, unknown = bill_block.WORDS[lang][4], bill_block.WORDS[lang][3]
    assert f"{label}: {unknown}" in shown
    for pretax in bill["pretax"]:
        assert f"{label}: {pretax}" not in shown


def test_the_known_863_case_stays_undetermined() -> None:
    text = "IMP0RTE FACTVRA 48,40 €\nIMPORTE TOTAL 40,00\nIVA 21% 8,40\nVencimiento 03/03/2027"
    assert read(text) == ("", "03/03/2027")
    alone = "IMPORTE TOTAL 40,00 €\nLectura actual 1234,00"
    assert read(alone)[0] == "40,00 €"


def test_every_total_shown_is_written_in_the_bill() -> None:
    for bill in BILLS:
        total = read(bill["text"])[0]
        assert not total or total in bill["text"], bill["id"]
