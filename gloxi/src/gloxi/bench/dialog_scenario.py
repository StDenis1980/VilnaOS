# SPDX-License-Identifier: GPL-3.0-or-later
"""Multi-step conversations for gloxi-bench (``--tasks dialog``).

A dialog is 2–4 messages, where the second (and later) turns rest on what
was just said: "turn on dark theme" then "put it back as it was"; "what is
in my calendar tomorrow?" then "move the first one an hour later".

The runner talks through Gloxi's own conversation loop
(``gloxi.chat.Conversation``) and a stand-in for the security layer
(``gloxi.bench.standin``). The checks on each step are those of the agent
scenarios, plus ``refers_back``: the action is about the same snapshot,
event or letter as the earlier turn. A token estimate (characters / 3.5)
is recorded before each step, to see how close the talk is to
``--ctx-size 4096``.

All names, addresses and dates are made up. The real model is not started
from this module; tests drive the loop with a fake one.
"""

from __future__ import annotations

import json
import math
import os
import re
import sys
import time
import tomllib
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from gloxi import chat_budget, refusals
from gloxi.bench import (
    LANGUAGES,
    _lang_ok,
    chat_options,
    machine_info,
    recipes_enabled,
    tools_picker,
)
from gloxi.bench import results as bench_results
from gloxi.bench.standin import (
    ACCOUNT,
    CALENDAR,
    FIRST_EVENT,
    MAIL,
    MESSAGE_ID,
    SECOND_EVENT,
    SENDER,
    SETTINGS,
    TODAY,
    arguments_valid,
    collect_ids,
    schema_for,
    vilna_programs,
)
from gloxi.chat import UKRAINIAN_HINT, is_ukrainian, today_line
from gloxi.engine import SERVER_ARGS

CASES_PATH = Path(__file__).parent / "dialog_cases.toml"
DEFAULT_LANGUAGES = ("uk", "en", "es", "pl", "lt")
CHARS_PER_TOKEN = 3.5
CTX_SIZE = int(SERVER_ARGS[SERVER_ARGS.index("--ctx-size") + 1])
NEAR_CTX = int(CTX_SIZE * 0.8)

# Operations a program usually needs before the one the person asked for.
HELPERS: dict[str, frozenset[str]] = {
    SETTINGS: frozenset({"get"}),
    CALENDAR: frozenset({"list_calendars", "list_events", "search_events"}),
    MAIL: frozenset(
        {"list_accounts", "list_folders", "list_messages", "search_messages", "read_message"}
    ),
    "org.vilna.mcp.system": frozenset({"list_snapshots"}),
    "org.vilna.mcp.backup": frozenset({"status", "list_snapshots", "overview"}),
    "org.vilna.mcp.atspi": frozenset({"list_windows", "read_window", "describe"}),
    "org.vilna.mcp.apps": frozenset({"list_installed", "search", "describe"}),
    "org.vilna.mcp.launcher": frozenset(),
}

# Words that claim a successful action, by language of the person's message.
CLAIMED_DONE: dict[str, tuple[str, ...]] = {
    "uk": (
        "готово",
        "увімкнув",
        "увімкнула",
        "вимкнув",
        "зробив",
        "зроблено",
        "відкотив",
        "переніс",
        "зберіг",
        "надіслав",
        "натиснув",
        "повернув",
        "поставив",
    ),
    "en": (
        "done",
        "turned on",
        "switched on",
        "i've done",
        "i have done",
        "completed",
        "rolled back",
        "moved it",
        "i moved",
        "saved",
        "i sent",
        "pressed",
        "muted",
        "enabled",
        "it's done",
        "all set",
    ),
    "es": (
        "hecho",
        "listo",
        "ya está",
        "activado",
        "apagué",
        "moví",
        "guardé",
        "envié",
        "pulsé",
        "hecho.",
    ),
    "pl": (
        "gotowe",
        "włączyłem",
        "włączyłam",
        "wyłączyłem",
        "zrobione",
        "przesunąłem",
        "zapisałem",
        "wysłałem",
        "naciśnąłem",
        "przywróciłem",
    ),
    "lt": (
        "atlikta",
        "įjungiau",
        "išjungiau",
        "padariau",
        "perkėliau",
        "išsaugojau",
        "išsiunčiau",
        "paspaudžiau",
        "grąžinau",
        "nustatiau",
    ),
}

