#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/sbom_cyclonedx.py (CycloneDX 1.6 from tools/sbom.py and tools/sbom_image.py).

Each test builds a small temporary repository with fake manifests, a lock file and a KIWI image.

Run: python3 tools/test_sbom_cyclonedx.py
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import sbom_cyclonedx as cdx  # noqa: E402  (after sys.path.insert above)

CREATED = "2026-11-30T10:00:00Z"
SHA = "a" * 64
SHA_B = "b" * 64

PYPROJECT = """\
# SPDX-License-Identifier: Apache-2.0
[project]
name = "app"
version = "1.0.0"
license = "Apache-2.0"
"""

UV_LOCK = f"""\
version = 1
revision = 3
requires-python = ">=3.11"

[[package]]
name = "app"
version = "1.0.0"
source = {{ editable = "." }}
dependencies = [
    {{ name = "rich" }},
]

[[package]]
name = "rich"
version = "13.0.0"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "https://files.example/rich-13.0.0.tar.gz", hash = "sha256:{SHA}", size = 1 }}
"""

UV_LOCK_NO_HASH = """\
version = 1
revision = 3
requires-python = ">=3.11"

[[package]]
name = "app"
version = "1.0.0"
source = { editable = "." }
dependencies = [
    { name = "plain" },
]

[[package]]
name = "plain"
version = "1.0"
source = { registry = "https://pypi.org/simple" }
"""

KIWI = """\
<?xml version="1.0" encoding="utf-8"?>
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
<image schemaversion="7.6" name="Demo">
  <description type="system"><author>x</author></description>
  <preferences>
    <version>0.0.1</version>
    <type image="oem" format="qcow2"/>
  </preferences>
  <repository type="rpm-md"><source path="obsrepositories:/"/></repository>
  <packages type="image">
    <package name="glibc"/>
  </packages>
</image>
"""

YAML = """\
vilna:
  packages:
    - {name: glibc, license: LGPL-2.1-or-later, status: upstream}
"""

BUNDLES = f"""\
# SPDX-License-Identifier: GPL-3.0-or-later
[[bundle]]
id = "org.example.App"
name = "Example App"
cli = "app"
repo = "example/app"
tag = "v1.2.3"
file = "app.flatpak"
sha256 = "{SHA_B}"
"""


def write(root: Path, files: dict[str, str]) -> list[str]:
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return sorted(files)


def repo_files(**extra: str) -> dict[str, str]:
    files = {
        "app/pyproject.toml": PYPROJECT,
        "app/uv.lock": UV_LOCK,
        "obs/images/Demo/Demo.kiwi": KIWI,
        "image/packages.yaml": YAML,
    }
    files.update(extra)
    return files


class Repo:
    """A temporary repository; ``build()`` runs the CycloneDX generator on it."""

    def __init__(self, test: unittest.TestCase, files: dict[str, str] | None = None) -> None:
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.files = write(self.root, files if files is not None else repo_files())

    def build(
        self,
        version: str = "0.4",
        created: str = CREATED,
        versions: dict[str, str] | None = None,
    ) -> tuple[dict, list[cdx.Problem]]:
        return cdx.build(self.root, self.files, version, created, versions)


def texts(problems: list[cdx.Problem], warning: bool | None = None) -> list[str]:
    return [str(p) for p in problems if warning is None or p.warning == warning]


def errors(problems: list[cdx.Problem]) -> list[str]:
    return texts(problems, warning=False)


def warnings(problems: list[cdx.Problem]) -> list[str]:
    return texts(problems, warning=True)


def by_name(doc: dict, name: str) -> dict:
    found = [c for c in all_components(doc) if c.get("name") == name]
    assert len(found) == 1, f"{name}: {len(found)} components"
    return found[0]


def all_components(doc: dict) -> list[dict]:
    comps = list(doc["components"])
    root = doc["metadata"].get("component")
    if isinstance(root, dict):
        comps = [root, *comps]
    return comps


def depends_on(doc: dict, name: str) -> set[str]:
    refs = {c["name"]: c["bom-ref"] for c in all_components(doc)}
    names = {c["bom-ref"]: c["name"] for c in all_components(doc)}
    ident = refs[name]
    for entry in doc["dependencies"]:
        if entry["ref"] == ident:
            return {names[child] for child in entry["dependsOn"]}
    return set()


