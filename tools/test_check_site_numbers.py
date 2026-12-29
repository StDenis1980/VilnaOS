#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_site_numbers.py (D314).

The fixtures are small made-up repositories with a measurements page and a
measurement log. Hardware names in the fixtures are invented (TestBoard-4C-8GB).
No network and no root are needed.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "check_site_numbers.py"
ENABLE_ENV = "VILNA_CHECK_SITE_NUMBERS"

LOG = """# Measurements

## Night runs, 23–25 December 2026

Laptop TestBoard-4C-8GB, processor only.

| Set | 24→25.12 | runs |
| --- | ---: | ---: |
| dialog (of 80) | 75 (75–75) | 20 |
| advice (of 30) | 27,5 (27–29) | 20 |

## Speed on the processor, 2 December 2026

Laptop TestBoard-4C-8GB. llama-bench, 3 runs.

| Configuration | pp512 | tg128 |
| --- | ---: | ---: |
| processor | 32,3 | 13,00 |
| graphics | 187,9 | 9,72 |
"""

PAGE = """<!doctype html>
<html lang="en">
<head><title>Measurements</title></head>
<body>
<main>
  <h1>Measurements</h1>
  <p>Last updated 2026-12-25.</p>
  <h2>Answer quality</h2>
  <p>Laptop TestBoard-4C-8GB, processor only. Night of 2026-12-24 to 25.</p>
  <table class="bench">
    <thead><tr><th>Test</th><th>Result</th><th>Runs</th></tr></thead>
    <tbody>
      <tr><th>Conversations</th><td class="num">75 / 80 (75–75)</td><td class="num">20</td></tr>
      <tr><th>Advice</th><td class="num">27.5 / 30 (27–29)</td><td class="num">20</td></tr>
    </tbody>
  </table>
  <h2>Speed</h2>
  <p>In tokens per second.</p>
  <table class="bench">
    <thead><tr><th>Computer</th><th>Read</th><th>Write</th></tr></thead>
    <tbody>
      <tr><th>Laptop TestBoard-4C-8GB, processor (2026-12-02)</th>
        <td class="num">32.3</td><td class="num">13.0</td></tr>
      <tr><th>The same laptop, graphics</th><td class="num">187.9</td><td class="num">9.7</td></tr>
    </tbody>
  </table>
</main>
</body>
</html>
"""

PAGE_UK = (
    PAGE.replace('lang="en"', 'lang="uk"')
    .replace("Last updated 2026-12-25.", "Оновлено 25.12.2026.")
    .replace(
        "Laptop TestBoard-4C-8GB, processor only. Night of 2026-12-24 to 25.",
        "Ноутбук TestBoard-4C-8GB, лише процесор. Ніч з 24 на 25.12.2026.",
    )
    .replace("27.5 / 30", "27,5 / 30")
    .replace(
        "Laptop TestBoard-4C-8GB, processor (2026-12-02)", "Ноутбук TestBoard-4C-8GB (02.12.2026)"
    )
    .replace("The same laptop, graphics", "Той самий ноутбук, графіка")
    .replace(">32.3<", ">32,3<")
    .replace(">13.0<", ">13,0<")
    .replace(">187.9<", ">187,9<")
    .replace(">9.7<", ">9,7<")
)


def run(
    root: Path, *args: str, enable: bool = True, env_flag: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.pop(ENABLE_ENV, None)
    if env_flag is not None:
        env[ENABLE_ENV] = env_flag
    cmd = [sys.executable, str(TOOL), "--root", str(root), *args]
    if enable:
        cmd.append("--enable")
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60, check=False)


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="d314-"))
        self.root = self.tmp / "repo"
        (self.root / "docs").mkdir(parents=True)
        (self.root / "site" / "public" / "measurements").mkdir(parents=True)
        (self.root / "site" / "public" / "uk" / "measurements").mkdir(parents=True)
        (self.root / "docs" / "benchmarks.md").write_text(LOG, encoding="utf-8")
        self.page = self.root / "site" / "public" / "measurements" / "index.html"
        self.page_uk = self.root / "site" / "public" / "uk" / "measurements" / "index.html"
        self.page.write_text(PAGE, encoding="utf-8")
        self.page_uk.write_text(PAGE_UK, encoding="utf-8")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def change(self, path: Path, old: str, new: str) -> None:
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")


