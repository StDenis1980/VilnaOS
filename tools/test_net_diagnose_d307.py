#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""D307 tests: captive portal and protected DNS conflict checks of tools/net_diagnose.py.

Offline, stdlib-only (unittest; pytest-compatible), no root, no network.
All names, addresses and pages are invented; addresses use RFC 5737
documentation ranges for public hosts and private ranges for portal answers.

The tests that need the proposed change of tools/net_diagnose.py carry
pytest.mark.xfail(strict=True) until that change is applied.
"""

from __future__ import annotations

import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import net_diagnose as nd  # noqa: E402

try:
    import net_diagnose_portal as pdp  # noqa: E402
except ImportError:  # pragma: no cover
    pdp = None  # type: ignore[assignment]

D307 = pytest.mark.xfail(  # D307-XFAIL
    not hasattr(nd, "_portal_checks_enabled"),
    reason="D307: needs the proposed change of tools/net_diagnose.py",
    strict=True,
)

LIMITED_NMCLI = """\
STATE      CONNECTIVITY  WIFI-HW  WIFI
connected  limited       enabled  enabled

DEVICE  TYPE  STATE      CONNECTION
wlp2s0  wifi  connected  Hotel-Example
"""

FULL_NMCLI = """\
STATE      CONNECTIVITY  WIFI-HW  WIFI
connected  full          enabled  enabled

DEVICE  TYPE  STATE      CONNECTION
wlp2s0  wifi  connected  HomeNet-Example
"""

PORTAL_NMCLI = """\
STATE      CONNECTIVITY  WIFI-HW  WIFI
connected  portal        enabled  enabled

DEVICE  TYPE  STATE      CONNECTION
wlp2s0  wifi  connected  Cafe-Example
"""

UNPLUGGED_NMCLI = """\
STATE         CONNECTIVITY  WIFI-HW  WIFI
disconnected  none          enabled  enabled

DEVICE  TYPE      STATE        CONNECTION
enp3s0  ethernet  unavailable  --
wlp2s0  wifi      disconnected --
"""

ROUTE = """\
default via 192.0.2.1 dev wlp2s0 proto dhcp src 192.0.2.42 metric 600
192.0.2.0/24 dev wlp2s0 proto kernel scope link src 192.0.2.42 metric 600
"""

NO_ROUTE = """\
192.0.2.0/24 dev enp3s0 proto kernel scope link src 192.0.2.42 metric 100
"""

DOT_RESOLVED = """\
Global
       Protocols: -LLMNR -mDNS +DNSOverTLS DNSSEC=no/unsupported
resolv.conf mode: stub
       DNS Servers: 198.51.100.9#dns.quad9.example

Link 2 (wlp2s0)
    Current Scopes: DNS
         Protocols: +DefaultRoute -LLMNR -mDNS +DNSOverTLS DNSSEC=no/unsupported
       DNS Servers: 192.0.2.1
"""

PLAIN_RESOLVED = """\
Global
       Protocols: -LLMNR -mDNS -DNSOverTLS DNSSEC=no/unsupported
resolv.conf mode: stub

Link 2 (wlp2s0)
    Current Scopes: DNS
         Protocols: +DefaultRoute -LLMNR -mDNS -DNSOverTLS DNSSEC=no/unsupported
Current DNS Server: 198.51.100.53
       DNS Servers: 198.51.100.53
