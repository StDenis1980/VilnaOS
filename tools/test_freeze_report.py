#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/freeze_report.py (D372, #485).

Offline, stdlib-only (unittest; pytest-compatible), no root, no network, and
journalctl is never run. All names, host names, UIDs, paths and network names
are invented canaries that must never appear in any output.
"""

from __future__ import annotations

import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import freeze_report as fr  # noqa: E402
import oom_report  # noqa: E402

FIXTURES = TOOLS_DIR / "fixtures" / "freeze_report"
SCRIPT = TOOLS_DIR / "freeze_report.py"

CANARIES = (
    "olenalaptop",
    "secretapp",
    "olena-sync",
    "HomeNetOlena",
    "olena",
    "hosta",
    "hostb",
    "olenatool",
    "/home/",
    "chromium",
    "firefox",
    "4242",
)


def run(args: list[str], env: dict[str, str] | None = None, stdin: bytes | None = None):
    out, err = io.StringIO(), io.StringIO()
    base = {k: v for k, v in os.environ.items() if k != fr.ENV_FLAG}
    if env:
        base.update(env)
    stdin_obj = io.TextIOWrapper(io.BytesIO(stdin or b""))
    with (
        mock.patch.dict(os.environ, base, clear=True),
        mock.patch.object(sys, "stdin", stdin_obj),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        code = fr.main(args)
    return code, out.getvalue(), err.getvalue()


def verdict(args: list[str]) -> tuple[int, str]:
    code, out, err = run(["--enable", "--json", *args])
    assert err == "", err
    return code, json.loads(out)["verdict"]


def fx(*parts: str) -> str:
    return str(FIXTURES.joinpath(*parts))


class StaticTests(unittest.TestCase):
    def test_module_lives_next_to_tests(self) -> None:
        self.assertEqual(Path(fr.__file__).resolve().parent, TOOLS_DIR)
        self.assertEqual(Path(oom_report.__file__).resolve().parent, TOOLS_DIR)

    def test_reuses_oom_report_reader(self) -> None:
        self.assertIs(fr.journal, oom_report)
        src = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("import oom_report as journal", src)
        self.assertIn("journal.build_report(", src)
        self.assertNotIn("def parse_journal", src)
        self.assertNotIn("def read_input_bytes", src)

    def test_no_commands_or_network(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        banned = {"subprocess", "socket", "urllib", "http", "requests", "ctypes"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], banned)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], banned)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                self.assertNotIn(node.func.attr, {"system", "popen", "execv", "spawnv"})

    def test_spdx_headers(self) -> None:
        for path in (SCRIPT, Path(__file__).resolve()):
            head = path.read_text(encoding="utf-8").splitlines()[:3]
            self.assertIn("# SPDX-License-Identifier: GPL-3.0-or-later", head)

    def test_fixture_licences(self) -> None:
        files = [p for p in FIXTURES.rglob("*") if p.is_file() and not p.name.endswith(".license")]
        self.assertGreaterEqual(len(files), 10)
        for path in files:
            lic = path.with_name(path.name + ".license")
            self.assertTrue(lic.is_file(), path.name)
            self.assertIn("GPL-3.0-or-later", lic.read_text(encoding="utf-8"))

    def test_texts_complete_in_three_languages(self) -> None:
        keys = set(fr.TEXTS["en"])
        for lang in fr.SUPPORTED_LANGS:
            self.assertEqual(set(fr.TEXTS[lang]), keys, lang)
            for verdict_key in (
                fr.CLEAN,
                fr.PANIC,
                fr.LOCKUP,
                fr.OOM,
                fr.POWER,
                fr.TRUNCATED,
                fr.NO_DATA,
            ):
                self.assertIn(verdict_key, fr.TEXTS[lang])
        for verdict_key in fr.ADVICE:
            self.assertIn(fr.ADVICE[verdict_key], keys)


class CliTests(unittest.TestCase):
    def test_off_by_default(self) -> None:
        code, out, err = run(["--journal", fx("clean-shutdown.txt")])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("switched off", err)

    def test_enabled_by_environment(self) -> None:
        code, out, _ = run(["--journal", fx("clean-shutdown.txt")], env={fr.ENV_FLAG: "1"})
        self.assertEqual(code, 0)
        self.assertTrue(out)

    def test_environment_other_value_does_not_enable(self) -> None:
        code, _, _ = run(["--journal", fx("clean-shutdown.txt")], env={fr.ENV_FLAG: "yes"})
        self.assertEqual(code, 2)

    def test_clean_shutdown_exit_0(self) -> None:
        self.assertEqual(verdict(["--journal", fx("clean-shutdown.txt")]), (0, fr.CLEAN))

    def test_abnormal_exit_1(self) -> None:
        self.assertEqual(verdict(["--journal", fx("watchdog-lockup.txt")])[0], 1)

    def test_no_input_is_usage_error(self) -> None:
        code, _, err = run(["--enable"])
        self.assertEqual(code, 2)
        self.assertIn("--journal", err)

    def test_bad_option_exit_2_without_echo(self) -> None:
        code, _, err = run(["--enable", "--journal", fx("clean-shutdown.txt"), "--frobnicate"])
        self.assertEqual(code, 2)
        self.assertNotIn("frobnicate", err)

    def test_missing_file_exit_2_without_path(self) -> None:
        code, _, err = run(["--enable", "--journal", fx("no-such-private-name.txt")])
        self.assertEqual(code, 2)
        self.assertNotIn("no-such-private-name", err)

    def test_directory_as_journal_exit_2(self) -> None:
        code, _, _ = run(["--enable", "--journal", fx("pstore-panic")])
        self.assertEqual(code, 2)

    def test_symlink_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "link.txt"
            link.symlink_to(FIXTURES / "clean-shutdown.txt")
            code, _, err = run(["--enable", "--journal", str(link)])
            self.assertEqual(code, 2)
            self.assertIn("symlink", err)
            plink = Path(tmp) / "pstore-link"
            plink.symlink_to(FIXTURES / "pstore-panic")
            code, _, _ = run(["--enable", "--pstore", str(plink)])
            self.assertEqual(code, 2)

    def test_binary_input_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bin.txt"
            path.write_bytes(b"abc\x00def")
            code, _, _ = run(["--enable", "--journal", str(path)])
            self.assertEqual(code, 2)

    def test_oversized_input_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.txt"
            with path.open("wb") as fh:
                fh.truncate(oom_report.MAX_FILE_BYTES + 1)
            code, _, _ = run(["--enable", "--journal", str(path)])
            self.assertEqual(code, 2)

    def test_stdin_journal(self) -> None:
        data = (FIXTURES / "clean-shutdown.txt").read_bytes()
        code, out, _ = run(["--enable", "--journal", "-", "--json"], stdin=data)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["verdict"], fr.CLEAN)

    def test_bad_lang_exit_2(self) -> None:
        code, _, _ = run(["--enable", "--journal", fx("clean-shutdown.txt"), "--lang", "de"])
        self.assertEqual(code, 2)


class VerdictTests(unittest.TestCase):
    def test_oom_then_hang(self) -> None:
        code, out, _ = run(
            [
                "--enable",
                "--json",
                "--journal",
                fx("oom-then-hang.txt"),
                "--pstore",
                fx("pstore-empty.txt"),
            ]
        )
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data["verdict"], fr.OOM)
        self.assertIn("detail_oom_then", data["detail_keys"])
        self.assertIn("detail_pstore_empty", data["detail_keys"])

    def test_kernel_panic_in_pstore_ramoops(self) -> None:
        code, v = verdict(["--journal", fx("power-loss.txt"), "--pstore", fx("pstore-panic")])
        self.assertEqual((code, v), (1, fr.PANIC))

    def test_kernel_panic_pstore_only(self) -> None:
        self.assertEqual(
            verdict(["--pstore", fx("pstore-panic", "dmesg-ramoops-0")]), (1, fr.PANIC)
        )

    def test_watchdog_hard_lockup(self) -> None:
        self.assertEqual(verdict(["--journal", fx("watchdog-lockup.txt")]), (1, fr.LOCKUP))

    def test_power_loss_is_unknown(self) -> None:
        code, out, _ = run(
            [
                "--enable",
                "--lang",
                "uk",
                "--journal",
                fx("power-loss.txt"),
                "--pstore",
                fx("pstore-empty.txt"),
            ]
        )
        self.assertEqual(code, 1)
        self.assertIn("Невідомо", out)
        self.assertIn("живлення", out)

    def test_empty_pstore_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code, out, _ = run(
                ["--enable", "--json", "--journal", fx("power-loss.txt"), "--pstore", tmp]
            )
        data = json.loads(out)
        self.assertEqual(data["evidence"]["pstore_logs"], 0)
        self.assertEqual((code, data["verdict"]), (1, fr.POWER))
        self.assertIn("detail_pstore_empty", data["detail_keys"])

    def test_empty_pstore_file(self) -> None:
        code, out, _ = run(["--enable", "--json", "--pstore", fx("pstore-empty.txt")])
        data = json.loads(out)
        self.assertEqual((code, data["verdict"]), (1, fr.NO_DATA))

    def test_truncated_journal(self) -> None:
        self.assertEqual(verdict(["--journal", fx("truncated-journal.txt")]), (1, fr.TRUNCATED))

    def test_truncated_json_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "cut.jsonl"
            path.write_text(
                '{"MESSAGE": "Linux version 6.12.0", "_TRANSPORT": "kernel"}\n'
                '{"MESSAGE": "Started something", "SYSLOG_IDENT',
                encoding="utf-8",
            )
            self.assertEqual(verdict(["--journal", str(path)]), (1, fr.TRUNCATED))

    def test_clean_shutdown_wins_over_old_pstore_panic(self) -> None:
        code, out, _ = run(
            [
                "--enable",
                "--json",
                "--journal",
                fx("clean-shutdown.txt"),
                "--pstore",
                fx("pstore-panic"),
            ]
        )
        data = json.loads(out)
        self.assertEqual((code, data["verdict"]), (0, fr.CLEAN))
        self.assertIn("detail_old_pstore", data["detail_keys"])

    def test_panic_oom_is_out_of_memory(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "dmesg-ramoops-0"
            path.write_text(
                "<0>[ 12.0] Kernel panic - not syncing: "
                "Out of memory and no killable processes...\n"
            )
            self.assertEqual(verdict(["--pstore", str(path)]), (1, fr.OOM))

    def test_export_format(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.export"
            path.write_text(
                "__REALTIME_TIMESTAMP=1798534801000000\n_TRANSPORT=kernel\n"
                "SYSLOG_IDENTIFIER=kernel\nMESSAGE=Linux version 6.12.0\n\n"
                "__REALTIME_TIMESTAMP=1798534901000000\n_TRANSPORT=kernel\n"
                "SYSLOG_IDENTIFIER=kernel\n"
                "MESSAGE=watchdog: BUG: soft lockup - CPU#0 stuck for 22s! [x:1]\n\n",
                encoding="utf-8",
            )
            self.assertEqual(verdict(["--journal", str(path)]), (1, fr.LOCKUP))

    def test_several_boots_uses_last(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "two.txt"
            path.write_text(
                "Dec 28 09:00:01 h kernel: Linux version 6.12.0\n"
                "Dec 28 10:00:00 h kernel: Kernel panic - not syncing: Fatal exception\n"
                "Dec 29 09:00:01 h kernel: Linux version 6.12.0\n"
                "Dec 29 09:00:02 h systemd[1]: systemd 257 running in system mode\n"
                "Dec 29 18:00:00 h systemd[1]: Reached target System Power Off.\n",
                encoding="utf-8",
            )
            code, out, _ = run(["--enable", "--json", "--journal", str(path)])
            data = json.loads(out)
            self.assertEqual((code, data["verdict"]), (0, fr.CLEAN))
            self.assertIn("detail_boots", data["detail_keys"])

    def test_efi_pstore_layout(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "bootid" / "0001"
            d.mkdir(parents=True)
            (d / "dmesg.txt").write_text("<0>[ 5.0] Kernel panic - not syncing: Fatal exception\n")
            self.assertEqual(verdict(["--pstore", tmp]), (1, fr.PANIC))


class MustNotTriggerTests(unittest.TestCase):
    def test_quoted_log_line_in_user_message(self) -> None:
        self.assertEqual(verdict(["--journal", fx("quoted-in-message.jsonl")]), (0, fr.CLEAN))

    def test_application_prints_panic(self) -> None:
        self.assertEqual(verdict(["--journal", fx("app-prints-panic.txt")]), (0, fr.CLEAN))

    def test_application_panic_without_shutdown_is_not_panic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.txt"
            path.write_text(
                "Dec 30 08:00:01 h kernel: Linux version 6.12.0\n"
                "Dec 30 09:00:00 h mygame[12]: Kernel panic - not syncing: joke\n"
                "Dec 30 09:00:01 h chat[13]: watchdog: BUG: soft lockup - CPU#0 stuck for 22s!\n",
                encoding="utf-8",
            )
            code, v = verdict(["--journal", str(path)])
            self.assertEqual(code, 1)
            self.assertNotIn(v, (fr.PANIC, fr.LOCKUP))

    def test_quoted_shutdown_in_app_is_not_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.txt"
            path.write_text(
                "Dec 30 08:00:01 h kernel: Linux version 6.12.0\n"
                "Dec 30 09:00:00 h notes[12]: Reached target System Power Off.\n",
                encoding="utf-8",
            )
            self.assertEqual(verdict(["--journal", str(path)])[1], fr.POWER)

    def test_service_watchdog_timeout_is_not_a_freeze(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.txt"
            path.write_text(
                "Dec 30 08:00:01 h kernel: Linux version 6.12.0\n"
                "Dec 30 09:00:00 h systemd[1]: NetworkManager.service: "
                "Watchdog timeout (limit 3min)!\n"
                "Dec 30 09:30:00 h systemd[1]: Reached target System Reboot.\n",
                encoding="utf-8",
            )
            self.assertEqual(verdict(["--journal", str(path)]), (0, fr.CLEAN))

    def test_oom_then_clean_shutdown_is_clean(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.txt"
            src = (FIXTURES / "oom-then-hang.txt").read_text(encoding="utf-8")
            path.write_text(
                src + "Dec 28 12:00:00 hosta systemd[1]: Reached target System Power Off.\n"
            )
            self.assertEqual(verdict(["--journal", str(path)]), (0, fr.CLEAN))


class HeldOutTests(unittest.TestCase):
    def test_heldout_negatives_no_false_alarm(self) -> None:
        self.assertEqual(verdict(["--journal", fx("heldout-negatives.txt")]), (0, fr.CLEAN))

    def test_heldout_positive_lockup(self) -> None:
        self.assertEqual(
            verdict(["--journal", fx("heldout-positives", "journal.txt")]), (1, fr.LOCKUP)
        )

    def test_heldout_positive_pstore_panic(self) -> None:
        code, out, _ = run(["--enable", "--json", "--pstore", fx("heldout-positives", "pstore")])
        data = json.loads(out)
        self.assertEqual((code, data["verdict"]), (1, fr.PANIC))
        self.assertIn("detail_panic_hung", data["detail_keys"])


class PrivacyAndLanguageTests(unittest.TestCase):
    def all_fixtures(self) -> list[list[str]]:
        return [
            ["--journal", fx("clean-shutdown.txt")],
            ["--journal", fx("oom-then-hang.txt"), "--pstore", fx("pstore-empty.txt")],
            ["--journal", fx("power-loss.txt"), "--pstore", fx("pstore-panic")],
            ["--journal", fx("watchdog-lockup.txt")],
            ["--journal", fx("power-loss.txt"), "--pstore", fx("pstore-empty.txt")],
            ["--journal", fx("truncated-journal.txt")],
            ["--journal", fx("quoted-in-message.jsonl")],
            ["--journal", fx("app-prints-panic.txt")],
            ["--journal", fx("privacy.jsonl")],
            ["--journal", fx("heldout-negatives.txt")],
            ["--journal", fx("heldout-positives", "journal.txt")],
            ["--pstore", fx("heldout-positives", "pstore")],
        ]

    def test_no_canaries_in_any_output(self) -> None:
        for args in self.all_fixtures():
            for lang in fr.SUPPORTED_LANGS:
                for extra in ([], ["--json"]):
                    code, out, err = run(["--enable", "--lang", lang, *extra, *args])
                    self.assertIn(code, (0, 1))
                    low = (out + err).lower()
                    for canary in CANARIES:
                        self.assertNotIn(canary.lower(), low, (canary, args, lang))

    def test_languages(self) -> None:
        expect = {
            "uk": "звичайним вимкненням",
            "en": "normal shutdown",
            "es": "apagado o reinicio normal",
        }
        for lang, phrase in expect.items():
            _, out, _ = run(["--enable", "--lang", lang, "--journal", fx("clean-shutdown.txt")])
            self.assertIn(phrase, out)

    def test_control_characters_escaped(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "j.txt"
            path.write_text(
                "Dec 30 08:00:01 h kernel: Linux version 6.12.0\n"
                "Dec 30 09:00:00 h kernel: Kernel panic - not syncing: \x1b[31m\u202eevil\n",
                encoding="utf-8",
            )
            _, out, _ = run(["--enable", "--journal", str(path)])
            self.assertNotIn("\x1b", out)
            self.assertNotIn("evil", out)


if __name__ == "__main__":
    unittest.main()
