#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/egress_watch.py: what counts as an outbound address, and when it is red.

Run: python3 tools/test_egress_watch.py
"""

from __future__ import annotations

import sys
import unittest
from unittest import mock
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import egress_watch as ew  # after sys.path.insert above

TABLE = """\
ipv4     2 tcp      6 100 ESTABLISHED src=10.88.0.2 dst=203.0.113.9 sport=40000 dport=443 src=203.0.113.9 dst=198.51.100.31 sport=443 dport=40000 [ASSURED] mark=0 use=1
ipv4     2 tcp      6 100 ESTABLISHED src=198.51.100.31 dst=203.0.113.1 sport=50000 dport=443 src=203.0.113.1 dst=198.51.100.31 sport=443 dport=50000 [ASSURED] mark=0 use=1
ipv4     2 tcp      6 100 ESTABLISHED src=203.0.113.8 dst=198.51.100.31 sport=51000 dport=443 src=198.51.100.31 dst=203.0.113.8 sport=443 dport=51000 [ASSURED] mark=0 use=1
ipv4     2 udp      17 20 src=10.88.0.2 dst=10.88.0.1 sport=5000 dport=53 src=10.88.0.1 dst=10.88.0.2 sport=53 dport=5000 mark=0 use=1
"""
LOCAL = ["10.88.", "198.51.100.31"]
PUBLIC = lambda ip: not ip.startswith("10.")  # the documentation ranges are not "global" to ipaddress


class Outbound(unittest.TestCase):
    def test_only_connections_we_opened_and_only_public_destinations(self):
        found = ew.outbound_addresses(TABLE, LOCAL, PUBLIC)
        self.assertEqual(found, {"203.0.113.9", "203.0.113.1"})  # not the visitor 203.0.113.8, not the private 10.88.0.1

    def test_the_reply_direction_is_not_read_as_a_destination(self):
        found = ew.outbound_addresses(TABLE, LOCAL, PUBLIC)
        self.assertNotIn("198.51.100.31", found)


class Verdict(unittest.TestCase):
    def test_a_denied_country_turns_red_and_an_ignored_address_does_not(self):
        state: dict[str, dict] = {}
        countries = {"203.0.113.9": "RU", "203.0.113.1": "DE"}
        ew.update_state(state, set(countries), countries.get, 1000.0)
        deny = set(ew.DEFAULT_DENY.split())
        self.assertEqual(ew.denied(state, deny, set()), [("203.0.113.9", "RU")])
        self.assertEqual(ew.denied(state, deny, {"203.0.113.9"}), [])

    def test_an_address_seen_once_stays_red_after_it_is_gone(self):
        state: dict[str, dict] = {}
        ew.update_state(state, {"203.0.113.9"}, lambda ip: "CN", 1000.0)
        ew.update_state(state, set(), lambda ip: "CN", 2000.0)  # no longer in the table
        self.assertEqual(ew.denied(state, {"CN"}, set()), [("203.0.113.9", "CN")])

    def test_a_failed_lookup_is_asked_again_next_time(self):
        state: dict[str, dict] = {}
        ew.update_state(state, {"203.0.113.9"}, lambda ip: None, 1000.0)
        self.assertIsNone(state["203.0.113.9"]["country"])
        ew.update_state(state, {"203.0.113.9"}, lambda ip: "RU", 2000.0)
        self.assertEqual(state["203.0.113.9"]["country"], "RU")

    def test_config_lines(self):
        conf = ew.parse_conf('# c\nPUSH_URL=https://x/y\nDENY="RU CN"\n')
        self.assertEqual(conf, {"PUSH_URL": "https://x/y", "DENY": "RU CN"})


class Push(unittest.TestCase):
    def test_the_query_kuma_shows_on_the_url_is_not_repeated(self):
        seen: list[str] = []

        def fake_open(url, timeout):
            seen.append(url)
            return mock.MagicMock(__enter__=lambda s: s, __exit__=lambda *a: None, read=lambda n: b"")

        with mock.patch.object(ew.urllib.request, "urlopen", fake_open):
            ew.push("https://monitor.example/api/push/abc?status=up&msg=OK&ping=", False, "bad")
        self.assertEqual(seen[0].count("status="), 1)
        self.assertIn("status=down", seen[0])


if __name__ == "__main__":
    unittest.main()
