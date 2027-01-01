# SPDX-License-Identifier: GPL-3.0-or-later
"""The news recipe takes the sources the person asked Gloxi to remember (#700)."""

from __future__ import annotations

import pytest

from gloxi.news_choice import chosen

SOURCES = [
    {"id": "suspilne-novyny", "name": "Suspilne Novyny", "language": "uk"},
    {"id": "ukrainska-pravda", "name": "Ukrainska Pravda", "language": "uk"},
    {"id": "nv-ukraine", "name": "NV", "language": "uk"},
    {"id": "bbc-ukrainian", "name": "BBC News Ukrainian", "language": "uk"},
    {"id": "bbc-news", "name": "BBC News", "language": "en"},
]


def ids(facts: list[str], lang: str = "uk") -> list[str]:
    return [s["id"] for s in chosen(SOURCES, facts, lang)[0]]


@pytest.mark.parametrize(
    "fact",
    [
        "новини читаю з Суспільного та Української правди",
        "I get my news from Suspilne and Ukrainska Pravda",
    ],
)
def test_remembered_sources_are_chosen(fact: str) -> None:
    assert ids([fact]) == ["suspilne-novyny", "ukrainska-pravda"]


@pytest.mark.parametrize(
    "fact, lang, expected",
    [
        ("мої новини з BBC", "uk", "bbc-ukrainian"),
        ("my news comes from BBC", "en", "bbc-news"),
        ("my news comes from BBC News Ukrainian", "en", "bbc-ukrainian"),
    ],
)
def test_the_edition_follows_the_language(fact: str, lang: str, expected: str) -> None:
    assert ids([fact], lang) == [expected]


def test_a_fact_not_about_news_chooses_nothing() -> None:
    assert ids(["I work at the BBC", "моя колега Правда"]) == []


@pytest.mark.parametrize("fact", ["не хочу новин від NV", "I don't want news from NV"])
def test_a_refused_source_is_left_out(fact: str) -> None:
    found, refused = chosen(SOURCES, [fact], "uk")
    assert found == []
    assert refused == {"nv-ukraine"}


@pytest.mark.parametrize("fact", ["мої новини з BBC, а не з NV", "my news from BBC, not NV"])
def test_a_no_reaches_only_its_own_part(fact: str) -> None:
    found, refused = chosen(SOURCES, [fact], "uk")
    assert [s["id"] for s in found] == ["bbc-ukrainian"]
    assert refused == {"nv-ukraine"}


def test_the_english_verb_be_is_not_a_no() -> None:
    assert ids(["My news should be from BBC"], "en") == ["bbc-news"]


@pytest.mark.parametrize(
    "fact",
    [
        "Не хочу новин: BBC, NV",
        "не хочу новин від NV, BBC",
        "no news from NV and BBC",
        "I don't want news from NV, BBC and Ukrainska Pravda",
    ],
)
def test_a_no_goes_on_through_a_list(fact: str) -> None:
    found, refused = chosen(SOURCES, [fact], "uk")
    assert found == []
    assert {"nv-ukraine", "bbc-ukrainian"} <= refused


def test_a_new_thought_after_a_comma_is_not_refused() -> None:
    found, refused = chosen(SOURCES, ["I don't read news from NV, I read BBC"], "uk")
    assert [s["id"] for s in found] == ["bbc-ukrainian"]
    assert refused == {"nv-ukraine"}


def test_a_language_without_an_edition_takes_the_english_one() -> None:
    assert ids(["мої новини з BBC"], "es") == ["bbc-news"]
