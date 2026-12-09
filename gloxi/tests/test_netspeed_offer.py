# SPDX-License-Identifier: GPL-3.0-or-later
"""A slow internet postpones the offer of a better model; it is not a "no"."""

from __future__ import annotations

from test_upgrade import GIB, run_cli

from gloxi.netspeed import save_measurement


def test_a_slow_internet_postpones_the_offer_without_recording_an_answer(tmp_path):
    save_measurement(tmp_path, 2.0)
    fetched = []
    text = run_cli(tmp_path, "y", 14.0, fetched, ram=16 * GIB)
    assert "slow" in text and fetched == []
    assert "will not ask again" not in text


def test_the_offer_returns_on_a_faster_network(tmp_path):
    save_measurement(tmp_path, 2.0)
    run_cli(tmp_path, "y", 14.0, [], ram=16 * GIB)
    save_measurement(tmp_path, 200.0)
    fetched = []
    text = run_cli(tmp_path, "y", 14.0, fetched, ram=16 * GIB)
    assert fetched and "min" in text


def test_without_a_measurement_nothing_changes(tmp_path):
    text = run_cli(tmp_path, "n", 14.0, [], ram=16 * GIB)
    assert "slow" not in text and "at your speed" not in text
