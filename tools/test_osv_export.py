#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/osv_export.py (OSV records from a vuln_match list and VEX data).

Every finding, status and record in here is made up: the identifiers, packages
and texts are invented for the tests. Nothing is read from the network.

Run: python3 tools/test_osv_export.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import osv_export as oe  # noqa: E402  (after sys.path.insert above)
import vex  # noqa: E402  (after sys.path.insert above)

MODIFIED = "2026-12-25T10:00:00Z"

FINDINGS = [
    {
        "ecosystem": "pypi",
        "package": "alpha-lib",
        "version": "1.0.0",
        "id": "GHSA-aaaa-bbbb-cccc",
        "aliases": ["CVE-2026-0001"],
        "fixed_in": ["1.0.2"],
        "summary": "Example issue in alpha-lib",
    },
    {
        "ecosystem": "cargo",
        "package": "beta",
        "version": "0.3.0",
        "id": "RUSTSEC-2026-0002",
        "aliases": [],
        "fixed_in": [],
        "summary": "Example issue in beta",
    },
    {
        "ecosystem": "pypi",
        "package": "gamma",
        "version": "2.0",
        "id": "PYSEC-2026-3",
        "aliases": [],
        "fixed_in": [],
        "summary": "Example issue in gamma",
    },
    {
        "ecosystem": "pypi",
        "package": "delta",
        "version": "4.1",
        "id": "PYSEC-2026-4",
        "aliases": [],
        "fixed_in": [],
        "summary": "Example issue in delta",
    },
]

STATEMENTS = """\
author = "Vilna OS project"
role = "document creator"

[[statement]]
id = "CVE-2026-0001"
status = "affected"
action_statement = "Upgrade alpha-lib to 1.0.2 or later."

[[statement]]
id = "RUSTSEC-2026-0002"
status = "not_affected"
justification = "vulnerable_code_not_present"
impact_statement = "The function is not compiled."

[[statement]]
id = "PYSEC-2026-3"
status = "fixed"

[[statement]]
id = "PYSEC-2026-4"
status = "under_investigation"
"""


class Base(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        env = mock.patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("VILNA_OSV_EXPORT", None)
        os.environ.pop("SOURCE_DATE_EPOCH", None)

    def write(self, name: str, data: object) -> str:
        path = self.dir / name
        if isinstance(data, bytes):
            path.write_bytes(data)
        elif isinstance(data, str):
            path.write_text(data, encoding="utf-8")
        else:
            path.write_text(json.dumps(data), encoding="utf-8")
        return str(path)

    def findings(self, items: object = None, name: str = "findings.json") -> str:
        return self.write(name, FINDINGS if items is None else items)

    def statements(self, text: str = STATEMENTS, name: str = "statements.toml") -> str:
        return self.write(name, text)

    def openvex(self, items: object = None, statements: str = STATEMENTS) -> str:
        matches = self.findings(items, "for-vex.json")
        toml = self.statements(statements, "for-vex.toml")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = vex.main(["--matches", matches, "--statements", toml, "--created", MODIFIED])
        self.assertEqual(code, 0, "vex.py failed")
        return self.write("vilna.vex.json", out.getvalue())

    def run_tool(self, *args: str, enable: bool = True) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        argv = (["--enable"] if enable else []) + list(args)
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = oe.main(argv)
        return code, out.getvalue(), err.getvalue()

    def export(self, *args: str) -> tuple[int, list, str]:
        code, out, err = self.run_tool(*args)
        records = json.loads(out) if out.strip() else []
        return code, records, err


def by_id(records: list, ident: str) -> dict:
    for record in records:
        if record["id"] == ident:
            return record
    raise AssertionError(f"{ident} not in {[r.get('id') for r in records]}")


class FlagAndCallTests(Base):
    def test_off_by_default(self) -> None:
        code, out, err = self.run_tool("--vulns", self.findings(), enable=False)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("off", err)

    def test_env_flag_turns_it_on(self) -> None:
        with mock.patch.dict(os.environ, {"VILNA_OSV_EXPORT": "1"}):
            code, out, _err = self.run_tool("--vulns", self.findings(), enable=False)
        self.assertEqual(code, 0)
        self.assertTrue(out)

    def test_env_flag_false_values_keep_it_off(self) -> None:
        for value in ("", "0", "off", "no", "false", "maybe"):
            with mock.patch.dict(os.environ, {"VILNA_OSV_EXPORT": value}):
                code, _out, _err = self.run_tool("--vulns", self.findings(), enable=False)
                self.assertEqual(code, 2, value)

    def test_env_flag_true_values(self) -> None:
        for value in ("1", "true", "YES", "on"):
            self.assertTrue(oe.enabled({"VILNA_OSV_EXPORT": value}), value)

    def test_help_works_when_off(self) -> None:
        code, out, _err = self.run_tool("--help", enable=False)
        self.assertEqual(code, 0)
        self.assertIn("--vulns", out)

    def test_unknown_option_is_two(self) -> None:
        code, _out, _err = self.run_tool("--no-such-option")
        self.assertEqual(code, 2)

    def test_missing_vulns_is_two(self) -> None:
        code, _out, err = self.run_tool()
        self.assertEqual(code, 2)
        self.assertIn("--vulns", err)

    def test_vex_and_statements_together_is_two(self) -> None:
        code, _out, _err = self.run_tool(
            "--vulns", self.findings(), "--vex", self.openvex(), "--statements", self.statements()
        )
        self.assertEqual(code, 2)

    def test_bad_modified_is_two(self) -> None:
        for value in (
            "yesterday",
            "2026-12-25",
            "2026-02-30T00:00:00Z",
            "2026-12-25T10:00:00+01:00",
        ):
            code, _out, _err = self.run_tool("--vulns", self.findings(), "--modified", value)
            self.assertEqual(code, 2, value)

    def test_bad_source_date_epoch_is_two(self) -> None:
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "soon"}):
            code, _out, _err = self.run_tool("--vulns", self.findings())
        self.assertEqual(code, 2)

    def test_runs_as_a_subprocess(self) -> None:
        script = str(ROOT / "tools" / "osv_export.py")
        env = dict(os.environ)
        env.pop("VILNA_OSV_EXPORT", None)
        off = subprocess.run([sys.executable, script], capture_output=True, env=env, check=False)
        self.assertEqual(off.returncode, 2)
        on = subprocess.run(
            [
                sys.executable,
                script,
                "--enable",
                "--vulns",
                self.findings(),
                "--modified",
                MODIFIED,
            ],
            capture_output=True,
            env=env,
            check=False,
        )
        self.assertEqual(on.returncode, 0, on.stderr)
        self.assertEqual(len(json.loads(on.stdout)), 4)


