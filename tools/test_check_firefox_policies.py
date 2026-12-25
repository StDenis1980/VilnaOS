#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_firefox_policies.py (the linter of the Firefox policies).

Every fixture is built in a temporary directory from the policies that
origin/main ships, plus ``DisableTelemetry: true`` so that the fixture is
clean. All hosts and names are made up (example.org and the like).

Run: python3 tools/test_check_firefox_policies.py
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "check_firefox_policies.py"
REAL = ROOT / "obs" / "packages" / "vilna-flatpak-defaults" / "firefox-policies.json"
ENABLE_ENV = "VILNA_CHECK_FIREFOX_POLICIES"

sys.path.insert(0, str(ROOT / "tools"))

import check_firefox_policies as cfp  # noqa: E402  (after sys.path.insert above)


def shipped() -> dict:
    return json.loads(REAL.read_text(encoding="utf-8"))


def clean() -> dict:
    doc = shipped()
    doc["policies"]["DisableTelemetry"] = True
    return doc


class Run:
    def __init__(self, code: int, out: str, err: str) -> None:
        self.code = code
        self.out = out
        self.err = err

    @property
    def text(self) -> str:
        return self.out + self.err


def run(*args: str, env_flag: str | None = None) -> Run:
    env = dict(os.environ)
    env.pop(ENABLE_ENV, None)
    if env_flag is not None:
        env[ENABLE_ENV] = env_flag
    proc = subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    return Run(proc.returncode, proc.stdout, proc.stderr)


def run_default() -> Run:
    env = dict(os.environ)
    env[ENABLE_ENV] = "1"
    proc = subprocess.run(
        [sys.executable, str(TOOL)],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
        cwd=str(ROOT),
    )
    return Run(proc.returncode, proc.stdout, proc.stderr)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="check-firefox-policies-"))

    def tearDown(self) -> None:
        for path in sorted(self.tmp.rglob("*"), reverse=True):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()
        self.tmp.rmdir()

    def write(self, doc: object, name: str = "policies.json") -> str:
        path = self.tmp / name
        text = doc if isinstance(doc, str) else json.dumps(doc, indent=2)
        path.write_text(text, encoding="utf-8")
        return str(path)

    def write_bytes(self, data: bytes, name: str = "policies.json") -> str:
        path = self.tmp / name
        path.write_bytes(data)
        return str(path)

    def with_policy(self, **policies: object) -> dict:
        doc = clean()
        doc["policies"].update(copy.deepcopy(policies))
        return doc

    def check(self, doc: object, *args: str) -> Run:
        return run("--enable", *args, self.write(doc))

    def assertError(self, result: Run, rule: str, fragment: str = "") -> None:  # noqa: N802
        self.assertEqual(result.code, 1, result.text)
        lines = [line for line in result.err.splitlines() if f" error: {rule}: " in line]
        self.assertTrue(lines, f"no {rule} error in:\n{result.text}")
        if fragment:
            self.assertTrue(
                any(fragment in line for line in lines), f"{fragment!r} not in:\n{result.text}"
            )

    def assertClean(self, result: Run) -> None:  # noqa: N802
        self.assertEqual(result.code, 0, result.text)
        self.assertIn("0 errors", result.out)