def missing_for(problems: list[cdx.Problem], name_or_ref: str) -> set[str]:
    fields = set()
    for problem in problems:
        if not problem.warning or name_or_ref not in (problem.path,):
            # also match by name appearing in the path? paths are bom-refs.
            continue
        for field in cdx.BSI_COMPONENT_FIELDS:
            if problem.text.startswith(f"missing {field} "):
                fields.add(field)
    return fields


def missing_named(doc: dict, problems: list[cdx.Problem], name: str) -> set[str]:
    ref = by_name(doc, name)["bom-ref"]
    return missing_for(problems, ref)


def run_main(
    args: list[str],
    tracked: list[str] | Exception,
    env: dict[str, str] | None = None,
) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    patched = {"SOURCE_DATE_EPOCH": ""} | (env or {})
    fake = (
        mock.Mock(side_effect=tracked)
        if isinstance(tracked, Exception)
        else mock.Mock(return_value=tracked)
    )
    with (
        mock.patch.dict(os.environ, patched),
        mock.patch.object(cdx.sbom, "tracked_files", fake),
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
    ):
        code = cdx.main(args)
    return code, out.getvalue(), err.getvalue()


class HelperTests(unittest.TestCase):
    def test_organization_name_strips_spdx_prefixes(self) -> None:
        self.assertEqual(
            cdx.organization_name("Organization: Vilna OS project"), "Vilna OS project"
        )
        self.assertEqual(cdx.organization_name("Person: Ada"), "Ada")
        self.assertEqual(cdx.organization_name("Tool: vilna-tools-sbom"), "vilna-tools-sbom")
        self.assertEqual(cdx.organization_name("Vilna OS project"), "Vilna OS project")

    def test_is_asserted(self) -> None:
        self.assertTrue(cdx.is_asserted("1.0"))
        self.assertFalse(cdx.is_asserted("NOASSERTION"))
        self.assertFalse(cdx.is_asserted("  "))
        self.assertFalse(cdx.is_asserted(None))
        self.assertFalse(cdx.is_asserted(1))

    def test_cdx_license_id_expression_and_ref(self) -> None:
        self.assertEqual(cdx.cdx_license("Apache-2.0"), {"license": {"id": "Apache-2.0"}})
        self.assertEqual(cdx.cdx_license("Apache-2.0 OR MIT"), {"expression": "Apache-2.0 OR MIT"})
        self.assertEqual(
            cdx.cdx_license("LicenseRef-Vilna-Font"), {"license": {"name": "LicenseRef-Vilna-Font"}}
        )

    def test_hash_algorithm_mapping_and_lowercase(self) -> None:
        hashes = cdx.hashes_from(
            {
                "checksums": [
                    {"algorithm": "SHA256", "checksumValue": "AA" + "b" * 62},
                    {"algorithm": "SHA256", "checksumValue": "aa" + "b" * 62},
                    {"algorithm": "UNKNOWN", "checksumValue": "c" * 64},
                    "nope",
                ]
            }
        )
        self.assertEqual(hashes, [{"alg": "SHA-256", "content": "aa" + "b" * 62}])

    def test_purl_from_external_refs(self) -> None:
        pkg = {
            "externalRefs": [
                {"referenceType": "website", "referenceLocator": "https://example"},
                {
                    "referenceType": "purl",
                    "referenceLocator": "pkg:pypi/rich@13.0.0",
                },
            ]
        }
        self.assertEqual(cdx.purl_from(pkg), "pkg:pypi/rich@13.0.0")
        self.assertIsNone(cdx.purl_from({}))


