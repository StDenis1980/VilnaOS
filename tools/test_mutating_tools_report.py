#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/mutating_tools_report.py (D377). Offline; every manifest is invented."""

from __future__ import annotations

import importlib.util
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
TOOLS = Path(__file__).resolve().parent
SCRIPT = TOOLS / "mutating_tools_report.py"
FIXTURES = TOOLS / "fixtures" / "mutating_tools_d377.toml"

spec = importlib.util.spec_from_file_location("mutating_tools_report", SCRIPT)
assert spec is not None and spec.loader is not None
mtr = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = mtr
spec.loader.exec_module(mtr)

with FIXTURES.open("rb") as fh:
    DATA = tomllib.load(fh)

CENTRAL = "sandro/src/sandro/manifests"


def manifest(server: str, operations: str) -> str:
    return f'tool = "{server}"\n' + operations


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "repo"
        self.root.mkdir()

    def put(self, rel: str, text: str | bytes) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(text, bytes):
            path.write_bytes(text)
        else:
            path.write_text(text, encoding="utf-8")
        return path

    def load(self, *groups: str) -> None:
        for group in groups:
            for rel, item in DATA[group]["files"].items():
                self.put(rel, item["text"])

    def run_cli(self, *args: str, flag: str | None = "1") -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(mtr.ENABLE_ENV, None)
            if flag is not None:
                os.environ[mtr.ENABLE_ENV] = flag
            with redirect_stdout(out), redirect_stderr(err):
                try:
                    code = mtr.main(["--root", str(self.root), *args])
                except SystemExit as exc:
                    code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def report(self) -> dict:
        return mtr.build(self.root)

    def tools(self) -> dict[str, dict]:
        return {t["tool"]: t for t in self.report()["tools"]}

    def kinds(self, tool: str | None = None) -> list[str]:
        return [f["kind"] for f in self.report()["mismatches"] if tool is None or f["tool"] == tool]

    def snapshot(self) -> dict[str, bytes]:
        return {
            p.relative_to(self.root).as_posix(): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file() and not p.is_symlink()
        }


class MainFixtureTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.load("main")

    def test_read_only_tool_is_not_reported(self) -> None:
        self.assertNotIn("org.vilna.mcp.demo.read", self.tools())
        _, out, _ = self.run_cli("--lang", "en")
        self.assertNotIn("org.vilna.mcp.demo.read", out)
        _, out, _ = self.run_cli("--json")
        self.assertNotIn("org.vilna.mcp.demo.read", out)

    def test_mutating_tool_with_refusal_test(self) -> None:
        t = self.tools()["org.vilna.mcp.demo.write"]
        self.assertEqual(t["risk"], "R2")
        self.assertTrue(t["refusal_test"])
        self.assertEqual(t["tests"], ["mcp/demo/tests/test_demo.py::test_person_refuses_write"])

    def test_mutating_tool_without_refusal_test(self) -> None:
        t = self.tools()["org.vilna.mcp.demo.create"]
        self.assertEqual(t["risk"], "R2")
        self.assertFalse(t["refusal_test"])
        self.assertEqual(t["tests"], [])
        self.assertEqual(self.kinds("org.vilna.mcp.demo.create"), [])

    def test_mismatched_risk_level(self) -> None:
        t = self.tools()["org.vilna.mcp.demo.delete"]
        self.assertEqual(t["risk"], "R1")
        self.assertIn("low_level", self.kinds("org.vilna.mcp.demo.delete"))
        self.assertEqual(self.run_cli()[0], 1)

    def test_counts(self) -> None:
        s = self.report()["summary"]
        self.assertEqual(
            (s["manifests"], s["broken"], s["operations"], s["mutating"]), (1, 0, 4, 3)
        )
        self.assertEqual((s["with_test"], s["without_test"]), (1, 2))

    def test_report_never_changes_files(self) -> None:
        before = self.snapshot()
        self.run_cli()
        self.run_cli("--json")
        self.run_cli("--lang", "en", "--strict")
        self.assertEqual(before, self.snapshot())

    def test_fixing_the_level_gives_exit_zero(self) -> None:
        p = self.root / CENTRAL / "org.vilna.mcp.demo.toml"
        p.write_text(
            p.read_text().replace(
                '[operations.delete]\nlevel = "R1"', '[operations.delete]\nlevel = "R3"'
            )
        )
        self.assertEqual(self.run_cli()[0], 0)
        self.assertEqual(self.run_cli("--strict")[0], 1)

    def test_both_languages_and_json(self) -> None:
        _, uk, _ = self.run_cli("--lang", "uk")
        _, en, _ = self.run_cli("--lang", "en")
        self.assertIn("Інструменти, які змінюють систему", uk)
        self.assertIn("Тест відмови", uk)
        self.assertIn("Tools that change the system", en)
        self.assertIn("Refusal test", en)
        for out in (uk, en):
            self.assertIn("org.vilna.mcp.demo.write", out)
            self.assertIn("R2", out)
        code, out, _ = self.run_cli("--json")
        data = json.loads(out)
        self.assertEqual(data["exit_code"], code)
        self.assertTrue(data["heuristic"])
        self.assertEqual(set(data["mismatches"][0]["message"]), {"uk", "en"})

    def test_unknown_and_missing_levels(self) -> None:
        for value in ('level = "R9"\n', "level = 3\n", ""):
            with self.subTest(value=value):
                self.put(
                    f"{CENTRAL}/extra.toml",
                    manifest(
                        "org.example.extra",
                        '[operations.remove]\nsummary = "Remove a thing"\n' + value,
                    ),
                )
                self.assertEqual(self.tools()["org.example.extra.remove"]["risk"], "unknown")
                self.assertIn("unknown_level", self.kinds("org.example.extra.remove"))

    def test_invalid_operation_and_flag(self) -> None:
        self.put(
            f"{CENTRAL}/extra.toml",
            manifest(
                "org.example.extra",
                '[operations]\nbad = 4\nsave = { level = "R2", undoable = "yes" }\n',
            ),
        )
        kinds = self.kinds()
        self.assertIn("invalid_operation", kinds)
        self.assertIn("invalid_flag", kinds)

    def test_duplicate_manifest_with_different_risk(self) -> None:
        self.put(
            "sdk/demo/manifest.toml",
            manifest(
                "org.vilna.mcp.demo",
                '[operations.write]\nlevel = "R4"\nsummary = "Change a note"\n',
            ),
        )
        kinds = self.kinds()
        self.assertIn("duplicate_manifest", kinds)
        self.assertIn("duplicate_level", self.kinds("org.vilna.mcp.demo.write"))

    def test_server_hints_and_undeclared_tool(self) -> None:
        p = self.root / "mcp/demo/src/vilna_mcp_demo/__init__.py"
        with p.open("a", encoding="utf-8") as fh:
            fh.write('\nTOOLS.append(_tool("purge", "Purge", {}, destructiveHint=True))\n')
        text = p.read_text()
        p.write_text(
            text.replace(
                '_tool("create", "Create a note", {}, readOnlyHint=False)',
                '_tool("create", "Create a note", {}, destructiveHint=True)',
            )
        )
        self.assertIn("destructive_level", self.kinds("org.vilna.mcp.demo.create"))
        self.assertIn("missing_manifest", self.kinds("org.vilna.mcp.demo.purge"))

    def test_read_only_hint_on_changing_level(self) -> None:
        p = self.root / "mcp/demo/src/vilna_mcp_demo/__init__.py"
        p.write_text(
            p.read_text().replace(
                '_tool("write", "Change a note", {}, readOnlyHint=False)',
                '_tool("write", "Change a note", {}, readOnlyHint=True)',
            )
        )
        self.assertIn("readonly_level", self.kinds("org.vilna.mcp.demo.write"))


