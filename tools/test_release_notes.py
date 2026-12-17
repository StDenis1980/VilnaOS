#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/release_notes.py (D196). All pull requests are invented."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))

import release_notes as rn  # noqa: E402

TOOL = TOOLS / "release_notes.py"
ON = {**os.environ, "VILNA_RELEASE_NOTES": "1"}
OFF = {k: v for k, v in os.environ.items() if k != "VILNA_RELEASE_NOTES"}
HEADER = "number\ttitle\tlabels\tuser_visible\tarea\n"
OLD = "her" + "kos"
RLO = "\u202e"
ZWSP = "\u200b"


def row(number, title, labels="new", visible="yes", area=""):
    return f"{number}\t{title}\t{labels}\t{visible}\t{area}\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text, name="prs.tsv", mode="w"):
        p = self.dir / name
        if mode == "wb":
            p.write_bytes(text)
        else:
            p.write_text(text, encoding="utf-8")
        return p

    def run_tool(self, path, *args, env=None):
        proc = subprocess.run(
            [sys.executable, str(TOOL), str(path), *args],
            capture_output=True,
            text=True,
            env=ON if env is None else env,
            timeout=60,
        )
        return proc.returncode, proc.stdout, proc.stderr

    def notes(self, text, *args, name="prs.tsv"):
        return self.run_tool(self.write(text, name), "--lang", "en", *args)

    def section(self, out, heading):
        start = out.index("## " + heading) + len(heading) + 3
        rest = out[start:]
        end = rest.find("\n## ")
        if end < 0:
            end = rest.find("\nEntries")
        return rest[:end].strip().splitlines()


SAMPLE = HEADER + "".join(
    [
        row(12, "Add a dark theme", "feature", "yes", "desktop"),
        row(13, "Fix crash on start", "bug, виправлено", "так", "installer"),
        row(14, "Refactor build", "fix", "no", "build"),
        row(15, "Sound drops after sleep", "known-issue", "no", "audio"),
        row(16, "Close a hole in login", "security, bug", "yes", "login"),
        row(17, "Try the new installer", "для тестерів", "yes"),
    ]
)


