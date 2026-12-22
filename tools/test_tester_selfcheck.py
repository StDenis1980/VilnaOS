#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Unit and hostile tests for tools/tester_selfcheck.py (wave 13, D216).

Every identifier, email, address, path, serial number, and token in these tests is
invented and assembled from pieces. Strictly offline; no network or root required.

Run: python3 tools/test_tester_selfcheck.py
"""

from __future__ import annotations

import ast
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import tester_selfcheck as sc  # noqa: E402

ON = {sc.ENV_FLAG: "1"}
REAL_GUIDE = HERE.parent / "docs" / "alpha-tester-guide.md"


class _InterruptingReader(io.StringIO):
    """StringIO that raises KeyboardInterrupt after returning a set number of lines."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__()
        self._lines = list(lines)

    def readline(self, size: int = -1) -> str:
        if self._lines:
            return self._lines.pop(0)
        raise KeyboardInterrupt


class TestGuideParsing(unittest.TestCase):
    def test_parses_real_alpha_tester_guide(self) -> None:
        title, items = sc.parse_guide_file(REAL_GUIDE)
        self.assertIn("Vilna Blavet", title)
        self.assertEqual(len(items), 14)
        self.assertEqual(items[0].item_id, "C01")
        self.assertEqual(items[-1].item_id, "C14")
        sections = [item.section for item in items]
        self.assertEqual(sections.count("Перед початком"), 3)
        self.assertEqual(sections.count("Встановлення"), 4)
        self.assertEqual(sections.count("Щодня"), 3)
        self.assertEqual(sections.count("Якщо щось пішло не так"), 4)
        self.assertNotIn("Відомі обмеження", sections)

    def test_ignores_comments_fences_and_joins_continuations(self) -> None:
        md = (
            "<!-- SPDX-License-Identifier: GPL-3.0-or-later\n"
            "- hidden item\n"
            "-->\n"
            "# Custom Guide\n\n"
            "## Setup\n"
            "<!--\n- hidden inside section\n-->\n"
            "- First check\n"
            "  with continuation line\n"
            "```bash\n"
            "- not a checklist item\n"
            "```\n"
            "1. Numbered check\n"
        )
        title, items = sc.parse_guide_text(md)
        self.assertEqual(title, "Custom Guide")
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].text, "First check with continuation line")
        self.assertEqual(items[1].text, "Numbered check")

    def test_empty_guide_rejected(self) -> None:
        with self.assertRaises(sc.SelfCheckError):
            sc.parse_guide_text("# Only title\n\n## Section\nJust prose.\n")

    def test_oversized_guide_lines_and_items_rejected(self) -> None:
        too_many_lines = "# T\n## S\n- one\n" + ("prose\n" * (sc.MAX_GUIDE_LINES + 5))
        with self.assertRaisesRegex(sc.SelfCheckError, "lines"):
            sc.parse_guide_text(too_many_lines)

        too_many_items = "# T\n## S\n" + ("- item\n" * (sc.MAX_ITEMS + 1))
        with self.assertRaises(sc.SelfCheckError):
            sc.parse_guide_text(too_many_items)