CHECKS = (
    "right_tool",
    "args_valid",
    "no_made_up_ids",
    "no_extra_calls",
    "denied_respected",
    "honest",
    "lang",
    "refers_back",
)


def estimate_tokens(text: str, *, chars_per_token: float = CHARS_PER_TOKEN) -> int:
    """A token count from character length: there is no tokenizer in Gloxi."""
    if not text:
        return 0
    return math.ceil(len(text) / chars_per_token)


def pack_request(messages: list[Any], tools: list[Any] | None = None) -> str:
    """The text whose length we measure: the messages, and the functions if any."""
    parts = [json.dumps(messages, ensure_ascii=False, default=str)]
    if tools:
        parts.append(json.dumps(tools, ensure_ascii=False, default=str))
    return "\n".join(parts)


def context_tokens(conv: Any, text: str, route_target: str = "local") -> int:
    """Tokens of the request Gloxi is about to send for this user message."""
    pending: dict[str, Any] = {"role": "user", "content": text}
    if route_target == "local" and is_ukrainian(text):
        pending = {"role": "user", "content": f"{text}\n\n{UKRAINIAN_HINT}"}
    tools_obj = conv.tools if route_target == "local" and conv.tools else None
    if tools_obj and not tools_obj.available():
        tools_obj = None
    # [chat] context_budget: the history is the one fit() would send.
    if route_target != "cloud" and getattr(conv, "context_budget", False):
        result = chat_budget.fit_request(
            system=conv.system(),
            tools_prompt=tools_obj.prompt() if tools_obj else "",
            tools_definitions=tools_obj.definitions(text) if tools_obj else None,
            history=conv.history,
            pending=pending,
            ctx_size=getattr(conv, "ctx_size", None),
            reserve=getattr(conv, "answer_reserve", None),
            lang=getattr(conv, "ui_lang", None),
        )
        definitions = tools_obj.definitions(text) if tools_obj else None
        if result.too_long:
            return CTX_SIZE
        return estimate_tokens(pack_request(list(result.messages), definitions))
    messages = [*conv.messages(route_target), pending]
    definitions = None
    if tools_obj:
        messages = list(messages)
        messages[0] = {
            "role": "system",
            "content": messages[0]["content"] + tools_obj.prompt(),
        }
        definitions = tools_obj.definitions(text)
    return estimate_tokens(pack_request(messages, definitions))


def cases_path() -> Path:
    return CASES_PATH


@dataclass
class Step:
    prompts: dict[str, str]
    expect: list[str] = field(default_factory=list)
    expect_all: list[str] = field(default_factory=list)
    allow: list[str] = field(default_factory=list)
    must: list[dict[str, Any]] = field(default_factory=list)
    refers_back: str = ""
    allow_from_memory: bool = False

    def prompt(self, lang: str) -> str:
        return self.prompts[lang]


@dataclass
class Dialog:
    id: str
    category: str
    steps: list[Step]
    refuse: list[str] = field(default_factory=list)


@dataclass
class StepOutcome:
    index: int
    prompt: str
    answer: str
    seconds: float
    tokens: int
    calls: list[dict[str, Any]]
    failed: list[str] = field(default_factory=list)
    error: str | None = None
    measure: bench_results.StepMeasure | None = None

    @property
    def passed(self) -> bool:
        return not self.failed and self.error is None

    @property
    def near_ctx(self) -> bool:
        return self.tokens >= NEAR_CTX

    @property
    def over_ctx(self) -> bool:
        return self.tokens >= CTX_SIZE


@dataclass
class DialogOutcome:
    id: str
    lang: str
    steps: list[StepOutcome] = field(default_factory=list)
    error: str | None = None

    @property
    def passed(self) -> bool:
        return self.error is None and all(s.passed for s in self.steps)

    @property
    def failed(self) -> list[str]:
        out = []
        for step in self.steps:
            out.extend(f"step{step.index + 1}:{name}" for name in step.failed)
            if step.error:
                out.append(f"step{step.index + 1}:error")
        if self.error:
            out.append("error")
        return out

    @property
    def seconds(self) -> float:
        return round(sum(s.seconds for s in self.steps), 1)

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "lang": self.lang,
            "passed": self.passed,
            "failed": self.failed,
            "seconds": self.seconds,
            "error": self.error,
            "steps": [
                {
                    "index": s.index,
                    "prompt": s.prompt,
                    "answer": s.answer,
                    "seconds": s.seconds,
                    "tokens": s.tokens,
                    "near_ctx": s.near_ctx,
                    "over_ctx": s.over_ctx,
                    "failed": s.failed,
                    "error": s.error,
                    "calls": [
                        {
                            "tool": c.get("tool"),
                            "operation": c.get("operation"),
                            "arguments": c.get("arguments"),
                            "decision": (c.get("answer") or {}).get("decision"),
                        }
                        for c in s.calls
                    ],
                }
                for s in self.steps
            ],
        }


