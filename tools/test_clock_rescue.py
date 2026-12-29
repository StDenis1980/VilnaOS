#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of vilna-clock-rescue (obs/packages/vilna-branding), #1024."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import struct
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = (
    Path(__file__).resolve().parent.parent
    / "obs/packages/vilna-branding/vilna-clock-rescue"
)
_loader = importlib.machinery.SourceFileLoader("clock_rescue", str(SCRIPT))
rescue = importlib.util.module_from_spec(
    importlib.util.spec_from_loader("clock_rescue", _loader)
)
_loader.exec_module(rescue)

NOW = 1_800_000_000


def dns_reply(ident=7, flags=0x8180, address=bytes([192, 53, 103, 104])):
    question = rescue.dns_query("ptbtime3.ptb.de", ident)[12:]
    answer = struct.pack("!3HIH", 0xC00C, 1, 1, 60, len(address)) + address
    return struct.pack("!6H", ident, flags, 1, 1, 0, 0) + question + answer


def ntp_reply(unix, sent, first=0x24, stratum=1):
    seconds = (unix + rescue.NTP_EPOCH) % 2**32
    head = bytes([first, stratum]) + bytes(22) + sent + bytes(8)
    return head + struct.pack("!2I", seconds, 0)


class Parsing(unittest.TestCase):
    def test_dns_answer(self):
        self.assertEqual(rescue.dns_addresses(dns_reply(), 7), ["192.53.103.104"])

    def test_hostile_dns_replies_give_nothing(self):
        good = dns_reply()
        bad = [dns_reply(ident=8), dns_reply(flags=0x0100), dns_reply(flags=0x8183)]
        bad += [good[:cut] for cut in range(len(good))]
        for data in bad:
            self.assertEqual(rescue.dns_addresses(data, 7), [], data)

    def test_sntp_time(self):
        sent = b"12345678"
        self.assertEqual(rescue.sntp_time(ntp_reply(NOW, sent), sent), NOW)
        after_2036 = 2_200_000_000
        self.assertEqual(
            rescue.sntp_time(ntp_reply(after_2036, sent), sent), after_2036
        )

    def test_hostile_sntp_replies_give_nothing(self):
        sent = b"12345678"
        for reply in (
            None,
            b"",
            ntp_reply(NOW, sent)[:47],
            ntp_reply(NOW, b"other!!!"),
            ntp_reply(NOW, sent, first=0xE4),  # the server has no time
            ntp_reply(NOW, sent, first=0x23),  # not a server reply
            ntp_reply(NOW, sent, stratum=0),  # kiss-o'-death
        ):
            self.assertIsNone(rescue.sntp_time(reply, sent), reply)


class Deciding(unittest.TestCase):
    def test_only_a_large_error_and_never_before_the_build(self):
        floor = NOW - 100 * rescue.DAY
        self.assertTrue(rescue.worth_setting(NOW, NOW - 2000 * rescue.DAY, floor))
        self.assertFalse(rescue.worth_setting(NOW, NOW - 3600, floor))
        self.assertFalse(rescue.worth_setting(floor - 1, NOW, floor))
        self.assertFalse(
            rescue.worth_setting(floor + 60 * 365 * rescue.DAY, NOW, floor)
        )

    def test_nothing_is_asked_while_the_system_resolver_works(self):
        with (
            mock.patch.object(rescue, "chrony_needs_help", return_value=True),
            mock.patch.object(rescue, "system_resolves", return_value=True),
            mock.patch.object(rescue, "network_time") as asked,
        ):
            self.assertEqual(rescue.main(), 0)
        asked.assert_not_called()

    def test_time_sync_turned_off_is_left_alone(self):
        with mock.patch.object(rescue, "run", return_value=None):
            self.assertFalse(rescue.chrony_needs_help())


if __name__ == "__main__":
    unittest.main()
