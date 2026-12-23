# SPDX-License-Identifier: GPL-3.0-or-later
"""Made-up facts for measuring Gloxi with its memory on (``GLOXI_BENCH_MEMORY``).

Every name, place and date below is invented. ``GLOXI_BENCH_MEMORY=few`` loads
eight facts (a typical person after a few weeks); ``full`` loads the most the
memory can hold (50 facts of about 100 characters), the worst case for the prompt.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from gloxi.memory import MAX_FACTS, Memory

FEW = [
    "my name is Marta Olsen",
    "I live in a town called Vetrova",
    "my cat is called Murka",
    "I prefer short answers",
    "my sister Ilse visits on the first Sunday of the month",
    "I drink green tea in the morning",
    "my dentist is Dr. Kovac, the clinic is on Elm Lane",
    "I am learning to play the cello",
]

_TOPICS = [
    "my neighbour Pavel waters my plants when I travel",
    "I do not eat peanuts",
    "my favourite colour is dark green",
    "the code word for my club is Lantern",
    "I go swimming on Tuesday evenings",
    "my bicycle is kept in the cellar",
    "I read the news over breakfast",
    "my cousin Nora lives in a town called Brenn",
]


def facts(kind: str) -> list[str]:
    if kind == "few":
        return list(FEW)
    out = list(FEW)
    i = 0
    while len(out) < MAX_FACTS:
        out.append(f"{_TOPICS[i % len(_TOPICS)]} (note {i // len(_TOPICS) + 1}, made-up filler)")
        i += 1
    return out


class _MemoryKeys:
    """A key kept in memory: a measurement never touches the person's keyring."""

    def __init__(self) -> None:
        self.key: bytes | None = None

    def get(self) -> bytes | None:
        return self.key

    def create(self) -> bytes:
        import os

        self.key = os.urandom(32)
        return self.key


def build(kind: str, folder: Path | None = None) -> Memory | None:
    """The memory for ``GLOXI_BENCH_MEMORY`` (``few`` or ``full``); ``None`` when off."""
    if kind not in ("few", "full"):
        return None
    folder = folder or Path(tempfile.mkdtemp(prefix="gloxi-bench-memory-"))
    memory = Memory(folder / "memory.json", enabled=True, keystore=_MemoryKeys())
    for fact in facts(kind):
        outcome = memory.remember(fact)
        if not outcome.ok:
            raise RuntimeError(f"bench memory fixture refused {fact!r}: {outcome.message}")
    return memory
