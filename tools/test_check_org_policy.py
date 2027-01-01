#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/check_org_policy.py (issue #638, D376). Invented organisations only."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.dont_write_bytecode = True
TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
SCRIPT = TOOLS / "check_org_policy.py"
EXAMPLE = TOOLS / "org_policy_example.toml"

spec = importlib.util.spec_from_file_location("check_org_policy", SCRIPT)
assert spec is not None and spec.loader is not None
cop = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = cop
spec.loader.exec_module(cop)

TOOLS_MAP = cop.load_tools(ROOT)


def run(*args: str, env_flag: str | None = "1") -> tuple[int, str, str]:
    env = dict(os.environ)
    env.pop(cop.ENABLE_ENV, None)
    if env_flag is not None:
        env[cop.ENABLE_ENV] = env_flag
    done = subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=60,
        cwd=ROOT,
    )
    return done.returncode, done.stdout, done.stderr


def policy(body: str, head: str = "version = 1\n") -> str:
    return head + "\n[agent_tools]\n" + body


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def write(self, text: str | bytes, name: str = "policy.toml") -> Path:
        path = self.dir / name
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def check(self, text: str | bytes, *extra: str) -> tuple[int, str, str]:
        return run(str(self.write(text)), *extra)

    def problems(self, text: str) -> list:
        return cop.check_text("p.toml", text, TOOLS_MAP)

    def rules(self, text: str) -> list[str]:
        return [p.rule for p in self.problems(text)]