class ConvertRepoTests(unittest.TestCase):
    def test_document_is_cyclonedx_1_6(self) -> None:
        doc, problems = Repo(self).build()
        self.assertEqual(errors(problems), [])
        self.assertEqual(doc["bomFormat"], "CycloneDX")
        self.assertEqual(doc["specVersion"], "1.6")
        self.assertEqual(doc["version"], 1)
        self.assertRegex(doc["serialNumber"], cdx.UUID_RE)
        self.assertEqual(doc["metadata"]["timestamp"], CREATED)
        self.assertEqual(doc["metadata"]["authors"], [{"name": "Vilna OS project"}])
        self.assertEqual(doc["metadata"]["tools"]["components"][0]["name"], cdx.TOOL_NAME)

    def test_root_is_metadata_component_not_repeated(self) -> None:
        doc, _problems = Repo(self).build(version="0.4")
        root = doc["metadata"]["component"]
        self.assertEqual(root["name"], "Vilna OS")
        self.assertEqual(root["version"], "0.4")
        self.assertEqual(root["type"], "operating-system")
        self.assertEqual(root["supplier"], {"name": "Vilna OS project"})
        self.assertNotIn(root["bom-ref"], [c["bom-ref"] for c in doc["components"]])

    def test_own_component_keeps_supplier_version_license_and_has_no_hash(self) -> None:
        doc, problems = Repo(self).build()
        app = by_name(doc, "app")
        self.assertEqual(app["type"], "library")
        self.assertEqual(app["version"], "1.0.0")
        self.assertEqual(app["supplier"], {"name": "Vilna OS project"})
        self.assertEqual(app["licenses"], [{"license": {"id": "Apache-2.0"}}])
        self.assertNotIn("hashes", app)
        self.assertIn("hash", missing_named(doc, problems, "app"))
        self.assertNotIn("license", missing_named(doc, problems, "app"))
        self.assertNotIn("supplier", missing_named(doc, problems, "app"))
        self.assertNotIn("version", missing_named(doc, problems, "app"))

    def test_locked_package_keeps_hash_purl_version_and_lists_missing_licence(self) -> None:
        doc, problems = Repo(self).build()
        rich = by_name(doc, "rich")
        self.assertEqual(rich["version"], "13.0.0")
        self.assertEqual(rich["purl"], "pkg:pypi/rich@13.0.0")
        self.assertEqual(rich["hashes"], [{"alg": "SHA-256", "content": SHA}])
        self.assertNotIn("licenses", rich)
        self.assertNotIn("supplier", rich)
        missing = missing_named(doc, problems, "rich")
        self.assertEqual(missing, {"license", "supplier"})
        self.assertNotIn("hash", missing)
        self.assertNotIn("version", missing)

    def test_does_not_invent_noassertion_licence_or_version(self) -> None:
        doc, _problems = Repo(self).build()
        dumped = json.dumps(doc)
        self.assertNotIn("NOASSERTION", dumped)
        glibc = by_name(doc, "glibc")
        self.assertNotIn("version", glibc)
        self.assertNotIn("licenses", glibc)
        self.assertNotIn("hashes", glibc)
        self.assertNotIn("supplier", glibc)

    def test_image_rpm_gaps_are_listed(self) -> None:
        doc, problems = Repo(self).build()
        missing = missing_named(doc, problems, "glibc")
        self.assertEqual(missing, {"version", "license", "hash", "supplier"})
        image = by_name(doc, "Demo")
        self.assertEqual(image["type"], "operating-system")
        self.assertEqual(image["version"], "0.0.1")
        self.assertEqual(image["supplier"], {"name": "Vilna OS project"})
        self.assertIn("hash", missing_named(doc, problems, "Demo"))

    def test_versions_file_fills_rpm_version_only(self) -> None:
        doc, problems = Repo(self).build(versions={"glibc": "2.40-1.1"})
        glibc = by_name(doc, "glibc")
        self.assertEqual(glibc["version"], "2.40-1.1")
        self.assertTrue(glibc["purl"].endswith("@2.40-1.1"))
        missing = missing_named(doc, problems, "glibc")
        self.assertNotIn("version", missing)
        self.assertEqual(missing, {"license", "hash", "supplier"})

    def test_dependency_graph_contains_and_depends_on(self) -> None:
        doc, problems = Repo(self).build()
        self.assertEqual(errors(problems), [])
        self.assertIn("app", depends_on(doc, "Vilna OS"))
        self.assertIn("Demo", depends_on(doc, "Vilna OS"))
        self.assertIn("rich", depends_on(doc, "app"))
        self.assertIn("glibc", depends_on(doc, "Demo"))
        self.assertEqual(depends_on(doc, "rich"), set())

    def test_bundle_hash_and_application_type(self) -> None:
        doc, problems = Repo(self, repo_files(**{"image/tinta-bundles.toml": BUNDLES})).build()
        bundle = by_name(doc, "Example App")
        self.assertEqual(bundle["type"], "application")
        self.assertEqual(bundle["version"], "1.2.3")
        self.assertEqual(bundle["hashes"], [{"alg": "SHA-256", "content": SHA_B}])
        self.assertTrue(bundle["purl"].startswith("pkg:github/"))
        self.assertIn("license", missing_named(doc, problems, "Example App"))
        self.assertIn("Example App", depends_on(doc, "Vilna OS"))

    def test_source_only_repo_has_no_image_components(self) -> None:
        files = {"app/pyproject.toml": PYPROJECT, "app/uv.lock": UV_LOCK}
        doc, problems = Repo(self, files).build()
        self.assertEqual(errors(problems), [])
        names = {c["name"] for c in all_components(doc)}
        self.assertEqual(names, {"Vilna OS", "app", "rich"})
        self.assertNotIn("Demo", depends_on(doc, "Vilna OS"))

    def test_root_missing_licence_and_hash_are_listed(self) -> None:
        doc, problems = Repo(self).build()
        missing = missing_named(doc, problems, "Vilna OS")
        self.assertIn("license", missing)
        self.assertIn("hash", missing)
        self.assertNotIn("name", missing)
        self.assertNotIn("supplier", missing)
        self.assertNotIn("version", missing)
        root = doc["metadata"]["component"]
        self.assertNotIn("licenses", root)
        self.assertNotIn("hashes", root)

    def test_download_url_becomes_external_reference(self) -> None:
        doc, _problems = Repo(self).build()
        rich = by_name(doc, "rich")
        self.assertEqual(
            rich["externalReferences"],
            [{"type": "distribution", "url": "https://files.example/rich-13.0.0.tar.gz"}],
        )
        app = by_name(doc, "app")
        self.assertNotIn("externalReferences", app)

    def test_locked_package_without_hash_is_listed_not_invented(self) -> None:
        files = {
            "app/pyproject.toml": PYPROJECT,
            "app/uv.lock": UV_LOCK_NO_HASH,
        }
        doc, problems = Repo(self, files).build()
        plain = by_name(doc, "plain")
        self.assertNotIn("hashes", plain)
        self.assertIn("hash", missing_named(doc, problems, "plain"))
        self.assertTrue(any("no checksum" in t for t in warnings(problems)))


