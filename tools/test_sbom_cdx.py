#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/sbom_cdx.py (the CycloneDX 1.6 release SBOM).

Each test builds a small temporary repository with a Gloxi project, a second project,
model pins, a spec that ships a model and a KIWI image.

Run: python3 tools/test_sbom_cdx.py
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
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

import sbom_cdx as cdx  # noqa: E402  (after sys.path.insert above)

CREATED = "2026-12-01T09:00:00Z"
A, B, C = ("a" * 64, "b" * 64, "c" * 64)

PYPROJECT = """\
# SPDX-License-Identifier: GPL-3.0-or-later
[project]
name = "{name}"
version = "{version}"
license = "GPL-3.0-or-later"
"""

UV_LOCK = """\
version = 1
revision = 3

[[package]]
name = "{name}"
version = "{version}"
source = {{ editable = "." }}
dependencies = [
    {{ name = "{dep}" }},
]

[[package]]
name = "{dep}"
version = "1.0"
source = {{ registry = "https://pypi.org/simple" }}
sdist = {{ url = "https://files.example/{dep}-1.0.tar.gz", hash = "sha256:{sha}", size = 1 }}
"""

ENGINE = f'''\
# SPDX-License-Identifier: GPL-3.0-or-later
HF = "https://models.example"

DEFAULT = ModelFile(
    name="Small model",
    filename="small.gguf",
    url=f"{{HF}}/small/resolve/main/small.gguf",
    sha256="{A}",
    size=1_000,
    source=N_("Somebody on a hub"),
    licence="Apache-2.0",
)

BIG = ModelFile(
    name="Big model",
    filename="big.gguf",
    url=HF + "/big.gguf",
    sha256="{B}",
    size=2_000,
    source=N_("Somebody else"),
    licence="MIT",
)
'''

MODEL_SPEC = f"""\
# SPDX-License-Identifier: GPL-3.0-or-later
%define gguf small.gguf
%define sha256 {A}
Name:           vilna-model-default
Version:        2025.04
Release:        0
License:        Apache-2.0

%description
Weights.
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
    <package name="bash"/>
    <package name="kernel-default"/>
    <package name="vilna-model-default"/>
  </packages>
</image>
"""

PACKAGES = """\
bash|(none)|5.3|1.2|x86_64|obs://build.example/bash|GPL-3.0-or-later
kernel-default|(none)|6.18.4|1.1|x86_64|obs://build.example/kernel|GPL-2.0-only
libsolver-added|2|1.0|3|x86_64||Not an SPDX licence
vilna-model-default|(none)|2025.04|4.1|noarch|obs://build.example/model|Apache-2.0
gpg-pubkey|(none)|29b700a4|1|(none)||pubkey
"""


def repo_files() -> dict[str, str]:
    return {
        "gloxi/pyproject.toml": PYPROJECT.format(name="gloxi", version="0.2.0a1"),
        "gloxi/uv.lock": UV_LOCK.format(name="gloxi", version="0.2.0a1", dep="httpx", sha=C),
        "gloxi/src/gloxi/engine.py": ENGINE,
        "other/pyproject.toml": PYPROJECT.format(name="other", version="1.0"),
        "other/uv.lock": UV_LOCK.format(name="other", version="1.0", dep="onlyother", sha=C),
        "obs/packages/vilna-model-default/vilna-model-default.spec": MODEL_SPEC,
        "obs/images/Demo/Demo.kiwi": KIWI,
    }


class Repo:
    def __init__(self, test: unittest.TestCase) -> None:
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        files = repo_files()
        for rel, text in files.items():
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.paths = sorted(files)

    def file(self, name: str, data: bytes) -> str:
        path = self.root / name
        path.write_bytes(data)
        return str(path)

    def build(self, part: str, **kwargs: object) -> tuple[dict, list[cdx.Problem]]:
        return cdx.build(self.root, self.paths, part, "1.0", CREATED, **kwargs)


def named(bom: dict, name: str) -> dict:
    found = [c for c in bom["components"] if c["name"] == name]
    assert len(found) == 1, f"{name}: {len(found)} components"
    return found[0]


def depends(bom: dict, ref: str) -> list[str]:
    return next(d["dependsOn"] for d in bom["dependencies"] if d["ref"] == ref)


