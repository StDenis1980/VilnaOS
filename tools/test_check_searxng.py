#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_searxng.py (the linter of the infra/searxng templates).

Every fixture is a copy of the real infra/searxng folder in a temporary
directory, changed in one place. Fake secret-looking values are built from
pieces, so the repository secret and personal-data checks see nothing.

Run: python3 tools/test_check_searxng.py
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "check_searxng.py"
REAL = ROOT / "infra" / "searxng"
REAL_CADDYFILE = ROOT / "reports" / "deploy" / "Caddyfile"

sys.path.insert(0, str(ROOT / "tools"))

import check_searxng as cs  # noqa: E402  (after sys.path.insert above)

SETTINGS = "core-config/settings.yml"
LIMITER = "core-config/limiter.toml"
COMPOSE = "compose.yaml"
ENV_EXAMPLE = "env.example"
NGINX_HTTP = "nginx/http-rate-limit.conf"
NGINX_SITE = "nginx/searxng-site.conf"
CADDY = "vps/searxng-testers.caddy"
INSTALL = "vps/install.sh"
TESTERS_UNIT = "vps/vilna-searxng-testers.service"

# Values that look like secrets, built from pieces.
HEX_SECRET = "".join(("9f3a", "c71e", "55d0", "b842", "1e6f", "a09c", "7d2b", "e513"))
BCRYPT_HASH = "$2y$" + "10$" + "".join(("Qm9ndXN", "IYXNo", "Rm9y", "VGVzdHM")) + "abcdefghijklm"
PRIVATE_KEY_LINE = "-----BEGIN " + "PRIVATE" + " KEY-----"


class Fixture:
    """A temporary repository with infra/searxng and reports/deploy/Caddyfile."""

    def __init__(self, git: bool = False) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="check-searxng-"))
        self.dir = self.tmp / "infra" / "searxng"
        shutil.copytree(REAL, self.dir, symlinks=True)
        (self.tmp / "reports" / "deploy").mkdir(parents=True)
        shutil.copy2(REAL_CADDYFILE, self.tmp / "reports" / "deploy" / "Caddyfile")
        if git:
            subprocess.run(["git", "init", "-q"], cwd=self.tmp, check=True)
            subprocess.run(["git", "add", "-A"], cwd=self.tmp, check=True)
        self.make_clean()

    def make_clean(self) -> None:
        """Fix the findings of the repository's folder so the fixture is clean."""
        if "Strict-Transport-Security" not in self.read(NGINX_SITE):
            self.replace(
                NGINX_SITE,
                "    server_tokens off;\n\n    # Placeholder paths.",
                "    server_tokens off;\n"
                '    add_header Strict-Transport-Security "max-age=31536000" always;\n'
                "\n    # Placeholder paths.",
            )
        text = self.read(INSTALL)
        lines = [
            line
            for line in text.splitlines(keepends=True)
            if not ("limiter:" in line and line.lstrip().startswith("sed "))
        ]
        self.write(INSTALL, "".join(lines))

    def path(self, rel: str) -> Path:
        return self.dir / rel

    def read(self, rel: str) -> str:
        return self.path(rel).read_text(encoding="utf-8")

    def write(self, rel: str, text: str) -> None:
        self.path(rel).write_text(text, encoding="utf-8")

    def replace(self, rel: str, old: str, new: str) -> None:
        text = self.read(rel)
        if old not in text:
            raise AssertionError(f"{old!r} not in {rel}")
        self.write(rel, text.replace(old, new))

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


