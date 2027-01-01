#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/contributor_check.py (D394). Offline; every program is invented."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
SCRIPT = TOOLS / "contributor_check.py"

spec = importlib.util.spec_from_file_location("contributor_check", SCRIPT)
assert spec is not None and spec.loader is not None
cc = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = cc
spec.loader.exec_module(cc)


@unittest.skipUnless(os.name == "posix", "the invented programs are POSIX scripts")
class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "calls.log"
        patcher = mock.patch.dict(os.environ, {"PATH": str(self.bin)})
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop(cc.ENABLE_ENV, None)

    def program(self, name: str, body: str | None = None, version: str = "99.1.2") -> Path:
        if body is None:
            body = f"echo '{name} {version}'"
        path = self.bin / name
        record = 'echo "' + name + ' $* auto=$RUSTUP_AUTO_INSTALL" >> "' + str(self.log) + '"'
        path.write_text("\n".join(["#!/bin/sh", record, body, ""]), encoding="utf-8")
        path.chmod(0o755)
        return path

    def all_programs(self, names: tuple[str, ...] | None = None) -> None:
        for name in names if names is not None else tuple(cc.PROGRAMS):
            self.program(name)

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def run_cli(self, *args: str, flag: str | None = "1") -> tuple[int, str, str]:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(cc.ENABLE_ENV, None)
            if flag is not None:
                os.environ[cc.ENABLE_ENV] = flag
            out, err = io.StringIO(), io.StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    code = cc.main(list(args))
                except SystemExit as exc:
                    code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def report(self, *args: str) -> tuple[int, dict[str, dict[str, object]]]:
        code, out, err = self.run_cli("--json", *args)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(data["exit_code"], code)
        return code, {p["name"]: p for p in data["programs"]}


class SwitchTests(Base):
    def test_off_by_default(self) -> None:
        self.all_programs()
        code, out, err = self.run_cli(flag=None)
        self.assertEqual((code, out), (2, ""))
        self.assertIn(cc.ENABLE_ENV, err)
        self.assertEqual(self.calls(), [])

    def test_only_exact_one_enables(self) -> None:
        self.all_programs()
        for value in ("", "0", "true", "yes", "1 "):
            with self.subTest(value=value):
                self.assertEqual(self.run_cli(flag=value)[0], 2)
        self.assertEqual(self.calls(), [])

    def test_enable_option_and_environment(self) -> None:
        self.all_programs()
        self.assertEqual(self.run_cli("--enable", flag=None)[0], 0)
        self.assertEqual(self.run_cli(flag="1")[0], 0)

    def test_help(self) -> None:
        code, out, _ = self.run_cli("--help", flag=None)
        self.assertEqual(code, 0)
        self.assertIn("--profile", out)
        self.assertEqual(self.calls(), [])

    def test_wrong_calls(self) -> None:
        self.all_programs()
        for args in (
            ("--unknown",),
            ("--profile", "unknown"),
            ("--profile",),
            ("--timeout", "0"),
            ("--timeout", "31"),
            ("--timeout", "1.5"),
            ("--timeout", "-1"),
            ("--en",),
            ("extra",),
        ):
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 2)
        self.assertEqual(self.calls(), [])

    def test_input_limits(self) -> None:
        self.all_programs()
        self.assertEqual(self.run_cli(*(["--json"] * (cc.MAX_ARGS + 1)))[0], 2)
        self.assertEqual(self.run_cli("--profile", "x" * (cc.MAX_ARG_CHARS + 1))[0], 2)
        with mock.patch.dict(os.environ, {"PATH": "/" + "x" * cc.MAX_PATH_CHARS}):
            self.assertEqual(self.run_cli()[0], 2)
        self.assertEqual(self.calls(), [])

    def test_error_output_has_no_control_characters(self) -> None:
        escape = chr(27)
        code, _, err = self.run_cli("--bad" + escape + "[31m")
        self.assertEqual(code, 2)
        self.assertNotIn(escape, err)


