#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit, localization, and hostile-input tests for tools/net_diagnose.py (D236).

Offline, stdlib-only (unittest; pytest-compatible), no root, no network.
All IP addresses use RFC 5737 / RFC 3849 documentation ranges and synthetic names.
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

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import net_diagnose as nd  # noqa: E402

HEALTHY_NMCLI = """\
STATE      CONNECTIVITY  WIFI-HW  WIFI     WWAN-HW  WWAN
connected  full          enabled  enabled  missing  enabled

DEVICE  TYPE      STATE      CONNECTION
wlp2s0  wifi      connected  HomeNet-Example
enp3s0  ethernet  unavailable  --
lo      loopback  connected (externally)  lo
"""

HEALTHY_IP_ROUTE = """\
default via 192.0.2.1 dev wlp2s0 proto dhcp src 192.0.2.42 metric 600
192.0.2.0/24 dev wlp2s0 proto kernel scope link src 192.0.2.42 metric 600
default via 2001:db8::1 dev wlp2s0 proto ra metric 600
"""

HEALTHY_RESOLVECTL = """\
Global
       Protocols: -LLMNR -mDNS -DNSOverTLS DNSSEC=no/unsupported
resolv.conf mode: stub

Link 2 (wlp2s0)
    Current Scopes: DNS
         Protocols: +DefaultRoute -LLMNR -mDNS -DNSOverTLS DNSSEC=no/unsupported
Current DNS Server: 198.51.100.53
       DNS Servers: 198.51.100.53 203.0.113.53
        DNS Domain: lan.example
"""

HEALTHY_JOURNAL = """\
Dec 23 09:00:01 host NetworkManager[700]: <info> device (wlp2s0): ip-check -> secondaries
Dec 23 09:00:02 host NetworkManager[700]: <info> device (wlp2s0): Activation: successful.
"""


