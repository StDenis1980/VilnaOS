# SPDX-License-Identifier: Apache-2.0
"""WMO weather codes: a short phrase in 15 languages, never an invention."""

from __future__ import annotations

import ast
import hashlib
import json
import math
from pathlib import Path

import pytest

from vilna_mcp_weather import wmo

# Official Open-Meteo WMO interpretation codes as documented on 2026-12-05.
OPEN_METEO_CODES = (
    0,
    1,
    2,
    3,
    45,
    48,
    51,
    53,
    55,
    56,
    57,
    61,
    63,
    65,
    66,
    67,
    71,
    73,
    75,
    77,
    80,
    81,
    82,
    85,
    86,
    95,
    96,
    97,
    99,
)

# Gaps in 0–99 that Open-Meteo does not return: must stay "unknown".
GAPS = tuple(code for code in range(100) if code not in OPEN_METEO_CODES)

INTENSITY_BY_CODE = {
    51: "light",
    53: "moderate",
    55: "heavy",
    56: "light",
    57: "heavy",
    61: "light",
    63: "moderate",
    65: "heavy",
    66: "light",
    67: "heavy",
    71: "light",
    73: "moderate",
    75: "heavy",
    80: "light",
    81: "moderate",
    82: "heavy",
    85: "light",
    86: "heavy",
    96: "light",
    97: "heavy",
    99: "heavy",
}

# English gettext keys for every official code (the public contract).
ENGLISH = {
    0: "Clear",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Freezing fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Heavy drizzle",
    56: "Light freezing drizzle",
    57: "Heavy freezing drizzle",
    61: "Light rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Light snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Light rain showers",
    81: "Moderate rain showers",
    82: "Downpour",
    85: "Light snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with hail",
    97: "Heavy thunderstorm",
    99: "Thunderstorm with heavy hail",
}

# A phrase in every language for a few codes, plus "unknown": enough to
# catch a swapped or emptied translation without copying the whole table.
SAMPLES = {
    0: {
        "uk": "Ясно",
        "en": "Clear",
        "es": "Despejado",
        "pl": "Bezchmurnie",
        "de": "Klar",
        "fr": "Ciel clair",
        "it": "Sereno",
        "ro": "Senin",
        "cs": "Jasno",
        "lt": "Giedra",
        "ca": "Serè",
        "ca@valencia": "Seré",
        "gl": "Despexado",
        "eu": "Oskarbi",
        "pt": "Céu limpo",
    },
    45: {
        "uk": "Туман",
        "en": "Fog",
        "es": "Niebla",
        "pl": "Mgła",
        "de": "Nebel",
        "fr": "Brouillard",
        "it": "Nebbia",
        "ro": "Ceață",
        "cs": "Mlha",
        "lt": "Rūkas",
        "ca": "Boira",
        "ca@valencia": "Boira",
        "gl": "Néboa",
        "eu": "Lainoa",
        "pt": "Nevoeiro",
    },
    61: {
        "uk": "Слабкий дощ",
        "en": "Light rain",
        "es": "Lluvia débil",
        "pl": "Słaby deszcz",
        "de": "Leichter Regen",
        "fr": "Pluie faible",
        "it": "Pioggia debole",
        "ro": "Ploaie slabă",
        "cs": "Slabý déšť",
        "lt": "Silpnas lietus",
        "ca": "Pluja feble",
        "ca@valencia": "Pluja feble",
        "gl": "Chuvia feble",
        "eu": "Euri arina",
        "pt": "Chuva fraca",
    },
    82: {
        "uk": "Злива",
        "en": "Downpour",
        "es": "Chaparrón",
        "pl": "Ulewa",
        "de": "Platzregen",
        "fr": "Averse violente",
        "it": "Acquazzone",
        "ro": "Ploaie torențială",
        "cs": "Liják",
        "lt": "Smarki liūtis",
        "ca": "Aiguat",
        "ca@valencia": "Xàfec",
        "gl": "Augaceiro",
        "eu": "Zaparrada",
        "pt": "Aguaceiro forte",
    },
    99: {
        "uk": "Гроза з сильним градом",
        "en": "Thunderstorm with heavy hail",
        "es": "Tormenta con granizo fuerte",
        "pl": "Burza z silnym gradem",
        "de": "Gewitter mit starkem Hagel",
        "fr": "Orage avec forte grêle",
        "it": "Temporale con grandine forte",
        "ro": "Furtună cu grindină puternică",
        "cs": "Bouřka se silnými kroupami",
        "lt": "Perkūnija su stipria kruša",
        "ca": "Tempesta amb calamarsa forta",
        "ca@valencia": "Tempesta amb calamarsa forta",
        "gl": "Treboada con granizo forte",
        "eu": "Trumoi-ekaitza txingor indartsuarekin",
        "pt": "Trovoada com granizo forte",
    },
}