def aggregate(bom: dict, ref: str) -> str:
    return next(c["aggregate"] for c in bom["compositions"] if ref in c["dependencies"])


def prop(comp: dict, name: str) -> str | None:
    return next((p["value"] for p in comp.get("properties", []) if p["name"] == name), None)


def errors(problems: list[cdx.Problem]) -> list[str]:
    return [str(p) for p in problems if not p.warning]


class ModelTests(unittest.TestCase):
    def test_shipped_model_is_required_and_its_package_depends_on_it(self) -> None:
        bom, problems = Repo(self).build("all")
        self.assertEqual(errors(problems + cdx.check_bom(bom)), [])
        small, big = named(bom, "Small model"), named(bom, "Big model")
        package = named(bom, "vilna-model-default")
        self.assertEqual(small["scope"], "required")
        self.assertEqual(big["scope"], "optional")
        self.assertIn(small["bom-ref"], depends(bom, package["bom-ref"]))
        self.assertIn(big["bom-ref"], depends(bom, "root"))
        self.assertNotIn(small["bom-ref"], depends(bom, "root"))

    def test_url_built_from_module_constants(self) -> None:
        bom, _ = Repo(self).build("models")
        urls = {
            c["name"]: c["externalReferences"][0]["url"]
            for c in bom["components"]
            if c["type"] == "machine-learning-model"
        }
        self.assertTrue(all(u.startswith("https://models.example/") for u in urls.values()))
        self.assertEqual(len(urls), 2)

    def test_unresolvable_field_is_an_error(self) -> None:
        problems: list[cdx.Problem] = []
        text = ENGINE.replace('licence="MIT"', "licence=pick()")
        models = cdx.parse_models("engine.py", text, problems)
        self.assertEqual([m.filename for m in models], ["small.gguf"])
        self.assertTrue(any("licence=" in p.text for p in problems))


class PartTests(unittest.TestCase):
    def test_gloxi_part_has_only_what_gloxi_reaches(self) -> None:
        bom, problems = Repo(self).build("gloxi")
        self.assertEqual(errors(problems + cdx.check_bom(bom)), [])
        names = {c["name"] for c in bom["components"]}
        self.assertIn("httpx", names)
        self.assertIn("Big model", names)
        self.assertNotIn("onlyother", names)
        self.assertNotIn("other", names)
        self.assertNotIn("bash", names)

    def test_every_part_is_a_valid_document(self) -> None:
        repo = Repo(self)
        for part in cdx.PARTS:
            with self.subTest(part=part):
                bom, problems = repo.build(part)
                self.assertEqual(errors(problems + cdx.check_bom(bom)), [])

    def test_image_without_build_list_is_incomplete(self) -> None:
        bom, _ = Repo(self).build("image")
        self.assertEqual(aggregate(bom, named(bom, "Demo")["bom-ref"]), "incomplete")


class InstalledTests(unittest.TestCase):
    def built(self, part: str = "all") -> tuple[dict, list[cdx.Problem]]:
        problems: list[cdx.Problem] = []
        rpms = cdx.parse_kiwi_packages("Demo.packages", PACKAGES, problems)
        self.assertEqual(errors(problems), [])
        self.assertNotIn("gpg-pubkey", rpms)
        return Repo(self).build(part, installed={"Demo": ("Demo.packages", rpms)})

    def test_build_list_fills_versions_licences_and_solver_packages(self) -> None:
        bom, problems = self.built()
        self.assertEqual(errors(problems + cdx.check_bom(bom)), [])
        image = named(bom, "Demo")
        bash = named(bom, "bash")
        self.assertEqual(bash["version"], "5.3-1.2")
        self.assertIn("arch=x86_64", bash["purl"])
        self.assertEqual(bash["licenses"][0]["expression"], "GPL-3.0-or-later")
        self.assertEqual(prop(bash, "bsi:component:filename"), "bash-5.3-1.2.x86_64.rpm")
        added = named(bom, "libsolver-added")
        self.assertIn(added["bom-ref"], depends(bom, image["bom-ref"]))
        self.assertTrue(added["version"].startswith("2:"))
        self.assertNotIn("licenses", added)
        self.assertEqual(prop(added, "vilna:rpm:license"), "Not an SPDX licence")
        self.assertEqual(aggregate(bom, image["bom-ref"]), "complete")

    def test_our_package_links_to_our_component(self) -> None:
        for part in ("all", "image"):
            with self.subTest(part=part):
                bom, problems = self.built(part)
                self.assertEqual(errors(problems + cdx.check_bom(bom)), [])
                ours = named(bom, "vilna-model-default")
                self.assertIn(ours["bom-ref"], depends(bom, named(bom, "Demo")["bom-ref"]))
                self.assertEqual(prop(ours, "vilna:built:Demo"), "2025.04-4.1")

    def test_unknown_image_is_an_error(self) -> None:
        rpms = cdx.parse_kiwi_packages("x", PACKAGES, [])
        _, problems = Repo(self).build("image", installed={"Nope": ("x", rpms)})
        self.assertTrue(any("not an image" in p for p in errors(problems)))

    def test_short_line_is_an_error(self) -> None:
        problems: list[cdx.Problem] = []
        cdx.parse_kiwi_packages("x", "bash|5.3\n", problems)
        self.assertEqual(len(errors(problems)), 1)