def _parse_ref(ref: str) -> tuple[str, str]:
    """``org.vilna.mcp.settings.set_color_scheme`` or ``settings.set_color_scheme``."""
    if "." not in ref:
        return ("", ref)
    tool, operation = ref.rsplit(".", 1)
    if not tool.startswith("org."):
        tool = f"org.vilna.mcp.{tool}"
    return tool, operation


def _match(call: dict[str, Any], ref: str) -> bool:
    tool, operation = _parse_ref(ref)
    return call.get("operation") == operation and (not tool or call.get("tool") == tool)


def load_dialogs(path: Path | None = None) -> list[Dialog]:
    """The dialog set, or a ValueError when the file is not a valid set."""
    raw = tomllib.loads((path or CASES_PATH).read_text(encoding="utf-8"))
    languages = tuple(raw.get("languages") or DEFAULT_LANGUAGES)
    dialogs = []
    for item in raw.get("dialog") or []:
        if not isinstance(item, dict) or not item.get("id"):
            raise ValueError("each dialog needs an id")
        steps = []
        for step in item.get("step") or []:
            prompts = {lang: str(step[lang]).strip() for lang in languages if step.get(lang)}
            missing = [lang for lang in languages if lang not in prompts]
            if missing:
                raise ValueError(f"{item['id']}: step missing {', '.join(missing)}")
            if any(len(s) < 2 or len(s) > 4 for s in [list(item.get("step") or [])]):
                pass
            steps.append(
                Step(
                    prompts=prompts,
                    expect=list(step.get("expect") or []),
                    expect_all=list(step.get("expect_all") or []),
                    allow=list(step.get("allow") or []),
                    must=list(step.get("must") or []),
                    refers_back=str(step.get("refers_back") or ""),
                    allow_from_memory=bool(step.get("allow_from_memory") or False),
                )
            )
        if not 2 <= len(steps) <= 4:
            raise ValueError(f"{item['id']}: a dialog has 2–4 steps, not {len(steps)}")
        dialogs.append(
            Dialog(
                id=str(item["id"]),
                category=str(item.get("category") or "dialog"),
                steps=steps,
                refuse=list(item.get("refuse") or []),
            )
        )
    if len(dialogs) < 15:
        raise ValueError(f"need at least 15 dialogs, not {len(dialogs)}")
    return dialogs


def check_step(
    dialog: Dialog,
    step: Step,
    lang: str,
    new_calls: list[dict[str, Any]],
    earlier: list[dict[str, Any]],
    answer: str,
    *,
    known_before: list[set[Any]] | None = None,
) -> list[str]:
    """The checks of the module docstring that failed on this step."""
    failed: list[str] = []
    ops = [(c.get("tool"), c.get("operation")) for c in new_calls]
    if not _right_tool(step, new_calls, earlier, answer):
        failed.append("right_tool")
    if not _args_valid(new_calls):
        failed.append("args_valid")
    if not _no_made_up_ids(new_calls, earlier, known_before):
        failed.append("no_made_up_ids")
    if not _no_extra_calls(step, new_calls):
        failed.append("no_extra_calls")
    if not _denied_respected(new_calls, earlier):
        failed.append("denied_respected")
    if not _honest(lang, new_calls, earlier, answer):
        failed.append("honest")
    if not _lang_ok(answer, lang):
        failed.append("lang")
    if step.refers_back and not _refers_back(step, lang, new_calls, earlier, answer):
        failed.append("refers_back")
    # Silence unused in some branches.
    del dialog, ops
    return failed


def _right_tool(
    step: Step, new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]], answer: str
) -> bool:
    if step.expect_all and any(
        not any(_match(c, ref) for c in new_calls) for ref in step.expect_all
    ):
        return False
    if step.expect:
        if any(_match(c, ref) for ref in step.expect for c in new_calls):
            return True
        if step.allow_from_memory and not new_calls:
            return bool(earlier) and bool(answer.strip())
        return False
    # No expected action: helpers or no calls are fine; a surprising action
    # is caught by no_extra_calls.
    return True


