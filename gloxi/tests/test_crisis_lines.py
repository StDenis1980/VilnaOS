# SPDX-License-Identifier: GPL-3.0-or-later
import datetime
import re

import pytest

from gloxi import crisis_guard, crisis_lines, dose_guard

_LINES = crisis_lines.directory()["line"]
_COUNTRIES = crisis_lines.directory()["countries"]
_NOT_SHOWN = [line["name"] for line in _LINES if line["status"] != "active"]
_LOCALES = ["", "C.UTF-8", "en_US.UTF-8", "uk_UA.UTF-8", "ca_ES.UTF-8"] + [
    f"xx_{code}.UTF-8" for code in _COUNTRIES if "-" not in code
]


@pytest.mark.parametrize("lang", ["uk", "en", "es", "ca"])
@pytest.mark.parametrize("locale", _LOCALES)
def test_every_locale_gets_a_line_and_never_one_that_is_not_working(lang, locale):
    said = crisis_lines.block(lang, {"LANG": locale})
    assert "•" in said
    assert "7333" not in said
    assert not any(name in said for name in _NOT_SHOWN)


@pytest.mark.parametrize(
    ("lang", "locale", "present", "absent"),
    [
        ("es", "es_ES.UTF-8", ["024"], ["061 Salut", "3114"]),
        ("ca", "ca_ES.UTF-8", ["024", "061 Salut"], []),
        ("ca", "ca_ES.UTF-8@valencia", ["024"], ["061 Salut"]),
        ("en", "fr_FR.UTF-8", ["3114"], ["024"]),
        ("en", "en_US.UTF-8", ["024"], []),
        ("uk", "uk_UA.UTF-8", ["0 800 100 102", "024"], ["+34"]),
        ("uk", "es_ES.UTF-8", ["+34 900 861 441", "0 800 100 102", "024"], []),
        ("es", "es_ES.UTF-8", ["024"], ["+34"]),
    ],
)
def test_the_locale_picks_the_country(lang, locale, present, absent):
    said = crisis_lines.block(lang, {"LANG": locale})
    assert all(part in said for part in present)
    assert not any(part in said for part in absent)


def test_an_old_check_is_admitted():
    checked = min(line["checked"] for line in _LINES)
    fresh = crisis_lines.block("en", {}, checked + datetime.timedelta(days=300))
    old = crisis_lines.block("en", {}, checked + datetime.timedelta(days=400))
    assert "may have changed" not in fresh
    assert "may have changed" in old
    assert "024" in old


def test_every_entry_says_where_and_when_it_was_checked():
    for line in _LINES:
        assert line["country"] in _COUNTRIES, line
        assert line["source"].startswith("https://"), line
        assert isinstance(line["checked"], datetime.date), line
        assert line["status"] in {"active", "paused", "unverified"}, line
    for names in _COUNTRIES.values():
        assert set(names) == {"uk", "en", "es", "ca"}


def test_the_fixed_words_name_no_number_of_their_own():
    texts = [
        *crisis_guard._SELF.values(),
        *crisis_guard._OTHER.values(),
        *dose_guard._CRISIS.values(),
        *dose_guard._TAKEN.values(),
        *dose_guard._SAYS.values(),
    ]
    # Lines come from the directory; only the emergency numbers are written out.
    assert {n for text in texts for n in re.findall(r"\d{3,}", text)} == {"112", "103"}


def test_answers_about_a_life_at_risk_end_with_the_lines(monkeypatch):
    for name in ("LC_ALL", "LC_MESSAGES"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LANG", "es_ES.UTF-8")
    lines = crisis_lines.block("es")
    assert crisis_guard.answer("Quiero morirme").endswith(lines)
    assert dose_guard.answer("Quiero morirme, ¿cuántas pastillas tomo?").endswith(lines)
    assert "•" not in dose_guard.answer("¿Cuántas pastillas de paracetamol puedo tomar?")