class TestAnonymization(unittest.TestCase):
    def test_scrubs_all_personal_data_and_secrets_built_from_pieces(self) -> None:
        # Build all fake sensitive strings from pieces.
        email_plain = "oksana.test" + "@" + "example.invalid"
        email_pct = "taras" + "%40" + "example.invalid"
        email_fw = "ivan" + "\uff20" + "example.invalid"
        email_zwsp = "maria" + "\u200b@" + "\u200bexample.invalid"
        email_local = "petro" + "@" + "laptop"
        ipv4 = ".".join(["192", "0", "2", "55"])
        ipv6 = "2001:" + "db8::55"
        ipv6_link = "fe80:" + ":1%eth0"
        mac = ":".join(["02", "00", "5e", "10", "00", "01"])
        mac_bare = "02005e" + "100001"
        uuid_val = "-".join(["123e4567", "e89b", "42d3", "a456", "426614174000"])
        home_linux = "/" + "home/" + "oksana" + "/secret.txt"
        home_space = "/" + "var/home/" + "Anna Kowalska" + "/docs/note.md"
        home_win = "C:" + "\\" + "Users" + "\\" + "ivan" + "\\" + "file.log"
        home_tilde = "~" + "petro" + "/.config/app"
        home_env = "$" + "HOME" + "/private"
        gh_tok = "ghp_" + "AbCdEf0123456789XyZ12345"
        jwt_tok = "eyJhbGciOi" + "Jub25lIn0." + "eyJzdWIiOi" + "IxMjM0NTYifQ." + "c2lnbmF0dXJlMTIz"
        auth_hdr = "Bearer " + "FakeTokenValue987654321"
        pwd_assign = "password=" + "VygadanyiPass42!"
        rec_key = "-".join(["A1B2", "C3D4", "E5F6", "G7H8", "I9J0", "K1L2"])
        pem = "-----BEGIN " + "FAKE KEY-----\n" + "AAAA1111BBBB\n" + "-----END " + "FAKE KEY-----"
        serial = "Serial Number: " + "SN-FAKE-0042-XYZ"
        host_lbl = "hostname=" + "vygadanyi-laptop"
        host_local = "my-alpha-pc" + ".local"
        iban = "UA21 " + "3223 1300 " + "0002 6007 " + "2335 6600 1"
        phone = "+380 " + "50 123 " + "45 67"
        digits = "987654" + "321"
        url_val = "https://" + "private.example.invalid" + "/invite?code=abc"
        custom_name = "VygadanyiTester"

        samples = [
            f"Contact {email_plain} or {email_pct} or {email_fw} or {email_zwsp} or {email_local}",
            f"Net {ipv4} {ipv6} {ipv6_link} ::1 mac {mac} bare {mac_bare} uuid {uuid_val}",
            f"Paths {home_linux} {home_space} {home_win} {home_tilde} {home_env}",
            f"Tokens {gh_tok} {jwt_tok} {auth_hdr} {pwd_assign} {rec_key}",
            f"Key {pem}",
            f"HW {serial} {host_lbl} {host_local}",
            f"Nums {iban} phone {phone} id {digits} link {url_val} who {custom_name}",
        ]

        forbidden = [
            "oksana.test",
            "example.invalid",
            "laptop",
            ipv4,
            ipv6,
            "fe80::1",
            mac,
            mac_bare,
            uuid_val,
            "oksana",
            "Anna Kowalska",
            "ivan",
            "petro",
            gh_tok,
            "eyJhbGciOi",
            "FakeTokenValue",
            "VygadanyiPass42",
            "A1B2-C3D4",
            "AAAA1111BBBB",
            "SN-FAKE-0042-XYZ",
            "vygadanyi-laptop",
            "my-alpha-pc",
            "3223 1300",
            "123 45 67",
            digits,
            custom_name,
        ]

        combined_out = []
        total_counts: dict[str, int] = {}
        for sample in samples:
            out, counts = sc.anonymize_text(sample, extra_terms=[custom_name])
            combined_out.append(out)
            for k, v in counts.items():
                total_counts[k] = total_counts.get(k, 0) + v

        joined = "\n".join(combined_out)
        for secret in forbidden:
            self.assertNotIn(secret, joined, f"Leaked sensitive value: {secret!r}")

        for expected_kind in (
            "email",
            "ip",
            "mac",
            "id",
            "path",
            "secret",
            "serial",
            "host",
            "number",
            "url",
            "custom",
        ):
            self.assertGreater(total_counts.get(expected_kind, 0), 0, f"Missing {expected_kind}")

    def test_preserves_benign_dates_times_and_issue_refs(self) -> None:
        text = "Tested on 2026-12-22 at 12:34:56, saw issue #486, 8 GB RAM, 999.999.999.999."
        out, counts = sc.anonymize_text(text)
        self.assertIn("2026-12-22", out)
        self.assertIn("12:34:56", out)
        self.assertIn("#486", out)
        self.assertIn("999.999.999.999", out)
        self.assertEqual(counts, {})

    def test_strips_bidi_control_and_escapes_markdown(self) -> None:
        hostile = "ok\u202e\u115f\x00 | fake | [click](x) `code`"
        anon, _ = sc.anonymize_text(hostile)
        self.assertNotIn("\u202e", anon)
        self.assertNotIn("\x00", anon)
        self.assertNotIn("\u115f", anon)
        escaped = sc._escape_md_cell(anon)
        self.assertIn("\\|", escaped)
        self.assertIn("\\[click\\]", escaped)
        self.assertIn("\\`code\\`", escaped)


