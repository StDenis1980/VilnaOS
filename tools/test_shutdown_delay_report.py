#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/shutdown_delay_report.py (D365, #776).

Offline, stdlib-only (unittest; pytest-compatible), no root, no network, and
journalctl is never run. All names, host names, UIDs and paths are invented
canaries that must never appear in any output.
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

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import shutdown_delay_report as sdr  # noqa: E402

FIXTURES = TOOLS_DIR / "fixtures" / "shutdown_delay"

CANARIES = (
    "canaryhost",
    "canaryuser",
    "canaryproc",
    "canaryapp",
    "canary-private",
    "canary-slow",
    "backup-canary",
    "Secret",
    "4242",
    "5151",
    "/home/",
)


def run_cli(args: list[str], env_flag: bool = False, stdin: bytes | None = None):
    out, err = io.StringIO(), io.StringIO()
    old_env = os.environ.pop(sdr.ENV_FLAG, None)
    old_stdin = sys.stdin
    if env_flag:
        os.environ[sdr.ENV_FLAG] = "1"
    if stdin is not None:
        sys.stdin = io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8")
    try:
        with redirect_stdout(out), redirect_stderr(err):
            code = sdr.main(args)
    finally:
        sys.stdin = old_stdin
        os.environ.pop(sdr.ENV_FLAG, None)
        if old_env is not None:
            os.environ[sdr.ENV_FLAG] = old_env
    return code, out.getvalue(), err.getvalue()


def report_for(name: str, lang: str = "en") -> tuple[int, dict]:
    code, out, _ = run_cli(["--enable", "--json", "--lang", lang, str(FIXTURES / name)])
    return code, json.loads(out)


def line(message: str, ident: str = "systemd", ts: int = 1798661000) -> str:
    return json.dumps(
        {
            "__REALTIME_TIMESTAMP": str(ts * 1_000_000),
            "MESSAGE": message,
            "SYSLOG_IDENTIFIER": ident,
        }
    )


def analyse(lines: list[str], lang: str = "en") -> dict:
    data = ("\n".join(lines) + "\n").encode("utf-8")
    records, stats = sdr.journal.parse_journal(data)
    return sdr.build_report(records, stats, lang)


class TestStaticRules(unittest.TestCase):
    def test_module_file_is_next_to_tests(self) -> None:
        self.assertEqual(Path(sdr.__file__).resolve().parent, TOOLS_DIR)

    def test_reuses_the_shared_journal_reader(self) -> None:
        self.assertEqual(Path(sdr.journal.__file__).resolve().name, "oom_report.py")

    def test_ast_no_live_commands_or_network(self) -> None:
        source = (TOOLS_DIR / "shutdown_delay_report.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        forbidden = {
            "socket",
            "urllib",
            "http",
            "subprocess",
            "ftplib",
            "smtplib",
            "ssl",
            "asyncio",
            "ctypes",
            "multiprocessing",
            "shutil",
        }
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    self.assertNotIn(alias.name.split(".")[0], forbidden)
            elif isinstance(node, ast.ImportFrom) and node.module:
                self.assertNotIn(node.module.split(".")[0], forbidden)
            elif isinstance(node, ast.Call):
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    pair = f"{node.func.value.id}.{node.func.attr}"
                    self.assertNotIn(pair, {"os.system", "os.popen", "os.execv", "os.spawnv"})
                elif isinstance(node.func, ast.Name):
                    self.assertNotIn(node.func.id, {"eval", "exec", "__import__"})

    def test_spdx_header(self) -> None:
        for name in ("shutdown_delay_report.py", "test_shutdown_delay_report.py"):
            head = (TOOLS_DIR / name).read_text(encoding="utf-8").splitlines()[:3]
            self.assertIn("# SPDX-License-Identifier: GPL-3.0-or-later", head)

    def test_localization_completeness_uk_en_es(self) -> None:
        for lang in sdr.SUPPORTED_LANGS:
            self.assertEqual(set(sdr.TEXTS[lang]), set(sdr.TEXTS["en"]), lang)
            self.assertEqual(set(sdr.KNOWN_DISPLAY[lang]), set(sdr.KNOWN_DISPLAY["en"]), lang)
            for table in (sdr.TEXTS[lang], sdr.KNOWN_DISPLAY[lang]):
                for key, value in table.items():
                    self.assertTrue(value.strip(), f"{lang}:{key}")

    def test_fixtures_have_license_files(self) -> None:
        files = [p for p in FIXTURES.iterdir() if not p.name.endswith(".license")]
        self.assertEqual(len(files), 8)
        for p in files:
            lic = p.with_name(p.name + ".license")
            self.assertTrue(lic.is_file(), p.name)
            self.assertIn("GPL-3.0-or-later", lic.read_text(encoding="utf-8"))