class ExportTests(Base):
    def test_without_vex_every_finding_is_a_record(self) -> None:
        code, records, _err = self.export("--vulns", self.findings(), "--modified", MODIFIED)
        self.assertEqual(code, 0)
        self.assertEqual(
            [r["id"] for r in records],
            ["CVE-2026-0001", "PYSEC-2026-3", "PYSEC-2026-4", "RUSTSEC-2026-0002"],
        )
        for record in records:
            self.assertEqual(record["schema_version"], "1.6.0")
            self.assertEqual(record["modified"], MODIFIED)
            self.assertNotIn("database_specific", record["affected"][0])

    def test_cve_alias_becomes_the_id(self) -> None:
        _code, records, _err = self.export("--vulns", self.findings(), "--modified", MODIFIED)
        record = by_id(records, "CVE-2026-0001")
        self.assertEqual(record["aliases"], ["GHSA-aaaa-bbbb-cccc"])
        self.assertEqual(record["summary"], "Example issue in alpha-lib")

    def test_package_names_and_purls(self) -> None:
        _code, records, _err = self.export("--vulns", self.findings(), "--modified", MODIFIED)
        package = by_id(records, "RUSTSEC-2026-0002")["affected"][0]["package"]
        self.assertEqual(
            package, {"ecosystem": "crates.io", "name": "beta", "purl": "pkg:cargo/beta"}
        )
        package = by_id(records, "CVE-2026-0001")["affected"][0]["package"]
        self.assertEqual(package["ecosystem"], "PyPI")

    def test_fixed_in_becomes_a_fixed_event(self) -> None:
        _code, records, _err = self.export("--vulns", self.findings(), "--modified", MODIFIED)
        entry = by_id(records, "CVE-2026-0001")["affected"][0]
        self.assertEqual(entry["versions"], ["1.0.0"])
        self.assertEqual(
            entry["ranges"],
            [{"type": "ECOSYSTEM", "events": [{"introduced": "1.0.0"}, {"fixed": "1.0.2"}]}],
        )

    def test_openvex_statuses(self) -> None:
        code, records, err = self.export("--vulns", self.findings(), "--vex", self.openvex())
        self.assertEqual(code, 0, err)
        self.assertEqual(
            [r["id"] for r in records], ["CVE-2026-0001", "PYSEC-2026-3", "PYSEC-2026-4"]
        )
        affected = by_id(records, "CVE-2026-0001")["affected"][0]["database_specific"]["vilna_vex"]
        self.assertEqual(affected["status"], "affected")
        self.assertEqual(affected["action_statement"], "Upgrade alpha-lib to 1.0.2 or later.")
        under = by_id(records, "PYSEC-2026-4")["affected"][0]
        self.assertEqual(under["database_specific"]["vilna_vex"]["status"], "under_investigation")
        self.assertEqual(under["versions"], ["4.1"])

    def test_fixed_status_is_an_empty_range(self) -> None:
        _code, records, _err = self.export("--vulns", self.findings(), "--vex", self.openvex())
        entry = by_id(records, "PYSEC-2026-3")["affected"][0]
        self.assertNotIn("versions", entry)
        self.assertEqual(
            entry["ranges"],
            [{"type": "ECOSYSTEM", "events": [{"introduced": "2.0"}, {"fixed": "2.0"}]}],
        )
        self.assertEqual(entry["database_specific"]["vilna_vex"]["status"], "fixed")

    def test_not_affected_is_left_out_by_default(self) -> None:
        _code, records, err = self.export("--vulns", self.findings(), "--vex", self.openvex())
        self.assertNotIn("RUSTSEC-2026-0002", [r["id"] for r in records])
        self.assertIn("not_affected", err)

    def test_include_not_affected(self) -> None:
        code, records, _err = self.export(
            "--vulns", self.findings(), "--vex", self.openvex(), "--include-not-affected"
        )
        self.assertEqual(code, 0)
        entry = by_id(records, "RUSTSEC-2026-0002")["affected"][0]
        self.assertEqual(
            entry["database_specific"]["vilna_vex"],
            {
                "status": "not_affected",
                "justification": "vulnerable_code_not_present",
                "impact_statement": "The function is not compiled.",
            },
        )
        self.assertNotIn("withdrawn", by_id(records, "RUSTSEC-2026-0002"))

    def test_mixed_not_affected_is_kept_in_database_specific(self) -> None:
        items = [
            dict(FINDINGS[1], package="beta", version="0.3.0"),
            dict(FINDINGS[1], package="beta-two", version="0.4.0"),
        ]
        statements = """\
[[statement]]
id = "RUSTSEC-2026-0002"
package = "beta"
status = "not_affected"
justification = "component_not_present"

[[statement]]
id = "RUSTSEC-2026-0002"
package = "beta-two"
status = "affected"
action_statement = "Upgrade beta-two."
"""
        code, records, _err = self.export(
            "--vulns", self.findings(items), "--statements", self.statements(statements)
        )
        self.assertEqual(code, 0)
        record = by_id(records, "RUSTSEC-2026-0002")
        self.assertEqual([a["package"]["name"] for a in record["affected"]], ["beta-two"])
        omitted = record["database_specific"]["vilna_not_affected"]
        self.assertEqual(omitted[0]["name"], "beta")
        self.assertEqual(omitted[0]["status"], "not_affected")

    def test_toml_statements_give_the_same_records_as_openvex(self) -> None:
        _c1, from_vex, _e1 = self.export(
            "--vulns", self.findings(), "--vex", self.openvex(), "--include-not-affected"
        )
        _c2, from_toml, _e2 = self.export(
            "--vulns",
            self.findings(),
            "--statements",
            self.statements(),
            "--modified",
            MODIFIED,
            "--include-not-affected",
        )
        self.assertEqual(from_vex, from_toml)

    def test_modified_comes_from_the_openvex_timestamp(self) -> None:
        _code, records, _err = self.export("--vulns", self.findings(), "--vex", self.openvex())
        self.assertEqual(records[0]["modified"], MODIFIED)

    def test_modified_option(self) -> None:
        _code, records, _err = self.export(
            "--vulns", self.findings(), "--modified", "2026-01-02T03:04:05Z"
        )
        self.assertEqual(records[0]["modified"], "2026-01-02T03:04:05Z")

    def test_source_date_epoch_wins(self) -> None:
        with mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": "0"}):
            _code, records, _err = self.export(
                "--vulns", self.findings(), "--modified", "2026-01-02T03:04:05Z"
            )
        self.assertEqual(records[0]["modified"], "1970-01-01T00:00:00Z")

    def test_same_inputs_give_the_same_bytes(self) -> None:
        args = ("--vulns", self.findings(), "--vex", self.openvex())
        _c1, out1, _e1 = self.run_tool(*args)
        _c2, out2, _e2 = self.run_tool(*args)
        self.assertEqual(out1, out2)
        self.assertTrue(out1.isascii())

    def test_scoped_statement_wins(self) -> None:
        items = [dict(FINDINGS[2]), dict(FINDINGS[2], version="2.1")]
        statements = """\
[[statement]]
id = "PYSEC-2026-3"
status = "under_investigation"

[[statement]]
id = "PYSEC-2026-3"
version = "2.1"
status = "affected"
action_statement = "Upgrade gamma."
"""
        code, records, err = self.export(
            "--vulns", self.findings(items), "--statements", self.statements(statements)
        )
        self.assertEqual(code, 0, err)
        statuses = {
            a["versions"][0]: a["database_specific"]["vilna_vex"]["status"]
            for a in by_id(records, "PYSEC-2026-3")["affected"]
        }
        self.assertEqual(statuses, {"2.0": "under_investigation", "2.1": "affected"})

    def test_alias_matches_the_statement(self) -> None:
        statements = """\
[[statement]]
id = "ghsa-AAAA-bbbb-cccc"
status = "under_investigation"
"""
        _code, records, _err = self.export(
            "--vulns", self.findings([FINDINGS[0]]), "--statements", self.statements(statements)
        )
        entry = records[0]["affected"][0]
        self.assertEqual(entry["database_specific"]["vilna_vex"]["status"], "under_investigation")

    def test_finding_without_status_is_a_warning_and_listed(self) -> None:
        statements = """\
[[statement]]
id = "PYSEC-2026-3"
status = "fixed"
"""
        code, records, err = self.export(
            "--vulns", self.findings(), "--statements", self.statements(statements)
        )
        self.assertEqual(code, 0)
        self.assertIn("has no VEX status", err)
        self.assertNotIn("database_specific", by_id(records, "PYSEC-2026-4")["affected"][0])

    def test_unused_statement_is_a_warning(self) -> None:
        statements = (
            STATEMENTS
            + """\
[[statement]]
id = "CVE-2026-9999"
status = "fixed"
"""
        )
        code, _records, err = self.export(
            "--vulns", self.findings(), "--statements", self.statements(statements)
        )
        self.assertEqual(code, 0)
        self.assertIn("was not found", err)

    def test_two_statuses_are_an_error(self) -> None:
        statements = """\
[[statement]]
id = "PYSEC-2026-3"
status = "fixed"

[[statement]]
id = "PYSEC-2026-3"
status = "under_investigation"
"""
        code, out, err = self.run_tool(
            "--vulns", self.findings(), "--statements", self.statements(statements)
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("two statuses", err)

    def test_broken_statement_is_an_error(self) -> None:
        statements = """\
[[statement]]
id = "PYSEC-2026-3"
status = "not_affected"
"""
        code, out, err = self.run_tool(
            "--vulns", self.findings(), "--statements", self.statements(statements)
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("justification", err)

    def test_openvex_with_wrong_context_is_an_error(self) -> None:
        doc = json.loads(Path(self.openvex()).read_text())
        doc["@context"] = "https://example.invalid/vex"
        code, _out, err = self.run_tool(
            "--vulns", self.findings(), "--vex", self.write("v.json", doc)
        )
        self.assertEqual(code, 1)
        self.assertIn("@context", err)

    def test_openvex_that_is_an_array_is_two(self) -> None:
        code, _out, _err = self.run_tool(
            "--vulns", self.findings(), "--vex", self.write("v.json", [])
        )
        self.assertEqual(code, 2)

    def test_purl_with_encoded_name(self) -> None:
        items = [dict(FINDINGS[0], package="Alpha_Lib")]
        doc = {
            "@context": "https://openvex.dev/ns/v0.2.0",
            "statements": [
                {
                    "vulnerability": {"name": "CVE-2026-0001"},
                    "products": [{"@id": "pkg:pypi/alpha-lib@1.0.0"}],
                    "status": "under_investigation",
                }
            ],
        }
        _code, records, _err = self.export(
            "--vulns", self.findings(items), "--vex", self.write("v.json", doc)
        )
        status = records[0]["affected"][0]["database_specific"]["vilna_vex"]["status"]
        self.assertEqual(status, "under_investigation")

    def test_single_finding_object_is_accepted(self) -> None:
        code, records, _err = self.export(
            "--vulns", self.findings(FINDINGS[2]), "--modified", MODIFIED
        )
        self.assertEqual(code, 0)
        self.assertEqual(len(records), 1)

    def test_broken_finding_is_an_error_and_nothing_is_written(self) -> None:
        items = [dict(FINDINGS[0]), {"id": "PYSEC-2026-9", "package": "x"}]
        code, out, err = self.export("--vulns", self.findings(items))
        self.assertEqual(code, 1)
        self.assertEqual(out, [])
        self.assertIn("finding 2", err)

    def test_unknown_ecosystem_is_an_error(self) -> None:
        code, _records, err = self.export(
            "--vulns", self.findings([dict(FINDINGS[0], ecosystem="npm")])
        )
        self.assertEqual(code, 1)
        self.assertIn("npm", err)

    def test_id_that_cannot_be_an_osv_id_is_an_error(self) -> None:
        code, out, err = self.export(
            "--vulns", self.findings([dict(FINDINGS[0], id="MADE-UP-1", aliases=[])])
        )
        self.assertEqual(code, 1)
        self.assertEqual(out, [])
        self.assertIn("OSV id", err)

    def test_alias_with_bad_characters_is_left_out(self) -> None:
        items = [dict(FINDINGS[0], aliases=["CVE-2026-0001", "bad alias"])]
        code, records, err = self.export("--vulns", self.findings(items), "--modified", MODIFIED)
        self.assertEqual(code, 0)
        self.assertEqual(records[0]["aliases"], ["GHSA-aaaa-bbbb-cccc"])
        self.assertIn("alias", err)

    def test_disagreeing_summaries_are_left_out(self) -> None:
        items = [dict(FINDINGS[2]), dict(FINDINGS[2], version="2.1", summary="Different")]
        code, records, err = self.export("--vulns", self.findings(items), "--modified", MODIFIED)
        self.assertEqual(code, 0)
        self.assertNotIn("summary", records[0])
        self.assertIn("summaries disagree", err)
        self.assertEqual([a["versions"] for a in records[0]["affected"]], [["2.0"], ["2.1"]])

    def test_control_and_bidi_characters_are_cleaned(self) -> None:
        items = [dict(FINDINGS[2], summary="a\u202e\x1bb", package="gam\u200bma")]
        _code, out, _err = self.run_tool("--vulns", self.findings(items), "--modified", MODIFIED)
        self.assertNotIn("\u202e", out)
        self.assertNotIn("\u001b", out)
        self.assertNotIn("\u200b", out)

    def test_check_writes_nothing(self) -> None:
        code, out, _err = self.run_tool("--vulns", self.findings(), "--check")
        self.assertEqual(code, 0)
        self.assertEqual(out, "")

    def test_out_dir_writes_one_file_per_record(self) -> None:
        target = self.dir / "osv"
        target.mkdir()
        code, out, err = self.run_tool(
            "--vulns", self.findings(), "--vex", self.openvex(), "--out-dir", str(target)
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertEqual(
            sorted(p.name for p in target.iterdir()),
            ["CVE-2026-0001.json", "PYSEC-2026-3.json", "PYSEC-2026-4.json"],
        )
        record = json.loads((target / "CVE-2026-0001.json").read_text())
        self.assertEqual(record["id"], "CVE-2026-0001")
        code, _out, _err = self.run_tool(
            "--enable", "--validate", str(target / "PYSEC-2026-3.json")
        )
        self.assertEqual(code, 0)

    def test_out_dir_that_is_a_symlink_is_refused(self) -> None:
        real = self.dir / "real"
        real.mkdir()
        link = self.dir / "link"
        link.symlink_to(real)
        code, _out, _err = self.run_tool("--vulns", self.findings(), "--out-dir", str(link))
        self.assertEqual(code, 2)
        self.assertEqual(list(real.iterdir()), [])

    def test_out_dir_file_that_is_a_symlink_is_refused(self) -> None:
        target = self.dir / "osv"
        target.mkdir()
        victim = self.dir / "victim.json"
        victim.write_text("keep")
        (target / "PYSEC-2026-3.json").symlink_to(victim)
        code, _out, _err = self.run_tool(
            "--vulns", self.findings([FINDINGS[2]]), "--out-dir", str(target)
        )
        self.assertEqual(code, 2)
        self.assertEqual(victim.read_text(), "keep")

    def test_missing_out_dir_is_two(self) -> None:
        code, _out, _err = self.run_tool(
            "--vulns", self.findings(), "--out-dir", str(self.dir / "missing")
        )
        self.assertEqual(code, 2)

    def test_errors_do_not_write_out_dir(self) -> None:
        target = self.dir / "osv"
        target.mkdir()
        items = [dict(FINDINGS[0], id="MADE-UP-1", aliases=[])]
        code, _out, _err = self.run_tool("--vulns", self.findings(items), "--out-dir", str(target))
        self.assertEqual(code, 1)
        self.assertEqual(list(target.iterdir()), [])

    def test_empty_list_gives_empty_array(self) -> None:
        code, out, _err = self.run_tool("--vulns", self.findings([]))
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), [])


class HostileInputTests(Base):
    def assert_two(self, path: str, text: str = "") -> str:
        code, out, err = self.run_tool("--vulns", path)
        self.assertEqual(code, 2, err)
        self.assertEqual(out, "")
        if text:
            self.assertIn(text, err)
        return err

    def test_symlink_is_refused(self) -> None:
        real = self.findings()
        link = self.dir / "link.json"
        link.symlink_to(real)
        self.assert_two(str(link), "symbolic link")

    def test_fifo_is_refused_without_hanging(self) -> None:
        fifo = self.dir / "fifo.json"
        os.mkfifo(fifo)
        self.assert_two(str(fifo), "not a regular file")

    def test_socket_is_refused(self) -> None:
        path = self.dir / "sock"
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(path))
        self.assert_two(str(path), "cannot read")

    def test_device_is_refused(self) -> None:
        self.assert_two("/dev/zero", "not a regular file")

    def test_directory_is_refused(self) -> None:
        self.assert_two(str(self.dir), "directory")

    def test_missing_file_is_two(self) -> None:
        self.assert_two(str(self.dir / "missing.json"), "cannot read")

    def test_invalid_utf8_is_two(self) -> None:
        self.assert_two(self.write("bad.json", b"[\xff]"), "not UTF-8")

    def test_nul_byte_is_two(self) -> None:
        self.assert_two(self.write("nul.json", b"[]\x00"), "NUL")

    def test_duplicate_keys_are_two(self) -> None:
        data = '[{"id": "PYSEC-1", "id": "PYSEC-2", "package": "a"}]'
        self.assert_two(self.write("dup.json", data), "duplicate JSON key")

    def test_nan_and_infinity_are_two(self) -> None:
        for constant in ("NaN", "Infinity", "-Infinity"):
            self.assert_two(self.write("c.json", '[{"id": ' + constant + "}]"), "not allowed")

    def test_deep_json_is_two(self) -> None:
        self.assert_two(self.write("deep.json", "[" * 200 + "]" * 200), "nested deeper")

    def test_too_many_values_are_two(self) -> None:
        with mock.patch.object(oe, "MAX_JSON_NODES", 10):
            self.assert_two(self.findings(), "more than 10 values")

    def test_file_over_the_size_limit_is_two(self) -> None:
        with mock.patch.object(oe, "MAX_VULNS_BYTES", 10):
            self.assert_two(self.findings(), "larger than")

    def test_broken_json_is_two(self) -> None:
        self.assert_two(self.write("broken.json", "[{"), "not valid JSON")

    def test_broken_toml_is_two(self) -> None:
        code, _out, err = self.run_tool(
            "--vulns", self.findings(), "--statements", self.statements("[[statement")
        )
        self.assertEqual(code, 2)
        self.assertIn("TOML", err)

    def test_hostile_vex_file_is_two(self) -> None:
        link = self.dir / "vex-link.json"
        link.symlink_to(self.openvex())
        code, _out, err = self.run_tool("--vulns", self.findings(), "--vex", str(link))
        self.assertEqual(code, 2)
        self.assertIn("symbolic link", err)

    def test_bom_is_accepted(self) -> None:
        path = self.write("bom.json", b"\xef\xbb\xbf" + json.dumps(FINDINGS).encode())
        code, _out, _err = self.run_tool("--vulns", path)
        self.assertEqual(code, 0)