class LicenseChoiceTests(unittest.TestCase):
    def test_prefers_concluded_over_declared(self) -> None:
        licence = cdx.license_from({"licenseConcluded": "MIT", "licenseDeclared": "Apache-2.0"})
        self.assertEqual(licence, {"license": {"id": "MIT"}})

    def test_falls_back_to_declared_when_concluded_is_noassertion(self) -> None:
        licence = cdx.license_from({"licenseConcluded": "NOASSERTION", "licenseDeclared": "MIT"})
        self.assertEqual(licence, {"license": {"id": "MIT"}})

    def test_both_noassertion_is_missing(self) -> None:
        self.assertIsNone(
            cdx.license_from({"licenseConcluded": "NOASSERTION", "licenseDeclared": "NOASSERTION"})
        )

    def test_normalizes_whitespace_in_expression(self) -> None:
        licence = cdx.license_from({"licenseConcluded": "MIT  OR\tApache-2.0"})
        self.assertEqual(licence, {"expression": "MIT OR Apache-2.0"})


class CheckDocumentTests(unittest.TestCase):
    def good_doc(self) -> dict:
        doc, problems = Repo(self).build()
        self.assertEqual(errors(problems), [])
        return doc

    def test_good_document_has_no_check_errors(self) -> None:
        self.assertEqual(cdx.check_document(self.good_doc()), [])

    def test_not_an_object(self) -> None:
        self.assertTrue(any("JSON object" in str(p) for p in cdx.check_document([])))

    def test_wrong_format_and_spec(self) -> None:
        doc = self.good_doc()
        doc["bomFormat"] = "SPDX"
        doc["specVersion"] = "1.5"
        doc["version"] = 2
        doc["serialNumber"] = "not-a-uuid"
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("CycloneDX" in t for t in found))
        self.assertTrue(any("1.6" in t for t in found))
        self.assertTrue(any("must be 1" in t for t in found))
        self.assertTrue(any("serialNumber" in t for t in found))

    def test_missing_timestamp_and_author(self) -> None:
        doc = self.good_doc()
        doc["metadata"]["timestamp"] = "yesterday"
        doc["metadata"]["authors"] = []
        doc["metadata"]["tools"] = {"components": []}
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("timestamp" in t for t in found))
        self.assertTrue(any("author of the SBOM" in t for t in found))

    def test_duplicate_bom_ref(self) -> None:
        doc = self.good_doc()
        doc["components"][0]["bom-ref"] = doc["metadata"]["component"]["bom-ref"]
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("used twice" in t for t in found))

    def test_dangling_dependson(self) -> None:
        doc = self.good_doc()
        doc["dependencies"][0]["dependsOn"].append("no-such-ref")
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("no-such-ref" in t for t in found))

    def test_missing_component_name_and_type(self) -> None:
        doc = self.good_doc()
        doc["components"][0]["name"] = " "
        doc["components"][0].pop("type")
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("name is missing" in t for t in found))
        self.assertTrue(any("type is missing" in t for t in found))

    def test_noassertion_licence_in_document_is_an_error(self) -> None:
        doc = self.good_doc()
        doc["components"][0]["licenses"] = [{"license": {"id": "NOASSERTION"}}]
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("license must be omitted" in t for t in found))

    def test_noassertion_version_in_document_is_an_error(self) -> None:
        doc = self.good_doc()
        doc["components"][0]["version"] = "NOASSERTION"
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("version must be omitted" in t for t in found))

    def test_dependency_ref_not_in_document(self) -> None:
        doc = self.good_doc()
        doc["dependencies"].append({"ref": "ghost", "dependsOn": []})
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("ghost" in t for t in found))

    def test_duplicate_dependency_ref_and_child(self) -> None:
        doc = self.good_doc()
        first = copy.deepcopy(doc["dependencies"][0])
        first["dependsOn"] = first["dependsOn"] + first["dependsOn"][:1]
        doc["dependencies"].append(copy.deepcopy(doc["dependencies"][0]))
        doc["dependencies"][0] = first
        found = texts(cdx.check_document(doc), warning=False)
        self.assertTrue(any("listed twice" in t for t in found))


