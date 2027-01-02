# SPDX-License-Identifier: GPL-3.0-or-later
"""A damaged total line leaves the total undetermined, never the sum before tax (D323, #863).

The bills are in ``tests/data/bills_d323.json``: invented bills in es, uk, pl and en
as OCR reads them from a skewed photo (broken spacing, merged columns, O/0, l/1,
S/5, B/8, broken diacritics, Latin look-alikes in Cyrillic words).

* ``correct``: the line of the total is readable; the amount to pay is shown as written.
* ``damaged``: the label or the sum of the total line is damaged; the total is
  undetermined (``Bill.total == ""``, shown as "не визначено" / "not found"), and no
  sum before tax ("IMPORTE TOTAL", a bare "Разом" or "Razem") is shown instead.

The total of every damaged bill must be undetermined. Nothing here uses the network.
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


def read(text: str) -> tuple[str, str]:
    """(total, due) shown for ``text`` as a photo read by files_read."""
    found = bill_block.find({"format": "image", "text": text})
    return (found.total, found.due) if found else ("", "")


def _damaged_params() -> list:
    return [pytest.param(bill, id=bill["id"]) for bill in DAMAGED]


def test_the_fixture_set_is_consistent() -> None:
    assert DOC["spdx"] == "GPL-3.0-or-later"
    ids = [b["id"] for b in BILLS]
    assert len(ids) == len(set(ids))
    assert {b["kind"] for b in BILLS} == {"correct", "damaged"}
    assert {b["lang"] for b in BILLS} >= {"es", "uk"}
    assert len(DAMAGED) == 27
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
    return [pytest.param(bill, id=bill["id"]) for bill in DAMAGED]


@pytest.mark.parametrize("bill", _pretax_params())
def test_a_sum_before_tax_is_never_shown_as_the_total(bill: dict) -> None:
    """In particular, the total must not be a sum before tax."""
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
