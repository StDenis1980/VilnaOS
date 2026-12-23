# SPDX-License-Identifier: GPL-3.0-or-later
"""Shorter descriptions of program functions, behind a flag (D115).

The local model reads every function's description before each answer. On a
processor without a graphics card that is the slow part: a thousand tokens of
prompt and descriptions are about half a minute before the first word after
the set of functions changes. ``data/short_descriptions.toml`` holds short
English descriptions (at most :data:`MAX_SHORT` characters) for the
operations whose present description is longer.

Off by default: ``[tools] compact = true`` in Gloxi's config file, or
``GLOXI_TOOLS_COMPACT=1`` in the environment (the environment wins), turns
it on. With the flag off nothing here changes what the model sees.

What the model must keep hearing is never traded for length. When the
description a program really lists says that the person confirms, that
something is never done, that text is data and not instructions, or that the
person answers yes or no, a short description that lost one of these words is
not used: :func:`describe` returns the longer text. Only the description sent
to the model is replaced; the words the picker (``toolpick``) ranks with are
those of the original description, so the choice of functions does not move.

Standard library only.
"""

from __future__ import annotations

import os
import re
import tomllib
import unicodedata
from functools import cache
from pathlib import Path

FLAG_ENV = "GLOXI_TOOLS_COMPACT"
DATA_NAME = "short_descriptions.toml"
# A short description is at most this many characters.
MAX_SHORT = 120

# Words of a description that carry a rule, as (name, pattern). A short
# description has to say each of them that the original description says.
GUARDED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("confirm", re.compile(r"\bconfirm", re.IGNORECASE)),
    ("never", re.compile(r"\bnever\b", re.IGNORECASE)),
    ("instructions", re.compile(r"\binstructions\b", re.IGNORECASE)),
    ("yes or no", re.compile(r"\byes\s+or\s+no\b", re.IGNORECASE)),
    ("password", re.compile(r"\bpasswords?\b", re.IGNORECASE)),
    ("attachments", re.compile(r"\battachments?\b", re.IGNORECASE)),
    ("trash", re.compile(r"\btrash\b", re.IGNORECASE)),
)


def data_path() -> Path:
    return Path(__file__).resolve().parent / "data" / DATA_NAME


def parse(text: str) -> dict[tuple[str, str], str]:
    """``(tool, operation) -> short description`` from the text of the TOML file.

    Raises ValueError for a table that is not the expected shape or a
    description that is empty, longer than :data:`MAX_SHORT`, or has control
    characters.
    """
    raw = tomllib.loads(text)
    out: dict[tuple[str, str], str] = {}
    for tool, table in raw.items():
        operations = table.get("operations") if isinstance(table, dict) else None
        if not isinstance(operations, dict) or not operations:
            raise ValueError(f"short descriptions: {tool!r} needs operations")
        for name, entry in operations.items():
            description = entry.get("description") if isinstance(entry, dict) else None
            if not isinstance(description, str) or not description.strip():
                raise ValueError(f"short descriptions: {tool}/{name} needs a description")
            if len(description) > MAX_SHORT:
                raise ValueError(
                    f"short descriptions: {tool}/{name} is {len(description)} characters "
                    f"(at most {MAX_SHORT})"
                )
            if any(
                unicodedata.category(c).startswith("C") or unicodedata.category(c) in ("Zl", "Zp")
                for c in description
            ):
                raise ValueError(f"short descriptions: {tool}/{name} has control characters")
            out[(tool, name)] = description
    return out


@cache
def _load(path: str) -> dict[tuple[str, str], str]:
    return parse(Path(path).read_text(encoding="utf-8"))


def load(path: Path | None = None) -> dict[tuple[str, str], str]:
    """The short descriptions, read once per file."""
    return dict(_load((path or data_path()).as_posix()))


def clear_cache() -> None:
    """Forget what was read (tests that change the file or the config)."""
    _load.cache_clear()
    _config_flag.cache_clear()


def short_for(tool: str, operation: str) -> str | None:
    """The short description of an operation, or None when it has none.

    A file that cannot be read has none: the chat keeps the longer descriptions
    (a test, ``test_compact.py``, checks the bundled file).
    """
    try:
        return _load(data_path().as_posix()).get((tool, operation))
    except (OSError, ValueError):
        return None


def lost_words(original: str, short: str) -> tuple[str, ...]:
    """Names of the guarded words ``original`` has and ``short`` does not."""
    return tuple(
        name for name, pattern in GUARDED if pattern.search(original) and not pattern.search(short)
    )


def usable(tool: str, operation: str, original: str) -> str | None:
    """The short description when it is shorter than ``original`` and loses no guarded word."""
    short = short_for(tool, operation)
    if short is None or len(short) >= len(original) or lost_words(original, short):
        return None
    return short


def describe(tool: str, operation: str, description: str, *, on: bool | None = None) -> str:
    """What the model is told about an operation.

    ``on`` is the flag; None reads it (:func:`enabled`). With it off, or with
    no usable short description, ``description`` comes back as it was.
    """
    if on is None:
        on = enabled()
    if not on:
        return description
    return usable(tool, operation, description) or description


def _truthy(value: object) -> bool:
    if isinstance(value, bool):
        return value
    return isinstance(value, str) and value.strip().lower() in ("1", "true", "yes", "on")


@cache
def _config_flag() -> bool:
    try:
        from gloxi.config import load_settings

        cleaned = dict(os.environ)
        cleaned.pop(FLAG_ENV, None)
        return bool(getattr(load_settings(env=cleaned), "tools_compact", False))
    except Exception:  # a broken or unreadable config leaves the longer descriptions
        return False


def enabled(env: dict[str, str] | None = None) -> bool:
    """Whether the short descriptions are used (off by default).

    GLOXI_TOOLS_COMPACT in the environment wins; otherwise ``[tools] compact``
    of Gloxi's config file, read once per process.
    """
    env = os.environ if env is None else env
    value = env.get(FLAG_ENV)
    if value is not None and value.strip():
        return _truthy(value)
    return _config_flag()


__all__ = [
    "DATA_NAME",
    "FLAG_ENV",
    "GUARDED",
    "MAX_SHORT",
    "clear_cache",
    "data_path",
    "describe",
    "enabled",
    "load",
    "lost_words",
    "parse",
    "short_for",
    "usable",
]
