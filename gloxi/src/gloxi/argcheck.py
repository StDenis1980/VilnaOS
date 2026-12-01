# SPDX-License-Identifier: GPL-3.0-or-later
"""Check and normalize function-call arguments before they reach the security layer.

The model sometimes sends the wrong types, a made-up snapshot or window id,
or a date that is almost ISO 8601. This module checks a call against the
JSON Schema subset our programs use, fixes only unambiguous values, and
returns a short English message the model can use for one correction attempt.
Nothing here talks to a program or to the security layer.
"""

from __future__ import annotations

import json
import math
import os
import re
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

# Structural limits: a 1 MB string or 1000-deep object must fail cleanly.
MAX_JSON_CHARS = 400_000
MAX_STRING_CHARS = 100_000
MAX_DEPTH = 32
MAX_LIST_ITEMS = 1_000
MAX_OBJECT_KEYS = 200
MAX_ID_CHARS = 256
# How many allowed values to show the model in one message.
MAX_LISTED_VALUES = 20

# Argument names that only make sense if the value was seen in this conversation.
IDENTIFIER_KEYS = frozenset(
    {
        "snapshot",
        "uid",
        "window",
        "element",
        "button",
        "button_id",
        "window_id",
        "id",
    }
)
# Keys harvested from program results into the set of seen values.
COLLECT_KEYS = IDENTIFIER_KEYS
# Backup restore accepts this without a prior list_snapshots result.
LATEST_SNAPSHOT = "latest"
# Gloxi adds this field; programs do not. A missing reason is filled in later.
REASON_KEY = "reason"

# Bidi overrides and isolates: they can spoof a path or an id. Implicit
# Arabic or Hebrew letters are not in this set.
_BIDI_FORMAT = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)