class SwitchAndCall(Base):
    def test_module_file_is_this_tree(self) -> None:
        self.assertEqual(Path(cop.__file__).resolve(), SCRIPT.resolve())

    def test_manifests_are_read(self) -> None:
        self.assertGreater(len(TOOLS_MAP), 100)
        self.assertEqual(TOOLS_MAP.get("org.vilna.mcp.mail.send"), "R4")
        self.assertEqual(TOOLS_MAP.get("org.vilna.mcp.files.read"), "R1")

    def test_off_by_default(self) -> None:
        code, _, err = run(str(EXAMPLE), env_flag=None)
        self.assertEqual(code, 2)
        self.assertIn(cop.ENABLE_ENV, err)

    def test_other_flag_values_do_not_switch_on(self) -> None:
        for value in ("0", "true", "yes", ""):
            code, _, _ = run(str(EXAMPLE), env_flag=value)
            self.assertEqual(code, 2, value)

    def test_enable_option(self) -> None:
        code, out, _ = run("--enable", str(EXAMPLE), env_flag=None)
        self.assertEqual(code, 0, out)

    def test_example_is_clean(self) -> None:
        code, out, err = run(str(EXAMPLE))
        self.assertEqual(code, 0, err)
        self.assertIn("0 error(s), 0 warning(s)", out)

    def test_default_file_is_the_example(self) -> None:
        code, out, err = run()
        self.assertEqual(code, 0, err)
        self.assertIn("checked 1 file(s)", out)

    def test_unknown_option_is_2(self) -> None:
        code, _, err = run("--no-such-option")
        self.assertEqual(code, 2)
        self.assertIn("error", err)

    def test_help_is_0(self) -> None:
        code, out, _ = run("--help", env_flag=None)
        self.assertEqual(code, 0)
        self.assertIn("usage", out)

    def test_missing_file_is_2(self) -> None:
        code, _, err = run(str(self.dir / "missing.toml"))
        self.assertEqual(code, 2)
        self.assertIn("cannot check", err)

    def test_folder_is_2(self) -> None:
        code, _, err = run(str(self.dir))
        self.assertEqual(code, 2)
        self.assertIn("not a regular file", err)

    def test_symlink_is_not_followed(self) -> None:
        target = self.write(EXAMPLE.read_text(encoding="utf-8"), "real.toml")
        link = self.dir / "link.toml"
        link.symlink_to(target)
        code, _, err = run(str(link))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_nul_in_name_is_2(self) -> None:
        old = os.environ.get(cop.ENABLE_ENV)
        os.environ[cop.ENABLE_ENV] = "1"
        err = io.StringIO()
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                code = cop.main(["a\x00b.toml"])
        finally:
            if old is None:
                os.environ.pop(cop.ENABLE_ENV, None)
            else:
                os.environ[cop.ENABLE_ENV] = old
        self.assertEqual(code, 2)
        self.assertTrue(err.getvalue().strip())

    def test_json_output(self) -> None:
        code, out, _ = run(str(EXAMPLE), "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["errors"], 0)
        self.assertGreater(data["known_tools"], 100)


class UnknownTools(Base):
    def test_unknown_tool_with_suggestion(self) -> None:
        code, _, err = self.check(policy('deny = ["org.vilna.mcp.files.reed"]\n'))
        self.assertEqual(code, 1)
        self.assertIn("unknown_tool", err)
        self.assertIn('did you mean "org.vilna.mcp.files.read"?', err)

    def test_unknown_operation_on_known_server(self) -> None:
        found = self.problems(policy('allow = ["org.vilna.mcp.calendar.lst_events"]\n'))
        self.assertEqual([p.rule for p in found], ["unknown_tool"])
        self.assertIn("org.vilna.mcp.calendar", found[0].message("en"))

    def test_unknown_server_wildcard_suggestion(self) -> None:
        code, _, err = self.check(policy('allow = ["org.vilna.mcp.wether.*"]\n'))
        self.assertEqual(code, 1)
        self.assertIn("unknown_server", err)
        self.assertIn("org.vilna.mcp.weather.*", err)

    def test_line_number_is_given(self) -> None:
        found = self.problems(
            policy('allow = [\n  "org.vilna.mcp.files.read",\n  "no.such.tool",\n]\n')
        )
        unknown = [p for p in found if p.rule == "unknown_tool"]
        self.assertEqual(len(unknown), 1)
        self.assertEqual(unknown[0].line, 6)

    def test_explain_in_three_languages(self) -> None:
        _, _, err = self.check(policy('deny = ["org.vilna.mcp.files.reed"]\n'), "--explain")
        self.assertIn("[uk] deny" + ": невідомий інструмент", err)
        self.assertIn("[en] deny: unknown tool", err)
        self.assertIn("[es] deny: herramienta desconocida", err)
        self.assertIn("можливо, ви мали на увазі", err)
        self.assertIn("quizá quiso decir", err)


class TwoLists(Base):
    def test_same_tool_in_allow_and_deny(self) -> None:
        code, _, err = self.check(
            policy('allow = ["org.vilna.mcp.files.read"]\ndeny = ["org.vilna.mcp.files.read"]\n')
        )
        self.assertEqual(code, 1)
        self.assertIn("two_lists", err)

    def test_same_tool_in_confirm_and_deny(self) -> None:
        self.assertIn(
            "two_lists",
            self.rules(
                policy(
                    'confirm = ["org.vilna.mcp.files.write"]\ndeny = '
                    '["org.vilna.mcp.files.write"]\n'
                )
            ),
        )

    def test_twice_in_one_list(self) -> None:
        self.assertIn(
            "duplicate",
            self.rules(policy('deny = ["org.vilna.mcp.mail.send", "org.vilna.mcp.mail.send"]\n')),
        )


class Wildcards(Base):
    def test_server_wildcard_is_fine(self) -> None:
        code, _, err = self.check(policy('deny = ["org.vilna.mcp.system.*"]\n'))
        self.assertEqual(code, 0, err)

    def test_star_alone_in_deny_is_fine(self) -> None:
        code, _, err = self.check(policy('deny = ["*"]\n'))
        self.assertEqual(code, 0, err)

    def test_wildcard_overlaps_other_list(self) -> None:
        code, _, err = self.check(
            policy('allow = ["org.vilna.mcp.files.*"]\ndeny = ["org.vilna.mcp.files.delete"]\n')
        )
        self.assertEqual(code, 1)
        self.assertIn("overlap", err)

    def test_star_overlaps_other_list(self) -> None:
        self.assertIn(
            "overlap", self.rules(policy('allow = ["*"]\nconfirm = ["org.vilna.mcp.files.read"]\n'))
        )

    def test_wildcard_in_the_middle_is_refused(self) -> None:
        self.assertIn("bad_wildcard", self.rules(policy('deny = ["org.vilna.*.read"]\n')))

    def test_partial_wildcard_is_refused(self) -> None:
        self.assertIn("bad_wildcard", self.rules(policy('deny = ["org.vilna.mcp.fi*"]\n')))

    def test_wildcard_repeated_in_same_list_warns(self) -> None:
        found = self.problems(
            policy('deny = ["org.vilna.mcp.files.*", "org.vilna.mcp.files.read"]\n')
        )
        self.assertEqual([(p.rule, p.warning) for p in found], [("repeated_by_wildcard", True)])


class DangerousAllow(Base):
    def test_r4_allowed_warns(self) -> None:
        code, _, err = self.check(policy('allow = ["org.vilna.mcp.mail.send"]\n'))
        self.assertEqual(code, 0, err)
        self.assertIn("dangerous_allow", err)
        self.assertIn("R4", err)

    def test_strict_makes_warning_fail(self) -> None:
        code, _, _ = self.check(policy('allow = ["org.vilna.mcp.mail.send"]\n'), "--strict")
        self.assertEqual(code, 1)

    def test_r3_allowed_warns(self) -> None:
        self.assertIn(
            "dangerous_allow", self.rules(policy('allow = ["org.vilna.mcp.files.delete"]\n'))
        )

    def test_forbidden_allowed_warns(self) -> None:
        found = self.problems(policy('allow = ["org.vilna.mcp.files.describe"]\n'))
        self.assertEqual([p.rule for p in found], ["dangerous_allow"])
        self.assertIn("forbidden", found[0].message("en"))

    def test_dangerous_in_confirm_is_fine(self) -> None:
        code, _, err = self.check(policy('confirm = ["org.vilna.mcp.mail.send"]\n'))
        self.assertEqual(code, 0, err)
        self.assertNotIn("dangerous", err)

    def test_wildcard_covering_dangerous_warns(self) -> None:
        found = self.problems(policy('allow = ["org.vilna.mcp.files.*"]\n'))
        self.assertEqual([p.rule for p in found], ["dangerous_wildcard"])

    def test_wildcard_with_only_read_tools_is_fine(self) -> None:
        found = self.problems(policy('allow = ["org.vilna.mcp.weather.*"]\n'))
        self.assertEqual(found, [])


class BadInput(Base):
    def test_bad_toml(self) -> None:
        code, _, err = self.check("version = 1\n[agent_tools\nallow = []\n")
        self.assertEqual(code, 1)
        self.assertIn("bad_toml", err)

    def test_duplicate_key_is_bad_toml(self) -> None:
        code, _, err = self.check("version = 1\nversion = 1\n")
        self.assertEqual(code, 1)
        self.assertIn("bad_toml", err)

    def test_not_utf8(self) -> None:
        code, _, err = self.check(b"version = 1\n# \xff\xfe\n")
        self.assertEqual(code, 1)
        self.assertIn("not_utf8", err)

    def test_nul_byte(self) -> None:
        code, _, err = self.check(b"version = 1\n\x00")
        self.assertEqual(code, 1)
        self.assertIn("nul_byte", err)

    def test_huge_file_is_2(self) -> None:
        code, _, err = self.check(b"#" + b"a" * (cop.MAX_FILE_BYTES + 10))
        self.assertEqual(code, 2)
        self.assertIn("larger than", err)

    def test_huge_single_line_is_2(self) -> None:
        code, _, err = self.check(b"allow = [" + b'"x",' * 100_000 + b"]")
        self.assertEqual(code, 2)

    def test_empty_file(self) -> None:
        code, _, err = self.check("")
        self.assertEqual(code, 1)
        self.assertIn("empty_policy", err)

    def test_only_comments(self) -> None:
        code, _, err = self.check("# nothing here\n\n")
        self.assertEqual(code, 1)
        self.assertIn("empty_policy", err)

    def test_empty_lists(self) -> None:
        code, _, err = self.check(policy("allow = []\nconfirm = []\ndeny = []\n"))
        self.assertEqual(code, 1)
        self.assertIn("empty_policy", err)

    def test_version_only(self) -> None:
        code, _, err = self.check("version = 1\n")
        self.assertEqual(code, 1)
        self.assertIn("empty_policy", err)

    def test_wrong_version(self) -> None:
        self.assertIn("bad_version", self.rules('version = 2\n[agent_tools]\ndeny = ["*"]\n'))

    def test_version_as_text(self) -> None:
        self.assertIn("bad_version", self.rules('version = "1"\n[agent_tools]\ndeny = ["*"]\n'))

    def test_unknown_key_suggests(self) -> None:
        _, _, err = self.check(policy('alow = ["org.vilna.mcp.files.read"]\n'))
        self.assertIn("unknown_key", err)
        self.assertIn('did you mean "allow"?', err)

    def test_list_of_wrong_type(self) -> None:
        self.assertIn("not_list", self.rules(policy('deny = "org.vilna.mcp.mail.send"\n')))

    def test_entry_not_text(self) -> None:
        self.assertIn("not_string", self.rules(policy("deny = [3]\n")))

    def test_bad_org_id(self) -> None:
        self.assertIn(
            "bad_org_id",
            self.rules('version = 1\norg_id = "Bad Org"\n[agent_tools]\ndeny = ["*"]\n'),
        )

    def test_bidi_in_name(self) -> None:
        self.assertIn(
            "bad_chars", self.rules(policy('deny = ["org.vilna.mcp.files.\u202eread"]\n'))
        )

    def test_control_characters_are_not_printed(self) -> None:
        _, _, err = self.check(policy('deny = ["evil\u001b[31mname"]\n'))
        self.assertNotIn("\x1b", err)


class MustNotTrigger(Base):
    """Valid policies, comments and Unicode must give no error and no warning."""

    CASES = {
        "example": EXAMPLE.read_text(encoding="utf-8"),
        "only_allow_reading": policy(
            'allow = ["org.vilna.mcp.hardware.*", "org.vilna.mcp.desktop.battery"]\n'
        ),
        "only_confirm": policy('confirm = ["org.vilna.mcp.settings.set_volume"]\n'),
        "only_deny": policy('deny = ["org.vilna.mcp.backup.forget"]\n'),
        "comments": (
            '# коментар українською\nversion = 1  # версія\norg_id = "office-1"\n\n'
            '[agent_tools]  # списки\nallow = [\n  "org.vilna.mcp.files.read",  # читання\n]\n'
            "# deny is left out on purpose\n"
        ),
        "unicode_comment": policy(
            'allow = ["org.vilna.mcp.calendar.list_events"]  # calendario, agenda, календар, 日本\n'
        ),
        "bom": "\ufeff" + policy('deny = ["org.vilna.mcp.vpn.connect"]\n'),
        "crlf": policy('deny = ["org.vilna.mcp.vpn.connect"]\n').replace("\n", "\r\n"),
        "literal_strings": policy("deny = ['org.vilna.mcp.mail.send']\n"),
        "catalogue_tool": policy('confirm = ["io.github.stdenis1980.tintapdf.doc_save"]\n'),
        "r2_allowed": policy('allow = ["org.vilna.mcp.files.write"]\n'),
    }

    def test_valid_policies_pass(self) -> None:
        for name, text in self.CASES.items():
            with self.subTest(case=name):
                code, out, err = self.check(text)
                self.assertEqual(code, 0, err)
                self.assertIn("0 error(s), 0 warning(s)", out, err)

    def test_example_parses_as_toml(self) -> None:
        data = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual(set(data["agent_tools"]), {"allow", "confirm", "deny"})


class HeldOut(Base):
    """Cases written after the checker, not used while writing it."""

    def test_held_out(self) -> None:
        cases = [
            (policy('allow = ["org.vilna.mcp.files.raed"]\n'), 1, "unknown_tool"),
            (
                policy(
                    'confirm = ["org.vilna.mcp.reminders.set", "org.vilna.mcp.reminders.set"]\n'
                ),
                1,
                "duplicate",
            ),
            (
                policy('confirm = ["org.vilna.mcp.files.*"]\ndeny = ["org.vilna.mcp.files.*"]\n'),
                1,
                "two_lists",
            ),
            (policy('allow = ["*"]\n'), 0, "dangerous_wildcard"),
            (policy('allow = ["org.vilna.mcp.apps.install"]\n'), 0, "dangerous_allow"),
            ("version = 1\nagent_tools = 3\n", 1, "not_table"),
            (policy('deny = [""]\n'), 1, "bad_name"),
            (
                policy('allow = ["org.vilna.mcp.news.*", "org.vilna.mcp.rates.exchange_rate"]\n'),
                0,
                "",
            ),
            (
                (
                    'version = 1\norg_id = "escola-exemple"\n[agent_tools]\nconfirm = '
                    '["org.vilna.mcp.files.move"]\n'
                ),
                0,
                "",
            ),
            (policy('deny = ["org.vilna.mcp.files.*", "org.vilna.mcp.mail.*"]\n'), 0, ""),
        ]
        for text, code, rule in cases:
            with self.subTest(text=text):
                got, out, err = self.check(text)
                self.assertEqual(got, code, err + out)
                if rule:
                    self.assertIn(rule, err)
                else:
                    self.assertIn("0 error(s), 0 warning(s)", out, err)


class InProcess(unittest.TestCase):
    def test_main_returns_int(self) -> None:
        old = os.environ.get(cop.ENABLE_ENV)
        os.environ[cop.ENABLE_ENV] = "1"
        try:
            with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(cop.main([str(EXAMPLE)]), 0)
        finally:
            if old is None:
                os.environ.pop(cop.ENABLE_ENV, None)
            else:
                os.environ[cop.ENABLE_ENV] = old


if __name__ == "__main__":
    unittest.main()
