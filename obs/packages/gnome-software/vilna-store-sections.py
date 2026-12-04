#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Vilna: GNOME Software becomes «Крамниця», the Vilna store (ADR 0037,
stage 4а; Denys, 2026-12-02).

Run in %prep from the top of the unpacked source:

    python3 vilna-store-sections.py vilna-store-sections.toml

It changes three things:

* The sections. The six main categories of the Explore page (Create, Work,
  Play, Socialize, Learn, Develop) give way to the sections of the store,
  read from vilna-store-sections.toml, a copy of sections.toml of
  vilna-store-content (CI checks the two are the same). Each section is a
  category whose apps have any of its freedesktop.org/AppStream
  categories, with "All" and "Featured" subcategories, in the order of the
  file. «Інші» (other) is left out: GNOME Software has no category for
  "everything else", and every app stays reachable by search. The add-on
  categories (codecs, fonts, ...) stay as they are.
* The section names, in the 15 main languages of Vilna (ADR 0009), from the
  same file; any other language gets the English name.
* The name of the app: "Store" in English and the names Denys chose for the
  other languages (ADR 0037 point 9) in the .desktop file, the window title
  and the metainfo. The other languages of GNOME Software keep their own
  translation of "Software".

The icons of the sections that GNOME Software has no icon for are standard
icons of the Adwaita theme, and vilna-software-category-ai (installed by the
spec) for Artificial Intelligence. The tile colours are the two colours of
each section, darkened where needed so the white text reads at 4.5:1.

A script, not a patch: each change is anchored on upstream code and fails
with the lines it found when an anchor is missing or ambiguous, so a new
upstream version shows at once what moved.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

# The 15 main languages (ADR 0009) and the store's name in each (ADR 0037 p. 9).
STORE_NAME = {
    "en": "Store", "uk": "Крамниця", "es": "Tienda", "pl": "Sklepik",
    "de": "Laden", "fr": "Boutique", "it": "Bottega", "ro": "Prăvălie",
    "cs": "Krámek", "lt": "Krautuvėlė", "ca": "Botiga", "ca@valencia": "Botiga",
    "gl": "Tenda", "eu": "Denda", "pt": "Mercearia",
}
LANGUAGES = tuple(STORE_NAME)

# Tile icons. Sections GNOME Software already draws keep its icons.
ICONS = {
    "work": "org.gnome.Software.Work",
    "ai": "vilna-software-category-ai",
    "development": "org.gnome.Software.Develop",
    "internet": "org.gnome.Software.Socialize",
    "creativity": "org.gnome.Software.Create",
    "music": "applications-multimedia-symbolic",
    "games": "org.gnome.Software.Play",
    "learning": "org.gnome.Software.Learn",
    "privacy": "security-high-symbolic",
    "system": "applications-system-symbolic",
}
OTHER = "other"
UPSTREAM_MAIN = ("create", "work", "play", "socialize", "learn", "develop")
FDO_CATS_MAX = 15  # GsDesktopMap.fdo_cats[16], NULL-terminated
SECTION_ID = re.compile(r"^[a-z][a-z0-9-]*$")
CATEGORY = re.compile(r"^[A-Za-z0-9]+$")
COLOR = re.compile(r"^#[0-9A-Fa-f]{6}$")


class Missing(SystemExit):
    pass


def fail(path: Path, what: str, text: str, hint: str) -> None:
    print(f"vilna-store-sections: {path}: {what}", file=sys.stderr)
    for n, line in enumerate(text.splitlines(), 1):
        if hint and hint in line:
            print(f"  {n}: {line!r}", file=sys.stderr)
    raise Missing(1)


def replace(path: str, pattern: str, new: str, hint: str, flags: int = 0) -> None:
    """Replace the one match of ``pattern`` in ``path``."""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    out, n = re.subn(pattern, lambda _m: new, text, flags=flags)
    if n != 1:
        fail(p, f"{n} matches of {pattern!r}, expected 1", text, hint)
    p.write_text(out, encoding="utf-8")


def c_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


# ------------------------------------------------------------------ sections

def load_sections(path: Path) -> list[dict]:
    """The sections to show as categories, checked; «Інші» left out."""
    with path.open("rb") as f:
        data = tomllib.load(f)
    out = []
    for s in data.get("section", []):
        sid = s.get("id", "")
        if sid == OTHER:
            continue
        where = f"{path}: section {sid!r}"
        if not SECTION_ID.match(sid) or sid not in ICONS:
            raise SystemExit(f"{where}: unknown id; add its icon to ICONS")
        cats = s.get("categories", [])
        if not cats or len(cats) > FDO_CATS_MAX or not all(CATEGORY.match(c) for c in cats):
            raise SystemExit(f"{where}: 1-{FDO_CATS_MAX} categories of letters and digits")
        colors = s.get("colors", [])
        if len(colors) != 2 or not all(COLOR.match(c) for c in colors):
            raise SystemExit(f"{where}: colors must be two #rrggbb")
        titles = s.get("title", {})
        if any(not str(titles.get(lang, "")).strip() for lang in LANGUAGES):
            raise SystemExit(f"{where}: a title in each of {', '.join(LANGUAGES)}")
        out.append({"id": sid, "categories": cats, "colors": colors, "title": titles})
    if not out:
        raise SystemExit(f"{path}: no sections")
    return out


