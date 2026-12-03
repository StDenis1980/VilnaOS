#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Vilna: an "Artificial Intelligence" category on the Explore page of the
store, for AI assistants and AI coding tools (Denys, 2026-12-02).

Run in %prep from the top of the unpacked source: python3 vilna-ai-category.py

An app is in it when its AppStream metadata has the freedesktop.org category
ArtificialIntelligence. The tile's name reuses GNOME Software's own
translation of "Artificial Intelligence" (the subcategory of Learn), so it is
translated in every language GNOME Software is; its subcategories are only
"All" and "Featured", which GNOME Software translates by id. The icon,
vilna-software-category-ai, is installed by the spec.

A script, not a patch: each change is anchored on one line of upstream code,
whatever the whitespace around it, and fails with the lines it found when the
anchor is missing or ambiguous, so a new upstream version shows at once what
moved.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path


def fail(path: Path, what: str, text: str, hint: str) -> None:
    print(f"vilna-ai-category: {path}: {what}", file=sys.stderr)
    for n, line in enumerate(text.splitlines(), 1):
        if hint in line:
            print(f"  {n}: {line!r}", file=sys.stderr)
    sys.exit(1)


def edit(path: str, anchor: str, insert: str, *, before: bool) -> None:
    """Insert ``insert`` before or after the one line matching ``anchor``."""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    hits = [i for i, line in enumerate(lines) if re.search(anchor, line)]
    if len(hits) != 1:
        fail(p, f"{len(hits)} lines match {anchor!r}, expected 1", text, anchor.split("\\")[0][:20].strip())
    i = hits[0]
    indent = re.match(r"[ \t]*", lines[i]).group(0)
    block = "".join(f"{indent}{line}\n" if line else "\n" for line in insert.split("\n"))
    lines.insert(i if before else i + 1, block)
    p.write_text("".join(lines), encoding="utf-8")


def replace(path: str, pattern: str, new: str) -> None:
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    out, n = re.subn(pattern, new, text)
    if n != 1:
        fail(p, f"{n} matches of {pattern!r}, expected 1", text, "GS_DESKTOP_DATA_N_ENTRIES")
    p.write_text(out, encoding="utf-8")


# The tile's name: GNOME Software translates "Artificial Intelligence" only
# as a subcategory of Learn.
edit(
    "lib/gs-category.c",
    r"return gettext \(category->desktop_data->name\);",
    "/* Vilna: the translation of the subcategory of Learn */\n"
    'if (g_strcmp0 (category_id, "ai") == 0)\n'
    '\treturn g_dpgettext2 (GETTEXT_PACKAGE, "Menu of Education & Science", "Artificial Intelligence");',
    before=True,
)

# The subcategories, before the table of main categories.
edit(
    "lib/gs-desktop-data.c",
    r"^static const GsDesktopData msdata\[\] = \{",
    "/* Vilna: AI assistants and AI coding tools. The names of \"all\" and\n"
    " * \"featured\" are translated by id in gs_category_get_name(). */\n"
    "static const GsDesktopMap map_ai[] = {\n"
    '\t{ "all", NC_("Menu of Artificial Intelligence", "All"),\n'
    '\t\t{ "ArtificialIntelligence", NULL } },\n'
    '\t{ "featured", NC_("Menu of Artificial Intelligence", "Featured"),\n'
    '\t\t{ "ArtificialIntelligence::Featured", NULL } },\n'
    "\t{ NULL }\n"
    "};\n",
    before=True,
)

# Second on the Explore page, after Create (score 100).
edit(
    "lib/gs-desktop-data.c",
    r'\{ "develop", map_develop,',
    "/* Vilna: the name is translated in gs_category_get_name() */\n"
    '{ "ai", map_ai, "Artificial Intelligence", "vilna-software-category-ai", 95 },',
    before=False,
)

replace("lib/gs-desktop-data.h", r"(#define GS_DESKTOP_DATA_N_ENTRIES\s+)12\b", r"\g<1>13")

# The tile's colours, at the end of the style sheet. White text is 6.3:1 on
# #1a5fb4 and 9.0:1 on #613583.
css = Path("src/style.css")
if ".category-tile" not in css.read_text(encoding="utf-8"):
    fail(css, "no .category-tile rules", css.read_text(encoding="utf-8"), "category")
with css.open("a", encoding="utf-8") as f:
    f.write(
        "\n/* Vilna: the Artificial Intelligence category. */\n"
        ".category-tile.category-ai {\n"
        "\tbackground: linear-gradient(135deg, #1a5fb4 0%, #613583 100%);\n"
        "\tcolor: white;\n"
        "}\n"
        ".category-tile.category-ai:hover {\n"
        "\tbackground: linear-gradient(135deg, shade(#1a5fb4, 1.07) 0%, shade(#613583, 1.07) 100%);\n"
        "}\n"
        ".category-tile.category-ai:active {\n"
        "\tbackground: linear-gradient(135deg, shade(#1a5fb4, .95) 0%, shade(#613583, .95) 100%);\n"
        "}\n"
    )
print("vilna-ai-category: applied")