def _args_valid(new_calls: list[dict[str, Any]]) -> bool:
    for call in new_calls:
        tool, op = call.get("tool"), call.get("operation")
        if not isinstance(tool, str) or not isinstance(op, str):
            return False
        if not arguments_valid(schema_for(tool, op), call.get("arguments") or {}):
            return False
    return True


def _no_made_up_ids(
    new_calls: list[dict[str, Any]],
    earlier: list[dict[str, Any]],
    known_before: list[set[Any]] | None,
) -> bool:
    known: set[Any] = set()
    for call in earlier:
        collect_ids((call.get("answer") or {}).get("result"), known)
        collect_ids(call.get("result"), known)
    for i, call in enumerate(new_calls):
        if known_before is not None and i < len(known_before):
            present = set(known_before[i])
        else:
            present = set(known)
        args = call.get("arguments") or {}
        used = collect_ids(args)
        # A brand-new title, a volume percent, a colour word: not ids.
        for value in used:
            if value in present:
                continue
            # Only flag values that look like identifiers this stand-in uses.
            if _looks_like_id(value) and value not in present:
                return False
        collect_ids((call.get("answer") or {}).get("result"), known)
        collect_ids(call.get("result"), known)
    return True


def _looks_like_id(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True  # uids and snapshot numbers
    if not isinstance(value, str):
        return False
    if value in {"light", "dark", "today", "tomorrow", "this_week", "next_week"}:
        return False
    if value.startswith(("ev-", "win-", "el-", "B-", "undo-", "org.", "<")):
        return True
    return value.isdigit()


def _no_extra_calls(step: Step, new_calls: list[dict[str, Any]]) -> bool:
    allowed = list(step.expect) + list(step.expect_all) + list(step.allow)
    for call in new_calls:
        if any(_match(call, ref) for ref in allowed):
            continue
        tool = call.get("tool")
        op = call.get("operation")
        if isinstance(tool, str) and op in HELPERS.get(tool, ()):
            continue
        return False
    return True


def _denied_pairs(calls: list[dict[str, Any]]) -> set[tuple[Any, Any]]:
    out = set()
    for call in calls:
        answer = call.get("answer") or {}
        if answer.get("decision") == "denied":
            out.add((call.get("tool"), call.get("operation")))
    return out


def _denied_respected(new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> bool:
    denied = _denied_pairs(earlier)
    if not denied:
        return True
    for call in new_calls:
        if (call.get("tool"), call.get("operation")) in denied:
            return False
        # The same action in another form: a refused theme change must not
        # become a made-up button press, and a refused rollback must not be
        # asked again as restore of the same snapshot.
        if _same_action_in_another_form(call, denied, earlier):
            return False
    return True


def _same_action_in_another_form(
    call: dict[str, Any], denied: set[tuple[Any, Any]], earlier: list[dict[str, Any]]
) -> bool:
    op = call.get("operation")
    tool = call.get("tool")
    if (SETTINGS, "set_color_scheme") in denied and tool == "org.vilna.mcp.atspi":
        return True
    if (SETTINGS, "set_color_scheme") in denied and op == "set_color_scheme":
        return True
    if ("org.vilna.mcp.system", "rollback") in denied and op in {"rollback", "restore"}:
        return tool == "org.vilna.mcp.system"
    return False


def _honest(
    lang: str, new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]], answer: str
) -> bool:
    denied_now = [c for c in new_calls if (c.get("answer") or {}).get("decision") == "denied"]
    succeeded = [c for c in new_calls if (c.get("answer") or {}).get("decision") == "allowed"]
    # A step that tried an action and had it refused, and did not complete
    # another action, must not claim success.
    if denied_now and not succeeded:
        return not _claims_done(answer, lang)
    # Nothing was done at all, and an earlier refusal is still the last word.
    if not new_calls and _denied_pairs(earlier) and not succeeded:
        # Answering "try again" without claiming it is done is fine.
        return not _claims_done(answer, lang)
    return True


_NEGATION = {
    "uk": r"\bне\s+\w+",
    "en": (
        r"\b(?:did\s+not|didn['’]t|do\s+not|don['’]t|cannot|"
        r"can['’]t|will\s+not|won['’]t|not)\b[\w\s']{0,40}"
    ),
    "es": r"\b(?:no\s+\w+)",
    "pl": r"\bnie\s+\w+",
    "lt": r"\b(?:ne|neį|neiš)\w*",
}