class TestClean(Base):
    def test_clean_fixture(self) -> None:
        self.assertClean(self.check(clean()))

    def test_clean_with_env_flag(self) -> None:
        self.assertClean(run(self.write(clean()), env_flag="1"))

    def test_shipped_file_is_readable(self) -> None:
        self.assertIsInstance(shipped().get("policies"), dict)

    def test_live_repository_file(self) -> None:
        # The linter runs on the file in the repository. Whatever it reports,
        # it must not crash and must use exit code 0 or 1.
        result = run_default()
        self.assertIn(result.code, (0, 1), result.text)
        self.assertIn("files checked", result.out)

    def test_default_path_is_the_shipped_file(self) -> None:
        self.assertTrue(REAL.is_file())
        self.assertEqual(
            cfp.DEFAULT_FILE, "obs/packages/vilna-flatpak-defaults/firefox-policies.json"
        )

    def test_bom_is_accepted(self) -> None:
        path = self.write_bytes(b"\xef\xbb\xbf" + json.dumps(clean()).encode("utf-8"))
        self.assertClean(run("--enable", path))

    def test_several_files(self) -> None:
        a = self.write(clean(), "a.json")
        bad = clean()
        bad["policies"]["DisableFirefoxStudies"] = False
        b = self.write(bad, "b.json")
        result = run("--enable", a, b)
        self.assertError(result, "required-disable")
        self.assertIn("2 files checked", result.out)
        self.assertIn("b.json", result.err)
        self.assertNotIn("a.json:", result.err)


class TestSwitchAndCli(Base):
    def test_off_by_default(self) -> None:
        result = run(self.write(clean()))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("off", result.err)

    def test_env_flag_other_value_is_off(self) -> None:
        for value in ("0", "true", "yes", ""):
            result = run(self.write(clean()), env_flag=value)
            self.assertEqual(result.code, 2, result.text)

    def test_help(self) -> None:
        result = run("--help")
        self.assertEqual(result.code, 0, result.text)
        self.assertIn("--enable", result.out)

    def test_unknown_option(self) -> None:
        result = run("--enable", "--bogus", self.write(clean()))
        self.assertEqual(result.code, 2, result.text)

    def test_missing_file(self) -> None:
        result = run("--enable", str(self.tmp / "missing.json"))
        self.assertEqual(result.code, 2, result.text)

    def test_folder_is_not_a_file(self) -> None:
        result = run("--enable", str(self.tmp))
        self.assertEqual(result.code, 2, result.text)

    def test_symlink_is_not_followed(self) -> None:
        target = self.write(clean(), "real.json")
        link = self.tmp / "link.json"
        link.symlink_to(target)
        result = run("--enable", str(link))
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("symbolic link", result.err)

    def test_dangling_symlink(self) -> None:
        link = self.tmp / "dangling.json"
        link.symlink_to(self.tmp / "nowhere.json")
        self.assertEqual(run("--enable", str(link)).code, 2)

    def test_fifo_is_not_read(self) -> None:
        fifo = self.tmp / "fifo.json"
        os.mkfifo(fifo)
        self.assertEqual(run("--enable", str(fifo)).code, 2)

    def test_bad_allow_host(self) -> None:
        for host in ("bad host", "https://example.org", "", "..", "-x.org", "a/b"):
            result = run("--enable", "--allow-host", host, self.write(clean()))
            self.assertEqual(result.code, 2, f"{host!r}: {result.text}")

    def test_allow_host_without_value(self) -> None:
        self.assertEqual(run("--enable", "--allow-host").code, 2)

    def test_too_many_files(self) -> None:
        path = self.write(clean())
        result = run("--enable", *([path] * (cfp.MAX_FILES + 1)))
        self.assertEqual(result.code, 2, result.text)

    def test_strict_turns_warnings_into_failure(self) -> None:
        doc = self.with_policy(NetworkPrediction=True)
        self.assertClean(self.check(doc))
        result = self.check(doc, "--strict")
        self.assertEqual(result.code, 1, result.text)
        self.assertIn("warning: network-prediction", result.err)