class ArtifactTests(unittest.TestCase):
    def test_artifact_adds_sha512_to_the_named_component(self) -> None:
        repo = Repo(self)
        artifact = cdx.parse_artifact("Gloxi=" + repo.file("gloxi.flatpak", b"bundle"))
        cdx.hash_file(artifact)
        bom, problems = repo.build("gloxi", artifacts=[artifact])
        self.assertEqual(errors(problems + cdx.check_bom(bom)), [])
        root = bom["metadata"]["component"]
        hashes = {h["alg"]: h["content"] for h in root["hashes"]}
        self.assertEqual(hashes["SHA-512"], hashlib.sha512(b"bundle").hexdigest())
        self.assertEqual(prop(root, "bsi:component:filename"), "gloxi.flatpak")

    def test_artifact_matched_by_file_name(self) -> None:
        repo = Repo(self)
        artifact = cdx.parse_artifact(repo.file("httpx-1.0.tar.gz", b"sdist"))
        cdx.hash_file(artifact)
        _, problems = repo.build("gloxi", artifacts=[artifact])
        # The lock says the sdist's SHA-256 is "c"*64: another file is refused.
        self.assertTrue(any("is not the known" in p for p in errors(problems)))

    def test_artifact_that_matches_nothing_is_an_error(self) -> None:
        repo = Repo(self)
        artifact = cdx.parse_artifact(repo.file("stray.bin", b"x"))
        cdx.hash_file(artifact)
        _, problems = repo.build("all", artifacts=[artifact])
        self.assertTrue(any("need one" in p for p in errors(problems)))


class DocumentTests(unittest.TestCase):
    def test_same_input_same_bytes_and_serial_ignores_time(self) -> None:
        repo = Repo(self)
        first, _ = repo.build("all")
        again, _ = repo.build("all")
        self.assertEqual(cdx.render(first), cdx.render(again))
        later, _ = cdx.build(repo.root, repo.paths, "all", "1.0", "2027-01-01T00:00:00Z")
        self.assertEqual(first["serialNumber"], later["serialNumber"])
        other, _ = cdx.build(repo.root, repo.paths, "all", "1.1", CREATED)
        self.assertNotEqual(first["serialNumber"], other["serialNumber"])

    def test_output_is_ascii(self) -> None:
        bom, _ = Repo(self).build("all")
        cdx.render(bom).encode("ascii")

    def test_check_finds_broken_references(self) -> None:
        bom, _ = Repo(self).build("all")
        broken = copy.deepcopy(bom)
        broken["dependencies"][0]["dependsOn"].append("nowhere")
        self.assertTrue(any("unknown 'nowhere'" in p for p in errors(cdx.check_bom(broken))))
        twice = copy.deepcopy(bom)
        twice["components"].append(copy.deepcopy(twice["components"][0]))
        self.assertTrue(any("twice" in p for p in errors(cdx.check_bom(twice))))
        orphan = copy.deepcopy(bom)
        orphan["components"].append({"type": "library", "bom-ref": "lost", "name": "lost"})
        found = errors(cdx.check_bom(orphan))
        self.assertTrue(any("'lost' has no entry" in p for p in found))

    def test_bsi_flags_once_per_component_with_a_licence(self) -> None:
        rpms = cdx.parse_kiwi_packages("x", PACKAGES, [])
        bom, _ = Repo(self).build("all", installed={"Demo": ("x", rpms)})
        for comp in bom["components"]:
            names = [p["name"] for p in comp.get("properties", [])]
            for flag in sorted(cdx.FILE_PROPS | {cdx.EFFECTIVE}):
                self.assertLessEqual(names.count(flag), 1, (comp["name"], flag))
            if comp.get("licenses"):
                self.assertIn(cdx.EFFECTIVE, names, comp["name"])
            if prop(comp, "bsi:component:filename"):
                self.assertIn("bsi:component:structured", names, comp["name"])

    def test_bsi_gaps_are_warnings(self) -> None:
        bom, _ = Repo(self).build("all")
        gaps = [p for p in cdx.check_bom(bom) if p.path == "BSI TR-03183-2"]
        self.assertTrue(gaps)
        self.assertTrue(all(p.warning for p in gaps))
        self.assertTrue(any("SHA-512" in p.text for p in gaps))


