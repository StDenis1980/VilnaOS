# SPDX-License-Identifier: GPL-3.0-or-later
"""The plan of the install check (image/tests/install_plan.py) is one the engine takes."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from vilna_mcp_installer import machine as machines
from vilna_mcp_installer import plan as plans

from vilna_installer import confirm, engine

SCRIPT = Path(__file__).resolve().parents[2] / "image" / "tests" / "install_plan.py"
# The rpm builds the installer alone, without image/.
if not SCRIPT.is_file():
    pytest.skip("not in the repository", allow_module_level=True)
spec = importlib.util.spec_from_file_location("install_plan", SCRIPT)
install_plan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(install_plan)


def survey(*disks: tuple[str, int, bool]) -> dict:
    return {
        "fingerprint": "f",
        "disks": [
            {"id": name, "size": size, "boot_medium": boot, "partitions": []}
            for name, size, boot in disks
        ],
    }


def test_the_engine_takes_the_request(tmp_path):
    empty = machines.DemoMachine("empty").disks()
    seen = machines.survey(empty)
    image = tmp_path / "tik-osimage-Vilna.raw"
    image.write_bytes(b"x")
    line = install_plan.request(tmp_path / "plan.json", seen)
    request = engine.Request.parse(line)
    problems = engine.preflight(
        plans.load(request.plan),
        seen,
        digest=confirm.sha256(request.plan),
        expected=request.plan_sha256,
        tpm=True,
        secrets=request.secrets,
        image=image,
    )
    assert problems == []
    # No secret is in the plan file, only on the engine's standard input.
    saved = request.plan.read_text()
    assert all(value not in saved for value in json.loads(line)["secrets"].values())


@pytest.mark.parametrize(
    "disks",
    [
        [("seed", 16 << 20, False)],
        [("a", 64 << 30, False), ("b", 64 << 30, False)],
        [("live", 64 << 30, True)],
    ],
)
def test_it_erases_nothing_unless_there_is_exactly_one_empty_disk(disks):
    with pytest.raises(SystemExit):
        install_plan.target_of(survey(*disks))
