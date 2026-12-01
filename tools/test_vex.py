#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/vex.py (OpenVEX from vuln_match JSON and a manual status file).

Every finding and status in here is made up: the identifiers, packages and texts are
invented for the tests. Nothing is read from the network.

Run: python3 tools/test_vex.py
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import vex  # noqa: E402  (after sys.path.insert above)

CREATED = "2026-11-30T10:00:00Z"

# The example from the docstring of tools/vex.py, used as the sample status file.
EXAMPLE_TOML = """\
author = "Vilna OS project"
role = "document creator"

[[statement]]
id = "CVE-2026-0001"
status = "not_affected"
justification = "vulnerable_code_not_present"
impact_statement = "The function is not compiled into the image."

[[statement]]
id = "GHSA-xxxx-yyyy-zzzz"
status = "affected"
action_statement = "Upgrade foo to 1.2.4 or later."

[[statement]]
id = "CVE-2026-0002"
status = "fixed"

[[statement]]
id = "CVE-2026-0003"
status = "under_investigation"
"""

EXAMPLE_MATCHES = [
    {
        "ecosystem": "pypi",
        "package": "foo",
        "version": "1.2.3",
        "id": "GHSA-aaaa-bbbb-cccc",
        "aliases": ["CVE-2026-0001"],
        "fixed_in": [],
        "summary": "A made-up flaw in foo.",
    },
    {
        "ecosystem": "pypi",
        "package": "foo",
        "version": "1.2.3",
        "id": "GHSA-xxxx-yyyy-zzzz",
        "aliases": ["CVE-2026-0099"],
        "fixed_in": ["1.2.4"],
        "summary": "Another made-up flaw in foo.",
    },
    {
        "ecosystem": "cargo",
        "package": "bar",
        "version": "0.3.0",
        "id": "RUSTSEC-2026-0002",
        "aliases": ["CVE-2026-0002"],
        "fixed_in": ["0.3.1"],
        "summary": "A made-up flaw in bar.",
    },
    {
        "ecosystem": "pypi",
        "package": "baz",
        "version": "2.0.0",
        "id": "PYSEC-2026-0003",
        "aliases": ["CVE-2026-0003"],
        "fixed_in": [],
        "summary": "A made-up flaw in baz.",
    },
]


def finding(
    ident: str,
    package: str = "foo",
    version: str = "1.0.0",
    ecosystem: str = "pypi",
    aliases: list[str] | None = None,
    summary: str = "",
) -> dict:
    return {
        "ecosystem": ecosystem,
        "package": package,
        "version": version,
        "id": ident,
        "aliases": aliases or [],
        "fixed_in": [],
        "summary": summary,
    }


def statement(
    ident: str,
    status: str,
    *,
    justification: str = "",
    action: str = "",
    impact: str = "",
    notes: str = "",
    package: str = "",
    ecosystem: str = "",
    version: str = "",
) -> str:
    lines = [f'id = "{ident}"', f'status = "{status}"']
    if justification:
        lines.append(f'justification = "{justification}"')
    if action:
        lines.append(f'action_statement = "{action}"')
    if impact:
        lines.append(f'impact_statement = "{impact}"')
    if notes:
        lines.append(f'status_notes = "{notes}"')
    if package:
        lines.append(f'package = "{package}"')
    if ecosystem:
        lines.append(f'ecosystem = "{ecosystem}"')
    if version:
        lines.append(f'version = "{version}"')
    return "[[statement]]\n" + "\n".join(lines) + "\n"


def toml_of(*blocks: str, author: str | None = "Vilna OS project", role: str | None = None) -> str:
    head: list[str] = []
    if author is not None:
        head.append(f'author = "{author}"')
    if role is not None:
        head.append(f'role = "{role}"')
    return "\n".join(head + [""] + list(blocks))