def run(*args: str, env_flag: str | None = "1") -> tuple[int, str, str]:
    env = dict(os.environ)
    env.pop("VILNA_CHECK_SEARXNG", None)
    if env_flag is not None:
        env["VILNA_CHECK_SEARXNG"] = env_flag
    proc = subprocess.run(
        [sys.executable, str(TOOL), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


class Base(unittest.TestCase):
    git = False

    def setUp(self) -> None:
        self.fx = Fixture(git=self.git)
        self.addCleanup(self.fx.close)

    def check(self, *extra: str) -> tuple[int, str]:
        code, out, err = run(str(self.fx.dir), *extra)
        return code, out + err

    def assertFinding(self, text: str, rule: str, fragment: str, kind: str = "error") -> None:
        lines = [line for line in text.splitlines() if f": {kind}: {rule}: " in line]
        self.assertTrue(
            any(fragment in line for line in lines),
            f"no {kind} {rule} with {fragment!r} in:\n{text}",
        )


class CleanFixture(Base):
    def test_clean_fixture_passes(self) -> None:
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertNotIn(": error: ", text)
        self.assertIn("0 errors", text)

    def test_clean_fixture_warnings_are_only_advisory(self) -> None:
        code, text = self.check()
        self.assertEqual(code, 0, text)
        for line in text.splitlines():
            if ": warning: " in line:
                self.assertTrue(
                    "Content-Security-Policy" in line
                    or "only SearXNG sends it" in line
                    or "relies on the SearXNG limiter" in line,
                    line,
                )

    def test_strict_turns_warnings_into_failure(self) -> None:
        code, text = self.check("--strict")
        self.assertEqual(code, 1, text)


class SwitchAndCli(Base):
    def test_off_by_default(self) -> None:
        code, _, err = run(str(self.fx.dir), env_flag=None)
        self.assertEqual(code, 2)
        self.assertIn("off", err)

    def test_env_flag_other_value_is_off(self) -> None:
        code, _, _ = run(str(self.fx.dir), env_flag="yes")
        self.assertEqual(code, 2)

    def test_enable_option(self) -> None:
        code, _, _ = run("--enable", str(self.fx.dir), env_flag=None)
        self.assertEqual(code, 0)

    def test_help(self) -> None:
        code, out, _ = run("--help", env_flag=None)
        self.assertEqual(code, 0)
        self.assertIn("usage:", out)

    def test_unknown_option(self) -> None:
        code, _, err = run("--bogus", str(self.fx.dir))
        self.assertEqual(code, 2)
        self.assertIn("usage:", err)

    def test_two_folders(self) -> None:
        code, _, _ = run(str(self.fx.dir), str(self.fx.dir))
        self.assertEqual(code, 2)

    def test_missing_folder(self) -> None:
        code, _, err = run(str(self.fx.tmp / "does-not-exist"))
        self.assertEqual(code, 2)
        self.assertIn("not a folder", err)

    def test_file_instead_of_folder(self) -> None:
        code, _, _ = run(str(self.fx.path(SETTINGS)))
        self.assertEqual(code, 2)

    def test_path_traversal_is_refused(self) -> None:
        code, _, err = run(str(self.fx.dir / ".." / "searxng"))
        self.assertEqual(code, 2)
        self.assertIn("'..'", err)

    def test_folder_symlink_is_refused(self) -> None:
        link = self.fx.tmp / "linked"
        link.symlink_to(self.fx.dir)
        code, _, err = run(str(link))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_default_folder_is_the_repository(self) -> None:
        code, out, err = run()
        self.assertIn(code, (0, 1))
        self.assertIn("infra/searxng", out + err)


class QueryLogs(Base):
    def test_nginx_access_log_with_a_path(self) -> None:
        self.fx.replace(NGINX_SITE, "access_log off;", "access_log /var/log/nginx/search.log;")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "access_log is not off")

    def test_nginx_server_without_access_log_off(self) -> None:
        self.fx.replace(NGINX_SITE, "    access_log off;\n", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "no access_log off")

    def test_nginx_location_turns_access_log_on(self) -> None:
        self.fx.replace(
            NGINX_SITE,
            "        limit_conn vilna_searxng_conn 8;\n",
            "        limit_conn vilna_searxng_conn 8;\n        access_log /var/log/nginx/a.log;\n",
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "access_log is not off")

    def test_granian_access_log_on_in_compose(self) -> None:
        self.fx.replace(
            COMPOSE, 'GRANIAN_LOG_ACCESS_ENABLED: "false"', 'GRANIAN_LOG_ACCESS_ENABLED: "true"'
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "GRANIAN_LOG_ACCESS_ENABLED")

    def test_granian_access_log_not_set_in_compose_is_a_warning(self) -> None:
        self.fx.replace(COMPOSE, '      GRANIAN_LOG_ACCESS_ENABLED: "false"\n', "")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "query-log", "not set explicitly", kind="warning")

    def test_debug_on_in_settings(self) -> None:
        self.fx.replace(SETTINGS, "  debug: false", "  debug: true")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "general.debug is on")

    def test_debug_on_in_env_example(self) -> None:
        self.fx.replace(ENV_EXAMPLE, "# SEARXNG_DEBUG=false", "# SEARXNG_DEBUG=true")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "SEARXNG_DEBUG is on")

    def test_testers_unit_without_granian_off(self) -> None:
        self.fx.replace(TESTERS_UNIT, "-e GRANIAN_LOG_ACCESS_ENABLED=false", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "without GRANIAN_LOG_ACCESS_ENABLED=false")

    def test_testers_unit_continuation_lines_are_joined(self) -> None:
        # The flag sits on a continuation line of ExecStart in the real unit.
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertNotIn("GRANIAN_LOG_ACCESS_ENABLED", text)

    def test_caddy_site_log_directive(self) -> None:
        self.fx.replace(CADDY, "\t@tester {", "\tlog\n\t@tester {")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "Caddy access log on")

    def test_global_caddy_log_keeps_the_query(self) -> None:
        path = self.fx.tmp / "reports" / "deploy" / "Caddyfile"
        path.write_text(
            path.read_text(encoding="utf-8").replace("delete q", "delete other"), "utf-8"
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "query-log", "does not drop the search query")
        self.assertIn("reports/deploy/Caddyfile", text)


