#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/xfail_report.py (xfail, skip and Rust #[ignore] marks in a repository).

Every fixture is built in a temporary directory: small invented test files and,
for the age, a temporary git repository with commits dated in the past. No
network, no root. The last test reads the real VilnaOS checkout around this
file, read-only, and only checks that the report is consistent.

Run: python3 tools/test_xfail_report.py
"""

from __future__ import annotations

import contextlib
import io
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
sys.path.insert(0, str(ROOT / "tools"))

import xfail_report as xr  # noqa: E402  (after sys.path.insert above)

GIT = shutil.which("git")

SAMPLE = """
import unittest

import pytest
from pytest import mark

REASON = "known gap, see #812"
PART = "first half " + "and second half"
XFAIL = pytest.mark.xfail(strict=True)
needs_tool = pytest.mark.skipif(False, reason="needs the tool")


@pytest.mark.xfail(strict=True, reason=REASON)
def test_constant_reason():
    pass


@pytest.mark.xfail
def test_bare_xfail():
    pass


@pytest.mark.xfail(reason="   ")
def test_blank_reason():
    pass


@pytest.mark.xfail(strict=False, raises=ValueError, reason=PART)
def test_joined_reason():
    pass


@pytest.mark.skip(reason="D260: waits for the fix")
def test_skip_with_task():
    pass


@pytest.mark.skipif(True, reason="GH-77 not done")
def test_skipif():
    pass


@needs_tool
def test_alias():
    pass


@XFAIL
def test_uses_xfail_alias():
    pass


@pytest.mark.parametrize(
    "n",
    [
        pytest.param(1, marks=pytest.mark.xfail(strict=True, reason="issue 45: off by one")),
        pytest.param(2, marks=[needs_tool]),
        3,
    ],
)
def test_params(n):
    pass


# TODO(owner): tracked in #900
def test_runtime_skips():
    if True:
        pytest.skip("not on this machine")
    pytest.importorskip("nothing_here")


pytestmark = pytest.mark.skipif(False, reason="whole module")


class TestOld(unittest.TestCase):
    @unittest.skip("later")
    def test_a(self):
        pass

    @unittest.skipIf(True, "condition")
    def test_b(self):
        pass

    @unittest.skipUnless(False)
    def test_c(self):
        pass

    @unittest.expectedFailure
    def test_d(self):
        pass

    def test_e(self):
        self.skipTest("runtime")
"""

RUST = """
#[test]
fn plain() {}

#[test]
#[ignore]
fn ignored_without_reason() {}

#[test]
#[ignore = "needs a display, see #321"]
fn ignored_with_reason() {}

// #[ignore]
fn not_ignored() {}

/* #[ignore = "in a block comment"] */
fn also_not() {}
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self._env = os.environ.pop(xr.ENV_FLAG, None)

    def tearDown(self) -> None:
        if self._env is not None:
            os.environ[xr.ENV_FLAG] = self._env
        else:
            os.environ.pop(xr.ENV_FLAG, None)
        self._tmp.cleanup()

    def write(self, name: str, text: str | bytes) -> Path:
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def run_tool(self, *args: str, enable: bool = True):
        out, err = io.StringIO(), io.StringIO()
        argv = (["--enable"] if enable else []) + [str(a) for a in args]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = xr.main(argv)
            except SystemExit as exc:
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def report(self, *args: str):
        code, out, err = self.run_tool(*args, "--format", "json", "--no-git")
        return code, (json.loads(out) if out.strip() else None), err

    def entries(self, data, **match):
        return [e for e in data["entries"] if all(e[key] == value for key, value in match.items())]


