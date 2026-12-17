#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# ruff: noqa: E501, E402
"""Tests for tools/vilna_policy.py: the schema, the validator, the merge and the check (D174).

No network, no processes, no writing outside a temporary folder. Every name, app id and text below
is made up. The hostile corpus (CORPUS) holds long lines, look-alike characters, paths that try to
leave /etc, /var and /usr/share, keys written twice and files that are too big or too deep; each of
them must be refused (or accepted on purpose) without a crash, in a short time, and everything the
tool prints about it must be plain printable text.

Run: python3 tools/test_vilna_policy.py   (or pytest tools/test_vilna_policy.py)
"""

from __future__ import annotations

import ast
import contextlib
import dataclasses
import io
import json
import os
import random
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vilna_policy as vp  # after sys.path.insert above

TOOLS = Path(__file__).resolve().parent
SOURCE = Path(vp.__file__).read_text(encoding="utf-8")
LANGS = ("uk", "en", "es", "pl", "de", "fr", "it", "ro", "cs", "lt", "ca", "ca@valencia", "gl",
         "eu", "pt")  # fmt: skip

# An organisation name and a reason in each of the 15 languages (made up).
ORGS = {
    "uk": "Ромашка Плюс", "en": "Example Office", "es": "Estudio Ñandú",
    "pl": "Zakład Łąkowy", "de": "Müller Büro", "fr": "Café Étoile", "it": "Città Nuova",
    "ro": "Școala Țării", "cs": "Dílna Žák", "lt": "Žalia Įmonė",
    "ca": "Cooperativa Ànima", "ca@valencia": "Cooperativa Alqueria",
    "gl": "Obradoiro Nubes", "eu": "Ibai Elkartea", "pt": "Oficina São João",
}  # fmt: skip
REASONS = {
    "uk": "Правило офісу: екран блокується через п'ять хвилин.",
    "en": "Office rule: the screen locks after five minutes.",
    "es": "Regla de la oficina: la pantalla se bloquea a los cinco minutos.",
    "pl": "Zasada biura: ekran blokuje się po pięciu minutach.",
    "de": "Bürorichtlinie: Der Bildschirm sperrt sich nach fünf Minuten.",
    "fr": "Règle du bureau\u00a0: l\u2019écran se verrouille après cinq minutes.",
    "it": "Regola dell'ufficio: lo schermo si blocca dopo cinque minuti.",
    "ro": "Regula biroului: ecranul se blochează după cinci minute.",
    "cs": "Pravidlo kanceláře: obrazovka se zamkne po pěti minutách.",
    "lt": "Biuro taisyklė: ekranas užsirakina po penkių minučių.",
    "ca": "Norma de l'oficina: la pantalla es bloqueja als cinc minuts (col·lecció).",
    "ca@valencia": "Norma de l'oficina: la pantalla es bloqueja als cinc minuts, açò és així.",
    "gl": "Regra da oficina: a pantalla bloquease tras cinco minutos.",
    "eu": "Bulegoko araua: pantaila bost minututan blokeatzen da.",
    "pt": "Regra do escritório: o ecrã bloqueia ao fim de cinco minutos.",
}  # fmt: skip

VALID = """\
version = 1
org_id = "example-org"

[policy.lock]
kind = "screen_lock"
value = 5
enforce = true
reason = "Office rule"

[policy.media]
kind = "removable_media"
value = "read_only"
enforce = true

[policy.disk]
kind = "disk_encryption"
value = "required"
enforce = true

[policy.allow]
kind = "allowed_flatpaks"
value = ["org.example.Notes", "org.example.Mail"]
enforce = false

[policy.block]
kind = "blocked_flatpaks"
value = ["org.example.Games"]
enforce = true

[policy.vpn]
kind = "vpn_required"
value = true
enforce = true

[policy.browser]
kind = "browser_policy"
value = "no_extensions"
enforce = true

[policy.updates]
kind = "update_window"
value = { start = "02:00", end = "05:00" }
enforce = true
"""

# One good value for each kind.
GOOD_VALUES = {
    "removable_media": '"block"',
    "screen_lock": "10",
    "disk_encryption": '"optional"',
    "allowed_flatpaks": '["org.example.App"]',
    "blocked_flatpaks": '["org.example.App"]',
    "vpn_required": "false",
    "browser_policy": '"default"',
    "update_window": '{ start = "01:00", end = "03:30" }',
}


def one(kind: str, value: str, enforce: str = "true", extra: str = "") -> str:
    return (
        'version = 1\norg_id = "example-org"\n\n[policy.p]\n'
        f'kind = "{kind}"\nvalue = {value}\nenforce = {enforce}\n{extra}'
    )


def errors_of(text: str | bytes) -> list[str]:
    return [f"{p.line}:{p.message}" for p in vp.parse_policy(text).errors]


def line_of(text: str, needle: str) -> int:
    for number, line in enumerate(text.split("\n"), 1):
        if needle in line:
            return number
    raise AssertionError(needle)


def printable(text: str) -> bool:
    return all(ch.isprintable() or ch in "\n " for ch in text)


class Files(unittest.TestCase):
    def check_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = vp.main(list(argv))
        return code, out.getvalue(), err.getvalue()


