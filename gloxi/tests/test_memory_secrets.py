# SPDX-License-Identifier: GPL-3.0-or-later
"""What the memory and the import refuse to keep. Every value is invented."""

from __future__ import annotations

import pytest
from helpers import FakeKeys

from gloxi import memory_import as imp
from gloxi.memory import Memory, history_safe

# Joined from pieces so the repository's own scanners do not take them for real.
PASSWORD = "Hunter2" + "secret"
AWS = "wJalrXUtnF" + "EMI/K7MDENG" + "/bPxRfiCY" + "EXAMPLEKEY"
PASSPORT = "FA" + "1234567"
IBAN = " ".join(["ES" + "91", "2100", "0418", "45", "0200051332"])
PHRASE = "abandon ability able about above absent absorb abstract absurd abuse access accident"


@pytest.mark.parametrize(
    ("text", "piece"),
    [
        (f"- My password is\n  {PASSWORD}", PASSWORD),
        (f"Password:\n{PASSWORD}", PASSWORD),
        ("- Мій пароль:\n  Kvitka7731", "Kvitka7731"),
        ("- Recovery codes:\n  1234-5678\n  2345-6789", "2345-6789"),
        ("- my card is 4111 1111\n  1111 1111", "1111"),
        ("- 4111\n1111\n1111\n1111", "1111"),
        (f"- My IBAN is {IBAN}", "0200051332"),
        (f"- {PHRASE}", "absurd abuse"),
        (f"- {AWS}", AWS),
        ("- Authorization: " + "Basic " + "b2xlbmE6" + "SHVudGVyMno=", "b2xlbmE6"),
        ("- otpauth://" + "totp/x?secret=" + "JBSWY3DPEHPK3PXP", "JBSWY3DP"),
        ("- https://example.invalid/cb?access_" + "token=abc123def456", "abc123def456"),
        ("- my passw\u043erd is " + PASSWORD, PASSWORD),
        ("- SSN " + "123-" + "45-6789", "6789"),
        (f"- Passport number {PASSPORT}", PASSPORT),
        (f"- мій паспорт {PASSPORT}", PASSPORT),
        (f"- Passport number:\n  {PASSPORT}", PASSPORT),
    ],
)
def test_the_import_neither_shows_nor_offers_it(text, piece):
    found = imp.parse_text(text + "\n- I like tea")
    assert piece not in "\n".join(e.text for e in found.entries)
    assert [e.text for e in found.entries if e.savable] == ["I like tea"]


@pytest.mark.parametrize(
    "fact",
    [
        "I use a password manager",
        "I renewed my passport last spring",
        "I booked a room under number 1234567",
        "I take the basic exercises every morning",
        "my phone number ends in 4111",
        "we like long walks near the river when the weather is warm and dry",
    ],
)
def test_ordinary_facts_are_still_kept(fact):
    found = imp.parse_text(f"- {fact}\n- I like tea")
    assert [e.text for e in found.entries if e.savable] == [fact, "I like tea"]


def test_a_passport_number_said_in_chat_is_not_stored_or_kept_in_history(tmp_path):
    store = Memory(tmp_path / "memory.json", keystore=FakeKeys(), enabled=True)
    outcome = store.remember(f"my passport number is {PASSPORT}")
    assert outcome.reason == "id"
    assert not history_safe(PASSPORT, outcome)
    assert not (tmp_path / "memory.json").exists()