class RateLimit(Base):
    def test_settings_limiter_off(self) -> None:
        self.fx.replace(SETTINGS, "  limiter: true", "  limiter: false")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "server.limiter is not true")

    def test_settings_without_valkey(self) -> None:
        self.fx.replace(SETTINGS, "  url: valkey://valkey:6379/0", "  url: false")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "valkey.url is not set")

    def test_compose_turns_limiter_off(self) -> None:
        self.fx.replace(COMPOSE, 'SEARXNG_LIMITER: "true"', 'SEARXNG_LIMITER: "false"')
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "SEARXNG_LIMITER turns the limiter off")

    def test_nginx_location_without_limit_req(self) -> None:
        self.fx.replace(NGINX_SITE, "        limit_req zone=vilna_searxng burst=10 nodelay;\n", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "no limit_req")

    def test_nginx_zone_not_defined(self) -> None:
        self.fx.replace(NGINX_HTTP, "zone=vilna_searxng:10m", "zone=other_zone:10m")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "no limit_req_zone defines")

    def test_nginx_no_zone_at_all(self) -> None:
        self.fx.write(NGINX_HTTP, "# SPDX-License-Identifier: GPL-3.0-or-later\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "no limit_req_zone is defined")

    def test_nginx_zone_rate_malformed(self) -> None:
        self.fx.replace(NGINX_HTTP, "rate=2r/s", "rate=fast")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "not Nr/s or Nr/m")

    def test_limiter_trusts_a_private_range(self) -> None:
        self.fx.replace(
            LIMITER,
            "  '127.0.0.0/8',\n  '::1',\n]\n\n[botdetection.ip_limit]",
            "  '127.0.0.0/8',\n  '::1',\n  '10.0.0.0/8',\n]\n\n[botdetection.ip_limit]",
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "trusted_proxies has '10.0.0.0/8'")

    def test_pass_searxng_org_is_a_warning(self) -> None:
        self.fx.replace(LIMITER, "pass_searxng_org = false", "pass_searxng_org = true")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "rate-limit", "pass_searxng_org", kind="warning")

    def test_nginx_passes_client_forwarded_for(self) -> None:
        self.fx.replace(
            NGINX_SITE,
            "proxy_set_header X-Forwarded-For   $remote_addr;",
            "proxy_set_header X-Forwarded-For   $proxy_add_x_forwarded_for;",
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "client-supplied X-Forwarded-For")

    def _turn_testers_limiter_off(self) -> None:
        with self.fx.path(INSTALL).open("a", encoding="utf-8") as fh:
            fh.write(
                "sed -i 's/^\\( *limiter:\\) true/\\1 false/' "
                "/etc/vilna-searxng/config/settings.yml\n"
            )

    def test_testers_without_any_rate_limit(self) -> None:
        self._turn_testers_limiter_off()
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "rate-limit", "install.sh")

    def test_testers_caddy_rate_limit_counts(self) -> None:
        self._turn_testers_limiter_off()
        self.fx.replace(CADDY, "\t@tester {", "\trate_limit {\n\t}\n\t@tester {")
        code, text = self.check()
        self.assertEqual(code, 0, text)

    def test_testers_limiter_kept_without_caddy_limit_is_a_warning(self) -> None:
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "rate-limit", "relies on the SearXNG limiter", kind="warning")