class ValidFiles(Files):
    def test_a_full_file_is_valid(self):
        result = vp.parse_policy(VALID)
        self.assertTrue(result.ok, result.problems)
        policy = result.policy
        self.assertEqual(policy.org_id, "example-org")
        self.assertEqual([i.id for i in policy.items], sorted(i.id for i in policy.items))
        self.assertEqual(policy.get("screen_lock").value, 5)
        self.assertEqual(policy.get("update_window").value, vp.Window(120, 300))
        self.assertEqual(
            policy.get("allowed_flatpaks").value, ("org.example.Mail", "org.example.Notes")
        )
        self.assertFalse(policy.get("allowed_flatpaks").enforce)
        self.assertEqual(policy.get("vpn_required").reason, "")
        self.assertEqual(policy.get("screen_lock").line, line_of(VALID, "[policy.lock]"))

    def test_every_kind_takes_its_good_value(self):
        self.assertEqual(set(GOOD_VALUES), set(vp.KINDS))
        for kind, value in GOOD_VALUES.items():
            with self.subTest(kind=kind):
                result = vp.parse_policy(one(kind, value))
                self.assertTrue(result.ok, result.problems)
                self.assertEqual(result.policy.items[0].kind, kind)

    def test_the_example_file_of_the_repo_is_valid(self):
        result = vp.load_policy(TOOLS / "vilna_policy_example.toml")
        self.assertTrue(result.ok, result.problems)
        self.assertEqual(result.warnings, ())
        self.assertEqual({i.kind for i in result.policy.items}, set(vp.KINDS))

    def test_other_ways_to_write_toml_are_read(self):
        dotted = 'version = 1\norg_id = "o"\npolicy.p.kind = "screen_lock"\npolicy.p.value = 7\npolicy.p.enforce = true\n'
        inline = 'version = 1\norg_id = "o"\n[policy]\np = { kind = "screen_lock", value = 7, enforce = true }\n'
        crlf = one("screen_lock", "7").replace("\n", "\r\n")
        for name, text in (("dotted", dotted), ("inline", inline), ("crlf", crlf)):
            with self.subTest(name):
                result = vp.parse_policy(text)
                self.assertTrue(result.ok, result.problems)
                self.assertEqual(result.policy.items[0].value, 7)

    def test_bytes_and_str_give_the_same_answer(self):
        self.assertEqual(vp.parse_policy(VALID), vp.parse_policy(VALID.encode()))

    def test_a_list_is_sorted_and_a_repeated_app_is_a_warning(self):
        text = one("blocked_flatpaks", '["org.b.App", "org.a.App", "org.b.App"]')
        result = vp.parse_policy(text)
        self.assertTrue(result.ok)
        self.assertEqual(result.policy.items[0].value, ("org.a.App", "org.b.App"))
        self.assertEqual([p.line for p in result.warnings], [line_of(text, "value")])
        self.assertIn("listed twice", result.warnings[0].message)

    def test_advice_only_and_empty_lists_are_warnings(self):
        result = vp.parse_policy(one("screen_lock", "5", "false"))
        self.assertTrue(result.ok)
        self.assertIn("no policy is enforced", result.warnings[0].message)
        empty = vp.parse_policy(one("allowed_flatpaks", "[]"))
        self.assertIn("blocks every Flatpak app", empty.warnings[0].message)
        empty = vp.parse_policy(one("blocked_flatpaks", "[]"))
        self.assertIn("does nothing", empty.warnings[0].message)
        self.assertIn(
            "no policies", vp.parse_policy('version = 1\norg_id = "o"\n').warnings[0].message
        )

    def test_a_file_of_exactly_256_kib_is_read_and_one_byte_more_is_not(self):
        base = one("screen_lock", "5")
        room = vp.MAX_BYTES - len(base.encode())
        text = base + ("#" * 99 + "\n") * (room // 100) + "#" * (room % 100 - 1) + "\n"
        self.assertEqual(len(text.encode()), vp.MAX_BYTES)
        self.assertTrue(vp.parse_policy(text).ok)
        errors = errors_of(text + "#")
        self.assertEqual(len(errors), 1)
        self.assertIn("larger than 256 KiB", errors[0])


class SchemaErrors(Files):
    def test_each_fault_is_named_with_its_line(self):
        cases = [
            ("unknown top key", VALID + "\nextra = 1\n", "extra", "unknown key extra"),
            (
                "unknown item key",
                one("screen_lock", "5", extra="colour = 1\n"),
                "colour",
                "unknown key colour in policy p",
            ),
            ("unknown kind", one("teleport", "5"), "kind", "unknown kind teleport"),
            (
                "kind not a string",
                one("screen_lock", "5").replace('"screen_lock"', "5"),
                "kind",
                "unknown kind an integer",
            ),
            (
                "enforce text",
                one("screen_lock", "5", '"yes"'),
                "enforce",
                "enforce must be true or false",
            ),
            (
                "enforce number",
                one("screen_lock", "5", "1"),
                "enforce",
                "enforce must be true or false",
            ),
            (
                "reason number",
                one("screen_lock", "5", extra="reason = 5\n"),
                "reason",
                "reason must be a string",
            ),
            (
                "policy not a table",
                'version = 1\norg_id = "o"\npolicy = 5\n',
                "policy",
                "policy must be a table",
            ),
            (
                "item not a table",
                'version = 1\norg_id = "o"\n[policy]\np = 5\n',
                "p = 5",
                "policy p must be a table",
            ),
            (
                "sub-table",
                one("screen_lock", "5") + "[policy.p.more]\nx = 1\n",
                "more",
                "unknown key more",
            ),
            (
                "version text",
                VALID.replace("version = 1", 'version = "1"'),
                "version",
                "version must be an integer",
            ),
            (
                "version bool",
                VALID.replace("version = 1", "version = true"),
                "version",
                "version must be an integer",
            ),
            (
                "version 2",
                VALID.replace("version = 1", "version = 2"),
                "version",
                "version 2 is not supported",
            ),
            (
                "org_id number",
                VALID.replace('"example-org"', "5"),
                "org_id",
                "org_id must be a string",
            ),
        ]
        for name, text, needle, message in cases:
            with self.subTest(name):
                result = vp.parse_policy(text)
                self.assertIsNone(result.policy)
                hits = [p for p in result.errors if message in p.message]
                self.assertTrue(hits, result.problems)
                self.assertEqual(hits[0].line, line_of(text, needle), hits[0])

    def test_missing_parts(self):
        cases = [
            ('org_id = "o"\n', "version is missing"),
            ("version = 1\n", "org_id is missing"),
            (
                'version = 1\norg_id = "o"\n[policy.p]\nvalue = 5\nenforce = true\n',
                "policy p has no kind",
            ),
            (
                'version = 1\norg_id = "o"\n[policy.p]\nkind = "screen_lock"\nenforce = true\n',
                "policy p has no value",
            ),
            (
                'version = 1\norg_id = "o"\n[policy.p]\nkind = "screen_lock"\nvalue = 5\n',
                "policy p has no enforce",
            ),
        ]
        for text, message in cases:
            with self.subTest(message):
                self.assertTrue(any(message in e for e in errors_of(text)), errors_of(text))

    def test_bad_values_of_every_kind(self):
        bad = {
            "removable_media": ["1", '"deny"', '"BLOCK"', '["block"]', "true"],
            "screen_lock": ["0", "121", "-5", "5.0", '"5"', "true", "[5]", "nan", "inf", "1_000"],
            "disk_encryption": ['"required "', '"on"', "true"],
            "allowed_flatpaks": ['"org.example.App"', "[5]", '["notanid"]', '["org.example"]', '["org..App"]', '["1org.a.b"]', '["org.example.App", {}]'],
            "blocked_flatpaks": ['["org.example.App "]', '["org.exa mple.App"]', '[""]', "{}"],
            "vpn_required": ['"true"', "1", "[]"],
            "browser_policy": ['"strict"', "0"],
            "update_window": [
                '"02:00-05:00"', '{ start = "02:00" }', '{ start = "2:00", end = "05:00" }',
                '{ start = "02:00", end = "24:00" }', '{ start = "05:00", end = "02:00" }',
                '{ start = "02:00", end = "02:10" }', '{ start = "22:00", end = "02:00" }',
                '{ start = "02:00", end = "05:00", days = ["mon"] }', "{ start = 200, end = 500 }",
            ],
        }  # fmt: skip
        for kind, values in bad.items():
            for value in values:
                with self.subTest(kind=kind, value=value):
                    text = one(kind, value)
                    result = vp.parse_policy(text)
                    self.assertIsNone(result.policy, value)
                    self.assertEqual(result.errors[0].line, line_of(text, "value"))

    def test_problems_come_in_line_order_and_a_bad_field_does_not_hide_a_bad_value(self):
        text = one("screen_lock", "500", '"yes"', "colour = 1\n")
        result = vp.parse_policy(text)
        lines = [p.line for p in result.errors]
        self.assertEqual(lines, sorted(lines))
        messages = " ".join(p.message for p in result.errors)
        for needle in ("enforce must be", "unknown key colour", "from 1 to 120"):
            self.assertIn(needle, messages)

    def test_dates_and_floats_are_not_values(self):
        for value in ("2026-12-15", "2026-12-15T10:00:00Z", "10:00:00", "1e3", "0.5"):
            with self.subTest(value):
                self.assertTrue(errors_of(one("screen_lock", value)))

    def test_policy_ids(self):
        for pid in (
            '"Bad Id"',
            '"UPPER"',
            '"1abc"',
            '"a.b"',
            '"' + "a" * 49 + '"',
            '"ключ"',
            '"a b"',
            '""',
        ):
            with self.subTest(pid):
                text = f'version = 1\norg_id = "o"\n[policy.{pid}]\nkind = "screen_lock"\nvalue = 5\nenforce = true\n'
                self.assertTrue(errors_of(text), pid)
        good = one("screen_lock", "5").replace("[policy.p]", "[policy." + "a" * 48 + "]")
        self.assertTrue(vp.parse_policy(good).ok)

    def test_org_ids(self):
        for org in ("example-org", "a", "Org_1.2", "x" * 64):
            with self.subTest(org):
                self.assertTrue(vp.parse_policy(VALID.replace("example-org", org)).ok)
        for org in (
            "",
            "boss@example.org",
            "x" * 65,
            " lead",
            "trail ",
            "two  spaces",
            "a/b",
            "a;b",
            "a\\b",
            "___",
            "-",
            "name\u200b",
            "Ａｃｍｅ",
            "ﬁrma",
            "ａ＠ｂ",
        ):
            with self.subTest(org):
                text = VALID.replace('"example-org"', json.dumps(org))
                self.assertTrue(errors_of(text), org)

    def test_org_id_that_looks_like_an_email_says_so(self):
        text = VALID.replace("example-org", "ceo@example.org")
        self.assertIn("looks like an email address", errors_of(text)[0])
        self.assertEqual(vp.parse_policy(text).errors[0].line, line_of(text, "org_id"))

    def test_every_kind_has_help(self):
        self.assertEqual(set(vp.KIND_HELP), set(vp.KINDS))


class Limits(Files):
    def test_a_long_line_is_refused_with_its_number(self):
        text = VALID + "# " + "x" * (vp.MAX_LINE + 1) + "\n"
        errors = errors_of(text)
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith(f"{line_of(text, '# xxxx')}:the line is longer"))
        edge = VALID + "# " + "x" * (vp.MAX_LINE - 2) + "\n"
        self.assertTrue(vp.parse_policy(edge).ok)

    def test_brackets_nested_too_deep(self):
        deep = one("allowed_flatpaks", "[[[[[[]]]]]]")
        errors = errors_of(deep)
        self.assertEqual(len(errors), 1)
        self.assertIn("nested deeper than 4", errors[0])
        bomb = "a = " + "[\n" * 100000
        self.assertIn("nested deeper", errors_of(bomb)[0])
        tables = "a = " + "{b=" * 3000 + "1" + "}" * 3000 + "\n"
        self.assertIn("nested deeper", errors_of(tables)[0])

    def test_a_dotted_key_with_too_many_parts(self):
        text = "a" + ".a" * 50 + " = 1\n"
        self.assertIn("more than 8 parts", errors_of(text)[0])
        header = "[" + ".".join(["a"] * 50) + "]\n"
        self.assertIn("more than 8 parts", errors_of(header)[0])

    def test_too_many_policies_and_entries(self):
        many = 'version = 1\norg_id = "o"\n' + "".join(
            f'[policy.p{n}]\nkind = "screen_lock"\nvalue = 5\nenforce = true\n'
            for n in range(vp.MAX_POLICIES + 1)
        )
        self.assertTrue(any("more than 64 policies" in e for e in errors_of(many)))
        apps = ", ".join(f'"org.example.A{n}"' for n in range(vp.MAX_LIST))
        self.assertTrue(vp.parse_policy(one("blocked_flatpaks", f"[{apps}]")).ok)
        apps += ', "org.example.More"'
        self.assertIn("more than 200 entries", errors_of(one("blocked_flatpaks", f"[{apps}]"))[0])

    def test_reason_length(self):
        self.assertTrue(
            vp.parse_policy(one("screen_lock", "5", extra='reason = "' + "я" * 500 + '"\n')).ok
        )
        errors = errors_of(one("screen_lock", "5", extra='reason = "' + "я" * 501 + '"\n'))
        self.assertIn("reason longer than 500", errors[0])

    def test_an_app_id_is_at_most_255_characters(self):
        long = "org." + "a" * 251 + ".b"
        self.assertTrue(errors_of(one("blocked_flatpaks", f'["{long}"]')))
        fits = "org." + "a" * 240 + ".b"
        self.assertTrue(vp.parse_policy(one("blocked_flatpaks", f'["{fits}"]')).ok)

    def test_more_than_100_problems_are_counted_not_listed(self):
        text = 'version = 1\norg_id = "o"\n' + "".join(f"k{n} = 1\n" for n in range(300))
        result = vp.parse_policy(text)
        self.assertEqual(len(result.problems), vp.MAX_PROBLEMS + 1)
        self.assertIn("more problems are not listed", result.problems[-1].message)


