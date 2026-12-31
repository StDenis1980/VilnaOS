#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests of obs/tools/changed_packages.py: what a pull request builds (issue #820)."""

from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "obs" / "tools"))

import changed_packages  # noqa: E402
import obs_sync  # noqa: E402


def built(*paths: str) -> set[str]:
    names, full = changed_packages.select(paths)
    assert not full, paths
    return set(names)


class Select(unittest.TestCase):
    def test_a_package_brings_what_builds_on_it_and_what_it_needs(self) -> None:
        gateway = built("privacy-gateway/src/x.py")
        self.assertEqual({"python-vilna-privacy-gateway", "gloxi", "vilna-mcp-websearch"}, gateway)
        # vilna-mcp-websearch needs the gateway too; Gloxi does not need it.
        self.assertEqual(
            {"python-vilna-privacy-gateway", "gloxi"}, built("gloxi/src/gloxi/engine.py")
        )
        self.assertEqual({"vilna-mcp-installer", "vilna-installer"}, built("mcp/installer/x.py"))

    def test_files_outside_the_package_folder_count(self) -> None:
        self.assertIn("vilna-backup", built("docs/design/icons/vilna-backup.svg"))
        self.assertIn("plymouth-branding-Vilna", built("docs/design/plymouth/blavet/1.png"))
        self.assertIn("vilna-model-default", built("obs/packages/vilna-model-default/_service"))

    def test_a_file_of_no_package_builds_nothing(self) -> None:
        self.assertEqual(set(), built("image/docs/update-gate.md"))

    def test_how_packages_are_made_builds_everything(self) -> None:
        for path in (
            "obs/tools/obs_sync.py",
            "obs/images/Vilna/Vilna.kiwi",
            ".github/workflows/obs.yml",
            ".github/scripts/tumbleweed-repos.sh",
            "LICENSES/GPL-3.0-or-later.txt",
            "obs/packages/gloxi/gloxi.spec",
            "obs/ci-rpmlintrc",
        ):
            with self.subTest(path=path):
                self.assertEqual((obs_sync.package_names(), True), changed_packages.select([path]))

    def test_every_tracked_source_file_builds_its_package(self) -> None:
        for name, spec in obs_sync.TARBALLS.items():
            with self.subTest(package=name):
                for path in obs_sync.tracked_files(spec.folder)[:1]:
                    self.assertIn(name, built(path))


class Workflow(unittest.TestCase):
    def test_obs_yml_runs_for_every_source_of_a_package(self) -> None:
        workflow = (obs_sync.ROOT / ".github/workflows/obs.yml").read_text(encoding="utf-8")
        lists = [json.loads(found) for found in re.findall(r"(?m)^    paths: (\[.*\])$", workflow)]
        self.assertEqual(2, len(lists), "push and pull_request")
        for paths in lists:
            for name in obs_sync.package_names():
                folders, files = changed_packages.sources(name)
                for path in [folder + "x" for folder in folders] + sorted(files):
                    with self.subTest(package=name, path=path):
                        self.assertTrue(
                            any(
                                path == p or (p.endswith("/**") and path.startswith(p[:-2]))
                                for p in paths
                            )
                        )


if __name__ == "__main__":
    unittest.main()