class DeterminismTests(unittest.TestCase):
    def test_same_input_same_bytes(self) -> None:
        repo = Repo(self)
        first, _ = cdx.build(repo.root, repo.files, "0.4", CREATED)
        second, _ = cdx.build(repo.root, repo.files, "0.4", CREATED)
        self.assertEqual(cdx.render(first), cdx.render(second))

    def test_serial_does_not_change_with_timestamp(self) -> None:
        repo = Repo(self)
        a, _ = cdx.build(repo.root, repo.files, "0.4", "2026-01-01T00:00:00Z")
        b, _ = cdx.build(repo.root, repo.files, "0.4", "2026-12-31T23:59:59Z")
        self.assertEqual(a["serialNumber"], b["serialNumber"])
        self.assertNotEqual(a["metadata"]["timestamp"], b["metadata"]["timestamp"])
        self.assertNotEqual(cdx.render(a), cdx.render(b))

    def test_render_is_ascii_and_ends_with_newline(self) -> None:
        doc, _ = Repo(self).build()
        text = cdx.render(doc)
        text.encode("ascii")
        self.assertTrue(text.endswith("\n"))
        self.assertEqual(text, json.dumps(doc, indent=2) + "\n")

    def test_components_and_dependencies_are_sorted(self) -> None:
        doc, _ = Repo(self).build()
        refs = [c["bom-ref"] for c in doc["components"]]
        self.assertEqual(refs, sorted(refs))
        dep_refs = [e["ref"] for e in doc["dependencies"]]
        self.assertEqual(dep_refs, sorted(dep_refs))
        for entry in doc["dependencies"]:
            self.assertEqual(entry["dependsOn"], sorted(entry["dependsOn"]))