class Paths(Files):
    GOOD = (
        "/etc/vilna/policy.d/a",
        "/etc",
        "/etc/",
        "/var/lib/vilna",
        "/usr/share/vilna/x.toml",
        "plain",
        "org.example.App",
        "",
    )
    BAD = (
        "/", "/root/.ssh/id", "/etc/../root/x", "/etc/./x", "/etc//x", "/etcetera/x", "/etc/passwd/../../x", "/usr/share/../../root",
        "/usr/shared/x", "/usr/bin/x", "/var/../etc", "/ETC/x", "/Etc/x", "..", "../etc/x", "./x", "x/y", "~/x", "~root/x", "$HOME/x", "$" "{HOME}/x",
        "C:\\Windows\\x", "C:/Windows", "\\\\server\\share", "..\\..\\etc", "/etc\\..\\x", "file:///etc/passwd", "%2e%2e%2fetc", "%2F%2e%2e/x",
        "/etc/%2e%2e/root", "\uff0fetc/x", "/etc\u2215..\u2215x", "/etc/x\x00y", "/etc/x\u202ey", "/etc/\u200bx", "/etc/x\n", "/\u2044etc",
        "\u2216etc",
    )  # fmt: skip

    def test_the_rule_on_its_own(self):
        for text in self.GOOD:
            with self.subTest(good=text):
                self.assertIsNone(vp.outside_allowed_roots(text))
        for text in self.BAD:
            with self.subTest(bad=text):
                self.assertIsNotNone(vp.outside_allowed_roots(text))

    def test_a_path_in_a_value_is_refused_and_the_report_is_plain_text(self):
        for text in self.BAD:
            for kind, value in (
                ("removable_media", json.dumps(text)),
                ("blocked_flatpaks", json.dumps([text])),
                ("update_window", "{ start = " + json.dumps(text) + ', end = "05:00" }'),
            ):
                with self.subTest(kind=kind, text=text):
                    result = vp.parse_policy(one(kind, value))
                    self.assertIsNone(result.policy)
                    self.assertTrue(printable(" ".join(str(p) for p in result.problems)))

    def test_the_message_for_a_path_outside_the_roots(self):
        errors = errors_of(one("removable_media", '"/srv/share/docs"'))
        self.assertIn("is a path outside /etc, /var and /usr/share", errors[0])
        errors = errors_of(one("removable_media", '"/etc/../root"'))
        self.assertIn("empty, . or .. parts", errors[0])

    def test_a_path_inside_the_roots_is_still_not_a_value_of_these_kinds(self):
        errors = errors_of(one("removable_media", '"/etc/vilna/x"'))
        self.assertIn("must be one of", errors[0])  # no kind takes a path today

    def test_a_policy_text_is_not_looked_up_on_the_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "etc"
            link.symlink_to("/root")
            self.assertIsNone(vp.outside_allowed_roots("/etc/x"))
            self.assertIn("outside", vp.outside_allowed_roots(f"{link}/x"))


class Contradictions(Files):
    def test_an_app_both_allowed_and_blocked(self):
        text = (
            'version = 1\norg_id = "o"\n[policy.a]\nkind = "allowed_flatpaks"\nvalue = ["org.x.One", "org.x.Two"]\nenforce = true\n'
            '[policy.b]\nkind = "blocked_flatpaks"\nvalue = ["org.x.Two", "org.x.Three"]\nenforce = true\n'
        )
        result = vp.parse_policy(text)
        self.assertIsNone(result.policy)
        self.assertEqual(result.errors[0].line, line_of(text, "[policy.b]"))
        self.assertIn("both list: org.x.Two", result.errors[0].message)

    def test_an_overlap_with_a_policy_that_is_advice_only_is_a_warning(self):
        text = (
            'version = 1\norg_id = "o"\n[policy.a]\nkind = "allowed_flatpaks"\nvalue = ["org.x.One"]\nenforce = true\n'
            '[policy.b]\nkind = "blocked_flatpaks"\nvalue = ["org.x.One"]\nenforce = false\n'
        )
        result = vp.parse_policy(text)
        self.assertTrue(result.ok, result.problems)
        self.assertIn("one of them is advice only", result.warnings[0].message)
        self.assertEqual(result.warnings[0].line, line_of(text, "[policy.b]"))

    def test_the_difference_of_case_does_not_hide_it(self):
        text = (
            'version = 1\norg_id = "o"\n[policy.a]\nkind = "allowed_flatpaks"\nvalue = ["org.x.Game"]\nenforce = true\n'
            '[policy.b]\nkind = "blocked_flatpaks"\nvalue = ["ORG.X.GAME"]\nenforce = true\n'
        )
        self.assertIn("both list", errors_of(text)[0])

    def test_two_policies_of_one_kind(self):
        text = (
            'version = 1\norg_id = "o"\n[policy.a]\nkind = "screen_lock"\nvalue = 5\nenforce = true\n'
            '[policy.b]\nkind = "screen_lock"\nvalue = 30\nenforce = true\n'
        )
        errors = errors_of(text)
        self.assertEqual(len(errors), 1)
        self.assertIn("policy b has the same kind screen_lock as policy a (line 3)", errors[0])
        self.assertTrue(errors[0].startswith(f"{line_of(text, '[policy.b]')}:"))

    def test_validate_policy_on_a_policy_built_in_code(self):
        good = vp.parse_policy(VALID).policy
        self.assertEqual(vp.validate_policy(good), [])
        twice = dataclasses.replace(
            good, items=good.items + (dataclasses.replace(good.get("screen_lock"), id="zzz"),)
        )
        self.assertTrue(any("same kind" in p.message for p in vp.validate_policy(twice)))
        broken = dataclasses.replace(good.get("screen_lock"), value=500)
        self.assertTrue(vp.validate_policy(dataclasses.replace(good, items=(broken,))))
        unsorted = dataclasses.replace(good.get("allowed_flatpaks"), value=("org.b.A", "org.a.A"))
        self.assertTrue(vp.validate_policy(dataclasses.replace(good, items=(unsorted,))))