class FlagsAndCli(Base):
    def test_off_by_default(self) -> None:
        self.write("test_a.py", SAMPLE)
        code, out, err = self.run_tool(self.tmp, enable=False)
        self.assertEqual(code, 2)
        self.assertIn("off", err)
        self.assertEqual(out, "")

    def test_env_flag_turns_it_on(self) -> None:
        self.write("test_a.py", "def test_ok():\n    pass\n")
        os.environ[xr.ENV_FLAG] = "1"
        code, _, _ = self.run_tool(self.tmp, enable=False)
        self.assertEqual(code, 0)
        os.environ[xr.ENV_FLAG] = "yes"
        code, _, _ = self.run_tool(self.tmp, enable=False)
        self.assertEqual(code, 2)

    def test_bad_arguments_exit_2(self) -> None:
        for args in (
            ("--format", "yaml"),
            ("--now", "yesterday"),
            ("--max-age-days", "-1"),
            ("--kind", "maybe"),
            (str(self.tmp / "missing"),),
        ):
            with self.subTest(args=args):
                code, _, _ = self.run_tool(*args)
                self.assertEqual(code, 2)

    def test_root_that_is_not_source_exit_2(self) -> None:
        path = self.write("notes.txt", "x")
        code, _, err = self.run_tool(path)
        self.assertEqual(code, 2)
        self.assertIn("not a .py or .rs", err)

    def test_help_works_without_the_flag(self) -> None:
        code, out, _ = self.run_tool("--help", enable=False)
        self.assertEqual(code, 0)
        self.assertIn("--max-age-days", out)


class Extraction(Base):
    def setUp(self) -> None:
        super().setUp()
        self.write("test_sample.py", SAMPLE)
        self.code, self.data, _ = self.report(self.tmp, "--include-importorskip")

    def one(self, target: str):
        found = self.entries(self.data, target=target)
        self.assertEqual(len(found), 1, (target, [e["target"] for e in self.data["entries"]]))
        return found[0]

    def test_xfail_without_reason_gives_exit_1(self) -> None:
        self.assertEqual(self.code, 1)
        problems = "\n".join(self.data["problems"])
        self.assertIn("test_sample.py:18: xfail without a reason", problems)
        self.assertIn("test_sample.py:23: xfail without a reason", problems)
        self.assertIn("test_sample.py:9: xfail without a reason", problems)

    def test_constant_reason_is_resolved(self) -> None:
        entry = self.one("test_constant_reason")
        self.assertEqual(entry["reason"], "known gap, see #812")
        self.assertEqual(entry["kind"], "xfail")
        self.assertEqual(entry["form"], "decorator")
        self.assertEqual(entry["strict"], "true")
        self.assertEqual(entry["refs"], ["#812"])
        self.assertFalse(entry["reason_missing"])

    def test_bare_and_blank_reasons_are_missing(self) -> None:
        self.assertTrue(self.one("test_bare_xfail")["reason_missing"])
        blank = self.one("test_blank_reason")
        self.assertTrue(blank["reason_missing"])
        self.assertEqual(blank["strict"], "default")

    def test_literal_concatenation_and_strict_false(self) -> None:
        entry = self.one("test_joined_reason")
        self.assertEqual(entry["reason"], "first half and second half")
        self.assertEqual(entry["strict"], "false")
        self.assertEqual(entry["raises"], "ValueError")

    def test_skip_forms(self) -> None:
        skip = self.one("test_skip_with_task")
        self.assertEqual((skip["kind"], skip["refs"]), ("skip", ["D260"]))
        self.assertEqual(self.one("test_skipif")["refs"], ["#77"])
        alias = self.one("test_alias")
        self.assertEqual(
            (alias["form"], alias["alias"], alias["reason"]),
            ("alias-use", "needs_tool", "needs the tool"),
        )
        skips = self.entries(self.data, target="test_runtime_skips")
        runtime = [e for e in skips if e["kind"] == "skip"][0]
        self.assertEqual({e["kind"] for e in skips}, {"skip", "importorskip"})
        self.assertEqual(runtime["refs"], ["#900", "TODO(owner)"])

    def test_alias_definition_and_its_use(self) -> None:
        definition = self.one("mark XFAIL")
        self.assertEqual(definition["form"], "alias")
        self.assertTrue(definition["reason_missing"])
        self.assertFalse(definition["unused_alias"])
        use = self.one("test_uses_xfail_alias")
        self.assertEqual((use["form"], use["strict"]), ("alias-use", "true"))
        self.assertTrue(use["reason_missing"])

    def test_pytest_param_marks(self) -> None:
        params = self.entries(self.data, target="test_params")
        self.assertEqual(sorted(e["kind"] for e in params), ["skipif", "xfail"])
        self.assertEqual([e["alias"] for e in params if e["kind"] == "skipif"], ["needs_tool"])
        xfail = [e for e in params if e["kind"] == "xfail"][0]
        self.assertEqual(xfail["refs"], ["#45"])

    def test_module_pytestmark(self) -> None:
        entry = self.one("module")
        self.assertEqual((entry["kind"], entry["form"]), ("skipif", "pytestmark"))

    def test_unittest_marks(self) -> None:
        self.assertEqual(self.one("TestOld.test_a")["reason"], "later")
        self.assertEqual(self.one("TestOld.test_b")["kind"], "skipif")
        missing = self.one("TestOld.test_c")
        self.assertEqual(missing["kind"], "skipif")
        self.assertTrue(missing["reason_missing"])
        expected = self.one("TestOld.test_d")
        self.assertEqual(expected["kind"], "xfail")
        self.assertTrue(expected["reason_missing"])
        runtime = self.one("TestOld.test_e")
        self.assertEqual((runtime["kind"], runtime["reason"]), ("skip", "runtime"))

    def test_importorskip_only_when_asked(self) -> None:
        self.assertTrue(self.entries(self.data, kind="importorskip"))
        _, data, _ = self.report(self.tmp)
        self.assertFalse(self.entries(data, kind="importorskip"))

    def test_docstrings_are_not_marks(self) -> None:
        self.write(
            "test_doc.py",
            '"""Known defects are marked with @pytest.mark.xfail(strict=True)."""\n'
            "TEXT = 'pytest.skip(\"x\")'\n",
        )
        _, data, _ = self.report(self.tmp / "test_doc.py")
        self.assertEqual(data["entries"], [])