class DetectionTests(Base):
    def test_all_present(self) -> None:
        self.all_programs()
        code, programs = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(list(programs), list(cc.PROGRAMS))
        for p in programs.values():
            self.assertEqual(p["status"], "ok")
            self.assertEqual(p["version"], "99.1.2")

    def test_only_version_queries_and_no_writes(self) -> None:
        self.all_programs()
        before = {p.name: p.read_bytes() for p in self.bin.iterdir()}
        self.assertEqual(self.run_cli()[0], 0)
        self.assertEqual(self.calls(), [f"{name} --version auto=0" for name in cc.PROGRAMS])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.bin.iterdir()})
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["bin", "calls.log"])

    def test_missing_required(self) -> None:
        self.all_programs()
        (self.bin / "git").unlink()
        code, programs = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(programs["git"]["status"], "missing")
        self.assertIsNone(programs["git"]["version"])

    def test_missing_optional_and_strict(self) -> None:
        self.all_programs(cc.PROFILES["base"])
        code, programs = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(programs["cargo"]["status"], "missing")
        self.assertFalse(programs["cargo"]["required"])
        self.assertEqual(self.run_cli("--strict")[0], 1)
        self.assertEqual(self.run_cli("--profile", "base", "--strict")[0], 0)

    def test_profiles(self) -> None:
        self.all_programs(cc.PROFILES["base"])
        code, programs = self.report("--profile", "base")
        self.assertEqual(code, 0)
        self.assertEqual(list(programs), ["git", "python3", "uv"])
        code, programs = self.report(
            "--profile", "shell", "--profile", "flatpak", "--profile", "shell"
        )
        self.assertEqual(code, 1)
        self.assertEqual(
            list(programs),
            [
                "git",
                "python3",
                "uv",
                "node",
                "glib-compile-schemas",
                "flatpak",
                "flatpak-builder",
            ],
        )
        self.assertTrue(all(p["required"] for p in programs.values()))
        code, programs = self.report("--profile", "all")
        self.assertEqual(code, 1)
        self.assertEqual(list(programs), list(cc.PROGRAMS))

    def test_minimum_versions(self) -> None:
        self.all_programs()
        self.program("python3", version="3.11.0")
        self.program("rustc", version="1.85")
        self.program("cargo", version="1.84.9")
        self.program("node", body="echo v22.0.0")
        code, programs = self.report()
        self.assertEqual(code, 0)
        self.assertEqual(programs["python3"]["status"], "ok")
        self.assertEqual(programs["rustc"]["status"], "ok")
        self.assertEqual(programs["cargo"]["status"], "too-old")
        self.assertEqual(programs["node"]["status"], "ok")
        self.program("python3", version="3.9.18")
        code, programs = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(programs["python3"]["status"], "too-old")
        self.assertEqual(self.run_cli("--profile", "rust")[0], 1)

    def test_failed_program(self) -> None:
        self.all_programs()
        self.program("uv", body="echo 'uv 1.0.0'; exit 3")
        code, programs = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(programs["uv"]["status"], "failed")
        self.assertIsNone(programs["uv"]["version"])

    def test_not_executable_file(self) -> None:
        self.all_programs()
        (self.bin / "git").chmod(0o644)
        self.assertEqual(self.report()[1]["git"]["status"], "missing")

    def test_broken_interpreter(self) -> None:
        self.all_programs()
        (self.bin / "git").write_text(
            "#!/nonexistent/invented-interpreter" + "\n", encoding="utf-8"
        )
        self.assertEqual(self.report()[1]["git"]["status"], "failed")

    def test_unknown_and_invalid_output(self) -> None:
        self.all_programs()
        self.program("git", body="echo 'no version here'")
        self.program("uv", body="printf '%s' nothing")
        code, programs = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(programs["git"]["status"], "unknown-version")
        self.assertEqual(programs["uv"]["status"], "unknown-version")
        self.assertIsNone(cc.parse_version(b"\xff\xfe"))

    def test_version_on_stderr(self) -> None:
        self.all_programs()
        self.program("git", body="echo 'git version 2.40.1' >&2")
        self.assertEqual(self.report()[1]["git"]["version"], "2.40.1")

    def test_timeout(self) -> None:
        self.program("git", body="exec /bin/sleep 30")
        result = cc.check(cc.PROGRAMS["git"], True, 0.2)
        self.assertEqual(result.status, "timeout")

    def test_timeout_after_closing_output(self) -> None:
        self.program("git", body="exec >&-; exec /bin/sleep 30")
        result = cc.check(cc.PROGRAMS["git"], True, 0.2)
        self.assertEqual(result.status, "timeout")

    def test_output_limit(self) -> None:
        self.all_programs()
        self.program("git", body="while :; do echo 'git 1.2.3 invented output'; done")
        code, programs = self.report()
        self.assertEqual(code, 1)
        self.assertEqual(programs["git"]["status"], "output-too-large")

    def test_exact_output_limit(self) -> None:
        self.program("git", body="echo 'git 1.2.3'")
        expected = b"git 1.2.3\n"
        with mock.patch.object(cc, "MAX_OUTPUT_BYTES", len(expected)):
            self.assertEqual(cc.probe(str(self.bin / "git"), 2), ("ok", expected))

    def test_relative_path_entries_are_ignored(self) -> None:
        self.all_programs()
        previous = os.getcwd()
        self.addCleanup(os.chdir, previous)
        os.chdir(self.root)
        for value in ("bin", "./bin", "", ":"):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"PATH": value}):
                self.assertEqual(self.run_cli("--profile", "base")[0], 1)
        os.chdir(self.bin)
        with mock.patch.dict(os.environ, {"PATH": ":"}):
            self.assertEqual(self.run_cli("--profile", "base")[0], 1)
        os.chdir(previous)
        self.assertEqual(self.calls(), [])

    def test_first_path_entry_wins(self) -> None:
        self.all_programs()
        other = self.root / "other"
        other.mkdir()
        second = other / "git"
        second.write_text("#!/bin/sh\necho 'git 1.0.0'\n", encoding="utf-8")
        second.chmod(0o755)
        joined = os.pathsep.join((str(self.bin), str(other)))
        with mock.patch.dict(os.environ, {"PATH": joined}):
            self.assertEqual(self.report()[1]["git"]["version"], "99.1.2")

    def test_output_does_not_show_paths_or_raw_text(self) -> None:
        self.all_programs()
        self.program("git", body=f"echo 'git 2.0.0 invented-private-text'; echo '{self.root}'")
        for args in ((), ("--json",)):
            code, out, err = self.run_cli(*args)
            self.assertEqual(code, 0)
            self.assertNotIn(str(self.root), out + err)
            self.assertNotIn("invented-private-text", out + err)

    def test_text_summary(self) -> None:
        self.all_programs(cc.PROFILES["base"])
        code, out, _ = self.run_cli()
        self.assertEqual(code, 0)
        optional = len(cc.PROGRAMS) - len(cc.PROFILES["base"])
        self.assertIn(f"0 required problem(s), {optional} warning(s)", out)

    def test_command_line_process(self) -> None:
        self.all_programs()
        env = dict(os.environ)
        env[cc.ENABLE_ENV] = "1"
        done = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--json"],
            cwd=self.root,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(len(json.loads(done.stdout)["programs"]), len(cc.PROGRAMS))