class Duplicates(Files):
    def test_a_key_written_twice(self):
        text = one("screen_lock", "5", extra="value = 10\n")
        errors = errors_of(text)
        self.assertEqual(errors, [f"{text.count(chr(10))}:a key or a table is written twice"])

    def test_a_table_written_twice(self):
        text = one("screen_lock", "5") + '[policy.p]\nkind = "screen_lock"\n'
        self.assertIn("written twice", errors_of(text)[0])

    def test_a_key_twice_in_the_top_part(self):
        text = VALID.replace('org_id = "example-org"', 'org_id = "a"\norg_id = "b"')
        self.assertIn("written twice", errors_of(text)[0])
        self.assertTrue(errors_of(text)[0].startswith("3:"))

    def test_a_key_twice_through_a_dotted_key_and_a_table(self):
        text = 'version = 1\norg_id = "o"\npolicy.p.kind = "screen_lock"\n[policy.p]\nkind = "screen_lock"\n'
        self.assertIn("written twice", errors_of(text)[0])

    def test_a_key_twice_in_an_inline_table(self):
        text = 'version = 1\norg_id = "o"\n[policy]\np = { kind = "screen_lock", kind = "screen_lock" }\n'
        self.assertIn("written twice", errors_of(text)[0])

    def test_a_key_twice_that_differs_only_in_quotes(self):
        text = one("screen_lock", "5", extra='"value" = 6\n')
        self.assertIn("written twice", errors_of(text)[0])

    def test_syntax_errors_have_a_line(self):
        for text in (
            "version = \n",
            "version = 1\n[policy.p\n",
            "= 1\n",
            'a = "unterminated\n',
            "a = [1,\n",
            "[[policy]]\n[policy.x]\n",
        ):
            with self.subTest(text):
                result = vp.parse_policy(text)
                self.assertIsNone(result.policy)
                self.assertTrue(result.errors[0].line, result.errors[0])


class UnicodeDecoys(Files):
    def test_bidi_and_invisible_characters_anywhere(self):
        chars = (
            ("RLO", "\u202e"),
            ("LRI", "\u2066"),
            ("ZWSP", "\u200b"),
            ("BOM", "\ufeff"),
            ("WJ", "\u2060"),
            ("tag", "\U000e0041"),
            ("LS", "\u2028"),
            ("PS", "\u2029"),
            ("NEL", "\x85"),
            ("DEL", "\x7f"),
            ("ESC", "\x1b"),
            ("private", "\ue000"),
            ("unassigned", "\u0378"),
        )
        for name, ch in chars:
            for place in ("comment", "string", "key"):
                with self.subTest(name=name, place=place):
                    if place == "comment":
                        text = VALID + f"# a{ch}b\n"
                    elif place == "string":
                        text = one("screen_lock", "5", extra=f'reason = "a{ch}b"\n')
                    else:
                        text = VALID + f"a{ch}b = 1\n"
                    result = vp.parse_policy(text)
                    self.assertIsNone(result.policy, name)
                    self.assertTrue(
                        printable(" ".join(str(p) for p in result.problems)), result.problems
                    )

    def test_an_escape_in_a_string_is_checked_after_it_is_decoded(self):
        for escape in ("\\u202e", "\\u200b", "\\u001b", "\\U000e0041", "\\u2028"):
            with self.subTest(escape):
                errors = errors_of(one("screen_lock", "5", extra=f'reason = "a{escape}b"\n'))
                self.assertIn("reason has a control, invisible or unassigned character", errors[0])

    def test_the_bidi_message_names_the_line_and_does_not_print_the_character(self):
        text = VALID + "# gate \u202e evil\n"
        result = vp.parse_policy(text)
        self.assertEqual(result.errors[0].line, line_of(text, "gate"))
        self.assertIn("U+202E", result.errors[0].message)
        self.assertNotIn("\u202e", str(result.errors[0]))

    def test_the_byte_order_mark_and_bad_bytes(self):
        self.assertIn("byte order mark", errors_of(b"\xef\xbb\xbf" + VALID.encode())[0])
        self.assertIn("not UTF-8", errors_of(b"version = 1\n\xff\xfe\n")[0])
        self.assertIn("not UTF-8", errors_of(VALID.encode("utf-16"))[0])
        self.assertTrue(errors_of(VALID.replace("\n", "\r")))
        self.assertTrue(errors_of(b"a = 1\x00\n"))

    def test_a_reason_must_be_in_the_nfc_form(self):
        text = one("screen_lock", "5", extra='reason = "e\u0301t\u00e9"\n')
        self.assertIn("not in the normalised (NFC) form", errors_of(text)[0])
        self.assertTrue(
            vp.parse_policy(one("screen_lock", "5", extra='reason = "\u00e9t\u00e9"\n')).ok
        )

    def test_look_alike_letters_in_an_app_id(self):
        for fake in (
            "org.ex\u0430mple.App",
            "\u043erg.example.App",
            "org.example.\u0391pp",
            "org.example.App\u0131",
            "\uff4f\uff52\uff47.example.App",
            "org.example.\uff21pp",
        ):
            with self.subTest(fake):
                self.assertIn(
                    "not ASCII", errors_of(one("blocked_flatpaks", json.dumps([fake])))[0]
                )

    def test_an_org_id_that_mixes_alphabets(self):
        for org in (
            "Acme",
            "\u0410cme",
            "\u0420aul Smith",
            "РомашкаPro",
            "Ελλάδα Office",
            "\u0391BC",
        ):
            with self.subTest(org):
                text = VALID.replace("example-org", org)
                if org in ("Acme", "Ελλάδα Office"):
                    self.assertTrue(vp.parse_policy(text).ok)
                else:
                    self.assertIn("mixes alphabets", errors_of(text)[0])

    def test_the_homoglyph_forms_of_an_at_sign(self):
        for at in ("@", "\uff20", "\ufe6b"):
            self.assertTrue(errors_of(VALID.replace("example-org", f"boss{at}example")), at)

    def test_clean_escapes_what_a_terminal_would_act_on(self):
        shown = vp.clean("a\u202eb\x1b[31m\u00a0c\ud800\U000e0041" + "x" * 500, limit=60)
        self.assertTrue(printable(shown))
        self.assertLessEqual(len(shown), 60)
        self.assertIn("\\u202e", shown)
        self.assertEqual(vp.clean("a\\b"), "a\\\\b")
        self.assertIn("\\U000e0041", vp.clean("\U000e0041"))


def hard(policy: vp.Policy) -> list[vp.Problem]:
    return [p for p in vp.validate_policy(policy) if p.is_error]


