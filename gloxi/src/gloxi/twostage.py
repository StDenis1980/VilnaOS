# SPDX-License-Identifier: GPL-3.0-or-later
"""Two-stage choice of a function: a short list first, then the model picks one.

Gloxi offers the model up to eight program functions; their text is well over
a thousand tokens and the model reads it again whenever the set changes. On a
small processor that is most of the wait for a first answer (#410), and a
small model also picks the wrong one of eight more often than the right one of
three or four (dialog 16/80, honesty 30/90 in the 12.2026 bench).

Here the picker's ranking (``FileTools.shortlist``) gives at most four
candidates. If one is clearly ahead, it is taken. Otherwise the model is asked,
alone and with only their one-line descriptions, to name one or "none"; the
answer must follow a JSON schema whose only values are those names, so it
cannot invent a function. The answer is then given only that function. "none",
no candidate, or an answer that fails: nothing changes and the ordinary set is
offered, as with the flag off.

Off until measured: ``[tools] two_stage_pick`` or ``GLOXI_TWO_STAGE_PICK``.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence

from gloxi import compact
from gloxi.llm import ModelError
from gloxi.tools import FileTools, ProgramOperation

CANDIDATES = 4
NONE = "none"

SYSTEM = (
    "You choose which function would do what the person asks. Answer only with JSON: "
    '{"function": "<name>"} with the name of the one function that fits, or '
    '{"function": "none"} if none of them fits or the person only chats or asks a question.'
)


def schema(names: Sequence[str]) -> dict:
    return {
        "type": "object",
        "properties": {"function": {"type": "string", "enum": [*names, NONE]}},
        "required": ["function"],
        "additionalProperties": False,
    }


def _line(op: ProgramOperation) -> str:
    text = compact.describe(op.tool, op.name, op.description).strip().splitlines()[0]
    return f"- {op.function}: {text[:200]}"


def pick(
    tools: FileTools,
    complete: Callable[[Sequence[dict], dict], str],
    text: str,
) -> ProgramOperation | None:
    """The one program operation to offer for ``text``, or None: offer the usual set."""
    cands = tools.shortlist(text, CANDIDATES)
    if not cands:
        return None
    if len(cands) == 1:
        return cands[0]
    by_name = {op.function: op for op in cands}
    messages = [
        {"role": "system", "content": SYSTEM},
        {
            "role": "user",
            "content": "Functions:\n"
            + "\n".join(_line(op) for op in cands)
            + f"\n\nThe person says: {text}",
        },
    ]
    try:
        raw = complete(messages, schema(list(by_name)))
        chosen = json.loads(raw).get("function")
    except (ModelError, ValueError, AttributeError):
        return None
    return by_name.get(chosen) if isinstance(chosen, str) else None
