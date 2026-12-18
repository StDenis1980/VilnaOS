#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/check_sssd_krb5.py (D176): the parsers, every rule with a file that passes,
one that fails and one on the edge, hostile files, the 15 languages and the command line.
Run: python3 tools/test_check_sssd_krb5.py   (or pytest). Nothing here touches the network;
every domain and realm is invented (example.test, EXAMPLE.TEST)."""

from __future__ import annotations

import ast
import contextlib
import io
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import unittest.mock
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_sssd_krb5 as cs  # noqa: E402
import quality_report as qr  # noqa: E402

SOURCE = HERE / "check_sssd_krb5.py"
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
CANARY = "Invented-Pa55-9zQ"  # an invented password: it must never be printed
LANGS = (
    "uk", "en", "es", "pl", "de", "fr", "it", "ro",
    "cs", "lt", "ca", "ca@valencia", "gl", "eu", "pt",
)  # fmt: skip


def sssd_text(domain: str = "", pam: str = "offline_credentials_expiration = 7\n", head: str = ""):
    """A good sssd.conf for example.test; domain and pam lines are added to it."""
    return (
        "[sssd]\nconfig_file_version = 2\ndomains = example.test\nservices = nss, pam\n"
        + head
        + "\n[pam]\n"
        + pam
        + "\n[domain/example.test]\nid_provider = ldap\nauth_provider = ldap\n"
        "cache_credentials = true\n" + domain
    )


def krb5_text(libdefaults: str = "", realms: str = "") -> str:
    """A good krb5.conf for EXAMPLE.TEST; the lines are added to its sections."""
    return (
        "[libdefaults]\n    default_realm = EXAMPLE.TEST\n    dns_lookup_kdc = false\n"
        + libdefaults
        + "\n[realms]\n    EXAMPLE.TEST = {\n        kdc = kdc1.example.test\n"
        "        kdc = kdc2.example.test\n        admin_server = kdc1.example.test\n"
        + realms
        + "    }\n\n[domain_realm]\n    .example.test = EXAMPLE.TEST\n"
    )


def run_main(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cs.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def keys(parsed: list[cs.Parsed]) -> set[tuple[str, str]]:
    return {(f.rule, f.severity) for p in parsed for f in p.findings}


def rules(parsed: list[cs.Parsed]) -> set[str]:
    return {f.rule for p in parsed for f in p.findings}


class Tmp(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="d176-"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def write(self, name: str, text: str | bytes, mode: int = 0o600) -> str:
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        path.chmod(mode)
        return str(path)

    def lint(self, text: str | bytes, name: str = "sssd.conf", mode: int = 0o600, **kw):
        return cs.lint([self.write(name, text, mode)], **kw)

    def sssd(self, domain: str = "", **kw):
        return self.lint(sssd_text(domain, **kw))

    def krb5(self, libdefaults: str = "", realms: str = "", mode: int = 0o644):
        return self.lint(krb5_text(libdefaults, realms), "krb5.conf", mode)


class GoodFiles(Tmp):
    def test_a_good_sssd_conf_has_no_finding(self):
        self.assertEqual(keys(self.sssd()), set())

    def test_a_good_krb5_conf_has_no_finding(self):
        self.assertEqual(keys(self.krb5()), set())

    def test_a_real_looking_sssd_conf_with_every_known_section(self):
        extra = (
            "[nss]\nfilter_users = root\n[sudo]\n[autofs]\n[ssh]\n[pac]\n[ifp]\n"
            "[session_recording]\n[domain/example.test/sub.example.test]\nx = 1\n"
            "[application/app1]\n[certmap/example.test/rule1]\nmatchrule = x\n"
            "[prompting/password]\n[prompting/passkey/sudo]\n[prompting/2fa]\n"
        )
        got = self.lint(sssd_text() + extra)
        self.assertEqual(keys(got), set())

    def test_krb5_with_kdc_conf_sections_and_final_marks(self):
        text = krb5_text().replace("[realms]", "[realms]*") + "[logging]\n  kdc = FILE:/x\n"
        text += "[capaths]\n  A.TEST = {\n    B.TEST = .\n  }\n[plugins]\n[appdefaults]\n"
        text += "[libdefaults]\n  forwardable* = true\n"
        self.assertEqual(keys(self.lint(text, "krb5.conf", 0o644)), set())

    def test_the_text_of_every_language_in_comments_and_values_is_fine(self):
        lines = [
            "# Конфігурація домену", "# Configuración del dominio", "; Konfiguracja domeny",
            "# Domänenkonfiguration", "# Configuration du domaine", "# Configurazione del dominio",
            "# Configurația domeniului", "# Konfigurace domény", "# Domeno nustatymai",
            "# Configuració del domini", "# Configuración do dominio",
            "# Domeinuaren konfigurazioa", "# Configuração do domínio", "# Domain configuration",
            "# 域配置 ドメイン 도메인", "# שלום עולם",
        ]  # fmt: skip
        got = self.lint("\n".join(lines) + "\n" + sssd_text("description = Домен — «тест» ñ ő\n"))
        self.assertEqual(keys(got), set())
        got = self.lint("\n".join(lines) + "\n" + krb5_text(), "krb5.conf", 0o644)
        self.assertEqual(keys(got), set())

    def test_empty_files_have_no_finding_when_the_kind_is_given(self):
        for kind in ("sssd", "krb5"):
            self.assertEqual(keys(self.lint("", "x.conf", kind=kind)), set())

    def test_crlf_line_ends_are_read(self):
        text = sssd_text("enumerate = true\n").replace("\n", "\r\n")
        self.assertEqual(rules(self.lint(text)), {"enumerate"})


class SssdRules(Tmp):
    def test_enumerate_true_is_a_warning(self):
        got = self.sssd("enumerate = true\n")
        self.assertEqual(keys(got), {("enumerate", "warning")})
        self.assertEqual(got[0].findings[0].line, 13)

    def test_enumerate_false_and_unset_pass_and_case_does_not_matter(self):
        self.assertEqual(keys(self.sssd("enumerate = false\n")), set())
        self.assertEqual(keys(self.sssd("ENUMERATE = TRUE\n")), {("enumerate", "warning")})
        self.assertEqual(keys(self.sssd("enumerate = True\n")), {("enumerate", "warning")})

    def test_a_domain_that_is_named_as_small_is_not_warned(self):
        got = self.sssd(
            "enumerate = true\n",
        )
        self.assertEqual(rules(got), {"enumerate"})
        path = self.write("sssd.conf", sssd_text("enumerate = true\n"))
        self.assertEqual(rules(cs.lint([path], allow_enumerate=["example.test"])), set())
        self.assertEqual(rules(cs.lint([path], allow_enumerate=["other.test"])), {"enumerate"})

    def test_a_value_that_is_not_a_boolean_is_a_warning(self):
        got = self.sssd("enumerate = yes\n")
        self.assertEqual(keys(got), {("bad-boolean", "warning")})
        got = self.sssd("enumerate = false # no\n")
        self.assertEqual(keys(got), {("bad-boolean", "warning")})

    def test_tls_reqcert_never_and_allow_are_errors(self):
        for value in ("never", "allow", "NEVER", " Allow "):
            got = self.sssd(f"ldap_tls_reqcert = {value}\n")
            self.assertEqual(keys(got), {("tls-reqcert", "error")}, value)

    def test_tls_reqcert_demand_hard_try_pass_and_an_unknown_value_warns(self):
        for value in ("demand", "hard", "try"):
            self.assertEqual(keys(self.sssd(f"ldap_tls_reqcert = {value}\n")), set(), value)
        self.assertEqual(
            keys(self.sssd("ldap_tls_reqcert = maybe\n")), {("tls-reqcert", "warning")}
        )

    def test_start_tls_false_with_ldap_uri_is_an_error(self):
        domain = "ldap_uri = ldap://ldap.example.test\nldap_id_use_start_tls = false\n"
        self.assertEqual(keys(self.sssd(domain)), {("start-tls-off", "error")})

    def test_start_tls_false_without_any_uri_is_an_error(self):
        text = "[domain/example.test]\nldap_id_use_start_tls = false\n"
        text = "[sssd]\ndomains = example.test\nconfig_file_version = 2\n" + text
        self.assertEqual(keys(self.lint(text)), {("start-tls-off", "error")})

    def test_start_tls_false_with_ldaps_only_is_a_warning(self):
        domain = "ldap_uri = ldaps://ldap.example.test\nldap_id_use_start_tls = false\n"
        got = self.sssd(domain)
        self.assertEqual(keys(got), {("start-tls-off", "warning")})

    def test_start_tls_false_with_a_mixed_list_is_an_error(self):
        domain = "ldap_uri = ldaps://a.example.test, ldap://b.example.test\n"
        domain += "ldap_id_use_start_tls = false\n"
        self.assertEqual(keys(self.sssd(domain)), {("start-tls-off", "error")})

    def test_ldap_uri_without_start_tls_set_is_a_warning(self):
        got = self.sssd("ldap_uri = ldap://ldap.example.test\n")
        self.assertEqual(keys(got), {("ldap-plain-uri", "warning")})
        got = self.sssd("ldap_backup_uri = LDAP://backup.example.test\n")
        self.assertEqual(keys(got), {("ldap-plain-uri", "warning")})

    def test_ldap_uri_with_start_tls_true_passes(self):
        domain = "ldap_uri = ldap://ldap.example.test\nldap_id_use_start_tls = true\n"
        self.assertEqual(keys(self.sssd(domain)), set())

    def test_ldapi_and_ldaps_uris_pass(self):
        self.assertEqual(keys(self.sssd("ldap_uri = ldapi://%2fvar%2frun%2fldapi\n")), set())

    def test_a_password_in_ldap_default_authtok_is_an_error(self):
        got = self.sssd(f"ldap_default_authtok = {CANARY}\n")
        self.assertEqual(keys(got), {("plaintext-password", "error")})
        got = self.sssd(f"ldap_default_authtok = {CANARY}\nldap_default_authtok_type = password\n")
        self.assertEqual(keys(got), {("plaintext-password", "error")})

    def test_an_obfuscated_password_is_a_warning_and_an_empty_one_passes(self):
        domain = (
            f"ldap_default_authtok = {CANARY}\nldap_default_authtok_type = obfuscated_password\n"
        )
        self.assertEqual(keys(self.sssd(domain)), {("plaintext-password", "warning")})
        self.assertEqual(keys(self.sssd("ldap_default_authtok =\n")), set())

    def test_other_keys_that_look_like_secrets_are_warnings(self):
        for key in ("ldap_chpass_password", "bind_secret", "x_passwd", "my_authtok"):
            got = self.sssd(f"{key} = {CANARY}\n")
            self.assertEqual(keys(got), {("plaintext-secret", "warning")}, key)
        self.assertEqual(keys(self.sssd("ldap_user_password = \n")), set())
        self.assertEqual(keys(self.sssd("passwordless = 1\n")), set())

    def test_a_password_in_a_url_is_an_error_in_any_key(self):
        got = self.sssd(f"ldap_uri = ldaps://bind:{CANARY}@ldap.example.test/\n")
        self.assertEqual(keys(got), {("url-credentials", "error")})
        got = self.sssd(
            "description = see https://user@example.test/ and ldaps://a.example.test:636\n"
        )
        self.assertEqual(keys(got), set())

    def test_no_secret_is_ever_printed(self):
        text = sssd_text(
            f"ldap_default_authtok = {CANARY}\nldap_uri = ldap://u:{CANARY}@x.example.test\n"
            f"x_secret = {CANARY}\n"
        )
        path = self.write("sssd.conf", text)
        for fmt in ("text", "json"):
            code, out, err = run_main("--format", fmt, path)
            self.assertEqual(code, 1)
            self.assertNotIn(CANARY, out + err)
            self.assertNotIn(CANARY[:8], out + err)

    def test_cache_credentials_without_an_expiry_is_a_warning(self):
        got = self.sssd(pam="")
        self.assertEqual(keys(got), {("cache-credentials", "warning")})
        self.assertEqual(got[0].findings[0].line, 11)

    def test_cache_credentials_with_expiry_zero_or_junk_is_a_warning(self):
        for value in ("0", "", "abc", "-1", "7 days", "\u0667"):
            got = self.sssd(pam=f"offline_credentials_expiration = {value}\n")
            self.assertEqual(keys(got), {("cache-credentials", "warning")}, value)

    def test_cache_credentials_with_expiry_or_off_passes(self):
        for value in ("1", "90"):
            got = self.sssd(pam=f"offline_credentials_expiration = {value}\n")
            self.assertEqual(keys(got), set(), value)
        text = sssd_text(pam="").replace("cache_credentials = true", "cache_credentials = false")
        self.assertEqual(keys(self.lint(text)), set())

    def test_the_expiry_in_another_file_counts(self):
        main = self.write("sssd.conf", sssd_text(pam=""))
        snippet = self.write(
            "sssd/conf.d/10-pam.conf", "[pam]\noffline_credentials_expiration = 5\n"
        )
        self.assertEqual(keys(cs.lint([main, snippet])), set())
        self.assertEqual(keys(cs.lint([main])), {("cache-credentials", "warning")})

    def test_a_later_file_overrides_an_earlier_one(self):
        main = self.write("sssd.conf", sssd_text("ldap_tls_reqcert = never\n"))
        snippet = self.write(
            "sssd/conf.d/10-tls.conf", "[domain/example.test]\nldap_tls_reqcert = hard\n"
        )
        self.assertEqual(rules(cs.lint([main, snippet])), set())
        self.assertEqual(rules(cs.lint([snippet, main])), {"tls-reqcert"})

    def test_storing_the_password_offline_is_a_warning(self):
        got = self.sssd("krb5_store_password_if_offline = true\n")
        self.assertEqual(keys(got), {("offline-password", "warning")})
        self.assertEqual(keys(self.sssd("krb5_store_password_if_offline = false\n")), set())

    def test_an_unknown_section_is_a_warning(self):
        got = self.lint(sssd_text() + "[domian/example.test]\nx = 1\n")
        self.assertEqual(keys(got), {("unknown-section", "warning")})
        for name in (
            "domain/",
            "domain/a/b/c",
            "prompting/other",
            "certmap/x",
            "application/",
            "x",
        ):
            got = self.lint(sssd_text() + f"[{name}]\n")
            self.assertIn("unknown-section", rules(got), name)

    def test_domains_list_and_sections_must_agree(self):
        got = self.lint(
            sssd_text().replace("domains = example.test", "domains = example.test, b.test")
        )
        self.assertEqual(keys(got), {("domains", "warning")})
        got = self.lint(sssd_text() + "[domain/extra.test]\nid_provider = files\n")
        self.assertEqual(keys(got), {("domains", "warning")})

    def test_config_file_version_must_be_2(self):
        got = self.lint(sssd_text().replace("config_file_version = 2", "config_file_version = 1"))
        self.assertEqual(keys(got), {("domains", "warning")})

    def test_the_same_key_twice_in_a_section_is_a_warning(self):
        got = self.sssd("ldap_tls_reqcert = hard\nldap_tls_reqcert = demand\n")
        self.assertEqual(keys(got), {("duplicate-key", "warning")})
        got = self.lint(sssd_text() + "[nss]\n[nss]\n")
        self.assertEqual(keys(got), {("duplicate-section", "warning")})

    def test_the_value_of_a_key_in_the_last_line_of_a_duplicate_is_the_one_checked(self):
        got = self.sssd("ldap_tls_reqcert = never\nldap_tls_reqcert = hard\n")
        self.assertEqual(rules(got), {"duplicate-key"})

    def test_an_indented_line_is_a_part_of_the_value_above(self):
        got = self.sssd("ldap_uri = ldaps://a.example.test,\n    ldaps://b.example.test\n")
        self.assertEqual(keys(got), set())
        got = self.sssd("ldap_tls_reqcert = demand\n    ldap_tls_reqcert = never\n")
        self.assertEqual(keys(got), {("continuation", "warning"), ("tls-reqcert", "warning")})


class FileModes(Tmp):
    def test_mode_0600_passes_and_the_others_are_errors(self):
        text = sssd_text()
        self.assertEqual(keys(self.lint(text, mode=0o600)), set())
        for mode in (0o640, 0o644, 0o400, 0o700, 0o666, 0o604, 0o460):
            self.assertEqual(keys(self.lint(text, mode=mode)), {("file-mode", "error")}, oct(mode))

    def test_the_message_says_when_others_can_read(self):
        got = self.lint(sssd_text(), mode=0o644)[0].findings[0]
        self.assertIn("0644", got.text())
        self.assertIn("bind password", got.text())
        got = self.lint(sssd_text(), mode=0o400)[0].findings[0]
        self.assertNotIn("bind password", got.text())
        self.assertEqual(got.line, 0)

    def test_snippets_need_0600_too(self):
        path = self.write("sssd/conf.d/20-x.conf", "[nss]\n", 0o644)
        self.assertEqual(keys(cs.lint([path])), {("file-mode", "error")})

    def test_ignore_mode_skips_the_check(self):
        path = self.write("sssd.conf", sssd_text(), 0o666)
        self.assertEqual(rules(cs.lint([path], check_mode=False)), set())
        self.assertEqual(run_main("--ignore-mode", path)[0], 0)
        self.assertEqual(run_main(path)[0], 1)

    def test_a_krb5_conf_that_others_can_write_is_an_error(self):
        for mode in (0o666, 0o664, 0o646, 0o622):
            self.assertEqual(keys(self.krb5(mode=mode)), {("file-writable", "error")}, oct(mode))
        for mode in (0o644, 0o600, 0o640, 0o444):
            self.assertEqual(keys(self.krb5(mode=mode)), set(), oct(mode))

    def test_the_setuid_bits_do_not_hide_the_mode(self):
        path = self.write("sssd.conf", sssd_text(), 0o600)
        os.chmod(path, 0o4600)
        self.assertEqual(keys(cs.lint([path])), {("file-mode", "error")})


class LiveAndStrict(Tmp):
    """--live: the owner must be root (a live system); --strict: warnings fail the run too."""

    def test_the_owner_is_checked_only_when_asked(self):
        path = self.write("sssd.conf", sssd_text())
        if os.geteuid() == 0:
            self.assertEqual(keys(cs.lint([path], check_owner=True)), set())
        else:
            self.assertEqual(keys(cs.lint([path], check_owner=True)), {("file-owner", "error")})
        self.assertEqual(keys(cs.lint([path])), set())

    def test_a_file_of_another_owner_fails_with_live_even_with_a_good_mode(self):
        path = self.write("krb5.conf", krb5_text(), 0o644)
        real = os.fstat

        def other_owner(fd):
            info = real(fd)
            return os.stat_result((*info[:4], 1000, *info[5:]))

        with mock.patch.object(os, "fstat", other_owner):
            results = cs.lint([path], check_owner=True)
        self.assertEqual(keys(results), {("file-owner", "error")})

    def test_live_needs_files_and_does_not_go_with_ignore_mode(self):
        path = self.write("sssd.conf", sssd_text())
        self.assertEqual(run_main("--live")[0], 2)
        self.assertEqual(run_main("--live", "--ignore-mode", path)[0], 2)

    def test_strict_turns_a_warning_into_exit_1(self):
        path = self.write("sssd.conf", sssd_text("cache_credentials = true\n"))
        self.assertEqual(run_main(path)[0], 0)
        self.assertEqual(run_main("--strict", path)[0], 1)
        clean = self.write("clean/sssd.conf", sssd_text())
        self.assertEqual(run_main("--strict", clean)[0], 0)


class Krb5Rules(Tmp):
    def test_allow_weak_crypto_true_is_an_error(self):
        for value in ("true", "TRUE", "yes", "y", "t", "1", "on", "On"):
            got = self.krb5(f"    allow_weak_crypto = {value}\n")
            self.assertEqual(keys(got), {("weak-crypto", "error")}, value)

    def test_allow_weak_crypto_false_passes_and_junk_warns(self):
        for value in ("false", "no", "0", "off", "nil"):
            self.assertEqual(keys(self.krb5(f"    allow_weak_crypto = {value}\n")), set(), value)
        got = self.krb5("    allow_weak_crypto = perhaps\n")
        self.assertEqual(keys(got), {("bad-boolean", "warning")})

    def test_allow_rc4_and_allow_des3_are_errors(self):
        for key in ("allow_rc4", "allow_des3"):
            self.assertEqual(keys(self.krb5(f"    {key} = true\n")), {("weak-crypto", "error")})
            self.assertEqual(keys(self.krb5(f"    {key} = false\n")), set())

    def test_weak_types_in_the_lists_are_errors(self):
        weak = ("des-cbc-crc", "DES-CBC-MD5", "des3-cbc-sha1", "des3-hmac-sha1", "des3-cbc-raw",
                "arcfour-hmac", "rc4-hmac", "arcfour-hmac-md5", "arcfour-hmac-exp", "rc4",
                "des", "des3", "des-hmac-sha1", "+rc4-hmac")  # fmt: skip
        for key in ("permitted_enctypes", "default_tkt_enctypes", "default_tgs_enctypes"):
            for name in weak:
                got = self.krb5(f"    {key} = aes256-cts-hmac-sha1-96 {name}\n")
                self.assertEqual(keys(got), {("weak-crypto", "error")}, f"{key} {name}")

    def test_strong_types_pass(self):
        text = "    permitted_enctypes = aes256-cts-hmac-sha384-192 aes128-cts-hmac-sha256-128\n"
        text += "    default_tkt_enctypes = aes256-cts camellia256-cts-cmac\n"
        text += "    default_tgs_enctypes = DEFAULT\n"
        self.assertEqual(keys(self.krb5(text)), set())

    def test_a_type_that_is_removed_with_a_minus_is_fine(self):
        for value in (
            "DEFAULT -rc4",
            "DEFAULT -rc4 -des3 -des",
            "-rc4",
            "aes256-cts -arcfour-hmac",
        ):
            got = self.krb5(f"    permitted_enctypes = {value}\n")
            self.assertEqual(keys(got), set(), value)

    def test_comma_and_space_separators_and_salt_suffixes(self):
        got = self.krb5("    permitted_enctypes = aes256-cts,rc4-hmac,des-cbc-crc\n")
        self.assertEqual(len(got[0].findings), 2)
        got = self.krb5(realms="        supported_enctypes = aes256-cts:normal rc4-hmac:normal\n")
        self.assertEqual(keys(got), {("weak-crypto", "error")})
        got = self.krb5(realms="        supported_enctypes = aes256-cts:normal aes128-cts:normal\n")
        self.assertEqual(keys(got), set())

    def test_master_key_type_is_checked_inside_a_realm(self):
        got = self.krb5(realms="        master_key_type = des3-hmac-sha1\n")
        self.assertEqual(keys(got), {("weak-crypto", "error")})
        self.assertEqual(got[0].findings[0].line, 10)

    def test_a_family_is_reported_once_per_line(self):
        got = self.krb5("    permitted_enctypes = des-cbc-crc des-cbc-md5 des-cbc-raw\n")
        self.assertEqual(len(got[0].findings), 1)

    def test_duplicate_kdc_lines_are_legal(self):
        self.assertEqual(keys(self.krb5()), set())
        self.assertEqual(len([e for e in self.krb5()[0].entries if e.key == "kdc"]), 2)

    def test_default_realm_twice_in_a_section_is_a_warning(self):
        got = self.krb5("    default_realm = OTHER.TEST\n")
        self.assertEqual(keys(got), {("duplicate-key", "warning")})
        self.assertEqual(got[0].findings[0].line, 4)

    def test_the_same_key_in_two_realms_is_not_a_duplicate(self):
        extra = "    OTHER.TEST = {\n        kdc = k.other.test\n    }\n"
        text = krb5_text() + "[realms]\n" + extra
        self.assertEqual(keys(self.lint(text, "krb5.conf", 0o644)), set())

    def test_an_unknown_section_is_a_warning(self):
        got = self.lint(krb5_text() + "[libdefault]\n x = 1\n", "krb5.conf", 0o644)
        self.assertEqual(keys(got), {("unknown-section", "warning")})

    def test_include_lines(self):
        base = krb5_text()
        got = self.lint(
            "include /etc/krb5.conf.d/x.conf\nincludedir /etc/krb5.conf.d\n" + base,
            "krb5.conf",
            0o644,
        )
        self.assertEqual(keys(got), set())
        self.assertEqual([i[1] for i in got[0].includes], ["include", "includedir"])
        got = self.lint("include relative.conf\n" + base, "krb5.conf", 0o644)
        self.assertEqual(keys(got), {("include", "warning")})

    def test_an_included_file_is_never_read(self):
        got = self.lint("include /dev/zero\nincludedir /proc\n" + krb5_text(), "krb5.conf", 0o644)
        self.assertEqual(keys(got), set())

    def test_a_key_called_include_is_a_key(self):
        got = self.lint("[libdefaults]\ninclude = x\n", "krb5.conf", 0o644)
        self.assertEqual(keys(got), set())

    def test_krb5_values_in_quotes_are_read_without_them(self):
        got = self.krb5('    permitted_enctypes = "rc4-hmac"\n')
        self.assertEqual(keys(got), {("weak-crypto", "error")})

    def test_a_password_key_in_krb5_conf_is_a_warning(self):
        got = self.krb5(f"    admin_password = {CANARY}\n")
        self.assertEqual(keys(got), {("plaintext-secret", "warning")})

    def test_unbalanced_braces_are_errors(self):
        for text in (
            "[realms]\n  A.TEST = {\n    kdc = k\n",
            "[realms]\n  A.TEST = {\n    kdc = k\n  }\n}\n",
            "[realms]\n  A = {\n [libdefaults]\n x = y\n",
            "[realms]\n  }\n",
            "[realms]\n  A = {\n  } junk\n",
        ):
            self.assertEqual(
                keys(self.lint(text, "krb5.conf", 0o644)) & {("syntax", "error")},
                {("syntax", "error")},
                text,
            )

    def test_syntax_errors_have_lines(self):
        text = "x = 1\n[libdefaults]\nnot a relation\n[unclosed\n[a] junk\n = v\n"
        got = self.lint(text, "krb5.conf", 0o644)[0].findings
        self.assertEqual([f.line for f in got if f.rule == "syntax"], [1, 3, 4, 5, 6])


class Parsers(Tmp):
    def test_ini_syntax_errors_have_lines(self):
        text = "key = outside\n[a]\nno equals here\n= novalue\n[b\n[]\n[c] tail\n"
        lines = [f.line for f in self.lint(text, kind="sssd")[0].findings if f.rule == "syntax"]
        self.assertEqual(lines, [1, 3, 4, 5, 6, 7])

    def test_inline_comments_are_not_comments_in_sssd(self):
        got = self.lint(sssd_text().replace("services = nss, pam", "services = nss # x"))
        self.assertEqual(keys(got), set())  # the value is just text; only a boolean would warn
        entries = {e.key: e.value for e in got[0].entries}
        self.assertEqual(entries["services"], "nss # x")

    def test_values_may_hold_equal_signs(self):
        got = self.lint(
            "[domain/example.test]\nldap_search_base = dc=example,dc=test\n", kind="sssd"
        )
        self.assertEqual(got[0].entries[0].value, "dc=example,dc=test")

    def test_comments_may_start_with_hash_or_semicolon_and_be_indented(self):
        got = self.lint("[nss]\n# a\n; b\n   # c\n\t; d\nx = 1\n", kind="sssd")
        self.assertEqual([e.key for e in got[0].entries], ["x"])

    def test_krb5_nesting_is_read_into_paths(self):
        text = "[realms]\n A = {\n  b = {\n   c = d\n  }\n  e = f\n }\n g = h\n"
        got = self.lint(text, "krb5.conf", 0o644)[0]
        self.assertEqual(
            [(e.path, e.key) for e in got.entries],
            [(("A", "b"), "c"), (("A",), "e"), ((), "g")],
        )
        self.assertEqual(keys([got]), set())

    def test_the_kind_comes_from_the_name_or_the_sections(self):
        self.assertEqual(cs.kind_by_name("/etc/sssd/sssd.conf"), "sssd")
        self.assertEqual(cs.kind_by_name("/etc/sssd/conf.d/10-x.conf"), "sssd")
        self.assertEqual(cs.kind_by_name("/etc/krb5.conf"), "krb5")
        self.assertEqual(cs.kind_by_name("/etc/krb5.conf.d/crypto"), "krb5")
        self.assertIsNone(cs.kind_by_name("/etc/other.conf"))
        self.assertEqual(rules(self.lint(sssd_text(), "unknown.conf")), set())
        self.assertEqual(rules(self.lint(krb5_text(), "unknown.conf", 0o644)), set())

    def test_an_unknown_kind_is_an_error(self):
        got = self.lint("[x]\na = b\n", "unknown.conf")
        self.assertEqual(keys(got), {("kind", "error")})
        got = self.lint("[sssd]\n[libdefaults]\n", "unknown.conf")
        self.assertEqual(keys(got), {("kind", "error")})
        self.assertEqual(self.lint("", "unknown.conf")[0].findings[0].rule, "kind")

    def test_the_kind_option_overrides_the_name(self):
        got = self.lint(krb5_text(), "sssd.conf", 0o644, kind="krb5")
        self.assertEqual(keys(got), set())

    def test_sssd_sections_known_and_unknown(self):
        yes = ("sssd", "domain/a.test", "domain/a.test/b.test", "application/x",
               "certmap/a.test/r", "prompting/2fa", "prompting/password/sudo")  # fmt: skip
        no = ("", "domain", "domain/", "domain//x", "Domain/a", "prompting", "certmap/a", "SSSD")
        for name in yes:
            self.assertTrue(cs.sssd_section_known(name), name)
        for name in no:
            self.assertFalse(cs.sssd_section_known(name), name)

    def test_weak_family_names(self):
        self.assertEqual(cs.weak_family("DES-CBC-CRC"), "des")
        self.assertEqual(cs.weak_family("des3-cbc-sha1"), "des3")
        self.assertEqual(cs.weak_family("arcfour-hmac-exp"), "rc4")
        self.assertEqual(cs.weak_family("rc4-hmac"), "rc4")
        for ok in ("aes256-cts", "camellia128-cts", "DEFAULT", "", "desktop", "aes"):
            self.assertIsNone(cs.weak_family(ok), ok)


class Hostile(Tmp):
    def test_a_file_over_the_size_limit_is_refused_unread(self):
        text = ("#" * 4000 + "\n") * (cs.MAX_BYTES // 4000 + 2) + "enumerate = true\n"
        got = self.lint(text, kind="sssd")  # few lines, none long: only the size is over
        self.assertEqual(keys(got), {("limit", "error")})
        self.assertEqual((got[0].findings[0].line, got[0].entries), (0, []))
        self.assertIn("larger than", got[0].findings[0].text())

    def test_a_file_just_under_the_size_limit_is_read(self):
        text = ("#" * 99 + "\n") * 5000  # 500000 bytes
        self.assertLess(len(text), cs.MAX_BYTES)
        self.assertEqual(keys(self.lint(text, kind="sssd")), set())

    def test_more_lines_than_the_limit(self):
        got = self.lint("\n" * (cs.MAX_LINES + 50), kind="krb5")
        self.assertEqual(keys(got), {("limit", "error")})

    def test_a_very_long_line_is_an_error_and_the_rest_is_read(self):
        text = sssd_text() + "x = " + "a" * 5000 + "\nenumerate = true\n"
        got = self.lint(text)
        self.assertEqual(rules(got), {"limit", "enumerate"})
        self.assertTrue(all(len(e.value) < 5000 for e in got[0].entries))

    def test_a_line_of_exactly_the_limit_is_read(self):
        text = "[nss]\nx = " + "a" * (cs.MAX_LINE - 4) + "\n"
        self.assertEqual(keys(self.lint(text, kind="sssd")), set())

    def test_deep_nesting_stops_at_the_limit_without_recursion(self):
        text = "[realms]\n" + "a = {\n" * 10000
        got = self.lint(text, "krb5.conf", 0o644)
        self.assertEqual(keys(got), {("limit", "error")})
        text = "[realms]\n" + "a = {\n" * cs.MAX_DEPTH + "}\n" * cs.MAX_DEPTH
        self.assertEqual(keys(self.lint(text, "krb5.conf", 0o644)), set())
        text = "[realms]\n" + "a = {\n" * (cs.MAX_DEPTH + 1) + "}\n" * (cs.MAX_DEPTH + 1)
        self.assertEqual(keys(self.lint(text, "krb5.conf", 0o644)), {("limit", "error")})

    def test_thousands_of_closing_braces(self):
        got = self.lint("[realms]\n" + "}\n" * 3000, "krb5.conf", 0o644)
        self.assertEqual(keys(got), {("syntax", "error")})
        self.assertLessEqual(len(got[0].findings), cs.MAX_FINDINGS)

    def test_too_many_sections_stop_the_read(self):
        text = "".join(f"[domain/d{n}.example.test]\n" for n in range(cs.MAX_SECTIONS + 20))
        got = self.lint(text, kind="sssd")
        self.assertIn(("limit", "error"), keys(got))

    def test_findings_per_file_are_capped_and_the_rest_counted(self):
        path = self.write("sssd.conf", "garbage\n" * 5000)
        code, out, err = run_main(path)
        self.assertEqual(code, 1)
        self.assertIn(f"{cs.MAX_FINDINGS} errors", out)
        self.assertIn("more findings are not shown", err)
        code, out, err = run_main("--format", "json", path)
        data = json.loads(out)
        self.assertEqual(len(data["findings"]), cs.MAX_FINDINGS)
        self.assertEqual(data["not_shown"], 5000 - cs.MAX_FINDINGS)

    def test_a_nul_byte_is_an_error(self):
        got = self.lint(b"[nss]\nx = a\x00b\ny = 1\n", kind="sssd")
        self.assertIn(("encoding", "error"), keys(got))
        self.assertEqual(got[0].findings[0].line, 2)

    def test_a_byte_order_mark_is_an_error_and_the_file_is_still_read(self):
        got = self.lint(b"\xef\xbb\xbf" + sssd_text("enumerate = true\n").encode())
        self.assertEqual(keys(got), {("encoding", "error"), ("enumerate", "warning")})

    def test_bytes_that_are_not_utf8_are_a_warning(self):
        got = self.lint(b"[nss]\n# caf\xe9 \xff\xfe\nx = 1\n", kind="sssd")
        self.assertEqual(keys(got), {("encoding", "warning")})
        self.assertEqual(got[0].findings[0].line, 2)

    def test_binary_junk_does_not_crash(self):
        junk = bytes(range(256)) * 200
        got = self.lint(junk, kind="sssd")
        self.assertTrue(keys(got))
        got = self.lint(junk, "krb5.conf", 0o644)
        self.assertTrue(keys(got))

    def test_control_and_direction_characters_are_escaped_in_the_output(self):
        evil = "\u202e\x1b[31mred\x07\u2066"
        text = sssd_text() + f"[domain/{evil}]\nenumerate = true\n{evil}key = 1\n"
        path = self.write("sssd.conf", text)
        code, out, err = run_main(path)
        for bad in ("\x1b", "\u202e", "\x07", "\u2066"):
            self.assertNotIn(bad, out + err)
        self.assertIn("\\u202e", err)
        self.assertIn("hidden-chars", err)

    def test_a_long_name_is_cut(self):
        text = sssd_text() + "[" + "n" * 3000 + "]\n"
        path = self.write("sssd.conf", text)
        code, out, err = run_main(path)
        self.assertLess(max(len(line) for line in err.splitlines()), 600)

    def test_format_characters_in_names_cannot_change_a_sentence(self):
        for name in ("{0}", "{key}", "%s", "{", "}", "{name.__class__}", "%(x)s"):
            text = sssd_text() + f"[{name}]\n{name} = 1\n{name}\n"
            got = self.lint(text)
            out = "\n".join(f.text() for p in got for f in p.findings)
            self.assertIn(name, out, name)
            self.assertNotIn("<class", out)

    def test_invalid_section_and_key_shapes_never_raise(self):
        pieces = ["[", "]", "=", "{", "}", "*", "#", ";", " ", "\t", "a", "[a]", "a = b", "a = {",
                  "include x", "includedir", "\\", "\ufeff", "\r", "\x00", "é"]  # fmt: skip
        state = 12345
        for _ in range(300):
            lines = []
            for _ in range(8):
                row = ""
                for _ in range(5):
                    state = (state * 1103515245 + 12345) % (1 << 31)
                    row += pieces[state % len(pieces)]
                lines.append(row)
            text = "\n".join(lines)
            for name, mode in (("sssd.conf", 0o600), ("krb5.conf", 0o644)):
                parsed = self.lint(text, name, mode)
                for p in parsed:
                    for f in p.findings:
                        self.assertTrue(f.text())

    def test_a_fifo_is_refused_without_blocking(self):
        fifo = self.dir / "sssd.conf"
        os.mkfifo(fifo)
        done = subprocess.run(
            [sys.executable, str(SOURCE), str(fifo)],
            capture_output=True, text=True, timeout=30, check=False, stdin=subprocess.DEVNULL,
        )  # fmt: skip
        self.assertEqual(done.returncode, 1)
        self.assertIn("not an ordinary file", done.stderr)

    def test_a_directory_and_a_device_are_refused(self):
        folder = self.dir / "krb5.conf"
        folder.mkdir()
        self.assertEqual(keys(cs.lint([str(folder)])), {("not-regular", "error")})
        if os.path.exists("/dev/zero"):
            self.assertEqual(keys(cs.lint(["/dev/zero"], kind="sssd")), {("not-regular", "error")})

    def test_a_symbolic_link_is_refused_even_to_a_good_file(self):
        real = self.write("real/sssd.conf", sssd_text())
        link = self.dir / "link" / "sssd.conf"
        link.parent.mkdir()
        link.symlink_to(real)
        got = cs.lint([str(link)])
        self.assertEqual(keys(got), {("not-regular", "error")})
        self.assertEqual(got[0].entries, [])
        dangling = self.dir / "dangling.conf"
        dangling.symlink_to("/nonexistent/x")
        self.assertEqual(keys(cs.lint([str(dangling)])), {("not-regular", "error")})

    def test_a_missing_file_is_a_wrong_call(self):
        code, out, err = run_main(str(self.dir / "absent.conf"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    @unittest.skipIf(IS_ROOT, "root can read anything")
    def test_an_unreadable_file_is_a_wrong_call(self):
        path = self.write("sssd.conf", sssd_text(), 0o000)
        self.assertEqual(run_main(path)[0], 2)

    def test_the_file_name_is_escaped_in_the_output(self):
        path = self.write("sssd\x1b[2J.conf", "[nss]\n[nss]\n")
        code, out, err = run_main("--kind", "sssd", path)
        self.assertNotIn("\x1b", out + err)

    def test_no_secret_in_a_hostile_long_value(self):
        text = sssd_text(f"ldap_default_authtok = {CANARY * 800}\n")
        code, out, err = run_main(self.write("sssd.conf", text))
        self.assertEqual(code, 1)
        self.assertNotIn(CANARY, out + err)


class CommandLine(Tmp):
    def test_exit_codes(self):
        good = self.write("sssd.conf", sssd_text())
        warn = self.write("w/sssd.conf", sssd_text("enumerate = true\n"))
        bad = self.write("b/sssd.conf", sssd_text("ldap_tls_reqcert = never\n"))
        self.assertEqual(run_main(good)[0], 0)
        self.assertEqual(run_main(warn)[0], 0)
        self.assertEqual(run_main(bad)[0], 1)
        self.assertEqual(run_main("--kind", "nonsense", good)[0], 2)
        self.assertEqual(run_main("--format", "xml", good)[0], 2)
        self.assertEqual(run_main("--no-such-option")[0], 2)
        self.assertEqual(run_main("--help")[0], 0)

    def test_the_summary_line_and_the_finding_line(self):
        warn = self.write("w/sssd.conf", sssd_text("enumerate = true\n"))
        code, out, err = run_main(warn)
        self.assertEqual(out, "1 files checked: 0 errors, 1 warnings\n")
        self.assertRegex(
            err.strip(), r"^.*sssd\.conf: line 13: warning: \[enumerate\] .+ Advice: .+$"
        )

    def test_every_finding_has_a_line_a_severity_and_advice(self):
        text = (
            sssd_text(
                "enumerate = true\nldap_tls_reqcert = never\nldap_id_use_start_tls = false\n"
                f"ldap_default_authtok = {CANARY}\nbogus line\n"
            )
            + "[nope]\n"
        )
        for p in self.lint(text, mode=0o644):
            self.assertTrue(p.findings)
            for f in p.findings:
                self.assertIn(f.severity, ("error", "warning"))
                self.assertGreaterEqual(f.line, 0)
                self.assertTrue(f.advice)
                self.assertIn("Advice:", f.text())
                if f.rule != "file-mode":
                    self.assertGreater(f.line, 0, f.rule)

    def test_json_output(self):
        bad = self.write("sssd.conf", sssd_text("ldap_tls_reqcert = never\nenumerate = true\n"))
        code, out, err = run_main("--format", "json", bad)
        data = json.loads(out)
        self.assertEqual((code, err), (1, ""))
        self.assertEqual((data["files"], data["errors"], data["warnings"]), (1, 1, 1))
        self.assertEqual({f["rule"] for f in data["findings"]}, {"tls-reqcert", "enumerate"})
        for f in data["findings"]:
            self.assertEqual(set(f), {"path", "line", "severity", "rule", "message", "advice"})

    def test_several_files_in_one_run(self):
        sssd = self.write("sssd.conf", sssd_text())
        krb = self.write("krb5.conf", krb5_text("allow_weak_crypto = true\n"), 0o644)
        code, out, err = run_main(sssd, krb)
        self.assertEqual((code, out), (1, "2 files checked: 1 errors, 0 warnings\n"))

    def test_the_kind_option(self):
        path = self.write("anything.conf", "[realms]\nA.TEST = {\n    kdc = k.example.test\n}\n")
        self.assertEqual(run_main(path)[0], 0)  # told by its sections
        self.assertEqual(run_main("--kind", "krb5", path)[0], 0)
        self.assertEqual(run_main("--kind", "sssd", path)[0], 1)

    def test_too_many_files_is_a_wrong_call(self):
        path = self.write("sssd.conf", sssd_text())
        self.assertEqual(run_main(*([path] * (cs.MAX_FILES + 1)))[0], 2)

    def test_run_as_a_program(self):
        path = self.write("sssd.conf", sssd_text("ldap_tls_reqcert = never\n"))
        done = subprocess.run(
            [sys.executable, str(SOURCE), path],
            capture_output=True, text=True, timeout=60, check=False,
            env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
        )  # fmt: skip
        self.assertEqual(done.returncode, 1)
        self.assertIn("1 files checked: 1 errors, 0 warnings", done.stdout)
        self.assertIn("[tls-reqcert]", done.stderr)

    def test_with_no_file_the_repo_is_checked_and_none_is_tracked_today(self):
        code, out, err = run_main()
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"^\d+ files checked: 0 errors, \d+ warnings$")

    def test_tracked_files_are_found_by_name(self):
        with unittest.mock.patch.object(cs.subprocess, "run") as run:
            run.return_value.stdout = (
                b"a/sssd.conf\0b/krb5.conf\0c/readme.md\0d/sssd/conf.d/1.conf\0"
            )
            found = cs.tracked_files(Path("/x"))
        self.assertEqual(
            found,
            [("a/sssd.conf", "sssd"), ("b/krb5.conf", "krb5"), ("d/sssd/conf.d/1.conf", "sssd")],
        )

    def test_no_file_mode_ignores_the_mode_of_a_checkout(self):
        sssd = self.write("sssd.conf", sssd_text(), 0o644)
        with unittest.mock.patch.object(cs, "tracked_files", return_value=[(sssd, "sssd")]):
            code, out, err = run_main()
        self.assertEqual((code, out), (0, "1 files checked: 0 errors, 0 warnings\n"))

    def test_git_failing_is_a_wrong_call(self):
        with unittest.mock.patch.object(cs, "tracked_files", side_effect=OSError("no git")):
            code, out, err = run_main()
        self.assertEqual((code, out), (2, ""))


class Repo(unittest.TestCase):
    def test_quality_report_can_run_it(self):
        self.assertIsNone(qr.runnable(SOURCE))
        result = qr.run_check(SOURCE, HERE.parent)
        self.assertEqual((result.status, result.errors, result.warnings), (qr.OK, 0, 0), result)

    def test_the_top_level_has_only_definitions(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        main = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main"]
        self.assertEqual(len(main), 1)
        self.assertLessEqual(len(main[0].args.args) - len(main[0].args.defaults), 1)

    def test_no_network_and_no_execution_modules_are_imported(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        for bad in ("socket", "urllib", "http", "requests", "ssl", "configparser", "ctypes",
                    "pickle", "shlex", "tempfile"):  # fmt: skip
            self.assertNotIn(bad, imported)
        calls = {
            n.func.id
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        }
        for bad in ("eval", "exec", "compile", "open", "__import__"):
            self.assertNotIn(bad, calls)

    def test_git_ls_files_is_the_only_command(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        runs = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and n.func.attr == "run"
        ]
        self.assertEqual(len(runs), 1)
        self.assertEqual(ast.literal_eval(runs[0].args[0]), ["git", "ls-files", "-z"])

    def test_the_limits_are_sane(self):
        self.assertLessEqual(cs.MAX_BYTES, 1024 * 1024)
        self.assertLessEqual(cs.MAX_DEPTH, 16)
        self.assertGreaterEqual(cs.MAX_DEPTH, 4)
        self.assertLessEqual(cs.MAX_LINE, 65536)


# --- languages --------------------------------------------------------------------------


def write_mo(path: Path, catalog: dict[str, str]) -> None:
    """A .mo file (the format msgfmt writes), so the real gettext lookup is tested."""
    catalog = {"": "Content-Type: text/plain; charset=UTF-8\n", **catalog}
    keys_ = sorted(catalog)
    ids = strs = b""
    offsets = []
    for key in keys_:
        kb, vb = key.encode(), catalog[key].encode()
        offsets.append((len(ids), len(kb), len(strs), len(vb)))
        ids += kb + b"\0"
        strs += vb + b"\0"
    keystart = 7 * 4 + 16 * len(keys_)
    valuestart = keystart + len(ids)
    koffsets, voffsets = [], []
    for o1, l1, o2, l2 in offsets:
        koffsets += [l1, o1 + keystart]
        voffsets += [l2, o2 + valuestart]
    data = struct.pack("Iiiiiii", 0x950412DE, 0, len(keys_), 7 * 4, 7 * 4 + len(keys_) * 8, 0, 0)
    data += struct.pack(f"{len(koffsets)}i", *koffsets) + struct.pack(
        f"{len(voffsets)}i", *voffsets
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data + ids + strs)


def msgids_of_source() -> set[str]:
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    return {
        n.args[0].value
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "N_"
        and n.args
        and isinstance(n.args[0], ast.Constant)
    }


ADVICE = {  # the word "Advice:" in each language
    "uk": "Порада:", "en": "Advice:", "es": "Consejo:", "pl": "Wskazówka:", "de": "Hinweis:",
    "fr": "Conseil :", "it": "Consiglio:", "ro": "Sfat:", "cs": "Rada:", "lt": "Patarimas:",
    "ca": "Consell:", "ca@valencia": "Consell:", "gl": "Consello:", "eu": "Aholkua:",
    "pt": "Conselho:",
}  # fmt: skip


class Languages(Tmp):
    def install(self, lang: str, catalog: dict[str, str] | None = None) -> str:
        localedir = self.dir / "locale"
        catalog = catalog or {
            **{m: f"[{lang}] {m}" for m in msgids_of_source()},
            "Advice:": ADVICE[lang],
        }
        write_mo(localedir / lang / "LC_MESSAGES" / f"{cs.DOMAIN}.mo", catalog)
        return str(localedir)

    def bad_file(self) -> str:
        return self.write("sssd.conf", sssd_text("ldap_tls_reqcert = never\n"))

    def test_the_fifteen_languages_are_those_of_the_plan(self):
        self.assertEqual(cs.LANGUAGES, LANGS)
        self.assertEqual(len(set(LANGS)), 15)

    def test_text_in_every_language_through_the_real_gettext_lookup(self):
        path = self.bad_file()
        for lang in LANGS:
            localedir = self.install(lang)
            code, out, err = run_main("--lang", lang, "--localedir", localedir, path)
            self.assertEqual(code, 1, lang)
            sentence = (
                "ldap_tls_reqcert = never: the certificate of the LDAP server is not checked."
            )
            self.assertIn(f"[{lang}] {sentence}", err)
            self.assertIn(ADVICE[lang], err, lang)
            self.assertIn(f"[{lang}] Use ldap_tls_reqcert = demand", err, lang)

    def test_json_is_english_in_every_language(self):
        path = self.bad_file()
        for lang in LANGS:
            localedir = self.install(lang)
            code, out, err = run_main(
                "--format", "json", "--lang", lang, "--localedir", localedir, path
            )
            data = json.loads(out)
            self.assertIn(
                "the certificate of the LDAP server is not checked", data["findings"][0]["message"]
            )

    def test_the_summary_is_the_same_in_every_language(self):
        path = self.bad_file()
        for lang in LANGS:
            localedir = self.install(lang)
            out = run_main("--lang", lang, "--localedir", localedir, path)[1]
            self.assertEqual(out, "1 files checked: 1 errors, 0 warnings\n", lang)

    def test_a_language_that_is_not_supported_is_a_wrong_call(self):
        self.assertEqual(run_main("--lang", "xx", self.bad_file())[0], 2)
        self.assertEqual(run_main("--lang", "../../etc", self.bad_file())[0], 2)

    def test_a_catalogue_of_another_language_is_not_used(self):
        localedir = self.install("pl")
        err = run_main("--lang", "cs", "--localedir", localedir, self.bad_file())[2]
        self.assertNotIn("[pl]", err)
        self.assertIn("Advice:", err)

    def test_a_translation_with_wrong_placeholders_falls_back_to_english(self):
        key = "ldap_tls_reqcert = {value}: the certificate of the LDAP server is not checked."
        for broken in ("{nope}", "{", "{0}", "%s {value", "{value.__class__}"):
            localedir = self.install("ca", {key: broken})
            err = run_main("--lang", "ca", "--localedir", localedir, self.bad_file())[2]
            self.assertIn("ldap_tls_reqcert = never: the certificate", err, broken)

    def test_a_translation_cannot_inject_control_characters(self):
        key = "Use ldap_tls_reqcert = demand (or hard), with the CA certificate in ldap_tls_cacert."
        localedir = self.install("de", {key: "\x1b[1mFEHLER\u202e\x07 neu\nzeile"})
        err = run_main("--lang", "de", "--localedir", localedir, self.bad_file())[2]
        for bad in ("\x1b", "\u202e", "\x07"):
            self.assertNotIn(bad, err)
        self.assertEqual(len(err.strip().splitlines()), 1)

    def test_every_sentence_is_marked_and_has_its_placeholders(self):
        ids = msgids_of_source()
        self.assertGreater(len(ids), 40)
        for msgid in ids:
            self.assertTrue(msgid.isascii(), msgid)
            self.assertLess(len(msgid), 200, msgid)
            for name in re.findall(r"\{(\w*)\}", msgid):
                self.assertTrue(name.isidentifier(), msgid)
            self.assertEqual(msgid.count("{"), msgid.count("}"), msgid)
            self.assertEqual(msgid, msgid.strip())
            msgid.format(**{n: "x" for n in re.findall(r"\{(\w+)\}", msgid)})

    def test_every_message_in_the_code_is_a_key(self):
        """Findings are made with N_ keys only: no f-string or concatenated sentence."""
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add"
            ):
                for arg in node.args[3:5]:
                    for part in (arg.body, arg.orelse) if isinstance(arg, ast.IfExp) else (arg,):
                        if isinstance(part, ast.Name):  # a helper that passes a key on
                            continue
                        self.assertIsInstance(part, ast.Call, ast.dump(part)[:80])
                        self.assertEqual(part.func.id, "N_")  # type: ignore[attr-defined]

    def test_clean_removes_controls(self):
        self.assertEqual(cs.clean(" a\x00b\u202ec\x1b[0m\n"), "a b c [0m")

    def test_shown_escapes_and_cuts(self):
        self.assertEqual(cs.shown("a\x1b\u202eb"), "a\\u001b\\u202eb")
        self.assertEqual(cs.shown("x" * 200), "x" * 79 + "…")
        self.assertEqual(cs.shown("é\U0001f600"), "é\U0001f600")


if __name__ == "__main__":
    unittest.main()