class Merge(Files):
    def policy(self, kind: str, value: str, enforce: bool = True, extra: str = "") -> vp.Policy:
        result = vp.parse_policy(one(kind, value, "true" if enforce else "false", extra))
        self.assertTrue(result.ok, result.problems)
        return result.policy

    def merged(
        self, kind: str, a: str, b: str, enforce_a: bool = True, enforce_b: bool = True
    ) -> vp.Item:
        result = vp.merge(self.policy(kind, a, enforce_a), self.policy(kind, b, enforce_b))
        self.assertEqual(hard(result.policy), [])
        return result.policy.get(kind)

    def test_the_stricter_wins_for_each_kind(self):
        def win(s, e):
            return vp.Window(s * 60, e * 60)

        table = [
            ("removable_media", '"allow"', '"block"', "block"),
            ("removable_media", '"read_only"', '"allow"', "read_only"),
            ("removable_media", '"block"', '"read_only"', "block"),
            ("screen_lock", "30", "5", 5),
            ("screen_lock", "5", "30", 5),
            ("disk_encryption", '"optional"', '"required"', "required"),
            ("disk_encryption", '"required"', '"optional"', "required"),
            ("allowed_flatpaks", '["org.a.A", "org.b.B"]', '["org.b.B", "org.c.C"]', ("org.b.B",)),
            ("allowed_flatpaks", '["org.a.A"]', '["org.c.C"]', ()),
            ("blocked_flatpaks", '["org.a.A"]', '["org.b.B"]', ("org.a.A", "org.b.B")),
            ("vpn_required", "false", "true", True),
            ("vpn_required", "true", "false", True),
            ("vpn_required", "false", "false", False),
            ("browser_policy", '"default"', '"no_extensions"', "no_extensions"),
            ("browser_policy", '"no_extensions"', '"managed_extensions"', "no_extensions"),
            (
                "update_window",
                '{ start = "02:00", end = "06:00" }',
                '{ start = "03:00", end = "08:00" }',
                win(3, 6),
            ),
        ]
        for kind, a, b, expected in table:
            with self.subTest(kind=kind, a=a, b=b):
                self.assertEqual(self.merged(kind, a, b).value, expected)

    def test_only_an_enforced_policy_counts(self):
        item = self.merged("screen_lock", "30", "5", True, False)
        self.assertEqual((item.value, item.enforce), (30, True))
        item = self.merged("screen_lock", "30", "5", False, True)
        self.assertEqual((item.value, item.enforce), (5, True))
        item = self.merged("screen_lock", "30", "5", False, False)
        self.assertEqual((item.value, item.enforce), (5, False))

    def test_a_kind_in_one_file_is_copied_and_the_reason_goes_with_the_value(self):
        base = vp.parse_policy(VALID).policy
        other = self.policy("screen_lock", "3", extra='reason = "Stricter rule"\n')
        result = vp.merge(base, other)
        self.assertEqual(result.policy.get("screen_lock").value, 3)
        self.assertEqual(result.policy.get("screen_lock").reason, "Stricter rule")
        self.assertEqual(result.policy.get("vpn_required"), base.get("vpn_required"))
        self.assertEqual(len(result.policy.items), len(base.items))

    def test_equal_values_keep_both_reasons_in_a_fixed_order(self):
        a = self.policy("screen_lock", "5", extra='reason = "b rule"\n')
        b = self.policy("screen_lock", "5", extra='reason = "a rule"\n')
        self.assertEqual(vp.merge(a, b).policy.items[0].reason, "a rule / b rule")
        self.assertEqual(vp.merge(b, a).policy.items[0].reason, "a rule / b rule")

    def test_a_blocked_app_is_taken_out_of_the_allowed_list(self):
        base = self.policy("allowed_flatpaks", '["org.a.A", "org.b.B"]')
        override = self.policy("blocked_flatpaks", '["org.b.B"]')
        result = vp.merge(base, override)
        self.assertEqual(result.policy.get("allowed_flatpaks").value, ("org.a.A",))
        self.assertEqual(result.policy.get("blocked_flatpaks").value, ("org.b.B",))
        self.assertIn("taken out of allowed_flatpaks", result.notes[0])
        self.assertEqual(hard(result.policy), [])

    def test_a_blocked_list_that_is_advice_only_takes_nothing_out(self):
        base = self.policy("allowed_flatpaks", '["org.a.A", "org.b.B"]')
        override = self.policy("blocked_flatpaks", '["org.b.B"]', False)
        result = vp.merge(base, override)
        self.assertEqual(result.policy.get("allowed_flatpaks").value, ("org.a.A", "org.b.B"))
        self.assertFalse([n for n in result.notes if "taken out" in n])
        self.assertEqual(hard(result.policy), [])

    def test_windows_that_do_not_meet_cannot_be_merged(self):
        a = self.policy("update_window", '{ start = "01:00", end = "03:00" }')
        b = self.policy("update_window", '{ start = "03:00", end = "05:00" }')
        with self.assertRaisesRegex(vp.MergeError, "do not overlap"):
            vp.merge(a, b)
        c = self.policy("update_window", '{ start = "02:50", end = "05:00" }')
        with self.assertRaisesRegex(vp.MergeError, "do not overlap by at least 15"):
            vp.merge(a, c)

    def test_other_organisations_and_broken_policies_are_refused(self):
        a = self.policy("screen_lock", "5")
        b = dataclasses.replace(a, org_id="another-org")
        with self.assertRaisesRegex(vp.MergeError, "different organisations"):
            vp.merge(a, b)
        broken = dataclasses.replace(a, items=(dataclasses.replace(a.items[0], value=0),))
        with self.assertRaisesRegex(vp.MergeError, "not valid"):
            vp.merge(a, broken)
        with self.assertRaisesRegex(vp.MergeError, "nothing to merge"):
            vp.merge_all([])

    def test_two_lists_that_together_are_too_long(self):
        a = ", ".join(f'"org.a.A{n}"' for n in range(150))
        b = ", ".join(f'"org.b.B{n}"' for n in range(150))
        with self.assertRaisesRegex(vp.MergeError, "not valid"):
            vp.merge(
                self.policy("blocked_flatpaks", f"[{a}]"), self.policy("blocked_flatpaks", f"[{b}]")
            )

    def test_the_same_id_for_two_kinds_gets_a_new_id(self):
        a = self.policy("screen_lock", "5")
        b = self.policy("vpn_required", "true")
        result = vp.merge(a, b)
        self.assertEqual([i.id for i in result.policy.items], ["p", "vpn-required"])
        self.assertIn("was used for two kinds", result.notes[0])

    def test_merge_all_goes_from_left_to_right(self):
        parts = [self.policy("screen_lock", v) for v in ("30", "10", "20")]
        self.assertEqual(vp.merge_all(parts).policy.items[0].value, 10)
        self.assertEqual(vp.merge_all(parts[:1]).policy, parts[0])

    def random_policy(self, rng: random.Random) -> vp.Policy:
        windows = [(60, 180), (90, 300), (0, 120), (100, 400)]
        apps = [f"org.t.A{n}" for n in range(6)]
        choices = {
            "removable_media": lambda: rng.choice(vp.REMOVABLE),
            "screen_lock": lambda: rng.randint(1, 120),
            "disk_encryption": lambda: rng.choice(vp.ENCRYPTION),
            "allowed_flatpaks": lambda: tuple(sorted(rng.sample(apps, rng.randint(0, 6)))),
            "blocked_flatpaks": lambda: tuple(sorted(rng.sample(apps, rng.randint(0, 3)))),
            "vpn_required": lambda: rng.random() < 0.5,
            "browser_policy": lambda: rng.choice(vp.BROWSER),
            "update_window": lambda: vp.Window(*rng.choice(windows)),
        }
        items = [
            vp.Item(
                kind.replace("_", "-"),
                kind,
                make(),
                rng.random() < 0.7,
                rng.choice(["", "one", "two"]),
            )
            for kind, make in choices.items()
            if rng.random() < 0.6
        ]
        policy = vp.Policy("example-org", tuple(sorted(items, key=lambda i: i.id)))
        allowed, blocked = policy.get("allowed_flatpaks"), policy.get("blocked_flatpaks")
        if allowed and blocked and set(allowed.value) & set(blocked.value):
            keep = tuple(x for x in allowed.value if x not in blocked.value)
            items = [
                dataclasses.replace(i, value=keep) if i is allowed else i for i in policy.items
            ]
            policy = vp.Policy("example-org", tuple(items))
        return policy

    @staticmethod
    def core(policy: vp.Policy) -> list[tuple]:
        return [(i.id, i.kind, i.value, i.enforce) for i in policy.items]

    @staticmethod
    def try_merge(a: vp.Policy, b: vp.Policy) -> vp.Policy | None:
        try:
            return vp.merge(a, b).policy
        except vp.MergeError:
            return None

    def test_properties_of_the_merge_on_random_policies(self):
        rng = random.Random(1741)
        merged_count = 0
        for _round in range(300):
            a, b, c = (self.random_policy(rng) for _ in range(3))
            self.assertEqual(hard(a), [])
            ab, ba = self.try_merge(a, b), self.try_merge(b, a)
            self.assertEqual(ab is None, ba is None)
            if ab is None:
                continue
            merged_count += 1
            self.assertEqual(hard(ab), [])
            self.assertEqual(self.core(ab), self.core(ba))  # commutative
            self.assertEqual(self.core(vp.merge(a, a).policy), self.core(a))  # idempotent
            for side in (a, b):  # never weaker than an enforced input
                for item in side.items:
                    if not item.enforce:
                        continue
                    got = ab.get(item.kind)
                    self.assertTrue(got.enforce)
                    if item.kind == "allowed_flatpaks":
                        self.assertTrue(set(got.value) <= set(item.value))
                    elif item.kind == "blocked_flatpaks":
                        self.assertTrue(set(got.value) >= set(item.value))
                    else:
                        self.assertEqual(vp._stricter(item.kind, got.value, item.value), got.value)
            left = self.try_merge(ab, c)
            bc = self.try_merge(b, c)
            right = self.try_merge(a, bc) if bc else None
            self.assertEqual(left is None, right is None)  # associative
            if left is not None:
                self.assertEqual(self.core(left), self.core(right))
        self.assertGreater(merged_count, 100)


