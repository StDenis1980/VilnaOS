# SPDX-License-Identifier: Apache-2.0
"""What a change will do to a file, told before the person allows it (G198).

The system Sandro runs ``describe`` before it asks about ``write``, ``create``,
``delete`` or ``move`` and shows the answer in its window. It is worked out from
the file on disk and the arguments of the action, never from what a model says
about it, and nothing is changed.

The keys and the fixed phrases are English msgids: Sandro translates them
(``confirm.py``). Lines of the file itself are shown as they are.
"""

from __future__ import annotations

import difflib
import os
from collections import Counter
from pathlib import Path

# Larger files are not compared line by line: the comparison is quadratic.
MAX_COMPARE_BYTES = 512 * 1024
MAX_COMPARE_LINES = 5000
MAX_HUNKS = 3
MAX_MOVE_LINES = 5
# One side of a change as shown; Sandro cuts a line at 400 characters.
MAX_SIDE = 160
CONTEXT = 30
MAX_NAME = 120

NOT_TEXT = "the file is not plain text, so old and new cannot be compared"
TOO_LARGE = "the file is too large to compare line by line"
NO_CHANGE = "the file already has exactly this text"
EXISTS = "a file with this name already exists, so nothing will be changed"
TYPE_CHANGES = "the file name ending changes, so another program may open it"
REMOVES_FILE = "this file was created by that change, so it will be removed"
COMES_BACK = "the file is not there now and will come back"
LINE_ENDS = "only line breaks or spaces at line ends change"
UNDO = "the previous state is kept for {days} days; undo it in Permissions"


def clean(text: str) -> str:
    """One line that cannot redraw or reorder the window: line breaks become ``⏎``,
    control and direction characters ``�``."""
    text = text.replace("\r\n", "\n").replace("\n", " ⏎ ").replace("\t", " ")
    return "".join(c if c.isprintable() else "\ufffd" for c in text)


def _name(text: str) -> str:
    text = clean(text)
    return text if len(text) <= MAX_NAME else "…" + text[-MAX_NAME:]


def _cut(text: str, start: int = 0) -> str:
    """``MAX_SIDE`` characters of ``text`` from ``start``, cuts marked with ``…``."""
    start = max(0, start)
    piece = text[start : start + MAX_SIDE]
    head = "…" if start else ""
    tail = "…" if start + MAX_SIDE < len(text) else ""
    return clean(head + piece + tail)


def _around(old: str, new: str) -> tuple[str, str]:
    """Both sides from shortly before where they part, so that a change deep in a
    long paragraph is in sight."""
    same = len(os.path.commonprefix([old, new]))
    start = same - CONTEXT if same > CONTEXT else 0
    return _cut(old, start), _cut(new, start)


def _words(old: list[str], new: list[str]) -> tuple[int, int]:
    """Words added and removed between two groups of lines.

    Counted, not aligned: aligning words is quadratic, and on repeated words the
    person's question would not appear for minutes. A word only moved is not counted.
    """
    a, b = Counter(" ".join(old).split()), Counter(" ".join(new).split())
    return (b - a).total(), (a - b).total()


def compare(old: str, new: str) -> dict:
    """The facts of replacing ``old`` with ``new``."""
    if old == new:
        return {"Please note": NO_CHANGE}
    a, b = old.splitlines(), new.splitlines()
    if len(a) > MAX_COMPARE_LINES or len(b) > MAX_COMPARE_LINES:
        return {"Please note": TOO_LARGE}
    hunks = [
        (a[i1:i2], b[j1:j2])
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes()
        if tag != "equal"
    ]
    if not hunks:
        return {"Please note": LINE_ENDS}
    added = removed = 0
    for was, will in hunks:
        more, less = _words(was, will)
        added, removed = added + more, removed + less
    facts: dict = {
        "Places changed": len(hunks),
        "Words added": added,
        "Words removed": removed,
    }
    for n, (was, will) in enumerate(hunks[:MAX_HUNKS], 1):
        before, after = "\n".join(was), "\n".join(will)
        if was and will:
            facts[f"Change {n}: was"], facts[f"Change {n}: will be"] = _around(before, after)
        elif will:
            facts[f"Change {n}: added"] = _cut(after)
        else:
            facts[f"Change {n}: removed"] = _cut(before)
    if len(hunks) > MAX_HUNKS:
        facts["Changes not shown"] = len(hunks) - MAX_HUNKS
    return facts


def moves(root: Path, sources: list[Path], destinations: list[Path], undo: str | None) -> dict:
    """The facts of moving or renaming files inside ``root``."""
    facts: dict = {"Folder": _name(str(root)), "Files": len(sources)}
    if undo:
        facts["To undo"] = undo
    pairs = list(zip(sources, destinations, strict=True))
    if any(os.path.lexists(d) for _, d in pairs):
        facts["Please note"] = EXISTS
    elif any(s.suffix.lower() != d.suffix.lower() for s, d in pairs):
        facts["Please note"] = TYPE_CHANGES
    for n, (source, target) in enumerate(pairs[:MAX_MOVE_LINES], 1):
        facts[f"Change {n}: was"] = _name(os.path.relpath(source, root))
        facts[f"Change {n}: will be"] = _name(os.path.relpath(target, root))
    if len(pairs) > MAX_MOVE_LINES:
        facts["Changes not shown"] = len(pairs) - MAX_MOVE_LINES
    return facts