class HeadersAndPrivacy(Base):
    def test_nginx_hsts_missing(self) -> None:
        self.fx.replace(
            NGINX_SITE, '    add_header Strict-Transport-Security "max-age=31536000" always;\n', ""
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "Strict-Transport-Security is not set")

    def test_nginx_hsts_too_short(self) -> None:
        self.fx.replace(NGINX_SITE, "max-age=31536000", "max-age=600")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "shorter than 180 days")

    def test_caddy_hsts_missing(self) -> None:
        self.fx.replace(CADDY, '\t\tStrict-Transport-Security "max-age=31536000"\n', "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "Strict-Transport-Security is not set")

    def test_nginx_server_tokens_missing(self) -> None:
        self.fx.replace(NGINX_SITE, "server_tokens off;", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "server_tokens off is missing")

    def test_caddy_server_header_not_removed(self) -> None:
        self.fx.replace(CADDY, "\t\t-Server\n", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "-Server is missing")

    def test_referrer_policy_missing_everywhere(self) -> None:
        self.fx.replace(SETTINGS, "    Referrer-Policy: no-referrer\n", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "referrer-policy: no-referrer is not set")

    def test_content_type_options_missing_everywhere(self) -> None:
        self.fx.replace(SETTINGS, "    X-Content-Type-Options: nosniff\n", "")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "x-content-type-options: nosniff is not set")

    def test_proxy_hides_a_searxng_header(self) -> None:
        self.fx.replace(
            NGINX_SITE,
            "        proxy_hide_header Server;\n",
            "        proxy_hide_header Server;\n        proxy_hide_header Referrer-Policy;\n",
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "headers", "referrer-policy: no-referrer is not set")

    def test_nginx_sets_headers_itself_no_warning(self) -> None:
        self.fx.replace(
            NGINX_SITE,
            "        proxy_hide_header Server;\n",
            "        proxy_hide_header Server;\n"
            '        add_header Referrer-Policy "no-referrer" always;\n'
            '        add_header X-Content-Type-Options "nosniff" always;\n',
        )
        code, text = self.check()
        self.assertEqual(code, 0, text)
        nginx_lines = [line for line in text.splitlines() if line.startswith("nginx/")]
        self.assertNotIn("only SearXNG sends it", "\n".join(nginx_lines))

    def test_autocomplete_on(self) -> None:
        self.fx.replace(SETTINGS, '  autocomplete: ""', '  autocomplete: "duckduckgo"')
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "privacy", "search.autocomplete")

    def test_favicon_resolver_on(self) -> None:
        self.fx.replace(SETTINGS, '  favicon_resolver: ""', '  favicon_resolver: "allesedv"')
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "privacy", "search.favicon_resolver")

    def test_self_info_plugin_on(self) -> None:
        text = self.fx.read(SETTINGS)
        head, tail = text.split("searx.plugins.self_info.SXNGPlugin:", 1)
        self.fx.write(
            SETTINGS,
            head
            + "searx.plugins.self_info.SXNGPlugin:"
            + tail.replace("active: false", "active: true", 1),
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "privacy", "self_info")

    def test_caddy_forwards_client_address(self) -> None:
        self.fx.replace(
            CADDY, "header_up X-Forwarded-For 127.0.0.1", "header_up X-Forwarded-For {remote_host}"
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "privacy", "X-Forwarded-For passes the client address")