def c_map(s: dict) -> str:
    name = "map_vilna_" + s["id"].replace("-", "_")
    ctx = f"Menu of {s['title']['en']}"

    def cats(suffix: str) -> str:
        return ", ".join(c_str(c + suffix) for c in s["categories"]) + ", NULL"

    return (
        f"static const GsDesktopMap {name}[] = {{\n"
        f"\t{{ \"all\", NC_({c_str(ctx)}, \"All\"),\n\t\t{{ {cats('')} }} }},\n"
        f"\t{{ \"featured\", NC_({c_str(ctx)}, \"Featured\"),\n\t\t{{ {cats('::Featured')} }} }},\n"
        "\t{ NULL }\n"
        "};\n\n"
    )


def c_entries(sections: list[dict]) -> str:
    lines = ["\t/* Vilna: the sections of the store, in the order of its side panel;",
             "\t * the names are translated in gs_category_get_name(). */"]
    for n, s in enumerate(sections):
        name = "map_vilna_" + s["id"].replace("-", "_")
        lines.append(
            f"\t{{ {c_str(s['id'])}, {name}, {c_str(s['title']['en'])}, "
            f"{c_str(ICONS[s['id']])}, {100 - n} }},"
        )
    return "\n".join(lines) + "\n"


def c_names(sections: list[dict]) -> str:
    rows = []
    for s in sections:
        for lang in LANGUAGES:
            rows.append(f"\t{{ {c_str(s['id'])}, {c_str(lang)}, {c_str(s['title'][lang])} }},")
    return (
        "/* Vilna: the names of the store's sections in the main languages of\n"
        " * Vilna (ADR 0009); any other language gets the English name. */\n"
        "static const struct { const gchar *id, *lang, *name; } vilna_section_names[] = {\n"
        + "\n".join(rows) + "\n"
        "};\n\n"
        "static const gchar *\n"
        "vilna_section_name (const gchar *category_id)\n"
        "{\n"
        "\tconst gchar * const *langs = g_get_language_names ();\n"
        "\tconst gchar *english = NULL;\n"
        "\n"
        "\tfor (gsize i = 0; i < G_N_ELEMENTS (vilna_section_names); i++) {\n"
        "\t\tif (g_strcmp0 (vilna_section_names[i].id, category_id) == 0 &&\n"
        "\t\t    g_strcmp0 (vilna_section_names[i].lang, \"en\") == 0)\n"
        "\t\t\tenglish = vilna_section_names[i].name;\n"
        "\t}\n"
        "\tif (english == NULL)\n"
        "\t\treturn NULL;\n"
        "\tfor (gsize l = 0; langs[l] != NULL; l++) {\n"
        "\t\tfor (gsize i = 0; i < G_N_ELEMENTS (vilna_section_names); i++) {\n"
        "\t\t\tif (g_strcmp0 (vilna_section_names[i].id, category_id) == 0 &&\n"
        "\t\t\t    g_strcmp0 (vilna_section_names[i].lang, langs[l]) == 0)\n"
        "\t\t\t\treturn vilna_section_names[i].name;\n"
        "\t\t}\n"
        "\t}\n"
        "\treturn english;\n"
        "}\n\n"
    )


def luminance(hex_color: str) -> float:
    def ch(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: float, b: float) -> float:
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


MIN_CONTRAST = 4.5  # white tile text on each colour of the gradient