class BrokenManifestTests(Base):
    def test_broken_manifest_is_reported_and_others_are_read(self) -> None:
        self.load("main", "broken")
        code, out, _ = self.run_cli("--json")
        data = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(data["summary"]["broken"], 1)
        self.assertEqual(data["summary"]["manifests"], 1)
        self.assertEqual(len(data["tools"]), 3)
        self.assertTrue(any(f["kind"] == "broken_manifest" for f in data["mismatches"]))

    def test_other_broken_forms(self) -> None:
        self.load("main")
        forms: list[str | bytes] = [
            b"\xff\xfe",
            "description = 'no tool'\n",
            "tool = 4\n[operations.read]\nlevel = 'R1'\n",
            "tool = 'org.example.x'\noperations = 3\n",
            "tool = 'org.example.x'\n[operations]\n",
            "x" * (64 * 1024 + 1),
        ]
        for i, content in enumerate(forms):
            with self.subTest(i=i):
                self.put(f"{CENTRAL}/bad.toml", content)
                self.assertEqual(self.report()["summary"]["broken"], 1)

    def test_broken_manifests_in_mcp_and_sdk(self) -> None:
        self.load("main")
        self.put("mcp/demo/manifest.toml", "this is [ broken")
        self.put("sdk/other.toml", 'tool = "org.example.other"\n[operations.write\n')
        self.put("mcp/demo/pyproject.toml", "[project]\nname = 'demo'\n")
        self.assertEqual(self.report()["summary"]["broken"], 2)

    def test_symlink_manifest_is_not_followed(self) -> None:
        self.load("main")
        outside = Path(self.tmp.name) / "outside.toml"
        outside.write_text(manifest("org.example.outside", '[operations.delete]\nlevel = "R3"\n'))
        (self.root / CENTRAL / "link.toml").symlink_to(outside)
        self.assertEqual(self.report()["summary"]["broken"], 1)
        self.assertNotIn("org.example.outside.delete", self.tools())

    def test_unparsable_test_is_reported(self) -> None:
        self.load("main")
        self.put("tools/test_bad.py", "def test_x(:\n denied_user")
        self.assertIn("unreadable", self.kinds())


class HeldOutTests(Base):
    def setUp(self) -> None:
        super().setUp()
        self.load("heldout")

    def test_sdk_and_mcp_manifests(self) -> None:
        tools = self.tools()
        self.assertEqual(
            set(tools),
            {
                "org.example.archive.purge",
                "org.example.archive.rename",
                "org.example.archive.export",
                "org.example.archive.lock",
                "org.example.garden.plant",
            },
        )
        self.assertEqual(tools["org.example.archive.purge"]["risk"], "R4")
        self.assertEqual(tools["org.example.archive.export"]["risk"], "R3")

    def test_held_out_refusal_tests(self) -> None:
        found = {name for name, t in self.tools().items() if t["refusal_test"]}
        self.assertEqual(found, {"org.example.archive.purge", "org.example.archive.rename"})
        self.assertFalse(self.tools()["org.example.archive.lock"]["refusal_test_required"])

    def test_held_out_mismatch(self) -> None:
        errors = [
            (f["tool"], f["kind"]) for f in self.report()["mismatches"] if f["severity"] == "error"
        ]
        self.assertEqual(errors, [("org.example.garden.plant", "low_level")])