class Secrets(Base):
    def test_settings_secret_key_literal(self) -> None:
        self.fx.replace(
            SETTINGS, 'secret_key: "replace-on-the-host"', f'secret_key: "{HEX_SECRET}"'
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "server.secret_key is not a placeholder (32 characters)")
        self.assertNotIn(HEX_SECRET, text)

    def test_env_example_secret_filled(self) -> None:
        self.fx.replace(ENV_EXAMPLE, "# SEARXNG_SECRET=\n", f"SEARXNG_SECRET={HEX_SECRET}\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "SEARXNG_SECRET has a value (32 characters)")
        self.assertNotIn(HEX_SECRET, text)

    def test_password_hash_in_a_template(self) -> None:
        with self.fx.path(CADDY).open("a", encoding="utf-8") as fh:
            fh.write(f"# tester-1 {BCRYPT_HASH}\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "password hash")
        self.assertNotIn(BCRYPT_HASH, text)

    def test_private_key_block(self) -> None:
        with self.fx.path(NGINX_SITE).open("a", encoding="utf-8") as fh:
            fh.write(f"# {PRIVATE_KEY_LINE}\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "private key block")

    def test_password_in_valkey_url(self) -> None:
        self.fx.replace(SETTINGS, "valkey://valkey:6379/0", f"valkey://:{HEX_SECRET}@valkey:6379/0")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "inside a Valkey/Redis address")
        self.assertNotIn(HEX_SECRET, text)

    def test_caddy_inline_basic_auth(self) -> None:
        self.fx.replace(
            CADDY,
            "\t@tester {",
            f"\tbasicauth {{\n\t\ttester-1 {BCRYPT_HASH}\n\t}}\n\t@tester {{",
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "written inline")

    def test_caddy_inline_authorization_header(self) -> None:
        login = "".join(("dGVzdGVy", "OnBhc3M="))
        self.fx.replace(
            CADDY,
            "import /etc/caddy/searxng-testers",
            f'header Authorization "Basic {login}"',
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "written inline")
        self.assertNotIn(login, text)

    def test_caddy_proxy_outside_the_password_is_reported(self) -> None:
        self.fx.replace(
            CADDY, "\thandle {\n", "\thandle /open {\n\t\treverse_proxy 127.0.0.1:8095\n\t}\n\thandle {\n"
        )
        code, text = self.check()
        self.assertFinding(text, "exposure", "asks for no password", kind="warning")

    def test_install_script_literal_secret(self) -> None:
        with self.fx.path(INSTALL).open("a", encoding="utf-8") as fh:
            fh.write(f"SEARXNG_SECRET={HEX_SECRET}\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "SEARXNG_SECRET is a literal")

    def test_local_env_file_is_a_warning(self) -> None:
        self.fx.write(".env", "SEARXNG_SECRET=\n")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "secret", ".env", kind="warning")


class TrackedSecretFiles(Base):
    git = True

    def test_tracked_env_file_is_an_error(self) -> None:
        self.fx.write(".env", "SEARXNG_SECRET=\n")
        subprocess.run(["git", "add", "-f", "infra/searxng/.env"], cwd=self.fx.tmp, check=True)
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "secret", "tracked by git")

    def test_untracked_key_file_is_a_warning(self) -> None:
        self.fx.write("nginx/search.example.invalid.key", "not a key\n")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "secret", "lies in the folder", kind="warning")