def darken(hex_color: str) -> str:
    """The colour, darkened towards black until white text on it reads at
    MIN_CONTRAST:1, so the section keeps its hue."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    for _ in range(100):
        out = f"#{r:02x}{g:02x}{b:02x}"
        if contrast(1.0, luminance(out)) >= MIN_CONTRAST:
            return out
        r, g, b = (int(v * 0.95) for v in (r, g, b))
    return "#000000"


def css(sections: list[dict]) -> str:
    out = ["\n/* Vilna: the sections of the store, two colours each (sections.toml),\n"
           f" * darkened where needed so white text reads at {MIN_CONTRAST}:1 or more. */\n"]
    for s in sections:
        a, b = (darken(c) for c in s["colors"])
        sel = f".category-tile.category-{s['id']}"
        out.append(
            f"{sel} {{\n\tbackground: linear-gradient(135deg, {a} 0%, {b} 100%);\n\tcolor: white;\n}}\n"
            f"{sel}:hover {{\n\tbackground: linear-gradient(135deg, shade({a}, 1.07) 0%, shade({b}, 1.07) 100%);\n}}\n"
            f"{sel}:active {{\n\tbackground: linear-gradient(135deg, shade({a}, .95) 0%, shade({b}, .95) 100%);\n}}\n"
        )
    return "".join(out)


def apply_sections(sections: list[dict]) -> None:
    data_c = "lib/gs-desktop-data.c"
    # The upstream maps of the main categories stay in the file, unused.
    for cat in UPSTREAM_MAIN:
        replace(data_c, rf"^static const GsDesktopMap map_{cat}\[\] = \{{",
                f"static const GsDesktopMap map_{cat}[] G_GNUC_UNUSED = {{", f"map_{cat}", re.M)
    # Our maps, before the table of main categories.
    replace(data_c, r"^static const GsDesktopData msdata\[\] = \{",
            "".join(c_map(s) for s in sections) + "static const GsDesktopData msdata[] = {",
            "msdata", re.M)
    # The six main categories, with their translator comments, become ours.
    entries = "".join(
        rf"\t/\* Translators: this is a menu category \*/\n\t\{{ \"{cat}\", map_{cat},[^\n]*\n"
        for cat in UPSTREAM_MAIN
    )
    replace(data_c, entries, c_entries(sections), '{ "create"')
    n_upstream = len(UPSTREAM_MAIN)
    m = re.search(r"#define GS_DESKTOP_DATA_N_ENTRIES\s+(\d+)",
                  Path("lib/gs-desktop-data.h").read_text(encoding="utf-8"))
    if m is None:
        fail(Path("lib/gs-desktop-data.h"), "no GS_DESKTOP_DATA_N_ENTRIES",
             Path("lib/gs-desktop-data.h").read_text(encoding="utf-8"), "N_ENTRIES")
    total = int(m.group(1)) - n_upstream + len(sections)
    replace("lib/gs-desktop-data.h", r"(?m)^#define GS_DESKTOP_DATA_N_ENTRIES\s+\d+\b",
            f"#define GS_DESKTOP_DATA_N_ENTRIES {total}", "N_ENTRIES")

    # The names, translated from the table.
    replace("lib/gs-category.c", r"^const gchar \*\ngs_category_get_name \(GsCategory \*category\)\n",
            c_names(sections) + "const gchar *\ngs_category_get_name (GsCategory *category)\n",
            "gs_category_get_name", re.M)
    replace("lib/gs-category.c", r"(\n(\t+)if \(category->desktop_data != NULL\) \{\n)",
            "\n\t/* Vilna: a section of the store */\n"
            "\tif (category->desktop_data != NULL && vilna_section_name (category_id) != NULL)\n"
            "\t\treturn vilna_section_name (category_id);\n"
            "\tif (category->desktop_data != NULL) {\n",
            "desktop_data != NULL")

    style = Path("src/style.css")
    if ".category-tile" not in style.read_text(encoding="utf-8"):
        fail(style, "no .category-tile rules", style.read_text(encoding="utf-8"), "category")
    with style.open("a", encoding="utf-8") as f:
        f.write(css(sections))


# ---------------------------------------------------------------- the name

def po_set_name(path: Path) -> None:
    """``msgid "Software"`` (no context) becomes ``msgid "Store"``; in the
    main languages of Vilna its msgstr becomes the store's name."""
    text = path.read_text(encoding="utf-8")
    lang = path.stem
    pattern = r'(?m)^(?<!msgctxt )msgid "Software"\nmsgstr "([^"\n]*)"\n'
    entries = list(re.finditer(pattern, text))
    # An entry with a msgctxt line just above is another string.
    entries = [m for m in entries if not text[:m.start()].rstrip("\n").splitlines()[-1:][0].startswith("msgctxt")]
    if len(entries) > 1:
        fail(path, f"{len(entries)} entries for msgid \"Software\"", text, 'msgid "Software"')
    if not entries:
        if lang in STORE_NAME:
            fail(path, 'no msgid "Software" in a main language', text, "Software")
        return
    m = entries[0]
    msgstr = STORE_NAME.get(lang, m.group(1))
    new = f'msgid "Store"\nmsgstr "{msgstr}"\n'
    path.write_text(text[:m.start()] + new + text[m.end():], encoding="utf-8")


def apply_name() -> None:
    replace("src/org.gnome.Software.desktop.in", r"^Name=Software$", "Name=Store", "Name=", re.M)
    replace("src/gs-shell.ui", r'<property name="title" translatable="yes">Software</property>',
            '<property name="title" translatable="yes">Store</property>', "Software")
    replace("data/metainfo/org.gnome.Software.metainfo.xml.in", r"(?m)^(\s*)<name>Software</name>$",
            "  <name>Store</name>", "<name>")
    for po in sorted(Path("po").glob("*.po")):
        po_set_name(po)
    for lang in LANGUAGES:
        if lang != "en" and not Path(f"po/{lang}.po").exists():
            raise SystemExit(f"vilna-store-sections: po/{lang}.po is missing")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    sections = load_sections(Path(argv[1]))
    apply_sections(sections)
    apply_name()
    print(f"vilna-store-sections: {len(sections)} sections, name Store/Крамниця: applied")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