class TimeTests(unittest.TestCase):
    def test_source_date_epoch_overrides_created(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", "2026-01-01T00:00:00Z"],
            repo.files,
            env={"SOURCE_DATE_EPOCH": "86400"},
        )
        self.assertEqual(code, 0, err)
        doc = json.loads(out)
        self.assertEqual(doc["metadata"]["timestamp"], "1970-01-02T00:00:00Z")

    def test_created_flag_is_used_without_epoch(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(["--root", str(repo.root), "--created", CREATED], repo.files)
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["metadata"]["timestamp"], CREATED)

    def test_bad_source_date_epoch_is_exit_2(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(
            ["--root", str(repo.root)], repo.files, env={"SOURCE_DATE_EPOCH": "soon"}
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("SOURCE_DATE_EPOCH", err)

    def test_bad_created_is_exit_2(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(["--root", str(repo.root), "--created", "tomorrow"], repo.files)
        self.assertEqual(code, 2)
        self.assertIn("--created", err)


class CliTests(unittest.TestCase):
    def test_check_writes_nothing_to_stdout_and_summarises(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--check"], repo.files
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertIn("SBOM ok:", err)
        self.assertIn("missing BSI:", err)
        self.assertIn("warning: missing hash", err)

    def test_out_writes_the_file_and_not_stdout(self) -> None:
        repo = Repo(self)
        dest = repo.root / "out" / "vilna.cdx.json"
        dest.parent.mkdir()
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--out", str(dest)], repo.files
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        self.assertIn("SBOM ok:", err)
        written = json.loads(dest.read_text(encoding="utf-8"))
        self.assertEqual(written["specVersion"], "1.6")
        self.assertEqual(written["metadata"]["timestamp"], CREATED)

    def test_help_is_exit_0(self) -> None:
        code, out, err = run_main(["--help"], [])
        self.assertEqual(code, 0)
        self.assertIn("CycloneDX 1.6", out)
        self.assertEqual(err, "")

    def test_bad_version_is_exit_2(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(["--root", str(repo.root), "--version", "v 1"], repo.files)
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("--version", err)

    def test_bad_versions_file_is_exit_2(self) -> None:
        repo = Repo(self)
        missing = repo.root / "no-such.json"
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--versions", str(missing)],
            repo.files,
        )
        self.assertEqual(code, 2)
        self.assertIn("--versions", err)

        bad = repo.root / "bad.json"
        bad.write_text("{", encoding="utf-8")
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--versions", str(bad)],
            repo.files,
        )
        self.assertEqual(code, 2)
        self.assertIn("--versions", err)

    def test_versions_flag_fills_rpm_on_cli(self) -> None:
        repo = Repo(self)
        path = repo.root / "versions.json"
        path.write_text(json.dumps({"glibc": "2.40-1.1"}), encoding="utf-8")
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--versions", str(path)],
            repo.files,
        )
        self.assertEqual(code, 0, err)
        glibc = by_name(json.loads(out), "glibc")
        self.assertEqual(glibc["version"], "2.40-1.1")

    def test_cannot_write_out_is_exit_2(self) -> None:
        repo = Repo(self)
        dest = repo.root / "missing-dir" / "out.json"
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--out", str(dest)], repo.files
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("cannot write", err)

    def test_git_ls_files_failure_is_exit_2(self) -> None:
        repo = Repo(self)
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED],
            OSError("no git"),
        )
        self.assertEqual(code, 2)
        self.assertIn("git ls-files", err)

    def test_invalid_manifest_is_exit_1_and_writes_nothing(self) -> None:
        files = repo_files()
        files["app/pyproject.toml"] = "this is not toml {"
        repo = Repo(self, files)
        dest = repo.root / "out.json"
        code, out, err = run_main(
            ["--root", str(repo.root), "--created", CREATED, "--out", str(dest)],
            repo.files,
        )
        self.assertEqual(code, 1, err)
        self.assertEqual(out, "")
        self.assertFalse(dest.exists())
        self.assertIn("SBOM not written:", err)
        self.assertIn("not valid TOML", err)

    def test_default_root_uses_this_repository(self) -> None:
        self.assertEqual(Path(cdx.parser().get_default("root")), cdx.ROOT)