class ValidPages(Fixture):
    def test_valid_fixture_passes(self) -> None:
        result = run(self.root)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("0 errors", result.stdout)

    def test_localized_page_with_decimal_comma_and_local_dates_passes(self) -> None:
        result = run(self.root, "--page", "site/public/uk/measurements/index.html")
        self.assertEqual(0, result.returncode, result.stderr)

    def test_documented_rounding_passes(self) -> None:
        # 9,72 in the log is shown as 9.7; 13,00 as 13.0.
        result = run(self.root, "--page", "site/public/measurements/index.html")
        self.assertEqual(0, result.returncode, result.stderr)

    def test_json_output(self) -> None:
        result = run(self.root, "--json")
        self.assertEqual(0, result.returncode, result.stderr)
        data = json.loads(result.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(0, data["exit_code"])
        self.assertEqual([], data["findings"])

    def test_live_repository_pages_are_backed_by_the_log(self) -> None:
        result = subprocess.run(
            [sys.executable, str(TOOL), "--enable"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("measurements pages checked", result.stdout)


class Mismatches(Fixture):
    def assert_fails(self, rule: str, *args: str) -> str:
        result = run(self.root, *args)
        self.assertEqual(1, result.returncode, result.stdout + result.stderr)
        self.assertIn(rule, result.stderr)
        return result.stderr

    def test_fabricated_number(self) -> None:
        self.change(self.page, ">187.9<", ">999.9<")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("unbacked-number")

    def test_slightly_altered_number(self) -> None:
        self.change(self.page, ">9.7<", ">9.8<")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("unbacked-number")

    def test_altered_number_that_belongs_to_another_date(self) -> None:
        # 32 is not a result of the speed run; use a value absent from that date.
        self.change(self.page, "75 / 80", "76 / 80")
        shutil.rmtree(self.page_uk.parent.parent)
        err = self.assert_fails("unbacked-number")
        self.assertIn("76", err)

    def test_fabricated_number_on_localized_page(self) -> None:
        self.change(self.page_uk, ">32,3<", ">33,3<")
        self.assert_fails("unbacked-number", "--page", "site/public/uk/measurements/index.html")

    def test_missing_date(self) -> None:
        self.change(self.page, " Night of 2026-12-24 to 25.", "")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("missing-date")

    def test_invalid_date(self) -> None:
        self.change(self.page, "2026-12-02", "2026-02-30")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("invalid-date")

    def test_date_not_in_log(self) -> None:
        self.change(self.page, "2026-12-02", "2026-12-03")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("date-not-in-log")

    def test_missing_hardware(self) -> None:
        for path in (self.page,):
            text = path.read_text(encoding="utf-8")
            for word in ("Laptop", "laptop", "processor", "graphics", "TestBoard-4C-8GB"):
                text = text.replace(word, "thing")
            path.write_text(text, encoding="utf-8")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("missing-hardware")

    def test_hardware_not_in_log(self) -> None:
        self.change(
            self.page,
            "Laptop TestBoard-4C-8GB, processor (2026-12-02)",
            "Laptop OtherBoard-8C (2026-12-02)",
        )
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("hardware-not-in-log")

    def test_unit_mismatch(self) -> None:
        log = self.root / "docs" / "benchmarks.md"
        log.write_text(
            LOG.replace("| processor | 32,3 | 13,00 |", "| processor | 32,3 s | 13,00 s |"),
            encoding="utf-8",
        )
        self.change(self.page, ">32.3<", ">32.3 ms<")
        shutil.rmtree(self.page_uk.parent.parent)
        self.assert_fails("unit-mismatch")

    def test_missing_measurement_file(self) -> None:
        (self.root / "docs" / "benchmarks.md").unlink()
        result = run(self.root)
        self.assertEqual(2, result.returncode)
        self.assertIn("missing", result.stderr)

    def test_no_pages(self) -> None:
        shutil.rmtree(self.root / "site")
        result = run(self.root)
        self.assertEqual(1, result.returncode)
        self.assertIn("no-pages", result.stderr)

    def test_json_findings(self) -> None:
        self.change(self.page, ">9.7<", ">9.8<")
        shutil.rmtree(self.page_uk.parent.parent)
        result = run(self.root, "--json")
        self.assertEqual(1, result.returncode)
        data = json.loads(result.stdout)
        self.assertFalse(data["ok"])
        self.assertTrue(any(f["rule"] == "unbacked-number" for f in data["findings"]))


class Switch(Fixture):
    def test_off_by_default_exit_2(self) -> None:
        result = run(self.root, enable=False)
        self.assertEqual(2, result.returncode)
        self.assertIn(ENABLE_ENV, result.stderr)

    def test_env_flag_turns_it_on(self) -> None:
        result = run(self.root, enable=False, env_flag="1")
        self.assertEqual(0, result.returncode, result.stderr)

    def test_env_flag_other_value_stays_off(self) -> None:
        result = run(self.root, enable=False, env_flag="0")
        self.assertEqual(2, result.returncode)

    def test_enable_option(self) -> None:
        result = run(self.root, enable=True)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_help_exit_0(self) -> None:
        result = run(self.root, "--help", enable=False)
        self.assertEqual(0, result.returncode)

    def test_unknown_option_exit_2(self) -> None:
        result = run(self.root, "--no-such-option")
        self.assertEqual(2, result.returncode)

    def test_declares_enable_env(self) -> None:
        source = TOOL.read_text(encoding="utf-8")
        self.assertIn('ENABLE_ENV = "VILNA_CHECK_SITE_NUMBERS"', source)
        self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", source)


class Hostile(Fixture):
    def test_huge_page_exit_2(self) -> None:
        self.page.write_bytes(b"<p>" + b"1 " * (2 * 1024 * 1024) + b"</p>")
        result = run(self.root)
        self.assertEqual(2, result.returncode)
        self.assertIn("larger", result.stderr)

    def test_huge_log_exit_2(self) -> None:
        (self.root / "docs" / "benchmarks.md").write_bytes(b"1\n" * (2 * 1024 * 1024))
        result = run(self.root)
        self.assertEqual(2, result.returncode)

    def test_deep_html_exit_2(self) -> None:
        self.page.write_text("<div>" * 500 + "1" + "</div>" * 500, encoding="utf-8")
        result = run(self.root)
        self.assertEqual(2, result.returncode)
        self.assertIn("nested deeper", result.stderr)

    def test_deep_json_log_exit_2(self) -> None:
        (self.root / "docs" / "benchmarks.md").write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
        result = run(self.root)
        self.assertEqual(2, result.returncode)

    def test_invalid_json_log_exit_2(self) -> None:
        (self.root / "docs" / "benchmarks.md").write_text('{"meta": ', encoding="utf-8")
        result = run(self.root)
        self.assertEqual(2, result.returncode)
        self.assertIn("invalid JSON", result.stderr)

    def test_json_log_passes(self) -> None:
        doc = {
            "format": "gloxi-bench-results",
            "meta": {"date": "2026-12-02", "hardware": "TestBoard-4C-8GB laptop"},
            "summary": {"read": 32.3, "write": 13.0},
            "night": {
                "date": "2026-12-24",
                "end": "2026-12-25",
                "dialog": 75,
                "of": 80,
                "advice": 27.5,
                "low": 27,
                "high": 29,
                "runs": 20,
                "advice_of": 30,
            },
            "graphics": {"read": 187.9, "write": 9.72},
        }
        (self.root / "docs" / "benchmarks.md").write_text(json.dumps(doc), encoding="utf-8")
        result = run(self.root)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_symlink_page_exit_2(self) -> None:
        outside = self.tmp / "outside.html"
        outside.write_text(PAGE, encoding="utf-8")
        self.page.unlink()
        self.page.symlink_to(outside)
        result = run(self.root)
        self.assertEqual(2, result.returncode)
        self.assertIn("symbolic link", result.stderr)

    def test_symlink_log_exit_2(self) -> None:
        outside = self.tmp / "outside.md"
        outside.write_text(LOG, encoding="utf-8")
        log = self.root / "docs" / "benchmarks.md"
        log.unlink()
        log.symlink_to(outside)
        result = run(self.root)
        self.assertEqual(2, result.returncode)

    def test_path_traversal_exit_2(self) -> None:
        result = run(self.root, "--page", "../outside.html")
        self.assertEqual(2, result.returncode)
        result = run(self.root, "--measurements", "/etc/passwd")
        self.assertEqual(2, result.returncode)

    def test_directory_instead_of_page_exit_2(self) -> None:
        self.page.unlink()
        self.page.mkdir()
        result = run(self.root)
        self.assertEqual(2, result.returncode)

    def test_not_utf8_exit_2(self) -> None:
        self.page.write_bytes(b"<p>\xff\xfe 12</p>")
        result = run(self.root)
        self.assertEqual(2, result.returncode)
        self.assertIn("UTF-8", result.stderr)

    def test_nul_byte_exit_2(self) -> None:
        self.page.write_bytes(PAGE.encode("utf-8") + b"\x00")
        result = run(self.root)
        self.assertEqual(2, result.returncode)

    def test_malformed_html_does_not_crash(self) -> None:
        self.page.write_text(
            "<html><body><main><h2>Speed<p>Laptop TestBoard-4C-8GB 2026-12-02 <td class=num>32.3",
            encoding="utf-8",
        )
        result = run(self.root)
        self.assertIn(result.returncode, (0, 1), result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_fifo_exit_2(self) -> None:
        self.page.unlink()
        os.mkfifo(self.page)
        result = run(self.root)
        self.assertEqual(2, result.returncode)


if __name__ == "__main__":
    unittest.main()
