#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for obs/packages/vilna-branding/vilna-link-dns-fallback.

The script copies the system's resolvers onto Wi-Fi and cable links so that
NetworkManager's connectivity check (asked on the link) gets an answer when
the network's own DNS is dead. Here ``resolvectl`` and ``nmcli`` are small
stand-ins that keep a state file; the script runs under ``sh``.

Run: python3 tools/test_link_dns_fallback.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "obs" / "packages" / "vilna-branding" / "vilna-link-dns-fallback"

FAKE_RESOLVECTL = """\
#!/bin/sh
# resolvectl dns [LINK] | resolvectl dns LINK SERVER...
state="$FAKE_DIR/dns"
if [ "$1" = dnsovertls ]; then
    cat "$FAKE_DIR/tls" 2>/dev/null
    exit 0
fi
if [ "$1" != dns ]; then exit 1; fi
shift
if [ "$#" -eq 0 ]; then
    cat "$state"
elif [ "$#" -eq 1 ]; then
    grep "($1):" "$state"
else
    link=$1; shift
    echo "$link $*" >> "$FAKE_DIR/calls"
    sed -i "s/^\\(Link [0-9]* ($link):\\).*/\\1 $*/" "$state"
fi
"""

FAKE_NMCLI = """\
#!/bin/sh
# nmcli -g GENERAL.TYPE device show LINK | nmcli -t -f DEVICE,STATE device
#   | nmcli networking connectivity check
case $1 in
    -g) grep "^$5=" "$FAKE_DIR/types" | cut -d= -f2 ;;
    -t) cat "$FAKE_DIR/devices" ;;
    networking) echo check >> "$FAKE_DIR/checks" ;;
esac
"""

GLOBAL = "203.0.113.1#dns.example 203.0.113.2#dns.example"


def run(link_dns: str, action: str, iface: str = "wlan0", state: str = "",
        global_dns: str = GLOBAL, types: str = "wlan0=wifi\nwg0=wireguard\n",
        tls: str = "yes"):
    """Run the script once; return (dns state after, calls, checks)."""
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        for name, body in (("resolvectl", FAKE_RESOLVECTL), ("nmcli", FAKE_NMCLI)):
            p = d / name
            p.write_text(body)
            p.chmod(0o755)
        (d / "dns").write_text(
            f"Global: {global_dns}\n"
            f"Link 2 (wlan0): {link_dns}\n"
            "Link 3 (wg0): 10.2.0.1\n"
        )
        (d / "types").write_text(types)
        (d / "tls").write_text(f"Link 2 (wlan0): {tls}\n")
        (d / "devices").write_text("wlan0:connected\nwg0:connected\nlo:unmanaged\n")
        env = {"PATH": f"{d}:/usr/bin:/bin", "FAKE_DIR": str(d), "CONNECTIVITY_STATE": state}
        subprocess.run(
            ["sh", str(SCRIPT), iface, action], env=env, check=True, timeout=20
        )
        # the check is started in the background: give it a moment
        import time

        time.sleep(0.2)
        read = lambda n: (d / n).read_text() if (d / n).exists() else ""  # noqa: E731
        return read("dns"), read("calls"), read("checks")


class LinkDnsFallback(unittest.TestCase):
    def test_dead_network_dns_gets_the_global_servers_after_it(self):
        dns, _, _ = run("198.51.100.1 198.51.100.2", "up")
        line = [x for x in dns.splitlines() if "(wlan0)" in x][0]
        servers = line.split(":", 1)[1].split()
        self.assertEqual(servers[:2], ["198.51.100.1", "198.51.100.2"])
        self.assertEqual(servers[2:], GLOBAL.split())

    def test_nothing_changes_when_the_link_already_has_them(self):
        have = f"192.168.0.1 {GLOBAL}"
        _, calls, _ = run(have, "dhcp4-change")
        self.assertEqual(calls, "")

    def test_only_missing_servers_are_added_without_repeats(self):
        dns, _, _ = run("192.168.0.1 203.0.113.1#dns.example", "up")
        line = [x for x in dns.splitlines() if "(wlan0)" in x][0]
        servers = line.split(":", 1)[1].split()
        self.assertEqual(servers.count("203.0.113.1#dns.example"), 1)
        self.assertIn("203.0.113.2#dns.example", servers)

    def test_an_open_login_window_is_left_alone(self):
        _, calls, checks = run(
            "192.168.0.1", "connectivity-change", state="PORTAL", tls="no"
        )
        self.assertEqual((calls, checks), ("", ""))

    def test_a_tunnel_is_left_alone(self):
        _, calls, _ = run("10.2.0.1", "up", iface="wg0")
        self.assertEqual(calls, "")

    def test_no_global_servers_means_no_change(self):
        _, calls, _ = run("192.168.0.1", "up", global_dns="")
        self.assertEqual(calls, "")

    def test_other_actions_do_nothing(self):
        for action in ("down", "pre-up", "hostname", "dhcp4-lease"):
            _, calls, _ = run("192.168.0.1", action)
            self.assertEqual(calls, "")

    def test_limited_state_fixes_links_and_asks_for_a_new_check(self):
        dns, calls, checks = run(
            "198.51.100.1", "connectivity-change", iface="", state="LIMITED"
        )
        self.assertIn("wlan0 198.51.100.1 203.0.113.1", calls)
        self.assertNotIn("wg0", calls)
        self.assertIn("check", checks)

    def test_full_state_does_nothing(self):
        _, calls, checks = run(
            "198.51.100.1", "connectivity-change", iface="", state="FULL"
        )
        self.assertEqual((calls, checks), ("", ""))

    def test_limited_with_servers_in_place_asks_for_no_check(self):
        _, calls, checks = run(
            f"192.168.0.1 {GLOBAL}", "connectivity-change", iface="", state="LIMITED"
        )
        self.assertEqual((calls, checks), ("", ""))


if __name__ == "__main__":
    unittest.main()