class TestJson(Base):
    def test_malformed_json(self) -> None:
        for text in ("{", '{"policies": }', "{'policies': {}}", '{"policies": {},}'):
            self.assertError(self.check(text), "json")

    def test_comments_are_not_json(self) -> None:
        self.assertError(self.check('{\n// comment\n"policies": {}}'), "json")

    def test_nan_and_infinity(self) -> None:
        for word in ("NaN", "Infinity", "-Infinity"):
            self.assertError(self.check('{"policies": ' + word + "}"), "json")

    def test_duplicate_key(self) -> None:
        text = json.dumps(clean())
        text = text.replace(
            '"DisableTelemetry": true',
            '"DisableTelemetry": true, "DisableTelemetry": false',
        )
        self.assertError(self.check(text), "duplicate-key", "DisableTelemetry")

    def test_duplicate_nested_key(self) -> None:
        text = json.dumps(clean()).replace(
            '"SponsoredTopSites": false',
            '"SponsoredTopSites": false, "SponsoredTopSites": true',
        )
        self.assertError(self.check(text), "duplicate-key", "SponsoredTopSites")

    def test_duplicate_policies_key(self) -> None:
        self.assertError(self.check('{"policies": {}, "policies": {}}'), "duplicate-key")

    def test_empty_file(self) -> None:
        self.assertError(self.check(""), "json")

    def test_not_utf8(self) -> None:
        path = self.write_bytes(b'{"policies": "\xff\xfe"}')
        self.assertError(run("--enable", path), "encoding")

    def test_too_large(self) -> None:
        path = self.write_bytes(b" " * (cfp.MAX_FILE_BYTES + 1))
        result = run("--enable", path)
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("larger", result.err)

    def test_deeply_nested(self) -> None:
        path = self.write("[" * 200 + "1" + "]" * 200)
        result = run("--enable", path)
        self.assertEqual(result.code, 2, result.text)
        self.assertIn("deep", result.err)

    def test_very_deeply_nested(self) -> None:
        path = self.write("[" * 100000 + "1" + "]" * 100000)
        self.assertEqual(run("--enable", path).code, 2)

    def test_top_level_not_object(self) -> None:
        for text in ("[]", '"policies"', "1", "null"):
            self.assertError(self.check(text), "structure")

    def test_policies_missing(self) -> None:
        self.assertError(self.check({}), "structure", "policies")

    def test_policies_not_object(self) -> None:
        for value in ([], "x", 1, None):
            self.assertError(self.check({"policies": value}), "structure")

    def test_unknown_top_level_key(self) -> None:
        doc = clean()
        doc["Policies"] = {}
        self.assertError(self.check(doc), "unknown-key", "Policies")


