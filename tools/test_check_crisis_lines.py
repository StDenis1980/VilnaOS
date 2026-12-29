#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_crisis_lines.py (crisis lines directory check).

Every directory here is invented: names such as "Example Line", the phone
number 555-0100 and addresses under example.invalid. The tests never write a
real crisis number. The only real file read is the repository's own
directory, and it is only read.

Run: python3 -m pytest tools/test_check_crisis_lines.py
"""

from __future__ import annotations

import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import tomllib
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOLS = ROOT / "tools"
SCRIPT = TOOLS / "check_crisis_lines.py"
sys.path.insert(0, str(TOOLS))

import check_crisis_lines as cc  # noqa: E402  (after sys.path.insert above)

TODAY = "2026-12-28"
REAL_FILE = ROOT / cc.DEFAULT_FILE

HEADER = """\
[countries.XA]
en = "Exampleland"

[countries.XB]
en = "Otherland"
"""


def entry(**fields: object) -> str:
    """One invented [[line]] entry; a field set to None is left out."""
    base: dict[str, object] = {
        "country": "XA",
        "name": "Example Line",
        "phone": "555-0100",
        "status": "active",
        "language": "exampleish",
        "checked": "2026-12-24",
        "source": "https://lines.example.invalid/help",
    }
    base.update(fields)
    out = ["[[line]]"]
    for key, value in base.items():
        if value is None:
            continue
        if key == "checked" and isinstance(value, str) and value.startswith("="):
            out.append(f"checked = {value[1:]}")
        elif isinstance(value, str):
            out.append(f"{key} = {json.dumps(value, ensure_ascii=False)}")
        else:
            out.append(f"{key} = {value}")
    return "\n".join(out) + "\n"


def directory(*entries: str, header: str = HEADER) -> str:
    return header + "\n" + "\n".join(entries or (entry(),))


def run(*argv: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    old = dict(os.environ)
    try:
        os.environ.pop(cc.ENABLE_ENV, None)
        if env:
            os.environ.update(env)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cc.main(list(argv))
    finally:
        os.environ.clear()
        os.environ.update(old)
    return code, out.getvalue(), err.getvalue()


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def write(self, content: str | bytes, name: str = "lines.toml") -> Path:
        path = self.dir / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def check(
        self, content: str | bytes, *argv: str, today: str | None = TODAY
    ) -> tuple[int, dict]:
        path = self.write(content)
        args = ["--enable", "--json", "--path", str(path)]
        if today is not None:
            args += ["--today", today]
        code, out, err = run(*args, *argv)
        try:
            data = json.loads(out)
        except ValueError:
            raise AssertionError(f"no JSON (exit {code}): {out!r} {err!r}") from None
        return code, data

    def rules(self, content: str | bytes, today: str | None = TODAY) -> tuple[int, list[str]]:
        code, data = self.check(content, today=today)
        return code, [f["rule"] for f in data.get("findings", [])]


class ValidDirectories(TempCase):
    def test_valid_directory_passes(self) -> None:
        code, rules = self.rules(directory())
        self.assertEqual((0, []), (code, rules))

    def test_language_from_for_language_only(self) -> None:
        code, rules = self.rules(directory(entry(language=None, for_language="uk")))
        self.assertEqual((0, []), (code, rules))

    def test_two_entries_in_different_countries(self) -> None:
        text = directory(entry(), entry(country="XB", name="Second Line", phone="555-0101"))
        code, data = self.check(text)
        self.assertEqual(0, code)
        self.assertEqual(2, data["entries"])
        self.assertEqual(TODAY, data["today"])

    def test_same_phone_in_two_countries_is_not_a_duplicate(self) -> None:
        text = directory(entry(), entry(country="XB"))
        self.assertEqual((0, []), self.rules(text))

    def test_checked_as_toml_date_and_as_string(self) -> None:
        self.assertEqual((0, []), self.rules(directory(entry(checked="=2026-12-24"))))
        self.assertEqual((0, []), self.rules(directory(entry(checked="2026-12-24"))))

    def test_paused_and_unverified_are_checked_too(self) -> None:
        for status in ("paused", "unverified"):
            with self.subTest(status=status):
                self.assertEqual((0, []), self.rules(directory(entry(status=status))))

    def test_bom_and_crlf_are_accepted(self) -> None:
        text = directory().replace("\n", "\r\n")
        self.assertEqual((0, []), self.rules(b"\xef\xbb\xbf" + text.encode()))

    def test_https_upper_case_scheme_and_port(self) -> None:
        text = directory(entry(source="HTTPS://lines.example.invalid:8443/help"))
        self.assertEqual((0, []), self.rules(text))

    def test_text_output_names_the_summary(self) -> None:
        path = self.write(directory())
        code, out, _ = run("--enable", "--path", str(path), "--today", TODAY)
        self.assertEqual(0, code)
        self.assertIn("1 entries checked, 0 errors", out)


class MissingFields(TempCase):
    def test_missing_country(self) -> None:
        self.assertEqual((1, ["country-missing"]), self.rules(directory(entry(country=None))))

    def test_empty_country(self) -> None:
        self.assertEqual((1, ["country-missing"]), self.rules(directory(entry(country="  "))))

    def test_country_not_a_code(self) -> None:
        self.assertEqual((1, ["country-invalid"]), self.rules(directory(entry(country="xa"))))

    def test_country_not_listed(self) -> None:
        self.assertEqual((1, ["country-unknown"]), self.rules(directory(entry(country="XZ"))))

    def test_missing_language(self) -> None:
        self.assertEqual((1, ["language-missing"]), self.rules(directory(entry(language=None))))

    def test_empty_language(self) -> None:
        self.assertEqual((1, ["language-missing"]), self.rules(directory(entry(language=""))))

    def test_language_not_a_string(self) -> None:
        self.assertEqual((1, ["language-missing"]), self.rules(directory(entry(language=3))))

    def test_bad_for_language_code(self) -> None:
        text = directory(entry(language=None, for_language="UKRAINIAN"))
        self.assertEqual((1, ["language-invalid"]), self.rules(text))

    def test_missing_source(self) -> None:
        self.assertEqual((1, ["source-missing"]), self.rules(directory(entry(source=None))))

    def test_missing_checked(self) -> None:
        self.assertEqual((1, ["checked-missing"]), self.rules(directory(entry(checked=None))))

    def test_missing_name_phone_status(self) -> None:
        text = directory(entry(name=None, phone=None, status=None))
        code, rules = self.rules(text)
        self.assertEqual(1, code)
        self.assertEqual(["name-missing", "phone-missing", "status-missing"], sorted(rules))

    def test_unknown_status(self) -> None:
        self.assertEqual((1, ["status-invalid"]), self.rules(directory(entry(status="maybe"))))

    def test_empty_entry(self) -> None:
        text = HEADER + "\n[[line]]\n\n" + entry()
        self.assertEqual((1, ["empty-entry"]), self.rules(text))

    def test_no_entries(self) -> None:
        self.assertEqual((1, ["no-entries"]), self.rules(HEADER))

    def test_countries_table_missing(self) -> None:
        self.assertEqual((1, ["countries-missing"]), self.rules(entry()))

    def test_finding_points_to_the_entry_line(self) -> None:
        text = directory(entry(), entry(country="XB", language=None))
        _, data = self.check(text)
        finding = data["findings"][0]
        self.assertEqual(2, finding["entry"])
        lines = text.split("\n")
        self.assertEqual("[[line]]", lines[finding["line"] - 1])
        self.assertEqual(2, lines[: finding["line"]].count("[[line]]"))


class Dates(TempCase):
    def test_exactly_twelve_months_is_accepted(self) -> None:
        text = directory(entry(checked="=2025-12-28"))
        self.assertEqual((0, []), self.rules(text, today="2026-12-28"))

    def test_one_day_more_than_twelve_months_is_stale(self) -> None:
        text = directory(entry(checked="=2025-12-27"))
        self.assertEqual((1, ["checked-stale"]), self.rules(text, today="2026-12-28"))

    def test_365_days_across_a_leap_day_is_not_yet_twelve_months(self) -> None:
        # 2024-01-01 to 2024-12-31 is 365 days, but twelve months end on 2025-01-01.
        text = directory(entry(checked="=2024-01-01"))
        self.assertEqual((0, []), self.rules(text, today="2024-12-31"))
        self.assertEqual((0, []), self.rules(text, today="2025-01-01"))
        self.assertEqual((1, ["checked-stale"]), self.rules(text, today="2025-01-02"))

    def test_leap_day_check_is_twelve_months_old_on_28_february(self) -> None:
        text = directory(entry(checked="=2024-02-29"))
        self.assertEqual((0, []), self.rules(text, today="2025-02-28"))
        self.assertEqual((1, ["checked-stale"]), self.rules(text, today="2025-03-01"))

    def test_much_older_is_stale(self) -> None:
        text = directory(entry(checked="=2020-01-01"))
        self.assertEqual((1, ["checked-stale"]), self.rules(text))

    def test_today_itself_is_fine(self) -> None:
        self.assertEqual((0, []), self.rules(directory(entry(checked="=2026-12-28"))))

    def test_future_date(self) -> None:
        self.assertEqual(
            (1, ["checked-future"]), self.rules(directory(entry(checked="=2026-12-29")))
        )
        self.assertEqual(
            (1, ["checked-future"]), self.rules(directory(entry(checked="=2030-01-01")))
        )

    def test_bad_date_formats(self) -> None:
        for value in ("24.12.2026", "2026/12/24", "2026-12", "yesterday", "20261224"):
            with self.subTest(value=value):
                self.assertEqual(
                    (1, ["checked-invalid"]), self.rules(directory(entry(checked=value)))
                )

    def test_impossible_calendar_date_in_a_string(self) -> None:
        self.assertEqual(
            (1, ["checked-invalid"]), self.rules(directory(entry(checked="2025-02-29")))
        )

    def test_date_with_time_is_invalid(self) -> None:
        text = directory(entry(checked="=2026-12-24T10:00:00"))
        self.assertEqual((1, ["checked-invalid"]), self.rules(text))

    def test_date_of_wrong_type(self) -> None:
        self.assertEqual((1, ["checked-invalid"]), self.rules(directory(entry(checked=20261224))))

    def test_default_today_is_the_clock(self) -> None:
        before = datetime.date.today()
        code, data = self.check(directory(entry(checked="=2000-01-01")), today=None)
        after = datetime.date.today()
        self.assertIn(data["today"], {before.isoformat(), after.isoformat()})
        self.assertEqual(1, code)

    def test_bad_today_is_a_usage_error(self) -> None:
        path = self.write(directory())
        for value in ("2026-13-01", "28.12.2026", "today", "2026-02-30"):
            with self.subTest(value=value):
                code, _, err = run("--enable", "--path", str(path), "--today", value)
                self.assertEqual(2, code)
                self.assertIn("--today", err)

    def test_plus_months_helper(self) -> None:
        date = datetime.date
        self.assertEqual(date(2025, 2, 28), cc.plus_months(date(2024, 2, 29), 12))
        self.assertEqual(date(2025, 1, 31), cc.plus_months(date(2024, 1, 31), 12))
        self.assertEqual(date(2025, 2, 28), cc.plus_months(date(2024, 2, 28), 12))


class Addresses(TempCase):
    BAD = (
        "http://lines.example.invalid/help",
        "ftp://lines.example.invalid/help",
        "file:///etc/hostname",
        "javascript:alert(1)",
        "lines.example.invalid/help",
        "https://",
        "https:///help",
        "https://localhost/help",
        "https://LOCALHOST./help",
        "https://foo.localhost/help",
        "https://printer.local/help",
        "https://intranet/help",
        "https://127.0.0.1/help",
        "https://127.1/help",
        "https://2130706433/help",
        "https://0x7f000001/help",
        "https://0177.0.0.1/help",
        "https://0.0.0.0/help",
        "https://10.0.0.1/help",
        "https://172.16.0.1/help",
        "https://192.168.1.1/help",
        "https://169.254.169.254/latest",
        "https://[::1]/help",
        "https://[::]/help",
        "https://[fc00::1]/help",
        "https://[fe80::1]/help",
        "https://[::ffff:127.0.0.1]/help",
        "https://[::ffff:10.0.0.1]/help",
        "https://user:secret@lines.example.invalid/help",
        "https://lines.example.invalid:99999/help",
        "https://lines.example.invalid:abc/help",
        "https://lines.example.invalid/a b",
        "https://lines.example.invalid\\help",
    )

    def test_bad_addresses(self) -> None:
        for url in self.BAD:
            with self.subTest(url=url):
                self.assertEqual((1, ["source-invalid"]), self.rules(directory(entry(source=url))))

    def test_good_addresses(self) -> None:
        for url in (
            "https://lines.example.invalid",
            "https://lines.example.invalid/help?lang=en#top",
            "https://sub.lines.example.invalid/help",
        ):
            with self.subTest(url=url):
                self.assertEqual((0, []), self.rules(directory(entry(source=url))))


class DuplicatesAndCharacters(TempCase):
    def test_duplicate_country_and_phone(self) -> None:
        text = directory(entry(), entry(name="Another Name", phone="555-0100"))
        self.assertEqual((1, ["duplicate"]), self.rules(text))

    def test_duplicate_country_and_name(self) -> None:
        text = directory(entry(), entry(name="example  line", phone="555-0102"))
        self.assertEqual((1, ["duplicate"]), self.rules(text))

    def test_invisible_and_bidi_characters(self) -> None:
        for ch in ("\u200b", "\u202e", "\u2066", "\ufeff", "\x07", "\u2028"):
            with self.subTest(ch=repr(ch)):
                text = directory(entry(name="Example" + ch + " Line"))
                self.assertEqual((1, ["bad-characters"]), self.rules(text))

    def test_messages_do_not_echo_control_characters(self) -> None:
        text = directory(entry(country="X\u202eA"))
        path = self.write(text)
        code, out, err = run("--enable", "--path", str(path), "--today", TODAY)
        self.assertEqual(1, code)
        self.assertNotIn("\u202e", out + err)


class InputErrors(TempCase):
    def assertInputError(self, content: str | bytes, *argv: str) -> str:
        code, data = self.check(content, *argv)
        self.assertEqual(2, code, data)
        self.assertEqual(2, data["exit_code"])
        self.assertIn("error", data)
        return data["error"]

    def test_malformed_toml(self) -> None:
        self.assertIn("not valid TOML", self.assertInputError(directory() + "\nbroken = [\n"))

    def test_duplicate_key_is_malformed(self) -> None:
        self.assertInputError(directory(entry() + 'country = "XB"\n'))

    def test_not_utf8(self) -> None:
        self.assertIn("not valid UTF-8", self.assertInputError(b"\xff\xfe[[line]]\n"))

    def test_utf16(self) -> None:
        self.assertInputError(directory().encode("utf-16"))

    def test_nul_byte(self) -> None:
        self.assertIn("NUL", self.assertInputError(directory().encode() + b"\x00"))

    def test_empty_file_has_no_entries(self) -> None:
        code, rules = self.rules(b"")
        self.assertEqual(1, code)
        self.assertIn("no-entries", rules)

    def test_oversized_file(self) -> None:
        big = directory().encode() + b"# " + b"x" * (cc.MAX_FILE_BYTES + 10) + b"\n"
        self.assertIn("larger", self.assertInputError(big))

    def test_deep_nesting(self) -> None:
        deep = "x = " + "[" * 40 + "]" * 40 + "\n"
        self.assertIn("nested", self.assertInputError(directory() + deep))
        deep_tables = "x = " + "{" * 40 + "}" * 40 + "\n"
        self.assertIn("nested", self.assertInputError(directory() + deep_tables))

    def test_brackets_inside_strings_are_not_nesting(self) -> None:
        text = directory(entry(name="Example " + "[" * 40 + " Line"))
        self.assertEqual((0, []), self.rules(text))

    def test_missing_file(self) -> None:
        code, _, err = run("--enable", "--path", str(self.dir / "absent.toml"))
        self.assertEqual(2, code)
        self.assertIn("check_crisis_lines", err)

    def test_folder_instead_of_file(self) -> None:
        code, _, err = run("--enable", "--path", str(self.dir))
        self.assertEqual(2, code)
        self.assertIn("not a regular file", err)

    def test_symbolic_link_is_not_followed(self) -> None:
        target = self.write(directory(), "real.toml")
        link = self.dir / "link.toml"
        link.symlink_to(target)
        code, _, err = run("--enable", "--path", str(link))
        self.assertEqual(2, code)
        self.assertIn("symbolic link", err)

    def test_symbolic_link_outside(self) -> None:
        outside = self.write(directory(), "outside.toml")
        sub = self.dir / "repo"
        sub.mkdir()
        link = sub / "lines.toml"
        link.symlink_to(outside)
        code, _, _ = run("--enable", "--root", str(sub), "--path", "lines.toml")
        self.assertEqual(2, code)

    def test_dangling_link_and_link_loop(self) -> None:
        dangling = self.dir / "dangling.toml"
        dangling.symlink_to(self.dir / "nowhere.toml")
        loop = self.dir / "loop.toml"
        loop.symlink_to(loop)
        for path in (dangling, loop):
            with self.subTest(path=path.name):
                self.assertEqual(2, run("--enable", "--path", str(path))[0])

    def test_fifo_does_not_block(self) -> None:
        fifo = self.dir / "fifo.toml"
        os.mkfifo(fifo)
        start = time.monotonic()
        code, _, err = run("--enable", "--path", str(fifo))
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(2, code)
        self.assertIn("not a regular file", err)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads every file")
    def test_unreadable_file(self) -> None:
        path = self.write(directory())
        path.chmod(0)
        self.addCleanup(path.chmod, 0o644)
        self.assertEqual(2, run("--enable", "--path", str(path))[0])

    def test_huge_integer(self) -> None:
        text = directory() + "\nbig = " + "9" * 20000 + "\n"
        self.assertInputError(text)


class CommandLine(TempCase):
    def test_off_by_default(self) -> None:
        path = self.write(directory())
        code, _, err = run("--path", str(path))
        self.assertEqual(2, code)
        self.assertIn("off", err)
        self.assertIn(cc.ENABLE_ENV, err)

    def test_other_env_values_stay_off(self) -> None:
        path = self.write(directory())
        for value in ("0", "yes", "true", ""):
            with self.subTest(value=value):
                code, _, _ = run("--path", str(path), env={cc.ENABLE_ENV: value})
                self.assertEqual(2, code)

    def test_env_enables(self) -> None:
        path = self.write(directory())
        code, _, _ = run("--path", str(path), "--today", TODAY, env={cc.ENABLE_ENV: "1"})
        self.assertEqual(0, code)

    def test_enable_option(self) -> None:
        path = self.write(directory())
        self.assertEqual(0, run("--enable", "--path", str(path), "--today", TODAY)[0])

    def test_help(self) -> None:
        for flag in ("--help", "-h"):
            code, out, _ = run(flag)
            self.assertEqual(0, code)
            self.assertIn("--today", out)

    def test_unknown_option(self) -> None:
        self.assertEqual(2, run("--enable", "--no-such-option")[0])

    def test_positional_file(self) -> None:
        path = self.write(directory())
        self.assertEqual(0, run("--enable", str(path), "--today", TODAY)[0])

    def test_two_files_are_refused(self) -> None:
        path = self.write(directory())
        self.assertEqual(2, run("--enable", str(path), str(path))[0])
        self.assertEqual(2, run("--enable", "--path", str(path), str(path))[0])

    def test_root_and_relative_path(self) -> None:
        target = self.dir / cc.DEFAULT_FILE
        target.parent.mkdir(parents=True)
        target.write_text(directory(), encoding="utf-8")
        self.assertEqual(0, run("--enable", "--root", str(self.dir), "--today", TODAY)[0])
        code, _, _ = run(
            "--enable", "--root", str(self.dir), "--path", cc.DEFAULT_FILE, "--today", TODAY
        )
        self.assertEqual(0, code)

    def test_root_without_directory(self) -> None:
        self.assertEqual(2, run("--enable", "--root", str(self.dir))[0])

    def test_hostile_arguments_do_not_crash(self) -> None:
        for arg in ("", "-", "--", "a\x00b", "a" * 5000, "/etc/passwd", ".git/config"):
            with self.subTest(arg=arg[:10]):
                code, _, _ = run("--enable", arg)
                self.assertIn(code, (0, 1, 2))

    def test_subprocess_exit_codes(self) -> None:
        good = self.write(directory(), "good.toml")
        bad = self.write(directory(entry(language=None)), "bad.toml")
        broken = self.write("x = [\n", "broken.toml")
        env = dict(os.environ, **{cc.ENABLE_ENV: "1"})
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        cases = ((good, 0), (bad, 1), (broken, 2))
        for path, expected in cases:
            with self.subTest(path=path.name):
                done = subprocess.run(
                    [sys.executable, str(SCRIPT), "--path", str(path), "--today", TODAY],
                    capture_output=True,
                    text=True,
                    env=env,
                    timeout=60,
                    check=False,
                )
                self.assertEqual(expected, done.returncode, done.stderr)
        env.pop(cc.ENABLE_ENV)
        done = subprocess.run(
            [sys.executable, str(SCRIPT)], capture_output=True, text=True, env=env, timeout=60
        )
        self.assertEqual(2, done.returncode)

    def test_check_does_not_modify_the_file(self) -> None:
        path = self.write(directory(entry(language=None)))
        before = path.read_bytes()
        run("--enable", "--path", str(path), "--today", TODAY)
        self.assertEqual(before, path.read_bytes())
        self.assertEqual(["lines.toml"], sorted(p.name for p in self.dir.iterdir()))


class RealRepository(unittest.TestCase):
    """The repository's own directory, read only. The result is whatever the data says."""

    def test_real_directory_is_read_and_answered(self) -> None:
        code, out, err = run("--enable", "--json", "--today", TODAY)
        self.assertIn(code, (0, 1), err)
        data = json.loads(out)
        self.assertEqual(code, data["exit_code"])
        self.assertGreater(data["entries"], 0)

    def test_real_directory_findings_match_its_fields(self) -> None:
        parsed = tomllib.loads(REAL_FILE.read_text(encoding="utf-8"))
        missing_language = {
            i
            for i, line in enumerate(parsed["line"], 1)
            if not str(line.get("language", "")).strip()
            and not str(line.get("for_language", "")).strip()
        }
        _, out, _ = run("--enable", "--json", "--today", TODAY)
        reported = {
            f["entry"] for f in json.loads(out)["findings"] if f["rule"] == "language-missing"
        }
        self.assertEqual(missing_language, reported)

    def test_real_directory_dates_are_judged_by_today(self) -> None:
        parsed = tomllib.loads(REAL_FILE.read_text(encoding="utf-8"))
        newest = max(line["checked"] for line in parsed["line"])
        later = cc.plus_months(newest, 12) + datetime.timedelta(days=1)
        _, out, _ = run("--enable", "--json", "--today", later.isoformat())
        stale = [f for f in json.loads(out)["findings"] if f["rule"] == "checked-stale"]
        self.assertEqual(len(parsed["line"]), len(stale))


if __name__ == "__main__":
    unittest.main()