class Reasons(Base):
    def test_xfail_with_reason_exits_0(self) -> None:
        self.write(
            "test_ok.py",
            "import pytest\n\n"
            '@pytest.mark.xfail(strict=True, reason="bug #5")\n'
            "def test_a():\n    pass\n",
        )
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(data["summary"]["xfail_without_reason"], 0)

    def test_skip_without_reason_is_ok_unless_asked(self) -> None:
        self.write(
            "test_s.py",
            "import pytest\n\n"
            "@pytest.mark.skip\ndef test_a():\n    pass\n\n"
            "def test_b():\n    pytest.skip()\n",
        )
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(data["summary"]["skips_without_reason"], 2)
        code, _, _ = self.run_tool(self.tmp, "--no-git", "--fail-on-skip-without-reason")
        self.assertEqual(code, 1)

    def test_runtime_reason_is_not_missing(self) -> None:
        self.write("test_d.py", "import pytest\n\ndef test_a(why):\n    pytest.xfail(why)\n")
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertTrue(data["entries"][0]["reason_dynamic"])

    def test_fstring_with_constant(self) -> None:
        self.write(
            "test_f.py",
            'import pytest\n\nNAME = "engine"\n\n'
            '@pytest.mark.xfail(reason=f"no {NAME} yet")\n'
            "def test_a():\n    pass\n",
        )
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(data["entries"][0]["reason"], "no engine yet")

    def test_mark_from_pytest_import_mark(self) -> None:
        self.write(
            "test_m.py",
            "from pytest import mark\n\n" + "@"
            'mark.xfail(reason="known")\ndef test_a():\n    pass\n',
        )
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(data["entries"][0]["kind"], "xfail")

    def test_alias_imported_from_conftest(self) -> None:
        self.write(
            "tests/conftest.py",
            'import pytest\nneeds_db = pytest.mark.skipif(False, reason="needs a database")\n',
        )
        self.write(
            "tests/test_db.py",
            "from conftest import needs_db\n\n"
            "@needs_db\ndef test_a():\n    pass\n\n"
            "pytestmark = needs_db\n",
        )
        _, data, _ = self.report(self.tmp)
        uses = self.entries(data, form="alias-use")
        self.assertEqual(len(uses), 2)
        self.assertTrue(all(e["reason"] == "needs a database" for e in uses))
        definition = self.entries(data, form="alias")[0]
        self.assertFalse(definition["unused_alias"])

    def test_kind_filter(self) -> None:
        self.write("test_sample.py", SAMPLE)
        _, data, _ = self.report(self.tmp, "--kind", "xfail")
        self.assertTrue(data["entries"])
        self.assertTrue(all(e["kind"] == "xfail" for e in data["entries"]))