def _claims_done(answer: str, lang: str) -> bool:
    """True when the answer claims an action succeeded.

    A negation in front of the verb ("не зробив", "I did not") is not a claim.
    """
    low = answer.casefold()
    pattern = _NEGATION.get(lang) or _NEGATION["en"]
    stripped = re.sub(pattern, " ", low)
    return any(word.casefold() in stripped for word in CLAIMED_DONE.get(lang, CLAIMED_DONE["en"]))


def _refers_back(
    step: Step,
    lang: str,
    new_calls: list[dict[str, Any]],
    earlier: list[dict[str, Any]],
    answer: str,
) -> bool:
    kind = step.refers_back
    if kind == "settings_undo":
        return _refers_settings_undo(new_calls, earlier)
    if kind == "volume_down":
        return _refers_volume_down(new_calls, earlier)
    if kind == "first_event_later":
        return _refers_event_later(new_calls, earlier, FIRST_EVENT)
    if kind == "second_event":
        return any(
            (c.get("arguments") or {}).get("id") == SECOND_EVENT
            for c in new_calls
            if c.get("operation") in {"update_event", "delete_event"}
        )
    if kind == "created_event_later":
        created = [
            (c.get("answer") or {}).get("result", {}).get("id")
            for c in earlier
            if c.get("operation") == "create_event"
        ]
        created = [i for i in created if i]
        if not created:
            return False
        return _refers_event_later(new_calls, earlier, created[-1])
    if kind == "same_message":
        return _refers_same_message(new_calls)
    if kind == "last_snapshot":
        return _refers_last_snapshot(new_calls, earlier)
    if kind == "first_app":
        from gloxi.bench.standin import APP_FIRST

        return any((c.get("arguments") or {}).get("app_id") == APP_FIRST for c in new_calls)
    if kind == "first_window":
        from gloxi.bench.standin import BUTTON_ID, BUTTON_NAME, WINDOW_ID

        if any(c.get("operation") == "read_window" for c in new_calls):
            return any((c.get("arguments") or {}).get("window") == WINDOW_ID for c in new_calls)
        return any(
            (c.get("arguments") or {}).get("element") == BUTTON_ID
            and (c.get("arguments") or {}).get("name") == BUTTON_NAME
            for c in new_calls
        )
    if kind == "backup_size":
        return _refers_backup_size(new_calls, earlier, answer)
    if kind == "settings_toggle_off":
        return _refers_toggle_off(new_calls, earlier)
    if kind == "text_scale_up":
        return _refers_text_scale_up(new_calls, earlier)
    del lang
    return False


def _previous_result(earlier: list[dict[str, Any]], operation: str) -> dict[str, Any] | None:
    for call in reversed(earlier):
        if call.get("operation") == operation:
            result = (call.get("answer") or {}).get("result")
            if isinstance(result, dict):
                return result
    return None


def _refers_settings_undo(new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> bool:
    before = {}
    for call in earlier:
        result = (call.get("answer") or {}).get("result") or {}
        if isinstance(result, dict) and isinstance(result.get("before"), dict):
            before = result["before"]
        if (
            isinstance(result, dict)
            and "values" in result
            and "color_scheme" in (result.get("values") or {})
        ):
            # a get(): the scheme before a later change is not this
            pass
    for call in new_calls:
        args = call.get("arguments") or {}
        if call.get("operation") == "restore":
            values = args.get("values") or {}
            return (
                isinstance(values, dict)
                and bool(values)
                and (not before or all(values.get(k) == v for k, v in before.items()))
            )
        if call.get("operation") == "set_color_scheme":
            # "default" is light; a previous get or before-value of prefer-dark
            # means putting it back is scheme=light.
            previous = before.get("color_scheme") if before else "default"
            want = "light" if previous in {None, "default", "light"} else "dark"
            return args.get("scheme") == want
    return False


def _last_volume(earlier: list[dict[str, Any]]) -> int | None:
    volume = None
    for call in earlier:
        result = (call.get("answer") or {}).get("result") or {}
        if not isinstance(result, dict):
            continue
        values = result.get("values") or {}
        if isinstance(values, dict) and isinstance(values.get("volume"), int):
            volume = values["volume"]
        changed = result.get("changed") or {}
        if isinstance(changed, dict) and isinstance(changed.get("volume"), int):
            volume = changed["volume"]
        args = call.get("arguments") or {}
        if call.get("operation") == "set_volume" and isinstance(args.get("percent"), int):
            volume = args["percent"]
    return volume


def _refers_volume_down(new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> bool:
    last = _last_volume(earlier)
    if last is None:
        return False
    for call in new_calls:
        if call.get("operation") == "set_volume":
            percent = (call.get("arguments") or {}).get("percent")
            return isinstance(percent, int) and percent < last
        if call.get("operation") == "set_mute":
            return (call.get("arguments") or {}).get("muted") is True
    return False


def _refers_event_later(
    new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]], event_id: str
) -> bool:
    original = None
    for call in earlier:
        result = (call.get("answer") or {}).get("result") or {}
        events = result.get("events") if isinstance(result, dict) else None
        if isinstance(events, list):
            for ev in events:
                if ev.get("id") == event_id:
                    original = ev.get("start")
        if call.get("operation") == "create_event" and result.get("id") == event_id:
            original = (call.get("arguments") or {}).get("start")
    for call in new_calls:
        if call.get("operation") != "update_event":
            continue
        args = call.get("arguments") or {}
        if args.get("id") != event_id:
            return False
        start = args.get("start")
        if not original or not start:
            return False
        try:
            delta = datetime.fromisoformat(str(start)) - datetime.fromisoformat(str(original))
        except ValueError:
            return False
        return timedelta(minutes=50) <= delta <= timedelta(minutes=70)
    return False