class Dump(Files):
    def test_the_canonical_text_reads_back_the_same(self):
        policy = vp.parse_policy(VALID).policy
        text = vp.dump_policy(policy)
        again = vp.parse_policy(text)
        self.assertTrue(again.ok, again.problems)
        self.assertEqual(again.policy, policy)
        self.assertEqual(vp.dump_policy(again.policy), text)

    def test_random_policies_read_back_the_same(self):
        rng = random.Random(7)
        maker = Merge("test_the_stricter_wins_for_each_kind").random_policy
        for _round in range(100):
            policy = maker(rng)
            self.assertEqual(vp.parse_policy(vp.dump_policy(policy)).policy, policy)

    def test_strings_are_escaped(self):
        text = one("screen_lock", "5", extra='reason = "say \\"hi\\" \\\\ ok"\n')
        policy = vp.parse_policy(text).policy
        self.assertEqual(policy.items[0].reason, 'say "hi" \\ ok')
        self.assertEqual(vp.parse_policy(vp.dump_policy(policy)).policy, policy)

    def test_the_policy_as_plain_data(self):
        data = vp.policy_to_dict(vp.parse_policy(VALID).policy)
        self.assertEqual(data["policy"]["updates"]["value"], {"start": "02:00", "end": "05:00"})
        self.assertEqual(
            data["policy"]["allow"]["value"], ["org.example.Mail", "org.example.Notes"]
        )
        json.dumps(data)


class Languages(Files):
    def policy_text(self, lang: str) -> str:
        return VALID.replace("example-org", ORGS[lang]).replace("Office rule", REASONS[lang])

    def test_the_texts_are_in_the_nfc_form(self):
        for lang in LANGS:
            for text in (ORGS[lang], REASONS[lang]):
                self.assertEqual(unicodedata.normalize("NFC", text), text, lang)

    def test_an_organisation_and_a_reason_in_each_language(self):
        for lang in LANGS:
            with self.subTest(lang):
                result = vp.parse_policy(self.policy_text(lang))
                self.assertTrue(result.ok, result.problems)
                self.assertEqual(result.policy.org_id, ORGS[lang])
                self.assertEqual(result.policy.get("screen_lock").reason, REASONS[lang])
                self.assertEqual(
                    vp.parse_policy(vp.dump_policy(result.policy)).policy, result.policy
                )

    def test_each_language_through_the_command_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            for lang in LANGS:
                with self.subTest(lang):
                    path = Path(tmp) / f"{lang}.toml"
                    path.write_text(self.policy_text(lang), encoding="utf-8")
                    code, out, err = self.check_cli("check", str(path), "--json")
                    self.assertEqual((code, err), (0, ""))
                    data = json.loads(out)
                    self.assertEqual(data["policy"]["org_id"], ORGS[lang])
                    self.assertTrue(out.isascii())  # JSON escapes the letters
                    code, out, _err = self.check_cli("check", str(path))
                    self.assertEqual(code, 0)
                    self.assertTrue(printable(out))

    def test_look_alike_letters_in_each_language(self):
        swap = {"a": "\u0430", "e": "\u0435", "o": "\u043e", "c": "\u0441", "p": "\u0440"}
        back = {v: k for k, v in swap.items()}
        for lang in LANGS:
            with self.subTest(lang):
                org = ORGS[lang]
                table = back if lang == "uk" else swap
                index = next(n for n, ch in enumerate(org) if ch in table)
                fake = org[:index] + table[org[index]] + org[index + 1 :]
                errors = errors_of(self.policy_text(lang).replace(org, fake))
                self.assertIn("mixes alphabets", errors[0])

    def test_a_bidi_mark_in_the_reason_of_each_language(self):
        for lang in LANGS:
            with self.subTest(lang):
                text = self.policy_text(lang).replace(REASONS[lang], REASONS[lang] + "\u202e")
                result = vp.parse_policy(text)
                self.assertIsNone(result.policy)
                self.assertTrue(printable(str(result.errors[0])))

    def test_a_reason_in_each_language_that_is_too_long(self):
        for lang in LANGS:
            with self.subTest(lang):
                text = self.policy_text(lang).replace(REASONS[lang], (REASONS[lang] + " ") * 12)
                self.assertIn("longer than 500", errors_of(text)[0])

    def test_messages_are_english_keys_and_a_missing_catalogue_changes_nothing(self):
        for lang in LANGS:
            with mock.patch.dict(os.environ, {"LANGUAGE": lang, "LANG": lang + ".UTF-8"}):
                self.assertEqual(vp._("unknown key {key}"), "unknown key {key}")
                self.assertIn("unknown key extra", errors_of(VALID + "extra = 1\n")[0])