class TestCliFlagAndExitCodes(unittest.TestCase):
    def test_disabled_by_default_returns_2(self) -> None:
        code, out, err = run_cli([str(FIXTURES / "shutdown-stop-job.txt")])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("switched off", err)

    def test_enable_flag_and_env_flag(self) -> None:
        self.assertEqual(run_cli(["--enable", str(FIXTURES / "shutdown-stop-job.txt")])[0], 1)
        self.assertEqual(run_cli([str(FIXTURES / "shutdown-stop-job.txt")], env_flag=True)[0], 1)

    def test_no_delay_returns_0(self) -> None:
        code, out, _ = run_cli(["--enable", str(FIXTURES / "normal-shutdown.txt")])
        self.assertEqual(code, 0)
        self.assertIn("No service delayed", out)

    def test_missing_file_returns_2_without_path(self) -> None:
        code, _, err = run_cli(["--enable", "/nonexistent/canaryuser/journal.txt"])
        self.assertEqual(code, 2)
        self.assertNotIn("canaryuser", err)

    def test_bad_option_returns_2(self) -> None:
        self.assertEqual(run_cli(["--enable", "--lang", "de"])[0], 2)
        self.assertEqual(run_cli(["--enable", "--bogus"])[0], 2)

    def test_directory_and_symlink_refused(self) -> None:
        self.assertEqual(run_cli(["--enable", str(FIXTURES)])[0], 2)
        with tempfile.TemporaryDirectory() as tmp:
            link = Path(tmp) / "link.txt"
            link.symlink_to(FIXTURES / "normal-shutdown.txt")
            self.assertEqual(run_cli(["--enable", str(link)])[0], 2)

    def test_oversized_input_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.txt"
            with big.open("wb") as fh:
                fh.truncate(sdr.journal.MAX_FILE_BYTES + 1)
            self.assertEqual(run_cli(["--enable", str(big)])[0], 2)

    def test_binary_input_returns_2(self) -> None:
        code, _, _ = run_cli(["--enable", "-"], stdin=b"\x00\x01binary")
        self.assertEqual(code, 2)

    def test_stdin(self) -> None:
        data = (FIXTURES / "shutdown-waiting.jsonl").read_bytes()
        code, out, _ = run_cli(["--enable"], stdin=data)
        self.assertEqual(code, 1)
        self.assertIn("NetworkManager", out)