"""

JOURNAL_DNS_DOWN = (
    "Dec 28 09:00:02 host systemd-resolved[500]: Temporary failure in name resolution\n"
)


def _run(argv: list[str], *, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    drop = {nd.ENV_FLAG, "VILNA_NET_DIAGNOSE_PORTAL"}
    base_env = {k: v for k, v in os.environ.items() if k not in drop}
    if env:
        base_env.update(env)
    with (
        mock.patch.dict(os.environ, base_env, clear=True),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = nd.main(argv)
    return code, out.getvalue(), err.getvalue()


class _Case(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def diagnose(
        self,
        *,
        portal: str | bytes | None = None,
        nmcli: str | None = LIMITED_NMCLI,
        route: str | None = ROUTE,
        resolvectl: str | None = DOT_RESOLVED,
        journal: str | None = None,
        lang: str = "en",
        checks: bool = True,
        extra: list[str] | None = None,
        env: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, object], str]:
        d = self.root / f"case{len(list(self.root.iterdir()))}"
        d.mkdir()
        for name, text in (
            ("nmcli.txt", nmcli),
            ("ip_route.txt", route),
            ("resolvectl.txt", resolvectl),
            ("journal.txt", journal),
        ):
            if text is not None:
                (d / name).write_text(text, encoding="utf-8")
        if portal is not None:
            if isinstance(portal, bytes):
                (d / "portal_dns.txt").write_bytes(portal)
            else:
                (d / "portal_dns.txt").write_text(portal, encoding="utf-8")
        argv = ["--enable", "--dir", str(d), "--lang", lang, "--json"]
        if checks:
            argv.append("--portal-dns-checks")
        if extra:
            argv.extend(extra)
        code, out, err = _run(argv, env=env)
        payload = json.loads(out) if out.strip().startswith("{") else {}
        return code, payload, err

    def primary(self, payload: dict[str, object]) -> str:
        return str(payload["primary_cause"]["cause_code"])  # type: ignore[index]

    def codes(self, payload: dict[str, object]) -> set[str]:
        found = {self.primary(payload)}
        for item in payload.get("secondary_causes", []):  # type: ignore[union-attr]
            found.add(str(item["cause_code"]))
        return found

    def evidence(self, payload: dict[str, object]) -> str:
        return " ".join(payload["primary_cause"]["evidence"])  # type: ignore[index]


class TestBaselineUnchanged(_Case):
    """Without the D307 switch the tool behaves exactly as before."""

    def test_limited_without_switch_stays_connectivity_limited(self) -> None:
        code, payload, err = self.diagnose(
            portal="http_status: 302\nhttp_location: http://login.hotel.example/\n",
            checks=False,
        )
        self.assertEqual(err, "")
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CONNECTIVITY_LIMITED")
        self.assertNotIn("portal_dns_checks", payload)

    def test_existing_portal_detection_still_works(self) -> None:
        code, payload, _ = self.diagnose(nmcli=PORTAL_NMCLI, checks=False, lang="uk")
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")

    def test_tool_disabled_returns_2(self) -> None:
        code, out, err = _run(["--dir", str(self.root)])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("disabled", err)


class TestModuleParsing(unittest.TestCase):
    def test_module_is_offline(self) -> None:
        source = (TOOLS_DIR / "net_diagnose_portal.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {"socket", "urllib.request", "http.client", "subprocess", "ssl", "ctypes"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name, forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module, forbidden)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
            ):
                self.assertNotIn(
                    f"{node.func.value.id}.{node.func.attr}",
                    {"os.system", "os.popen", "os.remove", "os.unlink", "os.rename"},
                )

    def test_block_and_raw_http_response(self) -> None:
        snap = pdp.parse_snapshot(
            "# comment\nhttp_body: |\n  HTTP/1.1 307 Temporary Redirect\n"
            "  Location: http://login.cafe.example/start?x=1\n  Content-Length: 0\n\n"
        )
        self.assertEqual(snap.get("http_status"), "307")
        self.assertEqual(snap.get("http_location"), "http://login.cafe.example/start?x=1")

    def test_malformed_lines_become_warnings(self) -> None:
        snap = pdp.parse_snapshot(
            "this is not a pair\nunknown_key: 1\nhttp_status: 302\nhttp_status: 511\n"
            "  stray indented\n"
        )
        self.assertEqual(snap.get("http_status"), "302")
        self.assertGreaterEqual(len(snap.warnings), 4)

    def test_texts_exist_in_three_languages(self) -> None:
        for code, langs in pdp.FINDING_TEXTS.items():
            for lang in ("uk", "en", "es"):
                self.assertIn(lang, langs, msg=code)
                self.assertTrue(langs[lang]["summary"], msg=code)
                self.assertTrue(langs[lang]["steps"], msg=code)


@D307
class TestCaptivePortal(_Case):
    def test_http_302_redirect_to_login(self) -> None:
        code, payload, err = self.diagnose(
            portal="http_status: 302\nhttp_location: http://login.hotel.example/welcome\n",
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertEqual(err, "")
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        ev = self.evidence(payload)
        self.assertIn("HTTP 302", ev)
        self.assertIn("http://login.hotel.example/", ev)
        self.assertNotIn("welcome", ev)

    def test_http_307_and_308_redirects(self) -> None:
        for status in ("307", "308"):
            if True:
                code, payload, _ = self.diagnose(
                    portal=(
                        f"http_status: {status}\nhttp_location: https://portal.airport.example/\n"
                    ),
                    resolvectl=PLAIN_RESOLVED,
                )
                self.assertEqual(code, 1)
                self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")

    def test_http_200_login_form_instead_of_204(self) -> None:
        portal = (
            "http_status: 200\nexpected_status: 204\nhttp_body: |\n"
            "  <html><body><h1>Welcome</h1><form action='/login' method='post'>\n"
            "  <input type='password' name='room'></form></body></html>\n"
        )
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        self.assertIn("sign-in form", self.evidence(payload))

    def test_http_200_meta_refresh(self) -> None:
        portal = (
            "expected_status: 204\nhttp_body: |\n  HTTP/1.1 200 OK\n"
            "  Content-Type: text/html\n\n"
            "  <html><head><meta http-equiv='refresh' content='0;url=http://login.example/'>"
            "</head></html>\n"
        )
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        self.assertIn("meta refresh", self.evidence(payload))

    def test_http_511(self) -> None:
        code, payload, _ = self.diagnose(portal="http_status: 511\n", resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        self.assertIn("511", self.evidence(payload))

    def test_dhcp_and_ra_rfc8910_uri(self) -> None:
        for key in ("dhcp_captive_portal_uri", "ra_captive_portal_uri"):
            if True:
                code, payload, _ = self.diagnose(
                    portal=f"{key}: https://login.hotel.example/api\n",
                    resolvectl=PLAIN_RESOLVED,
                )
                self.assertEqual(code, 1)
                self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
                self.assertIn("RFC 8910", self.evidence(payload))

    def test_rfc8910_uri_ignored_when_connectivity_full(self) -> None:
        code, payload, _ = self.diagnose(
            portal="dhcp_captive_portal_uri: https://login.hotel.example/\n",
            nmcli=FULL_NMCLI,
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.primary(payload), "HEALTHY")

    def test_dns_hijack_to_private_address(self) -> None:
        portal = (
            "connectivity_host: conncheck.example\nresolved_addresses: 192.168.50.1\n"
            "expected_addresses: 198.51.100.20\n"
        )
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        self.assertIn("192.168.50.1", self.evidence(payload))

    def test_dns_hijack_ipv6_ula(self) -> None:
        portal = "resolved_addresses: fd12:3456::1\nexpected_addresses: 2001:db8::20\n"
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")

    def test_https_certificate_mismatch(self) -> None:
        portal = "tls_result: hostname_mismatch\ntls_certificate_name: login.hotel.example\n"
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        self.assertIn("certificate", self.evidence(payload))

    def test_nmcli_portal_with_checks(self) -> None:
        code, payload, _ = self.diagnose(nmcli=PORTAL_NMCLI, portal="dot_853: ok\n")
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")

    def test_expected_204_is_not_a_portal(self) -> None:
        code, payload, _ = self.diagnose(
            portal="http_status: 204\nexpected_status: 204\n",
            nmcli=FULL_NMCLI,
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.primary(payload), "HEALTHY")
        self.assertEqual(payload["portal_dns_checks"]["findings"], [])  # type: ignore[index]


@D307
class TestNotConfusedWithOtherCauses(_Case):
    def test_cable_unplugged_is_not_a_portal(self) -> None:
        code, payload, _ = self.diagnose(
            nmcli=UNPLUGGED_NMCLI,
            route=NO_ROUTE,
            portal="http_status: 302\nhttp_location: http://login.hotel.example/\n",
        )
        self.assertEqual(code, 1)
        self.assertNotIn("CAPTIVE_PORTAL", self.codes(payload))
        self.assertNotIn("CAPTIVE_PORTAL_PROTECTED_DNS", self.codes(payload))

    def test_dns_down_is_not_a_portal(self) -> None:
        code, payload, _ = self.diagnose(
            journal=JOURNAL_DNS_DOWN,
            portal="dot_853: ok\nudp_53: timeout\n",
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "DNS_RESOLUTION_FAILED")
        self.assertNotIn("CAPTIVE_PORTAL", self.codes(payload))

    def test_limited_without_portal_evidence_stays_limited(self) -> None:
        code, payload, _ = self.diagnose(portal="udp_53: ok\n", resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CONNECTIVITY_LIMITED")


@D307
class TestProtectedDns(_Case):
    def test_portal_with_strict_dot_blocked(self) -> None:
        portal = (
            "http_status: 302\nhttp_location: http://login.hotel.example/\n"
            "dot_853: timeout\nudp_53: ok\n"
        )
        code, payload, _ = self.diagnose(portal=portal)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL_PROTECTED_DNS")
        self.assertIn("TCP/853", self.evidence(payload))

    def test_dot_blocked_without_portal_is_dns_conflict(self) -> None:
        code, payload, _ = self.diagnose(
            portal="dot_853: refused\nudp_53: ok\n",
            nmcli=FULL_NMCLI,
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "PROTECTED_DNS_DOT_BLOCKED")

    def test_dot_from_resolvectl_when_snapshot_omits_mode(self) -> None:
        _, payload, _ = self.diagnose(
            portal="dot_853: timeout\nudp_53: ok\n", nmcli=FULL_NMCLI, resolvectl=DOT_RESOLVED
        )
        self.assertEqual(self.primary(payload), "PROTECTED_DNS_DOT_BLOCKED")

    def test_opportunistic_dot_is_not_a_conflict(self) -> None:
        code, payload, _ = self.diagnose(
            portal="dns_over_tls: opportunistic\ndot_853: timeout\nudp_53: ok\n",
            nmcli=FULL_NMCLI,
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertEqual(code, 0)
        self.assertNotIn("PROTECTED_DNS_DOT_BLOCKED", self.codes(payload))

    def test_resolv_conf_bypasses_stub(self) -> None:
        portal = "resolv_conf: |\n  # generated\n  nameserver 192.168.1.1\n"
        code, payload, _ = self.diagnose(portal=portal, nmcli=FULL_NMCLI)
        self.assertIn("PROTECTED_DNS_RESOLV_CONFLICT", self.codes(payload))
        self.assertEqual(payload["overall_status"], "warning")
        self.assertEqual(code, 0)
        code_strict, _, _ = self.diagnose(portal=portal, nmcli=FULL_NMCLI, extra=["--strict"])
        self.assertEqual(code_strict, 1)

    def test_resolv_conf_stub_is_fine(self) -> None:
        portal = "resolv_conf: |\n  nameserver 127.0.0.53\n  options edns0\n"
        code, payload, _ = self.diagnose(portal=portal, nmcli=FULL_NMCLI)
        self.assertEqual(code, 0)
        self.assertNotIn("PROTECTED_DNS_RESOLV_CONFLICT", self.codes(payload))

    def test_browser_doh_blocked_local_dns_ok(self) -> None:
        for client in ("firefox", "chromium"):
            if True:
                portal = f"doh: blocked\ndoh_client: {client}\nlocal_dns: ok\n"
                code, payload, _ = self.diagnose(
                    portal=portal, nmcli=FULL_NMCLI, resolvectl=PLAIN_RESOLVED
                )
                self.assertIn("PROTECTED_DNS_DOH_BLOCKED", self.codes(payload))
                self.assertEqual(payload["overall_status"], "warning")
                self.assertEqual(code, 0)

    def test_local_dns_down_doh_ok(self) -> None:
        portal = "doh: ok\ndoh_client: firefox\nlocal_dns: timeout\n"
        code, payload, _ = self.diagnose(portal=portal, nmcli=FULL_NMCLI, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertIn("PROTECTED_DNS_LOCAL_DOWN_DOH_OK", self.codes(payload))

    def test_dnssec_servfail_without_ad(self) -> None:
        portal = "dnssec: yes\ndns_rcode: SERVFAIL\ndns_ad: 0\n"
        code, payload, _ = self.diagnose(portal=portal, nmcli=FULL_NMCLI, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "PROTECTED_DNS_DNSSEC_FAILURE")

    def test_dnssec_servfail_with_ad_is_not_validation_failure(self) -> None:
        _, payload, _ = self.diagnose(
            portal="dnssec: yes\ndns_rcode: SERVFAIL\ndns_ad: 1\n",
            nmcli=FULL_NMCLI,
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertNotIn("PROTECTED_DNS_DNSSEC_FAILURE", self.codes(payload))

    def test_vpn_and_dot_conflict(self) -> None:
        portal = "vpn: active\ndot_853: timeout\nudp_53: ok\n"
        code, payload, _ = self.diagnose(portal=portal, nmcli=FULL_NMCLI)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "PROTECTED_DNS_VPN_DOT_CONFLICT")

    def test_vpn_default_route_counts_as_vpn(self) -> None:
        route = (
            "default dev wg0 proto static metric 50\n"
            "default via 192.0.2.1 dev wlp2s0 proto dhcp src 192.0.2.42 metric 600\n"
        )
        code, payload, _ = self.diagnose(portal="dot_853: timeout\n", nmcli=FULL_NMCLI, route=route)
        self.assertEqual(code, 1)
        self.assertIn("PROTECTED_DNS_VPN_DOT_CONFLICT", self.codes(payload))


@D307
class TestOutputAndFlags(_Case):
    PORTAL = "http_status: 302\nhttp_location: http://login.hotel.example/\n"

    def test_languages_have_local_explanations(self) -> None:
        markers = {"uk": "портал", "en": "captive portal", "es": "portal cautivo"}
        for lang, marker in markers.items():
            if lang:
                _, payload, _ = self.diagnose(
                    portal=self.PORTAL, resolvectl=PLAIN_RESOLVED, lang=lang
                )
                summary = str(payload["primary_cause"]["summary"]).lower()  # type: ignore[index]
                self.assertIn(marker, summary)
                self.assertTrue(payload["primary_cause"]["next_steps"])  # type: ignore[index]
                self.assertEqual(payload["lang"], lang)

    def test_markdown_shows_new_primary_and_section(self) -> None:
        d = self.root / "md"
        d.mkdir()
        (d / "nmcli.txt").write_text(LIMITED_NMCLI, encoding="utf-8")
        (d / "ip_route.txt").write_text(ROUTE, encoding="utf-8")
        (d / "resolvectl.txt").write_text(PLAIN_RESOLVED, encoding="utf-8")
        (d / "portal_dns.txt").write_text(self.PORTAL, encoding="utf-8")
        code, out, err = _run(["--enable", "--portal-dns-checks", "--dir", str(d), "--lang", "uk"])
        self.assertEqual(err, "")
        self.assertEqual(code, 1)
        primary_block = out.split("## Головна причина", 1)[1].split("##", 1)[0]
        self.assertIn("CAPTIVE_PORTAL", primary_block)
        self.assertIn("## Портал входу і захищений DNS", out)
        self.assertIn("## Дерево причин", out)

    def test_env_flag_enables_checks(self) -> None:
        code, payload, _ = self.diagnose(
            portal=self.PORTAL,
            resolvectl=PLAIN_RESOLVED,
            checks=False,
            env={"VILNA_NET_DIAGNOSE_PORTAL": "1"},
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")

    def test_explicit_portal_dns_path(self) -> None:
        snap = self.root / "elsewhere.txt"
        snap.write_text(self.PORTAL, encoding="utf-8")
        code, payload, _ = self.diagnose(
            resolvectl=PLAIN_RESOLVED, extra=["--portal-dns", str(snap)]
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")

    def test_json_schema_keeps_existing_keys(self) -> None:
        _, payload, _ = self.diagnose(portal=self.PORTAL, resolvectl=PLAIN_RESOLVED)
        for key in (
            "schema_version",
            "lang",
            "sources",
            "overall_status",
            "primary_cause",
            "secondary_causes",
            "cause_tree",
            "parse_warnings",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["schema_version"], 1)
        self.assertTrue(payload["portal_dns_checks"]["enabled"])  # type: ignore[index]

    def test_checks_without_snapshot_change_nothing(self) -> None:
        code, payload, _ = self.diagnose(nmcli=FULL_NMCLI, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 0)
        self.assertEqual(self.primary(payload), "HEALTHY")


@D307
class TestHostileSnapshots(_Case):
    def test_oversized_snapshot_returns_2(self) -> None:
        code, _, err = self.diagnose(portal=b"http_status: 302\n" + b"# pad\n" * 200000)
        self.assertEqual(code, 2)
        self.assertIn("maximum size", err)

    def test_nul_byte_returns_2(self) -> None:
        code, _, err = self.diagnose(portal=b"http_status: 302\n\x00\n")
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)

    def test_symlink_snapshot_returns_2(self) -> None:
        target = self.root / "real.txt"
        target.write_text("http_status: 302\n", encoding="utf-8")
        d = self.root / "sym"
        d.mkdir()
        (d / "nmcli.txt").write_text(LIMITED_NMCLI, encoding="utf-8")
        (d / "portal_dns.txt").symlink_to(target)
        code, _, err = _run(["--enable", "--portal-dns-checks", "--dir", str(d)])
        self.assertEqual(code, 2)
        self.assertIn("symlink", err)

    def test_fifo_snapshot_returns_2_without_blocking(self) -> None:
        d = self.root / "fifo"
        d.mkdir()
        (d / "nmcli.txt").write_text(LIMITED_NMCLI, encoding="utf-8")
        os.mkfifo(d / "portal_dns.txt")
        code, _, err = _run(["--enable", "--portal-dns-checks", "--dir", str(d)])
        self.assertEqual(code, 2)
        self.assertIn("regular file", err)

    def test_bidi_and_control_characters_are_removed(self) -> None:
        portal = "http_status: 302\nhttp_location: http://evil\u202e.example/\u001b[31m\n"
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertEqual(code, 1)
        self.assertEqual(self.primary(payload), "CAPTIVE_PORTAL")
        text = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn("\u202e", text)
        self.assertNotIn("\u001b", text)

    def test_malformed_snapshot_does_not_crash(self) -> None:
        portal = "http_status: nine\nresolved_addresses: not-an-ip\n???\n" + "k: v\n" * 200
        code, payload, _ = self.diagnose(portal=portal, resolvectl=PLAIN_RESOLVED)
        self.assertIn(code, (0, 1))
        self.assertTrue(payload["parse_warnings"])

    def test_invalid_utf8_warns(self) -> None:
        code, payload, _ = self.diagnose(
            portal=b"http_status: 302\nhttp_location: http://\xff.example/\n",
            resolvectl=PLAIN_RESOLVED,
        )
        self.assertEqual(code, 1)
        self.assertTrue(payload["parse_warnings"])

    def test_snapshot_is_not_modified(self) -> None:
        d = self.root / "ro"
        d.mkdir()
        (d / "nmcli.txt").write_text(LIMITED_NMCLI, encoding="utf-8")
        snap = d / "portal_dns.txt"
        snap.write_text("http_status: 302\n", encoding="utf-8")
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in d.iterdir()}
        code, out, _ = _run(["--enable", "--portal-dns-checks", "--dir", str(d), "--json"])
        self.assertEqual(code, 1)
        self.assertIn("portal_dns_checks", json.loads(out))
        after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in d.iterdir()}
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