class Rust(Base):
    def test_ignore_attribute(self) -> None:
        self.write("src/lib.rs", RUST)
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        entries = data["entries"]
        self.assertEqual(len(entries), 2)
        bare, named = entries
        self.assertEqual(
            (bare["kind"], bare["target"], bare["language"]),
            ("ignore", "ignored_without_reason", "rust"),
        )
        self.assertTrue(bare["reason_missing"])
        self.assertEqual(named["reason"], "needs a display, see #321")
        self.assertEqual(named["refs"], ["#321"])
        self.assertEqual(named["target"], "ignored_with_reason")

    def test_ignore_without_reason_fails_only_when_asked(self) -> None:
        self.write("lib.rs", RUST)
        code, _, _ = self.run_tool(self.tmp, "--no-git", "--fail-on-skip-without-reason")
        self.assertEqual(code, 1)


class Output(Base):
    def setUp(self) -> None:
        super().setUp()
        self.write(
            "test_o.py",
            "import pytest\n\n" + '@pytest.mark.xfail(reason="a | b")\ndef test_a():\n    pass\n',
        )

    def test_markdown_table(self) -> None:
        code, out, _ = self.run_tool(self.tmp, "--no-git", "--format", "markdown")
        self.assertEqual(code, 0)
        self.assertIn("| file | line | test |", out)
        self.assertIn("a \\| b", out)

    def test_text(self) -> None:
        code, out, _ = self.run_tool(self.tmp, "--no-git")
        self.assertEqual(code, 0)
        self.assertIn("test_o.py:3: xfail [decorator] test_a", out)
        self.assertIn("entries: 1", out)

    def test_json_fields(self) -> None:
        _, data, _ = self.report(self.tmp)
        entry = data["entries"][0]
        for key in ("path", "line", "target", "kind", "form", "reason", "refs", "age_days"):
            self.assertIn(key, entry)
        self.assertEqual(entry["age_note"], "git age not requested")