class TestDelaysFound(unittest.TestCase):
    def test_stop_timeout_and_sigkill_name_cups(self) -> None:
        code, rep = report_for("shutdown-stop-job.txt")
        self.assertEqual(code, 1)
        self.assertEqual(rep["context"], "shutdown")
        self.assertEqual([d["name"] for d in rep["delays"]], ["the printing service (CUPS)"])
        self.assertTrue(rep["delays"][0]["timed_out"])
        self.assertTrue(rep["delays"][0]["stopped_by_force"])

    def test_stop_job_waiting_names_networkmanager_with_times(self) -> None:
        code, rep = report_for("shutdown-waiting.jsonl")
        self.assertEqual(code, 1)
        self.assertEqual(rep["delay_count"], 1)
        d = rep["delays"][0]
        self.assertEqual(d["name"], "the network service (NetworkManager)")
        self.assertEqual(d["waited_seconds"], 15.0)
        self.assertEqual(d["limit_seconds"], 15.0)

    def test_logout_context_and_session(self) -> None:
        code, rep = report_for("logout-session.txt")
        self.assertEqual(code, 1)
        self.assertEqual(rep["context"], "logout")
        kinds = [d["kind"] for d in rep["delays"]]
        self.assertIn("session", kinds)
        self.assertIn("application", kinds)

    def test_job_form_and_export_format(self) -> None:
        export = (
            "__REALTIME_TIMESTAMP=1798661000000000\n"
            "SYSLOG_IDENTIFIER=systemd\n"
            "MESSAGE=Reached target System Shutdown.\n"
            "\n"
            "__REALTIME_TIMESTAMP=1798661010000000\n"
            "SYSLOG_IDENTIFIER=systemd\n"
            "MESSAGE=Job docker.service/stop running (12s / 15s)\n"
            "\n"
            "__REALTIME_TIMESTAMP=1798661015000000\n"
            "SYSLOG_IDENTIFIER=systemd\n"
            "MESSAGE=Reached target System Power Off.\n"
        )
        records, stats = sdr.journal.parse_journal(export.encode())
        rep = sdr.build_report(records, stats, "en")
        self.assertEqual([d["name"] for d in rep["delays"]], ["Docker"])

    def test_short_iso_format(self) -> None:
        text = (
            "2026-12-30T21:14:02+0100 canaryhost systemd[1]: Reached target System Shutdown.\n"
            "2026-12-30T21:14:12+0100 canaryhost systemd[1]: bluetooth.service: "
            "State 'stop-sigterm' timed out. Killing.\n"
        )
        records, stats = sdr.journal.parse_journal(text.encode())
        rep = sdr.build_report(records, stats, "en")
        self.assertEqual([d["name"] for d in rep["delays"]], ["the Bluetooth service"])
        self.assertEqual(rep["context"], "shutdown")

    def test_known_app_scope_is_named(self) -> None:
        rep = analyse(
            [
                line("Stopped target Main User Target."),
                line("app-flatpak-org.mozilla.firefox-3120.scope: Stopping timed out. Killing."),
            ]
        )
        self.assertEqual([d["name"] for d in rep["delays"]], ["Firefox"])
        self.assertEqual(rep["context"], "logout")

    def test_older_kill_wording(self) -> None:
        rep = analyse(
            [
                line("cups.service: Stopping timed out. Killing."),
                line("cups.service: Killing 812 with signal SIGKILL."),
            ]
        )
        self.assertEqual(rep["delay_count"], 1)
        self.assertTrue(rep["delays"][0]["stopped_by_force"])

    def test_durations(self) -> None:
        self.assertEqual(sdr.parse_duration("15s"), 15.0)
        self.assertEqual(sdr.parse_duration("1min 30s"), 90.0)
        self.assertEqual(sdr.parse_duration("500ms"), 0.5)
        self.assertEqual(sdr.parse_duration("2min"), 120.0)
        self.assertIsNone(sdr.parse_duration("soon"))
        self.assertIsNone(sdr.parse_duration("infinity"))


