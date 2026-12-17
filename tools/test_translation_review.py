#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of tools/translation_review.py and tools/translation_review.toml (D181): the schema of
the review records, the "15 languages" gate, the internal table, the command line, the 15
languages of the messages and a hostile corpus.

Every status file is made up here, in a temporary folder, except the committed
tools/translation_review.toml. Reviewer credits are invented handles. Nothing uses the
network or root.
"""

from __future__ import annotations

import datetime
import json
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import translation_review as tr  # noqa: E402

TOOL = HERE / "translation_review.py"
SHIPPED = HERE / "translation_review.toml"
TODAY = datetime.date(2026, 12, 16)
ON = {"VILNA_TRANSLATION_REVIEW": "1"}
LANGS = tr.LANGUAGES
AREAS = tr.AREAS


def entry(
    machine: bool = False,
    reviewed: bool = False,
    credit: str = "",
    date: str = "",
    share: int = 0,
    extra: str = "",
) -> str:
    return (
        f"machine = {str(machine).lower()}\n"
        f"reviewed_by_native = {str(reviewed).lower()}\n"
        f'reviewer_credit = "{credit}"\n'
        f'date = "{date}"\n'
        f"share_percent_checked = {share}\n" + extra
    )


def q(lang: str) -> str:
    return f'"{lang}"' if "@" in lang else lang


def build(
    reviewed: dict[str, tuple[str, ...]] | None = None,
    skip: set[tuple[str, str]] | None = None,
    langs: tuple[str, ...] = LANGS,
    replace: dict[tuple[str, str], str] | None = None,
    version: str = "version = 1\n",
    tail: str = "",
) -> str:
    """A status file. reviewed maps a language to the areas reviewed by a native speaker."""
    reviewed = reviewed or {}
    skip = skip or set()
    replace = replace or {}
    out = ["# made up for the tests\n", version, "\n"]
    for lang in langs:
        for area in AREAS:
            if (lang, area) in skip:
                continue
            out.append(f"[languages.{q(lang)}.{area}]\n")
            if (lang, area) in replace:
                out.append(replace[lang, area])
            elif area in reviewed.get(lang, ()):
                out.append(entry(reviewed=True, date="2026-12-01", share=100))
            else:
                out.append(entry())
            out.append("\n")
    out.append(tail)
    return "".join(out)


def codes(status: tr.Status) -> list[str]:
    return [p.code for p in status.problems]


def parse(text: str | bytes) -> tr.Status:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return tr.parse_status(data, TODAY)


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, text: str | bytes, name: str = "status.toml") -> Path:
        path = self.tmp / name
        if isinstance(text, str):
            path.write_bytes(text.encode("utf-8"))
        else:
            path.write_bytes(text)
        return path

    def run_cli(
        self, *args: str, env: dict[str, str] | None = None, stdin: bytes | None = None
    ) -> tuple[int, str, str]:
        e = dict(os.environ)
        e.pop("VILNA_TRANSLATION_REVIEW", None)
        e.update(ON if env is None else env)
        p = subprocess.run(
            [sys.executable, str(TOOL), *args],
            input=stdin,
            capture_output=True,
            env=e,
            timeout=60,
        )
        return (
            p.returncode,
            p.stdout.decode("utf-8", "replace"),
            p.stderr.decode("utf-8", "replace"),
        )


class ShippedFile(Base):
    def test_shipped_file_is_valid(self) -> None:
        status = tr.load_status(str(SHIPPED), TODAY)
        self.assertEqual(status.problems, [])
        self.assertEqual(set(status.entries), set(LANGS))
        for lang in LANGS:
            self.assertEqual(set(status.entries[lang]), set(AREAS), lang)

    def test_shipped_file_records_no_review_and_no_credit(self) -> None:
        status = tr.load_status(str(SHIPPED), TODAY)
        for lang in LANGS:
            for area in AREAS:
                e = status.entries[lang][area]
                self.assertFalse(e.reviewed_by_native, (lang, area))
                self.assertEqual(e.reviewer_credit, "", (lang, area))
        self.assertEqual(tr.counted_languages(status), [])

    def test_shipped_file_marks_machine_site_translations(self) -> None:
        status = tr.load_status(str(SHIPPED), TODAY)
        machine = {lang for lang in LANGS if status.entries[lang]["site"].machine}
        self.assertEqual(machine, {"es", "pl", "de", "fr", "it", "ro", "cs", "lt"})

    def test_shipped_file_has_licence_header_and_no_names(self) -> None:
        text = SHIPPED.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("# SPDX-License-Identifier: GPL-3.0-or-later"))
        self.assertNotIn("@", text.replace("ca@valencia", ""))

    def test_language_list_matches_adr_0009(self) -> None:
        self.assertEqual(
            LANGS,
            (
                "uk",
                "en",
                "es",
                "pl",
                "de",
                "fr",
                "it",
                "ro",
                "cs",
                "lt",
                "ca",
                "ca@valencia",
                "gl",
                "eu",
                "pt",
            ),
        )
        self.assertEqual(len(LANGS), 15)


class Schema(Base):
    def test_valid_file(self) -> None:
        status = parse(build())
        self.assertEqual(status.problems, [])
        self.assertEqual(len(status.entries), 15)

    def test_missing_area(self) -> None:
        status = parse(build(skip={("pl", "store")}))
        self.assertIn("missing_area", codes(status))
        p = next(p for p in status.problems if p.code == "missing_area")
        self.assertEqual(p.params["area"], "store")
        self.assertEqual(p.params["lang"], "pl")
        self.assertGreater(p.line, 0)

    def test_missing_gate_area_is_an_error_too(self) -> None:
        status = parse(build(skip={("uk", "site")}))
        self.assertEqual(status.errors, 1)

    def test_missing_language(self) -> None:
        status = parse(build(langs=tuple(x for x in LANGS if x != "eu")))
        self.assertEqual(codes(status), ["missing_language"])
        self.assertEqual(status.problems[0].params["lang"], "eu")

    def test_valencia_missing_is_reported_separately(self) -> None:
        status = parse(build(langs=tuple(x for x in LANGS if x != "ca@valencia")))
        self.assertEqual(codes(status), ["missing_language"])
        self.assertEqual(status.problems[0].params["lang"], "ca@valencia")

    def test_valencia_is_its_own_key(self) -> None:
        status = parse(build(reviewed={"ca": AREAS}))
        self.assertEqual(status.problems, [])
        self.assertEqual(tr.counted_languages(status), ["ca"])
        status = parse(build(reviewed={"ca@valencia": AREAS}))
        self.assertEqual(tr.counted_languages(status), ["ca@valencia"])
        self.assertFalse(status.entries["ca"]["site"].reviewed_by_native)

    def test_valencia_written_as_subtable_of_ca(self) -> None:
        text = build(langs=tuple(x for x in LANGS if x != "ca@valencia"))
        text += "[languages.ca.valencia]\n" + entry()
        status = parse(text)
        self.assertIn("unknown_area", codes(status))
        self.assertIn("missing_language", codes(status))

    def test_unknown_language(self) -> None:
        status = parse(build(tail="[languages.nl.site]\n" + entry()))
        self.assertIn("unknown_language", codes(status))

    def test_unknown_area(self) -> None:
        status = parse(build(tail="[languages.uk.docs]\n" + entry()))
        self.assertIn("unknown_area", codes(status))

    def test_unknown_field(self) -> None:
        status = parse(build(replace={("uk", "site"): entry(extra='reviewer = "x"\n')}))
        self.assertIn("unknown_field", codes(status))

    def test_unknown_top_level_key(self) -> None:
        status = parse(build(version="version = 1\nnote = 1\n"))
        self.assertIn("unknown_top", codes(status))

    def test_missing_field(self) -> None:
        body = 'machine = false\nreviewed_by_native = false\ndate = ""\n'
        status = parse(build(replace={("de", "gloxi"): body}))
        self.assertIn("missing_field", codes(status))

    def test_credit_may_be_absent_and_defaults_to_empty(self) -> None:
        body = (
            'machine = false\nreviewed_by_native = true\ndate = "2026-12-01"\n'
            "share_percent_checked = 100\n"
        )
        status = parse(build(replace={("de", "gloxi"): body}))
        self.assertEqual(status.problems, [])
        self.assertEqual(status.entries["de"]["gloxi"].reviewer_credit, "")

    def test_wrong_types(self) -> None:
        cases = {
            'machine = "yes"\nreviewed_by_native = false\ndate = ""\n'
            "share_percent_checked = 0\n": "not_bool",
            'machine = false\nreviewed_by_native = 1\ndate = ""\n'
            "share_percent_checked = 0\n": "not_bool",
            "machine = false\nreviewed_by_native = false\nreviewer_credit = 5\n"
            'date = ""\nshare_percent_checked = 0\n': "not_string",
            'machine = false\nreviewed_by_native = false\ndate = ""\n'
            'share_percent_checked = "50"\n': "not_int",
            'machine = false\nreviewed_by_native = false\ndate = ""\n'
            "share_percent_checked = 50.0\n": "not_int",
            'machine = false\nreviewed_by_native = false\ndate = ""\n'
            "share_percent_checked = true\n": "not_int",
        }
        for body, code in cases.items():
            with self.subTest(code=code, body=body):
                status = parse(build(replace={("it", "site"): body}))
                self.assertIn(code, codes(status))

    def test_share_range(self) -> None:
        for share in (-1, 101, 1000):
            with self.subTest(share=share):
                status = parse(build(replace={("it", "site"): entry(share=share)}))
                self.assertIn("bad_share", codes(status))
        for share in (0, 1, 99, 100):
            with self.subTest(share=share):
                status = parse(build(replace={("it", "site"): entry(share=share)}))
                self.assertEqual(status.problems, [])

    def test_version(self) -> None:
        self.assertIn("missing_version", codes(parse(build(version=""))))
        for v in (
            "version = 2\n",
            'version = "1"\n',
            "version = true\n",
            "version = 1.0\n",
        ):
            with self.subTest(v=v):
                self.assertIn("bad_version", codes(parse(build(version=v))))

    def test_languages_not_a_table(self) -> None:
        status = parse("version = 1\nlanguages = 3\n")
        self.assertIn("not_table", codes(status))

    def test_area_not_a_table(self) -> None:
        status = parse(
            build(replace={("es", "site"): ""}).replace("[languages.es.site]\n", "", 1) + ""
        )
        # es.site removed above is a missing area; now make it a value instead
        text = build(skip={("es", "site")}).replace(
            "[languages.es.gloxi]\n", "[languages.es.gloxi]\n", 1
        )
        status = parse(text + "")
        self.assertIn("missing_area", codes(status))
        text = build(skip={("es", "site")})
        text = text.replace("[languages.es.store]", "site = 1\n\n[languages.es.store]", 1)
        status = parse(text)
        self.assertTrue(status.errors)

    def test_missing_languages_table(self) -> None:
        self.assertIn("missing_languages", codes(parse("version = 1\n")))


class Dates(Base):
    def one(self, date_literal: str, reviewed: bool = True) -> tr.Status:
        body = (
            f"machine = false\nreviewed_by_native = {str(reviewed).lower()}\n"
            f"date = {date_literal}\nshare_percent_checked = 100\n"
        )
        return parse(build(replace={("fr", "site"): body}))

    def test_good_date(self) -> None:
        self.assertEqual(self.one('"2026-12-01"').problems, [])

    def test_wrong_formats(self) -> None:
        for d in (
            '"01.12.2026"',
            '"2026/12/01"',
            '"2026-1-1"',
            '"20261201"',
            '"2026-12-01 "',
            '" 2026-12-01"',
            '"2026-12-01T10:00:00Z"',
            '"yesterday"',
            "2026-12-01",
            "2026-12-01T10:00:00",
            "1",
            "true",
        ):
            with self.subTest(d=d):
                self.assertIn("bad_date", codes(self.one(d)))

    def test_unicode_digits_are_not_a_date(self) -> None:
        self.assertIn("bad_date", codes(self.one('"\u0662\u0660\u0662\u0666-12-01"')))

    def test_not_a_real_day(self) -> None:
        for d in (
            '"2026-02-30"',
            '"2026-13-01"',
            '"2026-00-10"',
            '"2026-04-31"',
            '"2025-02-29"',
        ):
            with self.subTest(d=d):
                self.assertIn("not_a_day", codes(self.one(d)))

    def test_leap_day(self) -> None:
        self.assertEqual(self.one('"2024-02-29"').problems, [])

    def test_future_date(self) -> None:
        self.assertIn("future_date", codes(self.one('"2026-12-17"')))
        self.assertIn("future_date", codes(self.one('"2030-01-01"')))
        self.assertEqual(self.one('"2026-12-16"').problems, [])

    def test_reviewed_without_date(self) -> None:
        self.assertIn("reviewed_no_date", codes(self.one('""', reviewed=True)))

    def test_empty_date_without_review_is_fine(self) -> None:
        self.assertEqual(self.one('""', reviewed=False).problems, [])

    def test_date_without_review_is_a_warning(self) -> None:
        status = self.one('"2026-12-01"', reviewed=False)
        self.assertEqual(status.errors, 0)
        self.assertIn("date_not_reviewed", codes(status))

    def test_old_date_is_a_warning(self) -> None:
        status = self.one('"2019-12-01"')
        self.assertEqual(status.errors, 0)
        self.assertIn("old_date", codes(status))

    def test_hidden_character_in_date(self) -> None:
        self.assertIn("hidden_chars", codes(self.one('"2026-12-01\\u200b"')))


class Credits(Base):
    def one(self, credit: str, reviewed: bool = True) -> tr.Status:
        body = entry(
            reviewed=reviewed,
            credit=credit,
            date="2026-12-01" if reviewed else "",
            share=100 if reviewed else 0,
        )
        return parse(build(replace={("cs", "gloxi"): body}))

    def test_invented_handles_pass(self) -> None:
        for c in ("", "reviewer-cs", "native reader 3", "K.", "Olena (volunteer)"):
            with self.subTest(c=c):
                self.assertEqual(self.one(c).errors, 0)

    def test_email_is_personal_data(self) -> None:
        for c in (
            "abc" + "@" + "example.org",
            "reader <" + "r" + "@" + "example.net" + ">",
            "abc" + "\uff20" + "example.org",
            "abc" + " @ " + "example.org",
            "abc" + "@" + "example",
        ):
            with self.subTest(c=c):
                status = self.one(c)
                self.assertIn("credit_email", codes(status))

    def test_obfuscated_email(self) -> None:
        self.assertIn("credit_email", codes(self.one("abc [at] example.org")))
        self.assertIn("credit_email", codes(self.one("abc (at) example dot org")))

    def test_phone_is_personal_data(self) -> None:
        for c in (
            "+" + "34 600 000 000",
            "00" + "34 600000000",
            "600" + "000000",
            "(" + "555) 010-" + "0100",
        ):
            with self.subTest(c=c):
                self.assertIn("credit_phone", codes(self.one(c)))

    def test_home_path_is_personal_data(self) -> None:
        for c in (
            "/" + "home/reader",
            "/Users/" + "reader",
            "~/" + "reader",
            "C:\\\\Users\\\\reader",
        ):
            with self.subTest(c=c):
                self.assertIn("credit_home", codes(self.one(c)))

    def test_link_or_profile(self) -> None:
        for c in ("https://example.org/reader", "www.example.org", "@reader"):
            with self.subTest(c=c):
                self.assertIn("credit_link", codes(self.one(c)))

    def test_personal_data_is_not_repeated_in_the_message(self) -> None:
        path = self.write(
            build(
                replace={
                    ("cs", "gloxi"): entry(
                        reviewed=True,
                        credit="abc" + "@" + "example.org",
                        date="2026-12-01",
                        share=100,
                    )
                }
            )
        )
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertIn("credit_email", err)
        self.assertNotIn("abc" + "@", out + err)

    def test_credit_too_long(self) -> None:
        self.assertIn("credit_long", codes(self.one("a" * 81)))
        self.assertEqual(self.one("a" * 80).errors, 0)

    def test_credit_spaces(self) -> None:
        self.assertIn("credit_space", codes(self.one(" reader")))
        self.assertIn("credit_space", codes(self.one("reader ")))

    def test_hidden_characters_in_credit(self) -> None:
        for c in ("read\\u200ber", "read\\u202eer", "read\\ter", "read\\u00ader"):
            with self.subTest(c=c):
                self.assertIn("hidden_chars", codes(self.one(c)))

    def test_credit_without_review_is_a_warning(self) -> None:
        status = self.one("reviewer-cs", reviewed=False)
        self.assertEqual(status.errors, 0)
        self.assertIn("credit_not_reviewed", codes(status))

    def test_reviewed_partial_is_a_warning(self) -> None:
        status = parse(
            build(replace={("cs", "gloxi"): entry(reviewed=True, date="2026-12-01", share=40)})
        )
        self.assertEqual(status.errors, 0)
        self.assertIn("reviewed_partial", codes(status))


class Duplicates(Base):
    def input_error(self, text: str) -> tr.InputError:
        with self.assertRaises(tr.InputError) as cm:
            parse(text)
        return cm.exception

    def test_duplicate_table(self) -> None:
        e = self.input_error(build() + "[languages.uk.site]\n" + entry())
        self.assertEqual(e.key, "duplicate")
        self.assertGreater(e.params["line"], 0)

    def test_duplicate_key(self) -> None:
        text = build().replace("machine = false", "machine = false\nmachine = true", 1)
        self.assertEqual(self.input_error(text).key, "duplicate")

    def test_duplicate_language_quoted_and_bare(self) -> None:
        e = self.input_error(build() + '[languages."uk".store]\n' + entry())
        self.assertEqual(e.key, "duplicate")

    def test_duplicate_valencia(self) -> None:
        e = self.input_error(build() + '[languages."ca@valencia".site]\n' + entry())
        self.assertEqual(e.key, "duplicate")

    def test_duplicate_via_dotted_key(self) -> None:
        text = build() + "[languages.uk]\nsite = { machine = false }\n"
        self.assertEqual(self.input_error(text).key, "duplicate")

    def test_duplicate_language_by_lookalike(self) -> None:
        text = build() + '[languages."\\u0441a".site]\n' + entry()
        status = parse(text)
        self.assertIn("lookalike_language", codes(status))
        self.assertIn("duplicate_language", codes(status))

    def test_duplicate_exit_code_is_2(self) -> None:
        path = self.write(build() + "[languages.uk.site]\n" + entry())
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 2)
        self.assertIn("twice", err)


class Lookalikes(Base):
    def test_cyrillic_language(self) -> None:
        langs = tuple(x for x in LANGS if x != "ca")
        text = build(langs=langs) + '[languages."\\u0441a".site]\n' + entry()
        status = parse(text)
        self.assertIn("lookalike_language", codes(status))
        p = next(p for p in status.problems if p.code == "lookalike_language")
        self.assertEqual(p.params["lang"], "ca")
        self.assertEqual(tr.counted_languages(status), [])

    def test_lookalike_never_counts(self) -> None:
        langs = tuple(x for x in LANGS if x != "uk")
        text = build(langs=langs)
        for area in AREAS:
            text += f'[languages."\\uff55\\uff4b".{area}]\n' + entry(
                reviewed=True, date="2026-12-01", share=100
            )
        status = parse(text)
        self.assertIn("lookalike_language", codes(status))
        self.assertEqual(tr.counted_languages(status), [])

    def test_variants_of_valencia(self) -> None:
        for key in (
            "ca_ES@valencia",
            "ca-valencia",
            "ca_valencia",
            "ca@valencia ",
            "CA@VALENCIA",
        ):
            with self.subTest(key=key):
                langs = tuple(x for x in LANGS if x != "ca@valencia")
                status = parse(build(langs=langs) + f'[languages."{key}".site]\n' + entry())
                self.assertIn("lookalike_language", codes(status))

    def test_upper_case_and_region(self) -> None:
        for key, _like in (
            ("UK", "uk"),
            ("pt_PT", "pt"),
            ("pt-BR", "pt"),
            ("uk\\u200b", "uk"),
        ):
            with self.subTest(key=key):
                status = parse(build() + f'[languages."{key}".site]\n' + entry())
                self.assertIn("lookalike_language", codes(status))
                self.assertIn("duplicate_language", codes(status))

    def test_lookalike_area(self) -> None:
        text = build(skip={("uk", "site")}) + '[languages.uk."\\u0455ite"]\n' + entry()
        status = parse(text)
        self.assertTrue({"lookalike_area", "unknown_area"} & set(codes(status)))

    def test_fullwidth_at_in_valencia(self) -> None:
        langs = tuple(x for x in LANGS if x != "ca@valencia")
        status = parse(build(langs=langs) + '[languages."ca\\uff20valencia".site]\n' + entry())
        self.assertIn("lookalike_language", codes(status))

    def test_unknown_language_is_not_called_lookalike(self) -> None:
        status = parse(build(tail="[languages.nl.site]\n" + entry()))
        self.assertNotIn("lookalike_language", codes(status))


class Gate(Base):
    def test_none_reviewed(self) -> None:
        self.assertEqual(tr.counted_languages(parse(build())), [])

    def test_all_three_gate_areas(self) -> None:
        status = parse(build(reviewed={"uk": ("installer", "gloxi", "site")}))
        self.assertEqual(status.problems, [])
        self.assertEqual(tr.counted_languages(status), ["uk"])

    def test_two_of_three_do_not_count(self) -> None:
        for missing in tr.GATE_AREAS:
            with self.subTest(missing=missing):
                areas = tuple(a for a in tr.GATE_AREAS if a != missing)
                status = parse(build(reviewed={"es": areas}))
                self.assertEqual(tr.counted_languages(status), [])

    def test_store_and_tinta_do_not_decide(self) -> None:
        status = parse(build(reviewed={"pl": ("store", "tinta")}))
        self.assertEqual(tr.counted_languages(status), [])
        status = parse(build(reviewed={"pl": ("installer", "gloxi", "site")}))
        self.assertEqual(tr.counted_languages(status), ["pl"])

    def test_machine_does_not_count(self) -> None:
        replace = {("de", a): entry(machine=True, share=100) for a in tr.GATE_AREAS}
        status = parse(build(replace=replace))
        self.assertEqual(tr.counted_languages(status), [])

    def test_reviewed_machine_translation_counts(self) -> None:
        replace = {
            ("de", a): entry(machine=True, reviewed=True, date="2026-12-01", share=100)
            for a in tr.GATE_AREAS
        }
        status = parse(build(replace=replace))
        self.assertEqual(tr.counted_languages(status), ["de"])

    def test_several_languages_in_adr_order(self) -> None:
        status = parse(
            build(
                reviewed={
                    "pt": tr.GATE_AREAS,
                    "uk": tr.GATE_AREAS,
                    "ca@valencia": tr.GATE_AREAS,
                }
            )
        )
        self.assertEqual(tr.counted_languages(status), ["uk", "ca@valencia", "pt"])

    def test_all_15(self) -> None:
        status = parse(build(reviewed={lang: tr.GATE_AREAS for lang in LANGS}))
        self.assertEqual(len(tr.counted_languages(status)), 15)

    def test_invalid_entry_does_not_count(self) -> None:
        replace = {
            ("uk", "site"): entry(
                reviewed=True,
                credit="abc" + "@" + "example.org",
                date="2026-12-01",
                share=100,
            ),
        }
        status = parse(build(reviewed={"uk": ("installer", "gloxi")}, replace=replace))
        self.assertTrue(status.errors)
        self.assertEqual(tr.counted_languages(status), [])


class Report(Base):
    def test_table_and_sentence(self) -> None:
        text = tr.render_report(parse(build(reviewed={"uk": tr.GATE_AREAS, "en": tr.GATE_AREAS})))
        lines = text.splitlines()
        self.assertEqual(lines[0], "Translation review by native speakers (internal)")
        self.assertIn("language", lines[2])
        for area in AREAS:
            self.assertIn(area, lines[2])
        self.assertIn("counted", lines[2])
        rows = [ln for ln in lines if ln.split()[:1] and ln.split()[0] in LANGS]
        self.assertEqual([r.split()[0] for r in rows], list(LANGS))
        self.assertTrue(lines[-1] == "Now 2 languages, soon 15.")
        uk = next(r for r in rows if r.split()[0] == "uk")
        self.assertTrue(uk.endswith("yes"))

    def test_cells(self) -> None:
        replace = {
            ("es", "site"): entry(machine=True, share=30),
            ("es", "gloxi"): entry(reviewed=True, date="2026-12-01", share=100),
        }
        text = tr.render_report(parse(build(replace=replace)))
        es = next(ln for ln in text.splitlines() if ln.startswith("es "))
        self.assertEqual(
            es.split()[1:], ["-", "0", "R", "100", "M", "30", "-", "0", "-", "0", "no"]
        )

    def test_missing_area_cell_is_question_mark(self) -> None:
        status = parse(build(skip={("gl", "tinta")}))
        text = tr.render_report(status)
        gl = next(ln for ln in text.splitlines() if ln.startswith("gl "))
        self.assertIn("?", gl)

    def test_report_json(self) -> None:
        data = tr.report_json(parse(build(reviewed={"lt": tr.GATE_AREAS})))
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["counted"], ["lt"])
        self.assertEqual(data["target"], 15)
        self.assertEqual(list(data["languages"]), list(LANGS))
        self.assertTrue(data["languages"]["lt"]["areas"]["site"]["reviewed_by_native"])

    def test_cli_report(self) -> None:
        path = self.write(build(reviewed={"ro": tr.GATE_AREAS}))
        code, out, err = self.run_cli("report", str(path))
        self.assertEqual(code, 0, err)
        self.assertIn("Now 1 languages, soon 15.", out)

    def test_cli_report_json(self) -> None:
        path = self.write(build(reviewed={"ro": tr.GATE_AREAS}))
        code, out, err = self.run_cli("report", str(path), "--json")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 1)

    def test_cli_report_refuses_invalid_file(self) -> None:
        path = self.write(build(skip={("uk", "site")}, reviewed={"en": tr.GATE_AREAS}))
        code, out, err = self.run_cli("report", str(path))
        self.assertEqual(code, 1)
        self.assertNotIn("soon 15", out)
        self.assertIn("missing_area", err)
        code, out, err = self.run_cli("report", str(path), "--json")
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(out)["ok"])
        self.assertNotIn("count", json.loads(out))

    def test_cli_report_shows_warnings(self) -> None:
        path = self.write(build(replace={("uk", "site"): entry(date="2026-12-01")}))
        code, out, err = self.run_cli("report", str(path))
        self.assertEqual(code, 0)
        self.assertIn("date_not_reviewed", err)

    def test_brackets_inside_multiline_strings_are_not_nesting(self) -> None:
        credit = 'reviewer_credit = """[[[[[[[[[["""\n'
        body = (
            "machine = false\nreviewed_by_native = false\n"
            + credit
            + 'date = ""\nshare_percent_checked = 0\n'
        )
        status = parse(build(replace={("uk", "site"): body}))
        self.assertNotIn("deep", codes(status))

    def test_more_problems_than_the_cap_still_fail_strict(self) -> None:
        extra = "".join(f"[languages.uk.site.x{i}]\nq = 1\n" for i in range(tr.MAX_PROBLEMS + 50))
        status = parse(build() + extra)
        self.assertEqual(len(status.problems), tr.MAX_PROBLEMS)
        self.assertGreater(status.dropped, 0)
        path = self.write(build() + extra)
        self.assertEqual(self.run_cli("check", str(path), "--strict")[0], 1)

    def test_lookalike_area_is_named_as_such(self) -> None:
        text = build(skip={("uk", "site")}) + '[languages.uk."\u0455ite"]\n' + entry()
        status = parse(text)
        self.assertIn("lookalike_area", codes(status))
        p = next(p for p in status.problems if p.code == "lookalike_area")
        self.assertEqual(p.params["area"], "site")

    def test_joined_valencia_is_a_lookalike(self) -> None:
        langs = tuple(x for x in LANGS if x != "ca@valencia")
        status = parse(build(langs=langs) + "[languages.cavalencia.site]\n" + entry())
        self.assertIn("lookalike_language", codes(status))
        p = next(p for p in status.problems if p.code == "lookalike_language")
        self.assertEqual(p.params["lang"], "ca@valencia")


class CommandLine(Base):
    def test_check_ok(self) -> None:
        path = self.write(build())
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 0, err)
        self.assertIn("valid", out)

    def test_check_default_file(self) -> None:
        code, out, err = self.run_cli("check")
        self.assertEqual(code, 0, err)

    def test_check_problems_exit_1(self) -> None:
        path = self.write(build(skip={("eu", "gloxi")}))
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertIn("missing_area", err)
        self.assertIn("1 errors", out)

    def test_check_json(self) -> None:
        path = self.write(build(skip={("eu", "gloxi")}))
        code, out, err = self.run_cli("check", str(path), "--json")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        self.assertEqual(data["problems"][0]["code"], "missing_area")
        self.assertEqual(err, "")

    def test_strict_warnings(self) -> None:
        path = self.write(build(replace={("uk", "site"): entry(date="2026-12-01")}))
        self.assertEqual(self.run_cli("check", str(path))[0], 0)
        self.assertEqual(self.run_cli("check", str(path), "--strict")[0], 1)

    def test_strict_is_only_for_check(self) -> None:
        path = self.write(build())
        self.assertEqual(self.run_cli("report", str(path), "--strict")[0], 2)

    def test_flag_off_by_default(self) -> None:
        path = self.write(build())
        for env in (
            {},
            {"VILNA_TRANSLATION_REVIEW": "0"},
            {"VILNA_TRANSLATION_REVIEW": ""},
        ):
            with self.subTest(env=env):
                code, out, err = self.run_cli("check", str(path), env=env)
                self.assertEqual(code, 2)
                self.assertIn("switched off", err)
                self.assertEqual(out, "")

    def test_flag_values_on(self) -> None:
        path = self.write(build())
        for v in ("1", "true", "yes", "on", "TRUE"):
            with self.subTest(v=v):
                code = self.run_cli("report", str(path), env={"VILNA_TRANSLATION_REVIEW": v})[0]
                self.assertEqual(code, 0)

    def test_help_works_without_flag(self) -> None:
        code, out, err = self.run_cli("--help", env={})
        self.assertEqual(code, 0)
        self.assertIn("check", out)
        self.assertIn("report", out)

    def test_wrong_calls(self) -> None:
        for args in ((), ("merge",), ("check", "a", "b"), ("--nope", "check")):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 2)

    def test_missing_file(self) -> None:
        code, out, err = self.run_cli("check", str(self.tmp / "nope.toml"))
        self.assertEqual(code, 2)
        self.assertIn("does not exist", err)

    def test_folder_and_fifo_and_symlink(self) -> None:
        code, out, err = self.run_cli("check", str(self.tmp))
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.run_cli("check", str(fifo))[0], 2)
        target = self.write(build())
        link = self.tmp / "link.toml"
        link.symlink_to(target)
        code, out, err = self.run_cli("check", str(link))
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)

    def test_stdin(self) -> None:
        code, out, err = self.run_cli("report", "-", stdin=build().encode())
        self.assertEqual(code, 0, err)
        self.assertIn("soon 15", out)

    def test_tools_write_nothing(self) -> None:
        path = self.write(build())
        before = sorted(p.name for p in self.tmp.iterdir())
        stamp = path.stat().st_mtime_ns
        self.run_cli("check", str(path))
        self.run_cli("report", str(path))
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), before)
        self.assertEqual(path.stat().st_mtime_ns, stamp)

    def test_runs_as_unittest_too(self) -> None:
        self.assertTrue(TOOL.exists())


class Hostile(Base):
    def input_error(self, data: str | bytes) -> tr.InputError:
        raw = data.encode("utf-8", "surrogateescape") if isinstance(data, str) else data
        with self.assertRaises(tr.InputError) as cm:
            tr.parse_status(raw, TODAY)
        return cm.exception

    def test_long_line(self) -> None:
        e = self.input_error(build() + "# " + "a" * 5000 + "\n")
        self.assertEqual(e.key, "long_line")
        long_credit = build(replace={("uk", "site"): entry(credit="b" * 5000)})
        self.assertEqual(self.input_error(long_credit).key, "long_line")

    def test_line_at_the_limit_is_read(self) -> None:
        status = parse(build() + "# " + "a" * (tr.MAX_LINE - 2) + "\n")
        self.assertEqual(status.problems, [])

    def test_file_over_the_size_limit(self) -> None:
        data = build().encode() + b"# " + b"c" * tr.MAX_BYTES
        self.assertEqual(self.input_error(data).key, "too_big")
        path = self.write(data)
        self.assertEqual(self.run_cli("check", str(path))[0], 2)

    def test_nul_byte(self) -> None:
        self.assertEqual(self.input_error(build().encode() + b"\x00").key, "nul")
        data = build().encode().replace(b"reviewer-x", b"")
        self.assertEqual(self.input_error(data[:100] + b"\x00" + data[100:]).key, "nul")

    def test_bom(self) -> None:
        self.assertEqual(self.input_error(b"\xef\xbb\xbf" + build().encode()).key, "bom")

    def test_not_utf8(self) -> None:
        self.assertEqual(self.input_error(build().encode() + b"\xff\xfe").key, "bad_utf8")

    def test_nesting(self) -> None:
        for depth in (5, 10, 100):
            with self.subTest(depth=depth):
                text = build() + "x = " + "[" * depth + "]" * depth + "\n"
                self.assertEqual(self.input_error(text).key, "deep")
        text = build() + "x = " + "{" * 50 + "}" * 50 + "\n"
        self.assertEqual(self.input_error(text).key, "deep")

    def test_nesting_that_would_recurse(self) -> None:
        text = build() + "x = " + "[" * 3000  # unclosed, would hit recursion in tomllib
        path = self.write(text)
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 2)
        self.assertNotIn("Traceback", err)

    def test_brackets_in_strings_and_comments_are_not_nesting(self) -> None:
        text = build() + "# [[[[[[[[[[ {{{{{{{{{{{\n"
        status = parse(text)
        self.assertEqual(status.problems, [])
        text = build(replace={("uk", "site"): entry(credit="[[[[[[[[[[")})
        status = parse(text)
        self.assertEqual(status.errors, 0)

    def test_table_headers_are_not_nesting(self) -> None:
        self.assertEqual(parse(build()).problems, [])

    def test_repeated_keys(self) -> None:
        text = build().replace("version = 1", "version = 1\nversion = 1", 1)
        self.assertEqual(self.input_error(text).key, "duplicate")

    def test_not_toml(self) -> None:
        for text in ("[[[", "version =", "\u0001", "key value"):
            with self.subTest(text=text):
                self.assertIn(self.input_error(text).key, ("bad_toml", "missing_languages"))

    def test_huge_integer(self) -> None:
        text = build(version="version = " + "9" * 3000 + "\n")
        try:
            status = parse(text)
        except tr.InputError as e:
            self.assertIn(e.key, ("bad_toml", "long_line"))
        else:
            self.assertIn("bad_version", codes(status))

    def test_nan_share(self) -> None:
        body = (
            'machine = false\nreviewed_by_native = false\ndate = ""\nshare_percent_checked = nan\n'
        )
        self.assertIn("not_int", codes(parse(build(replace={("uk", "site"): body}))))

    def test_control_characters_in_output_are_escaped(self) -> None:
        text = build(tail='[languages."nl\\u001b[31m\\u202e".site]\n' + entry())
        path = self.write(text)
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", out + err)
        self.assertNotIn("\u202e", out + err)

    def test_escape_in_file_name(self) -> None:
        path = self.write(build(skip={("uk", "site")}), name="bad\x1bname.toml")
        code, out, err = self.run_cli("check", str(path))
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", err)

    def test_many_problems_are_capped(self) -> None:
        text = build(version="version = 1\n")
        extra = "".join(f"[languages.uk.site.x{i}]\nq = 1\n" for i in range(2000))
        status = parse(text + extra)
        self.assertLessEqual(len(status.problems), tr.MAX_PROBLEMS)

    def test_random_garbage_never_crashes(self) -> None:
        rng = random.Random(181)
        alphabet = b"[]{}=\"'#.,@ \n\tabcxyz0129_truefalsemachine-\\" + "\u0441\uff20".encode()
        base = build().encode()
        for i in range(300):
            n = rng.randrange(0, 200)
            junk = bytes(rng.choice(alphabet) for _ in range(n))
            data = junk if i % 3 == 0 else base + b"\n" + junk
            path = self.write(data, name=f"g{i}.toml")
            code, out, err = self.run_cli("check", str(path))
            self.assertIn(code, (0, 1, 2), (i, err))
            self.assertNotIn("Traceback", err)

    def test_untrusted_credit_with_format_placeholders(self) -> None:
        status = parse(build(replace={("uk", "site"): entry(credit="{where} {count}")}))
        self.assertEqual(status.errors, 0)

    def test_stdin_over_the_size_limit(self) -> None:
        data = build().encode() + b"# " + b"c" * tr.MAX_BYTES
        code, out, err = self.run_cli("check", "-", stdin=data)
        self.assertEqual(code, 2)
        self.assertIn("larger", err)


class Messages(Base):
    def test_every_message_formats(self) -> None:
        import re as _re

        for key, text in tr.M.items():
            params = {name: 1 for name in _re.findall(r"\{([a-z_]+)\}", text)}
            with self.subTest(key=key):
                text.format(**params)

    def test_messages_do_not_name_the_security_layer_by_its_old_name(self) -> None:
        for text in tr.M.values():
            self.assertNotIn("erk" + "os", text.lower())
        for path in (TOOL, SHIPPED):
            self.assertNotIn("erk" + "os", path.read_text(encoding="utf-8").lower())

    def test_all_15_languages_are_accepted_for_lang(self) -> None:
        path = self.write(build())
        for lang in LANGS:
            with self.subTest(lang=lang):
                code, out, err = self.run_cli("report", str(path), "--lang", lang)
                self.assertEqual(code, 0, err)
                self.assertIn("soon 15", out)
                code, out, err = self.run_cli("check", str(path), "--lang", lang)
                self.assertEqual(code, 0, err)

    def test_unknown_lang_is_exit_2(self) -> None:
        for lang in ("nl", "EN", "", "uk_UA"):
            with self.subTest(lang=lang):
                code, out, err = self.run_cli("check", "--lang", lang)
                self.assertEqual(code, 2)

    def test_translated_messages_keep_placeholders(self) -> None:
        import struct

        def mo(mapping: dict[str, str]) -> bytes:
            keys = sorted(mapping)
            ids = b""
            strs = b""
            offsets = []
            for k in keys:
                kb = k.encode()
                vb = mapping[k].encode()
                offsets.append((len(ids), len(kb), len(strs), len(vb)))
                ids += kb + b"\x00"
                strs += vb + b"\x00"
            n = len(keys)
            start = 7 * 4 + 16 * n
            out = struct.pack("<Iiiiiii", 0x950412DE, 0, n, 7 * 4, 7 * 4 + 8 * n, 0, 0)
            for o1, l1, _o2, _l2 in offsets:
                out += struct.pack("<ii", l1, start + o1)
            for _o1, _l1, o2, l2 in offsets:
                out += struct.pack("<ii", l2, start + len(ids) + o2)
            return out + ids + strs

        folder = self.tmp / "locale" / "uk" / "LC_MESSAGES"
        folder.mkdir(parents=True)
        key = tr.M["sentence"]
        (folder / (tr.DOMAIN + ".mo")).write_bytes(mo({"": "", key: "XX {count} YY"}))
        path = self.write(build())
        code, out, err = self.run_cli(
            "report", str(path), "--lang", "uk", "--localedir", str(self.tmp / "locale")
        )
        self.assertEqual(code, 0, err)
        self.assertIn("XX 0 YY", out)
        (folder / (tr.DOMAIN + ".mo")).write_bytes(mo({"": "", key: "broken {nope}"}))
        code, out, err = self.run_cli(
            "report", str(path), "--lang", "uk", "--localedir", str(self.tmp / "locale")
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Now 0 languages, soon 15.", out)

    def test_english_keys_are_english(self) -> None:
        for text in tr.M.values():
            self.assertTrue(text.isascii(), text)


if __name__ == "__main__":
    unittest.main()