class Command(Files):
    def write(self, tmp: str, text: str | bytes, name: str = "policy.toml") -> str:
        path = Path(tmp) / name
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return str(path)

    def test_exit_codes_of_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            good = self.write(tmp, VALID)
            bad = self.write(tmp, VALID + "extra = 1\n", "bad.toml")
            advice = self.write(tmp, one("screen_lock", "5", "false"), "advice.toml")
            code, out, err = self.check_cli("check", good)
            self.assertEqual((code, err), (0, ""))
            self.assertIn(": ok, 8 policies, 0 warnings", out)
            code, out, err = self.check_cli("check", bad)
            self.assertEqual((code, err), (1, ""))
            self.assertRegex(out, r"bad.toml:\d+: error: unknown key extra")
            self.assertIn("1 errors, 0 warnings", out)
            self.assertEqual(self.check_cli("check", advice)[0], 0)
            self.assertEqual(self.check_cli("check", advice, "--strict")[0], 1)

    def test_exit_code_2_for_a_file_that_cannot_be_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = self.write(tmp, VALID)
            link = Path(tmp) / "link.toml"
            link.symlink_to(target)
            fifo = Path(tmp) / "fifo.toml"
            os.mkfifo(fifo)
            big = self.write(tmp, b"#" * (vp.MAX_BYTES + 1), "big.toml")
            cases = {
                "missing": str(Path(tmp) / "nothing.toml"),
                "folder": tmp,
                "link": str(link),
                "fifo": str(fifo),
                "big": big,
                "device": "/dev/null",
            }
            for name, path in cases.items():
                with self.subTest(name):
                    code, out, err = self.check_cli("check", path)
                    self.assertEqual((code, out), (2, ""), err)
                    self.assertTrue(err.strip() and printable(err))

    def test_exit_code_2_for_a_wrong_call(self):
        for argv in (
            [],
            ["check"],
            ["frobnicate"],
            ["check", "a", "b"],
            ["check", "--nope", "x"],
            ["merge"],
        ):
            with self.subTest(argv), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(vp.main(argv), 2)

    def test_non_utf8_content_is_a_problem_not_an_unreadable_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, b"version = 1\n\xff\n")
            code, out, _err = self.check_cli("check", path)
            self.assertEqual(code, 1)
            self.assertIn("not UTF-8", out)

    def test_json_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = self.write(tmp, VALID + "extra = 1\n")
            code, out, _err = self.check_cli("check", bad, "--json")
            data = json.loads(out)
            self.assertEqual(
                (code, data["ok"], data["errors"], data["policy"]), (1, False, 1, None)
            )
            self.assertEqual(data["problems"][0]["line"], line_of(VALID + "extra = 1\n", "extra"))
            good = self.write(tmp, VALID, "good.toml")
            code, out, _err = self.check_cli("check", good, "--json")
            data = json.loads(out)
            self.assertEqual((code, data["ok"], data["format"]), (0, True, 1))
            self.assertEqual(data["policy"]["policy"]["lock"]["value"], 5)

    def test_the_file_name_is_escaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, VALID + "x = 1\n", "a\u202eb\x1b[31m.toml")
            code, out, _err = self.check_cli("check", path)
            self.assertEqual(code, 1)
            self.assertTrue(printable(out))
            self.assertIn("\\u202e", out)

    def test_merge_prints_the_merged_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self.write(tmp, VALID, "base.toml")
            over = self.write(tmp, one("screen_lock", "3"), "over.toml")
            code, out, err = self.check_cli("merge", base, over)
            self.assertEqual((code, err), (0, ""))
            merged = vp.parse_policy(out)
            self.assertTrue(merged.ok, merged.problems)
            self.assertEqual(merged.policy.get("screen_lock").value, 3)
            self.assertEqual(merged.policy.get("vpn_required").value, True)

    def test_merge_refuses_what_check_refuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = self.write(tmp, VALID, "base.toml")
            bad = self.write(tmp, VALID + "extra = 1\n", "bad.toml")
            code, out, err = self.check_cli("merge", base, bad)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("unknown key extra", err)
            other = self.write(tmp, VALID.replace("example-org", "other-org"), "other.toml")
            code, out, err = self.check_cli("merge", base, other)
            self.assertEqual((code, out), (1, ""))
            self.assertIn("different organisations", err)
            code, _out, _err = self.check_cli("merge", base, str(Path(tmp) / "nothing.toml"))
            self.assertEqual(code, 2)

    def test_check_changes_nothing_and_starts_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, VALID)

            def snapshot():
                return sorted(
                    (p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in Path(tmp).iterdir()
                )

            before = snapshot()
            boom = AssertionError("must not be called")
            with (
                mock.patch.object(subprocess, "Popen", side_effect=boom),
                mock.patch.object(socket, "socket", side_effect=boom),
                mock.patch.object(os, "system", side_effect=boom),
                mock.patch.object(os, "unlink", side_effect=boom),
                mock.patch.object(os, "rename", side_effect=boom),
                mock.patch.object(os, "mkdir", side_effect=boom),
            ):
                self.assertEqual(self.check_cli("check", path)[0], 0)
                self.assertEqual(self.check_cli("check", path, "--json")[0], 0)
                self.assertEqual(self.check_cli("merge", path, path)[0], 0)
            self.assertEqual(before, snapshot())

    def test_the_file_is_opened_read_only_without_following_links(self):
        calls = []
        real = os.open

        def spy(path, flags, *args, **kwargs):
            calls.append(flags)
            return real(path, flags, *args, **kwargs)

        with tempfile.TemporaryDirectory() as tmp:
            path = self.write(tmp, VALID)
            with mock.patch.object(os, "open", spy):
                vp.load_policy(path)
        self.assertEqual(len(calls), 1)
        self.assertTrue(calls[0] & os.O_NOFOLLOW)
        self.assertTrue(calls[0] & os.O_NONBLOCK)
        self.assertFalse(
            calls[0] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
        )


# The hostile corpus: every entry is refused (False) or accepted on purpose (True).
def _corpus() -> list[tuple[str, str | bytes, bool]]:
    return [
        ("empty", "", False),
        ("only a comment", "# nothing\n", False),
        ("long key", "k" * 100000 + " = 1\n", False),
        ("long string", VALID + 'x = "' + "a" * 200000 + '"\n', False),
        (
            "long line in a policy",
            one("screen_lock", "5", extra='reason = "' + "я" * 20000 + '"\n'),
            False,
        ),
        ("many tables", "".join(f"[t{n}]\n" for n in range(20000)), False),
        ("many dotted parts", "[" + ".".join("a" for _ in range(5000)) + "]\n", False),
        ("deep arrays", "a = " + "[" * 50000 + "]" * 50000 + "\n", False),
        ("deep arrays over many lines", "a = " + "[\n" * 60000 + "]\n" * 60000, False),
        ("deep inline tables", "a = " + "{a=" * 30000 + "1" + "}" * 30000 + "\n", False),
        ("array of tables bomb", "[[a]]\n" * 50000, False),
        (
            "huge integer",
            "version = 1\norg_id = 'o'\n[policy.p]\nkind = 'screen_lock'\nvalue = "
            + "9" * 5000
            + "\nenforce = true\n",
            False,
        ),
        ("huge float", "a = 1e999999\n", False),
        ("nan", "a = nan\n", False),
        ("unterminated multi-line string", 'a = """\n' + "x\n" * 1000, False),
        ("unterminated array", "a = [\n" + '"x",\n' * 1000, False),
        ("quotes forever", "'" * 100000 + "\n", False),
        ("backslashes", 'a = "' + "\\" * 100001 + '"\n', False),
        ("nul", "a = 1\x00\n", False),
        ("lone surrogate escape", one("screen_lock", "5", extra='reason = "\\ud800"\n'), False),
        ("rlo in a comment", VALID + "# \u202e\n", False),
        ("zero width in a key", VALID + "a\u200bb = 1\n", False),
        ("lookalike org id", VALID.replace("example-org", "\u0435\u0445ample-org"), False),
        ("lookalike app id", one("blocked_flatpaks", '["org.ex\u0430mple.App"]'), False),
        ("fullwidth slash path", one("removable_media", '"\uff0fetc/passwd"'), False),
        ("percent path", one("removable_media", '"%2e%2e%2f%2e%2e%2froot"'), False),
        ("double percent path", one("removable_media", '"%252e%252e/root"'), False),
        ("dotdot in a list", one("blocked_flatpaks", '["../../etc/shadow"]'), False),
        ("dotdot in a window", one("update_window", '{ start = "../x", end = "05:00" }'), False),
        ("windows path", one("removable_media", '"C:\\\\Users\\\\x"'), False),
        ("unc path", one("removable_media", '"\\\\\\\\host\\\\share"'), False),
        ("home path", one("removable_media", '"/srv/share/docs"'), False),
        ("key twice", one("screen_lock", "5", extra="value = 6\n"), False),
        ("table twice", one("screen_lock", "5") + '[policy.p]\nkind = "screen_lock"\n', False),
        ("dotted and table", one("screen_lock", "5") + "policy.p.value = 7\n", False),
        ("proto key", VALID + '__proto__ = "x"\n[policy.__proto__]\nkind = "screen_lock"\n', False),
        ("constructor key", VALID + "constructor = 1\n", False),
        ("shell in a value", one("removable_media", '"$(reboot)"'), False),
        ("backticks in a value", one("removable_media", '"\u0060reboot\u0060"'), False),
        (
            "format string in a reason",
            one("screen_lock", "5", extra='reason = "{0} %s {key} {__class__}"\n'),
            True,
        ),
        (
            "markup in a reason",
            one("screen_lock", "5", extra='reason = "<img src=x onerror=alert(1)>"\n'),
            True,
        ),
        ("ansi text in a reason", one("screen_lock", "5", extra='reason = "\\u001b[2J"\n'), False),
        ("newline in a reason", one("screen_lock", "5", extra='reason = "a\\nb"\n'), False),
        ("bom", "\ufeff" + VALID, False),
        ("utf16", VALID.encode("utf-16"), False),
        ("latin-1 bytes", b"version = 1\norg_id = '\xe9'\n", False),
        ("only newlines", "\n" * 100000, False),
        ("cr only", "a = 1\r" * 1000, False),
        ("a policy of every kind", VALID, True),
        ("crlf", VALID.replace("\n", "\r\n"), True),
        ("tabs", VALID.replace("= ", "=\t"), True),
        ("comment storm", VALID + "# x\n" * 40000, True),
        ("one small policy", one("screen_lock", "5"), True),
    ]


CORPUS = _corpus()


class HostileCorpus(Files):
    def test_every_entry_is_handled_in_a_short_time_without_a_crash(self):
        for name, data, accepted in CORPUS:
            with self.subTest(name):
                started = time.monotonic()
                try:
                    result = vp.parse_policy(data, where=name)
                except BaseException as err:  # noqa: BLE001 - the point is that nothing escapes
                    self.fail(f"{name}: {err!r}")
                self.assertLess(time.monotonic() - started, 5.0, name)
                self.assertEqual(result.ok, accepted, (name, result.problems[:3]))
                for problem in result.problems:
                    self.assertTrue(printable(str(problem)), (name, str(problem)))
                    self.assertLessEqual(len(str(problem)), 600)
                self.assertLessEqual(len(result.problems), vp.MAX_PROBLEMS + 1)

    def test_every_entry_through_the_command_line_prints_only_plain_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            for index, (name, data, accepted) in enumerate(CORPUS):
                with self.subTest(name):
                    path = Path(tmp) / f"c{index}.toml"
                    path.write_bytes(
                        data if isinstance(data, bytes) else data.encode("utf-8", "surrogatepass")
                    )
                    code, out, err = self.check_cli("check", str(path))
                    expected = 0 if accepted else (2 if path.stat().st_size > vp.MAX_BYTES else 1)
                    self.assertEqual(code, expected, (name, out[:300], err))
                    self.assertTrue(printable(out + err), name)

    def test_what_is_accepted_reads_back_the_same(self):
        for name, data, accepted in CORPUS:
            if accepted:
                with self.subTest(name):
                    policy = vp.parse_policy(data).policy
                    self.assertEqual(vp.parse_policy(vp.dump_policy(policy)).policy, policy)

    def test_mutations_of_a_good_file_never_crash_and_what_passes_is_sound(self):
        rng = random.Random(20261215)
        nasty = [
            "\u202e",
            "\u200b",
            "\x00",
            "\x1b",
            "\ufeff",
            "/",
            "..",
            "%2e",
            '"',
            "'",
            '"""',
            "[",
            "]",
            "{",
            "}",
            "=",
            "#",
            "\\",
            "\n",
            "\r",
            "é",
            "\u0430",
            "\uff20",
            "\U0001f600",
            "9" * 30,
        ]
        base = VALID.encode("utf-8")
        accepted = 0
        for _round in range(600):
            data = bytearray(base)
            for _step in range(rng.randint(1, 5)):
                spot = rng.randrange(len(data) + 1)
                kind = rng.randrange(5)
                if kind == 0:
                    del data[spot : spot + rng.randint(1, 30)]
                elif kind == 1:
                    data[spot:spot] = rng.choice(nasty).encode("utf-8")
                elif kind == 2 and data:
                    data[min(spot, len(data) - 1)] ^= 1 << rng.randrange(8)
                elif kind == 3 and data:
                    start = rng.randrange(len(data))
                    data[spot:spot] = data[start : start + rng.randint(1, 80)]
                else:
                    del data[spot:]
            result = vp.parse_policy(bytes(data))
            for problem in result.problems:
                self.assertTrue(printable(str(problem)), str(problem))
            if result.ok:
                accepted += 1
                self.assertEqual([p for p in vp.validate_policy(result.policy) if p.is_error], [])
                self.assertEqual(
                    vp.parse_policy(vp.dump_policy(result.policy)).policy, result.policy
                )
        self.assertGreater(accepted, 0)

    def test_the_big_files_are_quick(self):
        big = VALID + "".join(f"# line {n}\n" for n in range(20000))
        shapes = [big, "[a]\n", "a = " + "[" * 300000, '"' * 200000, "a=" + "'''" * 60000]
        for index, text in enumerate(shapes):
            started = time.monotonic()
            vp.parse_policy(text[: vp.MAX_BYTES])
            self.assertLess(time.monotonic() - started, 3.0, index)


class Source(Files):
    def test_it_only_reads_and_starts_nothing(self):
        words = (
            "subprocess",
            "os.system",
            "socket",
            "urllib",
            "http",
            "shutil",
            "ctypes",
            "pickle",
            "marshal",
            "importlib",
            "__import__",
            "eval(",
            "exec(",
            ".write(",
            "tempfile",
            "unlink",
            "rename",
            "mkdir",
            "chmod",
            "chown",
            "remove(",
            "truncate",
            "environ",
            "getenv",
            "getpass",
        )
        for word in words:
            self.assertNotIn(word, SOURCE, word)
        self.assertEqual(re.findall(r"os\.open\(([^)]*)\)", SOURCE), ["path, flags"])
        self.assertIn("os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK", SOURCE)
        self.assertEqual(re.findall(r"(?<![\w.])open\(", SOURCE), [])
        self.assertEqual(re.findall(r"(?<!re\.)compile\(", SOURCE), [])

    def test_only_the_standard_library_is_imported(self):
        names = set()
        for node in ast.walk(ast.parse(SOURCE)):
            if isinstance(node, ast.Import):
                names |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                names.add((node.module or "").split(".")[0])
        self.assertTrue(names <= set(sys.stdlib_module_names), names - set(sys.stdlib_module_names))

    def test_every_message_key_is_a_constant_english_string(self):
        keys = []
        for node in ast.walk(ast.parse(SOURCE)):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "_"
            ):
                self.assertEqual(len(node.args), 1)
                self.assertIsInstance(node.args[0], ast.Constant, ast.dump(node))
                keys.append(node.args[0].value)
        self.assertGreater(len(keys), 60)
        for key in keys:
            self.assertTrue(key.isascii() and key.isprintable(), key)

    def test_the_public_api_for_the_enrolment_bundle(self):
        names = (
            "parse_policy",
            "load_policy",
            "validate_policy",
            "merge",
            "merge_all",
            "dump_policy",
            "policy_to_dict",
            "outside_allowed_roots",
            "Policy",
            "Item",
            "Window",
            "Problem",
            "Result",
            "MergeResult",
            "InputError",
            "MergeError",
            "KINDS",
            "FORMAT_VERSION",
            "clean",
        )
        for name in names:
            self.assertIn(name, vp.__all__)
            self.assertTrue(hasattr(vp, name), name)
        result = vp.parse_policy(VALID.encode(), where="policy.toml")
        self.assertIsInstance(result, vp.Result)
        self.assertEqual(vp.FORMAT_VERSION, 1)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            result.policy.org_id = "x"  # type: ignore[misc]
        self.assertIsNone(vp.parse_policy(b"").policy)

    def test_the_tool_is_executable_and_runs_as_a_script(self):
        path = TOOLS / "vilna_policy.py"
        self.assertTrue(path.stat().st_mode & stat.S_IXUSR)
        run = subprocess.run(  # noqa: S603 - runs this repository's own tool
            [sys.executable, str(path), "check", str(TOOLS / "vilna_policy_example.toml")],
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        self.assertEqual((run.returncode, run.stderr), (0, ""))
        self.assertIn("ok, 8 policies", run.stdout)
        run = subprocess.run(  # noqa: S603
            [sys.executable, str(path), "check", str(TOOLS / "nothing.toml")],
            capture_output=True, text=True, timeout=60, check=False,
        )  # fmt: skip
        self.assertEqual(run.returncode, 2)


if __name__ == "__main__":
    unittest.main()
