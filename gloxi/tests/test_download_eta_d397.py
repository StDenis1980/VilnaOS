# SPDX-License-Identifier: GPL-3.0-or-later
"""Download estimates for NPU and TOD consent texts and large image updates."""

from __future__ import annotations

import json

import pytest

from gloxi import download_eta, netspeed
from gloxi.download_eta import FLAG_ENV, LARGE_UPDATE_BYTES, with_download_eta

NOW = 1_800_000_000.0
QUESTION = "Download the example component? Its licence is shown here."


@pytest.fixture(autouse=True)
def enable(monkeypatch):
    monkeypatch.setenv(FLAG_ENV, "1")


@pytest.fixture
def measured(tmp_path):
    # 8 Mbit/s is one million bytes per second.
    netspeed.save_measurement(tmp_path, 8.0, now=NOW)
    return tmp_path


def ask(folder, seconds, lang="en", kind="npu", text=QUESTION, now=NOW):
    return with_download_eta(text, kind, int(seconds * 1_000_000), lang, folder, now=now)


@pytest.mark.parametrize(
    ("seconds", "uk", "en", "es"),
    [
        (1, "Менше хвилини", "Less than a minute", "Menos de un minuto"),
        (59, "Менше хвилини", "Less than a minute", "Menos de un minuto"),
        (60, "Приблизно 1 хвилина", "About 1 minute", "Aproximadamente 1 minuto"),
        (61, "Приблизно 2 хвилини", "About 2 minutes", "Aproximadamente 2 minutos"),
        (4 * 60, "Приблизно 4 хвилини", "About 4 minutes", "Aproximadamente 4 minutos"),
        (5 * 60, "Приблизно 5 хвилин", "About 5 minutes", "Aproximadamente 5 minutos"),
        (11 * 60, "Приблизно 11 хвилин", "About 11 minutes", "Aproximadamente 11 minutos"),
        (12 * 60, "Приблизно 12 хвилин", "About 12 minutes", "Aproximadamente 12 minutos"),
        (14 * 60, "Приблизно 14 хвилин", "About 14 minutes", "Aproximadamente 14 minutos"),
        (21 * 60, "Приблизно 21 хвилина", "About 21 minutes", "Aproximadamente 21 minutos"),
        (22 * 60, "Приблизно 22 хвилини", "About 22 minutes", "Aproximadamente 22 minutos"),
        (25 * 60, "Приблизно 25 хвилин", "About 25 minutes", "Aproximadamente 25 minutos"),
        (59 * 60, "Приблизно 59 хвилин", "About 59 minutes", "Aproximadamente 59 minutos"),
        (59 * 60 + 1, "Приблизно 1 година", "About 1 hour", "Aproximadamente 1 hora"),
        (
            3600 + 60,
            "Приблизно 1 година і 1 хвилина",
            "About 1 hour and 1 minute",
            "Aproximadamente 1 hora y 1 minuto",
        ),
        (2 * 3600, "Приблизно 2 години", "About 2 hours", "Aproximadamente 2 horas"),
        (5 * 3600, "Приблизно 5 годин", "About 5 hours", "Aproximadamente 5 horas"),
        (11 * 3600, "Приблизно 11 годин", "About 11 hours", "Aproximadamente 11 horas"),
        (21 * 3600, "Приблизно 21 година", "About 21 hours", "Aproximadamente 21 horas"),
        (22 * 3600, "Приблизно 22 години", "About 22 hours", "Aproximadamente 22 horas"),
        (
            101 * 3600 + 13 * 60,
            "Приблизно 101 година і 13 хвилин",
            "About 101 hours and 13 minutes",
            "Aproximadamente 101 horas y 13 minutos",
        ),
    ],
)
def test_rounding_and_plural_forms(measured, seconds, uk, en, es):
    assert ask(measured, seconds, "uk") == f"{QUESTION} {uk} за вашої швидкості."
    assert ask(measured, seconds, "en") == f"{QUESTION} {en} at your speed."
    assert ask(measured, seconds, "es") == f"{QUESTION} {es} a tu velocidad."


@pytest.mark.parametrize("kind", ["npu", "tod"])
@pytest.mark.parametrize(
    ("lang", "line"),
    [
        ("uk", "Приблизно 3 хвилини за вашої швидкості."),
        ("en", "About 3 minutes at your speed."),
        ("es", "Aproximadamente 3 minutos a tu velocidad."),
    ],
)
def test_npu_and_tod_consent_keep_the_original_question(measured, kind, lang, line):
    assert ask(measured, 180, lang, kind) == f"{QUESTION} {line}"


@pytest.mark.parametrize(
    ("lang", "line"),
    [
        ("uk", "Приблизно 1 година і 20 хвилин за вашої швидкості."),
        ("en", "About 1 hour and 20 minutes at your speed."),
        ("es", "Aproximadamente 1 hora y 20 minutos a tu velocidad."),
    ],
)
def test_large_image_update(measured, lang, line):
    # At 2 Mbit/s, 1.2 GB takes 4800 seconds.
    netspeed.save_measurement(measured, 2.0, now=NOW)
    result = with_download_eta(QUESTION, "image_update", 1_200_000_000, lang, measured, now=NOW)
    assert result == f"{QUESTION} {line}"


def test_only_large_image_updates_get_an_estimate(measured):
    below = with_download_eta(
        QUESTION, "image_update", LARGE_UPDATE_BYTES - 1, "en", measured, now=NOW
    )
    assert below == QUESTION
    at = with_download_eta(QUESTION, "image_update", LARGE_UPDATE_BYTES, "en", measured, now=NOW)
    assert at == f"{QUESTION} About 17 minutes at your speed."
    # The consent questions for NPU and TOD always get an estimate, also for small downloads.
    for kind in ("npu", "tod"):
        assert ask(measured, 30, kind=kind) != QUESTION


