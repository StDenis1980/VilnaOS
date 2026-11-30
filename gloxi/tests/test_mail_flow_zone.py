# SPDX-License-Identifier: GPL-3.0-or-later
"""The day a letter was sent is the person's day, not the sender's."""

from __future__ import annotations

from datetime import date, timedelta, timezone

from gloxi.mail_flow import _sent

MADRID_WINTER = timezone(timedelta(hours=1))


def test_the_same_moment_is_the_same_day_from_any_zone():
    honolulu = _sent("Mon, 16 Nov 2026 23:30:00 -1000", MADRID_WINTER)
    berlin = _sent("Tue, 17 Nov 2026 10:30:00 +0100", MADRID_WINTER)
    assert honolulu == berlin == date(2026, 11, 17)


def test_a_date_without_a_zone_is_the_day_as_written():
    assert _sent("2026-11-16T23:30:00", MADRID_WINTER) == date(2026, 11, 16)