class Groups(Base):
    def test_groups_and_summary(self):
        code, out, err = self.notes(SAMPLE)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(self.section(out, "Known issues")), 1)
        self.assertIn("dark theme", self.section(out, "New")[0])
        self.assertIn("crash", self.section(out, "Fixed")[0])
        self.assertIn("login", self.section(out, "Security")[0])
        self.assertIn("installer", self.section(out, "For testers")[0])
        self.assertIn(
            "Entries in all: 6. Shown: 5. Not marked as visible to users (not shown): 1.", out
        )
        self.assertNotIn("Refactor", out)

    def test_section_order_known_first(self):
        _, out, _ = self.notes(SAMPLE)
        pos = [
            out.index("## " + h)
            for h in ("Known issues", "New", "Fixed", "Security", "For testers")
        ]
        self.assertEqual(pos, sorted(pos))

    def test_known_issue_always_listed_and_on_top(self):
        text = (
            HEADER
            + row(30, "Later known", "known-issue", "yes")
            + row(5, "Old issue without the mark", "", "yes")
        )
        code, out, _ = self.notes(text)
        lines = self.section(out, "Known issues")
        self.assertIn("Later known", lines[0])
        self.assertEqual(code, 1)  # #5 has no group label

    def test_known_issue_beats_other_labels(self):
        text = HEADER + row(7, "Broken updater", "bug, known-issue, security", "yes")
        _, out, _ = self.notes(text)
        self.assertIn("Broken updater", "\n".join(self.section(out, "Known issues")))
        self.assertEqual(self.section(out, "Fixed"), ["None."])
        self.assertEqual(self.section(out, "Security"), ["None."])

    def test_security_beats_fixed(self):
        text = HEADER + row(7, "Patch", "bug, security", "yes")
        _, out, _ = self.notes(text)
        self.assertIn("Patch", "\n".join(self.section(out, "Security")))

    def test_labels_in_three_languages(self):
        cases = [
            ("нове", "New"),
            ("nuevo", "New"),
            ("novedad", "New"),
            ("виправлено", "Fixed"),
            ("corregido", "Fixed"),
            ("arreglado", "Fixed"),
            ("безпека", "Security"),
            ("seguridad", "Security"),
            ("відома проблема", "Known issues"),
            ("problema conocido", "Known issues"),
            ("для тестерів", "For testers"),
            ("para testers", "For testers"),
            ("Known_Issue", "Known issues"),
            ("FEATURE", "New"),
        ]
        for i, (label, heading) in enumerate(cases, 1):
            with self.subTest(label=label):
                code, out, _ = self.notes(HEADER + row(i, "Something", label, "yes"))
                self.assertEqual(code, 0)
                self.assertIn("Something", "\n".join(self.section(out, heading)))

    def test_visible_words(self):
        for word, shown_ in (
            ("yes", True),
            ("sí", True),
            ("si", True),
            ("1", True),
            ("true", True),
            ("no", False),
            ("ні", False),
            ("", False),
            ("0", False),
        ):
            with self.subTest(word=word):
                _, out, _ = self.notes(HEADER + row(3, "Thing", "new", word))
                self.assertEqual("Thing" in out, shown_)

    def test_unclear_visible_is_error(self):
        code, _, err = self.notes(HEADER + row(3, "Thing", "new", "maybe"))
        self.assertEqual(code, 2)
        self.assertIn("unclear", err)

    def test_no_group_label_goes_to_new_with_problem(self):
        code, out, err = self.notes(HEADER + row(3, "Thing", "docs", "yes"))
        self.assertEqual(code, 1)
        self.assertIn("no-group", err)
        self.assertIn("Thing", "\n".join(self.section(out, "New")))

    def test_sorted_by_number(self):
        text = HEADER + row(9, "Nine") + row(2, "Two") + row(5, "Five")
        _, out, _ = self.notes(text)
        lines = self.section(out, "New")
        self.assertEqual([ln.split("#")[1][:1] for ln in lines], ["2", "5", "9"])

    def test_area_prefix(self):
        _, out, _ = self.notes(SAMPLE)
        self.assertTrue(self.section(out, "New")[0].startswith("- **desktop**: "))

    def test_empty_input(self):
        for text in ("", HEADER, "[]", "{" + '"prs": []' + "}"):
            with self.subTest(text=text):
                code, out, err = self.notes(text)
                self.assertEqual(code, 0, err)
                self.assertEqual(out.count("None."), 5)
                self.assertIn("Entries in all: 0.", out)

    def test_three_languages(self):
        p = self.write(SAMPLE)
        code, out, _ = self.run_tool(p)
        self.assertEqual(code, 0)
        for h in (
            "Нотатки випуску",
            "Release notes",
            "Notas de la versión",
            "Відомі проблеми",
            "Problemas conocidos",
            "Para testers",
        ):
            self.assertIn(h, out)
        for lang, h in (("uk", "Нове"), ("es", "Novedades")):
            code, out, _ = self.run_tool(p, "--lang", lang)
            self.assertEqual(code, 0)
            self.assertIn(h, out)
            self.assertNotIn("## New", out)

    def test_version_heading(self):
        p = self.write(SAMPLE)
        _, out, _ = self.run_tool(p, "--lang", "en", "--version", "0.3.0")
        self.assertTrue(out.startswith("# Release notes 0.3.0\n"))
        code, _, err = self.run_tool(p, "--version", "<b>x</b>")
        self.assertEqual(code, 2)
        self.assertIn("version", err)

    def test_links_only_our_format(self):
        text = HEADER + row(12, "See https://example.invalid/x and [a](http://evil.invalid)")
        _, out, _ = self.notes(text)
        import re

        urls = re.findall(r"\]\(([^)]*)\)", out)
        self.assertEqual(urls, ["https://github.com/StDenis1980/VilnaOS/pull/12"])
        self.assertNotIn("](http://evil", out)