class RefusalHeuristicTests(Base):
    def detected(self, source: str, path: str = "tools/test_sample.py") -> bool:
        self.load("main")
        (self.root / "mcp/demo/tests/test_demo.py").unlink(missing_ok=True)
        self.put(path, source)
        return bool(self.tools()["org.vilna.mcp.demo.write"]["refusal_test"])

    def test_positive_forms(self) -> None:
        cases = [
            'def test_a():\n    assert call("org.vilna.mcp.demo.write") == "denied_user"\n',
            'def test_a():\n    assert call("demo_write", Answer.DENY) is None\n',
            'def test_user_says_no():\n    assert call("demo_write") is None\n',
            'def test_a():\n    assert call("demo_write", confirmed=False) is None\n',
            '@pytest.mark.parametrize("code", ["denied_user"])\n'
            'def test_a(code):\n    assert call("demo_write") == code\n',
        ]
        for source in cases:
            with self.subTest(source=source):
                self.assertTrue(self.detected(source))

    def test_negative_forms(self) -> None:
        cases = [
            'def test_write_invalid_input_is_refused():\n    assert call("demo_write")\n',
            "def test_a():\n    # user refused demo_write denied_user\n"
            '    assert call("demo_write")\n',
            'def test_a():\n    call("demo_write", "denied_user")\n',
            '@pytest.mark.xfail\ndef test_a():\n    assert call("demo_write") == "denied_user"\n',
            'def helper():\n    assert call("demo_write") == "denied_user"\n',
            'def test_a():\n    assert call("write") == "denied_user"\n',
            'def test_a():\n    assert call("demo_write_more") == "denied_user"\n',
            'def test_a():\n    assert call("demo_write") == "denied_error"\n',
        ]
        for source in cases:
            with self.subTest(source=source):
                self.assertFalse(self.detected(source))

    def test_bare_name_in_another_server_does_not_count(self) -> None:
        source = 'def test_a():\n    assert call("write") == "denied_user"\n'
        self.assertFalse(self.detected(source, "mcp/other/tests/test_other.py"))
        self.assertTrue(self.detected(source, "mcp/demo/tests/test_other.py"))


class CommandLineTests(Base):
    def test_off_by_default(self) -> None:
        self.load("main")
        for flag in (None, "0", "true"):
            with self.subTest(flag=flag):
                code, out, err = self.run_cli(flag=flag)
                self.assertEqual((code, out), (2, ""))
                self.assertIn(mtr.ENABLE_ENV, err)
        self.assertEqual(self.run_cli("--enable", flag=None)[0], 1)

    def test_wrong_calls(self) -> None:
        self.assertEqual(self.run_cli()[0], 2)
        self.load("main")
        self.assertEqual(self.run_cli("--lang", "xx")[0], 2)
        self.assertEqual(self.run_cli("--unknown")[0], 2)
        with redirect_stderr(io.StringIO()):
            self.assertEqual(mtr.main(["--enable", "--root", str(self.root / "missing")]), 2)

    def test_only_read_only_repository(self) -> None:
        self.put(
            "sandro/catalogue/look.toml",
            manifest("org.example.look", '[operations.read]\nlevel = "R1"\n'),
        )
        code, out, _ = self.run_cli("--json", "--strict")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["tools"], [])

    def test_catalogue_editing_is_a_warning(self) -> None:
        self.put(
            "sandro/catalogue/edit.toml",
            manifest(
                "org.example.edit", '[operations.insert]\nlevel = "R1"\nsummary = "Insert text"\n'
            ),
        )
        code, out, _ = self.run_cli("--json")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["mismatches"][0]["kind"], "catalogue_level")
        self.assertEqual(self.run_cli("--strict")[0], 1)

    def test_limits(self) -> None:
        self.load("main")
        with mock.patch.object(mtr, "MAX_MANIFESTS", 0):
            self.assertEqual(self.run_cli()[0], 2)
        with mock.patch.object(mtr, "MAX_OPERATIONS", 1):
            self.assertEqual(self.run_cli()[0], 2)
        with mock.patch.object(mtr, "MAX_WALK", 1):
            self.assertEqual(self.run_cli()[0], 2)

    def test_control_characters_are_escaped(self) -> None:
        self.load("main")
        self.put(f"{CENTRAL}/bad.toml", 'tool = "\\u001b[31m"\n[operations.read]\nlevel="R1"\n')
        _, out, _ = self.run_cli()
        self.assertNotIn("\x1b", out)


if __name__ == "__main__":
    unittest.main()
