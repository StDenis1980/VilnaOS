# SPDX-License-Identifier: Apache-2.0
"""With ``COMPAT_RESULTS_DIR`` set, write what each scenario did as JSON for the
compatibility matrix (the record of tools/mcp_matrix.py: client "stdio" is its generic stdio client).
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
        RESULTS.append({"scenario": item.name[:80], "result": result, "reason": reason})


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
    rows = [
        {"client": "stdio", "client_version": "mcp-python-sdk " + metadata.version("mcp"),
         "server": "bridge", "server_version": server, "date": today, **r}
        for r in RESULTS
    ]
    Path(out).mkdir(parents=True, exist_ok=True)
    (Path(out) / f"mcp-python-sdk-{today}.json").write_text(
        json.dumps(rows, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