class JsonInput(Base):
    def test_list(self):
        data = [{"number": 1, "title": "One", "labels": ["new"], "user_visible": True}]
        code, out, err = self.notes(json.dumps(data), name="prs.json")
        self.assertEqual(code, 0, err)
        self.assertIn("One", out)

    def test_object_with_version(self):
        data = {
            "version": "0.3",
            "prs": [
                {
                    "number": "#4",
                    "title": "Four",
                    "labels": "fix",
                    "user_visible": "yes",
                    "area": "a",
                }
            ],
        }
        code, out, err = self.notes(json.dumps(data), name="prs.json")
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("# Release notes 0.3\n"))
        self.assertIn("**a**: Four", out)

    def test_json_output(self):
        p = self.write(SAMPLE)
        code, out, _ = self.run_tool(p, "--format", "json", "--lang", "uk")
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["counts"]["hidden"], 1)
        self.assertEqual(doc["groups"]["security"][0]["number"], 16)
        self.assertEqual(list(doc["notes"]), ["uk"])
        self.assertEqual(doc["problems"], [])

    def test_json_output_problems(self):
        p = self.write(HEADER + row(1, "The best", "new"))
        code, out, _ = self.run_tool(p, "--format", "json")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["problems"][0]["kind"], "forbidden")

    def test_missing_visible_means_hidden(self):
        data = [{"number": 1, "title": "One", "labels": ["new"]}]
        code, out, _ = self.notes(json.dumps(data), name="prs.json")
        self.assertEqual(code, 0)
        self.assertNotIn("One", out.split("Entries")[0])

    def test_bad_shapes(self):
        cases = {
            '"text"': "header",
            "{" + '"prs": 3' + "}": "prs",
            "[1]": "not an object",
            '[{"number": 1, "title": "a", "labels": [], "user_visible": true, "x": 1}]': "unknown",
            "{" + '"prs": [], "other": 1' + "}": "unknown",
            '[{"number": true, "title": "a"}]': "number",
            '[{"number": 1.5, "title": "a"}]': "number",
            '[{"number": 0, "title": "a"}]': "number",
            '[{"number": 10000000, "title": "a"}]': "number",
            '[{"number": "12a", "title": "a"}]': "number",
            '[{"number": 1, "title": 5}]': "title",
            '[{"number": 1, "title": "   "}]': "title",
            '[{"number": 1, "title": "a", "labels": 4}]': "labels",
            '[{"number": 1, "title": "a", "labels": [4]}]': "labels",
            '[{"number": 1, "title": "a", "area": 4}]': "area",
            '[{"number": 1, "title": "a", "user_visible": 3}]': "visible",
            '[{"number": 1, "title": "a"}, {"number": 1, "title": "b"}]': "more than once",
            "[NaN]": "JSON",
            "[": "JSON",
        }
        for text, word in cases.items():
            with self.subTest(text=text):
                code, out, err = self.notes(text, name="prs.json")
                self.assertEqual(code, 2, err)
                self.assertEqual(out, "")
                self.assertIn(word, err)

    def test_limits_on_labels_and_area(self):
        many = [{"number": 1, "title": "a", "labels": ["x"] * 21}]
        code, _, err = self.notes(json.dumps(many), name="prs.json")
        self.assertEqual(code, 2)
        self.assertIn("more than 20 labels", err)
        long_label = [{"number": 1, "title": "a", "labels": ["x" * 61]}]
        code, _, err = self.notes(json.dumps(long_label), name="prs.json")
        self.assertEqual(code, 2)
        self.assertIn("label longer", err)
        area = [{"number": 1, "title": "a", "area": "x" * 61}]
        code, _, err = self.notes(json.dumps(area), name="prs.json")
        self.assertEqual(code, 2)
        long_title = [{"number": 1, "title": "x" * 301}]
        code, _, err = self.notes(json.dumps(long_title), name="prs.json")
        self.assertEqual(code, 2)
        self.assertIn("title longer", err)
        ok_title = [{"number": 1, "title": "x" * 300, "labels": "new", "user_visible": True}]
        code, _, err = self.notes(json.dumps(ok_title), name="prs.json")
        self.assertEqual(code, 0, err)

    def test_too_many_prs(self):
        data = [{"number": i + 1, "title": "a"} for i in range(rn.MAX_PRS + 1)]
        code, _, err = self.notes(json.dumps(data), name="prs.json")
        self.assertEqual(code, 2)
        self.assertIn("more than", err)

    def test_version_in_json_checked(self):
        code, _, _ = self.notes('{"version": "a b", "prs": []}', name="prs.json")
        self.assertEqual(code, 2)
        code, _, _ = self.notes('{"version": 3, "prs": []}', name="prs.json")
        self.assertEqual(code, 2)