GOOD = {
    "schema_version": "1.6.0",
    "id": "CVE-2026-0001",
    "modified": "2026-12-25T10:00:00.123Z",
    "published": "2026-12-01T00:00:00Z",
    "aliases": ["GHSA-aaaa-bbbb-cccc"],
    "related": ["CVE-2026-0002"],
    "upstream": ["PYSEC-2026-3"],
    "summary": "Example",
    "details": "Longer example",
    "severity": [
        {"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"},
        {"type": "CVSS_V2", "score": "AV:N/AC:L/Au:N/C:P/I:P/A:P"},
        {
            "type": "CVSS_V4",
            "score": "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N",
        },
    ],
    "affected": [
        {
            "package": {"ecosystem": "PyPI", "name": "alpha-lib", "purl": "pkg:pypi/alpha-lib"},
            "ranges": [
                {
                    "type": "ECOSYSTEM",
                    "events": [{"introduced": "0"}, {"fixed": "1.0.2"}],
                },
                {
                    "type": "GIT",
                    "repo": "https://example.invalid/alpha-lib",
                    "events": [{"introduced": "0"}, {"fixed": "a" * 40}],
                },
                {"type": "SEMVER", "events": [{"introduced": "1.0.0"}, {"last_affected": "1.0.1"}]},
            ],
            "versions": ["1.0.0", "1.0.1"],
            "ecosystem_specific": {},
            "database_specific": {"vilna_vex": {"status": "affected"}},
        }
    ],
    "references": [{"type": "ADVISORY", "url": "https://example.invalid/advisory"}],
    "credits": [
        {"name": "Example Finder", "contact": ["mailto:finder@example.invalid"], "type": "FINDER"}
    ],
    "database_specific": {},
}


