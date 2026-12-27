#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_security_txt.py (unittest, standard library only).

All names, domains and addresses are invented (example.test and friends).
No network, no root, no writes outside a temporary directory.
"""

from __future__ import annotations

import contextlib
import io
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_security_txt as cst  # noqa: E402

TOOL = str(Path(__file__).resolve().parent / "check_security_txt.py")
NOW = "2026-12-25"

GOOD_TXT = (
    "# Invented security.txt for tests.\n"
    "Contact: https://git.example.test/acme/os/security/advisories/new\n"
    "Contact: mailto:security@example.test\n"
    "Expires: 2027-06-01T00:00:00Z\n"
    "Preferred-Languages: uk, en, es\n"
    "Canonical: https://acme.example.test/.well-known/security.txt\n"
    "Policy: https://git.example.test/acme/os/blob/main/SECURITY.md\n"
)
GOOD_MD = (
    "# Security\n"
    "\n"
    "Report privately through [advisories]"
    "(https://git.example.test/acme/os/security/advisories/new) or write to "
    "[security@example.test](mailto:security@example.test). "
    "We reply in Ukrainian, English or Spanish.\n"
    "\n"
    "Мови: українська, англійська, іспанська.\n"
    "\n"
    "We do not offer encrypted email (OpenPGP) yet.\n"
)


def signed(body: str, crlf: bool = False) -> str:
    nl = "\r\n" if crlf else "\n"
    lines = [
        "-----BEGIN PGP SIGNED MESSAGE-----",
        "Hash: SHA256",
        "",
        *body.rstrip("\n").split("\n"),
        "-----BEGIN PGP SIGNATURE-----",
        "Version: GnuPG v2.2",
        "",
        "iQIzBAEBCgAdFiEEAAAA",
        "=abcd",
        "-----END PGP SIGNATURE-----",
        "",
    ]
    return nl.join(lines)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.txt = self.root / "security.txt"
        self.md = self.root / "SECURITY.md"
        self.write(self.txt, GOOD_TXT)
        self.write(self.md, GOOD_MD)

    @staticmethod
    def write(path: Path, text: str | bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8", newline="")

    def run_tool(self, *extra: str, env: dict[str, str] | None = None, enable: bool = True):
        argv = ["--security-txt", str(self.txt), "--security-md", str(self.md), "--now", NOW]
        if enable:
            argv.insert(0, "--enable")
        argv += list(extra)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cst.main(argv, env={} if env is None else env)
        return code, out.getvalue(), err.getvalue()

    def assertFinding(self, err: str, text: str) -> None:
        self.assertIn(text, err)

    def with_txt(self, text: str | bytes, *extra: str):
        self.write(self.txt, text)
        return self.run_tool(*extra)


class SwitchAndArguments(Base):
    def test_off_by_default(self) -> None:
        code, _, err = self.run_tool(enable=False)
        self.assertEqual(code, 2)
        self.assertIn("off", err)

    def test_env_flag_enables(self) -> None:
        for value in ("1", "true", "YES", "on"):
            with self.subTest(value=value):
                code, _, _ = self.run_tool(enable=False, env={"VILNA_CHECK_SECURITY_TXT": value})
                self.assertEqual(code, 0)

    def test_env_flag_other_values_keep_it_off(self) -> None:
        for value in ("", "0", "off", "no", "false", "maybe"):
            with self.subTest(value=value):
                code, _, _ = self.run_tool(enable=False, env={"VILNA_CHECK_SECURITY_TXT": value})
                self.assertEqual(code, 2)

    def test_help_works_when_off(self) -> None:
        code, out, _ = self.run_tool("--help", enable=False)
        self.assertEqual(code, 0)
        self.assertIn("--security-txt", out)

    def test_unknown_option(self) -> None:
        code, _, _ = self.run_tool("--nope")
        self.assertEqual(code, 2)

    def test_bad_now(self) -> None:
        for value in ("yesterday", "2026-13-01", "2026-12-25 10:00", "2026-12-25T10:00:00"):
            with self.subTest(value=value):
                code, _, err = self.run_tool("--now", value)
                self.assertEqual(code, 2)
                self.assertIn("--now", err)

    def test_bad_warn_days(self) -> None:
        for value in ("-1", "x", "99999"):
            with self.subTest(value=value):
                code, _, _ = self.run_tool("--warn-days", value)
                self.assertEqual(code, 2)

    def test_bad_max_bytes(self) -> None:
        for value in ("0", "-5", "big"):
            with self.subTest(value=value):
                code, _, _ = self.run_tool("--max-bytes", value)
                self.assertEqual(code, 2)

    def test_root_not_a_directory(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cst.main(["--enable", "--root", str(self.txt)], env={})
        self.assertEqual(code, 2)

    def test_subprocess_exit_codes(self) -> None:
        base = [
            sys.executable,
            TOOL,
            "--security-txt",
            str(self.txt),
            "--security-md",
            str(self.md),
        ]
        env = dict(os.environ)
        env.pop("VILNA_CHECK_SECURITY_TXT", None)
        off = subprocess.run(base, capture_output=True, text=True, env=env, check=False)
        self.assertEqual(off.returncode, 2)
        ok = subprocess.run(
            [*base, "--enable", "--now", NOW], capture_output=True, text=True, env=env, check=False
        )
        self.assertEqual(ok.returncode, 0, ok.stderr)
        env["VILNA_CHECK_SECURITY_TXT"] = "1"
        on = subprocess.run(
            [*base, "--now", NOW], capture_output=True, text=True, env=env, check=False
        )
        self.assertEqual(on.returncode, 0, on.stderr)


class GoodFiles(Base):
    def test_good_pair_passes(self) -> None:
        code, out, err = self.run_tool()
        self.assertEqual(code, 0, err)
        self.assertEqual(err, "")
        self.assertIn("0 errors, 0 warnings", out)

    def test_crlf_and_comments_and_blank_lines(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("\n", "\r\n") + "\r\n# tail\r\n")
        self.assertEqual(code, 0, err)

    def test_field_names_are_case_insensitive(self) -> None:
        text = GOOD_TXT.replace("Contact:", "CONTACT:").replace("Expires:", "expires:")
        code, _, err = self.with_txt(text)
        self.assertEqual(code, 0, err)

    def test_report_lists_fields(self) -> None:
        code, out, _ = self.run_tool("--report")
        self.assertEqual(code, 0)
        self.assertIn("contact: 2", out)

    def test_repo_defaults_are_under_site_public(self) -> None:
        self.assertEqual(cst.DEFAULT_TXT, ("site", "public", ".well-known", "security.txt"))


class RootDiscovery(Base):
    def make_repo(self) -> Path:
        repo = self.root / "repo"
        self.write(repo / "site" / "public" / ".well-known" / "security.txt", GOOD_TXT)
        self.write(repo / "SECURITY.md", GOOD_MD)
        return repo

    def call(self, repo: Path, *extra: str):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cst.main(["--enable", "--root", str(repo), "--now", NOW, *extra], env={})
        return code, out.getvalue(), err.getvalue()

    def test_root_finds_site_files(self) -> None:
        code, _, err = self.call(self.make_repo())
        self.assertEqual(code, 0, err)

    def test_missing_security_txt_is_a_finding(self) -> None:
        repo = self.make_repo()
        (repo / "site" / "public" / ".well-known" / "security.txt").unlink()
        code, _, err = self.call(repo)
        self.assertEqual(code, 1)
        self.assertIn("security.txt is missing", err)

    def test_missing_security_md_is_an_input_error(self) -> None:
        repo = self.make_repo()
        (repo / "SECURITY.md").unlink()
        code, _, err = self.call(repo)
        self.assertEqual(code, 2)
        self.assertIn("missing", err)

    def test_legacy_top_level_file_is_noticed_not_read(self) -> None:
        repo = self.make_repo()
        legacy = repo / "site" / "public" / "security.txt"
        os.mkfifo(legacy)
        code, _, err = self.call(repo)
        self.assertEqual(code, 0, err)
        self.assertIn("legacy security.txt", err)


class HostileInput(Base):
    def test_symlink_refused(self) -> None:
        real = self.root / "real.txt"
        self.write(real, GOOD_TXT)
        self.txt.unlink()
        self.txt.symlink_to(real)
        code, _, err = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_security_md_symlink_refused(self) -> None:
        real = self.root / "real.md"
        self.write(real, GOOD_MD)
        self.md.unlink()
        self.md.symlink_to(real)
        code, _, err = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_fifo_refused_without_blocking(self) -> None:
        self.txt.unlink()
        os.mkfifo(self.txt)
        proc = subprocess.run(
            [
                sys.executable,
                TOOL,
                "--enable",
                "--security-txt",
                str(self.txt),
                "--security-md",
                str(self.md),
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("not a regular file", proc.stderr)

    def test_directory_refused(self) -> None:
        self.txt.unlink()
        self.txt.mkdir()
        code, _, err = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("directory", err)

    def test_socket_refused(self) -> None:
        self.txt.unlink()
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(sock.close)
        sock.bind(str(self.txt))
        code, _, err = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_device_refused(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cst.main(
                ["--enable", "--security-txt", "/dev/zero", "--security-md", str(self.md)], env={}
            )
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err.getvalue())

    def test_invalid_utf8(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.encode() + b"\xff\xfe\n")
        self.assertEqual(code, 2)
        self.assertIn("not UTF-8", err)

    def test_nul_byte(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.encode() + b"\x00\n")
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)

    def test_too_large(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "# " + "x" * 5000 + "\n", "--max-bytes", "1000")
        self.assertEqual(code, 2)
        self.assertIn("larger than", err)

    def test_too_many_lines(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "# c\n" * (cst.MAX_LINES + 1))
        self.assertEqual(code, 2)
        self.assertIn("more than", err)

    def test_too_long_line(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "# " + "x" * (cst.MAX_LINE_CHARS + 1) + "\n")
        self.assertEqual(code, 2)
        self.assertIn("longer than", err)

    def test_bidi_override_is_an_error_and_not_echoed(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("# Invented", "# \u202eInvented"))
        self.assertEqual(code, 1)
        self.assertIn("U+202E", err)
        self.assertNotIn("\u202e", err)

    def test_invisible_and_control_characters(self) -> None:
        for ch, name in (("\u200b", "U+200B"), ("\x1b", "U+001B"), ("\x07", "U+0007")):
            with self.subTest(name=name):
                code, _, err = self.with_txt(GOOD_TXT.replace("uk, en", "uk," + ch + " en"))
                self.assertEqual(code, 1)
                self.assertIn(name, err)

    def test_byte_order_mark_warns(self) -> None:
        code, _, err = self.with_txt("\ufeff" + GOOD_TXT)
        self.assertEqual(code, 0, err)
        self.assertIn("byte order mark", err)

    def test_bare_carriage_return(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("uk, en", "uk,\ren"))
        self.assertEqual(code, 1)
        self.assertIn("carriage return", err)


class Format(Base):
    def test_missing_contact(self) -> None:
        text = "\n".join(line for line in GOOD_TXT.split("\n") if not line.startswith("Contact"))
        code, _, err = self.with_txt(text)
        self.assertEqual(code, 1)
        self.assertIn("no Contact", err)

    def test_missing_expires(self) -> None:
        text = "\n".join(line for line in GOOD_TXT.split("\n") if not line.startswith("Expires"))
        code, _, err = self.with_txt(text)
        self.assertEqual(code, 1)
        self.assertIn("no Expires", err)

    def test_duplicate_expires(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "Expires: 2027-05-01T00:00:00Z\n")
        self.assertEqual(code, 1)
        self.assertIn("appears 2 times", err)

    def test_duplicate_preferred_languages(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "Preferred-Languages: en\n")
        self.assertEqual(code, 1)
        self.assertIn("preferred-languages: appears 2 times", err)

    def test_line_without_colon(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "just some text\n")
        self.assertEqual(code, 1)
        self.assertIn("not a field", err)

    def test_no_space_after_colon(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("Policy: ", "Policy:"))
        self.assertEqual(code, 1)
        self.assertIn("no space after the colon", err)

    def test_empty_value(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "Hiring: \n")
        self.assertEqual(code, 1)
        self.assertIn("empty value", err)

    def test_leading_space(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("Policy:", " Policy:"))
        self.assertEqual(code, 1)
        self.assertIn("starts with white space", err)

    def test_unknown_field_warns(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "Csaf: https://acme.example.test/csaf.json\n")
        self.assertEqual(code, 0, err)
        self.assertIn("unknown field", err)
        code, _, _ = self.run_tool("--strict")
        self.assertEqual(code, 1)

    def test_duplicate_contact_warns(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "Contact: MAILTO:Security@example.test\n")
        self.assertEqual(code, 0, err)
        self.assertIn("listed twice", err)


class Contacts(Base):
    def replace_contacts(self, *contacts: str) -> str:
        lines = [line for line in GOOD_TXT.split("\n") if not line.startswith("Contact")]
        return "\n".join(["Contact: " + c for c in contacts] + lines)

    def test_bare_email_is_not_a_uri(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("security@example.test"))
        self.assertEqual(code, 1)
        self.assertIn("not a URI", err)

    def test_http_contact(self) -> None:
        code, _, err = self.with_txt(
            self.replace_contacts("http://git.example.test/acme/os/security/advisories/new")
        )
        self.assertEqual(code, 1)
        self.assertIn("http:", err)

    def test_javascript_contact(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("javascript:alert(1)"))
        self.assertEqual(code, 1)
        self.assertIn("unsupported scheme", err)

    def test_bad_mailto(self) -> None:
        for value in ("mailto:nobody", "mailto:@example.test", "mailto:a b@example.test"):
            with self.subTest(value=value):
                code, _, err = self.with_txt(self.replace_contacts(value))
                self.assertEqual(code, 1)

    def test_tel_contact_valid_but_not_in_md(self) -> None:
        code, _, err = self.with_txt(
            self.replace_contacts("mailto:security@example.test", "tel:+12025550100")
        )
        self.assertEqual(code, 1)
        self.assertIn("is not named in", err)
        self.assertNotIn("not a valid tel", err)

    def test_bad_tel(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("tel:call-me"))
        self.assertEqual(code, 1)
        self.assertIn("not a valid tel", err)

    def test_percent_encoded_mailto_matches(self) -> None:
        code, _, err = self.with_txt(
            self.replace_contacts("mailto:security%40example.test"),
        )
        self.assertEqual(code, 0, err)

    def test_https_without_host(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("https:///path"))
        self.assertEqual(code, 1)
        self.assertIn("no host", err)

    def test_contact_with_userinfo(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("https://user@acme.example.test/r"))
        self.assertEqual(code, 1)
        self.assertIn("user information", err)

    def test_contact_not_in_security_md(self) -> None:
        code, _, err = self.with_txt(
            self.replace_contacts(
                "https://git.example.test/acme/os/security/advisories/new",
                "mailto:other@example.test",
            )
        )
        self.assertEqual(code, 1)
        self.assertIn("mailto:other@example.test", err)

    def test_no_contact_matches(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("mailto:other@example.test"))
        self.assertEqual(code, 1)
        self.assertIn("no valid Contact", err)

    def test_md_email_missing_from_txt_warns(self) -> None:
        code, _, err = self.with_txt(
            self.replace_contacts("https://git.example.test/acme/os/security/advisories/new")
        )
        self.assertEqual(code, 0, err)
        self.assertIn("names mailto:security@example.test", err)
        code, _, _ = self.run_tool("--strict")
        self.assertEqual(code, 1)

    def test_md_advisory_missing_from_txt_warns(self) -> None:
        code, _, err = self.with_txt(self.replace_contacts("mailto:security@example.test"))
        self.assertEqual(code, 0, err)
        self.assertIn("security/advisories/new, which is not a Contact", err)

    def test_document_links_in_md_are_not_contacts(self) -> None:
        self.write(
            self.md, GOOD_MD + "\nSee [releases](https://git.example.test/acme/os/releases).\n"
        )
        code, _, err = self.run_tool()
        self.assertEqual(code, 0, err)


class Expires(Base):
    def with_expires(self, value: str, *extra: str):
        text = "\n".join(
            ("Expires: " + value) if line.startswith("Expires") else line
            for line in GOOD_TXT.split("\n")
        )
        return self.with_txt(text, *extra)

    def test_expired(self) -> None:
        code, _, err = self.with_expires("2026-12-01T00:00:00Z")
        self.assertEqual(code, 1)
        self.assertIn("has passed", err)

    def test_exactly_now_is_expired(self) -> None:
        code, _, err = self.with_expires("2026-12-25T00:00:00Z")
        self.assertEqual(code, 1)
        self.assertIn("has passed", err)

    def test_warn_window(self) -> None:
        code, _, err = self.with_expires("2027-01-10T00:00:00Z")
        self.assertEqual(code, 0, err)
        self.assertIn("warning window", err)
        code, _, err = self.with_expires("2027-01-10T00:00:00Z", "--warn-days", "5")
        self.assertEqual(code, 0, err)
        self.assertNotIn("warning window", err)

    def test_more_than_a_year_warns(self) -> None:
        code, _, err = self.with_expires("2028-06-01T00:00:00Z")
        self.assertEqual(code, 0, err)
        self.assertIn("more than a year", err)

    def test_offset_is_applied(self) -> None:
        # 2026-12-25T01:00:00+02:00 is 2026-12-24T23:00Z, before --now.
        code, _, err = self.with_expires("2026-12-25T01:00:00+02:00")
        self.assertEqual(code, 1)
        self.assertIn("has passed", err)
        code, _, err = self.with_expires("2026-12-25T03:00:00+02:00")
        self.assertEqual(code, 0, err)

    def test_lowercase_t_and_z_and_fraction(self) -> None:
        code, _, err = self.with_expires("2027-06-01t00:00:00.123z")
        self.assertEqual(code, 0, err)

    def test_bad_dates(self) -> None:
        for value in (
            "2027-06-01",
            "2027-06-01T00:00:00",
            "2027-02-30T00:00:00Z",
            "2027-06-01T24:00:00Z",
            "June 1 2027",
            "2027-06-01T00:00:00+25:00",
        ):
            with self.subTest(value=value):
                code, _, err = self.with_expires(value)
                self.assertEqual(code, 1)
                self.assertIn("not an RFC 3339", err)

    def test_now_with_offset(self) -> None:
        code, _, err = self.with_expires(
            "2027-06-01T00:00:00Z", "--now", "2027-06-01T03:00:00+02:00"
        )
        self.assertEqual(code, 1)


class OtherFields(Base):
    def test_canonical_http(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("Canonical: https://", "Canonical: http://"))
        self.assertEqual(code, 1)
        self.assertIn("Canonical", err)

    def test_canonical_wrong_path_warns(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("/.well-known/security.txt", "/security.txt"))
        self.assertEqual(code, 0, err)
        self.assertIn("does not end with /.well-known/security.txt", err)

    def test_canonical_with_fragment(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("security.txt\n", "security.txt#x\n"))
        self.assertEqual(code, 1)
        self.assertIn("query or fragment", err)

    def test_policy_missing_warns(self) -> None:
        text = "\n".join(line for line in GOOD_TXT.split("\n") if not line.startswith("Policy"))
        code, _, err = self.with_txt(text)
        self.assertEqual(code, 0, err)
        self.assertIn("no Policy", err)

    def test_policy_elsewhere_is_an_error(self) -> None:
        code, _, err = self.with_txt(
            GOOD_TXT.replace("blob/main/SECURITY.md", "blob/main/README.md")
        )
        self.assertEqual(code, 1)
        self.assertIn("does not point at", err)

    def test_policy_not_https(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("Policy: https", "Policy: ftp"))
        self.assertEqual(code, 1)
        self.assertIn("Policy", err)

    def test_languages_not_offered(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("uk, en, es", "uk, en, es, de"))
        self.assertEqual(code, 1)
        self.assertIn("names 'de'", err)

    def test_languages_md_offers_more_warns(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("uk, en, es", "uk, en"))
        self.assertEqual(code, 0, err)
        self.assertIn("offers es", err)

    def test_language_region_subtag_uses_primary(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT.replace("uk, en, es", "uk-UA, en-GB, es-ES"))
        self.assertEqual(code, 0, err)

    def test_bad_language_list(self) -> None:
        for value in ("en,,es", "english language", "en; es", "e"):
            with self.subTest(value=value):
                code, _, err = self.with_txt(GOOD_TXT.replace("uk, en, es", value))
                self.assertEqual(code, 1)
                self.assertIn("language tags", err)

    def test_encryption_uri_conflicts_with_no_pgp_statement(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + "Encryption: https://acme.example.test/pgp.txt\n")
        self.assertEqual(code, 1)
        self.assertIn("not offered", err)

    def test_encryption_ok_when_md_does_not_refuse_pgp(self) -> None:
        self.write(self.md, GOOD_MD.replace("We do not offer encrypted email (OpenPGP) yet.\n", ""))
        code, _, err = self.with_txt(
            GOOD_TXT + "Encryption: openpgp4fpr:0123456789abcdef0123456789abcdef01234567\n"
        )
        self.assertEqual(code, 0, err)

    def test_encryption_key_itself_refused(self) -> None:
        self.write(self.md, GOOD_MD.replace("We do not offer encrypted email (OpenPGP) yet.\n", ""))
        code, _, err = self.with_txt(
            GOOD_TXT + "Encryption: -----BEGIN PGP PUBLIC KEY BLOCK-----\n"
        )
        self.assertEqual(code, 1)
        self.assertIn("not the key itself", err)

    def test_encryption_bad_fingerprint(self) -> None:
        self.write(self.md, GOOD_MD.replace("We do not offer encrypted email (OpenPGP) yet.\n", ""))
        code, _, err = self.with_txt(GOOD_TXT + "Encryption: openpgp4fpr:1234\n")
        self.assertEqual(code, 1)
        self.assertIn("fingerprint", err)

    def test_encryption_dns(self) -> None:
        self.write(self.md, GOOD_MD.replace("We do not offer encrypted email (OpenPGP) yet.\n", ""))
        code, _, err = self.with_txt(
            GOOD_TXT + "Encryption: dns:abc._openpgpkey.example.test?type=OPENPGPKEY\n"
        )
        self.assertEqual(code, 0, err)

    def test_ukrainian_no_pgp_statement(self) -> None:
        self.write(
            self.md,
            GOOD_MD.replace(
                "We do not offer encrypted email (OpenPGP) yet.",
                "Шифрування пошти (OpenPGP) ми поки не пропонуємо.",
            ),
        )
        code, _, err = self.with_txt(GOOD_TXT + "Encryption: https://acme.example.test/pgp.txt\n")
        self.assertEqual(code, 1)
        self.assertIn("not offered", err)


class Clearsign(Base):
    def test_signed_good(self) -> None:
        code, out, err = self.with_txt(signed(GOOD_TXT), "--report")
        self.assertEqual(code, 0, err)
        self.assertIn("not verified", out)

    def test_signed_crlf(self) -> None:
        code, _, err = self.with_txt(signed(GOOD_TXT, crlf=True))
        self.assertEqual(code, 0, err)

    def test_signed_dash_escaped_comment(self) -> None:
        body = GOOD_TXT.replace("# Invented", "- # dashed comment")
        code, _, err = self.with_txt(signed(body))
        self.assertEqual(code, 0, err)

    def test_signed_finds_expired(self) -> None:
        code, _, err = self.with_txt(signed(GOOD_TXT.replace("2027-06-01", "2026-01-01")))
        self.assertEqual(code, 1)
        self.assertIn("has passed", err)

    def test_missing_hash_header(self) -> None:
        code, _, err = self.with_txt(signed(GOOD_TXT).replace("Hash: SHA256\n", ""))
        self.assertEqual(code, 1)
        self.assertIn("no Hash header", err)

    def test_missing_signature_block(self) -> None:
        text = signed(GOOD_TXT)
        text = text[: text.index("-----BEGIN PGP SIGNATURE-----")]
        code, _, err = self.with_txt(text)
        self.assertEqual(code, 1)
        self.assertIn("no signature block", err)

    def test_unclosed_signature(self) -> None:
        code, _, err = self.with_txt(signed(GOOD_TXT).replace("-----END PGP SIGNATURE-----\n", ""))
        self.assertEqual(code, 1)
        self.assertIn("not closed", err)

    def test_text_after_signature(self) -> None:
        code, _, err = self.with_txt(signed(GOOD_TXT) + "Contact: mailto:evil@example.test\n")
        self.assertEqual(code, 1)
        self.assertIn("after the end of the signature", err)

    def test_bad_base64(self) -> None:
        code, _, err = self.with_txt(signed(GOOD_TXT).replace("=abcd", "=ab*d"))
        self.assertEqual(code, 1)
        self.assertIn("not base64", err)

    def test_marker_not_at_start(self) -> None:
        code, _, err = self.with_txt(GOOD_TXT + signed(GOOD_TXT))
        self.assertEqual(code, 1)
        self.assertIn("not at the start", err)


class NoWritesNoNetwork(Base):
    def test_nothing_written_and_no_socket(self) -> None:
        before = sorted(p.name for p in self.root.iterdir())
        real_socket = socket.socket

        def refuse(*args, **kwargs):
            raise AssertionError("network used")

        socket.socket = refuse  # type: ignore[misc]
        try:
            code, _, err = self.run_tool()
        finally:
            socket.socket = real_socket  # type: ignore[misc]
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), before)


if __name__ == "__main__":
    unittest.main()