class TsvInput(Base):
    def test_crlf_bom_comments_blank(self):
        text = "\ufeff# a comment\r\n\r\n" + (HEADER + row(1, "One")).replace("\n", "\r\n")
        code, out, err = self.notes(text)
        self.assertEqual(code, 0, err)
        self.assertIn("One", out)

    def test_column_order_and_aliases(self):
        text = "area\tvisible\tlabel\ttitle\tpr\nui\tyes\tfix\tHello\t#8\n"
        code, out, err = self.notes(text)
        self.assertEqual(code, 0, err)
        self.assertIn(
            "**ui**: Hello (#8)",
            out.replace("[", "").replace("](https://github.com/StDenis1980/VilnaOS/pull/8)", ""),
        )

    def test_bad_header(self):
        for text in (
            "number\ttitle\n1\ta\n",
            "number\ttitle\tlabels\tuser_visible\tx\n",
            "number\tpr\ttitle\tlabels\tuser_visible\n",
        ):
            with self.subTest(text=text):
                code, _, err = self.notes(text)
                self.assertEqual(code, 2)
                self.assertTrue("header" in err)

    def test_wrong_column_count(self):
        code, _, err = self.notes(HEADER + "1\tOne\tnew\n")
        self.assertEqual(code, 2)
        self.assertIn("columns", err)

    def test_duplicate_numbers(self):
        code, _, err = self.notes(HEADER + row(4, "A") + row(4, "B"))
        self.assertEqual(code, 2)
        self.assertIn("more than once", err)
        code, _, err = self.notes(HEADER + row(4, "A") + row("#4", "A"))
        self.assertEqual(code, 2)

    def test_long_comment_line(self):
        code, _, err = self.notes("#" + "x" * 4100 + "\n" + HEADER + row(1, "One"))
        self.assertEqual(code, 2)
        self.assertIn("longer", err)

    def test_long_line(self):
        code, _, err = self.notes(HEADER + row(1, "x" * 4100))
        self.assertEqual(code, 2)
        self.assertIn("longer", err)

    def test_labels_with_semicolon(self):
        code, out, _ = self.notes(HEADER + row(1, "Fix", "docs; bug"))
        self.assertEqual(code, 0)
        self.assertIn("Fix", "\n".join(self.section(out, "Fixed")))


