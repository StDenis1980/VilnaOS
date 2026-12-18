# SPDX-License-Identifier: GPL-3.0-or-later
"""Numbers and formulas taken out of a text and put back (gloxi.numbers)."""

from __future__ import annotations

import re

import pytest

from gloxi.numbers import mask, protected, unmask

TEXTS = [
    "Meet 3 people at 10:30.",
    "Total: 5 + 3.",
    "Use =SUM(A1:A9) and =IF(B2>0,1,2) in C3:D9, price 1.234,50 € (20 %).",
    "COVID-19 in 2020-2021 and version 2.3.1 of 12/05/2026",
    "x² + 3x = 12",
    "1. First item",
]


@pytest.mark.parametrize("text", TEXTS)
def test_what_is_taken_out_comes_back_as_it_was(text):
    masked = mask(text)
    assert masked.values
    assert not re.search(r"\d", re.sub(r"\{\d+\}", "", masked.text))
    assert unmask(masked, masked.text) == text


def test_words_between_values_stay_in_the_text_for_the_translator():
    assert "people" in mask("Meet 3 people at 10:30.").text
    assert "new start" in mask("Chapter 5 - A new start").text


def test_a_day_next_to_its_month_stays_for_the_translator():
    assert mask("Meet on 3 March at 10:30.").text == "Meet on 3 March at {1}."
    assert mask("Lunes 3 de marzo").values == ()
    assert mask("March 3, 2026").values == ("2026",)
    assert mask("Pay 3 apples").values == ("3",)


def test_a_text_without_numbers_is_left_alone():
    masked = mask("Be kind to Wi-Fi.")
    assert masked.values == () and masked.text == "Be kind to Wi-Fi."


def test_a_lost_doubled_or_invented_marker_gives_nothing():
    masked = mask("From 5 to 7 apples.")
    assert unmask(masked, "{2} manzanas") is None
    assert unmask(masked, "{1} {1} {2}") is None
    assert unmask(masked, "{1} {2} {3}") is None
    assert unmask(masked, "{ 2 } manzanas desde {1}") == "7 manzanas desde 5"


def test_a_text_with_markers_of_its_own_is_not_masked():
    masked = mask("Dear {1}, pay 5 euros.")
    assert masked.values == ()


def test_protected_translator_gives_the_numbers_back_untouched():
    seen = []

    def engine(text, language):
        seen.append(text)
        return text.replace("Meet", "Nos vemos").replace("at", "a las")

    run = protected(engine)
    assert run("Meet 3 people at 10:30.", "es") == "Nos vemos 3 people a las 10:30."
    assert not re.search(r"\d", re.sub(r"\{\d+\}", "", seen[0]))


def test_protected_translator_asks_again_as_it_is_when_a_marker_is_lost():
    seen = []

    def engine(text, language):
        seen.append(text)
        return "sin marcadores" if "{1}" in text else "Total: 5"

    assert protected(engine)("Total: 5", "es") == "Total: 5"
    assert len(seen) == 2 and seen[1] == "Total: 5"


def test_protected_translator_asks_again_as_it_is_when_the_engine_refuses_the_markers():
    def engine(text, language):
        if "{1}" in text:
            raise ValueError("no")
        return "ok " + text

    assert protected(engine)("Pay 5", "es") == "ok Pay 5"
