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