class Honesty(Base):
    def test_forbidden_words(self):
        words = [
            "Revolutionary change",
            "революційно швидко",
            "revolucionario",
            "The best desktop",
            "найкращий вибір",
            "el mejor",
            "completely safe",
            "повністю безпечний",
            "completamente seguro",
            "100% safe",
        ]
        for w in words:
            with self.subTest(word=w):
                code, out, err = self.notes(HEADER + row(1, w))
                self.assertEqual(code, 1)
                self.assertIn("forbidden", err)
                self.assertIn("[#1]", out)

    def test_forbidden_not_inside_words(self):
        for w in ["Bestow a name", "Mejoria", "The bestiary"]:
            with self.subTest(word=w):
                code, _, err = self.notes(HEADER + row(1, w))
                self.assertEqual(code, 0, err)

    def test_forbidden_hidden_by_lookalikes(self):
        for w in [
            "The bеst desktop",
            "The be" + ZWSP + "st desktop",
            "ｎew: the BEST",
            "The b3st",
            "Completely sаfe",
        ]:
            with self.subTest(word=w):
                code, _, err = self.notes(HEADER + row(1, w))
                self.assertEqual(code, 1, err)

    def test_forbidden_in_hidden_pr_not_counted(self):
        code, _, err = self.notes(HEADER + row(1, "The best", "new", "no"))
        self.assertEqual(code, 0, err)

    def test_old_name_becomes_sandro(self):
        for w in (OLD, OLD.upper(), OLD.capitalize()):
            with self.subTest(word=w):
                code, out, _ = self.notes(HEADER + row(1, w + " policy"))
                self.assertEqual(code, 0)
                self.assertIn("Sandro policy", out)
                self.assertNotIn(OLD, out.lower())

    def test_secret_title_hidden(self):
        for w in ("Rotate the password for updates", "New token handling", "Пароль збережено"):
            with self.subTest(word=w):
                code, out, err = self.notes(HEADER + row(1, w))
                self.assertEqual(code, 1)
                self.assertIn("hidden: the title names a secret", out)
                self.assertNotIn(w, out)
                self.assertIn("secret", err)


class Hostile(Base):
    def test_bidi_escaped(self):
        code, out, _ = self.notes(HEADER + row(1, "abc" + RLO + "gpj.exe"))
        self.assertEqual(code, 0)
        self.assertNotIn(RLO, out)
        self.assertIn("\\u202e", out)

    def test_bidi_in_area_and_errors(self):
        code, out, _ = self.notes(HEADER + row(1, "Fine", "new", "yes", "a" + RLO))
        self.assertNotIn(RLO, out)
        code, _, err = self.notes(HEADER + row(1, "Fine", "new", "m" + RLO))
        self.assertEqual(code, 2)
        self.assertNotIn(RLO, err)

    def test_control_and_zero_width_escaped(self):
        code, out, _ = self.notes(HEADER + row(1, "a" + ZWSP + "b\x07c"))
        self.assertEqual(code, 0)
        self.assertNotIn(ZWSP, out)
        self.assertNotIn("\x07", out)

    def test_markdown_and_html_injection(self):
        title = "<script>alert(1)</script> [x](javascript:alert(1)) **b** ~~s~~ @user # head"
        code, out, _ = self.notes(HEADER + row(1, title))
        self.assertEqual(code, 0)
        line = self.section(out, "New")[0]
        self.assertNotIn("<script>", line)
        self.assertIn("\\<script\\>", line)
        self.assertNotIn("[x](", line)
        self.assertIn("\\[x\\]", line)
        self.assertIn("\\*\\*b\\*\\*", line)
        self.assertIn("\\~\\~s", line)

    def test_backticks_escaped(self):
        bt = chr(96)
        _, out, _ = self.notes(HEADER + row(1, bt + "code" + bt))
        self.assertIn("\\" + bt + "code\\" + bt, out)

    def test_nul(self):
        code, _, err = self.run_tool(self.write(b"number\ttitle\x00\n", mode="wb"))
        self.assertEqual(code, 2)
        self.assertIn("NUL", err)

    def test_not_utf8(self):
        code, _, err = self.run_tool(self.write(b"\xff\xfe\xfd", mode="wb"))
        self.assertEqual(code, 2)
        self.assertIn("UTF-8", err)

    def test_repeated_json_keys(self):
        text = '[{"number": 1, "title": "a", "title": "b"}]'
        code, _, err = self.notes(text, name="p.json")
        self.assertEqual(code, 2)
        self.assertIn("repeats a key", err)

    def test_nesting(self):
        deep = "[" * 40 + "]" * 40
        code, _, err = self.notes(deep, name="p.json")
        self.assertEqual(code, 2)
        self.assertIn("deeper", err)
        deep = "[" * 5000 + "]" * 5000
        code, _, err = self.notes(deep, name="p.json")
        self.assertEqual(code, 2)

    def test_very_long_title(self):
        code, _, err = self.notes(HEADER + row(1, "довгий " * 60))
        self.assertEqual(code, 2)

    def test_too_big_file(self):
        p = self.write(b"#" + b"x" * (rn.MAX_BYTES + 10), mode="wb")
        code, _, err = self.run_tool(p)
        self.assertEqual(code, 2)
        self.assertIn("larger", err)

    def test_symlink_folder_fifo_missing(self):
        target = self.write(SAMPLE)
        link = self.dir / "link.tsv"
        link.symlink_to(target)
        code, _, err = self.run_tool(link)
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)
        code, _, err = self.run_tool(self.dir)
        self.assertEqual(code, 2)
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        code, _, err = self.run_tool(fifo)
        self.assertEqual(code, 2)
        code, _, err = self.run_tool(self.dir / "nope.tsv")
        self.assertEqual(code, 2)
        self.assertIn("no such file", err)

    def test_too_many_tsv_rows(self):
        text = HEADER + "".join(row(i + 1, "a", "new", "no") for i in range(rn.MAX_PRS + 1))
        code, _, err = self.notes(text)
        self.assertEqual(code, 2)


