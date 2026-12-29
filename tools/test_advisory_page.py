#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/advisory_page.py (advisory pages uk/en/es and an Atom feed from OSV records).

Every record, identifier, package and text in here is made up for the tests.
Nothing is read from the network.

Run: python3 -m pytest tools/test_advisory_page.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock
from urllib.parse import quote

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import advisory_page as ap  # noqa: E402  (after sys.path.insert above)
import osv_export as oe  # noqa: E402  (after sys.path.insert above)

ATOM = "{http://www.w3.org/2005/Atom}"
MODIFIED = "2026-12-20T10:00:00Z"

FINDINGS = [
    {
        "ecosystem": "pypi",
        "package": "alpha-lib",
        "version": "1.0.0",
        "id": "GHSA-aaaa-bbbb-cccc",
        "aliases": ["CVE-2026-0001"],
        "fixed_in": ["1.0.2"],
        "summary": "Example issue in alpha-lib",
    },
    {
        "ecosystem": "cargo",
        "package": "beta",
        "version": "0.3.0",
        "id": "RUSTSEC-2026-0002",
        "aliases": [],
        "fixed_in": [],
        "summary": "Example issue in beta",
    },
    {
        "ecosystem": "pypi",
        "package": "gamma",
        "version": "2.0",
        "id": "PYSEC-2026-3",
        "aliases": [],
        "fixed_in": [],
        "summary": "Example issue in gamma",
    },
]

STATEMENTS = """\
author = "Vilna OS project"

[[statement]]
id = "CVE-2026-0001"
status = "affected"
action_statement = "Upgrade alpha-lib to 1.0.2 or later."

[[statement]]
id = "PYSEC-2026-3"
status = "fixed"
"""

EMPTY_TEXT = {
    "uk": "Повідомлень про вразливості поки не опубліковано",
    "en": "No security advisories have been published yet",
    "es": "Todavía no se ha publicado ningún aviso de seguridad",
}


def record(ident: str = "CVE-2026-0100", **extra: object) -> dict:
    base: dict = {
        "schema_version": "1.6.0",
        "id": ident,
        "modified": MODIFIED,
        "summary": f"Made-up summary for {ident}",
        "affected": [
            {
                "package": {"ecosystem": "PyPI", "name": "made-up-lib"},
                "versions": ["1.0.0"],
            }
        ],
    }
    base.update(extra)
    return base