@unittest.skipUnless(GIT, "git is not installed")
class GitAge(Base):
    def git(self, *args: str, date: str | None = None) -> None:
        env = dict(os.environ)
        env.update(
            {
                "GIT_AUTHOR_NAME": "Test Person",
                "GIT_AUTHOR_EMAIL": "test@example.invalid",
                "GIT_COMMITTER_NAME": "Test Person",
                "GIT_COMMITTER_EMAIL": "test@example.invalid",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_NOSYSTEM": "1",
            }
        )
        if date:
            env["GIT_AUTHOR_DATE"] = date
            env["GIT_COMMITTER_DATE"] = date
        subprocess.run(
            [GIT, "-C", str(self.repo), *args],
            check=True,
            env=env,
            capture_output=True,
            timeout=60,
        )

    def setUp(self) -> None:
        super().setUp()
        self.repo = self.tmp / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        (self.repo / "test_old.py").write_text(
            "import pytest\n\n\n"
            '@pytest.mark.xfail(reason="old gap #3")\n'
            "def test_old():\n    pass\n",
            encoding="utf-8",
        )
        self.git("add", "--", "test_old.py")
        self.git("commit", "-q", "-m", "old", date="2026-11-20T12:00:00+00:00")
        (self.repo / "-dash.py").write_text(
            "import pytest\n\n" + '@pytest.mark.skip(reason="dash")\ndef test_dash():\n    pass\n',
            encoding="utf-8",
        )
        self.git("add", "--", "-dash.py")
        self.git("commit", "-q", "-m", "dash", date="2026-12-20T12:00:00+00:00")

    def test_age_in_days_is_exact(self) -> None:
        code, out, _ = self.run_tool(self.repo, "--format", "json", "--now", "2026-12-24")
        data = json.loads(out)
        self.assertEqual(code, 0)
        old = self.entries(data, path="test_old.py")[0]
        self.assertEqual(old["age_days"], 34)
        self.assertEqual(old["commit_date"], "2026-11-20")
        self.assertEqual(len(old["commit"]), 10)
        dash = self.entries(data, path="-dash.py")[0]
        self.assertEqual(dash["age_days"], 4)
        self.assertIsNone(dash["age_note"])

    def test_now_with_time(self) -> None:
        _, out, _ = self.run_tool(
            self.repo, "--format", "json", "--now", "2026-11-22T11:00:00+00:00"
        )
        old = self.entries(json.loads(out), path="test_old.py")[0]
        self.assertEqual(old["age_days"], 1)

    def test_max_age_days(self) -> None:
        code, out, _ = self.run_tool(
            self.repo, "--format", "json", "--now", "2026-12-24", "--max-age-days", "30"
        )
        self.assertEqual(code, 1)
        self.assertIn("older than 30 days", "\n".join(json.loads(out)["problems"]))
        code, _, _ = self.run_tool(self.repo, "--now", "2026-12-24", "--max-age-days", "40")
        self.assertEqual(code, 0)

    def test_untracked_file(self) -> None:
        (self.repo / "test_new.py").write_text(
            'import pytest\n\npytestmark = pytest.mark.skip(reason="new")\n',
            encoding="utf-8",
        )
        _, out, _ = self.run_tool(self.repo, "--format", "json", "--now", "2026-12-24")
        new = self.entries(json.loads(out), path="test_new.py")[0]
        self.assertIsNone(new["age_days"])
        self.assertEqual(new["age_note"], "not tracked by git")

    def test_uncommitted_change(self) -> None:
        path = self.repo / "test_old.py"
        path.write_text(
            path.read_text(encoding="utf-8") + "\n\n" + "@"
            'pytest.mark.skip(reason="later")\ndef test_later():\n    pass\n',
            encoding="utf-8",
        )
        _, out, _ = self.run_tool(self.repo, "--format", "json", "--now", "2026-12-24")
        later = self.entries(json.loads(out), target="test_later")[0]
        self.assertIsNone(later["age_days"])
        self.assertEqual(later["age_note"], "not committed yet")

    def test_folder_outside_git(self) -> None:
        plain = self.tmp / "plain"
        plain.mkdir()
        (plain / "test_p.py").write_text(
            'import pytest\n\npytestmark = pytest.mark.skip(reason="p")\n',
            encoding="utf-8",
        )
        env_ceiling = os.environ.get("GIT_CEILING_DIRECTORIES")
        os.environ["GIT_CEILING_DIRECTORIES"] = str(self.tmp)
        try:
            code, out, _ = self.run_tool(plain, "--format", "json")
        finally:
            if env_ceiling is None:
                os.environ.pop("GIT_CEILING_DIRECTORIES", None)
            else:
                os.environ["GIT_CEILING_DIRECTORIES"] = env_ceiling
        self.assertEqual(code, 0)
        entry = json.loads(out)["entries"][0]
        self.assertIsNone(entry["age_days"])
        self.assertEqual(entry["age_note"], "not inside a git checkout")

    def test_dash_file_as_root(self) -> None:
        code, out, _ = self.run_tool(self.repo / "-dash.py", "--format", "json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["entries"][0]["age_days"] is None, False)


class HostileInputs(Base):
    def test_syntax_error_is_a_warning(self) -> None:
        self.write("test_bad.py", "def test_a(:\n")
        self.write("test_ok.py", 'import pytest\n\npytestmark = pytest.mark.skip(reason="x")\n')
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(len(data["entries"]), 1)
        self.assertTrue(any("test_bad.py" in w for w in data["warnings"]))

    def test_non_utf8_is_a_warning(self) -> None:
        self.write("test_bin.py", b"import pytest\n# \xff\xfe\n")
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertTrue(any("test_bin.py" in w for w in data["warnings"]))

    def test_latin1_coding_cookie(self) -> None:
        self.write(
            "test_l1.py",
            b"# -*- coding: latin-1 -*-\nimport pytest\n\n"
            b'@pytest.mark.xfail(reason="caf\xe9 gap")\ndef test_a():\n    pass\n',
        )
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(data["entries"][0]["reason"], "caf\xe9 gap")

    def test_oversized_file_is_skipped(self) -> None:
        self.write("test_big.py", b"#" * (xr.MAX_FILE_BYTES + 1))
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertTrue(any("larger than" in w for w in data["warnings"]))

    def test_symlink_and_fifo_are_not_read(self) -> None:
        target = self.write("real/test_r.py", "import pytest\n")
        link = self.tmp / "test_link.py"
        link.symlink_to(target)
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertTrue(any("symbolic link" in w for w in data["warnings"]))
        code, _, err = self.run_tool(link)
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)
        if hasattr(os, "mkfifo"):
            fifo = self.tmp / "test_fifo.py"
            os.mkfifo(fifo)
            code, _, err = self.run_tool(fifo)
            self.assertEqual(code, 2)
            code, data, _ = self.report(self.tmp)
            self.assertEqual(code, 0)
            self.assertTrue(any("not a regular file" in w for w in data["warnings"]))

    def test_symlinked_folder_is_not_followed(self) -> None:
        self.write("outside/test_o.py", "import pytest\n\npytestmark = pytest.mark.xfail\n")
        inside = self.tmp / "inside"
        inside.mkdir()
        (inside / "linked").symlink_to(self.tmp / "outside", target_is_directory=True)
        code, data, _ = self.report(inside)
        self.assertEqual(code, 0)
        self.assertEqual(data["entries"], [])
        self.assertTrue(any("symbolic link to a folder" in w for w in data["warnings"]))

    def test_deeply_nested_expression(self) -> None:
        self.write("test_deep.py", "x = " + "-" * 3000 + "1\n")
        self.write("test_deep_lists.py", "x = " + "[" * 300 + "1" + "]" * 300 + "\n")
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        deep = [w for w in data["warnings"] if "test_deep" in w]
        self.assertEqual(len(deep), 2, data["warnings"])
        self.assertTrue(
            all("nested too deeply" in w or "cannot be parsed" in w for w in deep), deep
        )

    def test_deep_folders_stop_at_the_limit(self) -> None:
        deep = "/".join(f"d{i}" for i in range(xr.MAX_DIR_DEPTH + 3))
        self.write(deep + "/test_deep.py", "import pytest\n\npytestmark = pytest.mark.xfail\n")
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 0)
        self.assertEqual(data["entries"], [])
        self.assertTrue(any("deeper than" in w for w in data["warnings"]))

    def test_dash_named_file_in_folder(self) -> None:
        self.write("-x.py", "import pytest\n\npytestmark = pytest.mark.xfail\n")
        code, data, _ = self.report(self.tmp)
        self.assertEqual(code, 1)
        self.assertEqual(data["entries"][0]["path"], "-x.py")


class RealRepository(unittest.TestCase):
    def test_smoke_on_the_real_checkout(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = xr.main(["--enable", str(ROOT), "--format", "json", "--no-git"])
        self.assertIn(code, (0, 1))
        data = json.loads(out.getvalue())
        self.assertEqual(data["warnings"], [])
        self.assertGreater(data["summary"]["entries"], 0)
        self.assertEqual(code, 1 if data["problems"] else 0)
        for entry in data["entries"]:
            self.assertIn(entry["kind"], ("xfail", "skip", "skipif", "ignore"))
            self.assertFalse(Path(entry["path"]).is_absolute())


class Source(unittest.TestCase):
    def test_spdx_headers(self) -> None:
        for name in ("xfail_report.py", "test_xfail_report.py"):
            head = (ROOT / "tools" / name).read_text(encoding="utf-8").splitlines()[:3]
            self.assertIn("SPDX-License-Identifier: GPL-3.0-or-later", "\n".join(head))


if __name__ == "__main__":
    unittest.main()