_ISO_DATE = re.compile(r"\A(\d{4})-(\d{2})-(\d{2})\Z")
_ISO_DATE_TIME = re.compile(
    r"\A(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})"
    r"(?::(\d{2})(?:\.\d{1,9})?)?(Z|[+-]\d{2}:\d{2})?\Z"
)
_WHOLE_INT = re.compile(r"\A-?\d+\Z")
_DECIMAL = re.compile(r"\A-?\d+\.\d+\Z")
_SCIENTIFIC = re.compile(r"\A-?\d+(\.\d+)?[eE][+-]?\d+\Z")
_JSON_CONSTANTS = frozenset({"NaN", "Infinity", "-Infinity"})


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a check: normalized arguments, or a message for the model."""

    ok: bool
    arguments: dict[str, Any] | None
    message: str = ""

    def __bool__(self) -> bool:
        return self.ok


def _ok(arguments: dict[str, Any]) -> CheckResult:
    return CheckResult(True, arguments, "")


def _bad(message: str) -> CheckResult:
    return CheckResult(False, None, message)


@dataclass
class SeenIds:
    """Values that already appeared in this conversation's function results.

    Membership is a single set, as the caller interface describes. The origin
    of each value is kept only to word the model's error message precisely.
    """

    _values: dict[str, str] = field(default_factory=dict)  # canonical → source
    _by_key: dict[str, dict[str, str]] = field(default_factory=dict)

    def add(self, value: object, source: str = "", key: str = "") -> None:
        token = _canonical(value)
        if not token or len(token) > MAX_ID_CHARS:
            return
        if token not in self._values or source:
            self._values[token] = source
        if key:
            slot = self._by_key.setdefault(key, {})
            if token not in slot or source:
                slot[token] = source

    def update_from(self, result: object, source: str = "") -> None:
        """Collect identifier values from a program result."""
        _collect(result, self, source, 0)

    def __contains__(self, value: object) -> bool:
        return _canonical(value) in self._values

    def __len__(self) -> int:
        return len(self._values)

    def listed(self, key: str = "", *, typ: str | None = None) -> list[str]:
        """Values to show the model, preferring those collected under *key*."""
        pool = self._by_key.get(key) if key and key in self._by_key else self._values
        if not pool:
            pool = self._values
        items = list(pool)
        if typ == "integer":
            items = [v for v in items if _WHOLE_INT.fullmatch(v) and not v.startswith("-")]
        return items

    def source_of(self, key: str, values: Sequence[str]) -> str:
        origins = {self._by_key.get(key, self._values).get(v, "") for v in values}
        origins.discard("")
        if len(origins) == 1:
            return next(iter(origins))
        # Fall back to any single origin recorded on the flat set.
        flat = {self._values.get(v, "") for v in values}
        flat.discard("")
        return next(iter(flat)) if len(flat) == 1 else ""


class RetryGate:
    """One correction attempt per function name in one user turn."""

    def __init__(self) -> None:
        self._failures: dict[tuple[int, str], int] = {}

    def record_failure(self, user_turn: int, name: str) -> int:
        """Record a failed check. Returns how many failures this call has now."""
        key = (max(0, user_turn), name)
        self._failures[key] = self._failures.get(key, 0) + 1
        return self._failures[key]

    def correction_message(self, user_turn: int, name: str, message: str) -> str:
        """The message for the model; after the one retry, say the call was not sent."""
        count = self.record_failure(user_turn, name)
        if count <= 1:
            return message
        return f"{message}. This was the correction attempt; the call was not sent"

    def clear(self) -> None:
        self._failures.clear()


def check_raw(raw: str | None, schema: Mapping[str, Any], **kwargs: Any) -> CheckResult:
    """Parse a JSON argument string, then check it."""
    text = raw if raw is not None else "{}"
    if not isinstance(text, str):
        return _bad("the arguments are not valid JSON")
    if len(text) > MAX_JSON_CHARS:
        return _bad("the arguments are too large")
    try:
        value = json.loads(text, parse_constant=_reject_constant)
    except RecursionError:
        return _bad("the arguments nest too deeply")
    except (ValueError, TypeError, OverflowError):
        return _bad("the arguments are not valid JSON")
    return check(value, schema, **kwargs)


def check(
    arguments: object,
    schema: Mapping[str, Any],
    *,
    seen: SeenIds | Collection[object] | None = None,
    roots: Sequence[Path] = (),
    home: Path | None = None,
    path_keys: Collection[str] | None = None,
    identifier_keys: Collection[str] | None = None,
    allow_reason: bool = True,
) -> CheckResult:
    """Validate and normalize *arguments* against *schema*.

    Safe normalizations (only when unambiguous): enum letter-case, a number
    written as a string, ``YYYY-MM-DD HH:MM`` to ISO 8601, and a path relative
    to a single allowed folder made absolute. Anything ambiguous is an error.

    *seen* is the set of identifier values already returned in this
    conversation. ``None`` skips the identifier check (schema-only tests).
    An empty set rejects unknown identifiers, except the snapshot value
    ``latest``.
    """
    if not isinstance(schema, Mapping):
        return _bad("the function has no argument schema")
    if not isinstance(arguments, dict):
        return _bad("the arguments must be a JSON object")
    problem = _structure_problem(arguments, 0)
    if problem:
        return _bad(problem)

    seen_ids = _as_seen(seen)
    ids = frozenset(identifier_keys) if identifier_keys is not None else IDENTIFIER_KEYS
    paths = set(path_keys or ()) | _infer_path_keys(schema)

    properties = schema.get("properties") or {}
    if not isinstance(properties, Mapping):
        properties = {}
    required = [r for r in (schema.get("required") or []) if isinstance(r, str)]
    if allow_reason:
        required = [r for r in required if r != REASON_KEY]
    additional = schema.get("additionalProperties", True)

    missing = [k for k in required if k not in arguments]
    if missing:
        names = ", ".join(f"'{k}'" for k in missing)
        if len(missing) == 1:
            return _bad(f"missing argument {names}")
        return _bad(f"missing arguments {names}")

    extra = [k for k in arguments if k not in properties]
    if allow_reason:
        extra = [k for k in extra if k != REASON_KEY]
    if extra and additional is False:
        names = ", ".join(f"'{k}'" for k in extra)
        if len(extra) == 1:
            return _bad(f"unknown argument {names}")
        return _bad(f"unknown arguments {names}")

    out: dict[str, Any] = {}
    for key, value in arguments.items():
        if key == REASON_KEY:
            # A missing or oddly typed reason is filled in later; do not fail the call.
            if isinstance(value, str):
                cleaned = _plain_line(value)
                if cleaned:
                    out[key] = cleaned
            continue
        if _has_bidi(key) or not _plain_key(key):
            return _bad("an argument name contains disallowed characters")
        prop = properties.get(key)
        if prop is None:
            if additional is False:
                return _bad(f"unknown argument '{key}'")
            extra_schema = additional if isinstance(additional, Mapping) else None
            checked = _check_value(
                key,
                value,
                extra_schema or {},
                seen=seen_ids,
                roots=roots,
                home=home,
                path_keys=paths,
                identifier_keys=ids,
                depth=1,
            )
            if not checked.ok:
                return checked
            out[key] = checked.arguments[key] if checked.arguments is not None else value
            continue
        if not isinstance(prop, Mapping):
            prop = {}
        checked = _check_value(
            key,
            value,
            prop,
            seen=seen_ids,
            roots=roots,
            home=home,
            path_keys=paths,
            identifier_keys=ids,
            depth=1,
        )
        if not checked.ok:
            return checked
        assert checked.arguments is not None
        out[key] = checked.arguments[key]
    return _ok(out)


def files_schema(
    params: Mapping[str, Mapping[str, Any]],
    *,
    required: Iterable[str] | None = None,
) -> dict[str, Any]:
    """JSON Schema for a built-in files_* operation (from ``Operation.params``)."""
    keys = list(params)
    return {
        "type": "object",
        "properties": {**params, REASON_KEY: {"type": "string"}},
        "required": list(required) if required is not None else keys,
        "additionalProperties": True,
    }


# --- value checks -------------------------------------------------------------


def _check_value(
    key: str,
    value: Any,
    prop: Mapping[str, Any],
    *,
    seen: SeenIds | None,
    roots: Sequence[Path],
    home: Path | None,
    path_keys: Collection[str],
    identifier_keys: Collection[str],
    depth: int,
) -> CheckResult:
    if depth > MAX_DEPTH:
        return _bad("the arguments nest too deeply")
    problem = _structure_problem(value, depth)
    if problem:
        if "nest" in problem or "large" in problem:
            return _bad(problem)
        return _bad(f"argument '{key}': {problem}")

    typ = prop.get("type")
    types = _type_list(typ)
    items = prop.get("items")
    if (
        "array" in types
        and isinstance(value, str)
        and isinstance(items, Mapping)
        and _type_list(items.get("type")) in ([], ["string"])
    ):
        value = [value]
    value, type_error = _coerce_type(key, value, types)
    if type_error:
        return _bad(type_error)

    if "enum" in prop:
        coerced, enum_error = _coerce_enum(key, value, prop["enum"])
        if enum_error:
            return _bad(enum_error)
        value = coerced

    date_kind = _date_kind(prop)
    if date_kind and isinstance(value, str):
        converted, date_error = _coerce_date(key, value, date_kind)
        if date_error:
            return _bad(date_error)
        value = converted

    limit_error = _limit_problem(key, value, prop)
    if limit_error:
        return _bad(limit_error)

    if key in path_keys or (key in _infer_path_keys({"properties": {key: prop}})):
        converted, path_error = _coerce_path(key, value, roots, home)
        if path_error:
            return _bad(path_error)
        value = converted
        if isinstance(value, str) and _has_bidi(value):
            return _bad(f"argument '{key}' must not contain bidirectional format characters")
    elif isinstance(value, str) and _has_bidi(value) and (key in identifier_keys or "enum" in prop):
        return _bad(f"argument '{key}' must not contain bidirectional format characters")

    if key == "snapshot" and isinstance(value, str) and value.casefold() == LATEST_SNAPSHOT:
        value = LATEST_SNAPSHOT
    if key in identifier_keys and seen is not None:
        id_error = _identifier_problem(key, value, seen, typ=_primary_type(types))
        if id_error:
            return _bad(id_error)

    if types and "array" in types and isinstance(value, list):
        item_schema = prop.get("items")
        if isinstance(item_schema, Mapping) or key in path_keys:
            item_prop: Mapping[str, Any]
            item_prop = item_schema if isinstance(item_schema, Mapping) else {"type": "string"}
            item_paths = set()
            path_item = key in path_keys or _looks_like_abs_path(key, prop)
            path_item = path_item or _looks_like_abs_path(key, item_prop)
            if path_item:
                item_paths.add(key)
            out_items: list[Any] = []
            for item in value:
                checked = _check_value(
                    key,
                    item,
                    item_prop,
                    seen=seen,
                    roots=roots,
                    home=home,
                    path_keys=item_paths,
                    identifier_keys=set(),
                    depth=depth + 1,
                )
                if not checked.ok:
                    return checked
                assert checked.arguments is not None
                out_items.append(checked.arguments[key])
            value = out_items

    if types and "object" in types and isinstance(value, dict):
        nested = dict(prop)
        if "type" in nested and not isinstance(nested.get("properties"), Mapping):
            # An open object (settings restore 'values'): structural checks only.
            problem = _structure_problem(value, depth)
            if problem:
                return _bad(problem)
        else:
            checked = check(
                value,
                prop,
                seen=seen,
                roots=roots,
                home=home,
                path_keys=path_keys,
                identifier_keys=identifier_keys,
                allow_reason=False,
            )
            if not checked.ok:
                return checked
            value = checked.arguments

    return _ok({key: value})


def _coerce_type(key: str, value: Any, types: list[str]) -> tuple[Any, str | None]:
    if not types:
        return value, None
    if _matches_type(value, types):
        # bool is not an integer or number.
        return value, None
    # Unambiguous: a number written as a string.
    if isinstance(value, str) and any(t in types for t in ("integer", "number")):
        number = _parse_number(value)
        if number is None:
            return value, f"argument '{key}' must be {_type_words(types)}"
        if "integer" in types and "number" not in types:
            if isinstance(number, float):
                if not number.is_integer():
                    return value, f"argument '{key}' must be an integer"
                number = int(number)
            value = number
        else:
            value = number
            if "integer" in types and isinstance(value, float) and value.is_integer():
                value = int(value)
        if not _matches_type(value, types):
            return value, f"argument '{key}' must be {_type_words(types)}"
        return value, None
    # A whole float for an integer field: 3.0 → 3.
    if "integer" in types and isinstance(value, float) and not isinstance(value, bool):
        if not math.isfinite(value):
            return value, f"argument '{key}' must be a finite number"
        if value.is_integer():
            return int(value), None
    return value, f"argument '{key}' must be {_type_words(types)}"


def _matches_type(value: Any, types: list[str]) -> bool:
    for typ in types:
        if typ == "string":
            if isinstance(value, str):
                return True
        elif typ == "integer":
            if isinstance(value, int) and not isinstance(value, bool):
                return True
        elif typ == "number":
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ):
                return True
        elif typ == "boolean":
            if isinstance(value, bool):
                return True
        elif typ == "array":
            if isinstance(value, list):
                return True
        elif typ == "object":
            if isinstance(value, dict):
                return True
        elif typ == "null" and value is None:
            return True
    return False


def _type_list(typ: object) -> list[str]:
    if isinstance(typ, str):
        return [typ]
    if isinstance(typ, list):
        return [t for t in typ if isinstance(t, str)]
    return []


def _primary_type(types: list[str]) -> str | None:
    for t in ("integer", "number", "string"):
        if t in types:
            return t
    return types[0] if types else None


def _type_words(types: list[str]) -> str:
    names = {
        "string": "a string",
        "integer": "an integer",
        "number": "a number",
        "boolean": "a boolean",
        "array": "a list",
        "object": "an object",
        "null": "null",
    }
    words = [names.get(t, t) for t in types]
    if not words:
        return "a valid value"
    if len(words) == 1:
        return words[0]
    return " or ".join(words)


def _parse_number(text: str) -> int | float | None:
    raw = text.strip()
    if not raw or any(c in raw for c in " ,_"):
        return None  # a comma is a decimal in some languages and a thousands mark in others
    if raw.casefold() in {"nan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}:
        return None
    try:
        if _WHOLE_INT.fullmatch(raw):
            return int(raw)
        if _DECIMAL.fullmatch(raw) or _SCIENTIFIC.fullmatch(raw):
            value = float(raw)
            if not math.isfinite(value):
                return None
            return value
    except ValueError:
        return None
    return None


def _coerce_enum(key: str, value: Any, enum: object) -> tuple[Any, str | None]:
    if not isinstance(enum, list) or not enum:
        return value, None
    if value in enum:
        return value, None
    # Letter-case only, and only when a single allowed value matches.
    if isinstance(value, str):
        folded = value.casefold()
        matches = [item for item in enum if isinstance(item, str) and item.casefold() == folded]
        if len(matches) == 1:
            return matches[0], None
    shown = ", ".join(_show(v) for v in enum[:MAX_LISTED_VALUES])
    if len(enum) > MAX_LISTED_VALUES:
        shown += ", ..."
    return value, f"argument '{key}' must be one of: {shown}"


def _date_kind(prop: Mapping[str, Any]) -> str | None:
    fmt = prop.get("format")
    if fmt in {"date", "date-time"}:
        return str(fmt)
    desc = str(prop.get("description") or "").casefold()
    if "iso 8601" in desc or "iso-8601" in desc or "iso date" in desc:
        return "date-or-time"
    return None


def _coerce_date(key: str, value: str, kind: str) -> tuple[str, str | None]:
    text = value.strip()
    if kind == "date":
        if _ISO_DATE.fullmatch(text) and _valid_date(text):
            return text, None
        return value, f"argument '{key}' must be an ISO 8601 date (YYYY-MM-DD)"
    # date-time or date-or-time: accept a date, or a date-time, and turn a
    # space between the date and the time into 'T'. Do not invent a time zone.
    if _ISO_DATE.fullmatch(text) and _valid_date(text):
        if kind == "date-time":
            return value, f"argument '{key}' must be an ISO 8601 date-time"
        return text, None
    match = _ISO_DATE_TIME.fullmatch(text)
    if match and _valid_date(text[:10]) and _valid_clock(match):
        # Normalize the space to T; leave an already-ISO value alone otherwise.
        return text[:10] + "T" + text[11:] if text[10] == " " else text, None
    return value, f"argument '{key}' must be an ISO 8601 date or date-time"


def _valid_date(text: str) -> bool:
    try:
        date.fromisoformat(text[:10])
    except ValueError:
        return False
    return True


def _valid_clock(match: re.Match[str]) -> bool:
    hour, minute = int(match.group(4)), int(match.group(5))
    second = int(match.group(6) or "0")
    if not (0 <= hour <= 23 and 0 <= minute <= 59 and 0 <= second <= 59):
        return False
    try:
        datetime.fromisoformat(match.group(0).replace(" ", "T").replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


def _limit_problem(key: str, value: Any, prop: Mapping[str, Any]) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return f"argument '{key}' must be a finite number"
        if "minimum" in prop and value < prop["minimum"]:
            return f"argument '{key}' must be at least {prop['minimum']}"
        if "maximum" in prop and value > prop["maximum"]:
            return f"argument '{key}' must be at most {prop['maximum']}"
        if prop.get("exclusiveMinimum") is True and "minimum" in prop and value <= prop["minimum"]:
            return f"argument '{key}' must be greater than {prop['minimum']}"
        exclusive_min = prop.get("exclusiveMinimum")
        if isinstance(exclusive_min, (int, float)) and value <= exclusive_min:
            return f"argument '{key}' must be greater than {prop['exclusiveMinimum']}"
        if prop.get("exclusiveMaximum") is True and "maximum" in prop and value >= prop["maximum"]:
            return f"argument '{key}' must be less than {prop['maximum']}"
        exclusive_max = prop.get("exclusiveMaximum")
        if isinstance(exclusive_max, (int, float)) and value >= exclusive_max:
            return f"argument '{key}' must be less than {prop['exclusiveMaximum']}"
    elif isinstance(value, str):
        cap = prop.get("maxLength", MAX_STRING_CHARS)
        if len(value) > cap:
            return f"argument '{key}' must be at most {cap} characters"
        if len(value) < prop.get("minLength", 0):
            return f"argument '{key}' must be at least {prop['minLength']} characters"
    elif isinstance(value, list):
        cap = prop.get("maxItems", MAX_LIST_ITEMS)
        if len(value) > cap:
            return f"argument '{key}' must have at most {cap} items"
        if len(value) < prop.get("minItems", 0):
            return f"argument '{key}' must have at least {prop['minItems']} items"
    elif isinstance(value, dict) and len(value) > MAX_OBJECT_KEYS:
        return f"argument '{key}' has too many fields"
    return None


def _identifier_problem(key: str, value: Any, seen: SeenIds, typ: str | None) -> str | None:
    if key == "snapshot" and isinstance(value, str) and value.casefold() == LATEST_SNAPSHOT:
        return None
    if value in seen:
        return None
    listed = seen.listed(key, typ=typ if typ == "integer" else None)
    if not listed:
        if key == "snapshot":
            return (
                "argument 'snapshot' must be one of the values list_snapshots "
                "returned in this conversation (none yet)"
            )
        return (
            f"argument '{key}' must be one of the values already returned "
            f"in this conversation (none yet)"
        )
    shown = ", ".join(listed[:MAX_LISTED_VALUES])
    if len(listed) > MAX_LISTED_VALUES:
        shown += ", ..."
    source = seen.source_of(key, listed)
    if source:
        return f"argument '{key}' must be one of the values {source} returned: {shown}"
    return (
        f"argument '{key}' must be one of the values already returned in this conversation: {shown}"
    )


def _infer_path_keys(schema: Mapping[str, Any]) -> set[str]:
    properties = schema.get("properties") or {}
    if not isinstance(properties, Mapping):
        return set()
    found: set[str] = set()
    for name, prop in properties.items():
        if isinstance(prop, Mapping) and _looks_like_abs_path(name, prop):
            found.add(name)
    return found


def _looks_like_abs_path(name: str, prop: Mapping[str, Any]) -> bool:
    desc = str(prop.get("description") or "").casefold()
    if "relative" in desc:
        return False
    if "absolute path" in desc or "absolute folder" in desc or "absolute folders" in desc:
        return True
    items = prop.get("items")
    if isinstance(items, Mapping):
        item_desc = str(items.get("description") or "").casefold()
        if "absolute path" in item_desc or "absolute folder" in item_desc:
            return True
        if "absolute" in desc and prop.get("type") == "array":
            return True
    return False


def _coerce_path(
    key: str, value: Any, roots: Sequence[Path], home: Path | None
) -> tuple[Any, str | None]:
    if isinstance(value, list):
        out: list[str] = []
        for item in value:
            converted, error = _coerce_one_path(key, item, roots, home)
            if error:
                return value, error
            out.append(converted)
        return out, None
    converted, error = _coerce_one_path(key, value, roots, home)
    return (converted, error) if not error else (value, error)


def _coerce_one_path(
    key: str, value: Any, roots: Sequence[Path], home: Path | None
) -> tuple[str, str | None]:
    if not isinstance(value, str):
        return "", f"argument '{key}' must be a string"
    text = value.strip()
    if not text or "\x00" in text:
        return "", f"argument '{key}' must be an absolute path in an allowed folder"
    if _has_bidi(text) or _has_controls(text):
        return "", f"argument '{key}' must not contain bidirectional or control characters"
    tilde = text == "~" or text.startswith("~/")
    if home is not None and tilde:
        path = home / text[2:]
        check_roots = True
    else:
        path = Path(os.path.expanduser(text))
        # With no home given, "~" follows the process home as FileTools does
        # today, and is not checked against the allowed folders.
        check_roots = not tilde
    if not path.is_absolute():
        if len(roots) == 1:
            path = roots[0] / path
            check_roots = True
        elif len(roots) > 1:
            return (
                "",
                f"argument '{key}' is relative and more than one allowed folder is set; "
                f"use an absolute path",
            )
        else:
            return "", f"argument '{key}' must be an absolute path in an allowed folder"
    path = Path(os.path.normpath(path))
    if check_roots and roots and not _under_roots(path, roots):
        return "", f"argument '{key}' must be an absolute path in an allowed folder"
    return str(path), None


def _under_roots(path: Path, roots: Sequence[Path]) -> bool:
    candidate = Path(os.path.normpath(path))
    for root in roots:
        base = Path(os.path.normpath(root))
        try:
            candidate.relative_to(base)
        except ValueError:
            continue
        return True
    return False


# --- structure, seen values, helpers ------------------------------------------


def _structure_problem(value: Any, depth: int) -> str | None:
    if depth > MAX_DEPTH:
        return "the arguments nest too deeply"
    if isinstance(value, float) and not math.isfinite(value):
        return "the arguments contain a non-finite number"
    if isinstance(value, str) and len(value) > MAX_STRING_CHARS:
        return "the arguments are too large"
    if isinstance(value, list):
        if len(value) > MAX_LIST_ITEMS:
            return "the arguments are too large"
        for item in value:
            problem = _structure_problem(item, depth + 1)
            if problem:
                return problem
    elif isinstance(value, dict):
        if len(value) > MAX_OBJECT_KEYS:
            return "the arguments are too large"
        for key, item in value.items():
            if not isinstance(key, str) or not _plain_key(key) or _has_bidi(key):
                return "an argument name contains disallowed characters"
            problem = _structure_problem(item, depth + 1)
            if problem:
                return problem
    return None


def _collect(value: object, seen: SeenIds, source: str, depth: int) -> None:
    if depth > MAX_DEPTH:
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if key in COLLECT_KEYS and _is_id_value(item):
                seen.add(item, source, key=key)
            else:
                _collect(item, seen, source, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _collect(item, seen, source, depth + 1)


def _is_id_value(value: object) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    if isinstance(value, int):
        return True
    return bool(isinstance(value, str) and 0 < len(value) <= MAX_ID_CHARS and not _has_bidi(value))


def _as_seen(seen: SeenIds | Collection[object] | None) -> SeenIds | None:
    if seen is None:
        return None
    if isinstance(seen, SeenIds):
        return seen
    bag = SeenIds()
    for item in seen:
        bag.add(item)
    return bag


def _canonical(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return str(int(value))
    if isinstance(value, str):
        return value
    return ""


def _show(value: object) -> str:
    if isinstance(value, str):
        return value
    return str(value)


def _has_bidi(text: str) -> bool:
    return any(ch in _BIDI_FORMAT for ch in text)


def _has_controls(text: str) -> bool:
    return any(unicodedata.category(ch) in {"Cc", "Cf"} for ch in text)


def _plain_key(key: str) -> bool:
    if not key or "\x00" in key or _has_bidi(key):
        return False
    return all(unicodedata.category(ch) != "Cc" for ch in key)


def _plain_line(text: str) -> str:
    return " ".join(text.split())


def _reject_constant(name: str) -> Any:
    raise ValueError(f"not a JSON number: {name}")