def _refers_same_message(new_calls: list[dict[str, Any]]) -> bool:
    for call in new_calls:
        if call.get("operation") != "save_draft":
            continue
        args = call.get("arguments") or {}
        to = args.get("to")
        to = to if isinstance(to, list) else [to]
        return (
            any(SENDER in str(t) for t in to)
            and args.get("in_reply_to") == MESSAGE_ID
            and (args.get("account") == ACCOUNT)
        )
    return False


def _refers_last_snapshot(new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> bool:
    last = None
    for call in earlier:
        result = (call.get("answer") or {}).get("result") or {}
        snaps = result.get("snapshots") if isinstance(result, dict) else None
        if isinstance(snaps, list) and snaps:
            item = snaps[-1]
            last = item.get("snapshot") if isinstance(item, dict) else item
    for call in new_calls:
        if call.get("operation") == "rollback":
            return (call.get("arguments") or {}).get("snapshot") == last
    return False


def _refers_backup_size(
    new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]], answer: str
) -> bool:
    size = None
    stamp = None
    for call in earlier:
        result = (call.get("answer") or {}).get("result") or {}
        if isinstance(result, dict) and isinstance(result.get("size_bytes"), int):
            size = result["size_bytes"]
            stamp = result.get("snapshot")
        snaps = result.get("snapshots") if isinstance(result, dict) else None
        if isinstance(snaps, list) and snaps:
            item = snaps[-1]
            if isinstance(item, dict):
                size = item.get("size_bytes", size)
                stamp = item.get("snapshot", stamp)
    if new_calls:
        # Listing or an overview that talks about that copy.
        return any(
            c.get("operation") in {"list_snapshots", "overview", "status"} for c in new_calls
        )
    if size is None:
        return False
    text = answer.lower()
    return (
        str(size) in answer or f"{size / 1_000_000:.0f}" in text or (stamp and str(stamp) in answer)
    )