class CommandLine(Base):
    def test_flag_off(self):
        p = self.write(SAMPLE)
        for env in (OFF, {**os.environ, "VILNA_RELEASE_NOTES": "0"}):
            code, out, err = self.run_tool(p, env=env)
            self.assertEqual(code, 2)
            self.assertEqual(out, "")
            self.assertIn("switched off", err)

    def test_flag_values(self):
        for v, on in (("1", True), ("true", True), ("YES", True), ("on", True), ("no", False)):
            with self.subTest(v=v):
                self.assertEqual(rn.enabled({"VILNA_RELEASE_NOTES": v}), on)
        self.assertFalse(rn.enabled({}))

    def test_help(self):
        proc = subprocess.run(
            [sys.executable, str(TOOL), "--help"],
            capture_output=True,
            text=True,
            env=OFF,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("release_notes.py", proc.stdout)

    def test_wrong_calls(self):
        p = self.write(SAMPLE)
        for args in ([], ["--lang", "de"], ["--format", "pdf"], ["--bogus"], [str(p), str(p)]):
            with self.subTest(args=args):
                proc = subprocess.run(
                    [sys.executable, str(TOOL), *args],
                    capture_output=True,
                    text=True,
                    env=ON,
                    timeout=30,
                )
                self.assertEqual(proc.returncode, 2)

    def test_bad_lang_and_format_messages(self):
        p = self.write(SAMPLE)
        code, out, err = self.run_tool(p, "--lang", "de")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--lang must be", err)
        code, out, err = self.run_tool(p, "--format", "pdf")
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--format must be", err)

    def test_no_network_or_gh(self):
        src = TOOL.read_text(encoding="utf-8")
        for word in ("subprocess", "urllib", "socket", "http.client", "import requests"):
            self.assertNotIn(word, src)

    def test_translator_fallback(self):
        t = rn.Translator("uk", str(self.dir))
        self.assertEqual(t("no such key"), "no such key")
        self.assertEqual(rn.Translator("xx", "/nonexistent")("{path}: x"), "{path}: x")

    def test_shown_limit(self):
        self.assertTrue(rn.shown("a" * 200).endswith("..."))
        self.assertEqual(rn.shown(RLO), "\\u202e")
        self.assertEqual(rn.shown(["a"]), '["a"]')


if __name__ == "__main__":
    unittest.main()