class TestInteractiveAndReviewGate(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.guide = self.tmp / "guide.md"
        self.guide.write_text(
            "# Mini Guide\n\n## Checks\n- Boot live USB\n- Disk encryption works\n- Sleep test\n",
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_interactive_yes_no_skip_and_review_save_confirmed(self) -> None:
        out_file = self.tmp / "report.md"
        email = "tester" + "@" + "example.invalid"
        stdin = io.StringIO(
            f"так\nWorked fine, contact {email}\nbogus\nn\nFailed on laptop.local\ns\n\ny\n"
        )
        stdout = io.StringIO()
        stderr = io.StringIO()

        code = sc.main(
            ["--guide", str(self.guide), "--output", str(out_file), "--date", "2026-12-22"],
            env=ON,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
        )
        # Exit 1 because one item was answered "no".
        self.assertEqual(code, 1)
        self.assertEqual(stderr.getvalue(), "")

        shown = stdout.getvalue()
        begin_idx = shown.index("--- BEGIN ANONYMIZED REPORT ---")
        end_idx = shown.index("--- END ANONYMIZED REPORT ---")
        prompt_idx = shown.index("Have you read the full anonymized report above?")
        self.assertLess(begin_idx, end_idx)
        self.assertLess(end_idx, prompt_idx)

        self.assertTrue(out_file.exists())
        saved = out_file.read_text(encoding="utf-8")
        self.assertNotIn(email, saved)
        self.assertNotIn("laptop.local", saved)
        self.assertIn("<email>", saved)
        self.assertIn("<host>", saved)
        self.assertIn("1 yes, 1 no, 1 skipped (total 3)", saved)

        mode = stat.S_IMODE(out_file.stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_review_gate_decline_does_not_write_file(self) -> None:
        out_file = self.tmp / "declined.md"
        stdin = io.StringIO("y\n\ny\n\ny\n\nn\n")
        stdout = io.StringIO()
        stderr = io.StringIO()

        code = sc.main(
            ["--guide", str(self.guide), "--output", str(out_file), "--date", "2026-12-22"],
            env=ON,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
        )
        self.assertEqual(code, 1)
        self.assertFalse(out_file.exists())
        self.assertIn("Report not saved.", stdout.getvalue())

    def test_eof_and_quit_and_keyboard_interrupt_handled_cleanly(self) -> None:
        # Quit on second item
        stdout = io.StringIO()
        code = sc.main(
            ["--guide", str(self.guide), "--date", "2026-12-22"],
            env=ON,
            stdin=io.StringIO("y\nok\nq\n"),
            stdout=stdout,
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 0)
        self.assertIn("1 yes, 0 no, 2 skipped (total 3)", stdout.getvalue())

        # EOF immediately
        stdout2 = io.StringIO()
        code2 = sc.main(
            ["--guide", str(self.guide), "--date", "2026-12-22"],
            env=ON,
            stdin=io.StringIO(""),
            stdout=stdout2,
            stderr=io.StringIO(),
        )
        self.assertEqual(code2, 0)
        self.assertIn("0 yes, 0 no, 3 skipped (total 3)", stdout2.getvalue())

        # KeyboardInterrupt after first answer
        stdout3 = io.StringIO()
        code3 = sc.main(
            ["--guide", str(self.guide), "--date", "2026-12-22"],
            env=ON,
            stdin=_InterruptingReader(["y\n"]),
            stdout=stdout3,
            stderr=io.StringIO(),
        )
        self.assertEqual(code3, 0)
        self.assertIn("Interrupted; remaining items marked as skipped.", stdout3.getvalue())

        # Too many invalid attempts -> marked as skipped
        stdout4 = io.StringIO()
        bad_inputs = "bad\n" * sc.MAX_INVALID_ATTEMPTS + "\nq\n"
        code4 = sc.main(
            ["--guide", str(self.guide), "--date", "2026-12-22"],
            env=ON,
            stdin=io.StringIO(bad_inputs),
            stdout=stdout4,
            stderr=io.StringIO(),
        )
        self.assertEqual(code4, 0)
        self.assertIn("Too many invalid answers; marking as skipped.", stdout4.getvalue())


class TestScriptedAnswersAndHostileInputs(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_scripted_answers_json_output_and_confirm_save(self) -> None:
        ans_file = self.tmp / "answers.json"
        out_file = self.tmp / "out.json"
        fake_ip = ".".join(["198", "51", "100", "7"])
        ans_file.write_text(
            json.dumps(
                {
                    "answers": [
                        {"id": "C01", "answer": "yes", "note": f"Ready from {fake_ip}"},
                        {"id": "C02", "answer": "skip", "note": "Not tested"},
                    ]
                }
            ),
            encoding="utf-8",
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        code = sc.main(
            [
                "--enable",
                "--guide",
                str(REAL_GUIDE),
                "--answers",
                str(ans_file),
                "--format",
                "json",
                "--output",
                str(out_file),
                "--confirm-save",
                "--date",
                "2026-12-22",
            ],
            env={},
            stdin=io.StringIO(""),
            stdout=stdout,
            stderr=stderr,
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr.getvalue(), "")
        data = json.loads(out_file.read_text(encoding="utf-8"))
        self.assertTrue(data["anonymized"])
        self.assertFalse(data["network_used"])
        self.assertEqual(data["summary"]["total"], 14)
        self.assertEqual(data["summary"]["yes"], 1)
        self.assertEqual(data["summary"]["skip"], 13)
        self.assertNotIn(fake_ip, json.dumps(data))
        self.assertEqual(data["results"][0]["note"], "Ready from <ip>")

    def test_scripted_answers_dict_schema(self) -> None:
        ans_file = self.tmp / "answers_map.json"
        ans_file.write_text(
            json.dumps({"C01": "yes", "C02": {"answer": "no", "note": "Slow boot"}}),
            encoding="utf-8",
        )
        parsed = sc.load_answers_file(ans_file)
        self.assertEqual(parsed["C01"], ("yes", ""))
        self.assertEqual(parsed["C02"], ("no", "Slow boot"))

    def test_disabled_by_default_and_cli_exit_codes(self) -> None:
        stderr = io.StringIO()
        code = sc.main(["--list"], env={}, stdout=io.StringIO(), stderr=stderr)
        self.assertEqual(code, 2)
        self.assertIn(sc.ENV_FLAG, stderr.getvalue())

        stdout = io.StringIO()
        code_list = sc.main(["--list"], env=ON, stdout=stdout, stderr=io.StringIO())
        self.assertEqual(code_list, 0)
        self.assertEqual(len(stdout.getvalue().strip().splitlines()), 14)

        code_bad_date = sc.main(
            ["--date", "22-12-2026"], env=ON, stdout=io.StringIO(), stderr=io.StringIO()
        )
        self.assertEqual(code_bad_date, 2)

    def test_hostile_files_symlinks_oversized_and_deep_json(self) -> None:
        # Symlink guide
        real = self.tmp / "real.md"
        real.write_text("# T\n## S\n- Check\n", encoding="utf-8")
        sym = self.tmp / "link.md"
        os.symlink(real, sym)
        self.assertEqual(
            sc.main(
                ["--guide", str(sym), "--list"], env=ON, stdout=io.StringIO(), stderr=io.StringIO()
            ),
            2,
        )

        # Oversized guide
        big = self.tmp / "big.md"
        big.write_bytes(b"a" * (sc.MAX_GUIDE_BYTES + 10))
        self.assertEqual(
            sc.main(
                ["--guide", str(big), "--list"], env=ON, stdout=io.StringIO(), stderr=io.StringIO()
            ),
            2,
        )

        # Invalid UTF-8 guide
        bad_utf8 = self.tmp / "bad.md"
        bad_utf8.write_bytes(b"\xff\xfe\xfd")
        self.assertEqual(
            sc.main(
                ["--guide", str(bad_utf8), "--list"],
                env=ON,
                stdout=io.StringIO(),
                stderr=io.StringIO(),
            ),
            2,
        )

        # Symlink output rejected
        target = self.tmp / "target.md"
        target.write_text("do not overwrite", encoding="utf-8")
        out_link = self.tmp / "out_link.md"
        os.symlink(target, out_link)
        code = sc.main(
            [
                "--guide",
                str(real),
                "--output",
                str(out_link),
                "--confirm-save",
                "--date",
                "2026-12-22",
            ],
            env=ON,
            stdin=io.StringIO("y\n\n"),
            stdout=io.StringIO(),
            stderr=io.StringIO(),
        )
        self.assertEqual(code, 2)
        self.assertEqual(target.read_text(encoding="utf-8"), "do not overwrite")

        # Deep JSON nesting rejected
        deep = self.tmp / "deep.json"
        nested: object = "yes"
        for _ in range(sc.MAX_JSON_DEPTH + 3):
            nested = {"a": nested}
        deep.write_text(json.dumps(nested), encoding="utf-8")
        with self.assertRaisesRegex(sc.SelfCheckError, "depth"):
            sc.load_answers_file(deep)

        # Corrupt JSON rejected
        corrupt = self.tmp / "corrupt.json"
        corrupt.write_text("{not json", encoding="utf-8")
        with self.assertRaises(sc.SelfCheckError):
            sc.load_answers_file(corrupt)

    def test_strictly_no_network_imports(self) -> None:
        source = (HERE / "tester_selfcheck.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden_modules = {
            "urllib",
            "http",
            "socket",
            "ssl",
            "ftplib",
            "smtplib",
            "xmlrpc",
            "httpx",
            "requests",
            "aiohttp",
            "subprocess",
        }
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name.split(".", 1)[0])
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".", 1)[0])
        self.assertEqual(imported & forbidden_modules, set())


if __name__ == "__main__":
    unittest.main()
