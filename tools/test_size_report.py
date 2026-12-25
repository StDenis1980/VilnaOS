#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/size_report.py on small made-up package lists (offline, no rpm needed)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "size_report.py"
REPO = TOOL.parent.parent
_spec = importlib.util.spec_from_file_location("size_report", TOOL)
sr = importlib.util.module_from_spec(_spec)
sys.modules["size_report"] = sr
_spec.loader.exec_module(sr)

MIB = 1024 * 1024

OLD_JSON = [
    {"name": "demo-base", "size": 1000, "version": "1.0-1", "requires": ["demo-lib"]},
    {"name": "demo-lib", "size": 500, "version": "1.0-1"},
    {"name": "demo-old", "size": 300, "version": "0.9-1"},
    {"name": "demo-small", "size": 800, "version": "2.0-1"},
]
NEW_JSON = [
    {
        "name": "demo-base",
        "size": 1000,
        "version": "1.0-1",
        "requires": ["demo-lib", "demo-app"],
        "source": "demo-base-1.0-1.1.src.rpm",
    },
    {"name": "demo-lib", "size": 700, "version": "1.1-1", "source": "demo-lib-1.1-1.1.src.rpm"},
    {"name": "demo-small", "size": 600, "version": "2.1-1"},
    {
        "name": "demo-app",
        "size": 400,
        "version": "0.1-1",
        "requires": ["demo-app-data"],
        "source": "demo-app-0.1-1.1.src.rpm",
    },
    {"name": "demo-app-data", "size": 2000, "version": "0.1-1", "source": "demo-app"},
]


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def write(self, name: str, content: str | bytes) -> Path:
        path = self.dir / name
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")
        return path

    def run_tool(self, *args: str, env_flag: str | None = None) -> subprocess.CompletedProcess:
        env = dict(os.environ)
        env.pop("VILNA_SIZE_REPORT", None)
        if env_flag is not None:
            env["VILNA_SIZE_REPORT"] = env_flag
        return subprocess.run(
            [sys.executable, str(TOOL), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
            check=False,
        )

    def report(self, old: str | bytes, new: str | bytes, *args: str) -> dict:
        o = self.write("old.lst", old)
        n = self.write("new.lst", new)
        res = self.run_tool("--enable", str(o), str(n), "--format", "json", *args)
        self.assertEqual(res.returncode, 0, res.stderr)
        return json.loads(res.stdout)

    def refused(self, old: str | bytes, new: str | bytes, *args: str) -> str:
        o = self.write("old.lst", old)
        n = self.write("new.lst", new)
        res = self.run_tool("--enable", str(o), str(n), *args)
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertIn("error", res.stderr)
        self.assertNotIn("Traceback", res.stderr)
        return res.stderr

    def json_pair(self) -> tuple[str, str]:
        return json.dumps(OLD_JSON), json.dumps(NEW_JSON)


class FlagAndUsage(Base):
    def test_off_by_default(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool(str(self.write("o.json", o)), str(self.write("n.json", n)))
        self.assertEqual(res.returncode, 2)
        self.assertIn("off", res.stderr)
        self.assertEqual(res.stdout, "")

    def test_flag_other_value_is_off(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool(
            str(self.write("o.json", o)), str(self.write("n.json", n)), env_flag="true"
        )
        self.assertEqual(res.returncode, 2)

    def test_env_flag_enables(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool(
            str(self.write("o.json", o)), str(self.write("n.json", n)), env_flag="1"
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_missing_lists(self) -> None:
        res = self.run_tool("--enable")
        self.assertEqual(res.returncode, 2)

    def test_one_list_only(self) -> None:
        res = self.run_tool("--enable", str(self.write("o.json", "[]")))
        self.assertEqual(res.returncode, 2)

    def test_positional_and_options_together(self) -> None:
        o, n = self.json_pair()
        po = self.write("o.json", o)
        res = self.run_tool("--enable", str(po), str(po), "--old", str(po))
        self.assertEqual(res.returncode, 2)

    def test_old_new_options(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool(
            "--enable", "--old", str(self.write("o.json", o)), "--new", str(self.write("n.json", n))
        )
        self.assertEqual(res.returncode, 0, res.stderr)

    def test_unknown_option(self) -> None:
        res = self.run_tool("--enable", "--no-such-option")
        self.assertEqual(res.returncode, 2)

    def test_bad_budget_values(self) -> None:
        o, n = self.json_pair()
        po, pn = str(self.write("o.json", o)), str(self.write("n.json", n))
        for args in (
            ("--max-growth-mb", "nan"),
            ("--max-growth-mb", "inf"),
            ("--max-growth-mb", "-1"),
            ("--max-growth-bytes", "1.5"),
            ("--max-total-mb", "abc"),
            ("--top", "-3"),
            ("--top", "99999999"),
        ):
            with self.subTest(args=args):
                res = self.run_tool("--enable", po, pn, *args)
                self.assertEqual(res.returncode, 2)

    def test_help_works_without_flag(self) -> None:
        res = self.run_tool("--help")
        self.assertEqual(res.returncode, 0)
        self.assertIn("--max-growth-mb", res.stdout)


class Formats(Base):
    def test_json_list(self) -> None:
        data = self.report(*self.json_pair())
        self.assertEqual(data["inputs"]["old"]["format"], "json")
        self.assertEqual(data["summary"]["old_total_bytes"], 2600)
        self.assertEqual(data["summary"]["new_total_bytes"], 4700)

    def test_json_packages_object(self) -> None:
        data = self.report(
            json.dumps({"packages": OLD_JSON}), json.dumps({"image": "x", "packages": NEW_JSON})
        )
        self.assertEqual(data["summary"]["net_change_bytes"], 2100)

    def test_json_installsize_and_string_sizes(self) -> None:
        data = self.report(
            json.dumps([{"name": "a", "installsize": "10"}]),
            json.dumps([{"name": "a", "installed_size": 20}]),
        )
        self.assertEqual(data["summary"]["net_change_bytes"], 10)

    def test_tsv_with_header(self) -> None:
        old = "name\tsize\tversion\trequires\tsource\ndemo-base\t100\t1\tdemo-lib\tdemo-base\n"
        old += "demo-lib\t50\t1\t\tdemo-lib\n"
        new = (
            "name\tsize\tversion\trequires\tsource\ndemo-base\t100\t1\tdemo-lib demo-x\tdemo-base\n"
        )
        new += "demo-lib\t60\t2\t\tdemo-lib\ndemo-x\t40\t1\t\tdemo-x\n"
        data = self.report(old, new)
        self.assertEqual(data["inputs"]["new"]["format"], "tsv")
        self.assertEqual(data["summary"]["net_change_bytes"], 50)
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-x"]["brought_by"], ["demo-base"])

    def test_csv_with_header_and_quoted_requires(self) -> None:
        old = "name,size,requires\ndemo-base,100,demo-lib\ndemo-lib,50,\n"
        new = 'name,size,requires\ndemo-base,100,"demo-lib,demo-x"\ndemo-lib,50,\ndemo-x,40,\n'
        data = self.report(old, new)
        self.assertEqual(data["inputs"]["new"]["format"], "csv")
        self.assertEqual(data["summary"]["added"], 1)
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-x"]["brought_by"], ["demo-base"])

    def test_rpm_space_lines(self) -> None:
        data = self.report("demo-a 100\ndemo-b 200\n", "demo-a 100\ndemo-b 250\n")
        self.assertEqual(data["inputs"]["new"]["format"], "rpm")
        self.assertEqual(data["summary"]["grown"], 1)
        self.assertEqual(data["summary"]["net_change_bytes"], 50)

    def test_rpm_tab_lines_with_requires(self) -> None:
        old = "demo-base\t100\t1.0-1\tdemo-lib\ndemo-lib\t50\t1.0-1\t\n"
        new = (
            "# comment\ndemo-base\t100\t1.0-1\tdemo-lib demo-x\n"
            "demo-lib\t50\t1.0-1\t\ndemo-x\t40\t0.1-1\t\n"
        )
        data = self.report(old, new)
        self.assertEqual(data["inputs"]["new"]["format"], "rpm")
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-x"]["brought_by"], ["demo-base"])
        changes = {c["name"]: c for c in data["changes"]}
        self.assertEqual(changes["demo-x"]["new_version"], "0.1-1")

    def test_mixed_formats(self) -> None:
        data = self.report("demo-a 100\n", json.dumps([{"name": "demo-a", "size": 130}]))
        self.assertEqual(data["inputs"]["old"]["format"], "rpm")
        self.assertEqual(data["inputs"]["new"]["format"], "json")
        self.assertEqual(data["summary"]["net_change_bytes"], 30)

    def test_forced_format(self) -> None:
        data = self.report(
            "demo-a\t100\n", "demo-a\t120\n", "--old-format", "rpm", "--new-format", "rpm"
        )
        self.assertEqual(data["summary"]["net_change_bytes"], 20)

    def test_bom_is_accepted(self) -> None:
        data = self.report(b"\xef\xbb\xbfdemo-a 100\n", b"demo-a 120\n")
        self.assertEqual(data["summary"]["net_change_bytes"], 20)


class Diff(Base):
    def test_counts_and_totals(self) -> None:
        s = self.report(*self.json_pair())["summary"]
        self.assertEqual(
            (s["added"], s["removed"], s["grown"], s["shrunk"], s["unchanged"]),
            (2, 1, 1, 1, 1),
        )
        self.assertEqual(s["net_change_bytes"], 2100)
        self.assertAlmostEqual(s["net_change_mib"], round(2100 / MIB, 3))
        self.assertEqual(s["net_change_percent"], round(2100 * 100 / 2600, 2))
        self.assertEqual((s["old_packages"], s["new_packages"]), (4, 5))

    def test_top_contributors_sorted_by_growth(self) -> None:
        data = self.report(*self.json_pair())
        names = [(c["name"], c["delta"]) for c in data["top_contributors"]]
        self.assertEqual(names, [("demo-app-data", 2000), ("demo-app", 400), ("demo-lib", 200)])

    def test_top_limits_rows(self) -> None:
        data = self.report(*self.json_pair(), "--top", "1")
        self.assertEqual([c["name"] for c in data["top_contributors"]], ["demo-app-data"])
        self.assertEqual(len(data["changes"]), 6)

    def test_reductions(self) -> None:
        data = self.report(*self.json_pair())
        names = [(c["name"], c["status"], c["delta"]) for c in data["reductions"]]
        self.assertEqual(names, [("demo-old", "removed", -300), ("demo-small", "shrunk", -200)])

    def test_identical_lists(self) -> None:
        o, _n = self.json_pair()
        data = self.report(o, o)
        self.assertEqual(data["summary"]["net_change_bytes"], 0)
        self.assertEqual(data["top_contributors"], [])

    def test_shrink_is_negative(self) -> None:
        data = self.report("a 100\nb 100\n", "a 50\n")
        self.assertEqual(data["summary"]["net_change_bytes"], -150)

    def test_empty_old_list(self) -> None:
        data = self.report("", "a 50\nb 60\n")
        self.assertEqual(data["summary"]["added"], 2)
        self.assertIsNone(data["summary"]["net_change_percent"])
        self.assertIn("one of the package lists is empty", data["notes"])

    def test_empty_json_new_list(self) -> None:
        data = self.report('[{"name": "a", "size": 5}]', "[]")
        self.assertEqual(data["summary"]["removed"], 1)

    def test_both_empty(self) -> None:
        self.refused("", "")


class Attribution(Base):
    def test_traces_to_root(self) -> None:
        data = self.report(*self.json_pair())
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-app-data"]["brought_by"], ["demo-base"])
        self.assertEqual(
            top["demo-app-data"]["paths"], [["demo-base", "demo-app", "demo-app-data"]]
        )
        self.assertEqual(top["demo-app"]["brought_by"], ["demo-base"])
        self.assertEqual(data["attribution"]["roots_origin"], "not required by any package")

    def test_root_that_grew_is_itself(self) -> None:
        data = self.report("a 10\nb 10\n", "a 20\nb 10\nb2 5\n")
        # no dependency data at all: no attribution
        self.assertFalse(data["attribution"]["available"])
        data = self.report(
            json.dumps([{"name": "a", "size": 10, "requires": ["b"]}, {"name": "b", "size": 1}]),
            json.dumps([{"name": "a", "size": 20, "requires": ["b"]}, {"name": "b", "size": 1}]),
        )
        self.assertEqual(data["top_contributors"][0]["brought_by"], ["a"])

    def test_required_by_field(self) -> None:
        old = json.dumps([{"name": "root", "size": 1}, {"name": "leaf", "size": 1}])
        new = json.dumps(
            [
                {"name": "root", "size": 1, "required_by": []},
                {"name": "mid", "size": 5, "required_by": ["root"]},
                {"name": "leaf", "size": 9, "required_by": ["mid"]},
            ]
        )
        data = self.report(old, new)
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["leaf"]["brought_by"], ["root"])
        self.assertEqual(top["mid"]["brought_by"], ["root"])

    def test_two_roots_share_a_dependency(self) -> None:
        new = json.dumps(
            [
                {"name": "r1", "size": 1, "requires": ["shared"]},
                {"name": "r2", "size": 1, "requires": ["shared"]},
                {"name": "shared", "size": 100},
            ]
        )
        old = json.dumps([{"name": "r1", "size": 1}, {"name": "r2", "size": 1}])
        data = self.report(old, new)
        self.assertEqual(data["top_contributors"][0]["brought_by"], ["r1", "r2"])
        roots = {r["root"]: r for r in data["attribution"]["roots"]}
        self.assertEqual(roots["r1"]["size_new"], 101)
        self.assertEqual(roots["r2"]["growth"], 100)

    def test_transitive_root_size(self) -> None:
        data = self.report(*self.json_pair())
        roots = {r["root"]: r for r in data["attribution"]["roots"]}
        self.assertEqual(set(roots), {"demo-base", "demo-small"})
        base = roots["demo-base"]
        self.assertEqual(base["packages"], 4)
        self.assertEqual(base["size_new"], 1000 + 700 + 400 + 2000)
        self.assertEqual(base["size_old"], 1000 + 500)
        self.assertEqual(base["growth"], 200 + 400 + 2000)
        self.assertEqual(data["attribution"]["roots"][0]["root"], "demo-base")

    def test_cycle_is_safe(self) -> None:
        old = json.dumps(
            [
                {"name": "top", "size": 1, "requires": ["a"]},
                {"name": "a", "size": 1, "requires": ["b"]},
                {"name": "b", "size": 1, "requires": ["a"]},
            ]
        )
        new = json.dumps(
            [
                {"name": "top", "size": 1, "requires": ["a"]},
                {"name": "a", "size": 1, "requires": ["b"]},
                {"name": "b", "size": 5, "requires": ["a", "c"]},
                {"name": "c", "size": 7, "requires": ["b"]},
            ]
        )
        data = self.report(old, new)
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["b"]["brought_by"], ["top"])
        self.assertEqual(top["c"]["brought_by"], ["top"])

    def test_cycle_without_root(self) -> None:
        old = json.dumps(
            [
                {"name": "a", "size": 1, "requires": ["b"]},
                {"name": "b", "size": 1, "requires": ["a"]},
            ]
        )
        new = json.dumps(
            [
                {"name": "a", "size": 1, "requires": ["b"]},
                {"name": "b", "size": 1, "requires": ["a", "c"]},
                {"name": "c", "size": 3},
            ]
        )
        data = self.report(old, new)
        self.assertTrue(data["top_contributors"][0]["brought_by"])
        self.assertTrue(any("cycle" in n for n in data["notes"]), data["notes"])

    def test_self_requirement_ignored(self) -> None:
        data = self.report(
            json.dumps([{"name": "a", "size": 1, "requires": ["a"]}]),
            json.dumps([{"name": "a", "size": 2, "requires": ["a"]}]),
        )
        self.assertEqual(data["top_contributors"][0]["brought_by"], ["a"])

    def test_deep_chain(self) -> None:
        n = 400
        rows_old = [{"name": "p0", "size": 1}]
        rows_new = [{"name": "p0", "size": 1, "requires": ["p1"]}]
        for i in range(1, n):
            rows_new.append({"name": f"p{i}", "size": 1, "requires": [f"p{i + 1}"]})
        rows_new.append({"name": f"p{n}", "size": 9})
        data = self.report(json.dumps(rows_old), json.dumps(rows_new))
        last = [c for c in data["top_contributors"] if c["name"] == f"p{n}"][0]
        # beyond the depth limit: the search stops and says so
        self.assertTrue(any("limit" in note for note in data["notes"]), data["notes"])
        self.assertNotEqual(last["brought_by"], [])

    def test_chain_within_depth(self) -> None:
        n = 50
        rows_new = [{"name": "p0", "size": 1, "requires": ["p1"]}]
        for i in range(1, n):
            rows_new.append({"name": f"p{i}", "size": 1, "requires": [f"p{i + 1}"]})
        rows_new.append({"name": f"p{n}", "size": 9})
        data = self.report(json.dumps([{"name": "p0", "size": 1}]), json.dumps(rows_new))
        last = [c for c in data["top_contributors"] if c["name"] == f"p{n}"][0]
        self.assertEqual(last["brought_by"], ["p0"])
        self.assertEqual(len(last["paths"][0]), n + 1)

    def test_deps_file(self) -> None:
        deps = self.write(
            "deps.json",
            json.dumps(
                [
                    {"name": "demo-base", "size": 0, "requires": ["demo-app"]},
                    {"name": "demo-app", "size": 0, "requires": ["demo-new"]},
                ]
            ),
        )
        data = self.report(
            "demo-base 10\n", "demo-base 10\ndemo-app 5\ndemo-new 7\n", "--deps", str(deps)
        )
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-new"]["brought_by"], ["demo-base"])

    def test_roots_file(self) -> None:
        roots = self.write("roots.txt", "# top level\ndemo-app\n")
        data = self.report(*self.json_pair(), "--roots", str(roots))
        self.assertEqual(data["attribution"]["roots_origin"], "manifest")
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-app-data"]["brought_by"], ["demo-app"])

    def test_kiwi_manifest(self) -> None:
        kiwi = self.write("demo.kiwi", (REPO / "obs/images/Vilna/Vilna.kiwi").read_text())
        old = "kernel-default 100\nsystemd-boot 10\nboot-dep 5\n"
        new = "kernel-default 100\nsystemd-boot 10\nboot-dep 50\n"
        deps = self.write(
            "deps.tsv",
            "name\tsize\trequires\nkernel-default\t0\tboot-dep\nsystemd-boot\t0\t\nboot-dep\t0\t\n",
        )
        data = self.report(old, new, "--kiwi", str(kiwi), "--deps", str(deps))
        self.assertEqual(data["attribution"]["roots_origin"], "manifest")
        self.assertEqual(data["top_contributors"][0]["brought_by"], ["kernel-default"])
        self.assertTrue(any("root entries" in n for n in data["notes"]), data["notes"])

    def test_kiwi_parser_reads_repo_images(self) -> None:
        for path in sorted((REPO / "obs/images").glob("*/*.kiwi")):
            with self.subTest(path=path.name):
                names = sr.parse_kiwi(path.read_text(encoding="utf-8"), str(path))
                self.assertIn("vilna_base", names)
                self.assertIn("Vilna-release", names)

    def test_kiwi_delete_list_ignored(self) -> None:
        xml = (
            '<image><packages type="image"><package name="keep"/></packages>'
            '<packages type="delete"><package name="gone"/></packages></image>'
        )
        self.assertEqual(sr.parse_kiwi(xml, "x"), ["keep"])

    def test_manifest_without_matching_packages_falls_back(self) -> None:
        roots = self.write("roots.txt", "vilna_base\n")
        data = self.report(*self.json_pair(), "--roots", str(roots))
        self.assertEqual(data["attribution"]["roots_origin"], "not required by any package")
        self.assertTrue(any("none of the manifest" in n for n in data["notes"]), data["notes"])
        top = {c["name"]: c for c in data["top_contributors"]}
        self.assertEqual(top["demo-app-data"]["brought_by"], ["demo-base"])
        self.assertEqual(
            {r["root"] for r in data["attribution"]["roots"]}, {"demo-base", "demo-small"}
        )

    def test_group_by_source(self) -> None:
        data = self.report(*self.json_pair())
        groups = {g["source"]: g for g in data["by_source"]}
        self.assertEqual(groups["demo-app"]["added"], 2)
        self.assertEqual(groups["demo-app"]["growth"], 2400)
        self.assertEqual(groups["demo-lib"]["delta"], 200)
        self.assertEqual(data["by_source"][0]["source"], "demo-app")


class Budgets(Base):
    def run_budget(self, *args: str) -> subprocess.CompletedProcess:
        o, n = self.json_pair()
        return self.run_tool(
            "--enable", str(self.write("o.json", o)), str(self.write("n.json", n)), *args
        )

    def test_growth_bytes_within_and_over(self) -> None:
        self.assertEqual(self.run_budget("--max-growth-bytes", "2100").returncode, 0)
        res = self.run_budget("--max-growth-bytes", "2099")
        self.assertEqual(res.returncode, 1)
        self.assertIn("exceeded", res.stdout)

    def test_growth_mb(self) -> None:
        self.assertEqual(self.run_budget("--max-growth-mb", "1").returncode, 0)
        self.assertEqual(self.run_budget("--max-growth-mb", "0.001").returncode, 1)

    def test_total_mb(self) -> None:
        self.assertEqual(self.run_budget("--max-total-mb", "1").returncode, 0)
        self.assertEqual(self.run_budget("--max-total-mb", "0.001").returncode, 1)

    def test_shrink_never_exceeds_growth_budget(self) -> None:
        res = self.run_tool(
            "--enable",
            str(self.write("o", "a 100\n")),
            str(self.write("n", "a 10\n")),
            "--max-growth-bytes",
            "0",
        )
        self.assertEqual(res.returncode, 0)

    def test_budget_in_json(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool(
            "--enable",
            str(self.write("o.json", o)),
            str(self.write("n.json", n)),
            "--format",
            "json",
            "--max-growth-bytes",
            "10",
        )
        self.assertEqual(res.returncode, 1)
        data = json.loads(res.stdout)
        self.assertTrue(data["over_budget"])
        self.assertEqual(data["budgets"][0]["budget"], "max_growth_bytes")


class Outputs(Base):
    def test_markdown(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool("--enable", str(self.write("o", o)), str(self.write("n", n)))
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("# Image size report", res.stdout)
        self.assertIn("## Top contributors to growth", res.stdout)
        self.assertIn("## Who brought the growth", res.stdout)
        self.assertIn("## Size pulled in by each root", res.stdout)
        self.assertIn("## Growth by source package", res.stdout)
        self.assertIn("| demo-app-data | added |", res.stdout)

    def test_text(self) -> None:
        o, n = self.json_pair()
        res = self.run_tool(
            "--enable", str(self.write("o", o)), str(self.write("n", n)), "--format", "text"
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("Net change: +2100 bytes", res.stdout)
        self.assertIn("demo-app-data\tadded\t-\t2000\t+2000\tdemo-base", res.stdout)

    def test_json(self) -> None:
        data = self.report(*self.json_pair())
        for key in ("summary", "top_contributors", "reductions", "attribution", "budgets"):
            self.assertIn(key, data)

    def test_markdown_escapes_pipe(self) -> None:
        self.assertEqual(sr.md("a|b"), "a\\|b")


class Hostile(Base):
    def test_oversized_file(self) -> None:
        big = self.dir / "big.lst"
        with big.open("wb") as fh:
            fh.truncate(sr.MAX_LIST_BYTES + 1)
        res = self.run_tool("--enable", str(big), str(self.write("n", "a 1\n")))
        self.assertEqual(res.returncode, 2)
        self.assertIn("larger", res.stderr)

    def test_deeply_nested_json(self) -> None:
        self.refused("[" * 5000 + "]" * 5000, "a 1\n")
        self.refused(
            json.dumps([{"name": "a", "size": 1, "requires": []}]).replace(
                '"requires": []', '"requires": ' + "[" * 40 + "]" * 40
            ),
            "a 1\n",
        )

    def test_negative_sizes(self) -> None:
        self.refused("a -5\n", "a 1\n")
        self.refused(json.dumps([{"name": "a", "size": -1}]), "a 1\n")

    def test_non_integer_sizes(self) -> None:
        self.refused("a 1.5\n", "a 1\n")
        self.refused(json.dumps([{"name": "a", "size": 1.0}]), "a 1\n")
        self.refused("a 1k\n", "a 1\n")

    def test_nan_and_inf(self) -> None:
        self.refused('[{"name": "a", "size": NaN}]', "a 1\n")
        self.refused('[{"name": "a", "size": Infinity}]', "a 1\n")
        self.refused("a nan\n", "a 1\n")
        self.refused("a inf\n", "a 1\n")

    def test_boolean_and_missing_size(self) -> None:
        self.refused(json.dumps([{"name": "a", "size": True}]), "a 1\n")
        self.refused(json.dumps([{"name": "a"}]), "a 1\n")
        self.refused("a\n", "a 1\n")

    def test_huge_size(self) -> None:
        self.refused("a " + "9" * 30 + "\n", "a 1\n")

    def test_duplicates(self) -> None:
        self.assertIn("duplicate", self.refused("a 1\na 2\n", "a 1\n"))
        self.refused(json.dumps([{"name": "a", "size": 1}, {"name": "a", "size": 1}]), "a 1\n")
        self.refused('[{"name": "a", "size": 1, "size": 2}]', "a 1\n")

    def test_symlink(self) -> None:
        target = self.write("real", "a 1\n")
        link = self.dir / "link"
        link.symlink_to(target)
        res = self.run_tool("--enable", str(link), str(target))
        self.assertEqual(res.returncode, 2)
        self.assertIn("symbolic link", res.stderr)

    def test_fifo_and_directory(self) -> None:
        fifo = self.dir / "fifo"
        os.mkfifo(fifo)
        target = self.write("real", "a 1\n")
        for bad in (fifo, self.dir):
            with self.subTest(bad=bad.name):
                res = self.run_tool("--enable", str(bad), str(target))
                self.assertEqual(res.returncode, 2)

    def test_non_utf8(self) -> None:
        self.refused(b"a\xff 1\n", "a 1\n")

    def test_nul_byte(self) -> None:
        self.refused(b"a 1\x00\n", "a 1\n")

    def test_missing_file(self) -> None:
        res = self.run_tool("--enable", str(self.dir / "nope"), str(self.write("n", "a 1\n")))
        self.assertEqual(res.returncode, 2)

    def test_bad_json(self) -> None:
        self.refused("[{", "a 1\n")
        self.refused('{"items": []}', "a 1\n")
        self.refused("[1, 2]", "a 1\n")
        self.refused('[{"size": 1}]', "a 1\n")
        self.refused('[{"name": 5, "size": 1}]', "a 1\n")

    def test_bad_names(self) -> None:
        self.refused(json.dumps([{"name": "", "size": 1}]), "a 1\n")
        self.refused(json.dumps([{"name": "x" * 300, "size": 1}]), "a 1\n")
        self.refused(json.dumps([{"name": "a\u0007b", "size": 1}]), "a 1\n")

    def test_bad_dependency_field(self) -> None:
        self.refused(json.dumps([{"name": "a", "size": 1, "requires": {"b": 1}}]), "a 1\n")
        self.refused(json.dumps([{"name": "a", "size": 1, "requires": [5]}]), "a 1\n")

    def test_csv_short_row(self) -> None:
        self.refused("name,size,version\na,1\n", "a 1\n")

    def test_xml_doctype_refused(self) -> None:
        xml = self.write("bad.kiwi", '<!DOCTYPE image [<!ENTITY a "b">]><image/>')
        res = self.run_tool(
            "--enable",
            str(self.write("o", "a 1\n")),
            str(self.write("n", "a 2\n")),
            "--kiwi",
            str(xml),
        )
        self.assertEqual(res.returncode, 2)

    def test_xml_not_kiwi(self) -> None:
        xml = self.write("bad.xml", "<other/>")
        res = self.run_tool(
            "--enable",
            str(self.write("o", "a 1\n")),
            str(self.write("n", "a 2\n")),
            "--kiwi",
            str(xml),
        )
        self.assertEqual(res.returncode, 2)
        broken = self.write("broken.kiwi", "<image>")
        res = self.run_tool(
            "--enable",
            str(self.write("o", "a 1\n")),
            str(self.write("n", "a 2\n")),
            "--kiwi",
            str(broken),
        )
        self.assertEqual(res.returncode, 2)

    def test_roots_symlink_refused(self) -> None:
        target = self.write("roots.txt", "a\n")
        link = self.dir / "roots-link"
        link.symlink_to(target)
        res = self.run_tool(
            "--enable",
            str(self.write("o", "a 1\n")),
            str(self.write("n", "a 2\n")),
            "--roots",
            str(link),
        )
        self.assertEqual(res.returncode, 2)


class Source(unittest.TestCase):
    def test_spdx_header(self) -> None:
        for path in (TOOL, Path(__file__).resolve()):
            head = path.read_text(encoding="utf-8").splitlines()[:2]
            self.assertEqual(head[1], "# SPDX-License-Identifier: GPL-3.0-or-later")

    def test_source_name(self) -> None:
        self.assertEqual(sr.source_name("demo-lib-1.1-1.1.src.rpm"), "demo-lib")
        self.assertEqual(sr.source_name("demo-lib"), "demo-lib")


if __name__ == "__main__":
    unittest.main()
