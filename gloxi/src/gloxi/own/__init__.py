# SPDX-License-Identifier: GPL-3.0-or-later
"""Gloxi's own R0 functions: arithmetic, units and dates, with no side effects.

The security layer is not asked. ``tools.py`` offers the two functions next
to ``files_*``; ``chat.py`` runs them even when that layer is not running.
"""

from __future__ import annotations

import json
import os
from typing import Any

from gloxi.own.calc import CalcError, calculate, calculate_report
from gloxi.own.dates import DateError, date_math, date_math_report

# Keep both descriptions short: the local model reads every function first
# (about 16 tokens a second on a slow processor, Build14.6).
# Latin-script estimate: characters/4, rounded up, measured on the JSON
# sent to the model (the same rule D93 will make official).
CALCULATE_DESCRIPTION = "Arithmetic and unit conversion (km/mi, C/F, kg/lb, L/gal). Not currency."
DATE_MATH_DESCRIPTION = "Date arithmetic from an ISO date: add/subtract, weekday, difference."

DEFINITIONS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": CALCULATE_DESCRIPTION,
            "parameters": {
                "type": "object",
                "properties": {
                    "expression": {
                        "type": "string",
                        "description": "E.g. '240*15%', '2**8', '10 km to mi'",
                    }
                },
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "date_math",
            "description": DATE_MATH_DESCRIPTION,
            "parameters": {
                "type": "object",
                "properties": {
                    "base": {"type": "string", "description": "ISO date, YYYY-MM-DD"},
                    "op": {
                        "type": "string",
                        "enum": [
                            "add",
                            "subtract",
                            "next_weekday",
                            "this_weekday",
                            "diff",
                            "weekday",
                        ],
                        "description": "add, subtract, next_weekday, this_weekday, diff, weekday",
                    },
                    "days": {"type": "integer", "description": "For add/subtract"},
                    "weeks": {"type": "integer", "description": "For add/subtract"},
                    "months": {
                        "type": "integer",
                        "description": "For add/subtract; end of month stays end",
                    },
                    "weekday": {
                        "type": "string",
                        "description": "monday..sunday, for this_weekday/next_weekday",
                    },
                    "other": {"type": "string", "description": "ISO date, for diff"},
                },
                "required": ["base", "op"],
            },
        },
    },
]

OWN_NAMES = frozenset({"calculate", "date_math"})
MAX_ARGUMENTS_JSON = 4000


def is_own(name: str) -> bool:
    """True when ``name`` is one of Gloxi's own R0 functions."""
    return name in OWN_NAMES


# A description that names the functions of ``gloxi.own.calc``. Off by default: a hint
# in the prompt once made the 4B model worse (PR #689), so it is measured on the
# laptop first (``GLOXI_CALC_FUNCTIONS`` = 1, on one run against one without).
CALCULATE_DESCRIPTION_FUNCTIONS = (
    "Arithmetic, sqrt/round/min/max/avg, compound(p,rate,n), pmt(rate,n,loan), units. No currency."
)
FUNCTIONS_ENV = "GLOXI_CALC_FUNCTIONS"


def definitions() -> list[dict[str, Any]]:
    """The two function definitions, copied so a caller can extend the list."""
    out = [dict(item) for item in DEFINITIONS]
    if os.environ.get(FUNCTIONS_ENV, "").strip().lower() in {"1", "true", "yes", "on"}:
        for item in out:
            fn = item.get("function", {})
            if fn.get("name") == "calculate":
                item["function"] = {**fn, "description": CALCULATE_DESCRIPTION_FUNCTIONS}
    return out


def definitions_json() -> str:
    """The JSON the model is sent for the two functions (stable separators)."""
    return json.dumps(DEFINITIONS, ensure_ascii=False, separators=(",", ":"))


def token_estimate(text: str) -> int:
    """A rounded-up characters/4 estimate for Latin-script tool JSON."""
    if not text:
        return 0
    return (len(text) + 3) // 4


def call(name: str, raw_arguments: str) -> dict[str, Any]:
    """Run an own function from the model's JSON arguments; never raises."""
    report = _run(name, raw_arguments)
    # Always a JSON object the model can read; never a traceback.
    return report


def call_outcome(name: str, raw_arguments: str):
    """The same call as a ``ToolOutcome`` for ``chat.py`` and ``tools.py``."""
    from gloxi.tools import ToolOutcome, _json

    report = _run(name, raw_arguments)
    status = "done" if report.get("status") == "done" else "error"
    message = str(report.get("message") or "")
    return ToolOutcome(
        operation=name if name in OWN_NAMES else name[:64],
        path=None,
        status=status,
        code=status if status == "done" else "error",
        message=message,
        for_model=_json(report),
        label="gloxi",
    )


def error_outcome(name: str, message: str):
    """A refused call when ``FileTools`` is not there to build one."""
    from gloxi.tools import ToolOutcome, _json

    payload = {"status": "error", "message": message}
    short = name if len(name) <= 64 else name[:63] + "…"
    return ToolOutcome(short, None, "error", "error", message, _json(payload), label="gloxi")


def _run(name: str, raw_arguments: str) -> dict[str, Any]:
    if name not in OWN_NAMES:
        return {"status": "error", "message": f"there is no function {name}"}
    if not isinstance(raw_arguments, str):
        return {"status": "error", "message": "the arguments are not valid JSON"}
    if len(raw_arguments) > MAX_ARGUMENTS_JSON:
        return {"status": "error", "message": "the arguments are too long"}
    try:
        args = json.loads(raw_arguments or "{}")
    except (ValueError, RecursionError):
        return {"status": "error", "message": "the arguments are not valid JSON"}
    if not isinstance(args, dict):
        return {"status": "error", "message": "the arguments must be a JSON object"}
    if name == "calculate":
        expression = args.get("expression")
        if not isinstance(expression, str):
            return {"status": "error", "message": "argument 'expression' must be text"}
        extra = [k for k in args if k != "expression"]
        if extra:
            return {"status": "error", "message": f"unknown field: {extra[0]}"}
        return calculate_report(expression)
    return date_math_report(**args)


__all__ = [
    "CALCULATE_DESCRIPTION",
    "DATE_MATH_DESCRIPTION",
    "DEFINITIONS",
    "OWN_NAMES",
    "CalcError",
    "DateError",
    "calculate",
    "call",
    "call_outcome",
    "date_math",
    "definitions",
    "definitions_json",
    "error_outcome",
    "is_own",
    "token_estimate",
]
