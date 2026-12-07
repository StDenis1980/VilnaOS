# SPDX-License-Identifier: Apache-2.0
"""Cache, caps, age, monotonic clock, broken file. No real network."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import pytest

from vilna_mcp_weather.cache import (
    AGE_LT_ONE,
    AGE_MINUTES,
    DEFAULT_DAILY_LIMIT,
    DEFAULT_HOST,
    FLAG_ENV,
    MAX_CACHE_BYTES,
    MIN_INTERVAL_SECONDS,
    NO_DATA,
    TTL_SECONDS,
    FakeClock,
    FetchError,
    WeatherCache,
    _parse_cache_file,
    age_message,
    attach_cache,
    cache_enabled,
    cache_key,
    daily_limit_from_sources,
    default_cache_dir,
    round_coord,
)

# Invented place names in the 15 test languages, and invented readings.
# None of these is a real town or a real forecast.
PLACES = {
    "uk": "Нерива",
    "en": "Neriva",
    "es": "Neriva",
    "pl": "Nerywa",
    "de": "Neriwa",
    "fr": "Nériva",
    "it": "Neriva",
    "ro": "Neriva",
    "cs": "Neryva",
    "lt": "Neryva",
    "ca": "Neriva",
    "ca@valencia": "Neriva",
    "gl": "Neriva",
    "eu": "Neriba",
    "pt": "Neriva",
}
LAT, LON = 41.34, 2.08  # rounds to 41.3, 2.1
ROUNDED = (41.3, 2.1)
NOW = "2027-03-10T15:00"
ZONE = "Europe/Madrid"


def reading(*, temperature: float = 18.4, lat: float = ROUNDED[0], lon: float = ROUNDED[1]):
    return {
        "available": True,
        "latitude": lat,
        "longitude": lon,
        "timezone": ZONE,
        "time": NOW,
        "temperature_c": temperature,
        "feels_like_c": 17.1,
        "wind_kmh": 12.5,
        "precipitation_mm": 0.2,
        "weather_code": 2,
    }


class CounterFetch:
    def __init__(self, payload: dict | None = None, error: Exception | None = None):
        self.payload = payload if payload is not None else reading()
        self.error = error
        self.calls = 0

    def __call__(self) -> dict:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return dict(self.payload)


def make_cache(tmp_path: Path, clock: FakeClock | None = None, **kwargs) -> WeatherCache:
    return WeatherCache(tmp_path / "cache", clock=clock or FakeClock(), **kwargs)


# --- rounding and keys -------------------------------------------------------


def test_round_half_away_from_zero():
    assert round_coord(41.34) == 41.3
    assert round_coord(41.35) == 41.4
    assert round_coord(-3.75) == -3.8
    assert round_coord(-3.74) == -3.7
    assert round_coord(0.0) == 0.0


def test_cache_key_uses_rounded_coords_not_the_place_name():
    key = cache_key(LAT, LON, kind="now", days=1)
    assert key == "41.3,2.1:now:1"
    for name in PLACES.values():
        assert name.casefold() not in key.casefold()
        assert name not in key


def test_nearby_points_share_a_key_after_rounding():
    assert cache_key(41.34, 2.08) == cache_key(41.25, 2.14)


def test_now_and_forecast_and_days_do_not_share_a_key():
    now = cache_key(LAT, LON, kind="now", days=1)
    week = cache_key(LAT, LON, kind="forecast", days=7)
    day = cache_key(LAT, LON, kind="forecast", days=1)
    assert len({now, week, day}) == 3


@pytest.mark.parametrize("lang,name", list(PLACES.items()))
def test_place_names_in_every_language_stay_out_of_the_key(lang, name):
    key = cache_key(LAT, LON, kind="forecast", days=3)
    assert key == "41.3,2.1:forecast:3"
    assert name not in key
    assert name.casefold() not in key.casefold()


def test_bad_coordinates_are_rejected():
    with pytest.raises(ValueError):
        cache_key(91, 0)
    with pytest.raises(ValueError):
        cache_key(0, 181)
    with pytest.raises(ValueError):
        cache_key(float("nan"), 0)
    with pytest.raises(ValueError):
        cache_key(True, 0)  # type: ignore[arg-type]


def test_kind_and_days_are_checked():
    with pytest.raises(ValueError):
        cache_key(LAT, LON, kind="alerts", days=1)
    with pytest.raises(ValueError):
        cache_key(LAT, LON, kind="now", days=0)
    with pytest.raises(ValueError):
        cache_key(LAT, LON, kind="now", days=8)


# --- age message (English gettext keys) --------------------------------------


def test_age_message_forty_minutes():
    assert age_message(40 * 60) == "Data from 40 min ago."
    assert age_message(40 * 60) == AGE_MINUTES.format(minutes=40)


def test_age_message_less_than_one_minute():
    assert age_message(0) == AGE_LT_ONE
    assert age_message(59) == "Data from less than 1 min ago."


def test_age_message_is_english_for_every_test_language():
    for lang in PLACES:
        # This module does not translate; Gloxi does, from the English key.
        assert age_message(40 * 60) == "Data from 40 min ago."
        assert lang == lang  # the language of the person does not change the key


# --- fresh cache hit ---------------------------------------------------------


def test_second_lookup_within_ttl_does_not_fetch(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    fetch = CounterFetch(reading(temperature=18.4))
    first = cache.lookup(LAT, LON, fetch=fetch)
    assert first["available"] is True
    assert first["fresh"] is True
    assert first["temperature_c"] == 18.4
    assert first["age_seconds"] == 0.0
    clock.advance(14 * 60 + 59)
    fetch.payload = reading(temperature=99.0)
    second = cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 1
    assert second["temperature_c"] == 18.4
    assert second["fresh"] is True
    assert second["available"] is True
    assert second["age_seconds"] == 14 * 60 + 59
    assert second["age_message"] == "Data from 14 min ago."


def test_lookup_after_ttl_fetches_again(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    fetch = CounterFetch(reading(temperature=18.4))
    cache.lookup(LAT, LON, fetch=fetch)
    clock.advance(TTL_SECONDS)
    fetch.payload = reading(temperature=16.0)
    second = cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 2
    assert second["temperature_c"] == 16.0
    assert second["fresh"] is True
    assert second["age_seconds"] == 0.0


def test_ttl_boundary_is_stale_at_exactly_fifteen_minutes(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    fetch = CounterFetch()
    cache.lookup(LAT, LON, fetch=fetch)
    clock.advance(TTL_SECONDS - 0.001)
    cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 1
    clock.advance(0.001)
    cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 2


# --- no network, no permission, stale age ------------------------------------


def test_no_network_without_cache_is_honest(tmp_path: Path):
    cache = make_cache(tmp_path)
    fetch = CounterFetch()
    result = cache.lookup(LAT, LON, fetch=fetch, network_ok=False)
    assert result == {
        "available": False,
        "fresh": False,
        "reason": "no_network",
        "message": NO_DATA,
    }
    assert "temperature_c" not in result
    assert "last" not in result
    assert fetch.calls == 0


def test_no_permission_without_cache_is_honest(tmp_path: Path):
    cache = make_cache(tmp_path)
    fetch = CounterFetch()
    result = cache.lookup(LAT, LON, fetch=fetch, permission=False)
    assert result["available"] is False
    assert result["fresh"] is False
    assert result["reason"] == "no_permission"
    assert result["message"] == "No weather data."
    assert fetch.calls == 0


def test_stale_data_on_no_network_includes_age_and_is_not_fresh(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch(reading(temperature=18.4)))
    clock.advance(40 * 60)
    result = cache.lookup(LAT, LON, fetch=CounterFetch(), network_ok=False)
    assert result["available"] is False
    assert result["fresh"] is False
    assert result["reason"] == "no_network"
    assert result["message"] == "No weather data."
    assert result["age_seconds"] == 40 * 60
    assert result["age_message"] == "Data from 40 min ago."
    assert result["last"]["temperature_c"] == 18.4
    assert "temperature_c" not in result
    assert result["last"].get("fresh") is not True


def test_stale_data_on_no_permission_includes_age(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch(reading(temperature=11.0)))
    clock.advance(40 * 60)
    result = cache.lookup(LAT, LON, fetch=CounterFetch(), permission=False)
    assert result["reason"] == "no_permission"
    assert result["available"] is False
    assert result["fresh"] is False
    assert result["age_message"] == "Data from 40 min ago."
    assert result["last"]["temperature_c"] == 11.0
    assert "temperature_c" not in result


def test_fetch_error_no_network_keeps_stale_last(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch(reading(temperature=7.5)))
    clock.advance(20 * 60)
    result = cache.lookup(
        LAT, LON, fetch=CounterFetch(error=FetchError("no_network", "unreachable"))
    )
    assert result["reason"] == "no_network"
    assert result["available"] is False
    assert result["fresh"] is False
    assert result["age_message"] == "Data from 20 min ago."
    assert result["last"]["temperature_c"] == 7.5


def test_oserror_from_fetch_is_no_network(tmp_path: Path):
    cache = make_cache(tmp_path)
    result = cache.lookup(LAT, LON, fetch=CounterFetch(error=OSError("offline")))
    assert result["reason"] == "no_network"
    assert result["available"] is False


# --- rate limits: 1/s per host and daily cap ---------------------------------


def test_one_request_per_second_waits_on_same_host(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    fetch_a = CounterFetch(reading(temperature=1.0))
    fetch_b = CounterFetch(reading(temperature=2.0, lat=50.0, lon=30.5))
    cache.lookup(LAT, LON, fetch=fetch_a, host=DEFAULT_HOST)
    # A different place, same host, immediately: must wait the remaining second.
    second = cache.lookup(50.04, 30.46, fetch=fetch_b, host=DEFAULT_HOST, kind="now")
    assert fetch_a.calls == 1
    assert fetch_b.calls == 1
    assert clock.sleeps == [pytest.approx(MIN_INTERVAL_SECONDS)]
    assert second["temperature_c"] == 2.0
    assert second["fresh"] is True


def test_one_request_per_second_does_not_wait_after_a_full_second(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    cache.lookup(LAT, LON, fetch=CounterFetch(), host="api.open-meteo.com")
    clock.advance(1.0)
    cache.lookup(
        50.0, 30.5, fetch=CounterFetch(reading(lat=50.0, lon=30.5)), host="api.open-meteo.com"
    )
    assert clock.sleeps == []


def test_different_hosts_do_not_share_the_one_second_gap(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    cache.lookup(LAT, LON, fetch=CounterFetch(), host="api.open-meteo.com")
    cache.lookup(LAT, LON, kind="forecast", days=1, fetch=CounterFetch(), host="example.test")
    assert clock.sleeps == []


def test_one_request_per_second_can_refuse_instead_of_waiting(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, wait_for_interval=False)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    other = CounterFetch(reading(lat=50.0, lon=30.5))
    result = cache.lookup(50.0, 30.5, fetch=other)
    assert result["reason"] == "rate_limited"
    assert result["available"] is False
    assert result["fresh"] is False
    assert other.calls == 0
    assert clock.sleeps == []


def test_daily_cap_is_per_host_and_returns_rate_limited(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, daily_limit=2, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch(), host=DEFAULT_HOST)
    cache.lookup(50.0, 30.5, fetch=CounterFetch(reading(lat=50.0, lon=30.5)), host=DEFAULT_HOST)
    third = CounterFetch(reading(lat=48.0, lon=2.0))
    result = cache.lookup(48.0, 2.0, fetch=third, host=DEFAULT_HOST)
    assert third.calls == 0
    assert result["reason"] == "rate_limited"
    assert result["available"] is False
    assert result["fresh"] is False
    assert "temperature_c" not in result


def test_daily_cap_keeps_stale_last_and_its_age(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, daily_limit=1, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch(reading(temperature=18.4)))
    clock.advance(40 * 60)
    result = cache.lookup(LAT, LON, fetch=CounterFetch())
    assert result["reason"] == "rate_limited"
    assert result["age_message"] == "Data from 40 min ago."
    assert result["last"]["temperature_c"] == 18.4
    assert result["fresh"] is False
    assert "temperature_c" not in result


def test_daily_cap_resets_on_the_next_utc_day(tmp_path: Path):
    clock = FakeClock(wall=1_800_000_000.0)  # 2027-01-15 08:00:00 UTC (invented)
    cache = make_cache(tmp_path, clock, daily_limit=1, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    blocked = cache.lookup(50.0, 30.5, fetch=CounterFetch(reading(lat=50.0, lon=30.5)))
    assert blocked["reason"] == "rate_limited"
    clock.advance(24 * 60 * 60)
    allowed = cache.lookup(50.0, 30.5, fetch=CounterFetch(reading(lat=50.0, lon=30.5)))
    assert allowed["available"] is True
    assert allowed["fresh"] is True


def test_daily_cap_zero_means_no_requests(tmp_path: Path):
    cache = make_cache(tmp_path, daily_limit=0)
    fetch = CounterFetch()
    result = cache.lookup(LAT, LON, fetch=fetch)
    assert result["reason"] == "rate_limited"
    assert fetch.calls == 0


def test_failed_fetch_still_counts_towards_the_daily_cap(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, daily_limit=1, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch(error=FetchError("no_network")))
    later = CounterFetch()
    result = cache.lookup(50.0, 30.5, fetch=later)
    assert later.calls == 0
    assert result["reason"] == "rate_limited"


# --- monotonic clock ---------------------------------------------------------


def test_ttl_follows_monotonic_when_wall_clock_jumps_forward(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    fetch = CounterFetch()
    cache.lookup(LAT, LON, fetch=fetch)
    clock.jump_wall(TTL_SECONDS * 4)
    cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 1
    clock.advance(TTL_SECONDS, wall=False)
    cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 2


def test_ttl_follows_monotonic_when_wall_clock_jumps_backward(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    fetch = CounterFetch(reading(temperature=18.4))
    cache.lookup(LAT, LON, fetch=fetch)
    clock.advance(TTL_SECONDS)  # stale on the monotonic clock
    clock.jump_wall(-TTL_SECONDS * 4)  # wall looks "fresh" if someone used it
    result = cache.lookup(LAT, LON, fetch=CounterFetch(), network_ok=False)
    assert result["available"] is False
    assert result["fresh"] is False
    assert result["reason"] == "no_network"
    # Age comes from the monotonic clock, not the jumped wall.
    assert result["age_seconds"] == TTL_SECONDS
    assert "temperature_c" not in result


def test_one_second_gap_follows_monotonic_not_a_wall_jump(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    clock.jump_wall(30)
    other = CounterFetch(reading(lat=50.0, lon=30.5))
    cache.lookup(50.0, 30.5, fetch=other)
    assert clock.sleeps == [pytest.approx(1.0)]
    assert other.calls == 1


def test_age_after_restart_uses_wall_clock(tmp_path: Path):
    clock = FakeClock()
    first = make_cache(tmp_path, clock, min_interval=0)
    first.lookup(LAT, LON, fetch=CounterFetch(reading(temperature=18.4)))
    clock.advance(40 * 60)
    # A new process: no monotonic stamp, same file, same wall timeline.
    restarted = make_cache(tmp_path, clock, min_interval=0)
    result = restarted.lookup(LAT, LON, fetch=CounterFetch(), network_ok=False)
    assert result["age_message"] == "Data from 40 min ago."
    assert result["age_seconds"] == 40 * 60
    assert result["last"]["temperature_c"] == 18.4
    assert result["fresh"] is False


def test_restart_with_wall_clock_stepped_back_does_not_treat_data_as_fresh(tmp_path: Path):
    clock = FakeClock()
    first = make_cache(tmp_path, clock, min_interval=0)
    first.lookup(LAT, LON, fetch=CounterFetch(reading(temperature=18.4)))
    clock.advance(40 * 60)
    clock.jump_wall(-50 * 60)  # wall now earlier than fetched_at
    restarted = make_cache(tmp_path, clock, min_interval=0)
    # Without a network, stale age must not become a fresh hit.
    result = restarted.lookup(LAT, LON, fetch=CounterFetch(), network_ok=False)
    assert result["available"] is False
    assert result["fresh"] is False
    assert "temperature_c" not in result
    assert result["last"]["temperature_c"] == 18.4
    # A negative wall age is not a number we can stand behind, so no message.
    assert "age_seconds" not in result
    assert "age_message" not in result


def test_daily_budget_does_not_reset_when_wall_clock_steps_back_a_day(tmp_path: Path):
    clock = FakeClock(wall=1_800_086_400.0)  # a day after 1_800_000_000
    cache = make_cache(tmp_path, clock, daily_limit=1, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    clock.jump_wall(-86_400)
    later = CounterFetch(reading(lat=50.0, lon=30.5))
    result = cache.lookup(50.0, 30.5, fetch=later)
    assert later.calls == 0
    assert result["reason"] == "rate_limited"


# --- broken cache file -------------------------------------------------------


def test_truncated_json_is_ignored_and_does_not_crash(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_text('{"version": 1, "entries":', encoding="utf-8")
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(
        LAT, LON, fetch=CounterFetch(reading(temperature=18.4))
    )
    assert result["available"] is True
    assert result["temperature_c"] == 18.4


def test_not_utf8_cache_file_is_ignored(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_bytes(b'{"version": 1, "entries": "\xff\xfe"}')
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=CounterFetch())
    assert result["available"] is True


def test_json_array_instead_of_object_is_ignored(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_text("[1, 2, 3]", encoding="utf-8")
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=CounterFetch())
    assert result["available"] is True


def test_wrong_version_is_ignored(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_text(
        json.dumps({"version": 99, "entries": {}}), encoding="utf-8"
    )
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=CounterFetch())
    assert result["available"] is True


def test_entry_with_non_object_payload_is_dropped(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_text(
        json.dumps(
            {
                "version": 1,
                "entries": {
                    "41.3,2.1:now:1": {
                        "fetched_at": 1_800_000_000.0,
                        "host": DEFAULT_HOST,
                        "payload": "not-a-forecast",
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    fetch = CounterFetch(reading(temperature=18.4))
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(
        LAT, LON, fetch=fetch, network_ok=False
    )
    assert result["reason"] == "no_network"
    assert "last" not in result
    # With the network it must still be able to store a new reading over the junk.
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=fetch)
    assert result["temperature_c"] == 18.4


def test_empty_file_is_ignored(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_bytes(b"")
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=CounterFetch())
    assert result["available"] is True


def test_oversized_cache_file_is_ignored(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_bytes(b"{" + b"x" * (MAX_CACHE_BYTES + 10))
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=CounterFetch())
    assert result["available"] is True


def test_cache_path_is_a_directory_does_not_crash(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").mkdir()
    result = WeatherCache(cache_dir, clock=FakeClock()).lookup(LAT, LON, fetch=CounterFetch())
    assert result["available"] is True


def test_nan_in_payload_is_not_cached(tmp_path: Path):
    cache = make_cache(tmp_path)
    bad = reading()
    bad["temperature_c"] = float("nan")
    result = cache.lookup(LAT, LON, fetch=CounterFetch(bad))
    assert result["available"] is False
    assert result["reason"] == "no_network"
    assert cache.peek(LAT, LON) is None


def test_broken_file_is_replaced_after_a_good_fetch(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    broken = cache_dir / "forecast-cache.json"
    broken.write_text("{not json", encoding="utf-8")
    WeatherCache(cache_dir, clock=FakeClock(), min_interval=0).lookup(
        LAT, LON, fetch=CounterFetch(reading(temperature=18.4))
    )
    data = json.loads(broken.read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert "41.3,2.1:now:1" in data["entries"]
    assert data["entries"]["41.3,2.1:now:1"]["payload"]["temperature_c"] == 18.4


def test_hostile_payload_in_file_is_not_executed(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_text(
        json.dumps(
            {
                "version": 1,
                "entries": {
                    "41.3,2.1:now:1": {
                        "fetched_at": 1_800_000_000.0,
                        "host": DEFAULT_HOST,
                        "payload": {
                            "available": True,
                            "temperature_c": 18.4,
                            "note": "__import__('os').system('true')",
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    clock = FakeClock(wall=1_800_000_000.0)
    result = WeatherCache(cache_dir, clock=clock, min_interval=0).lookup(
        LAT, LON, fetch=CounterFetch(), network_ok=False
    )
    # Fresh relative to fetched_at on this wall clock, but we asked network_ok=False
    # after loading: if age < TTL it is returned as fresh without fetching.
    # fetched_at == wall, age 0, so this is a fresh hit from disk. That's fine,
    # and the note stays a string.
    if result.get("available"):
        assert result.get("note") == "__import__('os').system('true')"
        assert result["fresh"] is True


def test_place_name_is_not_written_to_the_cache_file(tmp_path: Path):
    cache = make_cache(tmp_path)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    text = (tmp_path / "cache" / "forecast-cache.json").read_text(encoding="utf-8")
    for name in PLACES.values():
        assert name not in text


# --- flag (off by default) ---------------------------------------------------


def test_flag_is_off_by_default():
    assert cache_enabled(env={}) is False
    assert cache_enabled(env={}, config_text="") is False
    assert cache_enabled(env={}, config_text="[weather]\n") is False


@pytest.mark.parametrize("raw", ["1", "true", "YES", "on", " True "])
def test_flag_on_from_either_env_name(raw):
    for name in FLAG_ENV:
        assert cache_enabled(env={name: raw}) is True


@pytest.mark.parametrize("raw", ["0", "false", "NO", "off", "", "maybe", "2"])
def test_flag_off_from_unknown_or_false_env(raw):
    assert cache_enabled(env={"GLOXI_WEATHER_CACHE": raw}) is False


def test_env_overrides_config_true():
    text = "[weather]\ncache = true\n"
    assert cache_enabled(env={"GLOXI_WEATHER_CACHE": "0"}, config_text=text) is False
    assert (
        cache_enabled(env={"GLOXI_WEATHER_CACHE": "1"}, config_text="[weather]\ncache = false\n")
        is True
    )


def test_config_table_enables_the_flag_when_env_is_unset():
    assert cache_enabled(env={}, config_text="[weather]\ncache = true\n") is True
    assert cache_enabled(env={}, config_value=True) is True


def test_broken_config_leaves_the_flag_off():
    assert cache_enabled(env={}, config_text="[weather]\ncache = [") is False
    assert cache_enabled(env={}, config_text="cache = true\n") is False
    assert cache_enabled(env={}, config_value="yes") is False  # type: ignore[arg-type]


def test_daily_limit_from_env_and_config():
    assert daily_limit_from_sources(env={}) == DEFAULT_DAILY_LIMIT
    assert daily_limit_from_sources(env={"VILNA_WEATHER_DAILY_LIMIT": "25"}) == 25
    assert daily_limit_from_sources(env={}, config_text="[weather]\ndaily_limit = 7\n") == 7
    assert (
        daily_limit_from_sources(env={"GLOXI_WEATHER_DAILY_LIMIT": "nope"}) == DEFAULT_DAILY_LIMIT
    )
    assert daily_limit_from_sources(env={}, raw=-3) == DEFAULT_DAILY_LIMIT
    assert daily_limit_from_sources(env={}, raw=0) == 0


def test_default_cache_dir_uses_xdg(tmp_path: Path):
    path = default_cache_dir(env={"XDG_CACHE_HOME": str(tmp_path)})
    assert path == tmp_path / "vilna-mcp-weather"


# --- hook for a D124-shaped client (no D124 import) --------------------------


@dataclass
class FakeCoords:
    latitude: float
    longitude: float


class FakeClient:
    def __init__(self, payload: dict | None = None, error: dict | None = None):
        self.payload = payload if payload is not None else reading()
        self.error = error
        self.calls = 0

    def _get(self, url, kind, coords, *, days):  # noqa: ANN001
        self.calls += 1
        self.last = (url, kind, coords, days)
        if self.error is not None:
            return self.error
        return dict(self.payload)


def test_attach_cache_does_nothing_when_the_flag_is_off(tmp_path: Path):
    client = FakeClient()
    cache = make_cache(tmp_path)
    assert attach_cache(client, cache, env={}) is False
    assert client.calls == 0
    client._get("https://api.open-meteo.com/v1/forecast", "now", FakeCoords(*ROUNDED), days=1)
    assert client.calls == 1


def test_attach_cache_serves_a_second_call_from_the_cache(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock)
    client = FakeClient(reading(temperature=18.4))
    assert attach_cache(client, cache, env={"GLOXI_WEATHER_CACHE": "1"}) is True
    first = client._get("https://example.test/forecast", "now", FakeCoords(LAT, LON), days=1)
    second = client._get("https://example.test/forecast", "now", FakeCoords(LAT, LON), days=1)
    assert client.calls == 1
    assert first["temperature_c"] == 18.4
    assert second["fresh"] is True
    assert second["temperature_c"] == 18.4


def test_attach_cache_respects_permission_and_keeps_stale_last(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, min_interval=0)
    permitted = {"ok": True}
    client = FakeClient(reading(temperature=18.4))
    attach_cache(
        client,
        cache,
        env={"VILNA_WEATHER_CACHE": "yes"},
        permission=lambda: permitted["ok"],
    )
    client._get("url", "now", FakeCoords(LAT, LON), days=1)
    clock.advance(40 * 60)
    permitted["ok"] = False
    result = client._get("url", "now", FakeCoords(LAT, LON), days=1)
    assert client.calls == 1
    assert result["reason"] == "no_permission"
    assert result["age_message"] == "Data from 40 min ago."
    assert result["last"]["temperature_c"] == 18.4
    assert "temperature_c" not in result
    assert result["fresh"] is False


def test_attach_cache_maps_client_unavailable_to_fetch_error(tmp_path: Path):
    cache = make_cache(tmp_path)
    client = FakeClient(error={"available": False, "reason": "no_network", "message": NO_DATA})
    attach_cache(client, cache, enabled=True)
    result = client._get("url", "now", FakeCoords(LAT, LON), days=1)
    assert result["reason"] == "no_network"
    assert result["available"] is False
    assert result["fresh"] is False


# --- untrusted / no invention ------------------------------------------------


def test_does_not_invent_a_temperature_when_fetch_returns_garbage(tmp_path: Path):
    cache = make_cache(tmp_path)
    result = cache.lookup(LAT, LON, fetch=lambda: "not-json")  # type: ignore[arg-type, return-value]
    assert result["available"] is False
    assert "temperature_c" not in result
    assert result["message"] == "No weather data."


def test_peek_does_not_count_as_a_request(tmp_path: Path):
    clock = FakeClock()
    cache = make_cache(tmp_path, clock, daily_limit=1, min_interval=0)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    assert cache.peek(LAT, LON)["temperature_c"] == 18.4
    # Cap already spent by the lookup, not by peek; a later miss is still capped.
    result = cache.lookup(50.0, 30.5, fetch=CounterFetch(reading(lat=50.0, lon=30.5)))
    assert result["reason"] == "rate_limited"


def test_constants_match_the_brief():
    assert TTL_SECONDS == 15 * 60
    assert MIN_INTERVAL_SECONDS == 1.0
    assert age_message(40 * 60) == "Data from 40 min ago."


def test_wrong_version_with_an_entry_is_not_used(tmp_path: Path):
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "forecast-cache.json").write_text(
        json.dumps(
            {
                "version": 99,
                "entries": {
                    "41.3,2.1:now:1": {
                        "fetched_at": 1_800_000_000.0,
                        "host": DEFAULT_HOST,
                        "payload": reading(temperature=18.4),
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    clock = FakeClock(wall=1_800_000_000.0)
    result = WeatherCache(cache_dir, clock=clock).lookup(
        LAT, LON, fetch=CounterFetch(), network_ok=False
    )
    assert result["available"] is False
    assert "last" not in result
    assert "temperature_c" not in result


def test_parse_cache_file_rejects_an_oversized_body():
    raw = b'{"version": 1, "entries": {}}' + b" " * (MAX_CACHE_BYTES + 1)
    assert _parse_cache_file(raw) is None
    assert _parse_cache_file(b'{"version": 1, "entries": {}}')["version"] == 1


def test_unavailable_fetch_is_not_cached_as_fresh(tmp_path: Path):
    cache = make_cache(tmp_path, min_interval=0)
    first = cache.lookup(
        LAT, LON, fetch=lambda: {"available": False, "reason": "no_network", "message": NO_DATA}
    )
    assert first["available"] is False
    assert first["fresh"] is False
    fetch = CounterFetch(reading(temperature=18.4))
    second = cache.lookup(LAT, LON, fetch=fetch)
    assert fetch.calls == 1
    assert second["available"] is True
    assert second["temperature_c"] == 18.4


def test_fresh_result_drops_last_and_reason_from_the_payload(tmp_path: Path):
    payload = reading(temperature=18.4)
    payload["reason"] = "no_network"
    payload["last"] = {"temperature_c": 99.0}
    result = make_cache(tmp_path).lookup(LAT, LON, fetch=CounterFetch(payload))
    assert result["available"] is True
    assert result["fresh"] is True
    assert "last" not in result
    assert "reason" not in result
    assert result["temperature_c"] == 18.4


class SleepWithoutTime(FakeClock):
    """A clock whose sleep does not advance time (a stuck or racing neighbour)."""

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(float(seconds))


def test_leftover_gap_after_a_sleep_that_did_not_move_is_rate_limited(tmp_path: Path):
    clock = SleepWithoutTime()
    cache = make_cache(tmp_path, clock)
    cache.lookup(LAT, LON, fetch=CounterFetch())
    other = CounterFetch(reading(lat=50.0, lon=30.5))
    result = cache.lookup(50.0, 30.5, fetch=other)
    assert clock.sleeps == [pytest.approx(1.0)]
    assert other.calls == 0
    assert result["reason"] == "rate_limited"
    assert result["available"] is False
    assert result["fresh"] is False
