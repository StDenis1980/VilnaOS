#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/accessibility_statement.py (D194). All test data is invented."""

from __future__ import annotations

import ast
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True

import accessibility_statement as st  # noqa: E402

TOOL = HERE / "accessibility_statement.py"
TODAY = "2026-12-17"
CONTACT = "a11y" + "@" + "example.invalid"

BASE = {
    "id": "made-up-1",
    "area": "Made-up area",
    "description": "A made-up control has no name.",
    "affects": "Screen reader users",
    "workaround": "Use the menu.",
    "status": "open",
    "version": "0.1",
    "date": dt.date(2026, 12, 1),
}


def toml_value(v: object) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, list):
        return "[" + ", ".join(toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return (
            "{"
            + ", ".join(f"{json.dumps(k)} = {toml_value(x)}" for k, x in v.items())
            + "}"
        )
    return json.dumps(v, ensure_ascii=False)


def issues(*items: dict, supported: tuple[dict, ...] = (), top: str = "") -> str:
    out = ["schema = 1", top]
    for m in items:
        out.append("[[issue]]")
        for k, v in m.items():
            out.append(f"{json.dumps(k)} = {toml_value(v)}")
    for m in supported:
        out.append("[[supported]]")
        for k, v in m.items():
            out.append(f"{json.dumps(k)} = {toml_value(v)}")
    return "\n".join(out) + "\n"


def issue(**changes: object) -> dict:
    m = dict(BASE)
    for k, v in changes.items():
        if v is None:
            m.pop(k, None)
        else:
            m[k] = v
    return m


class TmpCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def write(self, text: str | bytes, name: str = "issues.toml") -> Path:
        p = self.tmp / name
        p.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
        return p

    def run_tool(
        self, *args: str, flag: str | None = "1"
    ) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("VILNA_ACCESSIBILITY_STATEMENT", None)
        if flag is not None:
            env["VILNA_ACCESSIBILITY_STATEMENT"] = flag
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            cwd=self.tmp,
        )

    def build(
        self, text: str | bytes, *extra: str, **kw: str
    ) -> subprocess.CompletedProcess:
        p = self.write(text)
        args = [
            "build",
            "--issues",
            str(p),
            "--contact",
            kw.get("contact", CONTACT),
            "--checked-on",
            kw.get("checked", "2026-12-10"),
            "--today",
            TODAY,
            *extra,
        ]
        return self.run_tool(*args)


def drafts(stdout: str) -> dict[str, str]:
    parts: dict[str, str] = {}
    lang = None
    buf: list[str] = []
    for line in stdout.splitlines():
        if line.startswith("<!-- ") and line.endswith(" -->"):
            if lang:
                parts[lang] = "\n".join(buf)
            lang, buf = line[5:-4], []
        else:
            buf.append(line)
    if lang:
        parts[lang] = "\n".join(buf)
    elif stdout:
        parts["one"] = stdout
    return parts