def run_main(argv: list[str], env: dict[str, str] | None = None) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    patched = {"SOURCE_DATE_EPOCH": ""} | (env or {})
    with (
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
        mock.patch.object(socket, "socket", side_effect=AssertionError("network used")),
        mock.patch.object(os, "environ", patched),
    ):
        code = vex.main(argv)
    return code, out.getvalue(), err.getvalue()


def write(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return root


class Workspace(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.matches = self.dir / "findings.json"
        self.statements = self.dir / "vex-statements.toml"

    def put_matches(self, data: object) -> Path:
        self.matches.write_text(json.dumps(data), encoding="utf-8")
        return self.matches

    def put_statements(self, text: str) -> Path:
        self.statements.write_text(text, encoding="utf-8")
        return self.statements

    def run_vex(self, *extra: str, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        argv = [
            "--matches",
            str(self.matches),
            "--statements",
            str(self.statements),
            "--created",
            CREATED,
            *extra,
        ]
        return run_main(argv, env=env)

    def document(self, *extra: str) -> dict:
        code, out, err = self.run_vex(*extra)
        self.assertEqual(code, 0, err)
        self.assertTrue(out, err)
        return json.loads(out)


class ParseMatchesTests(Workspace):
    def test_a_vuln_match_object_is_read(self) -> None:
        self.put_matches([finding("CVE-2026-1", aliases=["GHSA-aaaa"])])
        problems: list[vex.Problem] = []
        loaded = vex.load_matches(str(self.matches), problems)
        self.assertEqual(problems, [])
        assert loaded is not None
        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0].ident, "CVE-2026-1")
        self.assertEqual(loaded[0].aliases, ("GHSA-aaaa",))
        self.assertEqual(loaded[0].ecosystem, "pypi")

    def test_a_file_that_is_not_an_array_is_unusable(self) -> None:
        self.put_matches({"id": "CVE-2026-1"})
        problems: list[vex.Problem] = []
        self.assertIsNone(vex.load_matches(str(self.matches), problems))
        self.assertIn("must be a JSON array", str(problems[0]))

    def test_a_finding_without_an_id_is_an_error(self) -> None:
        self.put_matches([{"package": "foo", "ecosystem": "pypi", "version": "1"}])
        problems: list[vex.Problem] = []
        loaded = vex.load_matches(str(self.matches), problems)
        self.assertEqual(loaded, [])
        self.assertIn("finding 1: no id", str(problems[0]))

    def test_a_finding_without_a_package_is_an_error(self) -> None:
        self.put_matches([{"id": "CVE-1", "ecosystem": "pypi", "version": "1"}])
        problems: list[vex.Problem] = []
        vex.load_matches(str(self.matches), problems)
        self.assertIn("finding 1: no package", str(problems[0]))

    def test_an_unknown_ecosystem_is_an_error(self) -> None:
        self.put_matches([finding("CVE-1", ecosystem="npm")])
        problems: list[vex.Problem] = []
        vex.load_matches(str(self.matches), problems)
        self.assertIn("not pypi or cargo", str(problems[0]))

    def test_ecosystem_case_is_ignored(self) -> None:
        self.put_matches([finding("CVE-1", ecosystem="PyPI")])
        problems: list[vex.Problem] = []
        loaded = vex.load_matches(str(self.matches), problems)
        self.assertEqual(problems, [])
        assert loaded is not None
        self.assertEqual(loaded[0].ecosystem, "pypi")

    def test_a_broken_finding_does_not_stop_the_others(self) -> None:
        self.put_matches(["not an object", finding("CVE-1")])
        problems: list[vex.Problem] = []
        loaded = vex.load_matches(str(self.matches), problems)
        assert loaded is not None
        self.assertEqual([m.ident for m in loaded], ["CVE-1"])
        self.assertIn("finding 1: not an object", str(problems[0]))

    def test_control_characters_are_stripped(self) -> None:
        self.put_matches([finding("CVE-1\n", package="foo\x07", summary="beep\x07")])
        problems: list[vex.Problem] = []
        loaded = vex.load_matches(str(self.matches), problems)
        assert loaded is not None
        self.assertEqual(loaded[0].ident, "CVE-1?")
        self.assertEqual(loaded[0].package, "foo?")
        self.assertEqual(loaded[0].summary, "beep?")


class ParseStatementsTests(Workspace):
    def test_the_example_file_is_accepted(self) -> None:
        self.put_statements(EXAMPLE_TOML)
        problems: list[vex.Problem] = []
        loaded = vex.load_statements(str(self.statements), problems, required=True)
        self.assertEqual(problems, [])
        assert loaded is not None
        meta, statuses = loaded
        self.assertEqual(meta.author, "Vilna OS project")
        self.assertEqual(meta.role, "document creator")
        self.assertEqual(
            [s.ident for s in statuses],
            [
                "CVE-2026-0001",
                "GHSA-xxxx-yyyy-zzzz",
                "CVE-2026-0002",
                "CVE-2026-0003",
            ],
        )
        self.assertEqual(statuses[0].status, "not_affected")
        self.assertEqual(statuses[0].justification, "vulnerable_code_not_present")
        self.assertEqual(statuses[1].action_statement, "Upgrade foo to 1.2.4 or later.")

    def test_a_single_table_is_accepted(self) -> None:
        self.put_statements(statement("CVE-1", "fixed").replace("[[statement]]", "[statement]"))
        problems: list[vex.Problem] = []
        loaded = vex.load_statements(str(self.statements), problems, required=True)
        self.assertEqual(problems, [])
        assert loaded is not None
        self.assertEqual(loaded[1][0].ident, "CVE-1")

    def test_not_affected_without_justification_is_an_error(self) -> None:
        self.put_statements(toml_of(statement("CVE-1", "not_affected")))
        problems: list[vex.Problem] = []
        loaded = vex.load_statements(str(self.statements), problems, required=True)
        assert loaded is not None
        self.assertEqual(loaded[1], [])
        self.assertIn("not_affected requires a justification", str(problems[0]))

    def test_an_unknown_justification_is_an_error(self) -> None:
        self.put_statements(
            toml_of(statement("CVE-1", "not_affected", justification="we_looked_at_it"))
        )
        problems: list[vex.Problem] = []
        vex.load_statements(str(self.statements), problems, required=True)
        self.assertIn("justification 'we_looked_at_it' is not one of", str(problems[0]))

    def test_affected_without_an_action_is_an_error(self) -> None:
        self.put_statements(toml_of(statement("CVE-1", "affected")))
        problems: list[vex.Problem] = []
        vex.load_statements(str(self.statements), problems, required=True)
        self.assertIn("affected requires an action_statement", str(problems[0]))

    def test_justification_on_fixed_is_an_error(self) -> None:
        self.put_statements(
            toml_of(
                statement(
                    "CVE-1",
                    "fixed",
                    justification="component_not_present",
                )
            )
        )
        problems: list[vex.Problem] = []
        vex.load_statements(str(self.statements), problems, required=True)
        self.assertIn("justification is only valid when status is not_affected", str(problems[0]))

    def test_action_on_fixed_is_an_error(self) -> None:
        self.put_statements(toml_of(statement("CVE-1", "fixed", action="upgrade")))
        problems: list[vex.Problem] = []
        vex.load_statements(str(self.statements), problems, required=True)
        self.assertIn("action_statement is only valid when status is affected", str(problems[0]))

    def test_an_unknown_status_is_an_error(self) -> None:
        self.put_statements(toml_of(statement("CVE-1", "ignored")))
        problems: list[vex.Problem] = []
        vex.load_statements(str(self.statements), problems, required=True)
        self.assertIn("status 'ignored' is not one of", str(problems[0]))

    def test_a_statement_without_an_id_is_an_error(self) -> None:
        self.put_statements('[[statement]]\nstatus = "fixed"\n')
        problems: list[vex.Problem] = []
        vex.load_statements(str(self.statements), problems, required=True)
        self.assertIn("statement 1: no id", str(problems[0]))

    def test_a_missing_required_file_is_unusable(self) -> None:
        problems: list[vex.Problem] = []
        self.assertIsNone(vex.load_statements(str(self.dir / "nope.toml"), problems, required=True))
        self.assertIn("cannot read", str(problems[0]))

    def test_a_missing_default_file_is_a_warning(self) -> None:
        problems: list[vex.Problem] = []
        loaded = vex.load_statements(str(self.dir / "nope.toml"), problems, required=False)
        self.assertEqual(loaded, (vex.Meta(), []))
        self.assertTrue(problems[0].warning)
        self.assertIn("not found, no statuses applied", str(problems[0]))

    def test_broken_toml_is_unusable(self) -> None:
        self.put_statements("author = [\n")
        problems: list[vex.Problem] = []
        self.assertIsNone(vex.load_statements(str(self.statements), problems, required=True))
        self.assertIn("cannot read", str(problems[0]))

    def test_all_five_justifications_are_accepted(self) -> None:
        blocks = [
            statement(f"CVE-{i}", "not_affected", justification=justification)
            for i, justification in enumerate(vex.JUSTIFICATIONS, 1)
        ]
        self.put_statements(toml_of(*blocks))
        problems: list[vex.Problem] = []
        loaded = vex.load_statements(str(self.statements), problems, required=True)
        self.assertEqual(problems, [])
        assert loaded is not None
        self.assertEqual(len(loaded[1]), 5)


class BuildDocumentTests(Workspace):
    def setUp(self) -> None:
        super().setUp()
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)

    def test_all_four_statuses_are_written(self) -> None:
        doc = self.document()
        self.assertEqual(doc["@context"], "https://openvex.dev/ns/v0.2.0")
        self.assertTrue(doc["@id"].startswith("https://vilnaos.com/vex/vilna-"))
        self.assertEqual(doc["author"], "Vilna OS project")
        self.assertEqual(doc["role"], "document creator")
        self.assertEqual(doc["timestamp"], CREATED)
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["tooling"], vex.TOOLING)
        statuses = [s["status"] for s in doc["statements"]]
        self.assertEqual(set(statuses), set(vex.STATUSES))
        by_name = {s["vulnerability"]["name"]: s for s in doc["statements"]}
        self.assertEqual(by_name["CVE-2026-0001"]["justification"], "vulnerable_code_not_present")
        self.assertEqual(
            by_name["CVE-2026-0001"]["impact_statement"],
            "The function is not compiled into the image.",
        )
        self.assertEqual(
            by_name["CVE-2026-0099"]["action_statement"],
            "Upgrade foo to 1.2.4 or later.",
        )
        self.assertEqual(
            by_name["CVE-2026-0099"]["vulnerability"]["aliases"], ["GHSA-xxxx-yyyy-zzzz"]
        )
        self.assertNotIn("justification", by_name["CVE-2026-0002"])
        self.assertNotIn("action_statement", by_name["CVE-2026-0002"])

    def test_the_cve_is_preferred_as_the_name(self) -> None:
        doc = self.document()
        names = [s["vulnerability"]["name"] for s in doc["statements"]]
        self.assertIn("CVE-2026-0001", names)
        self.assertIn("CVE-2026-0002", names)
        self.assertIn("CVE-2026-0003", names)
        by_name = {s["vulnerability"]["name"]: s for s in doc["statements"]}
        self.assertEqual(
            by_name["CVE-2026-0001"]["vulnerability"]["aliases"], ["GHSA-aaaa-bbbb-cccc"]
        )

    def test_products_are_purls(self) -> None:
        doc = self.document()
        by_name = {s["vulnerability"]["name"]: s for s in doc["statements"]}
        self.assertEqual(by_name["CVE-2026-0001"]["products"], [{"@id": "pkg:pypi/foo@1.2.3"}])
        self.assertEqual(by_name["CVE-2026-0002"]["products"], [{"@id": "pkg:cargo/bar@0.3.0"}])

    def test_one_statement_collects_every_package_of_the_same_status(self) -> None:
        self.put_matches(
            [
                finding("CVE-1", package="foo", version="1.0"),
                finding("CVE-1", package="bar", version="2.0", ecosystem="cargo"),
            ]
        )
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        doc = self.document()
        self.assertEqual(len(doc["statements"]), 1)
        self.assertEqual(
            [p["@id"] for p in doc["statements"][0]["products"]],
            ["pkg:cargo/bar@2.0", "pkg:pypi/foo@1.0"],
        )

    def test_a_scoped_statement_wins_over_a_general_one(self) -> None:
        self.put_matches(
            [
                finding("CVE-1", package="foo"),
                finding("CVE-1", package="bar"),
            ]
        )
        self.put_statements(
            toml_of(
                statement("CVE-1", "fixed"),
                statement(
                    "CVE-1",
                    "affected",
                    action="Upgrade foo.",
                    package="foo",
                    ecosystem="pypi",
                ),
            )
        )
        doc = self.document()
        by_status = {s["status"]: s for s in doc["statements"]}
        self.assertEqual(
            [p["@id"] for p in by_status["affected"]["products"]], ["pkg:pypi/foo@1.0.0"]
        )
        self.assertEqual([p["@id"] for p in by_status["fixed"]["products"]], ["pkg:pypi/bar@1.0.0"])

    def test_an_alias_matches_the_statement(self) -> None:
        self.put_matches([finding("GHSA-aaaa-bbbb-cccc", aliases=["CVE-2026-0001"])])
        self.put_statements(
            toml_of(
                statement(
                    "cve-2026-0001",
                    "not_affected",
                    justification="component_not_present",
                )
            )
        )
        doc = self.document()
        self.assertEqual(doc["statements"][0]["status"], "not_affected")
        self.assertEqual(doc["statements"][0]["vulnerability"]["name"], "CVE-2026-0001")

    def test_statements_are_sorted(self) -> None:
        self.put_matches([finding("CVE-2026-0002"), finding("CVE-2026-0001", package="zzz")])
        self.put_statements(
            toml_of(statement("CVE-2026-0002", "fixed"), statement("CVE-2026-0001", "fixed"))
        )
        doc = self.document()
        self.assertEqual(
            [s["vulnerability"]["name"] for s in doc["statements"]],
            ["CVE-2026-0001", "CVE-2026-0002"],
        )

    def test_duplicate_findings_make_one_product(self) -> None:
        self.put_matches([finding("CVE-1"), finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        doc = self.document()
        self.assertEqual(doc["statements"][0]["products"], [{"@id": "pkg:pypi/foo@1.0.0"}])

    def test_the_summary_becomes_the_description(self) -> None:
        self.put_matches([finding("CVE-1", summary="A made-up flaw.")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        doc = self.document()
        self.assertEqual(doc["statements"][0]["vulnerability"]["description"], "A made-up flaw.")

    def test_disagreeing_summaries_are_omitted(self) -> None:
        self.put_matches(
            [
                finding("CVE-1", package="foo", summary="One."),
                finding("CVE-1", package="bar", summary="Two."),
            ]
        )
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        doc = self.document()
        self.assertNotIn("description", doc["statements"][0]["vulnerability"])

    def test_special_characters_in_a_name_are_encoded(self) -> None:
        self.put_matches([finding("CVE-1", package="foo@bar", version="1.0+local")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        doc = self.document()
        self.assertEqual(
            doc["statements"][0]["products"][0]["@id"],
            "pkg:pypi/foo%40bar@1.0%2Blocal",
        )

    def test_empty_findings_give_an_empty_document(self) -> None:
        self.put_matches([])
        self.put_statements(EXAMPLE_TOML)
        doc = self.document()
        self.assertEqual(doc["statements"], [])
        self.assertEqual(doc["@context"], "https://openvex.dev/ns/v0.2.0")

    def test_unicode_is_escaped(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(
            toml_of(
                statement(
                    "CVE-1",
                    "affected",
                    action="Оновіть foo.",
                )
            )
        )
        _code, out, err = self.run_vex()
        self.assertIn("\\u", out, err)
        self.assertNotIn("Оновіть", out)
        self.assertEqual(json.loads(out)["statements"][0]["action_statement"], "Оновіть foo.")

    def test_the_document_is_valid_openvex(self) -> None:
        doc = self.document()
        self.assertEqual(vex.validate_document(doc), [])


class CoverageTests(Workspace):
    def test_a_missing_status_is_a_warning(self) -> None:
        self.put_matches([finding("CVE-1"), finding("CVE-2")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        self.assertIn("CVE-2 has no status", err)
        self.assertIn("warning:", err)
        doc = json.loads(out)
        self.assertEqual([s["vulnerability"]["name"] for s in doc["statements"]], ["CVE-1"])
        self.assertIn("1 identifiers without status", err)

    def test_a_missing_status_is_not_invented(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements('author = "Vilna OS project"\n')
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["statements"], [])
        self.assertNotIn("under_investigation", out)

    def test_an_unused_statement_is_a_warning(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "fixed"), statement("CVE-9", "fixed")))
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        self.assertIn("CVE-9 has a status but was not found", err)
        self.assertEqual(len(json.loads(out)["statements"]), 1)

    def test_two_statuses_for_the_same_finding_are_an_error(self) -> None:
        self.put_matches([finding("GHSA-aaaa", aliases=["CVE-1"])])
        self.put_statements(
            toml_of(
                statement("GHSA-aaaa", "fixed"),
                statement("CVE-1", "under_investigation"),
            )
        )
        code, out, err = self.run_vex()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("has two statuses", err)

    def test_two_identical_statuses_are_not_a_conflict(self) -> None:
        self.put_matches([finding("GHSA-aaaa", aliases=["CVE-1"])])
        self.put_statements(toml_of(statement("GHSA-aaaa", "fixed"), statement("CVE-1", "fixed")))
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)["statements"]), 1)

    def test_a_broken_statement_is_an_error_and_nothing_is_written(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "not_affected")))
        code, out, err = self.run_vex()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not_affected requires a justification", err)


class DeterminismTests(Workspace):
    def test_the_same_inputs_give_the_same_bytes(self) -> None:
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)
        first = self.run_vex()
        second = self.run_vex()
        self.assertEqual(first, second)
        self.assertEqual(first[0], 0)

    def test_the_id_does_not_depend_on_the_timestamp(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        _, out_a, _ = self.run_vex()
        _, out_b, _ = run_main(
            [
                "--matches",
                str(self.matches),
                "--statements",
                str(self.statements),
                "--created",
                "2026-01-01T00:00:00Z",
            ]
        )
        a, b = json.loads(out_a), json.loads(out_b)
        self.assertEqual(a["@id"], b["@id"])
        self.assertNotEqual(a["timestamp"], b["timestamp"])

    def test_source_date_epoch_wins_over_created(self) -> None:
        self.put_matches([])
        self.put_statements('author = "Vilna OS project"\n')
        code, out, err = self.run_vex(env={"SOURCE_DATE_EPOCH": "86400"})
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["timestamp"], "1970-01-02T00:00:00Z")

    def test_a_change_of_status_changes_the_id(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        id_fixed = self.document()["@id"]
        self.put_statements(toml_of(statement("CVE-1", "under_investigation")))
        self.assertNotEqual(self.document()["@id"], id_fixed)


class MainTests(Workspace):
    def test_the_example_on_the_command_line(self) -> None:
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["@context"], "https://openvex.dev/ns/v0.2.0")
        self.assertIn("4 findings, 4 statuses", err)
        self.assertIn("0 identifiers without status, 0 errors, 0 warnings", err)

    def test_check_does_not_print_the_document(self) -> None:
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)
        code, out, err = self.run_vex("--check")
        self.assertEqual((code, out), (0, ""), err)
        self.assertIn("0 errors", err)

    def test_out_writes_the_file_and_not_stdout(self) -> None:
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)
        target = self.dir / "vilna.vex.json"
        code, out, err = self.run_vex("--out", str(target))
        self.assertEqual((code, out), (0, ""), err)
        self.assertTrue(target.exists())
        self.assertEqual(
            json.loads(target.read_text(encoding="utf-8"))["@context"],
            "https://openvex.dev/ns/v0.2.0",
        )

    def test_check_with_out_still_writes(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "fixed")))
        target = self.dir / "vilna.vex.json"
        code, out, err = self.run_vex("--check", "--out", str(target))
        self.assertEqual((code, out), (0, ""), err)
        self.assertTrue(target.exists())

    def test_errors_do_not_write_out(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "not_affected")))
        target = self.dir / "vilna.vex.json"
        code, out, err = self.run_vex("--out", str(target))
        self.assertEqual((code, out), (1, ""))
        self.assertFalse(target.exists(), err)

    def test_the_default_status_file_is_under_root(self) -> None:
        repo = write(
            self.dir / "repo",
            {
                "docs/security/vex-statements.toml": toml_of(statement("CVE-1", "fixed")),
            },
        )
        self.put_matches([finding("CVE-1")])
        code, out, err = run_main(
            [
                "--matches",
                str(self.matches),
                "--root",
                str(repo),
                "--created",
                CREATED,
            ]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["statements"][0]["status"], "fixed")

    def test_a_missing_default_file_warns_and_exits_zero(self) -> None:
        repo = write(self.dir / "repo", {"README.md": "x\n"})
        self.put_matches([finding("CVE-1")])
        code, out, err = run_main(
            ["--matches", str(self.matches), "--root", str(repo), "--created", CREATED]
        )
        self.assertEqual(code, 0, err)
        self.assertIn("not found, no statuses applied", err)
        self.assertEqual(json.loads(out)["statements"], [])

    def test_matches_is_required(self) -> None:
        code, out, err = run_main([])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--matches", err)

    def test_help_is_zero(self) -> None:
        self.assertEqual(run_main(["--help"])[0], 0)

    def test_wrong_calls(self) -> None:
        for argv in (["--nope"], ["--matches"], ["--created"], ["--out"]):
            self.assertEqual(run_main(argv)[0], 2, argv)

    def test_a_missing_matches_file_is_two(self) -> None:
        code, out, err = run_main(
            ["--matches", str(self.dir / "nope.json"), "--statements", str(self.dir / "nope.toml")]
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_an_explicit_missing_statements_file_is_two(self) -> None:
        self.put_matches([])
        code, out, err = run_main(
            ["--matches", str(self.matches), "--statements", str(self.dir / "nope.toml")]
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_a_matches_file_that_is_not_json_is_two(self) -> None:
        self.matches.write_text("{", encoding="utf-8")
        self.put_statements(toml_of())
        code, out, err = self.run_vex()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_a_bad_created_time_is_two(self) -> None:
        self.put_matches([])
        self.put_statements(toml_of())
        code, out, err = run_main(
            [
                "--matches",
                str(self.matches),
                "--statements",
                str(self.statements),
                "--created",
                "yesterday",
            ]
        )
        self.assertEqual((code, out), (2, ""))
        self.assertIn("--created", err)

    def test_a_bad_source_date_epoch_is_two(self) -> None:
        self.put_matches([])
        self.put_statements(toml_of())
        code, out, err = self.run_vex(env={"SOURCE_DATE_EPOCH": "now"})
        self.assertEqual((code, out), (2, ""))
        self.assertIn("SOURCE_DATE_EPOCH", err)

    def test_nothing_is_written_without_out(self) -> None:
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)
        before = sorted(p.name for p in self.dir.rglob("*"))
        self.run_vex()
        self.assertEqual(sorted(p.name for p in self.dir.rglob("*")), before)

    def test_no_process_is_started(self) -> None:
        self.put_matches(EXAMPLE_MATCHES)
        self.put_statements(EXAMPLE_TOML)
        with mock.patch("subprocess.run", side_effect=AssertionError("process")):
            self.assertEqual(self.run_vex()[0], 0)

    def test_a_folder_is_not_a_file(self) -> None:
        code, out, err = run_main(["--matches", str(self.dir)])
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)