class Exposure(Base):
    def test_core_port_on_all_interfaces(self) -> None:
        self.fx.replace(COMPOSE, '"127.0.0.1:8080:8080"', '"8080:8080"')
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "exposure", "outside the loopback address")

    def test_valkey_port_published(self) -> None:
        self.fx.replace(
            COMPOSE,
            '    # No "ports:" on purpose: only the compose network may connect.\n',
            '    ports:\n      - "127.0.0.1:6379:6379"\n',
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "exposure", "Valkey/Redis service publishes a port")

    def test_testers_unit_port_on_all_interfaces(self) -> None:
        self.fx.replace(TESTERS_UNIT, "-p 127.0.0.1:8095:8080", "-p 8095:8080")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "exposure", "outside the loopback address")

    def test_metrics_on(self) -> None:
        self.fx.replace(SETTINGS, "  enable_metrics: false", "  enable_metrics: true")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "exposure", "enable_metrics is on")

    def test_metrics_location_open_is_a_warning(self) -> None:
        self.fx.replace(NGINX_SITE, "    location = /metrics {\n        return 404;\n    }\n", "")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "exposure", "/metrics is not closed", kind="warning")

    def test_site_open_to_everyone_is_a_warning(self) -> None:
        self.fx.replace(NGINX_SITE, "        return 403;\n", "")
        code, text = self.check()
        self.assertEqual(code, 0, text)
        self.assertFinding(text, "exposure", "neither refuses untrusted clients", kind="warning")


class BadInput(Base):
    def test_missing_required_template(self) -> None:
        self.fx.path(LIMITER).unlink()
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "missing", "required template is missing")

    def test_yaml_syntax_error(self) -> None:
        self.fx.replace(SETTINGS, "  limiter: true", "  limiter true")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "not a 'key: value' line")

    def test_yaml_duplicate_key(self) -> None:
        self.fx.replace(SETTINGS, "  limiter: true", "  limiter: true\n  limiter: false")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "duplicate key limiter")

    def test_yaml_tab_indentation(self) -> None:
        self.fx.replace(SETTINGS, "  limiter: true", "\tlimiter: true")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "tab in the indentation")

    def test_yaml_anchor_refused(self) -> None:
        self.fx.replace(SETTINGS, '  instance_name: "Vilna search"', "  instance_name: &name x")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "anchors")

    def test_deeply_nested_yaml(self) -> None:
        deep = "".join("  " * i + f"k{i}:\n" for i in range(40))
        self.fx.write(
            SETTINGS,
            self.fx.read(SETTINGS)
            + "deep:\n"
            + "".join("  " + line for line in deep.splitlines(keepends=True)),
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "nested deeper than 16 levels")

    def test_broken_toml(self) -> None:
        self.fx.write(LIMITER, self.fx.read(LIMITER) + "\n[unclosed\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "cannot read TOML")

    def test_nginx_unbalanced_braces(self) -> None:
        self.fx.write(NGINX_SITE, self.fx.read(NGINX_SITE) + "}\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "unbalanced '}'")

    def test_nginx_missing_semicolon(self) -> None:
        self.fx.replace(
            NGINX_SITE,
            "        proxy_hide_header Server;\n",
            "        proxy_hide_header Server\n",
        )
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "missing ';'")

    def test_caddy_unbalanced_braces(self) -> None:
        self.fx.write(CADDY, self.fx.read(CADDY) + "}\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "unbalanced '}'")

    def test_deeply_nested_nginx(self) -> None:
        nested = "location /a {\n" * 20 + "return 404;\n" + "}\n" * 20
        self.fx.write(NGINX_SITE, self.fx.read(NGINX_SITE) + nested)
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "syntax", "nested deeper than 16 levels")

    def test_oversized_file(self) -> None:
        self.fx.write(
            SETTINGS, self.fx.read(SETTINGS) + "# " + "x" * (cs.MAX_FILE_BYTES + 1) + "\n"
        )
        code, text = self.check()
        self.assertEqual(code, 2, text)
        self.assertIn("larger than", text)

    def test_too_many_lines(self) -> None:
        self.fx.write(NGINX_HTTP, "# line\n" * (cs.MAX_LINES + 1))
        code, text = self.check()
        self.assertEqual(code, 2, text)
        self.assertIn("more than", text)

    def test_too_many_files(self) -> None:
        for i in range(cs.MAX_FILES + 1):
            self.fx.write(f"extra-{i}.txt", "x\n")
        code, text = self.check()
        self.assertEqual(code, 2, text)
        self.assertIn("entries", text)

    def test_not_utf8(self) -> None:
        self.fx.path(ENV_EXAMPLE).write_bytes(b"# \xff\xfe\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "encoding", "not valid UTF-8")

    def test_nul_byte(self) -> None:
        self.fx.path(ENV_EXAMPLE).write_bytes(b"# a\0b\n")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "binary", "NUL byte")

    def test_file_symlink_is_not_followed(self) -> None:
        target = self.fx.tmp / "outside.yml"
        target.write_text(
            self.fx.read(SETTINGS).replace("  limiter: true", "  limiter: false"), "utf-8"
        )
        self.fx.path(SETTINGS).unlink()
        self.fx.path(SETTINGS).symlink_to(target)
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "symlink", "not followed")
        self.assertNotIn("server.limiter is not true", text)

    def test_directory_symlink_is_not_followed(self) -> None:
        outside = self.fx.tmp / "outside-nginx"
        shutil.copytree(self.fx.dir / "nginx", outside)
        shutil.rmtree(self.fx.dir / "nginx")
        (self.fx.dir / "nginx").symlink_to(outside)
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "symlink", "not followed")

    def test_fifo_is_not_read(self) -> None:
        os.mkfifo(self.fx.dir / "pipe")
        code, text = self.check()
        self.assertEqual(code, 1, text)
        self.assertFinding(text, "not-a-file", "not a regular file")


