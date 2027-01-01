#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/zypper_download_report.py (D371, #1098).

Offline, no root, and zypper is never run. All recordings are invented.
"""

from __future__ import annotations

import ast
import io
import json
import os
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import zypper_download_report as z  # noqa: E402

FIXTURES = TOOLS_DIR / "fixtures" / "zypper_download"
with (FIXTURES / "cases.toml").open("rb") as _f:
    CASES = {c["name"]: c for c in tomllib.load(_f)["case"]}

OK = (FIXTURES / "all-downloaded.txt").read_bytes()
ZERO = (FIXTURES / "after-zero.xml").read_bytes()


def analyse(text: str | bytes, **kw) -> z.Result:
    data = text.encode("utf-8") if isinstance(text, str) else text
    return z.analyse(data, **kw)


def run_cli(args: list[str], flag: str | None = None, stdin: bytes = b""):
    out, err = io.StringIO(), io.StringIO()
    env = dict(os.environ)
    env.pop(z.ENABLE_ENV, None)
    if flag is not None:
        env[z.ENABLE_ENV] = flag
    fake = io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8")
    with (
        mock.patch.dict(os.environ, env, clear=True),
        mock.patch.object(sys, "stdin", fake),
        redirect_stdout(out),
        redirect_stderr(err),
    ):
        try:
            code = z.main(args)
        except SystemExit as exc:
            code = exc.code
    return code, out.getvalue(), err.getvalue()


class TestFixtures(unittest.TestCase):
    def test_module_is_from_this_tree(self):
        self.assertEqual(Path(z.__file__).resolve().parent, TOOLS_DIR)

    def test_every_recorded_case(self):
        for name, c in CASES.items():
            with self.subTest(case=name):
                after = (FIXTURES / c["after"]).read_bytes() if "after" in c else None
                res = analyse(c["output"], after=after, zypper_exit=c.get("zypper_exit"))
                self.assertEqual(0 if res.ok else 1, c["expected"], z.as_dict(res))
                self.assertLessEqual(set(c["reasons"]), set(res.reasons), z.as_dict(res))

    def test_groups(self):
        groups = [c["group"] for c in CASES.values()]
        self.assertEqual(groups.count("negative"), 10)
        self.assertEqual(groups.count("heldout"), 12)
        self.assertFalse(
            {c["output"] for c in CASES.values() if c["group"] == "negative"}
            & {c["output"] for c in CASES.values() if c["group"] == "heldout"}
        )

    def test_heldout_has_no_false_alarms(self):
        held = [c for c in CASES.values() if c["group"] == "heldout"]
        false = [c["name"] for c in held if not analyse(c["output"]).ok]
        self.assertEqual(false, [])

    def test_failed_package_named_despite_exit_zero(self):
        res = analyse(CASES["failed-package"]["output"], zypper_exit=0)
        self.assertFalse(res.ok)
        self.assertEqual(res.missing, ["demo-fonts"])
        self.assertEqual(res.downloaded, ["demo-editor", "demo-player"])

    def test_statuses(self):
        self.assertEqual(analyse(OK).status, "downloaded")
        self.assertEqual(analyse(CASES["nothing-to-do"]["output"]).status, "nothing_to_do")

    def test_every_fixture_has_a_licence(self):
        for p in FIXTURES.iterdir():
            if p.suffix == ".license":
                continue
            with self.subTest(file=p.name):
                lic = p.with_name(p.name + ".license")
                source = lic if lic.exists() else p
                self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", source.read_text())

    def test_no_commands_or_network(self):
        tree = ast.parse((TOOLS_DIR / "zypper_download_report.py").read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module.split(".")[0])
        forbidden = {"subprocess", "socket", "urllib", "http", "requests", "ftplib"}
        self.assertFalse(imported & forbidden)


class TestFailures(unittest.TestCase):
    def with_line(self, line: str) -> z.Result:
        text = OK.decode()
        return analyse(
            text.replace("Loading repository data...", line + "\nLoading repository data...")
        )

    def test_additional_errors(self):
        samples = {
            "integrity": [
                "Ignoring failed signature verification for file 'demo.rpm'!",
                "Accepting package despite the error.",
                "demo-editor-2.0-1.1.x86_64: Signature verification failed [4-Unknown]",
            ],
            "repository_error": [
                "Repository 'Demo' is out of date.",
                "Some of the repositories have not been refreshed because of an error.",
            ],
            "download_error": [
                "Download (curl) error for 'https://mirror.example.org/a.rpm':",
                "Error downloading (curl) 'https://mirror.example.org/a.rpm':",
            ],
            "skipped": ["Abort, retry, ignore? [a/r/i] (a): i"],
            "zypper_error": [
                "Error: cannot write to the cache",
                "Installation has completed with error.",
            ],
            "unknown_warning": ["Warning: something unexpected happened."],
        }
        for reason, lines in samples.items():
            for line in lines:
                with self.subTest(line=line):
                    res = self.with_line(line)
                    self.assertFalse(res.ok)
                    self.assertIn(reason, res.reasons)

    def test_failure_of_a_package_named_error_is_not_hidden(self):
        text = CASES["negative-01"]["output"]
        lines = []
        for line in text.splitlines(keepends=True):
            if line.startswith("Retrieving: demo-error-pages-"):
                line = "Retrieving: demo-error-pages-2.0-1.1.x86_64.rpm [error]\n"
            lines.append(line)
        res = analyse("".join(lines))
        self.assertIn("download_error", res.reasons)
        self.assertEqual(res.missing, ["demo-error-pages"])

    def test_repository_failure_with_nothing_to_do(self):
        res = analyse(CASES["mirror-error"]["output"])
        self.assertEqual(res.status, "unconfirmed")

    def test_retry_after_error_is_not_silently_accepted(self):
        text = OK.decode()
        first = next(
            line for line in text.splitlines() if line.startswith("Retrieving: demo-editor")
        )
        for replacement in (
            "Retrieving: demo-editor-2.0-1.1.x86_64.rpm [not found]\n" + first,
            first + "\nRetrieving: demo-editor-2.0-1.1.x86_64.rpm [error]",
        ):
            with self.subTest(replacement=replacement):
                res = analyse(text.replace(first, replacement), after=ZERO)
                self.assertFalse(res.ok)
                self.assertIn("download_error", res.reasons)

    def test_nonzero_exit(self):
        for code in (1, 4, 5, 8, 104):
            with self.subTest(code=code):
                self.assertIn("nonzero_exit", analyse(OK, zypper_exit=code).reasons)
        self.assertTrue(analyse(OK, zypper_exit=0).ok)

    def test_cuts_before_the_last_completed_package(self):
        text = OK.decode()
        lines = text.splitlines(keepends=True)
        last = max(i for i, line in enumerate(lines) if line.startswith("Retrieving: "))
        for i in range(last + 1):
            with self.subTest(lines=i):
                self.assertFalse(analyse("".join(lines[:i])).ok)

    def test_cut_inside_every_line(self):
        text = CASES["negative-08"]["output"]
        end = text.index("Checking for file conflicts")
        # Every cut strictly inside a download or planning line loses the final newline.
        for i in range(1, end):
            if text[i - 1] == "\n":
                continue
            if text[i] == "\n":
                continue
            res = analyse(text[:i])
            if res.ok:
                self.fail(f"truncated at {i} was accepted: {text[:i]!r}")

    def test_missing_beginning(self):
        text = OK.decode()
        self.assertFalse(analyse(text[text.index("The following 3 packages") :]).ok)

    def test_plan_count_mismatch(self):
        text = OK.decode().replace("3 packages to upgrade", "4 packages to upgrade")
        self.assertIn("incomplete_output", analyse(text).reasons)

    def test_duplicate_download_does_not_replace_another_architecture(self):
        base = (
            "Loading repository data...\n"
            "The following 2 packages are going to be upgraded:\n"
            "  demo-lib demo-lib\n\n"
            "2 packages to upgrade.\n"
        )
        one = "Retrieving: demo-lib-2.0-1.1.x86_64.rpm [done]\n"
        two = "Retrieving: demo-lib-2.0-1.1.i686.rpm [done]\n"
        self.assertFalse(analyse(base + one + one).ok)
        self.assertTrue(analyse(base + one + two).ok)

    def test_delta_without_applying(self):
        text = "".join(
            line
            for line in CASES["negative-07"]["output"].splitlines(keepends=True)
            if not line.startswith("Applying delta:")
        )
        self.assertEqual(analyse(text).missing, ["demo-editor"])

    def test_preload_alone_does_not_prove_verification(self):
        text = CASES["parallel-downloaded"]["output"]
        cut = text[: text.index("Retrieving package")]
        self.assertFalse(analyse(cut).ok)

    def test_unexpected_package(self):
        res = analyse(OK + b"Retrieving: demo-stranger-1.0-1.1.noarch.rpm [done]\n")
        self.assertIn("incomplete_output", res.reasons)

    def test_terminal_progress_needs_a_final_status(self):
        text = OK.decode()
        first = next(
            line for line in text.splitlines() if line.startswith("Retrieving: demo-editor")
        )
        progress = "Retrieving: demo-editor-2.0-1.1.x86_64.rpm ...[ 20%]"
        self.assertTrue(analyse(text.replace(first, progress + "\r" + first)).ok)
        self.assertFalse(analyse(text.replace(first, progress)).ok)

    def test_two_runs(self):
        self.assertIn("multiple_runs", analyse(OK + OK).reasons)

    def test_empty_and_unrelated(self):
        for data in (b"", b"\n", b"hello world\n"):
            with self.subTest(data=data):
                self.assertFalse(analyse(data).ok)


class TestAfter(unittest.TestCase):
    def test_confirms_complete_and_cached(self):
        res = analyse(OK, after=ZERO)
        self.assertTrue(res.ok)
        self.assertTrue(res.after_checked)
        self.assertTrue(
            analyse(
                CASES["cached-before"]["output"],
                after=(FIXTURES / "after-two.xml").read_bytes(),
            ).ok
        )

    def test_does_not_erase_integrity_or_other_errors(self):
        for name in ("checksum-failure", "signature-failure", "failed-package", "truncated"):
            with self.subTest(name=name):
                self.assertFalse(analyse(CASES[name]["output"], after=ZERO).ok)

    def test_bad_later_checks(self):
        samples = [
            ZERO.replace(b"</stream>", b""),
            ZERO.replace(b'download-size="0"', b'download-size="-1"'),
            ZERO.replace(b'download-size="0"', b""),
            ZERO.replace(b'packages-to-change="4"', b'packages-to-change="5"'),
            ZERO.replace(b"</stream>", b'<message type="error">bad</message></stream>'),
            ZERO.replace(
                b"</stream>", b'<message type="warning">Error desconocido</message></stream>'
            ),
            b"<stream></stream>",
            b"<stream><message type='info'>Nothing to do.</message></stream>",
        ]
        for data in samples:
            with self.subTest(data=data):
                self.assertFalse(analyse(OK, after=data).ok)

    def test_nothing_to_do_later_check(self):
        data = b"<stream><message type='info'>Nothing to do.</message></stream>"
        self.assertTrue(analyse(CASES["nothing-to-do"]["output"], after=data).ok)

    def test_forbidden_xml(self):
        for data in (
            b'<!DOCTYPE stream [<!ENTITY a "aaaa">]><stream>&a;</stream>',
            b"<other/>",
        ):
            with self.subTest(data=data), self.assertRaises(z.InputError):
                analyse(OK, after=data)


class TestCli(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def file(self, data: bytes, name: str = "in.txt") -> str:
        p = self.dir / name
        p.write_bytes(data)
        return str(p)

    def test_disabled_by_default(self):
        p = self.file(OK)
        self.assertEqual(run_cli([p])[0], 2)
        self.assertEqual(run_cli([p], flag="0")[0], 2)
        self.assertEqual(run_cli([p], flag="true")[0], 2)
        self.assertEqual(run_cli([p], flag="1")[0], 0)
        self.assertEqual(run_cli(["--enable", p])[0], 0)

    def test_exit_codes_json_and_stdin(self):
        code, out, _ = run_cli(["--enable", "--json", "-"], stdin=OK)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["complete"])
        bad = CASES["partial-download"]["output"].encode()
        code, out, _ = run_cli(["--enable", "--json", "--zypper-exit", "0", self.file(bad)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["missing"], ["demo-fonts"])
        code, _, _ = run_cli(
            ["--enable", self.file(OK), "--after", str(FIXTURES / "after-remaining.xml")]
        )
        self.assertEqual(code, 1)

    def test_invalid_inputs(self):
        link = self.dir / "link"
        link.symlink_to(FIXTURES / "all-downloaded.txt")
        samples = [
            [],
            ["--enable"],
            ["--enable", "--unknown"],
            ["--enable", str(self.dir / "missing")],
            ["--enable", str(self.dir)],
            ["--enable", str(link)],
            ["--enable", self.file(b"\xff\xfe", "bad")],
            ["--enable", self.file(b"a\x00b", "nul")],
            ["--enable", self.file(b"x" * (z.MAX_LINE_CHARS + 1), "long")],
            ["--enable", self.file(OK), "--zypper-exit", "zero"],
            ["--enable", self.file(OK), "--after", "-"],
        ]
        for args in samples:
            with self.subTest(args=args):
                code, out, _ = run_cli(args)
                self.assertEqual(code, 2)
                self.assertEqual(out, "")

    def test_size_and_line_limits(self):
        p = self.dir / "big"
        with p.open("wb") as f:
            f.truncate(z.reader.MAX_FILE_BYTES + 1)
        self.assertEqual(run_cli(["--enable", str(p)])[0], 2)
        with mock.patch.object(z, "MAX_LINES", 3):
            self.assertEqual(run_cli(["--enable", self.file(OK)])[0], 2)

    def test_output_does_not_copy_urls_or_paths(self):
        text = CASES["failed-package"]["output"]
        code, out, err = run_cli(["--enable", self.file(text.encode(), "private-canary.txt")])
        self.assertEqual(code, 1)
        self.assertNotIn("mirror.example.org", out + err)
        self.assertNotIn("private-canary", out + err)
        code, out, err = run_cli(["--enable", str(self.dir / "private-canary-missing")])
        self.assertEqual(code, 2)
        self.assertNotIn("private-canary", out + err)


if __name__ == "__main__":
    unittest.main()