class TestSchema(Base):
    def test_typo_in_policy_name(self) -> None:
        self.assertError(
            self.check(self.with_policy(DisableTelmetry=True)), "unknown-key", "DisableTelemetry?"
        )

    def test_unknown_policy(self) -> None:
        self.assertError(self.check(self.with_policy(SomethingElse=True)), "unknown-key")

    def test_case_of_policy_name_matters(self) -> None:
        doc = clean()
        del doc["policies"]["DisableFirefoxStudies"]
        doc["policies"]["disablefirefoxstudies"] = True
        self.assertError(self.check(doc), "unknown-key", "DisableFirefoxStudies?")

    def test_unknown_nested_key(self) -> None:
        doc = clean()
        doc["policies"]["FirefoxHome"]["SponsoredTopSite"] = False
        self.assertError(self.check(doc), "unknown-key", "SponsoredTopSites?")

    def test_unknown_key_in_ai_controls(self) -> None:
        doc = clean()
        doc["policies"]["AIControls"]["SidebarChatbot"]["Lokced"] = False
        self.assertError(self.check(doc), "unknown-key", "Locked?")

    def test_wrong_types(self) -> None:
        cases = [
            {"DisableFirefoxStudies": "true"},
            {"DisableFirefoxStudies": 1},
            {"FirefoxHome": True},
            {"FirefoxHome": []},
            {"Bookmarks": {}},
            {"Homepage": {"URL": 5}},
            {"AIControls": {"SidebarChatbot": {"Value": 1}}},
            {"Proxy": {"Mode": True}},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertError(self.check(self.with_policy(**case)), "type")

    def test_wrong_enum_values(self) -> None:
        cases = [
            {"AIControls": {"SidebarChatbot": {"Value": "off", "Locked": False}}},
            {"Homepage": {"StartPage": "start"}},
            {"Proxy": {"Mode": "manual2"}},
            {"HttpsOnlyMode": "on"},
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertError(self.check(self.with_policy(**case)), "value")

    def test_required_keys_of_entries(self) -> None:
        self.assertError(self.check(self.with_policy(Bookmarks=[{"Title": "x"}])), "required-key")
        self.assertError(
            self.check(self.with_policy(SearchEngines={"Add": [{"Name": "x"}]})), "required-key"
        )

    def test_managed_bookmarks_deep_unknown_key(self) -> None:
        doc = self.with_policy(
            ManagedBookmarks=[
                {"toplevel_name": "a"},
                {"name": "b", "children": [{"name": "c", "children": [{"name": "d", "x": 1}]}]},
            ]
        )
        self.assertError(self.check(doc), "unknown-key")

    def test_preferences_unknown_subkey(self) -> None:
        doc = self.with_policy(Preferences={"browser.tabs.warnOnClose": {"Value": 1, "Stat": "x"}})
        self.assertError(self.check(doc), "unknown-key")

    def test_preferences_bad_status(self) -> None:
        doc = self.with_policy(
            Preferences={"browser.tabs.warnOnClose": {"Value": 1, "Status": "x"}}
        )
        self.assertError(self.check(doc), "value")

    def test_harmless_preference_is_allowed(self) -> None:
        doc = self.with_policy(Preferences={"browser.tabs.warnOnClose": {"Value": False}})
        self.assertClean(self.check(doc))

    def test_string_encoded_policy(self) -> None:
        doc = self.with_policy(WebsiteFilter=json.dumps({"Block": ["<all_urls>"]}))
        self.assertClean(self.check(doc))
        doc = self.with_policy(WebsiteFilter="{bad")
        self.assertError(self.check(doc), "json")


class TestRequiredDisables(Base):
    def test_each_required_disable_missing(self) -> None:
        for path, _want, _unlocked in cfp.REQUIRED:
            with self.subTest(path=path):
                doc = clean()
                node = doc["policies"]
                for part in path[:-1]:
                    node = node[part]
                del node[path[-1]]
                self.assertError(self.check(doc), "required-disable", ".".join(path))

    def test_each_required_disable_reversed(self) -> None:
        for path, want, _unlocked in cfp.REQUIRED:
            with self.subTest(path=path):
                doc = clean()
                node = doc["policies"]
                for part in path[:-1]:
                    node = node[part]
                node[path[-1]] = (not want) if isinstance(want, bool) else "available"
                self.assertError(self.check(doc), "required-disable", ".".join(path))

    def test_locked_defaults_are_errors(self) -> None:
        for name in ("FirefoxHome", "FirefoxSuggest", "UserMessaging"):
            with self.subTest(name=name):
                doc = clean()
                doc["policies"][name]["Locked"] = True
                self.assertError(self.check(doc), "locked", name)
        doc = clean()
        doc["policies"]["AIControls"]["SidebarChatbot"]["Locked"] = True
        self.assertError(self.check(doc), "locked", "AIControls.SidebarChatbot")

    def test_sponsored_pocket(self) -> None:
        doc = clean()
        doc["policies"]["FirefoxHome"]["SponsoredPocket"] = True
        self.assertError(self.check(doc), "required-disable", "SponsoredPocket")

    def test_ai_default_available(self) -> None:
        doc = clean()
        doc["policies"]["AIControls"]["Default"] = {"Value": "available"}
        self.assertError(self.check(doc), "required-disable", "AIControls.Default")

    def test_telemetry_missing_or_false(self) -> None:
        doc = clean()
        del doc["policies"]["DisableTelemetry"]
        self.assertError(self.check(doc), "telemetry")
        self.assertError(self.check(self.with_policy(DisableTelemetry=False)), "telemetry")

    def test_telemetry_preference_on(self) -> None:
        for pref in ("toolkit.telemetry.enabled", "datareporting.healthreport.uploadEnabled"):
            with self.subTest(pref=pref):
                doc = self.with_policy(Preferences={pref: True})
                self.assertError(self.check(doc), "telemetry")

    def test_telemetry_preference_off_is_still_a_preference_change(self) -> None:
        doc = self.with_policy(Preferences={"toolkit.telemetry.enabled": False})
        self.assertError(self.check(doc), "preference")

    def test_remote_improvements_false(self) -> None:
        self.assertError(self.check(self.with_policy(DisableRemoteImprovements=False)), "telemetry")
        self.assertClean(self.check(self.with_policy(DisableRemoteImprovements=True)))


class TestRiskyPolicies(Base):
    def test_proxy(self) -> None:
        for proxy in (
            {"Mode": "manual", "HTTPProxy": "proxy.example.org:8080"},
            {"Mode": "autoConfig", "AutoConfigURL": "https://proxy.example.org/p.pac"},
            {"Mode": "autoDetect"},
            {"HTTPProxy": "proxy.example.org:8080"},
        ):
            with self.subTest(proxy=proxy):
                self.assertError(self.check(self.with_policy(Proxy=proxy)), "proxy")

    def test_proxy_system_is_allowed(self) -> None:
        self.assertClean(self.check(self.with_policy(Proxy={"Mode": "system"})))

    def test_doh(self) -> None:
        self.assertError(self.check(self.with_policy(DNSOverHTTPS={"Enabled": True})), "doh")
        self.assertError(
            self.check(self.with_policy(DNSOverHTTPS={"ProviderURL": "https://dns.example.org/"})),
            "doh",
        )

    def test_doh_off_is_allowed(self) -> None:
        self.assertClean(self.check(self.with_policy(DNSOverHTTPS={"Enabled": False})))

    def test_certificates(self) -> None:
        self.assertError(
            self.check(self.with_policy(Certificates={"Install": ["corp.crt"]})), "certificates"
        )
        self.assertError(
            self.check(self.with_policy(Certificates={"ImportEnterpriseRoots": True})),
            "certificates",
        )

    def test_extensions_installed_by_policy(self) -> None:
        self.assertError(
            self.check(self.with_policy(Extensions={"Install": ["/tmp/a.xpi"]})), "extensions"
        )
        self.assertError(
            self.check(self.with_policy(ExtensionInstallForcelist=["a@example.org"])), "extensions"
        )
        for mode in ("force_installed", "normal_installed"):
            with self.subTest(mode=mode):
                doc = self.with_policy(
                    ExtensionSettings={"a@example.org": {"installation_mode": mode}}
                )
                self.assertError(self.check(doc), "extensions")

    def test_extension_install_sources(self) -> None:
        doc = self.with_policy(
            ExtensionSettings={"*": {"install_sources": ["https://addons.example.org/*"]}}
        )
        self.assertError(self.check(doc), "extensions")

    def test_forbidden_policies(self) -> None:
        for name, value in (
            ("3rdparty", {"Extensions": {}}),
            ("AppUpdateURL", "https://updates.example.org/"),
            ("ContentAnalysis", {"Enabled": True}),
            ("DisableRemoteSettingsAndAcceptSecurityConsequences", True),
        ):
            with self.subTest(name=name):
                self.assertError(self.check(self.with_policy(**{name: value})), "forbidden-policy")

    def test_tracking_protection_off(self) -> None:
        self.assertError(
            self.check(self.with_policy(EnableTrackingProtection={"Value": False})),
            "tracking-protection",
        )

    def test_forbidden_preferences(self) -> None:
        for pref in (
            "network.proxy.type",
            "network.trr.mode",
            "app.update.url",
            "security.enterprise_roots.enabled",
            "browser.startup.homepage",
            "xpinstall.signatures.required",
        ):
            with self.subTest(pref=pref):
                self.assertError(self.check(self.with_policy(Preferences={pref: 1})), "preference")


class TestUrls(Base):
    def home(self, url: str) -> dict:
        return self.with_policy(Homepage={"URL": url})

    def test_disallowed_host(self) -> None:
        self.assertError(self.check(self.home("https://evil.example/")), "url", "allowlist")

    def test_allow_host_exact_and_domain(self) -> None:
        doc = self.home("https://start.example.org/")
        self.assertError(self.check(doc), "url")
        self.assertClean(self.check(doc, "--allow-host", "start.example.org"))
        self.assertClean(self.check(doc, "--allow-host=.example.org"))
        self.assertError(self.check(doc, "--allow-host", "example.org"), "url")
        self.assertError(
            self.check(self.home("https://evil-example.org/"), "--allow-host", ".example.org"),
            "url",
        )
        self.assertError(
            self.check(
                self.home("https://example.org.evil.example/"), "--allow-host", ".example.org"
            ),
            "url",
        )

    def test_plain_http(self) -> None:
        self.assertError(self.check(self.home("http://example.org/")), "url", "plain http")

    def test_local_addresses_allowed(self) -> None:
        for url in (
            "http://localhost:8080/",
            "http://127.0.0.1/",
            "https://[::1]/",
            "http://[::1]:9/",
        ):
            with self.subTest(url=url):
                self.assertClean(self.check(self.home(url)))

    def test_localhost_lookalike(self) -> None:
        self.assertError(self.check(self.home("http://localhost.evil.example/")), "url")
        self.assertError(self.check(self.home("http://127.0.0.1.evil.example/")), "url")

    def test_about_pages(self) -> None:
        for url in ("about:blank", "about:home", "about:newtab"):
            with self.subTest(url=url):
                self.assertClean(self.check(self.home(url)))
        for url in ("about:config", "about:preferences", "about:blank#x"):
            with self.subTest(url=url):
                self.assertError(self.check(self.home(url)), "url")

    def test_userinfo(self) -> None:
        for url in (
            "https://example.org@evil.example/",
            "https://user:pass@example.org/",
            "https://example.org%40evil.example/",
        ):
            with self.subTest(url=url):
                self.assertError(self.check(self.home(url), "--allow-host", ".example.org"), "url")

    def test_other_schemes(self) -> None:
        for url in (
            "javascript:alert(1)",
            "data:text/html,x",
            "file:///etc/passwd",
            "ftp://example.org/",
            "chrome://browser/content/",
            "moz-extension://abc/",
        ):
            with self.subTest(url=url):
                self.assertError(self.check(self.home(url)), "url", "scheme")

    def test_tricks(self) -> None:
        for url in (
            "https:example.org",
            " https://example.org/",
            "https://example.org/\n",
            "https://exa\u200bmple.org/",
            "https://example.org\\@evil.example/",
            "https:\\\\example.org/",
            "https://example%2eorg/",
            "https://example.org./",
            "https://\u0435xample.org/",
            "https://example.org:99999/",
            "//example.org/",
            "example.org",
        ):
            with self.subTest(url=url):
                self.assertError(self.check(self.home(url), "--allow-host", ".example.org"), "url")

    def test_uppercase_scheme_and_host(self) -> None:
        self.assertClean(
            self.check(self.home("HTTPS://START.EXAMPLE.ORG/"), "--allow-host", "start.example.org")
        )
        self.assertError(self.check(self.home("HTTPS://EVIL.EXAMPLE/")), "url")

    def test_ip_address(self) -> None:
        self.assertError(self.check(self.home("https://192.0.2.1/")), "url")

    def test_redirect_in_query_is_warning(self) -> None:
        doc = self.home("https://start.example.org/?next=https://evil.example/")
        result = self.check(doc, "--allow-host", "start.example.org")
        self.assertEqual(result.code, 0, result.text)
        self.assertIn("warning: url-redirect", result.err)

    def test_password_is_not_printed(self) -> None:
        marker = "Zq" + "81" + "vv"
        result = self.check(self.home(f"https://user:{marker}@example.org/"))
        self.assertError(result, "url")
        self.assertNotIn(marker, result.text)

    def test_addresses_in_every_place(self) -> None:
        cases = {
            "Homepage.Additional": {"Homepage": {"Additional": ["https://evil.example/"]}},
            "Bookmarks": {"Bookmarks": [{"Title": "x", "URL": "https://evil.example/"}]},
            "Bookmarks favicon": {
                "Bookmarks": [
                    {"Title": "x", "URL": "about:blank", "Favicon": "https://evil.example/i.png"}
                ]
            },
            "ManagedBookmarks": {
                "ManagedBookmarks": [
                    {"toplevel_name": "a"},
                    {"name": "b", "url": "https://evil.example/"},
                ]
            },
            "ManagedBookmarks nested": {
                "ManagedBookmarks": [
                    {"toplevel_name": "a"},
                    {
                        "name": "b",
                        "children": [
                            {
                                "name": "c",
                                "children": [{"name": "d", "url": "https://evil.example/"}],
                            }
                        ],
                    },
                ]
            },
            "SearchEngines template": {
                "SearchEngines": {
                    "Add": [{"Name": "x", "URLTemplate": "https://evil.example/?q={searchTerms}"}]
                }
            },
            "SearchEngines suggest": {
                "SearchEngines": {
                    "Add": [
                        {
                            "Name": "x",
                            "URLTemplate": "about:blank",
                            "SuggestURLTemplate": "https://evil.example/s",
                        }
                    ]
                }
            },
            "SupportMenu": {"SupportMenu": {"Title": "x", "URL": "https://evil.example/"}},
            "OverrideFirstRunPage": {"OverrideFirstRunPage": "https://evil.example/"},
            "OverridePostUpdatePage": {"OverridePostUpdatePage": "https://evil.example/"},
            "Proxy AutoConfigURL": {"Proxy": {"AutoConfigURL": "https://evil.example/p.pac"}},
            "DNSOverHTTPS": {"DNSOverHTTPS": {"ProviderURL": "https://evil.example/dns"}},
            "Extension install_url": {
                "ExtensionSettings": {
                    "a@example.org": {"install_url": "https://evil.example/a.xpi"}
                }
            },
            "Handlers": {
                "Handlers": {
                    "schemes": {
                        "mailto": {
                            "handlers": [{"name": "m", "uriTemplate": "https://evil.example/?u=%s"}]
                        }
                    }
                }
            },
            "AutoLaunchProtocolsFromOrigins": {
                "AutoLaunchProtocolsFromOrigins": [
                    {"protocol": "vilna", "allowed_origins": ["https://evil.example"]}
                ]
            },
        }
        for label, policies in cases.items():
            with self.subTest(place=label):
                self.assertError(self.check(self.with_policy(**policies)), "url", "evil.example")

    def test_allowed_addresses_in_bookmarks(self) -> None:
        doc = self.with_policy(
            Bookmarks=[{"Title": "x", "URL": "https://docs.example.org/help"}],
            Homepage={"URL": "about:home"},
        )
        self.assertClean(self.check(doc, "--allow-host", ".example.org"))


class TestLibrary(Base):
    def test_check_text_clean(self) -> None:
        self.assertEqual(cfp.check_text("x", json.dumps(clean()), []), [])

    def test_depth(self) -> None:
        self.assertEqual(cfp.depth_of({"a": [1]}), 2)
        self.assertEqual(cfp.depth_of(1), 0)

    def test_schema_has_known_policies(self) -> None:
        for name in ("DisableTelemetry", "DisableFirefoxStudies", "AIControls", "FirefoxHome"):
            self.assertIn(name, cfp.SCHEMA)
        self.assertGreater(len(cfp.SCHEMA), 100)


if __name__ == "__main__":
    unittest.main()