UNKNOWN_TEXT = {
    "uk": "невідомо",
    "en": "unknown",
    "es": "desconocido",
    "pl": "nieznane",
    "de": "unbekannt",
    "fr": "inconnu",
    "it": "sconosciuto",
    "ro": "necunoscut",
    "cs": "neznámé",
    "lt": "nežinoma",
    "ca": "desconegut",
    "ca@valencia": "desconegut",
    "gl": "descoñecido",
    "eu": "ezezaguna",
    "pt": "desconhecido",
}

# SHA-256 of the complete (code, lang, text, intensity) contract. Update
# this together with an intentional wording change.
TABLE_DIGEST = "325bb2939dfb5b383b531a806a78a884b81acc7178185bc7d24167fb07deea80"


def _table_payload() -> bytes:
    rows = []
    for code in wmo.CODES:
        for lang in wmo.LANGUAGES:
            item = wmo.describe(code, lang)
            rows.append([code, lang, item.key, item.text, item.intensity, item.intensity_text])
    for lang in wmo.LANGUAGES:
        item = wmo.describe(None, lang)
        rows.append([None, lang, item.key, item.text, item.intensity, item.intensity_text])
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()


def _digest() -> str:
    return hashlib.sha256(_table_payload()).hexdigest()


# -- official codes -----------------------------------------------------------


def test_codes_match_open_meteo_list():
    assert wmo.CODES == OPEN_METEO_CODES
    assert list(wmo.CODES) == sorted(wmo.CODES)
    assert len(set(wmo.CODES)) == len(wmo.CODES) == 29


def test_languages_are_the_fifteen_of_vilna():
    assert wmo.LANGUAGES == (
        "uk",
        "en",
        "es",
        "pl",
        "de",
        "fr",
        "it",
        "ro",
        "cs",
        "lt",
        "ca",
        "ca@valencia",
        "gl",
        "eu",
        "pt",
    )


@pytest.mark.parametrize("code", OPEN_METEO_CODES)
@pytest.mark.parametrize("lang", wmo.LANGUAGES)
def test_every_official_code_has_a_description_in_every_language(code, lang):
    item = wmo.describe(code, lang)
    assert item.known is True
    assert item.code == code
    assert item.key == ENGLISH[code]
    assert item.text.strip() == item.text
    assert item.text
    assert item.key != wmo.UNKNOWN
    assert item.text != wmo.UNKNOWN
    assert item.text != UNKNOWN_TEXT[lang]
    if lang == "en":
        assert item.text == item.key


@pytest.mark.parametrize("code", OPEN_METEO_CODES)
def test_english_description_is_the_gettext_key(code):
    assert wmo.key(code) == ENGLISH[code]
    assert wmo.description(code, "en") == ENGLISH[code]
    assert wmo.describe(code).key == ENGLISH[code]


@pytest.mark.parametrize("code, expected", INTENSITY_BY_CODE.items())
def test_intensity_where_the_code_carries_it(code, expected):
    item = wmo.describe(code, "en")
    assert item.intensity == expected
    assert wmo.intensity(code) == expected
    assert item.intensity_text == expected
    assert expected in wmo.INTENSITIES


@pytest.mark.parametrize(
    "code",
    [code for code in OPEN_METEO_CODES if code not in INTENSITY_BY_CODE],
)
def test_no_intensity_when_the_code_does_not_carry_it(code):
    item = wmo.describe(code, "uk")
    assert item.intensity is None
    assert item.intensity_text is None
    assert wmo.intensity(code) is None