class HostileInputTests(Workspace):
    def test_very_deep_json(self) -> None:
        self.matches.write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        self.put_statements(toml_of())
        code, out, err = self.run_vex()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_a_matches_file_over_the_size_limit(self) -> None:
        self.put_matches([])
        self.put_statements(toml_of())
        with mock.patch.object(vex, "MAX_MATCHES_BYTES", 1):
            code, out, err = self.run_vex()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("larger than", err)

    def test_a_statements_file_over_the_size_limit(self) -> None:
        self.put_matches([])
        self.put_statements(toml_of())
        with mock.patch.object(vex, "MAX_STATEMENTS_BYTES", 1):
            code, out, err = self.run_vex()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("larger than", err)

    def test_a_non_utf8_matches_file(self) -> None:
        self.matches.write_bytes(b"\xff\xfe[]")
        self.put_statements(toml_of())
        code, out, err = self.run_vex()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_a_non_utf8_statements_file(self) -> None:
        self.put_matches([])
        self.statements.write_bytes(b"author = '\xff'\n")
        code, out, err = self.run_vex()
        self.assertEqual((code, out), (2, ""))
        self.assertIn("cannot read", err)

    def test_an_id_with_bidi_marks_is_cleaned(self) -> None:
        sneaky = "CVE-1\u202e123"
        self.put_matches([finding(sneaky)])
        self.put_statements(toml_of(statement("CVE-1?123", "fixed")))
        # After clean(), bidi becomes '?'; matching uses the cleaned id.
        # The statement must use the cleaned form, or we match via... they won't
        # match the original. The finding id is cleaned to CVE-1?123.
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        name = json.loads(out)["statements"][0]["vulnerability"]["name"]
        self.assertNotIn("\u202e", name)
        self.assertEqual(name, "CVE-1?123")

    def test_a_huge_action_statement_is_kept_but_does_not_hang(self) -> None:
        payload = "A" * 100_000
        self.put_matches([finding("CVE-1")])
        self.put_statements(toml_of(statement("CVE-1", "affected", action=payload)))
        code, out, err = self.run_vex()
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["statements"][0]["action_statement"], payload)

    def test_status_notes_are_written(self) -> None:
        self.put_matches([finding("CVE-1")])
        self.put_statements(
            toml_of(statement("CVE-1", "under_investigation", notes="Waiting for upstream."))
        )
        doc = self.document()
        self.assertEqual(doc["statements"][0]["status_notes"], "Waiting for upstream.")


class RealRepoTests(unittest.TestCase):
    def test_empty_matches_against_this_repo(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            matches = Path(tmp) / "findings.json"
            matches.write_text("[]\n", encoding="utf-8")
            code, out, err = run_main(
                ["--matches", str(matches), "--root", str(ROOT), "--created", CREATED]
            )
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["@context"], "https://openvex.dev/ns/v0.2.0")
        self.assertEqual(doc["statements"], [])
        default = ROOT / vex.DEFAULT_STATEMENTS
        if not default.is_file():
            self.assertIn("not found, no statuses applied", err)


if __name__ == "__main__":
    unittest.main()
