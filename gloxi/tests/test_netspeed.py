# SPDX-License-Identifier: GPL-3.0-or-later
import pytest

from gloxi.netspeed import eta_seconds, eta_text, is_slow

GB = 1_000_000_000


def test_a_slower_link_takes_longer():
    assert eta_seconds(2 * GB, 10) > eta_seconds(2 * GB, 100) > 0


def test_a_bigger_file_takes_longer():
    assert eta_seconds(4 * GB, 50) > eta_seconds(GB, 50)


@pytest.mark.parametrize("speed", [0, -5, float("nan"), float("inf"), True, None, "9"])
def test_an_unusable_speed_gives_no_estimate_not_a_number(speed):
    assert eta_seconds(GB, speed) is None and eta_text(GB, speed) is None


@pytest.mark.parametrize("size", [0, -1, True, None])
def test_an_unusable_size_gives_no_estimate(size):
    assert eta_seconds(size, 50) is None


def test_the_text_names_hours_for_a_very_slow_link():
    assert "h" in eta_text(5 * GB, 2) and "min" in eta_text(GB, 50)


def test_slow_is_a_low_speed_only():
    assert is_slow(2) and not is_slow(80) and not is_slow(0)


def test_a_fresh_measurement_is_remembered_and_an_old_one_is_not(tmp_path):
    from gloxi.netspeed import MAX_AGE_SECONDS, load_measurement, save_measurement

    save_measurement(tmp_path, 42.5, now=1_000.0)
    assert load_measurement(tmp_path, now=1_000.0 + 60) == 42.5
    assert load_measurement(tmp_path, now=1_000.0 + MAX_AGE_SECONDS + 1) is None
    assert load_measurement(tmp_path, now=500.0) is None  # from the future: not believed


@pytest.mark.parametrize("bad", [0, -3, float("nan"), float("inf"), True, None])
def test_a_bad_number_is_never_saved(tmp_path, bad):
    from gloxi.netspeed import load_measurement, save_measurement

    save_measurement(tmp_path, bad)
    assert load_measurement(tmp_path) is None


def test_a_damaged_file_is_no_measurement(tmp_path):
    from gloxi.netspeed import MEASUREMENT_FILE, load_measurement

    (tmp_path / MEASUREMENT_FILE).write_text("{not json", encoding="utf-8")
    assert load_measurement(tmp_path) is None


def test_the_result_of_the_speed_test_gives_the_download_speed_only_when_it_worked():
    from gloxi.netspeed import download_mbit

    ok = {"available": True, "download_mbit_s": 80.0}
    assert download_mbit(ok) == 80.0
    assert download_mbit({"structuredContent": ok}) == 80.0
    assert download_mbit('{"available": true, "download_mbit_s": 12}') == 12.0
    assert download_mbit({"available": False, "download_mbit_s": 80.0}) is None
    assert download_mbit({"available": True, "download_mbit_s": "fast"}) is None
    assert download_mbit("no") is None and download_mbit(None) is None


def test_the_consent_text_says_how_long_only_after_a_fresh_measurement(tmp_path):
    from gloxi.cli import with_eta
    from gloxi.netspeed import save_measurement

    assert with_eta("Download?", tmp_path, 2 * GB) == "Download?"
    save_measurement(tmp_path, 20.0)
    assert "min" in with_eta("Download?", tmp_path, 2 * GB)


def test_a_speed_test_answer_from_sandro_is_remembered_for_the_consent_texts(tmp_path, monkeypatch):
    from gloxi.engine import models_dir
    from gloxi.netspeed import load_measurement
    from gloxi.tools import FileTools

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    tools = FileTools.__new__(FileTools)
    tools._remember_speed({"available": True, "download_mbit_s": 33.0})
    assert load_measurement(models_dir()) == 33.0