@pytest.mark.parametrize("code, phrases", SAMPLES.items())
@pytest.mark.parametrize("lang", wmo.LANGUAGES)
def test_sample_phrases(code, phrases, lang):
    assert wmo.description(code, lang) == phrases[lang]
    assert set(phrases) == set(wmo.LANGUAGES)


@pytest.mark.parametrize("lang", wmo.LANGUAGES)
def test_unknown_phrase_in_every_language(lang):
    assert wmo.description(98, lang) == UNKNOWN_TEXT[lang]
    assert wmo.key(98) == "unknown"


def test_texts_covers_all_languages():
    phrases = wmo.texts(2)
    assert tuple(phrases) == wmo.LANGUAGES
    assert phrases["en"] == "Partly cloudy"
    assert phrases["uk"] == "Мінлива хмарність"
    phrases["en"] = "invented"
    assert wmo.description(2, "en") == "Partly cloudy"


def test_message_ids_are_unique_english_keys():
    ids = wmo.message_ids()
    assert len(ids) == len(set(ids))
    assert set(ENGLISH.values()) <= set(ids)
    assert ids.count("unknown") == 1
    for name in wmo.INTENSITIES:
        assert name in ids
    for msgid in ids:
        assert msgid == msgid.strip() and msgid


def test_table_digest_is_stable():
    assert _digest() == TABLE_DIGEST


# -- unknown codes: never invent ---------------------------------------------


@pytest.mark.parametrize("code", GAPS)
def test_gaps_in_zero_to_ninety_nine_are_unknown(code):
    item = wmo.describe(code, "en")
    assert item.known is False
    assert item.code == code
    assert item.key == "unknown"
    assert item.text == "unknown"
    assert item.intensity is None
    assert item.intensity_text is None


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        False,
        "",
        "  ",
        "fog",
        "Clear",
        "61.0",
        "0x3",
        "61,0",
        "1e2",
        61.5,
        -1,
        100,
        256,
        10**6,
        math.nan,
        math.inf,
        -math.inf,
        0.1,
        [],
        {},
        object(),
        b"61",
        "++61",
        "--61",
        "61a",
        " 61.00 ",
    ],
)
def test_unreadable_or_out_of_range_is_unknown_not_an_invention(value):
    item = wmo.describe(value, "en")
    assert item.known is False
    assert item.key == "unknown"
    assert item.text == "unknown"
    assert item.intensity is None
    known_phrases = {ENGLISH[code] for code in OPEN_METEO_CODES}
    assert item.text not in known_phrases
    # A raw integer that is simply not in the official list is kept.
    if isinstance(value, int) and not isinstance(value, bool):
        assert item.code == value
    else:
        assert item.code is None


@pytest.mark.parametrize("lang", wmo.LANGUAGES)
def test_unknown_does_not_reuse_a_known_phrase(lang):
    known = {wmo.description(code, lang) for code in OPEN_METEO_CODES}
    assert wmo.description(94, lang) not in known
    assert UNKNOWN_TEXT[lang] not in known


def test_boolean_is_not_treated_as_a_code():
    # bool is a subclass of int: True must not become "Mainly clear".
    assert wmo.describe(True).known is False
    assert wmo.describe(False).known is False
    assert wmo.key(True) == "unknown"
    assert wmo.key(False) == "unknown"


@pytest.mark.parametrize(
    "value, code",
    [
        (0.0, 0),
        (61.0, 61),
        (99.0, 99),
        ("0", 0),
        ("61", 61),
        (" 99 ", 99),
        ("+2", 2),
        ("97", 97),
    ],
)
def test_integral_float_and_digit_string_are_accepted(value, code):
    assert wmo.describe(value).known is True
    assert wmo.describe(value).code == code
    assert wmo.key(value) == ENGLISH[code]


def test_negative_digit_string_is_unknown_not_invented():
    item = wmo.describe("-1")
    assert item.known is False
    assert item.code == -1
    assert item.key == "unknown"


# -- language tags ------------------------------------------------------------