class DocumentTests(unittest.TestCase):
    def read(self, name: str) -> str:
        return (ROOT / name).read_text(encoding="utf-8")

    def test_languages_have_the_same_structure_and_commands(self) -> None:
        en, uk = self.read("CONTRIBUTING.md"), self.read("CONTRIBUTING.uk.md")

        def levels(text: str) -> list[int]:
            return [len(m.group(1)) for m in re.finditer(r"^(#{1,6}) ", text, re.MULTILINE)]

        def blocks(text: str) -> list[str]:
            fence = chr(96) * 3
            return [part for index, part in enumerate(text.split(fence)) if index % 2 == 1]

        def links(text: str) -> list[str]:
            found = re.findall(r"\]\(([^)]+)\)", text)
            return [link.replace(".uk.md", ".md") for link in found]

        self.assertEqual(levels(en), levels(uk))
        self.assertEqual(blocks(en), blocks(uk))
        self.assertTrue(blocks(en))
        self.assertEqual(links(en)[1:], links(uk)[1:])
        for prefix in ("- ", "1. ", "2. ", "3. ", "4. ", "5. "):
            count_en = sum(line.startswith(prefix) for line in en.splitlines())
            count_uk = sum(line.startswith(prefix) for line in uk.splitlines())
            self.assertEqual(count_en, count_uk)

    def test_documents_link_to_each_other(self) -> None:
        self.assertIn("(CONTRIBUTING.uk.md)", self.read("CONTRIBUTING.md"))
        self.assertIn("(CONTRIBUTING.md)", self.read("CONTRIBUTING.uk.md"))

    def test_local_links_exist(self) -> None:
        for name in ("CONTRIBUTING.md", "CONTRIBUTING.uk.md"):
            for link in re.findall(r"\]\(([^)]+)\)", self.read(name)):
                if "://" not in link:
                    with self.subTest(name=name, link=link):
                        self.assertTrue((ROOT / link.split("#")[0]).exists())

    def test_documented_profiles_and_flag(self) -> None:
        for name in ("CONTRIBUTING.md", "CONTRIBUTING.uk.md"):
            text = self.read(name)
            self.assertIn(cc.ENABLE_ENV + "=1", text)
            profiles = re.findall(r"contributor_check.py --enable --profile (\w+)", text)
            self.assertTrue(profiles)
            for profile in profiles:
                self.assertIn(profile, cc.PROFILES)

    def test_ai_rules_are_undecided(self) -> None:
        self.assertIn(
            "a decision of the maintainer that **has not been made yet**",
            self.read("CONTRIBUTING.md"),
        )
        self.assertIn(
            "**рішення супровідника, яке ще не прийняте**",
            self.read("CONTRIBUTING.uk.md"),
        )

    def test_minimums_match_the_repository(self) -> None:
        self.assertIn('requires-python = ">=3.11"', self.read("gloxi/pyproject.toml"))
        self.assertEqual(cc.PROGRAMS["python3"].minimum, (3, 11))
        self.assertIn('rust-version = "1.85"', self.read("sandro/rs/Cargo.toml"))
        self.assertEqual(cc.PROGRAMS["rustc"].minimum, (1, 85))
        self.assertEqual(cc.PROGRAMS["cargo"].minimum, (1, 85))


if __name__ == "__main__":
    unittest.main()
