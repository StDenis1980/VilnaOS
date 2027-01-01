# SPDX-License-Identifier: GPL-3.0-or-later
"""The guest half of the install check: a confirmed plan and the engine's request.

Runs only inside the test VM of ``image/tools/install_gate.py``, on the live
system, as root. It stands in for the person on the Sandro screen **of that
throw-away VM**: it builds the plan the classic wizard would build ("Erase the
whole disk", TPM2) and hands it to the installed ``vilna-installer-engine``,
which checks it as it checks any plan. Nothing in the product changes.

    install_plan.py --plan /run/vilna-gate/plan.json   # prints the engine's request
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import sys
from pathlib import Path
from typing import Any

from vilna_installer import encryption
from vilna_mcp_installer import machine as machines
from vilna_mcp_installer import plan as plans

# The smallest disk taken for the target: the seed disk of the check is tiny.
MIN_TARGET = 20 * 1024**3
USERNAME = "gate"


def target_of(survey: dict[str, Any]) -> str:
    """The one blank disk of the VM: large enough and not the live medium."""
    found = [
        d["id"]
        for d in survey.get("disks", [])
        if not d.get("boot_medium") and d.get("size", 0) >= MIN_TARGET
    ]
    if len(found) != 1:
        raise SystemExit(f"install_plan: expected one empty disk, found {found}")
    return found[0]


def build(survey: dict[str, Any]) -> dict[str, Any]:
    plan = plans.new_plan()
    plans.set_languages(plan, ["en_US.UTF-8"], ["us"])
    plans.set_network(plan, "offline")
    plans.set_disk(plan, target_of(survey), "replace", survey)
    plans.set_encryption(plan, "tpm2")
    plans.set_user(plan, "Install Gate", USERNAME, "vilna-gate")
    plans.mark_entered(plan, "user")
    plans.set_time(plan, "Etc/UTC", "en_US.UTF-8")
    plans.set_crash_reports(plan, "never")
    plans.acknowledge_recovery_key(plan)
    plan["confirmed_by_user"] = True
    report = plans.validate(plan, survey)
    if not report["valid"]:
        codes = [p["code"] for p in report["problems"]] + report["missing"]
        raise SystemExit(f"install_plan: the plan is not valid: {', '.join(codes)}")
    return plan


def request(path: Path, survey: dict[str, Any]) -> str:
    """Save the plan and give the line the engine reads on its standard input."""
    plans.save(build(survey), path)
    return json.dumps(
        {
            "plan": str(path),
            "plan_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "secrets": {
                "recovery_key": encryption.recovery_key(),
                "user": secrets.token_urlsafe(12),
            },
        }
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--plan", type=Path, required=True)
    args = parser.parse_args(argv)
    survey = machines.survey(machines.Machine().disks())
    print(request(args.plan.resolve(), survey))
    return 0


if __name__ == "__main__":
    sys.exit(main())