class Build(TmpCase):
    def test_three_languages(self) -> None:
        r = self.build(issues(issue()))
        self.assertEqual(r.returncode, 0, r.stderr)
        d = drafts(r.stdout)
        self.assertEqual(set(d), {"uk", "en", "es"})
        self.assertIn("Декларація доступності", d["uk"])
        self.assertIn("accessibility statement (draft)", d["en"])
        self.assertIn("Declaración de accesibilidad", d["es"])

    def test_one_language(self) -> None:
        r = self.build(issues(issue()), "--lang", "es")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.startswith("# Declaración"))

    def test_contact_and_date_from_parameters(self) -> None:
        r = self.build(
            issues(issue()), "--lang", "en", contact="https://example.invalid/a11y"
        )
        self.assertIn("https://example\\.invalid/a11y", r.stdout)
        self.assertIn("Date of the last check: 2026-12-10", r.stdout)
        src = TOOL.read_text(encoding="utf-8")
        self.assertNotIn("@vilna", src)

    def test_lawyer_placeholders(self) -> None:
        d = drafts(self.build(issues(issue())).stdout)
        self.assertGreaterEqual(d["uk"].count("[перевірити з юристом]"), 3)
        self.assertGreaterEqual(d["en"].count("[check with a lawyer]"), 3)
        self.assertGreaterEqual(d["es"].count("[comprobar con un abogado]"), 3)

    def test_no_conformance_claim(self) -> None:
        d = drafts(self.build(issues(issue())).stdout)
        self.assertIn("claims no conformance", d["en"])
        for text in d.values():
            self.assertEqual(st.honesty(text, None), [])

    def test_what_works_not_verified_without_supported(self) -> None:
        d = drafts(self.build(issues(issue())).stdout)
        self.assertIn("Not verified.", d["en"])
        self.assertIn("Не перевірено.", d["uk"])
        self.assertIn("No verificado.", d["es"])

    def test_supported_with_source(self) -> None:
        sup = (
            {
                "id": "s1",
                "text": {"en": "Keyboard works", "uk": "Клавіатура працює"},
                "source": "docs/x.md",
            },
        )
        d = drafts(self.build(issues(issue(), supported=sup)).stdout)
        self.assertIn("Keyboard works (source: docs/x\\.md)", d["en"])
        self.assertIn("Клавіатура працює", d["uk"])
        self.assertIn("Клавіатура працює (sin traducir)", d["es"])
        self.assertNotIn("Not verified.", d["en"])

    def test_supported_needs_source(self) -> None:
        r = self.build(issues(issue(), supported=({"id": "s1", "text": "x"},)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("missing field source", r.stderr)

    def test_open_issues_listed_in_every_language(self) -> None:
        text = issues(
            issue(),
            issue(id="made-up-2", status="wontfix"),
            issue(id="made-up-3", status="fixed"),
        )
        d = drafts(self.build(text).stdout)
        for lang in ("uk", "en", "es"):
            self.assertIn("### made\\-up\\-1:", d[lang])
            self.assertIn("### made\\-up\\-2:", d[lang])
            self.assertIn("### made\\-up\\-3:", d[lang])

    def test_statuses_in_separate_sections(self) -> None:
        text = issues(
            issue(), issue(id="w", status="wontfix"), issue(id="f", status="fixed")
        )
        out = self.build(text, "--lang", "en").stdout
        self.assertLess(
            out.index("## Known limitations"), out.index("### made\\-up\\-1:")
        )
        self.assertLess(
            out.index("### made\\-up\\-1:"),
            out.index("## Issues that will not be fixed"),
        )
        self.assertLess(
            out.index("## Issues that will not be fixed"), out.index("### w:")
        )
        self.assertLess(out.index("### w:"), out.index("## Fixed issues"))

    def test_no_open_issues_does_not_claim_none(self) -> None:
        out = self.build(issues(issue(status="fixed")), "--lang", "en").stdout
        self.assertIn("does not mean there are none", out)
        out = self.build("schema = 1\n", "--lang", "en").stdout
        self.assertIn("does not mean there are none", out)

    def test_empty_workaround(self) -> None:
        out = self.build(issues(issue(workaround="")), "--lang", "en").stdout
        self.assertIn("No workaround recorded.", out)

    def test_translations(self) -> None:
        text = issues(issue(description={"uk": "Опис", "en": "Description"}))
        d = drafts(self.build(text).stdout)
        self.assertIn("Опис", d["uk"])
        self.assertIn("Description", d["en"])
        self.assertIn("Опис (sin traducir)", d["es"])

    def test_unknown_language_in_table(self) -> None:
        r = self.build(issues(issue(description={"de": "x"})))
        self.assertEqual(r.returncode, 1)
        self.assertIn("unknown language", r.stderr)

    def test_markdown_injection_escaped(self) -> None:
        out = self.build(
            issues(issue(description="[link](https://x.invalid) **bold** <b>")),
            "--lang",
            "en",
        ).stdout
        self.assertIn("\\[link\\]\\(https://x\\.invalid\\)", out)
        self.assertIn("\\<b\\>", out)

    def test_out_dir(self) -> None:
        r = self.build(issues(issue()), "--out", str(self.tmp))
        self.assertEqual(r.returncode, 0, r.stderr)
        for lang in ("uk", "en", "es"):
            self.assertTrue((self.tmp / f"accessibility-statement.{lang}.md").is_file())
        r = self.build(issues(issue()), "--out", str(self.tmp / "missing"))
        self.assertEqual(r.returncode, 2)

    def test_check_command(self) -> None:
        self.build(issues(issue()), "--out", str(self.tmp))
        good = self.tmp / "accessibility-statement.en.md"
        r = self.run_tool("check", str(good))
        self.assertEqual(r.returncode, 0, r.stdout)
        bad = self.write("# Statement\n\nVilna is fully accessible.\n", "bad.md")
        r = self.run_tool("check", str(bad))
        self.assertEqual(r.returncode, 1)
        self.assertIn("forbidden claim", r.stdout)


class Honesty(TmpCase):
    def test_forbidden_in_issue_refused_all_languages(self) -> None:
        claims = [
            "Програма повністю доступна",
            "Це відповідає всім вимогам",
            "The installer is fully accessible",
            "It meets all requirements",
            "El instalador es totalmente accesible",
            "Cumple con todos los requisitos",
        ]
        for c in claims:
            with self.subTest(c=c):
                r = self.build(issues(issue(description=c)))
                self.assertEqual(r.returncode, 1, r.stdout)
                self.assertIn("forbidden claim", r.stderr)
                self.assertEqual(r.stdout, "")

    def test_forbidden_disguised(self) -> None:
        claims = [
            "It is fully\u200b accessible",
            "It is full\u0443 accessible",  # Cyrillic u
            "It is ｆｕｌｌｙ accessible",
            "It is **fully** accessible",
            "Програма пoвністю доступна",  # Latin o
            "Es tоtalmente accesible",  # Cyrillic o
            "Vilna is 100% accessible",
        ]
        for c in claims:
            with self.subTest(c=ascii(c)):
                r = self.build(issues(issue(workaround=c)))
                self.assertEqual(r.returncode, 1, r.stdout)

    def test_similar_words_allowed(self) -> None:
        r = self.build(
            issues(issue(description="The button is accessible by keyboard."))
        )
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_honesty_detects_missing_open_issue(self) -> None:
        data, _ = st.validate({"issue": [dict(BASE)]}, dt.date(2026, 12, 17))
        self.assertTrue(st.honesty("# empty", data))
        text = st.render(data, "en", CONTACT, dt.date(2026, 12, 10))
        self.assertEqual(st.honesty(text, data), [])


class Validation(TmpCase):
    def test_each_required_field_missing(self) -> None:
        for key in st.REQUIRED:
            with self.subTest(key=key):
                r = self.build(issues(issue(**{key: None})))
                self.assertEqual(r.returncode, 1)
                self.assertIn(f"missing field {key}", r.stderr)

    def test_bad_status(self) -> None:
        for bad in ("Open", "closed", "wont-fix", ""):
            with self.subTest(bad=bad):
                r = self.build(issues(issue(status=bad)))
                self.assertEqual(r.returncode, 1)

    def test_duplicate_ids(self) -> None:
        r = self.build(issues(issue(), issue()))
        self.assertEqual(r.returncode, 1)
        self.assertIn("duplicate id", r.stderr)

    def test_bad_id(self) -> None:
        for bad in ("Upper", "-x", "a b", ""):
            with self.subTest(bad=bad):
                self.assertEqual(self.build(issues(issue(id=bad))).returncode, 1)

    def test_dates(self) -> None:
        self.assertEqual(self.build(issues(issue(date="2026-12-01"))).returncode, 0)
        for bad in ("2027-01-01", "01.12.2026", "2026-02-30"):
            with self.subTest(bad=bad):
                r = self.build(issues(issue(date=bad)))
                self.assertEqual(r.returncode, 1)
                self.assertIn("date", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_bad_version(self) -> None:
        for bad in ("", "0.1 beta", "-1"):
            with self.subTest(bad=bad):
                self.assertEqual(self.build(issues(issue(version=bad))).returncode, 1)

    def test_empty_description(self) -> None:
        self.assertEqual(self.build(issues(issue(description="  "))).returncode, 1)

    def test_wrong_types(self) -> None:
        self.assertEqual(self.build(issues(issue(area=5))).returncode, 1)
        r = self.build("issue = 3\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("list of tables", r.stderr)
        self.assertEqual(self.build("schema = 2\n").returncode, 1)

    def test_unknown_fields_warn(self) -> None:
        r = self.build(issues(issue(colour="red"), top="extra = 1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.count("warning"), 2)

    def test_too_many_issues(self) -> None:
        r = self.build(issues(*[issue(id=f"i{n}") for n in range(st.MAX_ISSUES + 1)]))
        self.assertEqual(r.returncode, 1)
        self.assertIn("more than", r.stderr)


class Hostile(TmpCase):
    def test_nul(self) -> None:
        r = self.build(issues(issue()).encode() + b"\x00")
        self.assertEqual(r.returncode, 2)
        self.assertIn("NUL", r.stderr)

    def test_not_utf8(self) -> None:
        self.assertEqual(self.build(b"schema = 1\n# \xff\n").returncode, 2)

    def test_bom(self) -> None:
        self.assertEqual(
            self.build(b"\xef\xbb\xbf" + issues(issue()).encode()).returncode, 0
        )

    def test_too_large(self) -> None:
        r = self.build(b"#" + b"x" * (st.MAX_BYTES + 5))
        self.assertEqual(r.returncode, 2)

    def test_long_text(self) -> None:
        r = self.build(issues(issue(description="a" * 100_000)))
        self.assertEqual(r.returncode, 1)
        self.assertIn("longer than", r.stderr)

    def test_repeated_key(self) -> None:
        r = self.build(issues(issue()) + 'id = "again"\n')
        self.assertEqual(r.returncode, 2)

    def test_deep_nesting(self) -> None:
        self.assertEqual(
            self.build("x = " + "[" * 3000 + "]" * 3000 + "\n").returncode, 2
        )
        r = self.build("x = " + "[" * 9 + "]" * 9 + "\n")
        self.assertEqual(r.returncode, 2)
        self.assertIn("nested deeper", r.stderr)

    def test_brackets_in_strings_and_comments(self) -> None:
        text = (
            "# "
            + "[" * 30
            + "\n"
            + issues(issue(description="[" * 20 + '"""' + "{" * 20))
        )
        self.assertEqual(st.nesting(text), 2)
        self.assertEqual(self.build(text).returncode, 0)

    def test_control_and_bidi(self) -> None:
        for c in ("a\u202eb", "a\u001bb", "a\u200bb"):
            with self.subTest(c=ascii(c)):
                r = self.build(issues(issue(description=c)))
                self.assertEqual(r.returncode, 1)
                self.assertIn("invisible", r.stderr)

    def test_check_sees_through_invisible_characters(self) -> None:
        for sep in ("\u200b", "\u00ad", "\u2060"):
            with self.subTest(sep=ascii(sep)):
                p = self.write(
                    "# Statement\n\nVilna is ful" + sep + "ly accessible.\n",
                    "edited.md",
                )
                r = self.run_tool("check", str(p))
                self.assertEqual(r.returncode, 1, r.stdout)

    def test_check_escapes_control_in_file_name(self) -> None:
        p = self.write("fine\n", "sta\u001bte.md")
        r = self.run_tool("check", str(p))
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("\u001b", r.stdout)
        self.assertIn("\\u001b", r.stdout)

    def test_directory_missing_fifo(self) -> None:
        base = ["build", "--contact", CONTACT, "--checked-on", "2026-12-10", "--issues"]
        self.assertEqual(self.run_tool(*base, str(self.tmp)).returncode, 2)
        self.assertEqual(self.run_tool(*base, str(self.tmp / "none")).returncode, 2)
        fifo = self.tmp / "fifo"
        os.mkfifo(fifo)
        self.assertEqual(self.run_tool(*base, str(fifo)).returncode, 2)

    def test_unterminated_string(self) -> None:
        self.assertEqual(self.build('[[issue]]\nid = "x\n').returncode, 2)


class CommandLine(TmpCase):
    def test_switched_off(self) -> None:
        r = self.run_tool("build", flag=None)
        self.assertEqual(r.returncode, 2)
        self.assertIn("switched off", r.stderr)
        self.assertEqual(self.run_tool("check", "x", flag="0").returncode, 2)

    def test_help_without_flag(self) -> None:
        self.assertEqual(self.run_tool("--help", flag=None).returncode, 0)

    def test_usage_errors(self) -> None:
        p = self.write(issues(issue()))
        cases = [
            (),
            ("build",),
            ("build", "--issues", str(p)),
            (
                "build",
                "--issues",
                str(p),
                "--contact",
                CONTACT,
                "--checked-on",
                "10.12.2026",
            ),
            ("check",),
            ("frob",),
        ]
        for args in cases:
            with self.subTest(args=args):
                self.assertEqual(self.run_tool(*args).returncode, 2)

    def test_bad_contact(self) -> None:
        for bad in (
            "javascript:alert(1)",
            "http://example.invalid",
            "no address",
            "[x](y)",
        ):
            with self.subTest(bad=bad):
                self.assertEqual(self.build(issues(issue()), contact=bad).returncode, 2)

    def test_future_checked_on(self) -> None:
        self.assertEqual(
            self.build(issues(issue()), checked="2027-01-01").returncode, 2
        )

    def test_flag_values(self) -> None:
        for v in ("1", "true", "YES", "on"):
            self.assertTrue(st.enabled({"VILNA_ACCESSIBILITY_STATEMENT": v}))
        for v in ("", "0", "off"):
            self.assertFalse(st.enabled({"VILNA_ACCESSIBILITY_STATEMENT": v}))

    def test_stdlib_no_network(self) -> None:
        tree = ast.parse(TOOL.read_text(encoding="utf-8"))
        mods = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                mods.add(node.module.split(".")[0])
        self.assertLessEqual(mods, set(sys.stdlib_module_names))
        self.assertFalse(mods & {"subprocess", "socket", "urllib", "http"})


if __name__ == "__main__":
    unittest.main()