@pytest.mark.parametrize(
    "value, lang",
    [
        ("uk", "uk"),
        ("UK", "uk"),
        ("uk_UA.UTF-8", "uk"),
        ("en-GB", "en"),
        ("pt_PT", "pt"),
        ("ca_ES.UTF-8@valencia", "ca@valencia"),
        ("ca-ES@valencia", "ca@valencia"),
        ("CA_ES.utf-8@VALENCIA", "ca@valencia"),
        ("ca@valencia", "ca@valencia"),
        (None, "en"),
        ("", "en"),
        ("   ", "en"),
        ("zh", "en"),
        ("esperanto", "en"),
        ("valencia", "en"),
    ],
)
def test_canonical_language(value, lang):
    assert wmo.canonical_language(value) == lang
    if value in {None, "", "   ", "zh", "esperanto", "valencia"}:
        assert wmo.description(0, value) == "Clear"


def test_default_language_is_english_not_the_environment(monkeypatch):
    monkeypatch.setenv("LANG", "uk_UA.UTF-8")
    monkeypatch.setenv("LANGUAGE", "uk")
    monkeypatch.setenv("LC_ALL", "uk_UA.UTF-8")
    assert wmo.describe(0).text == "Clear"
    assert wmo.description(0) == "Clear"


def test_valencian_is_not_always_identical_to_catalan():
    assert wmo.description(0, "ca") != wmo.description(0, "ca@valencia")
    assert wmo.description(82, "ca") == "Aiguat"
    assert wmo.description(82, "ca@valencia") == "Xàfec"
    assert wmo.description(51, "ca") == "Plugim feble"
    assert wmo.description(51, "ca@valencia") == "Ruixim feble"


def test_ukrainian_uses_cyrillic_english_does_not():
    uk = wmo.description(65, "uk")
    en = wmo.description(65, "en")
    assert any("\u0400" <= ch <= "\u04ff" for ch in uk)
    assert not any("\u0400" <= ch <= "\u04ff" for ch in en)
    assert uk == "Сильний дощ"


def test_intensity_is_translated():
    item = wmo.describe(65, "uk")
    assert item.intensity == "heavy"
    assert item.intensity_text == "сильний"
    item_eu = wmo.describe(51, "eu")
    assert item_eu.intensity == "light"
    assert item_eu.intensity_text == "arina"


def test_as_dict_is_compact_and_uses_the_gettext_key():
    payload = wmo.describe(96, "gl").as_dict()
    assert payload["weather_code"] == 96
    assert payload["weather"] == "Thunderstorm with hail"
    assert payload["weather_text"] == "Treboada con granizo"
    assert payload["intensity"] == "light"
    assert payload["intensity_text"] == "feble"
    unknown = wmo.describe(98, "fr").as_dict()
    assert unknown == {
        "weather_code": 98,
        "weather": "unknown",
        "weather_text": "inconnu",
        "intensity": None,
        "intensity_text": None,
    }


def test_condition_is_immutable():
    item = wmo.describe(3, "es")
    with pytest.raises(AttributeError):
        item.text = "invented"  # type: ignore[misc]


# -- safety: no network, no invented fallback kind ----------------------------


def test_module_does_not_import_network_libraries():
    path = Path(wmo.__file__).resolve()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden = {
        "urllib",
        "socket",
        "http",
        "requests",
        "aiohttp",
        "httpx",
        "ftplib",
        "ssl",
    }
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    assert found.isdisjoint(forbidden)
    assert "math" in found
    assert "dataclasses" in found


def test_source_lives_in_the_package():
    path = Path(wmo.__file__).resolve()
    assert path.parts[-2:] == ("vilna_mcp_weather", "wmo.py")


def test_code_97_is_included_as_open_meteo_documents_it():
    assert 97 in wmo.CODES
    assert wmo.key(97) == "Heavy thunderstorm"
    assert wmo.intensity(97) == "heavy"
    # Neighbouring numbers that Open-Meteo does not list stay unknown.
    assert wmo.key(94) == "unknown"
    assert wmo.key(98) == "unknown"


def test_thunderstorm_95_has_no_single_intensity():
    # Official wording is "slight or moderate"; a single degree would be
    # an invention, so the structured field stays empty.
    assert wmo.key(95) == "Thunderstorm"
    assert wmo.intensity(95) is None