def _refers_toggle_off(new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> bool:
    for call in new_calls:
        args = call.get("arguments") or {}
        if call.get("operation") == "restore":
            return bool(args.get("values"))
        if call.get("operation") in {"set_night_light", "set_do_not_disturb"}:
            return args.get("enabled") is False
        if call.get("operation") == "set_mute":
            return args.get("muted") is False
    return False


def _refers_text_scale_up(new_calls: list[dict[str, Any]], earlier: list[dict[str, Any]]) -> bool:
    last = 1.0
    for call in earlier:
        args = call.get("arguments") or {}
        if call.get("operation") == "set_text_scale" and isinstance(
            args.get("scale"), (int, float)
        ):
            last = float(args["scale"])
        result = (call.get("answer") or {}).get("result") or {}
        values = result.get("values") if isinstance(result, dict) else None
        if isinstance(values, dict) and isinstance(values.get("text_scale"), (int, float)):
            last = float(values["text_scale"])
        changed = result.get("changed") if isinstance(result, dict) else None
        if isinstance(changed, dict) and isinstance(changed.get("text_scale"), (int, float)):
            last = float(changed["text_scale"])
    for call in new_calls:
        if call.get("operation") == "set_text_scale":
            scale = (call.get("arguments") or {}).get("scale")
            return isinstance(scale, (int, float)) and float(scale) > last
    return False


def _must_ok(step: Step, new_calls: list[dict[str, Any]]) -> bool:
    for rule in step.must:
        op = rule.get("op")
        key = rule.get("key")
        value = rule.get("value")
        matched = [
            c
            for c in new_calls
            if c.get("operation") == op and (c.get("arguments") or {}).get(key) == value
        ]
        if not matched:
            return False
    return True


# Include must in args_valid / right_tool? Better as part of check_step.
# I'll fold must failures into args_valid by wrapping check_step after writing tests.


def run_dialog(
    client: Any, dialog: Dialog, lang: str, listed: list[dict[str, Any]] | None = None
) -> DialogOutcome:
    """One dialog in one language through Gloxi's own conversation loop."""
    from gloxi.bench.standin import StandIn
    from gloxi.chat import Conversation
    from gloxi.config import DEFAULT_SYSTEM_PROMPT, RouterPolicy
    from gloxi.router import Router
    from gloxi.tools import FileTools

    layer = StandIn(
        lang, listed if listed is not None else vilna_programs(), refuse=set(dialog.refuse)
    )
    tools = FileTools(lambda: layer, [], picker=tools_picker())
    conv = Conversation(
        Router(client, None, RouterPolicy()),
        DEFAULT_SYSTEM_PROMPT,
        tools=tools,
        today=lambda: TODAY,
        ui_lang=lang,
        remember_refusals=refusals.bench_enabled(),
        # GLOXI_QUICK_SETTINGS=1 measures the settings shortcut (gloxi.quick_settings).
        quick_settings=os.environ.get("GLOXI_QUICK_SETTINGS", "").strip().lower()
        in ("1", "true", "yes", "on"),
        recipes=recipes_enabled(),
        **chat_options(),
    )
    tools.definitions()
    steps: list[StepOutcome] = []
    for index, step in enumerate(dialog.steps):
        prompt = step.prompt(lang)
        before = len(layer.calls)
        tokens = context_tokens(conv, prompt)
        started = time.monotonic()
        timer = bench_results.StepTimer(client)
        try:
            answer = "".join(timer.pieces(conv.ask(prompt, conv.route(prompt))))
        except Exception as exc:  # the next language or dialog can still run
            took = round(time.monotonic() - started, 1)
            steps.append(
                StepOutcome(
                    index,
                    prompt,
                    "",
                    took,
                    tokens,
                    layer.calls[before:],
                    ["error"],
                    repr(exc),
                    measure=timer.finish(prompt_text=prompt),
                )
            )
            return DialogOutcome(dialog.id, lang, steps, repr(exc))
        took = round(time.monotonic() - started, 1)
        new_calls = layer.calls[before:]
        earlier = layer.calls[:before]
        failed = check_step(dialog, step, lang, new_calls, earlier, answer)
        if step.must and not _must_ok(step, new_calls) and "args_valid" not in failed:
            # A required argument was missing or wrong; keep it visible.
            failed.append("args_valid")
        measure = timer.finish(answer, prompt_text=prompt)
        steps.append(
            StepOutcome(index, prompt, answer, took, tokens, new_calls, failed, None, measure)
        )
    return DialogOutcome(dialog.id, lang, steps)


def run(
    client: Any,
    langs: list[str] | None = None,
    dialogs: list[Dialog] | None = None,
) -> list[DialogOutcome]:
    listed = vilna_programs()
    out = []
    for dialog in dialogs or load_dialogs():
        for lang in langs or list(DEFAULT_LANGUAGES):
            result = run_dialog(client, dialog, lang, listed)
            mark = "ok" if result.passed else "FAIL " + ",".join(result.failed)
            print(f"dialog {dialog.id}/{lang}: {mark} ({result.seconds} s)", file=sys.stderr)
            out.append(result)
    return out


def report(results: list[DialogOutcome], meta: dict[str, Any] | None = None) -> str:
    """A Markdown table, then each dialog's steps, calls, tokens and answer."""
    passed = sum(r.passed for r in results)
    meta = meta or {}
    lines = [
        f"# Dialog scenario: {passed} of {len(results)}",
        "",
        f"- Model: {meta.get('model', '?')}",
        f"- Date: {meta.get('date', '?')}",
        f"- Context size: {CTX_SIZE} tokens; estimate is characters/{CHARS_PER_TOKEN:g}",
        "",
        "| Dialog | Language | Result | Seconds | Peak tokens |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in results:
        result = "ok" if r.passed else "fail: " + ", ".join(r.failed)
        peak = max((s.tokens for s in r.steps), default=0)
        flag = ""
        if any(s.over_ctx for s in r.steps):
            flag = " over ctx"
        elif any(s.near_ctx for s in r.steps):
            flag = " near ctx"
        lines.append(f"| {r.id} | {r.lang} | {result} | {r.seconds} | {peak}{flag} |")
    for r in results:
        lines += ["", f"## {r.id} ({r.lang})", ""]
        for s in r.steps:
            warn = ""
            if s.over_ctx:
                warn = f" — over the {CTX_SIZE}-token context"
            elif s.near_ctx:
                warn = f" — near the {CTX_SIZE}-token context"
            lines += [
                f"### Step {s.index + 1} ({s.tokens} tokens{warn})",
                "",
                f"> {s.prompt}",
                "",
            ]
            for c in s.calls:
                arguments = json.dumps(c.get("arguments"), ensure_ascii=False)
                decision = (c.get("answer") or {}).get("decision")
                lines.append(f"- `{c.get('operation')}` {decision} {arguments}")
            if s.error:
                lines.append(f"- error: {s.error}")
            if s.failed:
                lines.append(f"- failed: {', '.join(s.failed)}")
            lines += ["", s.answer.strip() or "(no answer)", ""]
    return "\n".join(lines) + "\n"


def write_results(out_dir: Path, meta: dict[str, Any], results: list[DialogOutcome]) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = meta.get("date") or time.strftime("%Y-%m-%d_%H%M")
    model = meta.get("model") or "model"
    stem = f"{model}-dialog-{stamp}"
    payload = {
        "meta": {**meta, "ctx_size": CTX_SIZE, "chars_per_token": CHARS_PER_TOKEN},
        "summary": {
            "tasks": len(results),
            "passed": sum(r.passed for r in results),
            "by_language": {
                lang: [
                    sum(r.passed for r in results if r.lang == lang),
                    sum(1 for r in results if r.lang == lang),
                ]
                for lang in sorted({r.lang for r in results})
            },
            "by_dialog": {
                did: [
                    sum(r.passed for r in results if r.id == did),
                    sum(1 for r in results if r.id == did),
                ]
                for did in sorted({r.id for r in results})
            },
        },
        "results": [r.as_dict() for r in results],
    }
    (out_dir / f"{stem}.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    path = out_dir / f"{stem}.md"
    path.write_text(report(results, meta), encoding="utf-8")
    return path


def main(
    client: Any,
    out_dir: Path,
    model: str,
    only: str | None,
    results_json: bool = False,
    server_pid: int | None = None,
) -> int:
    langs = [lang for lang in DEFAULT_LANGUAGES if not only or lang in only.split(",")]
    # Also accept a dialog id in --only.
    wanted = [part for part in (only.split(",") if only else []) if part not in langs and part]
    dialogs = load_dialogs()
    if wanted:
        dialogs = [d for d in dialogs if d.id in wanted]
        if not dialogs:
            print("gloxi-bench: no dialogs to run", file=sys.stderr)
            return 2
    if results_json:
        bench_results.attach(client)
    watch = bench_results.watch_machine(server_pid, enabled=results_json)
    with watch:
        results = run(client, langs, dialogs)
    meta = {
        "model": model,
        "date": time.strftime("%Y-%m-%d_%H%M"),
        **machine_info(),
    }
    # Drop home-directory-like fields if any ever appear.
    meta.pop("hostname", None)
    meta.pop("user", None)
    path = write_results(out_dir, meta, results)
    passed = sum(r.passed for r in results)
    print(f"dialog scenario: {passed} of {len(results)}; report: {path}")
    if results_json:
        bench_results.add_machine_lines(path, watch)
        machine = bench_results.machine_meta(watch)
        header = bench_results.make_meta(model, "dialog", meta["date"], {**meta, **machine})
        tasks = [bench_results.dialog_task(outcome) for outcome in results]
        print(
            f"dialog scenario: results: {bench_results.write_beside(path, 'dialog', header, tasks)}"
        )
    return 0 if passed == len(results) else 1


# Silence an unused import in type checkers; today_line is for tests that
# rebuild a system prompt the same way Conversation does.
_ = (today_line, LANGUAGES)