class ValidatorTests(Base):
    def errors(self, record: object) -> list[str]:
        errors, _warnings, _count = oe.validate_osv(record, "t")
        return errors

    def warnings(self, record: object) -> list[str]:
        _errors, warnings, _count = oe.validate_osv(record, "t")
        return warnings

    def changed(self, **changes: object) -> dict:
        record = json.loads(json.dumps(GOOD))
        for key, value in changes.items():
            if value is None:
                record.pop(key, None)
            else:
                record[key] = value
        return record

    def test_good_record_has_no_errors(self) -> None:
        self.assertEqual(self.errors(GOOD), [])
        self.assertEqual(self.warnings(GOOD), [])

    def test_minimal_record(self) -> None:
        self.assertEqual(
            self.errors({"schema_version": "1.6.0", "id": "OSV-2026-1", "modified": MODIFIED}), []
        )

    def test_required_fields(self) -> None:
        for key in ("schema_version", "id", "modified"):
            errors = self.errors(self.changed(**{key: None}))
            self.assertTrue(any(key in e for e in errors), (key, errors))

    def test_record_must_be_an_object(self) -> None:
        self.assertTrue(self.errors(["x"]))
        self.assertTrue(self.errors(3))

    def test_id_rules(self) -> None:
        for bad in ("", "CVE 2026", "CVE-2026/1", "MADEUP-1", 5, "x"):
            self.assertTrue(self.errors(self.changed(id=bad)), bad)
        for good in ("CVE-2026-0001", "GHSA-aaaa-bbbb-cccc", "x_VILNA-1", "RUSTSEC-2026-0001"):
            self.assertEqual(self.errors(self.changed(id=good)), [], good)

    def test_timestamps(self) -> None:
        for bad in (
            "2026-12-25",
            "2026-12-25T10:00:00",
            "2026-12-25T10:00:00+00:00",
            "2026-13-01T00:00:00Z",
            "2026-02-30T00:00:00Z",
            "2026-12-25t10:00:00Z",
            12,
        ):
            self.assertTrue(self.errors(self.changed(modified=bad)), bad)
        self.assertEqual(self.errors(self.changed(modified="2024-02-29T23:59:59Z")), [])

    def test_published_and_withdrawn(self) -> None:
        self.assertTrue(self.errors(self.changed(withdrawn="soon")))
        self.assertEqual(self.errors(self.changed(withdrawn=MODIFIED)), [])
        self.assertTrue(self.errors(self.changed(published=1)))

    def test_schema_version(self) -> None:
        for bad in ("v1.6.0", "1.6", 1.6, "01.6.0"):
            self.assertTrue(self.errors(self.changed(schema_version=bad)), bad)
        self.assertTrue(self.warnings(self.changed(schema_version="2.0.0")))

    def test_alias_lists(self) -> None:
        self.assertTrue(self.errors(self.changed(aliases="CVE-1")))
        self.assertTrue(self.errors(self.changed(related=["bad id"])))
        self.assertTrue(self.errors(self.changed(upstream=[1])))
        self.assertEqual(self.errors(self.changed(aliases=None)), [])
        self.assertTrue(self.warnings(self.changed(aliases=["GHSA-a", "GHSA-a"])))

    def test_summary_and_details_types(self) -> None:
        self.assertTrue(self.errors(self.changed(summary=1)))
        self.assertTrue(self.errors(self.changed(details=[])))

    def test_severity(self) -> None:
        self.assertTrue(self.errors(self.changed(severity={"type": "CVSS_V3"})))
        self.assertTrue(self.errors(self.changed(severity=[{"type": "CVSS_V9", "score": "x"}])))
        self.assertTrue(self.errors(self.changed(severity=[{"type": "CVSS_V3", "score": "AV:N"}])))
        self.assertTrue(
            self.errors(self.changed(severity=[{"type": "CVSS_V4", "score": "CVSS:4.0/AV:N"}]))
        )
        self.assertTrue(self.errors(self.changed(severity=[{"type": "CVSS_V3"}])))
        self.assertTrue(
            self.errors(
                self.changed(severity=[{"type": "CVSS_V2", "score": "AV:N", "source": "ME"}])
            )
        )
        self.assertEqual(
            self.errors(self.changed(severity=[{"type": "Ubuntu", "score": "high"}])), []
        )
        self.assertTrue(self.errors(self.changed(severity=[{"type": "Ubuntu", "score": "bad"}])))

    def test_affected_severity_conflicts_with_top_level(self) -> None:
        record = self.changed()
        record["affected"][0]["severity"] = [
            {"type": "CVSS_V2", "score": "AV:N/AC:L/Au:N/C:P/I:P/A:P"}
        ]
        self.assertTrue(self.errors(record))
        record.pop("severity")
        self.assertEqual(self.errors(record), [])

    def test_affected_structure(self) -> None:
        self.assertTrue(self.errors(self.changed(affected={})))
        self.assertTrue(self.errors(self.changed(affected=["x"])))
        self.assertTrue(self.errors(self.changed(affected=[{}])))
        self.assertTrue(self.errors(self.changed(affected=[{"package": {"name": "a"}}])))
        self.assertTrue(self.errors(self.changed(affected=[{"package": {"ecosystem": "PyPI"}}])))
        self.assertTrue(
            self.errors(
                self.changed(
                    affected=[{"package": {"ecosystem": "PyPI", "name": "a", "purl": "a"}}]
                )
            )
        )
        self.assertTrue(
            self.warnings(self.changed(affected=[{"package": {"ecosystem": "Nope", "name": "a"}}]))
        )
        self.assertEqual(
            self.errors(
                self.changed(affected=[{"package": {"ecosystem": "Debian:11", "name": "a"}}])
            ),
            [],
        )

    def test_versions(self) -> None:
        record = self.changed()
        record["affected"][0]["versions"] = "1.0"
        self.assertTrue(self.errors(record))
        record["affected"][0]["versions"] = [1]
        self.assertTrue(self.errors(record))

    def test_ranges(self) -> None:
        def with_range(rng: object) -> list[str]:
            record = self.changed()
            record["affected"][0]["ranges"] = [rng]
            return self.errors(record)

        self.assertTrue(with_range({"events": [{"introduced": "0"}]}))
        self.assertTrue(with_range({"type": "OTHER", "events": [{"introduced": "0"}]}))
        self.assertTrue(with_range({"type": "ECOSYSTEM", "events": []}))
        self.assertTrue(with_range({"type": "ECOSYSTEM", "events": [{"fixed": "1"}]}))
        self.assertTrue(
            with_range({"type": "ECOSYSTEM", "events": [{"introduced": "0", "fixed": "1"}]})
        )
        self.assertTrue(with_range({"type": "ECOSYSTEM", "events": [{"started": "0"}]}))
        self.assertTrue(with_range({"type": "ECOSYSTEM", "events": [{"introduced": 0}]}))
        self.assertTrue(
            with_range(
                {
                    "type": "ECOSYSTEM",
                    "events": [{"introduced": "0"}, {"fixed": "1"}, {"last_affected": "2"}],
                }
            )
        )
        self.assertTrue(with_range({"type": "GIT", "events": [{"introduced": "0"}]}))
        self.assertTrue(
            with_range(
                {
                    "type": "GIT",
                    "repo": "https://example.invalid/r",
                    "events": [{"introduced": "abc"}],
                }
            )
        )
        self.assertTrue(
            with_range(
                {"type": "GIT", "repo": "javascript:alert(1)", "events": [{"introduced": "0"}]}
            )
        )
        self.assertEqual(
            with_range(
                {"type": "GIT", "repo": "git://example.invalid/r", "events": [{"introduced": "0"}]}
            ),
            [],
        )
        self.assertTrue(
            with_range({"type": "SEMVER", "events": [{"introduced": "0"}], "database_specific": 1})
        )

    def test_references(self) -> None:
        for bad in (
            [{"type": "LINK", "url": "https://example.invalid"}],
            [{"type": "WEB"}],
            [{"type": "WEB", "url": "javascript:alert(1)"}],
            [{"type": "WEB", "url": "file:///etc/passwd"}],
            [{"type": "WEB", "url": "data:text/html,hi"}],
            [{"type": "WEB", "url": "https://"}],
            [{"type": "WEB", "url": "https://example.invalid/a b"}],
            [{"type": "WEB", "url": "https://example.invalid/\u202e"}],
            ["https://example.invalid"],
        ):
            self.assertTrue(self.errors(self.changed(references=bad)), bad)
        for kind in oe.REFERENCE_TYPES:
            self.assertEqual(
                self.errors(
                    self.changed(references=[{"type": kind, "url": "http://example.invalid"}])
                ),
                [],
            )

    def test_credits(self) -> None:
        self.assertTrue(self.errors(self.changed(credits=[{"type": "FINDER"}])))
        self.assertTrue(self.errors(self.changed(credits=[{"name": "A", "type": "AUTHOR"}])))
        self.assertTrue(self.errors(self.changed(credits=[{"name": "A", "contact": "a@b"}])))
        self.assertTrue(
            self.errors(self.changed(credits=[{"name": "A", "contact": ["javascript:x"]}]))
        )
        self.assertEqual(self.errors(self.changed(credits=[{"name": "A"}])), [])

    def test_database_specific_must_be_an_object(self) -> None:
        self.assertTrue(self.errors(self.changed(database_specific=[])))

    def test_unknown_field_is_a_warning(self) -> None:
        self.assertEqual(self.errors(self.changed(extra=1)), [])
        self.assertTrue(self.warnings(self.changed(extra=1)))

    def test_repeated_id_in_an_array(self) -> None:
        errors = self.errors([GOOD, GOOD])
        self.assertTrue(any("repeated" in e for e in errors))

    def test_validate_command(self) -> None:
        path = self.write("good.json", [GOOD])
        code, out, err = self.run_tool("--validate", path)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        bad = self.write("bad.json", self.changed(modified="never"))
        code, _out, err = self.run_tool("--validate", bad)
        self.assertEqual(code, 1)
        self.assertIn("modified", err)

    def test_validate_with_export_options_is_two(self) -> None:
        code, _out, _err = self.run_tool(
            "--validate", self.write("g.json", GOOD), "--vulns", self.findings()
        )
        self.assertEqual(code, 2)

    def test_validate_hostile_file_is_two(self) -> None:
        code, _out, _err = self.run_tool(
            "--validate", self.write("d.json", '{"id": "CVE-1", "id": "CVE-2"}')
        )
        self.assertEqual(code, 2)

    def test_exported_records_pass_validation(self) -> None:
        _code, records, _err = self.export(
            "--vulns", self.findings(), "--vex", self.openvex(), "--include-not-affected"
        )
        self.assertEqual(len(records), 4)
        self.assertEqual(self.errors(records), [])

    def test_exported_records_are_read_by_vuln_match_shape(self) -> None:
        _code, records, _err = self.export("--vulns", self.findings(), "--modified", MODIFIED)
        for record in records:
            for entry in record["affected"]:
                self.assertIn(entry["package"]["ecosystem"], ("PyPI", "crates.io"))


if __name__ == "__main__":
    unittest.main()
