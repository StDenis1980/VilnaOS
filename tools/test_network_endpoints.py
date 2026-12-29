#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/network_endpoints.py (D302).

The fixtures are small made-up repositories. Every host in them is invented
(the names are under invented domains such as
forecast.brightsky-data.eu, news.harborlight.press or updates.distro-mirror.eu).
No network and no root are needed. The last test scans the real repository.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "network_endpoints.py"
REGISTRY = ROOT / "tools" / "network_endpoints.toml"
ENABLE_ENV = "VILNA_NETWORK_ENDPOINTS"

FORECAST = "forecast.brightsky-data.eu"
NEWS = "news.harborlight.press"
UPDATES = "updates.distro-mirror.eu"


def entry(host: str, **fields: str) -> str:
    values = {
        "purpose": "invented purpose",
        "flag": "none",
        "consent": "explicit_user_action",
    }
    values.update(fields)
    lines = ["[[endpoint]]", f'host = "{host}"']
    lines += [f"{key} = {json.dumps(value)}" for key, value in values.items()]
    return "\n".join(lines) + "\n\n"


def registry(*entries: str) -> str:
    return "# SPDX-License-Identifier: GPL-3.0-or-later\nversion = 1\n\n" + "".join(entries)


class Fixture:
    """A throw-away repository root."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def write(self, rel: str, text: str | bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def cleanup(self) -> None:
        self._tmp.cleanup()


def run(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    full = dict(os.environ)
    full.pop(ENABLE_ENV, None)
    full["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        full.update(env)
    return subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        env=full,
        timeout=120,
        check=False,
    )


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.fx = Fixture()
        self.addCleanup(self.fx.cleanup)

    def check(self, *args: str, env: dict[str, str] | None = None):
        return run("--enable", "--root", str(self.fx.root), *args, env=env)

    def simple(self) -> None:
        self.fx.write("mcp/weather/src/client.py", f'URL = "https://{FORECAST}/v1/forecast"\n')
        self.fx.write("tools/network_endpoints.toml", registry(entry(FORECAST)))


class SwitchTests(Base):
    def test_off_by_default_exits_2(self) -> None:
        self.simple()
        result = run("--root", str(self.fx.root))
        self.assertEqual(result.returncode, 2)
        self.assertIn(ENABLE_ENV, result.stderr)

    def test_env_switch_enables(self) -> None:
        self.simple()
        result = run("--root", str(self.fx.root), env={ENABLE_ENV: "1"})
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_env_other_value_stays_off(self) -> None:
        self.simple()
        result = run("--root", str(self.fx.root), env={ENABLE_ENV: "yes"})
        self.assertEqual(result.returncode, 2)

    def test_off_json_is_json(self) -> None:
        result = run("--json")
        self.assertEqual(result.returncode, 2)
        data = json.loads(result.stdout)
        self.assertEqual(data["exit_code"], 2)

    def test_help_exits_0(self) -> None:
        self.assertEqual(run("--help").returncode, 0)

    def test_unknown_option_exits_2(self) -> None:
        self.assertEqual(run("--enable", "--no-such-option").returncode, 2)

    def test_missing_root_exits_2(self) -> None:
        result = run("--enable", "--root", str(self.fx.root / "missing"))
        self.assertEqual(result.returncode, 2)


class RegistryTests(Base):
    def test_registered_host_passes(self) -> None:
        self.simple()
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(FORECAST, result.stdout)
        self.assertIn("purpose: invented purpose", result.stdout)
        self.assertIn("consent: explicit_user_action", result.stdout)

    def test_unknown_host_exits_1(self) -> None:
        self.simple()
        self.fx.write("mcp/news/src/feeds.toml", f'url = "https://{NEWS}/rss"\n')
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown-host", result.stderr)
        self.assertIn(NEWS, result.stderr)
        self.assertIn("NOT REGISTERED", result.stdout)

    def test_new_host_in_new_file_exits_1(self) -> None:
        self.simple()
        self.assertEqual(self.check().returncode, 0)
        self.fx.write(
            "gloxi/src/gloxi/new_feature.py", 'SERVER = "https://sync.quietlake.cloud/v2"\n'
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("sync.quietlake.cloud", result.stderr)

    def test_stale_entry_exits_1(self) -> None:
        self.simple()
        self.fx.write("tools/network_endpoints.toml", registry(entry(FORECAST), entry(UPDATES)))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("stale-entry", result.stderr)
        self.assertIn(UPDATES, result.stderr)

    def test_missing_purpose_exits_1(self) -> None:
        self.simple()
        text = registry(entry(FORECAST)).replace('purpose = "invented purpose"\n', "")
        self.fx.write("tools/network_endpoints.toml", text)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing-field", result.stderr)
        self.assertIn("no purpose", result.stderr)

    def test_missing_flag_exits_1(self) -> None:
        self.simple()
        text = registry(entry(FORECAST)).replace('flag = "none"\n', "")
        self.fx.write("tools/network_endpoints.toml", text)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("no flag", result.stderr)

    def test_missing_consent_exits_1(self) -> None:
        self.simple()
        text = registry(entry(FORECAST)).replace('consent = "explicit_user_action"\n', "")
        self.fx.write("tools/network_endpoints.toml", text)
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("no consent", result.stderr)

    def test_empty_purpose_exits_1(self) -> None:
        self.simple()
        self.fx.write("tools/network_endpoints.toml", registry(entry(FORECAST, purpose="  ")))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("invalid-entry", result.stderr)

    def test_unknown_consent_exits_1(self) -> None:
        self.simple()
        self.fx.write("tools/network_endpoints.toml", registry(entry(FORECAST, consent="maybe")))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("consent maybe", result.stderr)

    def test_unknown_key_exits_1(self) -> None:
        self.simple()
        self.fx.write(
            "tools/network_endpoints.toml", registry(entry(FORECAST) + 'owner = "someone"\n')
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("unknown key owner", result.stderr)

    def test_duplicate_entry_exits_1(self) -> None:
        self.simple()
        self.fx.write("tools/network_endpoints.toml", registry(entry(FORECAST), entry(FORECAST)))
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("duplicate-entry", result.stderr)

    def test_entry_with_example_host_is_invalid(self) -> None:
        self.simple()
        self.fx.write(
            "tools/network_endpoints.toml", registry(entry(FORECAST), entry("api.example.org"))
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertIn("not an external host name", result.stderr)

    def test_subdomain_match(self) -> None:
        self.fx.write(
            "mcp/weather/src/client.py",
            'A = "https://eu.forecast.brightsky-data.eu/v1"\nB = "https://forecast.brightsky-data.eu/"\n',
        )
        self.fx.write(
            "tools/network_endpoints.toml",
            registry(entry(FORECAST) + 'match = "subdomains"\n'),
        )
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_subdomain_match_does_not_cover_lookalike(self) -> None:
        self.fx.write(
            "mcp/weather/src/client.py", 'A = "https://evilforecast.brightsky-data.eu/v1"\n'
        )
        self.fx.write(
            "tools/network_endpoints.toml",
            registry(entry(FORECAST) + 'match = "subdomains"\n'),
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)

    def test_bad_match_value_exits_1(self) -> None:
        self.simple()
        self.fx.write(
            "tools/network_endpoints.toml", registry(entry(FORECAST) + 'match = "prefix"\n')
        )
        self.assertEqual(self.check().returncode, 1)

    def test_custom_registry_path(self) -> None:
        self.simple()
        self.fx.write("data/other.toml", registry(entry(FORECAST)))
        result = self.check("--registry", "data/other.toml")
        self.assertEqual(result.returncode, 0, result.stderr)
        result = self.check("--config", "data/other.toml")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_json_output(self) -> None:
        self.simple()
        result = self.check("--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual([h["host"] for h in data["hosts"]], [FORECAST])
        self.assertEqual(data["hosts"][0]["registry"]["flag"], "none")
        self.assertEqual(data["findings"], [])

    def test_json_output_unknown_host(self) -> None:
        self.simple()
        self.fx.write("mcp/news/src/feeds.toml", f'url = "https://{NEWS}/rss"\n')
        data = json.loads(self.check("--json").stdout)
        self.assertFalse(data["ok"])
        self.assertEqual(data["exit_code"], 1)
        self.assertEqual(data["findings"][0]["rule"], "unknown-host")


class ScanTests(Base):
    def hosts(self) -> set[str]:
        self.fx.write("tools/network_endpoints.toml", registry())
        result = self.check("--json")
        self.assertIn(result.returncode, (0, 1), result.stderr)
        return {h["host"] for h in json.loads(result.stdout)["hosts"]}

    def test_comments_are_ignored(self) -> None:
        self.fx.write(
            "gloxi/src/gloxi/a.py",
            "# see https://comment.quietlake.cloud/docs\nX = 1  # https://inline.quietlake.cloud\n",
        )
        self.fx.write("sandro/systemd/a.service", "# https://unit-comment.quietlake.cloud\n")
        self.fx.write("shell-extension/ext/a.js", "// https://js-comment.quietlake.cloud\n")
        self.assertEqual(self.hosts(), {"inline.quietlake.cloud"})

    def test_documentation_lines_are_ignored(self) -> None:
        self.fx.write(
            "gloxi/systemd/a.service", "Documentation=https://docs.quietlake.cloud/manual\n"
        )
        self.assertEqual(self.hosts(), set())

    def test_local_reserved_and_namespace_hosts_are_ignored(self) -> None:
        self.fx.write(
            "gloxi/src/gloxi/a.py",
            "\n".join(
                [
                    'A = "http://127.0.0.1:8080/v1"',
                    'B = "http://localhost/v1"',
                    'C = "http://[::1]:8080/"',
                    'D = "https://example.org/x"',
                    'E = "https://feeds.example.invalid/x"',
                    'F = "https://x.example.com/x"',
                    'G = "https://printer.local/"',
                    'H = "http://www.w3.org/2000/svg"',
                    'I = "http://192.168.1.2:8080/"',
                    'J = "http://10.0.0.1/"',
                    'K = "https://host/x"',
                    'L = "https://{host}/x"',
                    'M = "http://169.254.169.254/"',
                ]
            )
            + "\n",
        )
        self.assertEqual(self.hosts(), set())

    def test_bare_host_constant(self) -> None:
        self.fx.write(
            "mcp/weather/src/client.py",
            f'ALLOWED_HOST = "{FORECAST}"\nOTHER = "list.quietlake.cloud"\n',
        )
        self.assertEqual(self.hosts(), {FORECAST})

    def test_dns_server_names(self) -> None:
        self.fx.write(
            "obs/packages/branding/dns.conf",
            "DNS=192.0.2.9#resolver.quietlake.cloud 2001:db8::fe#resolver.quietlake.cloud\n",
        )
        self.assertEqual(self.hosts(), {"resolver.quietlake.cloud"})

    def test_container_registry(self) -> None:
        self.fx.write("debapps/src/container.py", 'IMAGE = "docker.io/library/debian:trixie"\n')
        self.assertEqual(self.hosts(), {"docker.io"})

    def test_userinfo_and_port_are_stripped(self) -> None:
        self.fx.write(
            "gloxi/src/gloxi/a.py",
            'A = "https://api.quietlake.cloud:8443/v1"\nB = "HTTPS://API.QuietLake.Cloud./"\n',
        )
        self.assertEqual(self.hosts(), {"api.quietlake.cloud"})

    def test_tests_docs_and_tools_are_not_scanned(self) -> None:
        self.fx.write("mcp/news/tests/test_x.py", 'U = "https://only-test.quietlake.cloud/"\n')
        self.fx.write("mcp/news/src/test_y.py", 'U = "https://only-test2.quietlake.cloud/"\n')
        self.fx.write("docs/a.toml", 'U = "https://only-docs.quietlake.cloud/"\n')
        self.fx.write("tools/a.py", 'U = "https://only-tools.quietlake.cloud/"\n')
        self.fx.write("site/public/a.json", '{"u": "https://only-site.quietlake.cloud/"}\n')
        self.fx.write("gloxi/src/gloxi/bench/b.py", 'U = "https://only-bench.quietlake.cloud/"\n')
        self.fx.write("gloxi/uv.lock", 'U = "https://only-lock.quietlake.cloud/"\n')
        self.assertEqual(self.hosts(), set())

    def test_help_and_crisis_texts_are_not_scanned(self) -> None:
        self.fx.write(
            "gloxi/src/gloxi/data/help_index.json", '{"u": "https://help.quietlake.cloud/"}\n'
        )
        self.fx.write(
            "gloxi/src/gloxi/data/crisis_lines.toml", 'source = "https://line.quietlake.cloud/"\n'
        )
        self.assertEqual(self.hosts(), set())

    def test_thirdparty_only_extra_data(self) -> None:
        self.fx.write(
            "thirdparty/app/app.yml",
            "modules:\n"
            "  - name: lib\n"
            "    sources:\n"
            "      - type: archive\n"
            "        url: https://build.quietlake.cloud/lib.tar.gz\n"
            "      - type: extra-data\n"
            "        filename: app.deb\n"
            "        url: https://vendor.quietlake.cloud/app.deb\n"
            "      - type: file\n"
            "        url: https://other.quietlake.cloud/x\n",
        )
        self.assertEqual(self.hosts(), {"vendor.quietlake.cloud"})

    def test_cargo_repository_metadata_ignored(self) -> None:
        self.fx.write(
            "sandro/rs/crates/x/Cargo.toml",
            'repository = "https://code.quietlake.cloud/repo"\n'
            'index = "https://index.quietlake.cloud/"\n',
        )
        self.assertEqual(self.hosts(), {"index.quietlake.cloud"})


class HostileInputTests(Base):
    def test_missing_registry_exits_2(self) -> None:
        self.fx.write("mcp/weather/src/client.py", f'URL = "https://{FORECAST}/"\n')
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("missing", result.stderr)

    def test_broken_toml_exits_2(self) -> None:
        self.simple()
        self.fx.write("tools/network_endpoints.toml", "[[endpoint]\nhost = \n")
        self.assertEqual(self.check().returncode, 2)

    def test_registry_symlink_exits_2(self) -> None:
        self.simple()
        target = self.fx.write("outside.toml", registry(entry(FORECAST)))
        link = self.fx.root / "tools" / "network_endpoints.toml"
        link.unlink()
        link.symlink_to(target)
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("symbolic link", result.stderr)

    def test_source_symlink_exits_2(self) -> None:
        self.simple()
        outside = self.fx.write("outside.py", 'U = "https://linked.quietlake.cloud/"\n')
        (self.fx.root / "mcp" / "weather" / "src" / "linked.py").symlink_to(outside)
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("symbolic link", result.stderr)

    def test_registry_path_traversal_exits_2(self) -> None:
        self.simple()
        for bad in ("../outside.toml", "/etc/hostname", "tools/../../x.toml"):
            result = self.check("--registry", bad)
            self.assertEqual(result.returncode, 2, bad)

    def test_registry_directory_exits_2(self) -> None:
        self.simple()
        (self.fx.root / "tools" / "network_endpoints.toml").unlink()
        (self.fx.root / "tools" / "network_endpoints.toml").mkdir()
        self.assertEqual(self.check().returncode, 2)

    def test_fifo_registry_exits_2(self) -> None:
        self.simple()
        path = self.fx.root / "tools" / "network_endpoints.toml"
        path.unlink()
        os.mkfifo(path)
        self.assertEqual(self.check().returncode, 2)

    def test_large_file_exits_2(self) -> None:
        self.simple()
        self.fx.write("gloxi/src/gloxi/big.py", "# " + "x" * (4 * 1024 * 1024 + 10) + "\n")
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("larger than", result.stderr)

    def test_large_registry_exits_2(self) -> None:
        self.simple()
        self.fx.write(
            "tools/network_endpoints.toml",
            registry(entry(FORECAST)) + "# " + "y" * (1024 * 1024) + "\n",
        )
        self.assertEqual(self.check().returncode, 2)

    def test_deep_toml_exits_2(self) -> None:
        self.simple()
        self.fx.write(
            "tools/network_endpoints.toml",
            registry(entry(FORECAST)) + "deep = " + "[" * 40 + "]" * 40 + "\n",
        )
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("nested deeper", result.stderr)

    def test_brackets_inside_strings_are_not_depth(self) -> None:
        self.simple()
        text = registry(entry(FORECAST, purpose="[" * 60))
        self.fx.write("tools/network_endpoints.toml", text)
        self.assertEqual(self.check().returncode, 0)

    def test_nul_byte_exits_2(self) -> None:
        self.simple()
        self.fx.write("gloxi/src/gloxi/nul.py", b'U = "https://nul.quietlake.cloud/"\n\x00')
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("NUL", result.stderr)

    def test_invalid_utf8_exits_2(self) -> None:
        self.simple()
        self.fx.write("gloxi/src/gloxi/bad.py", b"U = \xff\xfe\n")
        result = self.check()
        self.assertEqual(result.returncode, 2)
        self.assertIn("UTF-8", result.stderr)

    def test_control_characters_in_registry_are_escaped(self) -> None:
        self.simple()
        self.fx.write(
            "tools/network_endpoints.toml",
            registry(entry(FORECAST)) + '"\\u001b[31m" = 1\n',
        )
        result = self.check()
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("\x1b", result.stderr + result.stdout)


class LiveRepositoryTests(unittest.TestCase):
    def test_registry_parses_and_has_required_fields(self) -> None:
        data = tomllib.loads(REGISTRY.read_text(encoding="utf-8"))
        entries = data["endpoint"]
        self.assertGreater(len(entries), 0)
        hosts = [e["host"] for e in entries]
        self.assertEqual(len(hosts), len(set(hosts)))
        for item in entries:
            for key in ("host", "purpose", "flag", "consent"):
                self.assertTrue(item.get(key), (item, key))

    def test_live_repository_passes(self) -> None:
        result = run("--enable", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(result.stdout)
        hosts = {h["host"] for h in data["hosts"]}
        for expected in (
            "api.open-meteo.com",
            "huggingface.co",
            "reports.vilnaos.com",
            "dl.flathub.org",
            "dns.quad9.net",
        ):
            self.assertIn(expected, hosts)
        self.assertFalse({h for h in hosts if "example" in h or h.startswith("127.")})

    def test_live_repository_detects_new_host_in_copy(self) -> None:
        import shutil

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "repo"
            copy.mkdir()
            for rel in ("tools/network_endpoints.toml",):
                (copy / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / rel, copy / rel)
            target = copy / "gloxi" / "src" / "gloxi" / "added.py"
            target.parent.mkdir(parents=True)
            target.write_text('U = "https://added.quietlake.cloud/"\n', encoding="utf-8")
            result = run("--enable", "--root", str(copy), "--json")
            self.assertEqual(result.returncode, 1)
            rules = {f["rule"] for f in json.loads(result.stdout)["findings"]}
            self.assertIn("unknown-host", rules)


if __name__ == "__main__":
    unittest.main()
