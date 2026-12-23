# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline tests for homonym cities, inflected cases (uk/es/ca/pl), and saved_place (D221).

Uses an offline fake geocoder transport backed by data/weather_cities_corpus.toml
(zero network calls, zero root). Confirmed bugs in existing code are marked with
pytest.mark.xfail(strict=True) so CI stays green and fixes surface as XPASS.
"""

from __future__ import annotations

import ast
import concurrent.futures
import json
import math
import os
import sys
import tomllib
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
GLOXI_SRC = ROOT / "gloxi" / "src"
MCP_WEATHER_SRC = ROOT / "mcp" / "weather" / "src"
for _src in (GLOXI_SRC, MCP_WEATHER_SRC):
    if _src.is_dir() and str(_src) not in sys.path:
        sys.path.insert(0, str(_src))

from vilna_mcp_weather import client as weather_client  # noqa: E402
from vilna_mcp_weather import geocode  # noqa: E402

from gloxi import saved_place, secretary  # noqa: E402

CORPUS_PATH = Path(__file__).resolve().parent / "data" / "weather_cities_corpus.toml"
CORPUS = tomllib.loads(CORPUS_PATH.read_text(encoding="utf-8"))

HOMONYMS: list[dict[str, Any]] = CORPUS["homonym"]
ALIASES: list[dict[str, Any]] = CORPUS["alias"]
INFLECTIONS: list[dict[str, Any]] = CORPUS["inflection"]

ZONE_TAB = "\n".join(
    [
        "ES\t+4024-00341\tEurope/Madrid",
        "UA\t+5026+03031\tEurope/Kyiv",
        "PL\t+5215+02100\tEurope/Warsaw",
        "FR\t+4852+00220\tEurope/Paris",
        "IT\t+4154+01229\tEurope/Rome",
        "GB\t+513030-0000731\tEurope/London",
    ]
)

NOWHERE = {"zone": "Etc/UTC", "zone_tab": ZONE_TAB, "region": "C", "lang": "C"}


# --- Strictly offline fake transports ---------------------------------------


def _candidate_row(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": entry["name"],
        "latitude": entry["latitude"],
        "longitude": entry["longitude"],
        "country": entry["country"],
        "country_code": entry["country_code"],
        "admin1": entry["region"],
        "population": entry["population"],
        "timezone": entry["timezone"],
    }


def _alias_row(entry: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": entry["canonical"],
        "latitude": entry["latitude"],
        "longitude": entry["longitude"],
        "country": entry["country"],
        "country_code": entry["country_code"],
        "admin1": entry["region"],
        "population": entry["population"],
        "timezone": entry["timezone"],
    }


class FakeGeocoderTransport:
    """Offline Open-Meteo geocoding transport backed by the D221 TOML corpus."""

    def __init__(
        self,
        *,
        corpus: dict[str, Any] = CORPUS,
        error: geocode.TransportError | None = None,
        raw_override: bytes | None = None,
        require_ascii_for: set[str] | None = None,
    ) -> None:
        self.calls: list[str] = []
        self._error = error
        self._raw_override = raw_override
        self._require_ascii_for = {s.casefold() for s in (require_ascii_for or set())}
        self._index: dict[str, list[dict[str, Any]]] = {}
        self._build_index(corpus)

    def _add(self, key: str, rows: list[dict[str, Any]]) -> None:
        norm = " ".join(geocode.fold_marks(key).casefold().split())
        existing = self._index.setdefault(norm, [])
        seen = {(r["name"], r["country_code"], r["latitude"], r["longitude"]) for r in existing}
        for row in rows:
            sig = (row["name"], row["country_code"], row["latitude"], row["longitude"])
            if sig not in seen:
                existing.append(row)
                seen.add(sig)

    def _build_index(self, corpus: dict[str, Any]) -> None:
        for group in corpus["homonym"]:
            rows = [_candidate_row(c) for c in group["candidates"]]
            self._add(group["query"], rows)
            for cand in group["candidates"]:
                self._add(cand["name"], rows)
        for item in corpus["alias"]:
            row = _alias_row(item)
            self._add(item["canonical"], [row])
            for variant in item["variants"]:
                self._add(variant, [row])
        valencia_rows = next(
            [_candidate_row(c) for c in g["candidates"]]
            for g in corpus["homonym"]
            if g["id"] == "valencia"
        )
        for extra in ("Валенсія", "València", "Walencja"):
            self._add(extra, valencia_rows)
        cordoba_rows = next(
            [_candidate_row(c) for c in g["candidates"]]
            for g in corpus["homonym"]
            if g["id"] == "cordoba"
        )
        for extra in ("Кордова", "Còrdova"):
            self._add(extra, cordoba_rows)
        brest_rows = next(
            [_candidate_row(c) for c in g["candidates"]]
            for g in corpus["homonym"]
            if g["id"] == "brest"
        )
        self._add("Брест", brest_rows)

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        geocode.check_url(url)
        self.calls.append(url)
        if self._error is not None:
            raise self._error
        if self._raw_override is not None:
            if len(self._raw_override) > max_bytes:
                raise geocode.TransportError("oversize", "simulated oversize body")
            return self._raw_override
        name = geocode.url_query_name(url)
        if name.casefold() in self._require_ascii_for:
            return json.dumps({"results": []}).encode("utf-8")
        cc = geocode.url_query_country(url)
        key = " ".join(geocode.fold_marks(name).casefold().split())
        rows = list(self._index.get(key, []))
        if cc:
            rows = [r for r in rows if r["country_code"] == cc]
        return json.dumps({"results": rows}, ensure_ascii=False).encode("utf-8")


class FakeForecastTransport:
    """Offline Open-Meteo forecast transport returning deterministic weather JSON."""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def get(self, url: str, *, timeout: float, max_bytes: int) -> bytes:
        weather_client.check_url(url)
        self.calls.append(url)
        body = {
            "timezone": "Europe/Madrid",
            "current": {
                "time": "2026-12-22T12:00",
                "temperature_2m": 16.5,
                "apparent_temperature": 15.8,
                "precipitation": 0.0,
                "weather_code": 1,
                "wind_speed_10m": 9.2,
            },
        }
        return json.dumps(body).encode("utf-8")


def _geocoder(
    transport: FakeGeocoderTransport | None = None,
    *,
    zone: str | None = "Etc/UTC",
    zone_tab: str | None = ZONE_TAB,
    region: str | None = "C",
    lang: str | None = "C",
    settings: geocode.LocationSettings | None = None,
    enabled: bool = True,
    allowed: bool = True,
) -> geocode.Geocoder:
    return geocode.Geocoder(
        transport or FakeGeocoderTransport(),
        enabled=enabled,
        allowed=allowed,
        settings=settings,
        zone=zone,
        zone_tab=zone_tab,
        region=region,
        lang=lang,
    )


# --- 1. Corpus integrity ----------------------------------------------------


def test_corpus_has_expected_counts_and_unique_ids():
    assert len(HOMONYMS) == 16
    assert len(ALIASES) == 10
    assert len(INFLECTIONS) == 48
    ids = [h["id"] for h in HOMONYMS] + [a["id"] for a in ALIASES] + [i["id"] for i in INFLECTIONS]
    assert len(ids) == len(set(ids))


def test_corpus_homonyms_have_multiple_countries_and_valid_coords():
    for group in HOMONYMS:
        cands = group["candidates"]
        assert len(cands) >= 2, group["id"]
        codes = {c["country_code"] for c in cands}
        assert len(codes) >= 2, f"{group['id']} needs distinct countries"
        for cand in cands:
            assert len(cand["country_code"]) == 2 and cand["country_code"].isupper()
            assert -90.0 <= cand["latitude"] <= 90.0
            assert -180.0 <= cand["longitude"] <= 180.0
            assert isinstance(cand["population"], int) and cand["population"] > 0


def test_corpus_inflections_cover_all_four_languages():
    by_lang: dict[str, int] = {}
    for entry in INFLECTIONS:
        by_lang[entry["lang"]] = by_lang.get(entry["lang"], 0) + 1
        assert entry["inflected"].casefold() in entry["phrase"].casefold(), entry["id"]
    assert by_lang == {"uk": 16, "es": 10, "ca": 10, "pl": 12}


# --- 2. Homonym city selection & disambiguation -----------------------------


@pytest.mark.parametrize("group", HOMONYMS, ids=[g["id"] for g in HOMONYMS])
def test_bare_homonym_lookup_is_always_ambiguous_with_capped_variants(group):
    transport = FakeGeocoderTransport()
    result = _geocoder(transport).lookup(group["query"])
    assert result.available is False
    assert result.reason == "ambiguous"
    assert result.message == geocode.CHOOSE
    assert 2 <= len(result.places) <= geocode.MAX_VARIANTS
    assert len({p.country_code for p in result.places}) >= 2
    assert result.external_data.startswith("<external-data ")


@pytest.mark.parametrize(
    "group",
    [g for g in HOMONYMS if not g["dominant"]],
    ids=[g["id"] for g in HOMONYMS if not g["dominant"]],
)
def test_non_dominant_homonym_resolve_does_not_guess_without_home_country(group):
    transport = FakeGeocoderTransport()
    assert _geocoder(transport, **NOWHERE).resolve(group["query"]) is None


@pytest.mark.parametrize(
    "group",
    [g for g in HOMONYMS if g["dominant"]],
    ids=[g["id"] for g in HOMONYMS if g["dominant"]],
)
def test_dominant_homonym_resolve_picks_major_city_without_home_country(group):
    transport = FakeGeocoderTransport()
    coords = _geocoder(transport, **NOWHERE).resolve(group["query"])
    expected = next(
        c for c in group["candidates"] if c["country_code"] == group["dominant_country"]
    )
    assert coords == (expected["latitude"], expected["longitude"])


@pytest.mark.parametrize(
    "query, zone, expected_cc",
    [
        ("Valencia", "Europe/Madrid", "ES"),
        ("Córdoba", "Europe/Madrid", "ES"),
        ("Toledo", "Europe/Madrid", "ES"),
        ("Salamanca", "Europe/Madrid", "ES"),
        ("Cartagena", "Europe/Madrid", "ES"),
        ("León", "Europe/Madrid", "ES"),
        ("Mérida", "Europe/Madrid", "ES"),
        ("Brest", "Europe/Paris", "FR"),
        ("Odessa", "Europe/Kyiv", "UA"),
        ("Syracuse", "Europe/Rome", "IT"),
    ],
)
def test_homonym_disambiguates_by_home_country_from_zone(query, zone, expected_cc):
    transport = FakeGeocoderTransport()
    coords = _geocoder(transport, zone=zone, zone_tab=ZONE_TAB).resolve(query)
    group = next(g for g in HOMONYMS if g["query"] == query)
    expected = next(c for c in group["candidates"] if c["country_code"] == expected_cc)
    assert coords == (expected["latitude"], expected["longitude"])


@pytest.mark.xfail(
    strict=True,
    reason="Bug G1: Geocoder._attempts tries bare name without countryCode before countryCode",
)
@pytest.mark.parametrize(
    "query, expected_cc",
    [
        ("Valencia, Venezuela", "VE"),
        ("Valencia, Spain", "ES"),
        ("Córdoba, Argentina", "AR"),
        ("Córdoba, Spain", "ES"),
        ("Paris, US", "US"),
        ("Odessa, Ukraine", "UA"),
        ("Валенсія, Венесуела", "VE"),
        ("Кордова, Аргентина", "AR"),
    ],
)
def test_explicit_country_qualifier_disambiguates_homonym_in_lookup(query, expected_cc):
    transport = FakeGeocoderTransport()
    result = _geocoder(transport).lookup(query)
    assert result.available is True
    assert len(result.places) == 1
    assert result.places[0].country_code == expected_cc


@pytest.mark.xfail(
    strict=True,
    reason="Bug G1: resolve('Valencia, Venezuela') with home=ES returns Spain instead of Venezuela",
)
def test_resolve_with_explicit_country_must_not_pick_home_country_homonym():
    transport = FakeGeocoderTransport()
    coords = _geocoder(transport, zone="Europe/Madrid", zone_tab=ZONE_TAB).resolve(
        "Valencia, Venezuela"
    )
    ve = next(
        c
        for g in HOMONYMS
        if g["id"] == "valencia"
        for c in g["candidates"]
        if c["country_code"] == "VE"
    )
    assert coords == (ve["latitude"], ve["longitude"])


@pytest.mark.xfail(
    strict=True,
    reason="Bug G2: Belarus (BY) is missing from geocode._COUNTRY_RAW",
)
@pytest.mark.parametrize(
    "query",
    ["Brest, Belarus", "Brest, BY", "Брест, Білорусь"],
)
def test_split_country_recognizes_belarus_for_brest(query):
    name, code = geocode.split_country(query)
    assert code == "BY"
    assert name.casefold() in {"brest", "брест"}


@pytest.mark.parametrize(
    "query, expected_canonical, expected_cc",
    [
        ("Київ", "Kyiv", "UA"),
        ("Kiev", "Kyiv", "UA"),
        ("Львів", "Lviv", "UA"),
        ("Lwów", "Lviv", "UA"),
        ("Kraków", "Kraków", "PL"),
        ("Cracovia", "Kraków", "PL"),
        ("Краків", "Kraków", "PL"),
        ("Gdańsk", "Gdańsk", "PL"),
        ("Danzig", "Gdańsk", "PL"),
        ("Wrocław", "Wrocław", "PL"),
        ("Breslau", "Wrocław", "PL"),
        ("Сагунто", "Sagunto", "ES"),
        ("Sagunt", "Sagunto", "ES"),
    ],
)
def test_endonym_exonym_and_cyrillic_aliases_resolve_cleanly(
    query, expected_canonical, expected_cc
):
    transport = FakeGeocoderTransport(require_ascii_for={"Сагунто", "Київ"})
    result = _geocoder(transport).lookup(query)
    assert result.available is True
    assert len(result.places) == 1
    assert result.places[0].name == expected_canonical
    assert result.places[0].country_code == expected_cc


# --- 3. Offline error handling & WeatherClient integration ------------------


@pytest.mark.parametrize(
    "error_reason",
    ["timeout", "no_network", "oversize", "http_error", "forbidden_host"],
)
def test_geocoder_transport_errors_return_honest_unavailable(error_reason):
    transport = FakeGeocoderTransport(error=geocode.TransportError(error_reason))
    result = _geocoder(transport).lookup("Kyiv")
    assert result.available is False
    assert result.reason == error_reason
    assert result.places == ()


@pytest.mark.parametrize(
    "bad_body",
    [b"", b"{broken json", b"\xff\xfe\xfd", b'{"results": "not-a-list"}', b"[]"],
)
def test_geocoder_malformed_responses_return_bad_response(bad_body):
    transport = FakeGeocoderTransport(raw_override=bad_body)
    result = _geocoder(transport).lookup("Kyiv")
    assert result.available is False
    assert result.reason == "bad_response"
    assert result.places == ()


def test_geocoder_unknown_city_returns_no_data_without_inventing_coords():
    transport = FakeGeocoderTransport()
    result = _geocoder(transport).lookup("Zolotonosha-Nonexistent-City")
    assert result.available is False
    assert result.reason == "no_data"
    assert result.places == ()


def test_weather_client_end_to_end_unique_ambiguous_and_saved_place():
    geo_transport = FakeGeocoderTransport()
    forecast_transport = FakeForecastTransport()
    stored = geocode.MemoryLocation(("Sagunt", 39.68, -0.27))
    resolver = _geocoder(geo_transport, settings=stored, **NOWHERE)
    client = weather_client.Client(
        forecast_transport,
        resolver=resolver,
        use_cache=False,
    )

    res_kyiv = client.weather_now(place="Kyiv")
    assert res_kyiv["available"] is True
    assert res_kyiv["latitude"] == 50.5
    assert res_kyiv["longitude"] == 30.5

    res_amb = client.weather_now(place="Valencia")
    assert res_amb["available"] is False
    assert res_amb["reason"] == "place_unresolved"

    calls_before = len(geo_transport.calls)
    res_here = client.weather_now()
    assert res_here["available"] is True
    assert res_here["place_name"] == "Sagunt"
    assert res_here["latitude"] == 39.7
    assert res_here["longitude"] == -0.3
    assert len(geo_transport.calls) == calls_before


# --- 4. Inflected grammatical cases (uk / es / ca / pl) ---------------------


@pytest.mark.parametrize(
    "entry",
    [e for e in INFLECTIONS if not e.get("place_named_gap")],
    ids=[e["id"] for e in INFLECTIONS if not e.get("place_named_gap")],
)
def test_secretary_place_named_detects_prepositional_city_phrases(entry):
    assert secretary._place_named(entry["phrase"]) is True


@pytest.mark.xfail(
    strict=True,
    reason="Bug W1: secretary._IN_PLACE omits Ukrainian directional preposition 'до'",
)
@pytest.mark.parametrize(
    "entry",
    [e for e in INFLECTIONS if e.get("place_named_gap")],
    ids=[e["id"] for e in INFLECTIONS if e.get("place_named_gap")],
)
def test_secretary_place_named_detects_ukrainian_do_genitive_phrases(entry):
    assert secretary._place_named(entry["phrase"]) is True


@pytest.mark.parametrize(
    "entry",
    [e for e in INFLECTIONS if e["nominative_supported"]],
    ids=[e["id"] for e in INFLECTIONS if e["nominative_supported"]],
)
def test_secretary_nominative_handles_supported_forms(entry):
    assert secretary._nominative(entry["inflected"]) == entry["nominative"]


@pytest.mark.xfail(
    strict=True,
    reason="Bug W2: secretary._nominative handles only '-ії' -> '-ія', not other uk/pl cases",
)
@pytest.mark.parametrize(
    "entry",
    [e for e in INFLECTIONS if not e["nominative_supported"]],
    ids=[e["id"] for e in INFLECTIONS if not e["nominative_supported"]],
)
def test_secretary_nominative_converts_uk_and_pl_inflected_cities(entry):
    assert secretary._nominative(entry["inflected"]) == entry["nominative"]


def test_secretary_as_written_fixes_dropped_letters_but_preserves_nominative():
    assert secretary._as_written("Сагуно", "яка погода у сагунто?") == "Сагунто"
    assert secretary._as_written("Валенсія", "яка погода у Валенсії?") == "Валенсія"


# --- 5. Hostile & resilience tests for saved_place.py & chosen_place --------


@pytest.mark.parametrize(
    "bad_packed",
    [
        None,
        "",
        "Kyiv",
        (),
        ("Kyiv",),
        ("Kyiv", 50.45),
        ("Kyiv", 50.45, 30.52, "extra"),
        ("", 50.45, 30.52),
        ("   \t\n  ", 50.45, 30.52),
        (123, 50.45, 30.52),
        ("Kyiv", "50.45", 30.52),
        ("Kyiv", None, 30.52),
        ("Kyiv", math.nan, 30.52),
        ("Kyiv", math.inf, 30.52),
        ("Kyiv", -math.inf, 30.52),
        ("Kyiv", 50.45, math.nan),
        ("Kyiv", 90.001, 30.52),
        ("Kyiv", -90.001, 30.52),
        ("Kyiv", 50.45, 180.001),
        ("Kyiv", 50.45, -180.001),
        {"name": "Kyiv", "lat": 50.45, "lon": 30.52},
    ],
)
def test_saved_place_picked_rejects_empty_malformed_and_out_of_range(bad_packed):
    assert saved_place.picked(bad_packed) is None


def test_saved_place_picked_accepts_valid_boundaries_and_strips_spaces():
    assert saved_place.picked(("  Sagunt  ", 39.68, -0.27)) == ("Sagunt", 39.68, -0.27)
    assert saved_place.picked(["North Pole", 90, 180]) == ("North Pole", 90.0, 180.0)
    assert saved_place.picked(("South Pole", -90.0, -180.0)) == ("South Pole", -90.0, -180.0)


@pytest.mark.xfail(
    strict=True,
    reason="Bug S1: saved_place.picked accepts bool as lat/lon because bool is subclass of int",
)
@pytest.mark.parametrize(
    "packed",
    [
        ("Kyiv", True, False),
        ("Kyiv", 50.45, True),
        ("Kyiv", False, 30.52),
    ],
)
def test_saved_place_picked_rejects_bool_coordinates(packed):
    assert saved_place.picked(packed) is None


@pytest.mark.xfail(
    strict=True,
    reason="Bug S2: saved_place.picked does not cap very long city names (10 KB - 100 KB)",
)
@pytest.mark.parametrize("size", [10_000, 100_000])
def test_saved_place_picked_caps_very_long_names(size):
    result = saved_place.picked(("A" * size, 50.45, 30.52))
    assert result is not None
    assert len(result[0]) <= 120


@pytest.mark.xfail(
    strict=True,
    reason="Bug S3: saved_place.picked does not strip control/bidi/NUL/newline characters",
)
@pytest.mark.parametrize(
    "raw_name, expected",
    [
        ("Kyiv\x00\n\r\x07", "Kyiv"),
        ("Val\u202eencia\u200b", "Valencia"),
        ("\x00\u202e\u200b\x07", None),
    ],
)
def test_saved_place_picked_strips_control_and_bidi_or_rejects_invisible(raw_name, expected):
    result = saved_place.picked((raw_name, 50.45, 30.52))
    if expected is None:
        assert result is None
    else:
        assert result is not None
        assert result[0] == expected


@pytest.mark.xfail(
    strict=True,
    reason="Bug S4: geocode.chosen_place checks name.strip() before clean_text()",
)
def test_geocode_chosen_place_rejects_invisible_only_name():
    assert geocode.chosen_place(("\x00\u202e\u200b", 50.45, 30.52)) is None


@pytest.mark.parametrize(
    "traversal",
    ["../etc/passwd", "../../.ssh/id_rsa", "/etc/shadow", "C:\\Windows\\System32"],
)
def test_saved_place_path_traversal_strings_never_touch_filesystem(traversal, tmp_path):
    before = list(tmp_path.iterdir())
    result = saved_place.picked((traversal, 40.4, -3.7))
    assert result is None or result[0] == traversal
    assert list(tmp_path.iterdir()) == before


# --- 6. Corrupted settings, missing schema/key, symlinks, concurrency -------


def _install_fake_gi(monkeypatch: pytest.MonkeyPatch, fake_gio: Any) -> None:
    fake_gi = types.ModuleType("gi")
    fake_gi.require_version = lambda _ns, _ver: None  # type: ignore[attr-defined]
    fake_repo = types.ModuleType("gi.repository")
    fake_repo.Gio = fake_gio  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "gi", fake_gi)
    monkeypatch.setitem(sys.modules, "gi.repository", fake_repo)


def test_saved_place_read_returns_none_when_gi_unavailable(monkeypatch):
    monkeypatch.setitem(sys.modules, "gi", None)
    assert saved_place.read() is None


def test_saved_place_read_handles_missing_schema_and_missing_key(monkeypatch):
    class _SchemaNoKey:
        def has_key(self, _key: str) -> bool:
            return False

    class _Source:
        def __init__(self, schema: Any) -> None:
            self._schema = schema

        def lookup(self, _schema_id: str, _recursive: bool) -> Any:
            return self._schema

    for schema_obj in (None, _SchemaNoKey()):
        fake_gio = types.SimpleNamespace(
            SettingsSchemaSource=types.SimpleNamespace(get_default=lambda s=schema_obj: _Source(s)),
            Settings=types.SimpleNamespace(
                new=lambda _sid: (_ for _ in ()).throw(AssertionError("must not open Settings"))
            ),
        )
        _install_fake_gi(monkeypatch, fake_gio)
        assert saved_place.read() is None


@pytest.mark.parametrize(
    "exc_cls",
    [RuntimeError, OSError, ValueError, TypeError, AttributeError],
)
def test_saved_place_read_survives_corrupted_backend_errors(monkeypatch, exc_cls):
    class _Schema:
        def has_key(self, _key: str) -> bool:
            return True

    class _Source:
        def lookup(self, _sid: str, _rec: bool) -> Any:
            return _Schema()

    class _BrokenSettings:
        def get_value(self, _key: str) -> Any:
            raise exc_cls("corrupted or truncated keyfile")

    fake_gio = types.SimpleNamespace(
        SettingsSchemaSource=types.SimpleNamespace(get_default=lambda: _Source()),
        Settings=types.SimpleNamespace(new=lambda _sid: _BrokenSettings()),
    )
    _install_fake_gi(monkeypatch, fake_gio)
    assert saved_place.read() is None


@pytest.mark.parametrize(
    "corrupted_unpack",
    [
        b"\xff\xfe\xfd",
        "{invalid json",
        "[broken = toml",
        ("", 0.0, 0.0),
        ("Truncated",),
        ("NaN", float("nan"), 0.0),
    ],
)
def test_saved_place_read_rejects_corrupted_unpacked_values(monkeypatch, corrupted_unpack):
    class _Schema:
        def has_key(self, _key: str) -> bool:
            return True

    class _Source:
        def lookup(self, _sid: str, _rec: bool) -> Any:
            return _Schema()

    class _Val:
        def unpack(self) -> Any:
            return corrupted_unpack

    class _Settings:
        def get_value(self, _key: str) -> Any:
            return _Val()

    fake_gio = types.SimpleNamespace(
        SettingsSchemaSource=types.SimpleNamespace(get_default=lambda: _Source()),
        Settings=types.SimpleNamespace(new=lambda _sid: _Settings()),
    )
    _install_fake_gi(monkeypatch, fake_gio)
    assert saved_place.read() is None


@pytest.mark.xfail(
    strict=True,
    reason="Bug S5: geocode.GSettingsLocation.weather_location omits schema.has_key(LOCATION_KEY)",
)
def test_gsettings_location_checks_schema_has_key_before_opening_settings(monkeypatch):
    opened = False

    class _SchemaNoKey:
        def has_key(self, _key: str) -> bool:
            return False

    class _Source:
        def lookup(self, _sid: str, _rec: bool) -> Any:
            return _SchemaNoKey()

    def _new(_sid: str) -> Any:
        nonlocal opened
        opened = True
        raise RuntimeError("would abort process in real Gio if key missing")

    fake_gio = types.SimpleNamespace(
        SettingsSchemaSource=types.SimpleNamespace(get_default=lambda: _Source()),
        Settings=types.SimpleNamespace(new=_new),
    )
    _install_fake_gi(monkeypatch, fake_gio)
    assert geocode.GSettingsLocation().weather_location() is None
    assert opened is False


def test_system_location_handles_corrupted_non_utf8_symlink_and_unreadable_files(tmp_path):
    bad_utf8 = tmp_path / "zone_bad.tab"
    bad_utf8.write_bytes(b"\xff\xfe\x00invalid\x80")
    link = tmp_path / "localtime"
    link.symlink_to("/usr/share/zoneinfo/Europe/Madrid")
    info = geocode.system_location({"LANG": "uk_UA.UTF-8"}, localtime=link, zone_tab=bad_utf8)
    assert info["zone"] == "Europe/Madrid"
    assert info["zone_tab"] is None

    dangling = tmp_path / "zone_dangling.tab"
    dangling.symlink_to(tmp_path / "does_not_exist.tab")
    info2 = geocode.system_location({"LANG": "C"}, localtime=link, zone_tab=dangling)
    assert info2["zone_tab"] is None

    loop_a = tmp_path / "loop_a"
    loop_b = tmp_path / "loop_b"
    loop_a.symlink_to(loop_b)
    loop_b.symlink_to(loop_a)
    info3 = geocode.system_location({"LANG": "C"}, localtime=loop_a, zone_tab=bad_utf8)
    assert info3["zone"] is None

    if os.geteuid() != 0:
        secret = tmp_path / "zone_noperm.tab"
        secret.write_text("ES\t+4024-00341\tEurope/Madrid\n", encoding="utf-8")
        secret.chmod(0o000)
        try:
            info4 = geocode.system_location({"LANG": "C"}, localtime=link, zone_tab=secret)
            assert info4["zone_tab"] is None
        finally:
            secret.chmod(0o600)


def test_saved_place_picked_is_thread_safe_under_concurrent_calls():
    inputs = [
        ("Sagunt", 39.68, -0.27),
        ("Kyiv", 50.45, 30.52),
        ("", 0.0, 0.0),
        ("Invalid", 95.0, 0.0),
    ] * 25

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(saved_place.picked, inputs))

    assert results[0] == ("Sagunt", 39.68, -0.27)
    assert results[1] == ("Kyiv", 50.45, 30.52)
    assert results[2] is None
    assert results[3] is None
    assert len(results) == 100


# --- 7. Offline AST guard ---------------------------------------------------


def test_this_test_module_imports_no_network_libraries():
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    forbidden = {"urllib", "urllib.request", "http", "http.client", "socket", "requests", "httpx"}
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
            imported.add(node.module)
    assert imported.isdisjoint(forbidden), f"unexpected network imports: {imported & forbidden}"