class MainTests(unittest.TestCase):
    def run_main(self, repo: Repo, args: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, {"SOURCE_DATE_EPOCH": ""}),
            mock.patch.object(cdx.sbom, "tracked_files", mock.Mock(return_value=repo.paths)),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = cdx.main(["--root", str(repo.root), "--created", CREATED, *args])
        return code, out.getvalue(), err.getvalue()

    def test_check_builds_every_part(self) -> None:
        code, out, err = self.run_main(Repo(self), ["--check"])
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        for part in cdx.PARTS:
            self.assertIn(f"[{part}] SBOM ok", err)

    def test_out_writes_a_cyclonedx_file(self) -> None:
        repo = Repo(self)
        target = repo.root / "out.cdx.json"
        code, _, err = self.run_main(repo, ["--part", "models", "--out", str(target)])
        self.assertEqual(code, 0, err)
        bom = json.loads(target.read_text(encoding="utf-8"))
        self.assertEqual((bom["bomFormat"], bom["specVersion"]), ("CycloneDX", "1.6"))

    def test_missing_artifact_is_a_wrong_call(self) -> None:
        repo = Repo(self)
        code, _, err = self.run_main(repo, ["--artifact", str(repo.root / "absent.iso")])
        self.assertEqual(code, 2)
        self.assertIn("cannot read", err)

    def test_errors_write_nothing(self) -> None:
        repo = Repo(self)
        stray = repo.file("stray.bin", b"x")
        target = repo.root / "out.cdx.json"
        code, _, _ = self.run_main(repo, ["--artifact", stray, "--out", str(target)])
        self.assertEqual(code, 1)
        self.assertFalse(target.exists())


class RealRepoTests(unittest.TestCase):
    def test_every_model_of_gloxi_is_listed(self) -> None:
        files = cdx.sbom.tracked_files(ROOT)
        bom, problems = cdx.build(ROOT, files, "models", "0.0.0-dev", CREATED)
        self.assertEqual(errors(problems + cdx.check_bom(bom)), [])
        text = (ROOT / "gloxi/src/gloxi/engine.py").read_text(encoding="utf-8")
        listed = {prop(c, "bsi:component:filename") for c in bom["components"]}
        for name in ("Qwen3-4B-Q4_K_M.gguf", "Ministral-3-8B-Instruct-2512-Q4_K_M.gguf"):
            self.assertIn(name, text)
            self.assertIn(name, listed)
        scope = {prop(c, "bsi:component:filename"): c["scope"] for c in bom["components"]}
        # The image carries Qwen3 4B quantised from Qwen's Q8_0 (vilna-model-default,
        # ADR 0008 addendum of 2026-12-02); the Gloxi Flatpak downloads Q4_K_M only
        # if the person agrees.
        self.assertEqual(scope["Qwen3-4B-Q8_0.gguf"], "required")
        self.assertEqual(scope["Qwen3-4B-Q4_K_M.gguf"], "optional")


class UrlFilename(unittest.TestCase):
    def test_addresses_urlsplit_refuses_give_no_name(self):
        for url in ("https://[::1", "https://" + "[" * 100):
            self.assertIsNone(cdx.url_filename(url))


if __name__ == "__main__":
    unittest.main()
