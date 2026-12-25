# SPDX-License-Identifier: Apache-2.0
"""With ``COMPAT_RESULTS_DIR`` set, write what each scenario did as JSON for the
compatibility matrix (the record of tools/mcp_matrix.py: client "stdio" is its generic stdio client, "goose" the
real Goose).
Without it, nothing is written."""

from __future__ import annotations

import datetime
import json
import os
import subprocess
from importlib import metadata
from pathlib import Path

import pytest

RESULTS: list[dict] = []


def _bridge() -> str:
    here = Path(__file__).resolve().parent
    return os.environ.get("BRIDGE") or str(here.parent / "target" / "debug" / "vilna-agent-bridge")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.when == "call" or (report.when == "setup" and report.skipped):
        result = "pass" if report.passed else "skip" if report.skipped else "fail"
        reason = "" if report.passed else str(report.longrepr)[-300:]
        # A module that drives a real agent says which (``CLIENT``); the rest use the SDK.
        client = getattr(item.module, "CLIENT", "stdio")
        RESULTS.append({"client": client, "scenario": item.name[:80], "result": result,
                        "reason": reason})


def _version(client: str) -> str:
    if client != "goose":
        return "mcp-python-sdk " + metadata.version("mcp")
    try:
        done = subprocess.run([os.environ["GOOSE"], "--version"], capture_output=True, text=True,
                              timeout=10)
        return done.stdout.strip() or "unknown"
    except (KeyError, OSError, subprocess.SubprocessError):
        return "unknown"


def pytest_sessionfinish(session, exitstatus):
    out = os.environ.get("COMPAT_RESULTS_DIR")
    if not out or not RESULTS:
        return
    try:
        server = subprocess.run([_bridge(), "--version"], capture_output=True, text=True,
                                timeout=10).stdout.split()[-1:] or ["unknown"]
        server = server[0]
    except (OSError, subprocess.SubprocessError):
        server = "unknown"
    today = datetime.date.today().isoformat()
    versions = {c: _version(c) for c in {r["client"] for r in RESULTS}}
    rows = [
        {"client_version": versions[r["client"]], "server": "bridge", "server_version": server,
         "date": today, **r}
        for r in RESULTS
    ]
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / f"agent-compat-{today}.json").write_text(
        json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