class ConvertUnitTests(unittest.TestCase):
    def test_image_and_source_bom_refs_do_not_collide(self) -> None:
        source = {
            "packages": [
                {
                    "SPDXID": "SPDXRef-Vilna-OS",
                    "name": "Vilna OS",
                    "versionInfo": "1",
                    "supplier": "Organization: Vilna OS project",
                    "licenseConcluded": "NOASSERTION",
                    "licenseDeclared": "NOASSERTION",
                    "primaryPackagePurpose": "OPERATING-SYSTEM",
                },
                {
                    "SPDXID": "SPDXRef-Rpm-foo",
                    "name": "our-foo",
                    "versionInfo": "1.0",
                    "supplier": "Organization: Vilna OS project",
                    "licenseConcluded": "MIT",
                    "licenseDeclared": "MIT",
                },
            ],
            "relationships": [
                {
                    "spdxElementId": "SPDXRef-DOCUMENT",
                    "relationshipType": "DESCRIBES",
                    "relatedSpdxElement": "SPDXRef-Vilna-OS",
                },
                {
                    "spdxElementId": "SPDXRef-Vilna-OS",
                    "relationshipType": "CONTAINS",
                    "relatedSpdxElement": "SPDXRef-Rpm-foo",
                },
            ],
        }
        image = {
            "packages": [
                {
                    "SPDXID": "SPDXRef-Image-Demo",
                    "name": "Demo",
                    "versionInfo": "1",
                    "supplier": "Organization: Vilna OS project",
                    "licenseConcluded": "GPL-3.0-or-later",
                    "licenseDeclared": "GPL-3.0-or-later",
                    "primaryPackagePurpose": "OPERATING-SYSTEM",
                },
                {
                    "SPDXID": "SPDXRef-Rpm-foo",
                    "name": "foo",
                    "versionInfo": "NOASSERTION",
                    "supplier": "NOASSERTION",
                    "licenseConcluded": "NOASSERTION",
                    "licenseDeclared": "NOASSERTION",
                },
            ],
            "relationships": [
                {
                    "spdxElementId": "SPDXRef-DOCUMENT",
                    "relationshipType": "DESCRIBES",
                    "relatedSpdxElement": "SPDXRef-Image-Demo",
                },
                {
                    "spdxElementId": "SPDXRef-Image-Demo",
                    "relationshipType": "CONTAINS",
                    "relatedSpdxElement": "SPDXRef-Rpm-foo",
                },
            ],
        }
        problems: list[cdx.Problem] = []
        doc = cdx.convert(source, image, CREATED, "1", problems)
        refs = [c["bom-ref"] for c in all_components(doc)]
        self.assertEqual(len(refs), len(set(refs)))
        self.assertTrue(any(r.startswith("src:") for r in refs))
        self.assertTrue(any(r.startswith("img:") for r in refs))
        names = {c["name"] for c in all_components(doc)}
        self.assertEqual(names, {"Vilna OS", "our-foo", "Demo", "foo"})
        self.assertIn("foo", depends_on(doc, "Demo"))
        self.assertIn("our-foo", depends_on(doc, "Vilna OS"))
        self.assertIn("Demo", depends_on(doc, "Vilna OS"))
        self.assertEqual(errors(problems), [])

    def test_component_type_from_purpose_and_spdx_id(self) -> None:
        self.assertEqual(
            cdx.component_type({"primaryPackagePurpose": "APPLICATION"}), "application"
        )
        self.assertEqual(cdx.component_type({"SPDXID": "SPDXRef-Image-Demo"}), "operating-system")
        self.assertEqual(cdx.component_type({"SPDXID": "SPDXRef-Bundle-x"}), "application")
        self.assertEqual(cdx.component_type({"SPDXID": "SPDXRef-Pyproject-app"}), "library")

    def test_missing_counts(self) -> None:
        counts = cdx.missing_counts(
            [
                cdx.Problem("a", "missing hash (BSI TR-03183-2)", True),
                cdx.Problem("b", "missing hash (BSI TR-03183-2)", True),
                cdx.Problem("c", "missing license (BSI TR-03183-2)", True),
                cdx.Problem("d", "name is missing or empty", False),
            ]
        )
        self.assertEqual(counts["hash"], 2)
        self.assertEqual(counts["license"], 1)
        self.assertEqual(counts["supplier"], 0)


class BuiltInIntegrityTests(unittest.TestCase):
    def test_convert_reports_package_that_is_not_an_object(self) -> None:
        problems: list[cdx.Problem] = []
        source = {
            "packages": [
                {
                    "SPDXID": "SPDXRef-Vilna-OS",
                    "name": "Vilna OS",
                    "versionInfo": "1",
                    "supplier": "Organization: Vilna OS project",
                    "licenseConcluded": "NOASSERTION",
                    "licenseDeclared": "NOASSERTION",
                    "primaryPackagePurpose": "OPERATING-SYSTEM",
                },
                "nope",
            ],
            "relationships": [],
        }
        image = {"packages": [], "relationships": []}
        cdx.convert(source, image, CREATED, "1", problems)
        self.assertTrue(any("must be an object" in str(p) for p in problems))

    def test_problem_str_format(self) -> None:
        self.assertEqual(str(cdx.Problem("a", "broken")), "a: broken")
        self.assertEqual(str(cdx.Problem("a", "gap", True)), "a: warning: gap")


if __name__ == "__main__":
    unittest.main()
