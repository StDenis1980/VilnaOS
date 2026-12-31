#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/print_report.py (D355). Offline; all data is invented."""

from __future__ import annotations

import ast
import datetime as dt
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

import print_report as pr  # noqa: E402

FIXTURES = TOOLS_DIR / "fixtures" / "print_report"
NOW = "2026-12-30T10:00:00+00:00"

CANARIES = (
    "canaryqueue",
    "canaryserial991",
    "canaryprinter",
    "canaryuser",
    "canaryhost",
    "canarydescription",
    "canarylocation",
    "canarydocument",
    "192.0.2.45",
    "/home/user",
    "private-title",
)

NET = "device for Office: ipp://192.0.2.45/ipp/print"
USB = "device for Office: usb://Example/LaserJet?serial=ABC987"
IDLE = "printer Office is idle.  enabled since Wed 30 Dec 2026 09:00:00 UTC"
HUB = "Bus 001 Device 001: ID 1d6b:0002 Linux Foundation 2.0 root hub"


class PrintReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_cli(self, args: list[str], enabled: bool = True) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        env = {pr.ENABLE_ENV: "1"} if enabled else {}
        with (
            mock.patch.dict(os.environ, env, clear=True),
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            code = pr.main(args)
        return code, out.getvalue(), err.getvalue()

    def fixture(self, name: str) -> str:
        return str(FIXTURES / name)

    def analyse(
        self,
        lpstat: list[str] | None = None,
        lsusb: list[str] | None = None,
        journal: list[str] | None = None,
    ) -> list[str]:
        state = pr.analyse(lpstat, lsusb, journal, dt.datetime.fromisoformat(NOW))
        return [item["code"] for item in pr.build_report(state, "en")["findings"]]

    def write(self, data: bytes, name: str = "input.txt") -> str:
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def test_module_is_from_this_tree(self) -> None:
        self.assertEqual(Path(pr.__file__).resolve(), TOOLS_DIR / "print_report.py")

    def test_fixture_scenarios(self) -> None:
        cases = [
            (["--lpstat", self.fixture("lpstat-healthy.txt")], ["no_problem"]),
            (["--lpstat", self.fixture("lpstat-cups-down.txt")], ["cups_down"]),
            (["--lpstat", self.fixture("lpstat-no-printer.txt")], ["no_printer"]),
            (["--lpstat", self.fixture("lpstat-paused.txt")], ["paused", "rejecting"]),
            (["--lpstat", self.fixture("lpstat-stuck.txt")], ["stuck_jobs"]),
            (["--lpstat", self.fixture("lpstat-supplies.txt")], ["paper", "toner"]),
            (
                [
                    "--lpstat",
                    self.fixture("lpstat-usb.txt"),
                    "--lsusb",
                    self.fixture("lsusb-none.txt"),
                ],
                ["usb_missing"],
            ),
            (
                [
                    "--lpstat",
                    self.fixture("lpstat-usb.txt"),
                    "--lsusb",
                    self.fixture("lsusb-printer.txt"),
                ],
                ["no_problem"],
            ),
            (
                [
                    "--lpstat",
                    self.fixture("lpstat-healthy.txt"),
                    "--journal",
                    self.fixture("journal-network.jsonl"),
                ],
                ["network_unreachable"],
            ),
            (
                [
                    "--lpstat",
                    self.fixture("lpstat-usb.txt"),
                    "--journal",
                    self.fixture("journal-usb.txt"),
                ],
                ["usb_missing"],
            ),
        ]
        for args, expected in cases:
            with self.subTest(expected=expected, args=args):
                code, out, err = self.run_cli([*args, "--json", "--now", NOW])
                self.assertEqual(err, "")
                self.assertEqual(code, 0 if expected == ["no_problem"] else 1)
                self.assertEqual([f["code"] for f in json.loads(out)["findings"]], expected)

    def test_cups_errors_and_journal_state(self) -> None:
        for error in (
            "lpstat: Bad file descriptor",
            "lpstat: Unable to connect to server: Bad file descriptor",
            "lpstat: Connection refused",
        ):
            with self.subTest(error=error):
                self.assertEqual(self.analyse([error]), ["cups_down"])
        stopped = [
            "Dec 30 09:00:00 canaryhost systemd[1]: cups.service: Failed with result 'exit-code'."
        ]
        started = [
            "2026-12-30T09:01:00+0000 canaryhost systemd[1]: Started CUPS Scheduler.",
        ]
        self.assertEqual(self.analyse(journal=stopped), ["cups_down"])
        self.assertEqual(self.analyse(journal=stopped + started), ["unknown"])
        self.assertEqual(
            self.analyse(["scheduler is running", IDLE], journal=stopped), ["no_problem"]
        )

    def test_missing_default_is_not_missing_printer(self) -> None:
        self.assertEqual(self.analyse(["no system default destination"]), ["unknown"])
        self.assertEqual(self.analyse(["no system default destination", IDLE]), ["no_problem"])

    def test_each_queue_problem_separately(self) -> None:
        self.assertEqual(
            self.analyse(["printer Office disabled since Wed 30 Dec 2026 09:00:00 UTC -"]),
            ["paused"],
        )
        self.assertEqual(
            self.analyse(["Office not accepting requests since Wed 30 Dec 2026 09:00:00 UTC -"]),
            ["rejecting"],
        )

    def test_job_age_and_formats(self) -> None:
        now = dt.datetime.fromisoformat(NOW)
        dates = [
            "Wed 30 Dec 2026 09:50:00 UTC",
            "Wed 30 Dec 2026 09:50:00 AM UTC",
            "Wed Dec 30 09:50:00 2026",
            "2026-12-30T11:50:00+02:00",
            "Wed 30 Dec 2026 11:50:00 +0200",
        ]
        for value in dates:
            with self.subTest(value=value):
                self.assertEqual(pr.job_age(value, now), dt.timedelta(minutes=10))

        def run(date: str) -> list[str]:
            return self.analyse([IDLE, f"Office-2-13  canaryuser  1024   {date}"])

        self.assertEqual(run("Wed 30 Dec 2026 09:50:01 UTC"), ["no_problem"])
        self.assertEqual(run("Wed 30 Dec 2026 09:50:00 UTC"), ["stuck_jobs"])
        self.assertEqual(run("Wed 30 Dec 2026 10:05:00 UTC"), ["no_problem"])
        self.assertEqual(run("unknown time"), ["unknown"])
        self.assertEqual(
            self.analyse(
                [
                    IDLE,
                    "Office-13  canaryuser  1024  Wed 30 Dec 2026 09:59:00 UTC",
                    "\tAlerts: job-hold-until-specified",
                ]
            ),
            ["stuck_jobs"],
        )

    def test_journal_symptoms(self) -> None:
        cases = {
            "media-jam-error": "paper",
            "Out of paper": "paper",
            "marker-supply-empty-error": "toner",
            "toner is low": "toner",
            "cover-open-error": "cover",
            "Job stopped due to filter errors": "processing",
            "The printer is not responding.": "network_unreachable",
            "No route to host": "network_unreachable",
            "Unable to resolve host name": "network_unreachable",
        }
        for message, expected in cases.items():
            with self.subTest(message=message):
                self.assertEqual(self.analyse([NET, IDLE], journal=[message]), [expected])

    def test_unrelated_journal_sources_are_ignored(self) -> None:
        journal = [
            "Dec 30 09:00:00 paper-jam-host sshd[12]: Connection refused",
            json.dumps(
                {
                    "MESSAGE": "No route to host",
                    "SYSLOG_IDENTIFIER": "NetworkManager",
                    "_HOSTNAME": "paper jam",
                }
            ),
            "Dec 30 09:00:00 canaryhost kernel: usb 1-2: USB disconnect, device number 3",
        ]
        self.assertEqual(self.analyse([NET, IDLE], journal=journal), ["no_problem"])

    def test_usb_detection_formats(self) -> None:
        tree = [
            "/:  Bus 001.Port 001: Dev 001, Class=root_hub, Driver=xhci_hcd/12p, 480M",
            "    |__ Port 003: Dev 004, If 0, Class=Printer, Driver=usblp, 480M",
        ]
        self.assertEqual(self.analyse([USB, IDLE], tree), ["no_problem"])
        self.assertEqual(self.analyse([USB, IDLE], tree[:1]), ["usb_missing"])
        other = [
            "Bus 001 Device 003: ID 1234:0002 Example Printer",
            "  iSerial                 3 OTHER123",
        ]
        self.assertEqual(self.analyse([USB, IDLE], other), ["usb_missing"])
        same = [other[0], "  iSerial                 3 ABC987"]
        self.assertEqual(self.analyse([USB, IDLE], same), ["no_problem"])
        generic = ["Bus 001 Device 003: ID 1234:0002 Example LaserJet"]
        self.assertEqual(self.analyse([USB, IDLE], generic), ["no_problem"])

    def test_usb_is_not_required_for_network_printer_or_missing_input(self) -> None:
        self.assertEqual(self.analyse([NET, IDLE], [HUB]), ["no_problem"])
        self.assertEqual(self.analyse([USB, IDLE]), ["no_problem"])
        self.assertEqual(self.analyse(lsusb=[HUB]), ["unknown"])

    def test_unknown_and_empty_inputs(self) -> None:
        for lines in ([], ["completely unexpected text"]):
            with self.subTest(lines=lines):
                self.assertEqual(self.analyse(lines), ["unknown"])

    def test_names_and_descriptions_do_not_create_diagnoses(self) -> None:
        lines = [
            "device for paper-jam: usb://Example/paper-jam?serial=toner-empty",
            "printer paper-jam is idle.  enabled since Wed 30 Dec 2026 09:00:00 UTC",
            "\tDescription: media-empty-error",
            "\tLocation: connection refused",
        ]
        self.assertEqual(self.analyse(lines), ["no_problem"])

    def test_translations(self) -> None:
        self.assertEqual(set(pr.LABELS), set(pr.SUPPORTED_LANGS))
        for code, translations in pr.TEMPLATES.items():
            with self.subTest(code=code):
                self.assertEqual(len(translations), 3)
                self.assertEqual(len(set(translations)), 3)
                for explanation, action in translations:
                    self.assertTrue(explanation.strip())
                    self.assertTrue(action.strip())
                    self.assertNotIn("{", explanation + action)
        for lang in pr.SUPPORTED_LANGS:
            code, out, err = self.run_cli(
                ["--lpstat", self.fixture("lpstat-paused.txt"), "--lang", lang, "--now", NOW]
            )
            self.assertEqual((code, err), (1, ""))
            self.assertIn(pr.TEMPLATES["paused"][pr.SUPPORTED_LANGS.index(lang)][0], out)

    def test_privacy_of_every_fixture(self) -> None:
        names = sorted(p.name for p in FIXTURES.iterdir() if not p.name.endswith(".license"))
        self.assertEqual(len(names), 11)
        for name in names:
            if name.startswith("lpstat"):
                kind = "--lpstat"
            elif name.startswith("lsusb"):
                kind = "--lsusb"
            else:
                kind = "--journal"
            for lang in pr.SUPPORTED_LANGS:
                for extra in ([], ["--json"]):
                    with self.subTest(name=name, lang=lang, extra=extra):
                        _, out, err = self.run_cli(
                            [kind, self.fixture(name), "--lang", lang, *extra, "--now", NOW]
                        )
                        for canary in CANARIES:
                            self.assertNotIn(canary, (out + err).casefold())

    def test_output_contains_only_fixed_templates(self) -> None:
        private = "canaryuser canaryhost private-title /home/user/CanaryDocument.pdf 192.0.2.45"
        lp = self.write(
            (
                "device for canaryqueue: usb://Example/Printer?serial=CANARYSERIAL991\n"
                "printer canaryqueue disabled since Wed 30 Dec 2026 09:00:00 UTC -\n"
                f"\tPaused {private}\n"
                "canaryqueue-1 canaryuser 1024 Wed 30 Dec 2026 08:00:00 UTC\n"
            ).encode()
        )
        usb = self.write((HUB + "\n").encode(), "usb.txt")
        messages = [
            f"{message} {private} CANARYSERIAL991"
            for message in (
                "media-jam-error",
                "toner-empty-error",
                "cover-open-error",
                "filter failed",
                "unknown failure",
                "\x1b[31mterminal escape",
            )
        ]
        journal = self.write(
            "\n".join(messages).encode(),
            "journal.txt",
        )
        for lang in pr.SUPPORTED_LANGS:
            index = pr.SUPPORTED_LANGS.index(lang)
            args = [
                "--lpstat",
                lp,
                "--lsusb",
                usb,
                "--journal",
                journal,
                "--lang",
                lang,
                "--now",
                NOW,
            ]
            with self.subTest(lang=lang):
                _, out, err = self.run_cli([*args, "--json"])
                report = json.loads(out)
                self.assertGreaterEqual(len(report["findings"]), 5)
                for item in report["findings"]:
                    self.assertEqual(
                        (item["explanation"], item["action"]),
                        pr.TEMPLATES[item["code"]][index],
                    )
                _, text, text_err = self.run_cli(args)
                allowed = set(pr.LABELS[lang]) | {""}
                for explanation, action in (t[index] for t in pr.TEMPLATES.values()):
                    allowed.add(explanation)
                    allowed.add(f"{pr.LABELS[lang][1]}: {action}")
                self.assertTrue(set(text.splitlines()) <= allowed)
                combined = (out + err + text + text_err).casefold()
                self.assertNotIn("\x1b", combined)
                for canary in CANARIES:
                    self.assertNotIn(canary, combined)

    def test_feature_is_off_by_default(self) -> None:
        path = self.fixture("lpstat-healthy.txt")
        code, out, err = self.run_cli(["--lpstat", path], enabled=False)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("switched off", err)
        code, out, _ = self.run_cli(["--enable", "--lpstat", path, "--now", NOW], enabled=False)
        self.assertEqual(code, 0)
        self.assertTrue(out)

    def test_invalid_inputs_give_fixed_errors(self) -> None:
        bad = [
            [],
            ["--lpstat", str(self.root / "canaryuser-missing")],
            ["--lpstat", str(self.root)],
            ["--lpstat", self.write(b"\xff")],
        ]
        for args in bad:
            with self.subTest(args=args):
                code, out, err = self.run_cli(args)
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("canaryuser", err)

    def test_binary_encoding_and_json_errors(self) -> None:
        for kind, data in (
            ("--lpstat", b"\xff"),
            ("--lpstat", b"abc\x00def"),
            ("--journal", b'{"MESSAGE": "canaryuser"'),
            ("--journal", b'{"MESSAGE": {"canaryuser": 1}}'),
        ):
            with self.subTest(data=data):
                code, out, err = self.run_cli([kind, self.write(data)])
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("canaryuser", err)

    def test_limits(self) -> None:
        path = self.write(b"abcd\nef\n")
        for limit, value in (
            ("MAX_FILE_BYTES", 3),
            ("MAX_LINES", 1),
            ("MAX_LINE_CHARS", 2),
        ):
            with self.subTest(limit=limit), mock.patch.object(pr, limit, value):
                code, out, _ = self.run_cli(["--lpstat", path])
                self.assertEqual((code, out), (2, ""))

    def test_symlink_and_fifo_are_refused(self) -> None:
        target = self.write(b"scheduler is running\n")
        link = self.root / "link"
        link.symlink_to(target)
        fifo = self.root / "fifo"
        os.mkfifo(fifo)
        for path in (link, fifo):
            with self.subTest(path=path.name):
                code, out, _ = self.run_cli(["--lpstat", str(path)])
                self.assertEqual((code, out), (2, ""))

    def test_invalid_arguments_are_not_echoed(self) -> None:
        for extra in (
            ["--canaryuser"],
            ["--lang", "canaryuser"],
            ["--now", "canaryuser"],
            ["--now", "2026-12-30T10:00:00"],
        ):
            with self.subTest(extra=extra):
                code, out, err = self.run_cli(
                    ["--lpstat", self.fixture("lpstat-healthy.txt"), *extra]
                )
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("canaryuser", err)

    def test_does_not_execute_commands_or_use_network(self) -> None:
        tree = ast.parse((TOOLS_DIR / "print_report.py").read_text(encoding="utf-8"))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden = {"subprocess", "socket", "http", "urllib3", "ftplib", "ctypes", "pty"}
        self.assertFalse(imported & forbidden)
        self.assertTrue(imported <= set(sys.stdlib_module_names) | {"__future__"})
        froms = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
        self.assertNotIn("urllib.request", froms)
        calls = {
            node.func.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        }
        self.assertFalse(calls & {"system", "popen", "execv", "execve", "spawnv", "fork"})

    def test_journal_note(self) -> None:
        args = [
            "--lpstat",
            self.fixture("lpstat-healthy.txt"),
            "--journal",
            self.fixture("journal-network.jsonl"),
            "--json",
            "--now",
            NOW,
        ]
        _, out, _ = self.run_cli(args)
        self.assertEqual(json.loads(out)["notes"], [pr.LABELS["en"][2]])


if __name__ == "__main__":
    unittest.main()
