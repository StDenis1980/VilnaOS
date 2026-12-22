# SPDX-License-Identifier: GPL-3.0-or-later
"""A real request stays one when the sentence also holds a complaint or a quoted name."""

import pytest

from gloxi.request_guard import request_part


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Не чую, зроби гучніше", "гучніше"),
        ("No, not that. Turn the volume down", "volume down"),
        ('Copy "old report.txt" to Archive', "Copy"),
        ("Can you turn the volume down", "volume down"),
    ],
)
def test_a_request_is_still_read(text, kept):
    assert kept in request_part(text)