class PageParser(HTMLParser):
    """Collects tags, attributes and text of a generated page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.text: list[str] = []
        self.articles: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {k: (v or "") for k, v in attrs}
        self.tags.append((tag, values))
        if tag == "article":
            self.articles.append(values.get("id", ""))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def parse_page(text: str) -> PageParser:
    parser = PageParser()
    parser.feed(text)
    parser.close()
    return parser


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for name in ("VILNA_ADVISORY_PAGE", "VILNA_OSV_EXPORT", "SOURCE_DATE_EPOCH"):
            os.environ.pop(name, None)
        self.input = self.dir / "osv"
        self.input.mkdir()
        self.output = self.dir / "out"

    def put(self, name: str, data: object) -> Path:
        path = self.input / name
        if isinstance(data, bytes):
            path.write_bytes(data)
        elif isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_text(json.dumps(data), encoding="utf-8")
        return path

    def put_record(self, rec: dict, name: str | None = None) -> Path:
        return self.put(name or quote(rec["id"], safe="-._") + ".json", rec)

    def run_tool(self, *args: str, enable: bool = True) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = (["--enable"] if enable else []) + list(args)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ap.main(argv)
        return code, out.getvalue(), err.getvalue()

    def build(self, *args: str) -> tuple[int, str]:
        code, _out, err = self.run_tool(
            "--input", str(self.input), "--output", str(self.output), *args
        )
        return code, err

    def page(self, lang: str) -> str:
        return (self.output / lang / "index.html").read_text(encoding="utf-8")

    def feed(self) -> ET.Element:
        return ET.parse(self.output / "feed.xml").getroot()

    def export_osv(self, findings: object, statements: str | None = None) -> None:
        vulns = self.dir / "findings.json"
        vulns.write_text(json.dumps(findings), encoding="utf-8")
        args = ["--enable", "--vulns", str(vulns), "--out-dir", str(self.input)]
        args += ["--modified", MODIFIED]
        if statements is not None:
            toml = self.dir / "statements.toml"
            toml.write_text(statements, encoding="utf-8")
            args += ["--statements", str(toml)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            code = oe.main(args)
        self.assertEqual(code, 0, "osv_export.py failed")


class FlagAndCallTests(Base):
    def test_off_by_default(self) -> None:
        code, _out, err = self.run_tool("--input", str(self.input), "--check", enable=False)
        self.assertEqual(code, 2)
        self.assertIn("VILNA_ADVISORY_PAGE", err)

    def test_env_flag_turns_it_on(self) -> None:
        os.environ["VILNA_ADVISORY_PAGE"] = "1"
        code, _out, err = self.run_tool("--input", str(self.input), "--check", enable=False)
        self.assertEqual(code, 0, err)

    def test_env_flag_false_values_keep_it_off(self) -> None:
        for value in ("0", "false", "no", "", "off"):
            os.environ["VILNA_ADVISORY_PAGE"] = value
            code, _out, _err = self.run_tool("--input", str(self.input), "--check", enable=False)
            self.assertEqual(code, 2, value)

    def test_env_flag_true_values(self) -> None:
        for value in ("1", "true", "yes", "on", "TRUE"):
            os.environ["VILNA_ADVISORY_PAGE"] = value
            code, _out, err = self.run_tool("--input", str(self.input), "--check", enable=False)
            self.assertEqual(code, 0, f"{value}: {err}")

    def test_enable_option(self) -> None:
        code, err = self.build()
        self.assertEqual(code, 0, err)

    def test_enable_env_name(self) -> None:
        self.assertEqual(ap.ENABLE_ENV, "VILNA_ADVISORY_PAGE")

    def test_help_works_when_off(self) -> None:
        code, out, _err = self.run_tool("--help", enable=False)
        self.assertEqual(code, 0)
        self.assertIn("--input", out)

    def test_unknown_option_is_two(self) -> None:
        code, _out, _err = self.run_tool("--no-such-option")
        self.assertEqual(code, 2)

    def test_missing_input_option_is_two(self) -> None:
        code, _out, err = self.run_tool("--check")
        self.assertEqual(code, 2)
        self.assertIn("--input", err)

    def test_missing_output_without_check_is_two(self) -> None:
        code, _out, err = self.run_tool("--input", str(self.input))
        self.assertEqual(code, 2)
        self.assertIn("--output", err)

    def test_runs_as_a_subprocess(self) -> None:
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "advisory_page.py"), "--input", str(self.input)],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
        self.assertEqual(done.returncode, 2)
        done = subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "advisory_page.py"),
                "--enable",
                "--input",
                str(self.input),
                "--output",
                str(self.output),
            ],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.output / "feed.xml").is_file())

    def test_bad_base_url_is_two(self) -> None:
        for url in ("javascript:alert(1)/", "ftp://example.org/", "https://example.org", "/rel/"):
            code, err = self.build("--base-url", url)
            self.assertEqual(code, 2, f"{url}: {err}")
        self.assertFalse(self.output.exists())

    def test_bad_updated_is_two(self) -> None:
        code, _err = self.build("--updated", "yesterday")
        self.assertEqual(code, 2)

    def test_bad_feed_id_is_two(self) -> None:
        for value in ("no-scheme", "https://example.org/feed#x", "a b:c"):
            code, _err = self.build("--feed-id", value)
            self.assertEqual(code, 2, value)

    def test_bad_source_date_epoch_is_two(self) -> None:
        os.environ["SOURCE_DATE_EPOCH"] = "soon"
        code, _err = self.build()
        self.assertEqual(code, 2)


class EmptyStateTests(Base):
    def test_empty_directory_is_zero_and_writes_four_files(self) -> None:
        code, err = self.build()
        self.assertEqual(code, 0, err)
        names = sorted(p.relative_to(self.output).as_posix() for p in self.output.rglob("*"))
        self.assertEqual(
            names, ["en", "en/index.html", "es", "es/index.html", "feed.xml", "uk", "uk/index.html"]
        )

    def test_empty_state_is_honest_in_three_languages(self) -> None:
        code, err = self.build()
        self.assertEqual(code, 0, err)
        for lang, text in EMPTY_TEXT.items():
            page = self.page(lang)
            self.assertIn(text, page, lang)
            self.assertIn(f'<html lang="{lang}">', page)
            self.assertNotIn("<article", page)
            self.assertIn("https://github.com/StDenis1980/VilnaOS/security/advisories/new", page)
            self.assertIn("security@vilnaos.com", page)

    def test_empty_state_does_not_claim_no_vulnerabilities(self) -> None:
        code, _err = self.build()
        self.assertEqual(code, 0)
        claims = {
            "uk": "Це не означає, що у програмах немає вразливостей",
            "en": "This does not mean that the software has no vulnerabilities",
            "es": "Esto no significa que el software no tenga vulnerabilidades",
        }
        for lang, text in claims.items():
            self.assertIn(text, self.page(lang), lang)
        for lang in EMPTY_TEXT:
            lowered = self.page(lang).lower()
            for phrase in ("no known vulnerabilities", "0 vulnerabilities", "zero vulnerabilities"):
                self.assertNotIn(phrase, lowered)

    def test_empty_feed_is_valid_atom_without_entries(self) -> None:
        code, _err = self.build()
        self.assertEqual(code, 0)
        feed = self.feed()
        self.assertEqual(feed.tag, ATOM + "feed")
        self.assertEqual(feed.findall(ATOM + "entry"), [])
        self.assertEqual(feed.findtext(ATOM + "updated"), "1970-01-01T00:00:00Z")
        for tag in ("id", "title", "updated"):
            self.assertTrue(feed.findtext(ATOM + tag))

    def test_empty_feed_updated_from_option(self) -> None:
        code, _err = self.build("--updated", "2026-12-25T10:00:00Z")
        self.assertEqual(code, 0)
        self.assertEqual(self.feed().findtext(ATOM + "updated"), "2026-12-25T10:00:00Z")

    def test_empty_feed_updated_from_source_date_epoch(self) -> None:
        os.environ["SOURCE_DATE_EPOCH"] = "1798000000"
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assertRegex(
            self.feed().findtext(ATOM + "updated") or "",
            r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$",
        )
        self.assertNotEqual(self.feed().findtext(ATOM + "updated"), "1970-01-01T00:00:00Z")

    def test_empty_array_file_is_empty_state(self) -> None:
        self.put("all.json", [])
        code, err = self.build()
        self.assertEqual(code, 0, err)
        self.assertIn(EMPTY_TEXT["en"], self.page("en"))

    def test_non_json_files_and_subdirectories_are_ignored(self) -> None:
        self.put("README.txt", "not osv")
        (self.input / "sub").mkdir()
        (self.input / "sub" / "CVE-2026-0001.json").write_text("{}", encoding="utf-8")
        code, err = self.build()
        self.assertEqual(code, 0, err)
        self.assertIn(EMPTY_TEXT["uk"], self.page("uk"))


class RoundTripTests(Base):
    def test_real_osv_export_directory(self) -> None:
        self.export_osv(FINDINGS, STATEMENTS)
        self.assertEqual(
            sorted(p.name for p in self.input.iterdir()),
            ["CVE-2026-0001.json", "PYSEC-2026-3.json", "RUSTSEC-2026-0002.json"],
        )
        code, err = self.build()
        self.assertEqual(code, 0, err)
        page = self.page("en")
        for ident in ("CVE-2026-0001", "PYSEC-2026-3", "RUSTSEC-2026-0002"):
            self.assertIn(ident, page)
        self.assertIn("GHSA-aaaa-bbbb-cccc", page)
        self.assertIn("alpha-lib", page)
        self.assertIn("fixed in 1.0.2", page)
        self.assertIn("Upgrade alpha-lib to 1.0.2 or later.", page)
        self.assertIn("VEX status: fixed", page)
        self.assertEqual(len(self.feed().findall(ATOM + "entry")), 3)

    def test_real_osv_export_empty_list(self) -> None:
        self.export_osv([])
        self.assertEqual(list(self.input.iterdir()), [])
        code, err = self.build()
        self.assertEqual(code, 0, err)
        self.assertIn(EMPTY_TEXT["es"], self.page("es"))

    def test_real_osv_export_stdout_array_in_one_file(self) -> None:
        vulns = self.dir / "findings.json"
        vulns.write_text(json.dumps(FINDINGS), encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = oe.main(["--enable", "--vulns", str(vulns), "--modified", MODIFIED])
        self.assertEqual(code, 0)
        self.put("records.json", out.getvalue())
        code, err = self.build()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.feed().findall(ATOM + "entry")), 3)

    def test_exported_records_pass_the_osv_validator(self) -> None:
        self.export_osv(FINDINGS, STATEMENTS)
        for path in self.input.iterdir():
            errors, _warnings, count = oe.validate_osv(json.loads(path.read_text()), path.name)
            self.assertEqual((errors, count), ([], 1))

    def test_vex_status_is_translated(self) -> None:
        self.export_osv(FINDINGS, STATEMENTS)
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assertIn("Статус VEX: вразливий", self.page("uk"))
        self.assertIn("Estado VEX: corregido", self.page("es"))


class ContentTests(Base):
    def test_one_record(self) -> None:
        self.put_record(record())
        code, err = self.build()
        self.assertEqual(code, 0, err)
        for lang in ("uk", "en", "es"):
            parsed = parse_page(self.page(lang))
            self.assertEqual(parsed.articles, ["advisory-CVE-2026-0100"])

    def test_sorted_newest_first_by_published_then_modified(self) -> None:
        self.put_record(record("CVE-2026-0001", modified="2026-12-01T00:00:00Z"))
        self.put_record(
            record(
                "CVE-2026-0002",
                modified="2026-12-02T00:00:00Z",
                published="2026-12-20T00:00:00Z",
            )
        )
        self.put_record(record("CVE-2026-0003", modified="2026-12-10T00:00:00Z"))
        code, err = self.build()
        self.assertEqual(code, 0, err)
        expected = ["advisory-CVE-2026-0002", "advisory-CVE-2026-0003", "advisory-CVE-2026-0001"]
        for lang in ("uk", "en", "es"):
            self.assertEqual(parse_page(self.page(lang)).articles, expected)
        ids = [e.findtext(ATOM + "id") for e in self.feed().findall(ATOM + "entry")]
        self.assertEqual([i.rsplit("#", 1)[1] for i in ids if i], [a[9:] for a in expected])

    def test_ties_are_broken_by_id(self) -> None:
        for ident in ("CVE-2026-0003", "CVE-2026-0001", "CVE-2026-0002"):
            self.put_record(record(ident))
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assertEqual(
            parse_page(self.page("en")).articles,
            ["advisory-CVE-2026-0001", "advisory-CVE-2026-0002", "advisory-CVE-2026-0003"],
        )

    def test_fractional_seconds_sort_after_whole_seconds(self) -> None:
        self.put_record(record("CVE-2026-0001", modified="2026-12-20T10:00:00Z"))
        self.put_record(record("CVE-2026-0002", modified="2026-12-20T10:00:00.5Z"))
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assertEqual(
            parse_page(self.page("en")).articles,
            ["advisory-CVE-2026-0002", "advisory-CVE-2026-0001"],
        )

    def test_withdrawn_badge(self) -> None:
        self.put_record(record(withdrawn="2026-12-21T00:00:00Z"))
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assertIn("Відкликано", self.page("uk"))
        self.assertIn('<span class="badge">Withdrawn</span>', self.page("en"))
        self.assertIn("Retirado", self.page("es"))
        self.assertIn(
            "withdrawn",
            parse_page(self.page("en")).tags[
                [t for t, _ in parse_page(self.page("en")).tags].index("article")
            ][1]["class"],
        )
        title = self.feed().find(ATOM + "entry").findtext(ATOM + "title")
        self.assertTrue(title.startswith("[Withdrawn] "))

    def test_severity_aliases_details_and_references(self) -> None:
        self.put_record(
            record(
                aliases=["GHSA-dddd-eeee-ffff"],
                published="2026-12-19T00:00:00Z",
                details="Line one.\nLine two.",
                severity=[
                    {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}
                ],
                references=[
                    {"type": "ADVISORY", "url": "https://example.org/advisory?a=1&b=2"},
                    {"type": "FIX", "url": "http://example.org/fix"},
                ],
                credits=[{"name": "Made-up Reporter", "type": "REPORTER"}],
            )
        )
        code, err = self.build()
        self.assertEqual(code, 0, err)
        page = self.page("en")
        self.assertIn("GHSA-dddd-eeee-ffff", page)
        self.assertIn("CVSS_V3: CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", page)
        self.assertIn("Line one.\nLine two.", page)
        self.assertIn('href="https://example.org/advisory?a=1&amp;b=2"', page)
        self.assertIn('href="http://example.org/fix"', page)
        self.assertIn("Made-up Reporter", page)
        self.assertIn('<time datetime="2026-12-19T00:00:00Z">', page)
        entry = self.feed().find(ATOM + "entry")
        self.assertEqual(entry.findtext(ATOM + "published"), "2026-12-19T00:00:00Z")
        related = [link.get("href") for link in entry.findall(ATOM + "link")]
        self.assertIn("https://example.org/advisory?a=1&b=2", related)

    def test_ranges_with_last_affected_and_limit(self) -> None:
        self.put_record(
            record(
                affected=[
                    {
                        "package": {"ecosystem": "PyPI", "name": "made-up-lib"},
                        "ranges": [
                            {
                                "type": "ECOSYSTEM",
                                "events": [{"introduced": "1.0"}, {"last_affected": "1.4"}],
                            }
                        ],
                    }
                ]
            )
        )
        code, err = self.build()
        self.assertEqual(code, 0, err)
        self.assertIn("from 1.0, last affected 1.4 (ECOSYSTEM)", self.page("en"))

    def test_language_switcher_and_feed_link(self) -> None:
        self.put_record(record())
        code, _err = self.build()
        self.assertEqual(code, 0)
        for lang in ("uk", "en", "es"):
            tags = parse_page(self.page(lang)).tags
            hrefs = [a.get("href") for t, a in tags if t == "a"]
            for other in ("uk", "en", "es"):
                self.assertIn(f"../{other}/", hrefs)
            feeds = [a for t, a in tags if t == "link" and a.get("type") == "application/atom+xml"]
            self.assertEqual([a.get("href") for a in feeds], ["../feed.xml"])

    def test_base_url_makes_absolute_links(self) -> None:
        self.put_record(record())
        code, err = self.build("--base-url", "https://vilnaos.com/security/advisories/")
        self.assertEqual(code, 0, err)
        page = self.page("uk")
        self.assertIn('href="https://vilnaos.com/security/advisories/feed.xml"', page)
        self.assertIn('rel="canonical" href="https://vilnaos.com/security/advisories/uk/"', page)
        feed = self.feed()
        selfs = [link for link in feed.findall(ATOM + "link") if link.get("rel") == "self"]
        self.assertEqual(
            [link.get("href") for link in selfs],
            ["https://vilnaos.com/security/advisories/feed.xml"],
        )

    def test_same_input_gives_same_bytes(self) -> None:
        self.export_osv(FINDINGS, STATEMENTS)
        code, _err = self.build()
        self.assertEqual(code, 0)
        first = {p: p.read_bytes() for p in self.output.rglob("*") if p.is_file()}
        code, _err = self.build()
        self.assertEqual(code, 0)
        second = {p: p.read_bytes() for p in self.output.rglob("*") if p.is_file()}
        self.assertEqual(first, second)

    def test_check_and_dry_run_write_nothing(self) -> None:
        self.put_record(record())
        for option in ("--check", "--dry-run"):
            code, out, err = self.run_tool("--input", str(self.input), option, "--json")
            self.assertEqual(code, 0, err)
            self.assertFalse(json.loads(out)["written"])
            self.assertFalse(self.output.exists())

    def test_json_summary(self) -> None:
        self.put_record(record())
        self.put_record(record("CVE-2026-0101", withdrawn="2026-12-22T00:00:00Z"))
        code, out, err = self.run_tool(
            "--input", str(self.input), "--output", str(self.output), "--json"
        )
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertEqual(summary["advisories"], 2)
        self.assertEqual(summary["withdrawn"], 1)
        self.assertTrue(summary["written"])
        self.assertEqual(summary["ids"], ["CVE-2026-0100", "CVE-2026-0101"])

    def test_output_directory_is_created(self) -> None:
        target = self.dir / "new-out"
        code, _out, err = self.run_tool("--input", str(self.input), "--output", str(target))
        self.assertEqual(code, 0, err)
        self.assertTrue((target / "es" / "index.html").is_file())


class AtomTests(Base):
    def assert_feed_shape(self, feed: ET.Element) -> None:
        self.assertEqual(feed.tag, ATOM + "feed")
        for tag in ("id", "title", "updated"):
            found = feed.findall(ATOM + tag)
            self.assertEqual(len(found), 1, tag)
            self.assertTrue((found[0].text or "").strip(), tag)
        self.assertLessEqual(len(feed.findall(ATOM + "subtitle")), 1)
        rels = [link.get("rel") for link in feed.findall(ATOM + "link")]
        self.assertEqual(rels.count("self"), 1)
        self.assertIn("alternate", rels)
        authors = feed.findall(ATOM + "author")
        self.assertTrue(authors or all(e.find(ATOM + "author") is not None for e in feed))
        stamp = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$")
        self.assertRegex(feed.findtext(ATOM + "updated") or "", stamp)
        seen = set()
        for entry in feed.findall(ATOM + "entry"):
            for tag in ("id", "title", "updated"):
                self.assertEqual(len(entry.findall(ATOM + tag)), 1, tag)
                self.assertTrue((entry.findtext(ATOM + tag) or "").strip(), tag)
            self.assertRegex(entry.findtext(ATOM + "updated") or "", stamp)
            self.assertTrue(
                entry.findall(ATOM + "link") or entry.find(ATOM + "content") is not None
            )
            ident = entry.findtext(ATOM + "id")
            self.assertNotIn(ident, seen)
            seen.add(ident)
            if entry.find(ATOM + "author") is None:
                self.assertTrue(authors)

    def test_feed_with_records_is_valid_atom(self) -> None:
        self.export_osv(FINDINGS, STATEMENTS)
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assert_feed_shape(self.feed())

    def test_empty_feed_is_valid_atom(self) -> None:
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assert_feed_shape(self.feed())

    def test_feed_declares_utf8_and_namespace(self) -> None:
        code, _err = self.build()
        self.assertEqual(code, 0)
        text = (self.output / "feed.xml").read_text(encoding="utf-8")
        self.assertTrue(text.startswith('<?xml version="1.0" encoding="utf-8"?>'))
        self.assertIn('xmlns="http://www.w3.org/2005/Atom"', text)

    def test_feed_updated_is_newest_modified(self) -> None:
        self.put_record(record("CVE-2026-0001", modified="2026-12-01T00:00:00Z"))
        self.put_record(record("CVE-2026-0002", modified="2026-12-15T08:30:00Z"))
        code, _err = self.build()
        self.assertEqual(code, 0)
        self.assertEqual(self.feed().findtext(ATOM + "updated"), "2026-12-15T08:30:00Z")

    def test_entry_links_point_to_the_english_page_anchor(self) -> None:
        self.put_record(record())
        code, _err = self.build()
        self.assertEqual(code, 0)
        entry = self.feed().find(ATOM + "entry")
        links = [link.get("href") for link in entry.findall(ATOM + "link")]
        self.assertIn("en/#advisory-CVE-2026-0100", links)
        self.assertIn('id="advisory-CVE-2026-0100"', self.page("en"))

    def test_custom_feed_id(self) -> None:
        self.put_record(record())
        code, _err = self.build("--feed-id", "tag:example.org,2026:advisories")
        self.assertEqual(code, 0)
        self.assertEqual(self.feed().findtext(ATOM + "id"), "tag:example.org,2026:advisories")


class InjectionTests(Base):
    PAYLOAD = '<script>alert(1)</script><img src=x onerror="alert(2)">'

    def test_html_in_fields_is_escaped(self) -> None:
        self.put_record(
            record(
                summary=self.PAYLOAD,
                details="</p><script>alert(3)</script>",
                aliases=["GHSA-dddd-eeee-ffff"],
                affected=[
                    {
                        "package": {"ecosystem": "PyPI", "name": "<b>pkg</b>"},
                        "versions": ["<i>1</i>"],
                    }
                ],
                credits=[{"name": "<svg onload=alert(5)>"}],
            )
        )
        code, err = self.build()
        self.assertEqual(code, 0, err)
        for lang in ("uk", "en", "es"):
            page = self.page(lang)
            self.assertNotIn("<script", page)
            self.assertNotIn("<img", page)
            self.assertNotIn("<svg", page)
            self.assertNotIn("<b>pkg", page)
            tags = [t for t, _a in parse_page(page).tags]
            self.assertNotIn("script", tags)
            self.assertNotIn("img", tags)
            self.assertNotIn("svg", tags)
            for _t, attrs in parse_page(page).tags:
                self.assertFalse([k for k in attrs if k.startswith("on")])
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_xml_in_fields_is_escaped(self) -> None:
        self.put_record(
            record(
                summary="</title><entry><title>forged & 'quoted'",
                details="]]><![CDATA[x]]>",
                aliases=["GHSA-dddd-eeee-ffff"],
            )
        )
        code, err = self.build()
        self.assertEqual(code, 0, err)
        feed = self.feed()
        entries = feed.findall(ATOM + "entry")
        self.assertEqual(len(entries), 1)
        self.assertIn("</title><entry>", entries[0].findtext(ATOM + "title") or "")
        text = (self.output / "feed.xml").read_text(encoding="utf-8")
        self.assertNotIn("<![CDATA[", text)

    def test_control_and_bidi_characters_are_replaced(self) -> None:
        self.put_record(record(summary="a\u0001b\u202ec\ufffed", details="x\u000by"))
        code, err = self.build()
        self.assertEqual(code, 0, err)
        page = self.page("en")
        self.assertNotIn("\u0001", page)
        self.assertNotIn("\u202e", page)
        self.assertNotIn("\ufffe", page)
        feed_text = (self.output / "feed.xml").read_text(encoding="utf-8")
        self.assertNotIn("\u0001", feed_text)
        self.feed()

    def test_unsafe_reference_urls_are_rejected(self) -> None:
        bad = [
            "javascript:alert(1)",
            "JAVASCRIPT:alert(1)",
            "data:text/html,<script>alert(1)</script>",
            "file:///etc/passwd",
            "vbscript:msgbox(1)",
            "//example.org/x",
            "https://example.org/a b",
            "java\tscript:alert(1)",
        ]
        for index, url in enumerate(bad):
            for path in self.input.iterdir():
                path.unlink()
            self.put_record(record(references=[{"type": "WEB", "url": url}]))
            code, err = self.build()
            self.assertEqual(code, 1, f"{index} {url!r}: {err}")
            self.assertFalse(self.output.exists(), url)

    def test_safe_url_helper(self) -> None:
        self.assertTrue(ap.safe_url("https://example.org/a"))
        self.assertTrue(ap.safe_url("http://example.org"))
        for url in ("javascript:alert(1)", "data:text/plain,x", "file:///x", "https://", 5, ""):
            self.assertFalse(ap.safe_url(url), repr(url))

    def test_id_with_markup_is_rejected_by_the_schema(self) -> None:
        self.put_record(record("<script>"), name="bad.json")
        code, _err = self.build()
        self.assertEqual(code, 1)


class PrivacyTests(Base):
    def test_pages_load_nothing_external(self) -> None:
        self.put_record(record(references=[{"type": "WEB", "url": "https://example.org/advisory"}]))
        code, _err = self.build()
        self.assertEqual(code, 0)
        for lang in ("uk", "en", "es"):
            parsed = parse_page(self.page(lang))
            for tag, attrs in parsed.tags:
                self.assertNotIn(tag, ("script", "img", "iframe", "object", "embed", "video"))
                self.assertNotIn(tag, ("audio", "form", "base", "frame", "source"))
                self.assertFalse([k for k in attrs if k.startswith("on")], tag)
                if tag == "link":
                    self.assertIn(attrs.get("rel"), ("alternate", "canonical"))
                for key in ("src", "srcset", "poster", "action", "ping"):
                    self.assertNotIn(key, attrs)
                for key in ("href",):
                    value = attrs.get(key, "")
                    self.assertFalse(value.lower().startswith(("javascript:", "data:")))
            page = self.page(lang)
            style = page.split("<style>", 1)[1].split("</style>", 1)[0]
            self.assertNotIn("url(", style)
            self.assertNotIn("@import", style)
            self.assertNotIn("http", style)

    def test_generated_pages_pass_the_site_privacy_check_when_present(self) -> None:
        checker = ROOT / "tools" / "check_site_privacy.py"
        if not checker.is_file():
            self.skipTest("tools/check_site_privacy.py is not in this checkout")
        self.put_record(record())
        code, _err = self.build()
        self.assertEqual(code, 0)
        fake = self.dir / "repo"
        (fake / "site" / "public").mkdir(parents=True)
        for lang in ("uk", "en", "es"):
            target = fake / "site" / "public" / lang
            target.mkdir()
            (target / "index.html").write_text(self.page(lang), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, str(checker), "--enable", "--root", str(fake)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
            env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"),
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


class DataProblemTests(Base):
    def assert_one(self, text: str = "") -> None:
        code, err = self.build()
        self.assertEqual(code, 1, err)
        self.assertFalse(self.output.exists())
        if text:
            self.assertIn(text, err)

    def test_missing_required_fields(self) -> None:
        for key in ("id", "modified", "schema_version"):
            for path in self.input.iterdir():
                path.unlink()
            rec = record()
            del rec[key]
            self.put_record(rec, name="record.json")
            self.assert_one("required")

    def test_bad_timestamp(self) -> None:
        self.put_record(record(modified="2026-13-40T00:00:00Z"), name="record.json")
        self.assert_one("modified")

    def test_record_that_is_not_an_object(self) -> None:
        self.put("record.json", '"just a string"')
        self.assert_one()

    def test_duplicate_id_in_two_files(self) -> None:
        self.put_record(record(), name="a.json")
        self.put_record(record(), name="b.json")
        self.assert_one("repeated")

    def test_duplicate_id_in_an_array(self) -> None:
        self.put("all.json", [record(), record()])
        self.assert_one("repeated")

    def test_duplicate_between_array_and_file(self) -> None:
        self.put("all.json", [record()])
        self.put_record(record(), name="one.json")
        self.assert_one("repeated")

    def test_affected_without_package_or_ranges(self) -> None:
        self.put_record(record(affected=[{}]))
        self.assert_one()

    def test_errors_do_not_overwrite_existing_output(self) -> None:
        self.output.mkdir()
        (self.output / "feed.xml").write_text("keep", encoding="utf-8")
        self.put_record(record(modified="bad"), name="record.json")
        code, _err = self.build()
        self.assertEqual(code, 1)
        self.assertEqual((self.output / "feed.xml").read_text(encoding="utf-8"), "keep")


class HostileInputTests(Base):
    def assert_two(self, text: str = "") -> None:
        code, err = self.build()
        self.assertEqual(code, 2, err)
        self.assertFalse(self.output.exists())
        if text:
            self.assertIn(text, err)

    def test_missing_input_directory(self) -> None:
        code, _out, _err = self.run_tool(
            "--input", str(self.dir / "missing"), "--output", str(self.output)
        )
        self.assertEqual(code, 2)

    def test_input_that_is_a_file(self) -> None:
        path = self.dir / "file.json"
        path.write_text("{}", encoding="utf-8")
        code, _out, _err = self.run_tool("--input", str(path), "--output", str(self.output))
        self.assertEqual(code, 2)

    def test_input_directory_that_is_a_symlink(self) -> None:
        link = self.dir / "link"
        link.symlink_to(self.input)
        code, _out, err = self.run_tool("--input", str(link), "--output", str(self.output))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_symlink_inside_input(self) -> None:
        victim = self.dir / "victim.json"
        victim.write_text(json.dumps(record()), encoding="utf-8")
        (self.input / "CVE-2026-0100.json").symlink_to(victim)
        self.assert_two("symbolic link")

    def test_dangling_symlink_inside_input(self) -> None:
        (self.input / "x.json").symlink_to(self.dir / "nowhere")
        self.assert_two("symbolic link")

    def test_symlink_not_named_json_is_refused(self) -> None:
        (self.input / "notes.txt").symlink_to(self.dir / "nowhere")
        self.assert_two("symbolic link")

    def test_fifo_is_refused_without_hanging(self) -> None:
        os.mkfifo(self.input / "pipe.json")
        self.assert_two("not a regular file")

    def test_socket_is_refused(self) -> None:
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        try:
            sock.bind(str(self.input / "sock.json"))
        except OSError:
            self.skipTest("cannot create a Unix socket here")
        self.assert_two("not a regular file")

    def test_device_is_refused(self) -> None:
        try:
            os.symlink("/dev/null", self.input / "null.json")
        except OSError:
            self.skipTest("cannot create a symlink here")
        self.assert_two()

    def test_file_over_the_size_limit(self) -> None:
        path = self.input / "big.json"
        with path.open("wb") as handle:
            handle.truncate(ap.MAX_FILE_BYTES + 1)
        self.assert_two("larger than")

    def test_deep_json(self) -> None:
        self.put("deep.json", "[" * 200 + "]" * 200)
        self.assert_two("nested deeper")

    def test_invalid_utf8(self) -> None:
        self.put("bad.json", b'{"id": "\xff"}')
        self.assert_two("not UTF-8")

    def test_nul_byte(self) -> None:
        self.put("bad.json", b'{"id": "a\x00"}')
        self.assert_two("NUL")

    def test_broken_json(self) -> None:
        self.put("bad.json", "{not json")
        self.assert_two("not valid JSON")

    def test_duplicate_json_keys(self) -> None:
        self.put("bad.json", '{"id": "CVE-2026-0001", "id": "CVE-2026-0002"}')
        self.assert_two("duplicate JSON key")

    def test_nan_is_refused(self) -> None:
        self.put("bad.json", '{"id": NaN}')
        self.assert_two("NaN")

    def test_bom_is_accepted(self) -> None:
        self.put("record.json", b"\xef\xbb\xbf" + json.dumps(record()).encode("utf-8"))
        code, err = self.build()
        self.assertEqual(code, 0, err)

    def test_output_that_is_a_symlink(self) -> None:
        real = self.dir / "real"
        real.mkdir()
        self.output.symlink_to(real)
        code, _err = self.build()
        self.assertEqual(code, 2)
        self.assertEqual(list(real.iterdir()), [])

    def test_output_that_is_a_file(self) -> None:
        self.output.write_text("file", encoding="utf-8")
        code, _err = self.build()
        self.assertEqual(code, 2)
        self.assertEqual(self.output.read_text(encoding="utf-8"), "file")

    def test_output_parent_missing(self) -> None:
        target = self.dir / "missing" / "out"
        code, _out, _err = self.run_tool("--input", str(self.input), "--output", str(target))
        self.assertEqual(code, 2)

    def test_output_file_that_is_a_symlink(self) -> None:
        self.output.mkdir()
        victim = self.dir / "victim.xml"
        victim.write_text("keep", encoding="utf-8")
        (self.output / "feed.xml").symlink_to(victim)
        code, _err = self.build()
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")
        self.assertFalse((self.output / "en").exists())

    def test_output_language_folder_that_is_a_symlink(self) -> None:
        self.output.mkdir()
        real = self.dir / "real"
        real.mkdir()
        (self.output / "uk").symlink_to(real)
        code, _err = self.build()
        self.assertEqual(code, 2)
        self.assertEqual(list(real.iterdir()), [])

    def test_output_page_that_is_a_symlink(self) -> None:
        (self.output / "es").mkdir(parents=True)
        victim = self.dir / "victim.html"
        victim.write_text("keep", encoding="utf-8")
        (self.output / "es" / "index.html").symlink_to(victim)
        code, _err = self.build()
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(encoding="utf-8"), "keep")

    def test_traversal_in_file_names_stays_in_output(self) -> None:
        self.put_record(record("CVE-2026-.."), name="..json")
        code, err = self.build()
        self.assertIn(code, (0, 1), err)
        if code == 0:
            written = sorted(p.relative_to(self.output).as_posix() for p in self.output.rglob("*"))
            self.assertEqual(
                written,
                ["en", "en/index.html", "es", "es/index.html", "feed.xml", "uk", "uk/index.html"],
            )


if __name__ == "__main__":
    unittest.main()