@pytest.mark.parametrize("kind", download_eta.KINDS)
@pytest.mark.parametrize("lang", ["uk", "en", "es"])
def test_without_a_fresh_measurement_nothing_changes(tmp_path, kind, lang):
    def result():
        return with_download_eta(QUESTION, kind, 2 * LARGE_UPDATE_BYTES, lang, tmp_path, now=NOW)

    assert result() == QUESTION
    netspeed.save_measurement(tmp_path, 8.0, now=NOW - netspeed.MAX_AGE_SECONDS)
    assert result() != QUESTION
    netspeed.save_measurement(tmp_path, 8.0, now=NOW - netspeed.MAX_AGE_SECONDS - 1)
    assert result() == QUESTION
    netspeed.save_measurement(tmp_path, 8.0, now=NOW + 1)  # from the future
    assert result() == QUESTION


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        "{}",
        json.dumps({"download_mbit_s": 0, "at": NOW}),
        json.dumps({"download_mbit_s": True, "at": NOW}),
        json.dumps({"download_mbit_s": "20", "at": NOW}),
        json.dumps({"download_mbit_s": 10**400, "at": NOW}),
        json.dumps({"download_mbit_s": 20, "at": 10**400}),
        json.dumps({"download_mbit_s": 5e-324, "at": NOW}),
    ],
)
def test_an_unusable_measurement_leaves_the_question(tmp_path, content):
    (tmp_path / netspeed.MEASUREMENT_FILE).write_text(content, encoding="utf-8")
    for kind in download_eta.KINDS:
        assert (
            with_download_eta(QUESTION, kind, 2 * LARGE_UPDATE_BYTES, "uk", tmp_path, now=NOW)
            == QUESTION
        )


@pytest.mark.parametrize("size", [None, 0, -1, True, "1000", float("nan"), float("inf"), 10**400])
@pytest.mark.parametrize("kind", download_eta.KINDS)
def test_an_unknown_size_leaves_the_question(measured, kind, size):
    assert with_download_eta(QUESTION, kind, size, "en", measured, now=NOW) == QUESTION


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", " 1"])
def test_off_by_default_and_does_not_read_the_measurement(measured, monkeypatch, value):
    if value is None:
        monkeypatch.delenv(FLAG_ENV, raising=False)
    else:
        monkeypatch.setenv(FLAG_ENV, value)

    def forbidden(*args, **kwargs):
        raise AssertionError("the disabled feature read a measurement")

    monkeypatch.setattr(netspeed, "eta_for", forbidden)
    monkeypatch.setattr(netspeed, "load_measurement", forbidden)
    for kind in download_eta.KINDS:
        assert ask(measured, 2000, kind=kind) == QUESTION


@pytest.mark.parametrize(
    ("lang", "expected"),
    [
        ("uk_UA.UTF-8", "Приблизно 3 хвилини за вашої швидкості."),
        ("es-ES", "Aproximadamente 3 minutos a tu velocidad."),
        ("EN", "About 3 minutes at your speed."),
    ],
)
def test_locale_names(measured, lang, expected):
    assert ask(measured, 180, lang) == f"{QUESTION} {expected}"


@pytest.mark.parametrize("lang", ["de", "ca@valencia", "", "C"])
def test_other_languages_are_not_mixed_with_english(measured, lang):
    assert ask(measured, 180, lang) == QUESTION


def test_the_existing_estimate_decides_whether_to_add_a_line(measured, monkeypatch):
    calls = []
    original = netspeed.eta_for

    def spy(folder, size, now=None):
        calls.append((folder, size, now))
        return original(folder, size, now=now)

    monkeypatch.setattr(netspeed, "eta_for", spy)
    assert ask(measured, 180) != QUESTION
    assert calls == [(measured, 180_000_000, NOW)]
    monkeypatch.setattr(netspeed, "eta_for", lambda *args, **kwargs: None)
    assert ask(measured, 180) == QUESTION


def test_a_measurement_that_disappears_between_reads(measured, monkeypatch):
    monkeypatch.setattr(netspeed, "eta_for", lambda *args, **kwargs: "estimate")
    (measured / netspeed.MEASUREMENT_FILE).unlink()
    assert ask(measured, 180) == QUESTION


def test_default_folder_and_service_environment(tmp_path, monkeypatch):
    folder = tmp_path / "gloxi" / "models"
    netspeed.save_measurement(folder, 8.0, now=NOW)
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    expected = f"{QUESTION} About 3 minutes at your speed."
    assert with_download_eta(QUESTION, "tod", 180_000_000, "en", now=NOW) == expected

    service = {FLAG_ENV: "1", "XDG_DATA_HOME": str(tmp_path)}
    monkeypatch.delenv(FLAG_ENV)
    assert with_download_eta(QUESTION, "tod", 180_000_000, "en", now=NOW) == QUESTION
    assert (
        with_download_eta(QUESTION, "tod", 180_000_000, "en", now=NOW, environment=service)
        == expected
    )


def test_the_measurement_is_only_read(measured):
    path = measured / netspeed.MEASUREMENT_FILE
    before = path.read_bytes()
    for kind in download_eta.KINDS:
        ask(measured, 2000, kind=kind)
    assert list(measured.iterdir()) == [path]
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", "About 3 minutes at your speed."),
        ("Download?\n", "Download?\nAbout 3 minutes at your speed.\n"),
        ("Download? ", "Download? About 3 minutes at your speed."),
    ],
)
def test_surrounding_whitespace(measured, text, expected):
    assert ask(measured, 180, text=text) == expected


def test_unknown_kind_is_a_programming_error(measured):
    with pytest.raises(ValueError, match="unknown download kind"):
        ask(measured, 180, kind="other")