def _run_cli(
    argv: list[str],
    *,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    base_env = {k: v for k, v in os.environ.items() if k != nd.ENV_FLAG}
    if env:
        base_env.update(env)
    with (
        mock.patch.dict(os.environ, base_env, clear=True),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = nd.main(argv)
    return code, out.getvalue(), err.getvalue()


def _write_dir(
    root: Path,
    *,
    nmcli: str | None = None,
    ip_route: str | None = None,
    resolvectl: str | None = None,
    journal: str | None = None,
) -> Path:
    if nmcli is not None:
        (root / "nmcli.txt").write_text(nmcli, encoding="utf-8")
    if ip_route is not None:
        (root / "ip_route.txt").write_text(ip_route, encoding="utf-8")
    if resolvectl is not None:
        (root / "resolvectl.txt").write_text(resolvectl, encoding="utf-8")
    if journal is not None:
        (root / "journal.txt").write_text(journal, encoding="utf-8")
    return root


class TestOfflineAndCatalogInvariants(unittest.TestCase):
    def test_ast_no_live_network_or_subprocess(self) -> None:
        source = (TOOLS_DIR / "net_diagnose.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_modules = {
            "socket",
            "urllib",
            "http",
            "subprocess",
            "ftplib",
            "smtplib",
            "ssl",
            "xmlrpc",
            "asyncio",
            "ctypes",
            "multiprocessing",
            "shutil",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    self.assertNotIn(top, forbidden_modules, msg=f"Forbidden import: {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.module:
                top = node.module.split(".")[0]
                self.assertNotIn(
                    top, forbidden_modules, msg=f"Forbidden from-import: {node.module}"
                )
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    pair = f"{node.func.value.id}.{node.func.attr}"
                    self.assertNotIn(pair, {"os.system", "os.popen", "os.execv", "os.spawnv"})
                elif isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {"eval", "exec", "__import__"})

    def test_localization_completeness_uk_en_es(self) -> None:
        for lang in nd.SUPPORTED_LANGS:
            self.assertIn(lang, nd._UI_STRINGS)
            for key, val in nd._UI_STRINGS["en"].items():
                self.assertTrue(
                    nd._UI_STRINGS[lang].get(key), msg=f"Missing UI key {key} in {lang}"
                )
                self.assertTrue(val)
        for node_id, titles in nd._NODE_TITLES.items():
            for lang in nd.SUPPORTED_LANGS:
                self.assertTrue(titles.get(lang), msg=f"Missing title for {node_id} in {lang}")
        for code, langs in nd._CAUSE_CATALOG.items():
            for lang in nd.SUPPORTED_LANGS:
                self.assertIn(lang, langs, msg=f"Missing cause {code} in {lang}")
                self.assertTrue(langs[lang]["summary"], msg=f"Empty summary for {code} in {lang}")
                if code not in {"OK_LAYER", "SKIPPED_DOWNSTREAM", "UNKNOWN_LAYER"}:
                    self.assertTrue(langs[lang]["steps"], msg=f"Empty steps for {code} in {lang}")


class TestCliFlagAndExitCodes(unittest.TestCase):
    def test_disabled_by_default_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _write_dir(Path(tmp), nmcli=HEALTHY_NMCLI)
            code, out, err = _run_cli(["--dir", tmp])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn(nd.ENV_FLAG, err)

    def test_help_works_when_disabled(self) -> None:
        code, out, err = _run_cli(["--help"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertIn("--enable", out)
        self.assertIn("--lang", out)

    def test_no_inputs_returns_2(self) -> None:
        code, out, err = _run_cli(["--enable"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("No input fixture files found", err)

    def test_empty_dir_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, err = _run_cli(["--enable", "--dir", tmp])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("No input fixture files found", err)

    def test_invalid_lang_returns_2(self) -> None:
        code, _out, err = _run_cli(["--enable", "--lang", "fr"])
        self.assertEqual(code, 2)
        self.assertIn("invalid choice", err)

    def test_healthy_via_env_flag_all_languages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            _write_dir(
                Path(tmp),
                nmcli=HEALTHY_NMCLI,
                ip_route=HEALTHY_IP_ROUTE,
                resolvectl=HEALTHY_RESOLVECTL,
                journal=HEALTHY_JOURNAL,
            )
            for lang, expected_title in (
                ("uk", "Діагностика мережі"),
                ("en", "Network Diagnostic Report"),
                ("es", "Diagnóstico de red"),
            ):
                code, out, err = _run_cli(
                    ["--dir", tmp, "--lang", lang],
                    env={nd.ENV_FLAG: "1"},
                )
                self.assertEqual(code, 0, msg=err)
                self.assertEqual(err, "")
                self.assertIn(expected_title, out)
                self.assertIn("HEALTHY", out)

            code_j, out_j, err_j = _run_cli(["--enable", "--dir", tmp, "--json", "--lang", "uk"])
            self.assertEqual(code_j, 0, msg=err_j)
            payload = json.loads(out_j)
            self.assertEqual(payload["schema_version"], 1)
            self.assertEqual(payload["lang"], "uk")
            self.assertEqual(payload["overall_status"], "ok")
            self.assertEqual(payload["primary_cause"]["cause_code"], "HEALTHY")
            self.assertTrue(all(payload["sources"].values()))

    def test_inconclusive_warning_and_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "nmcli.txt"
            f.write_text("# empty snapshot\n\n", encoding="utf-8")
            code, out, err = _run_cli(["--enable", "--nmcli", str(f), "--json"])
            self.assertEqual(code, 0, msg=err)
            payload = json.loads(out)
            self.assertEqual(payload["overall_status"], "warning")
            self.assertEqual(payload["primary_cause"]["cause_code"], "INCONCLUSIVE")

            code_strict, _out_s, _err_s = _run_cli(["--enable", "--nmcli", str(f), "--strict"])
            self.assertEqual(code_strict, 1)


class TestCauseTreeBranches(unittest.TestCase):
    def _diagnose_dir(
        self,
        *,
        nmcli: str | None = None,
        ip_route: str | None = None,
        resolvectl: str | None = None,
        journal: str | None = None,
        lang: str = "uk",
    ) -> tuple[int, dict[str, object]]:
        with tempfile.TemporaryDirectory() as tmp:
            _write_dir(
                Path(tmp),
                nmcli=nmcli,
                ip_route=ip_route,
                resolvectl=resolvectl,
                journal=journal,
            )
            code, out, err = _run_cli(["--enable", "--dir", tmp, "--lang", lang, "--json"])
            self.assertEqual(err, "")
            return code, json.loads(out)

    def test_nm_not_running(self) -> None:
        code, payload = self._diagnose_dir(
            nmcli="Error: NetworkManager is not running.\n",
            ip_route="",
            resolvectl=HEALTHY_RESOLVECTL,
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "NM_NOT_RUNNING")
        # Downstream physical_link must be skipped
        nm_node = payload["cause_tree"]["children"][0]
        self.assertEqual(nm_node["status"], "fail")
        self.assertEqual(nm_node["children"][0]["status"], "skipped")

    def test_nm_asleep(self) -> None:
        code, payload = self._diagnose_dir(
            nmcli="STATE   CONNECTIVITY  WIFI-HW  WIFI\nasleep  none          enabled  enabled\n",
            lang="es",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "NM_ASLEEP")
        self.assertIn("asleep", payload["primary_cause"]["summary"])

    def test_rfkill_blocked(self) -> None:
        code, payload = self._diagnose_dir(
            nmcli=(
                "STATE         CONNECTIVITY  WIFI-HW   WIFI\n"
                "disconnected  none          disabled  disabled\n"
            ),
            journal="Dec 23 09:01:00 host kernel: Operation not possible due to RF-kill\n",
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "RFKILL_BLOCKED")

    def test_wifi_radio_disabled(self) -> None:
        nmcli_text = (
            "WIFI-HW  WIFI      WWAN-HW  WWAN\n"
            "enabled  disabled  missing  enabled\n\n"
            "DEVICE  TYPE  STATE        CONNECTION\n"
            "wlp2s0  wifi  unavailable  --\n"
        )
        code, payload = self._diagnose_dir(nmcli=nmcli_text, lang="en")
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "WIFI_RADIO_DISABLED")

    def test_ethernet_no_carrier(self) -> None:
        nmcli_text = (
            "STATE         CONNECTIVITY  WIFI-HW  WIFI\n"
            "disconnected  none          missing  disabled\n\n"
            "DEVICE  TYPE      STATE        CONNECTION\n"
            "enp3s0  ethernet  unavailable  --\n"
        )
        journal_text = "Dec 23 09:02:00 host kernel: enp3s0: Link is Down (NO-CARRIER)\n"
        code, payload = self._diagnose_dir(nmcli=nmcli_text, journal=journal_text, lang="uk")
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "ETHERNET_NO_CARRIER")

    def test_no_active_interface(self) -> None:
        nmcli_text = (
            "STATE         CONNECTIVITY  WIFI-HW  WIFI\n"
            "disconnected  none          enabled  enabled\n\n"
            "DEVICE  TYPE      STATE         CONNECTION\n"
            "wlp2s0  wifi      disconnected  --\n"
            "enp3s0  ethernet  unavailable   --\n"
        )
        code, payload = self._diagnose_dir(nmcli=nmcli_text, lang="es")
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "NO_ACTIVE_INTERFACE")

    def test_wifi_auth_failed(self) -> None:
        nmcli_text = "wlp2s0:wifi:connecting (need authentication):HomeNet-Example\n"
        journal_text = (
            "Dec 23 09:03:00 host wpa_supplicant[800]: wlp2s0: WPA: 4-Way Handshake failed - "
            "pre-shared key may be incorrect\n"
        )
        code, payload = self._diagnose_dir(nmcli=nmcli_text, journal=journal_text, lang="uk")
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "WIFI_AUTH_FAILED")

    def test_dhcp_failed(self) -> None:
        nmcli_text = "wlp2s0:wifi:connecting (getting IP configuration):Office-Example\n"
        journal_text = (
            "Dec 23 09:04:00 host NetworkManager[700]: <warn> dhcp4 (wlp2s0): request timed out\n"
            "Dec 23 09:04:01 host NetworkManager[700]: <info> device (wlp2s0): state change: "
            "ip-config -> failed (reason 'ip-config-unavailable')\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=nmcli_text, ip_route="", journal=journal_text, lang="en"
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "DHCP_FAILED")

    def test_link_local_apipa_only(self) -> None:
        ip_route = "169.254.0.0/16 dev enp3s0 proto kernel scope link src 169.254.12.34\n"
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI, ip_route=ip_route, resolvectl=HEALTHY_RESOLVECTL, lang="uk"
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "LINK_LOCAL_ONLY")

    def test_killswitch_blackhole_route(self) -> None:
        ip_route = (
            "blackhole default\n192.0.2.0/24 dev wlp2s0 proto kernel scope link src 192.0.2.42\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI, ip_route=ip_route, resolvectl=HEALTHY_RESOLVECTL, lang="en"
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "KILLSWITCH_ROUTE")

    def test_no_default_route(self) -> None:
        ip_route = "192.0.2.0/24 dev wlp2s0 proto kernel scope link src 192.0.2.42\n"
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI, ip_route=ip_route, resolvectl=HEALTHY_RESOLVECTL, lang="es"
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "NO_DEFAULT_ROUTE")

    def test_gateway_unreachable(self) -> None:
        journal_text = (
            "Dec 23 09:05:00 host kernel: connect to 192.0.2.1 failed: Network is unreachable\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_text,
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "GATEWAY_UNREACHABLE")

    def test_vpn_tunnel_failed(self) -> None:
        nmcli_vpn = HEALTHY_NMCLI + "wg0     wireguard  connected  WorkVPN-Example\n"
        ip_route = "default dev wg0 scope link\n" + HEALTHY_IP_ROUTE
        journal_text = (
            "Dec 23 09:06:00 host kernel: wireguard: wg0: "
            "Handshake did not complete after 5 seconds\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=nmcli_vpn,
            ip_route=ip_route,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_text,
            lang="en",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "VPN_TUNNEL_FAILED")

    def test_firewall_blocking(self) -> None:
        journal_text = (
            "Dec 23 09:07:00 host kernel: FINAL_REJECT: IN= OUT=wlp2s0 "
            "SRC=192.0.2.42 DST=203.0.113.10 PROTO=TCP DPT=443\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_text,
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "FIREWALL_BLOCKING")

    def test_proxy_error(self) -> None:
        journal_text = "Dec 23 09:08:00 host app[1200]: HTTP 407 Proxy Authentication Required\n"
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_text,
            lang="es",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "PROXY_ERROR")

    def test_captive_portal(self) -> None:
        nmcli_portal = (
            "STATE      CONNECTIVITY  WIFI-HW  WIFI\n"
            "connected  portal        enabled  enabled\n\n"
            "DEVICE  TYPE  STATE      CONNECTION\n"
            "wlp2s0  wifi  connected  CafeWiFi-Example\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=nmcli_portal,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "CAPTIVE_PORTAL")

    def test_resolved_not_running(self) -> None:
        resolv_err = (
            "Failed to get global data: Unit dbus-org.freedesktop.resolve1.service not found.\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=resolv_err,
            lang="en",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "RESOLVED_NOT_RUNNING")

    def test_no_dns_servers(self) -> None:
        resolv_empty = (
            "Global\n"
            "       Protocols: -LLMNR -mDNS\n"
            "     DNS Servers: 127.0.0.53\n\n"
            "Link 2 (wlp2s0)\n"
            "    Current Scopes: none\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=resolv_empty,
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "NO_DNS_SERVERS")

    def test_dns_resolution_failed(self) -> None:
        journal_text = (
            "Dec 23 09:09:00 host systemd-resolved[500]: "
            "DNSSEC validation failed for question app.example IN A: no-signature\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_text,
            lang="es",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "DNS_RESOLUTION_FAILED")

    def test_tls_clock_skew(self) -> None:
        journal_text = (
            "Dec 23 09:10:00 host app[1201]: x509: certificate has expired or is not yet valid\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=HEALTHY_NMCLI,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_text,
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "TLS_CLOCK_SKEW")

    def test_connectivity_limited_upstream(self) -> None:
        nmcli_lim = (
            "STATE                   CONNECTIVITY  WIFI-HW  WIFI\n"
            "connected (local only)  limited       enabled  enabled\n\n"
            "DEVICE  TYPE  STATE      CONNECTION\n"
            "wlp2s0  wifi  connected  HomeNet-Example\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=nmcli_lim,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            lang="en",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "CONNECTIVITY_LIMITED")

    def test_multiple_upper_layer_causes_produce_secondary_causes(self) -> None:
        nmcli_portal = (
            "STATE      CONNECTIVITY  WIFI-HW  WIFI\n"
            "connected  portal        enabled  enabled\n\n"
            "DEVICE  TYPE  STATE      CONNECTION\n"
            "wlp2s0  wifi  connected  Airport-Example\n"
        )
        journal_multi = (
            "Dec 23 09:11:00 host systemd-resolved[500]: Temporary failure in name resolution\n"
            "Dec 23 09:11:01 host app[1202]: SSL_ERROR_EXPIRED_CERT due to clock skew\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=nmcli_portal,
            ip_route=HEALTHY_IP_ROUTE,
            resolvectl=HEALTHY_RESOLVECTL,
            journal=journal_multi,
            lang="uk",
        )
        self.assertEqual(code, 1)
        self.assertEqual(payload["primary_cause"]["cause_code"], "CAPTIVE_PORTAL")
        sec_codes = {item["cause_code"] for item in payload["secondary_causes"]}
        self.assertIn("DNS_RESOLUTION_FAILED", sec_codes)
        self.assertIn("TLS_CLOCK_SKEW", sec_codes)

    def test_resolvectl_multiline_dns_and_kv_nmcli(self) -> None:
        nmcli_kv = "STATE: connected\nCONNECTIVITY: full\nWIFI-HW: enabled\nWIFI: enabled\n"
        resolv_ml = (
            "Global\n  DNS Servers: 198.51.100.53\n               203.0.113.53#dns.example\n"
        )
        code, payload = self._diagnose_dir(
            nmcli=nmcli_kv, ip_route=HEALTHY_IP_ROUTE, resolvectl=resolv_ml, lang="en"
        )
        self.assertEqual(code, 0)
        self.assertEqual(payload["primary_cause"]["cause_code"], "HEALTHY")


class TestHostileAndCorruptInputs(unittest.TestCase):
    def test_symlink_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real.txt"
            real.write_text(HEALTHY_NMCLI, encoding="utf-8")
            link = Path(tmp) / "nmcli.txt"
            os.symlink(real, link)
            code, out, err = _run_cli(["--enable", "--nmcli", str(link)])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("symlink", err.lower())

    def test_symlink_dir_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            real_dir = Path(tmp) / "real_dir"
            real_dir.mkdir()
            _write_dir(real_dir, nmcli=HEALTHY_NMCLI)
            link_dir = Path(tmp) / "link_dir"
            os.symlink(real_dir, link_dir)
            code, out, err = _run_cli(["--enable", "--dir", str(link_dir)])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("symlink", err.lower())

    def test_fifo_rejected_without_blocking(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fifo = Path(tmp) / "nmcli.txt"
            os.mkfifo(fifo)
            code, out, err = _run_cli(["--enable", "--nmcli", str(fifo)])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("not a regular file", err.lower())

    def test_oversized_file_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "journal.txt"
            big.write_bytes(b"a" * (nd.MAX_FILE_BYTES + 1))
            code, out, err = _run_cli(["--enable", "--journal", str(big)])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("maximum size", err.lower())

    def test_total_budget_exceeded_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 4 files each under MAX_FILE_BYTES, but combined > MAX_TOTAL_BYTES with patched limit
            for name in ("nmcli.txt", "ip_route.txt", "resolvectl.txt", "journal.txt"):
                (root / name).write_text("x" * 100 + "\n", encoding="utf-8")
            with mock.patch.object(nd, "MAX_TOTAL_BYTES", 250):
                code, out, err = _run_cli(["--enable", "--dir", tmp])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("total input size", err.lower())

    def test_too_many_lines_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            many = Path(tmp) / "journal.txt"
            many.write_text("x\n" * (nd.MAX_LINES + 1), encoding="utf-8")
            code, out, err = _run_cli(["--enable", "--journal", str(many)])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("maximum line count", err.lower())

    def test_binary_nul_byte_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            binfile = Path(tmp) / "ip_route.txt"
            binfile.write_bytes(b"default via 192.0.2.1\x00evil\n")
            code, out, err = _run_cli(["--enable", "--ip-route", str(binfile)])
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("nul", err.lower())

    def test_invalid_utf8_and_long_line_produce_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "journal.txt"
            f.write_bytes(
                b"Dec 23 09:12:00 host app: \xff\xfe bad bytes\n"
                + (b"A" * (nd.MAX_LINE_CHARS + 50))
                + b"\n"
            )
            code, out, err = _run_cli(["--enable", "--journal", str(f), "--json"])
            self.assertEqual(code, 0, msg=err)
            payload = json.loads(out)
            joined = " ".join(payload["parse_warnings"]).lower()
            self.assertIn("invalid utf-8", joined)
            self.assertIn("truncated", joined)

    def test_bidi_and_markdown_injection_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hostile_journal = (
                "Dec 23 09:13:00 host systemd-resolved[500]: "
                "SERVFAIL for \u202e\u034f[click](https://evil.example) | `injected` <script>\x07\n"
            )
            _write_dir(
                Path(tmp),
                nmcli=HEALTHY_NMCLI,
                ip_route=HEALTHY_IP_ROUTE,
                resolvectl=HEALTHY_RESOLVECTL,
                journal=hostile_journal,
            )
            code, out_md, err = _run_cli(["--enable", "--dir", tmp, "--lang", "en"])
            self.assertEqual(code, 1, msg=err)
            self.assertNotIn("\u202e", out_md)
            self.assertNotIn("\u034f", out_md)
            self.assertNotIn("\x07", out_md)
            self.assertNotIn("<script>", out_md)
            self.assertIn("&lt;script&gt;", out_md)
            self.assertIn("\\[click\\]", out_md)

    def test_deep_tree_nesting_guard(self) -> None:
        node = nd.CauseNode("root", "ok", "HEALTHY", "Root", "Ok")
        cur = node
        for _ in range(nd.MAX_TREE_DEPTH + 2):
            nxt = nd.CauseNode("child", "ok", "OK_LAYER", "Child", "Ok")
            cur.children.append(nxt)
            cur = nxt
        with self.assertRaises(nd.InputError):
            node.to_dict()
        with self.assertRaises(nd.InputError):
            nd._render_tree_lines(node, [])


if __name__ == "__main__":
    unittest.main()