class Parsers(unittest.TestCase):
    def test_yaml_lists_of_mappings(self) -> None:
        doc = cs.parse_yaml("engines:\n  - name: a\n    disabled: false\n  - name: b\n")
        items = cs.yget(doc, "engines")
        assert items is not None and isinstance(items.value, list)
        self.assertEqual(len(items.value), 2)
        self.assertEqual(cs.yval(items.value[0], "name"), "a")
        self.assertIs(cs.yval(items.value[0], "disabled"), False)

    def test_yaml_comments_and_quotes(self) -> None:
        doc = cs.parse_yaml("a: \"x # not a comment\" # comment\nb: ''\n")
        self.assertEqual(cs.yval(doc, "a"), "x # not a comment")
        self.assertEqual(cs.yval(doc, "b"), "")

    def test_nginx_quoted_semicolon(self) -> None:
        root = cs.parse_nginx('server {\n  add_header X "a;b";\n}\n')
        server = next(root.blocks("server"))
        self.assertEqual(next(server.directives("add_header")).args, ["X", "a;b"])

    def test_caddy_paths(self) -> None:
        lines = cs.parse_caddy("a.example {\n header {\n  -Server\n }\n}\n")
        self.assertEqual(lines[-1].path, ("a.example", "header"))

    def test_placeholders(self) -> None:
        for value in ("", "replace-on-the-host", "$" + "{SEARXNG_SECRET}", "<secret>"):
            self.assertTrue(cs.is_placeholder(value), value)
        self.assertFalse(cs.is_placeholder(HEX_SECRET))

    def test_loopback(self) -> None:
        for value in ("127.0.0.1", "127.0.0.0/8", "::1", "[::1]"):
            self.assertTrue(cs.is_loopback(value), value)
        for value in ("10.0.0.0/8", "0.0.0.0", "{remote_host}", "$remote_addr"):
            self.assertFalse(cs.is_loopback(value), value)


class RealRepository(unittest.TestCase):
    """The real infra/searxng of this checkout, read only."""

    def test_real_folder_is_checked_without_input_errors(self) -> None:
        code, out, err = run()
        self.assertIn(code, (0, 1), out + err)
        self.assertNotIn("cannot check", err)
        self.assertNotIn("syntax", err)
        self.assertIn("files checked", out)

    def test_real_folder_findings_are_reported_not_hidden(self) -> None:
        # Findings are listed, and the exit code follows them. The delivery notes
        # which findings origin/main has today.
        code, out, err = run()
        errors = [line for line in err.splitlines() if ": error: " in line]
        self.assertEqual(code, 1 if errors else 0)

    def test_existing_template_tests_still_pass(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "infra/searxng/tests"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()
