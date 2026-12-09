# SPDX-License-Identifier: GPL-3.0-or-later
"""A message asked during the warm-up does not wait behind it."""

from fake_server import FakeLlamaServer
from helpers import make_conversation


def test_a_message_stops_the_warm_up_before_it_waits_for_the_model():
    conv = make_conversation(FakeLlamaServer("Так."))
    stopped = []
    conv.router.local.cancel_prefill = lambda: stopped.append(True)
    text = "".join(conv.ask("привіт", conv.route("привіт")))
    assert stopped == [True]
    assert "Так." in text
