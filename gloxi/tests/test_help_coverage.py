# SPDX-License-Identifier: GPL-3.0-or-later
"""Every program Gloxi can use is described in the Ukrainian help Gloxi answers from.

Gloxi answers "what can you do" from the help index. A program added without a
line in the help would be one Gloxi can use but cannot tell about, so a new
program in ``mcp/`` must name a word of its help here, and that word must be in
the index. A program the help does not cover yet is listed in ``NOT_YET`` and
must leave the list when the help covers it, so the list cannot go stale.
"""

from __future__ import annotations

import json
from pathlib import Path

from helpers import needs_checkout

pytestmark = needs_checkout

REPO_ROOT = Path(__file__).resolve().parents[2]
INDEX = REPO_ROOT / "gloxi" / "src" / "gloxi" / "data" / "help_index.json"

# Program folder in mcp/ -> a Ukrainian word (lower case) its help uses.
HELP_WORD = {
    "apps": "магазин",
    "backup": "копі",
    "calendar": "календар",
    "cloudfolders": "хмарн",
    "desktop": "вікн",
    "files": "файл",
    "hardware": "залізо",
    "installer": "установ",
    "mail": "пошт",
    "matrix": "matrix",
    "news": "новин",
    "rates": "курс",
    "reference": "вікіпеді",
    "reminders": "нагад",
    "settings": "налаштув",
    "speedtest": "швидкіст",
    "weather": "погод",
    "websearch": "вебпошук",
}
# Programs whose help is not written yet (10.12.2026). Take a name off when it is.
# rates: off until checked on a machine, so the help does not offer it (27.12.2026).
# reference: off until measured, so the help does not offer it (27.12.2026).
# websearch: off and without a search server yet, so the help does not offer it (23.12.2026).
# matrix: a read-only prototype without a manifest yet (D375, 1.01.2027).
NOT_YET: set[str] = {"matrix", "rates", "reference", "websearch"}


def _help_text() -> str:
    chunks = json.loads(INDEX.read_text(encoding="utf-8"))["chunks"]
    return "\n".join(c["text"].lower() for c in chunks if c["lang"] == "uk")


def test_every_program_has_a_help_word():
    programs = {p.name for p in (REPO_ROOT / "mcp").iterdir() if (p / "pyproject.toml").is_file()}
    assert programs <= set(HELP_WORD), f"add a help word for: {sorted(programs - set(HELP_WORD))}"


def test_every_program_is_in_the_help_or_listed_as_missing():
    text = _help_text()
    missing = {name for name, word in HELP_WORD.items() if word not in text}
    assert missing == NOT_YET, (
        f"no help yet: {sorted(missing - NOT_YET)}; now covered, take off NOT_YET: "
        f"{sorted(NOT_YET - missing)}"
    )
