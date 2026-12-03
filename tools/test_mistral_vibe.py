#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for tools/mistral_vibe.py and the Vibe start script (no network).

Run: python3 tools/test_mistral_vibe.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import mistral_vibe as mv  # noqa: E402

FILES = mv.PYPI_FILES + "ab/cd/"
START = mv.APP_DIR / "vilna-vibe.sh"


def src(file: str, arch: str = "", sha: str = "0" * 64) -> dict[str, str]:
    return {"arch": arch, "url": FILES + file, "sha256": sha}


def good() -> list[dict[str, str]]:
    return [
        src("mistral_vibe-3.2.0-cp312-abi3-manylinux_2_28_x86_64.whl", "x86_64"),
        src("mistral_vibe-3.2.0-cp312-abi3-manylinux_2_28_aarch64.whl", "aarch64"),
        src("httpx-0.28.1-py3-none-any.whl"),
    ]


class Pins(unittest.TestCase):
    def test_render_parses_back(self) -> None:
        version, sources = mv.parse(mv.render("3.2.0", good()))
        self.assertEqual(version, "3.2.0")
        self.assertEqual(sorted(s["url"] for s in sources), sorted(s["url"] for s in good()))
        self.assertEqual(mv.check(version, sources, "3.2.0"), [])

    def test_native_wheel_without_architecture_is_refused(self) -> None:
        sources = good() + [src("pydantic_core-2.41.5-cp313-cp313-manylinux_2_17_x86_64.whl")]
        self.assertTrue(mv.check("3.2.0", sources, "3.2.0"))

    def test_package_missing_on_one_architecture_is_refused(self) -> None:
        sources = good() + [src("regex-2025.1.1-cp313-cp313-manylinux_2_17_x86_64.whl", "x86_64")]
        self.assertTrue(mv.check("3.2.0", sources, "3.2.0"))

    def test_file_outside_pypi_is_refused(self) -> None:
        sources = good() + [{"arch": "", "url": "https://example.org/x-1.0-py3-none-any.whl", "sha256": "0" * 64}]
        self.assertTrue(mv.check("3.2.0", sources, "3.2.0"))

    def test_metainfo_must_follow_the_pin(self) -> None:
        self.assertTrue(mv.check("3.2.0", good(), "3.1.0"))

    def test_the_committed_pins_are_well_formed(self) -> None:
        version, sources = mv.parse(mv.DEPS.read_text(encoding="utf-8"))
        meta = mv.metainfo_version(mv.METAINFO.read_text(encoding="utf-8"))
        self.assertEqual(mv.check(version, sources, meta), [])


class Telemetry(unittest.TestCase):
    """vilna-vibe.sh turns telemetry off once and keeps the person's choice."""

    def start(self, home: Path) -> str:
        env = dict(os.environ, VIBE_HOME=str(home))
        # /app/bin/vibe is not here, so the script stops after the config step.
        subprocess.run(["sh", str(START), "--version"], env=env, capture_output=True, check=False)
        return (home / "config.toml").read_text(encoding="utf-8")

    def test_first_start_turns_telemetry_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            text = self.start(Path(tmp) / "vibe")
            self.assertRegex(text, r"(?m)^enable_telemetry = false$")

    def test_setting_goes_before_the_tables_and_keeps_the_rest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "config.toml").write_text('active_model = "devstral"\n\n[tools.bash]\npermission = "ask"\n')
            text = self.start(home)
            self.assertLess(text.index("enable_telemetry = false"), text.index("[tools.bash]"))
            self.assertIn('active_model = "devstral"', text)
            self.assertIn('permission = "ask"', text)

    def test_the_persons_choice_is_kept(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "config.toml").write_text("enable_telemetry = true\n")
            self.assertEqual(self.start(home), "enable_telemetry = true\n")


if __name__ == "__main__":
    unittest.main()