class TestMustNotTrigger(unittest.TestCase):
    """Examples that must NOT be reported as a delay."""

    def test_normal_shutdown(self) -> None:
        code, rep = report_for("normal-shutdown.txt")
        self.assertEqual(code, 0)
        self.assertFalse(rep["delayed"])

    def test_service_stopped_in_time(self) -> None:
        rep = analyse(
            [
                line("Stopping cups.service - CUPS Scheduler..."),
                line("cups.service: Deactivated successfully."),
                line("Stopped cups.service - CUPS Scheduler."),
            ]
        )
        self.assertFalse(rep["delayed"])

    def test_quoted_log_line_in_a_user_message(self) -> None:
        code, rep = report_for("quoted-in-message.jsonl")
        self.assertEqual(code, 0)
        self.assertFalse(rep["delayed"])

    def test_quoted_line_in_short_format(self) -> None:
        text = (
            "Dec 30 21:14:12 canaryhost chat-app[77]: A stop job is running for "
            "cups.service (15s / 15s)\n"
            "Dec 30 21:14:13 canaryhost logger[78]: cups.service: State 'stop-sigterm' "
            "timed out. Killing.\n"
        )
        records, stats = sdr.journal.parse_journal(text.encode())
        self.assertFalse(sdr.build_report(records, stats, "en")["delayed"])

    def test_start_jobs_and_start_timeouts(self) -> None:
        rep = analyse(
            [
                line("A start job is running for NetworkManager-wait-online.service (20s / 30s)"),
                line("Job cups.service/start running (12s / 1min 30s)"),
                line("canary-slow.service: start operation timed out. Terminating."),
                line("Timed out starting cups.service - CUPS Scheduler."),
            ]
        )
        self.assertFalse(rep["delayed"])

    def test_sigterm_and_lone_sigkill_are_not_delays(self) -> None:
        rep = analyse(
            [
                line("bluetooth.service: Killing process 700 (bluetoothd) with signal SIGTERM."),
                line("cups.service: Killing process 812 (cupsd) with signal SIGKILL."),
            ]
        )
        self.assertFalse(rep["delayed"])

    def test_final_sigkill_of_every_shutdown(self) -> None:
        rep = analyse(
            [
                line("Reached target System Power Off."),
                line("Sending SIGTERM to remaining processes...", ident="systemd-shutdown"),
                line("Sending SIGKILL to remaining processes...", ident="systemd-shutdown"),
            ]
        )
        self.assertFalse(rep["delayed"])
        self.assertFalse(rep["final_sigkill"])

    def test_very_short_stop_job(self) -> None:
        rep = analyse([line("A stop job is running for cups.service (2s / 15s)")])
        self.assertFalse(rep["delayed"])


class TestHeldOut(unittest.TestCase):
    def test_heldout_negatives_no_false_positive(self) -> None:
        code, rep = report_for("heldout-negatives.txt")
        self.assertEqual(code, 0)
        self.assertEqual(rep["delays"], [])

    def test_heldout_positive_found(self) -> None:
        code, rep = report_for("heldout-positives.txt")
        self.assertEqual(code, 1)
        self.assertEqual([d["name"] for d in rep["delays"]], ["Docker"])


class TestPrivacyAndLanguages(unittest.TestCase):
    def test_no_canaries_in_any_output(self) -> None:
        for fixture in sorted(FIXTURES.iterdir()):
            if fixture.name.endswith(".license"):
                continue
            for lang in sdr.SUPPORTED_LANGS:
                for extra in ([], ["--json"]):
                    _, out, err = run_cli(["--enable", "--lang", lang, *extra, str(fixture)])
                    for canary in CANARIES:
                        self.assertNotIn(canary, out, f"{fixture.name} {lang} {canary}")
                        self.assertNotIn(canary, err, f"{fixture.name} {lang} {canary}")

    def test_privacy_fixture_uses_generic_names(self) -> None:
        _, rep = report_for("privacy.jsonl")
        kinds = sorted(d["kind"] for d in rep["delays"])
        self.assertEqual(kinds, ["application", "mount", "service", "session", "usermanager"])

    def test_control_characters_are_escaped(self) -> None:
        rep = analyse([line("cups.service: Stopping timed out. Killing.\u202e\x1b[31m")])
        text = sdr.render_text(rep)
        self.assertNotIn("\u202e", text)
        self.assertNotIn("\x1b", text)

    def test_three_languages(self) -> None:
        expect = {
            "uk": "Що затримало вимкнення: служба друку (CUPS).",
            "en": "What delayed the shutdown: the printing service (CUPS).",
            "es": "Qué retrasó el apagado: el servicio de impresión (CUPS).",
        }
        for lang, sentence in expect.items():
            _, out, _ = run_cli(
                ["--enable", "--lang", lang, str(FIXTURES / "shutdown-stop-job.txt")]
            )
            self.assertIn(sentence, out)


if __name__ == "__main__":
    unittest.main()
