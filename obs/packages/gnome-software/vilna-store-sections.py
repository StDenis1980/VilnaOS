#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Vilna: GNOME Software becomes «Крамниця», the Vilna store (ADR 0037,
stage 4а; Denys, 2026-12-02).

Run in %prep from the top of the unpacked source:

    python3 vilna-store-sections.py vilna-store-sections.toml

It changes five things:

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
* The side panel (ADR 0037 point 3): Explore, the sections, Installed and
  Updates in a panel on the left instead of the page switcher of the header
  bar; narrow windows hide it and keep the switcher bar at the bottom.
* The mosaic of the Explore page (ADR 0037 point 3): the banner as the big
  card, beside it one app and two sections from the showcase
  (vilna-mosaic.c); the grid of all sections stays for narrow windows,
  where the side panel is hidden.
* The name of the app: "Store" in English and the names Denys chose for the
  other languages (ADR 0037 point 9) in the .desktop file, the window title
  and the metainfo. The other languages of GNOME Software keep their own
  translation of "Software".

The icons of the sections are their marks in the Vilna icon theme
(vilna-store-<id>-symbolic, vilna-icon-theme 0.6), which the spec requires. The tile colours are the two colours of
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

# The marks of the sections (vilna-icon-theme 0.6, symbolic/categories): each
# its own shape, for the tiles and the side panel.
ICONS = {sid: f"vilna-store-{sid}-symbolic" for sid in (
    "work", "ai", "development", "internet", "creativity", "music", "games",
    "learning", "privacy", "system")}
OTHER = "other"
COVERS = "/usr/share/vilna-store/covers"  # vilna-store-content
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
        # «Вибране»: only the picks of this very section (vilna-software-picks
        # gives each pick X-Vilna-Pick-<section>), not every pick that also
        # carries one of its categories (Denys, 2026-12-04: Boxes and Bottles
        # out of «Ігри»).
        f"\t{{ \"featured\", NC_({c_str(ctx)}, \"Featured\"),\n\t\t{{ {c_str('X-Vilna-Pick-' + s['id'])}, NULL }} }},\n"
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


# ---------------------------------------------------------------- the side panel

# The accessible name of the list of sections, in the main languages.
SECTIONS_LABEL = {
    "en": "Sections", "uk": "Розділи", "es": "Secciones", "pl": "Działy",
    "de": "Bereiche", "fr": "Rubriques", "it": "Sezioni", "ro": "Secțiuni",
    "cs": "Sekce", "lt": "Skyriai", "ca": "Seccions", "ca@valencia": "Seccions",
    "gl": "Seccións", "eu": "Atalak", "pt": "Secções",
}

SIDEBAR_UI = """<object class="AdwOverlaySplitView" id="vilna_split">
{i}  <property name="min-sidebar-width">200</property>
{i}  <property name="max-sidebar-width">260</property>
{i}  <property name="sidebar">
{i}    <object class="AdwToolbarView">
{i}      <child type="top">
{i}        <object class="AdwHeaderBar">
{i}          <property name="show-end-title-buttons">False</property>
{i}          <property name="title-widget">
{i}            <object class="AdwWindowTitle">
{i}              <property name="title" translatable="yes">Store</property>
{i}            </object>
{i}          </property>
{i}        </object>
{i}      </child>
{i}      <property name="content">
{i}        <object class="GtkScrolledWindow">
{i}          <property name="hscrollbar-policy">never</property>
{i}          <property name="child">
{i}            <object class="GtkListBox" id="vilna_sidebar_list">
{i}              <property name="selection-mode">single</property>
{i}              <signal name="row-activated" handler="vilna_sidebar_row_activated_cb"/>
{i}              <style>
{i}                <class name="navigation-sidebar"/>
{i}              </style>
{i}            </object>
{i}          </property>
{i}        </object>
{i}      </property>
{i}    </object>
{i}  </property>
{i}  <property name="content">
"""

SIDEBAR_C = """
/* Vilna: the side panel of the store (ADR 0037 point 3). The Explore page
 * first, then the sections of the store in their order, then the installed
 * apps and the updates. Selecting a row opens its page; the row of the page
 * on show stays selected. */
static const gchar * const vilna_sidebar_sections[] = {
@SECTIONS@
\tNULL
};

static const struct { const gchar *lang, *text; } vilna_sidebar_label[] = {
@LABELS@
};

static const gchar *
vilna_sidebar_list_name (void)
{
\tconst gchar * const *langs = g_get_language_names ();

\tfor (gsize l = 0; langs[l] != NULL; l++) {
\t\tfor (gsize i = 0; i < G_N_ELEMENTS (vilna_sidebar_label); i++) {
\t\t\tif (g_strcmp0 (vilna_sidebar_label[i].lang, langs[l]) == 0)
\t\t\t\treturn vilna_sidebar_label[i].text;
\t\t}
\t}
\treturn "Sections";
}

/* The title of a page of the main stack, without its mnemonic. */
static gchar *
vilna_sidebar_page_title (GsShell *shell, GsShellMode mode)
{
\tAdwViewStackPage *stack_page = adw_view_stack_get_page (shell->stack_main,
\t                                                        GTK_WIDGET (shell->pages[mode]));
\tconst gchar *title = stack_page != NULL ? adw_view_stack_page_get_title (stack_page) : NULL;
\tGString *out = g_string_new (NULL);

\tfor (const gchar *c = title; c != NULL && *c != '\\0'; c++) {
\t\tif (*c != '_')
\t\t\tg_string_append_c (out, *c);
\t}
\treturn g_string_free (out, FALSE);
}

static GtkWidget *
vilna_sidebar_add_row (GsShell     *shell,
                       const gchar *id,
                       const gchar *icon_name,
                       const gchar *label,
                       GtkWidget  **out_box)
{
\tGtkWidget *row = gtk_list_box_row_new ();
\tGtkWidget *box = gtk_box_new (GTK_ORIENTATION_HORIZONTAL, 12);
\tGtkWidget *image = gtk_image_new_from_icon_name (icon_name);
\tGtkWidget *text = gtk_label_new (label);
\tg_autofree gchar *mark_class = g_strdup_printf ("vilna-section-%s", id);

\tgtk_widget_add_css_class (image, "vilna-section-mark");
\tgtk_widget_add_css_class (image, mark_class);
\tgtk_accessible_update_property (GTK_ACCESSIBLE (image),
\t                                GTK_ACCESSIBLE_PROPERTY_LABEL, label, -1);
\tgtk_widget_set_hexpand (text, TRUE);
\tgtk_label_set_xalign (GTK_LABEL (text), 0.0);
\tgtk_label_set_ellipsize (GTK_LABEL (text), PANGO_ELLIPSIZE_END);
\tgtk_box_append (GTK_BOX (box), image);
\tgtk_box_append (GTK_BOX (box), text);
\tgtk_list_box_row_set_child (GTK_LIST_BOX_ROW (row), box);
\tgtk_accessible_update_property (GTK_ACCESSIBLE (row),
\t                                GTK_ACCESSIBLE_PROPERTY_LABEL, label, -1);
\tg_object_set_data_full (G_OBJECT (row), "vilna-id", g_strdup (id), g_free);
\tgtk_list_box_append (shell->vilna_sidebar_list, row);
\tif (out_box != NULL)
\t\t*out_box = box;
\treturn row;
}

static gboolean
vilna_sidebar_counter_to_label (GBinding     *binding,
                                const GValue *from,
                                GValue       *to,
                                gpointer      user_data)
{
\tguint counter = g_value_get_uint (from);
\tg_value_take_string (to, counter > 0 ? g_strdup_printf ("%u", counter) : g_strdup (""));
\treturn TRUE;
}

static gboolean
vilna_sidebar_counter_to_visible (GBinding     *binding,
                                  const GValue *from,
                                  GValue       *to,
                                  gpointer      user_data)
{
\tg_value_set_boolean (to, g_value_get_uint (from) > 0);
\treturn TRUE;
}

/* A line between the sections and the pages of the user's own apps. */
static void
vilna_sidebar_header_func (GtkListBoxRow *row,
                           GtkListBoxRow *before,
                           gpointer       user_data)
{
\tconst gchar *id = g_object_get_data (G_OBJECT (row), "vilna-id");

\tif (before != NULL && (g_strcmp0 (id, "installed") == 0 || g_strcmp0 (id, @FIRST@) == 0))
\t\tgtk_list_box_row_set_header (row, gtk_separator_new (GTK_ORIENTATION_HORIZONTAL));
\telse
\t\tgtk_list_box_row_set_header (row, NULL);
}

static void
vilna_sidebar_setup (GsShell *shell)
{
\tGsCategoryManager *manager = gs_plugin_loader_get_category_manager (shell->plugin_loader);
\tg_autofree gchar *explore = vilna_sidebar_page_title (shell, GS_SHELL_MODE_OVERVIEW);
\tg_autofree gchar *installed = vilna_sidebar_page_title (shell, GS_SHELL_MODE_INSTALLED);
\tg_autofree gchar *updates = vilna_sidebar_page_title (shell, GS_SHELL_MODE_UPDATES);
\tGtkWidget *row;
\tGtkWidget *box = NULL;
\tGtkWidget *badge;

\tgtk_accessible_update_property (GTK_ACCESSIBLE (shell->vilna_sidebar_list),
\t                                GTK_ACCESSIBLE_PROPERTY_LABEL, vilna_sidebar_list_name (), -1);
\tgtk_list_box_set_header_func (shell->vilna_sidebar_list, vilna_sidebar_header_func, NULL, NULL);
#if GTK_CHECK_VERSION(4, 18, 0)
\t/* One Tab stop for the whole panel; the arrows move between its rows. */
\tgtk_list_box_set_tab_behavior (shell->vilna_sidebar_list, GTK_LIST_TAB_ITEM);
#endif

\tvilna_sidebar_add_row (shell, "overview", "software-explore-symbolic", explore, NULL);
\tfor (gsize i = 0; vilna_sidebar_sections[i] != NULL; i++) {
\t\tg_autoptr(GsCategory) category = gs_category_manager_lookup (manager, vilna_sidebar_sections[i]);
\t\tif (category == NULL) {
\t\t\tg_warning ("Vilna: no category for the section %s", vilna_sidebar_sections[i]);
\t\t\tcontinue;
\t\t}
\t\tvilna_sidebar_add_row (shell, vilna_sidebar_sections[i],
\t\t                       gs_category_get_icon_name (category),
\t\t                       gs_category_get_name (category), NULL);
\t}
\tvilna_sidebar_add_row (shell, "installed", "software-installed-symbolic", installed, NULL);
\trow = vilna_sidebar_add_row (shell, "updates", "software-updates-symbolic", updates, &box);
\tg_object_bind_property (shell->pages[GS_SHELL_MODE_UPDATES], "visible",
\t                        row, "visible", G_BINDING_SYNC_CREATE);

\t/* The number of updates, beside the name. */
\tbadge = gtk_label_new (NULL);
\tgtk_widget_add_css_class (badge, "vilna-sidebar-badge");
\tgtk_widget_set_valign (badge, GTK_ALIGN_CENTER);
\tgtk_box_append (GTK_BOX (box), badge);
\tg_object_bind_property_full (shell->pages[GS_SHELL_MODE_UPDATES], "counter",
\t                             badge, "label", G_BINDING_SYNC_CREATE,
\t                             vilna_sidebar_counter_to_label, NULL, NULL, NULL);
\tg_object_bind_property_full (shell->pages[GS_SHELL_MODE_UPDATES], "counter",
\t                             badge, "visible", G_BINDING_SYNC_CREATE,
\t                             vilna_sidebar_counter_to_visible, NULL, NULL, NULL);
}

/* Select the row of the page on show; a search unselects, the details of an
 * app keep the row the user came from. */
static void
vilna_sidebar_sync (GsShell *shell)
{
\tGsShellMode mode = gs_shell_get_mode (shell);
\tconst gchar *id = NULL;

\tswitch (mode) {
\tcase GS_SHELL_MODE_OVERVIEW:
\t\tid = "overview";
\t\tbreak;
\tcase GS_SHELL_MODE_INSTALLED:
\t\tid = "installed";
\t\tbreak;
\tcase GS_SHELL_MODE_UPDATES:
\t\tid = "updates";
\t\tbreak;
\tcase GS_SHELL_MODE_CATEGORY: {
\t\tGsCategory *category = gs_category_page_get_category (GS_CATEGORY_PAGE (shell->pages[mode]));
\t\tid = category != NULL ? gs_category_get_id (category) : NULL;
\t\tbreak;
\t}
\tcase GS_SHELL_MODE_SEARCH:
\t\tgtk_list_box_unselect_all (shell->vilna_sidebar_list);
\t\treturn;
\tdefault:
\t\treturn;
\t}

\tfor (GtkWidget *child = gtk_widget_get_first_child (GTK_WIDGET (shell->vilna_sidebar_list));
\t     child != NULL; child = gtk_widget_get_next_sibling (child)) {
\t\tif (GTK_IS_LIST_BOX_ROW (child) &&
\t\t    g_strcmp0 (g_object_get_data (G_OBJECT (child), "vilna-id"), id) == 0) {
\t\t\tgtk_list_box_select_row (shell->vilna_sidebar_list, GTK_LIST_BOX_ROW (child));
\t\t\treturn;
\t\t}
\t}
\tgtk_list_box_unselect_all (shell->vilna_sidebar_list);
}

static void
vilna_sidebar_row_activated_cb (GtkListBox    *list,
                                GtkListBoxRow *row,
                                GsShell       *shell)
{
\tconst gchar *id = g_object_get_data (G_OBJECT (row), "vilna-id");
\tg_autoptr(GsCategory) category = NULL;

\tif (id == NULL)
\t\treturn;
\tif (adw_overlay_split_view_get_collapsed (shell->vilna_split))
\t\tadw_overlay_split_view_set_show_sidebar (shell->vilna_split, FALSE);

\tif (g_str_equal (id, "overview")) {
\t\tgs_shell_change_mode (shell, GS_SHELL_MODE_OVERVIEW, NULL, TRUE);
\t\treturn;
\t}
\tif (g_str_equal (id, "installed")) {
\t\tgs_shell_change_mode (shell, GS_SHELL_MODE_INSTALLED, NULL, TRUE);
\t\treturn;
\t}
\tif (g_str_equal (id, "updates")) {
\t\tgs_shell_change_mode (shell, GS_SHELL_MODE_UPDATES, NULL, TRUE);
\t\treturn;
\t}

\tcategory = gs_category_manager_lookup (gs_plugin_loader_get_category_manager (shell->plugin_loader), id);
\tif (category == NULL)
\t\treturn;
\tif (gs_shell_get_mode (shell) == GS_SHELL_MODE_CATEGORY) {
\t\t/* gs_shell_change_mode() does nothing for the mode on show */
\t\tgs_category_page_set_category (GS_CATEGORY_PAGE (shell->pages[GS_SHELL_MODE_CATEGORY]), category);
\t\tgs_page_scroll_up (shell->pages[GS_SHELL_MODE_CATEGORY]);
\t\treturn;
\t}
\tgs_shell_show_category (shell, category);
}

"""


def sidebar_c(sections: list[dict]) -> str:
    ids = "\n".join(f"\t{c_str(s['id'])}," for s in sections)
    labels = "\n".join(f"\t{{ {c_str(lang)}, {c_str(SECTIONS_LABEL[lang])} }}," for lang in LANGUAGES)
    return (SIDEBAR_C.replace("@SECTIONS@", ids).replace("@LABELS@", labels)
            .replace("@FIRST@", c_str(sections[0]["id"])))


def sidebar_css(sections: list[dict]) -> str:
    out = ["\n/* Vilna: the side panel. Each section's mark is its icon on its own\n"
           " * colour, so the colour is not the only sign: the name is beside it. */\n"
           ".vilna-section-mark {\n\tborder-radius: 6px;\n\tpadding: 4px;\n}\n"
           ".vilna-sidebar-badge {\n\tbackground-color: @accent_bg_color;\n"
           "\tcolor: @accent_fg_color;\n\tborder-radius: 9px;\n\tpadding: 0 6px;\n"
           "\tmin-width: 6px;\n\tfont-size: smaller;\n\tfont-weight: bold;\n}\n"]
    dark = []
    for s in sections:
        a = darken(s["colors"][0])
        out.append(f".vilna-section-mark.vilna-section-{s['id']} {{\n"
                   f"\tbackground-color: {a};\n\tcolor: white;\n}}\n")
        # In the dark style the second, lighter colour (still darkened for
        # white at 4.5:1), so night-blue marks do not melt into the panel.
        dark.append(f"\t.vilna-section-mark.vilna-section-{s['id']} {{\n"
                    f"\t\tbackground-color: {darken(s['colors'][1])};\n\t}}\n")
    # A light rim keeps every square apart from the dark panel.
    dark.append("\t.vilna-section-mark {\n\t\tbox-shadow: inset 0 0 0 1px alpha(white, 0.45);\n\t}\n")
    out.append("@media (prefers-color-scheme: dark) {\n" + "".join(dark) + "}\n")
    return "".join(out)


def apply_sidebar(sections: list[dict]) -> None:
    ui = Path("src/gs-shell.ui")
    text = ui.read_text(encoding="utf-8")
    m = re.search(r'(?m)^( *)<property name="child">\n( *)<object class="AdwLeaflet" id="details_leaflet">\n', text)
    if m is None or text.count('id="details_leaflet"') != 1:
        fail(ui, "no single details_leaflet child of the toast overlay", text, "details_leaflet")
    indent = m.group(2)
    close = text.find(f"\n{indent}</object>\n", m.end())
    if close < 0:
        fail(ui, "no end of details_leaflet", text, "details_leaflet")
    close += 1 + len(indent) + len("</object>\n")
    inner = text[m.start(2):close]
    inner = "".join(("    " + line if line.strip() else line) for line in inner.splitlines(True))
    new = (text[:m.start(2)] + indent + SIDEBAR_UI.format(i=indent)
           + inner + f"{indent}  </property>\n{indent}</object>\n" + text[close:])
    ui.write_text(new, encoding="utf-8")

    # The page switcher of the header bar gives way to the side panel; narrow
    # windows keep the switcher bar at the bottom and hide the panel.
    replace("src/gs-shell.ui",
            r'(?s)<property name="title-widget">\s*<object class="AdwViewSwitcher">\s*'
            r'<property name="stack">stack_main</property>\s*<property name="policy">wide</property>\s*'
            r'</object>\s*</property>',
            '<property name="title-widget">\n<object class="GtkBox"/>\n</property>',
            "AdwViewSwitcher")
    replace("src/gs-shell.ui",
            r'(<setter object="sidebar_switcher" property="reveal">True</setter>\n)',
            '<setter object="sidebar_switcher" property="reveal">True</setter>\n'
            '        <setter object="vilna_split" property="collapsed">True</setter>\n'
            '        <setter object="vilna_split" property="show-sidebar">False</setter>\n',
            "sidebar_switcher")

    shell = "src/gs-shell.c"
    replace(shell, r"(?m)^\tAdwViewStack\t\t\*stack_main;\n",
            "\tAdwViewStack\t\t*stack_main;\n"
            "\tAdwOverlaySplitView\t*vilna_split;\n"
            "\tGtkListBox\t\t*vilna_sidebar_list;\n", "stack_main;")
    replace(shell, r"(?m)^static void\nstack_notify_visible_child_cb \(GObject    \*object,\n",
            sidebar_c(sections) + "static void\nstack_notify_visible_child_cb (GObject    *object,\n",
            "stack_notify_visible_child_cb (")
    replace(shell, r"(?m)^(\tupdate_header_widgets \(shell\);\n\n\t/\* do action for mode \*/\n)",
            "\tupdate_header_widgets (shell);\n\tvilna_sidebar_sync (shell);\n\n\t/* do action for mode */\n",
            "update_header_widgets (shell);")
    # The stack changes before the category page gets its category, so the
    # sync above sees the old one; sync again once the page is set.
    replace(shell, r"(?m)^\tif \(scroll_up\)\n\t\tgs_page_scroll_up \(page\);\n\}\n",
            "\tvilna_sidebar_sync (shell);\n\n\tif (scroll_up)\n\t\tgs_page_scroll_up (page);\n}\n",
            "gs_page_scroll_up (page);")
    replace(shell, r"(?m)^(\t/\* set up pages \*/\n\tgs_shell_setup_pages \(shell\);\n)",
            "\t/* set up pages */\n\tgs_shell_setup_pages (shell);\n\tvilna_sidebar_setup (shell);\n",
            "gs_shell_setup_pages (shell);")
    replace(shell, r"(?m)^\tgtk_widget_class_bind_template_child \(widget_class, GsShell, stack_main\);\n",
            "\tgtk_widget_class_bind_template_child (widget_class, GsShell, stack_main);\n"
            "\tgtk_widget_class_bind_template_child (widget_class, GsShell, vilna_split);\n"
            "\tgtk_widget_class_bind_template_child (widget_class, GsShell, vilna_sidebar_list);\n",
            "stack_main);")
    replace(shell, r"(?m)^\tgtk_widget_class_bind_template_callback \(widget_class, search_changed_handler\);\n",
            "\tgtk_widget_class_bind_template_callback (widget_class, search_changed_handler);\n"
            "\tgtk_widget_class_bind_template_callback (widget_class, vilna_sidebar_row_activated_cb);\n",
            "search_changed_handler);")

    with Path("src/style.css").open("a", encoding="utf-8") as f:
        f.write(sidebar_css(sections))


# ---------------------------------------------------------------- the name

VILNA_HOME_C = r"""/* Vilna: the carousel of the home page shows the slots of the showcase of
 * the store (vilna-store-content, ADR 0037 point 4). */
static void
gs_overview_page_vilna_refine_cb (GObject *source_object,
                                  GAsyncResult *res,
                                  gpointer user_data)
{
	GsOverviewPage *self = GS_OVERVIEW_PAGE (user_data);
	GsPluginLoader *plugin_loader = GS_PLUGIN_LOADER (source_object);
	g_autoptr(GError) error = NULL;
	g_autoptr(GsPluginJobRefine) refine_job = NULL;
	g_autoptr(GsAppList) found = gs_app_list_new ();
	g_autoptr(GsAppList) picked = NULL;
	GsAppList *list;

	g_object_set_data (G_OBJECT (self), "vilna-home-loading", NULL);
	gs_plugin_loader_job_process_finish (plugin_loader, res, (GsPluginJob **) &refine_job, &error);
	if (g_error_matches (error, GS_PLUGIN_ERROR, GS_PLUGIN_ERROR_CANCELLED) ||
	    g_error_matches (error, G_IO_ERROR, G_IO_ERROR_CANCELLED))
		goto out;
	if (refine_job == NULL || self->featured_overwritten)
		goto out;

	list = gs_plugin_job_refine_get_result_list (refine_job);
	for (guint i = 0; list != NULL && i < gs_app_list_length (list); i++) {
		GsApp *app = gs_app_list_index (list, i);

		if (!gs_app_has_quirk (app, GS_APP_QUIRK_IS_WILDCARD) &&
		    filter_hi_res_icon (app, self))
			gs_app_list_add (found, app);
	}
	picked = vilna_showcase_pick (found, "home", NULL, NULL);
	if (gs_app_list_length (picked) == 0) {
		g_debug ("none of the apps of the home slots was found; keeping the upstream pick");
		goto out;
	}
	g_object_set_data (G_OBJECT (self), "vilna-home-applied", GINT_TO_POINTER (1));
	gtk_widget_set_visible (self->featured_carousel, TRUE);
	gs_featured_carousel_set_apps (GS_FEATURED_CAROUSEL (self->featured_carousel), picked);
	self->empty = FALSE;

out:
	gs_overview_page_decrement_action_cnt (self);
}

static void
gs_overview_page_vilna_load (GsOverviewPage *self)
{
	g_auto(GStrv) ids = vilna_showcase_ids ("home");
	g_autoptr(GsAppList) wildcards = NULL;
	g_autoptr(GsPluginJob) plugin_job = NULL;

	if (ids[0] == NULL || g_object_get_data (G_OBJECT (self), "vilna-home-loading") != NULL)
		return;

	wildcards = gs_app_list_new ();
	for (guint i = 0; ids[i] != NULL; i++) {
		g_autoptr(GsApp) app = gs_app_new (ids[i]);

		gs_app_add_quirk (app, GS_APP_QUIRK_IS_WILDCARD);
		gs_app_list_add (wildcards, app);
	}
	plugin_job = gs_plugin_job_refine_new (wildcards,
					       GS_PLUGIN_REFINE_FLAGS_INTERACTIVE,
					       GS_PLUGIN_REFINE_REQUIRE_FLAGS_ICON);
	g_object_set_data (G_OBJECT (self), "vilna-home-loading", GINT_TO_POINTER (1));
	self->action_cnt++;
	gs_plugin_loader_job_process_async (self->plugin_loader, plugin_job, self->cancellable,
					    gs_overview_page_vilna_refine_cb, self);
}

"""


def apply_carousel() -> None:
    """The banners come from the showcase of the store (ADR 0037 point 4,
    vilna-showcase.c): the top carousel of a section and of the home page
    shows the slots of showcase.json for today instead of a random pick.
    With no slot for today, or none of its apps in the catalog, the upstream
    pick stays."""
    replace("src/meson.build", r"(?m)^(  )'vilna-layout-search\.c',\n",
            "  'vilna-layout-search.c',\n  'vilna-privacy.c',\n  'vilna-showcase.c',\n", "vilna-layout-search.c")

    path = "src/gs-category-page.c"
    replace(path, r'#include "gs-app-list-private.h"\n',
            '#include "gs-app-list-private.h"\n#include "vilna-showcase.h"\n', "gs-app-list-private")
    replace(path, r'(?m)^static GsAppList \*\nchoose_top_carousel_apps \(',
            "static gboolean\n"
            "vilna_showcase_icon_filter (GsApp *app, gpointer user_data)\n"
            "{\n"
            "\treturn app_has_hi_res_icon (GS_CATEGORY_PAGE (user_data), app);\n"
            "}\n\n"
            "static GsAppList *\nchoose_top_carousel_apps (", "choose_top_carousel_apps")
    replace(path, r'\tg_autoptr\(GRand\) top_carousel_rand = NULL;\n\n',
            "\tg_autoptr(GRand) top_carousel_rand = NULL;\n"
            "\tg_autoptr(GsAppList) showcase_apps = (data->apps != NULL && data->page->category != NULL) ?\n"
            "\t\tvilna_showcase_pick (data->apps, gs_category_get_id (data->page->category),\n"
            "\t\t\t\t     vilna_showcase_icon_filter, data->page) : NULL;\n\n"
            "\tif (showcase_apps != NULL && gs_app_list_length (showcase_apps) > 0)\n"
            "\t\treturn g_steal_pointer (&showcase_apps);\n\n",
            "top_carousel_rand")

    path = "src/gs-overview-page.c"
    replace(path, r'#include "gs-featured-carousel.h"\n',
            '#include "gs-featured-carousel.h"\n#include "vilna-showcase.h"\n', "gs-featured-carousel")
    # The apps of the home slots are looked up by id (a refine job resolves
    # the wildcard apps from every catalog), not by a mark on them; when
    # they are found they take the carousel, else the upstream pick stays.
    replace(path, r'(?m)^(static void\ngs_overview_page_get_featured_cb \()',
            VILNA_HOME_C + "static void\ngs_overview_page_get_featured_cb (", "gs_overview_page_get_featured_cb")
    replace(path, r'\tif \(self->featured_overwritten\) \{\n\t\tg_debug \("Skipping set of featured apps, because being overwritten"\);',
            "\tif (self->featured_overwritten || g_object_get_data (G_OBJECT (self), \"vilna-home-applied\") != NULL) {\n"
            "\t\tg_debug (\"Skipping set of featured apps, because being overwritten\");",
            "Skipping set of featured apps")
    replace(path,
            r'(\t\t\t\t\t\t    gs_overview_page_get_featured_cb,\n\t\t\t\t\t\t    self\);\n\t\tself->action_cnt\+\+;\n\t\}\n)',
            "\t\t\t\t\t\t    gs_overview_page_get_featured_cb,\n\t\t\t\t\t\t    self);\n\t\tself->action_cnt++;\n\t}\n"
            "\n\tgs_overview_page_vilna_load (self);\n",
            "gs_overview_page_get_featured_cb")


MOSAIC_C = r"""/* Vilna: the cards beside the banner (vilna-mosaic.c). */
static void
vilna_overview_app_clicked (GsApp *app, gpointer user_data)
{
	GsOverviewPage *self = GS_OVERVIEW_PAGE (user_data);

	gs_shell_show_app (self->shell, app);
}

static void
vilna_overview_category_clicked (GsCategory *category, gpointer user_data)
{
	GsOverviewPage *self = GS_OVERVIEW_PAGE (user_data);

	gs_shell_show_category (self->shell, category);
}

static void
gs_overview_page_vilna_card_cb (GObject *source_object,
                                GAsyncResult *res,
                                gpointer user_data)
{
	GsOverviewPage *self = GS_OVERVIEW_PAGE (user_data);
	GsPluginLoader *plugin_loader = GS_PLUGIN_LOADER (source_object);
	g_autoptr(GError) error = NULL;
	g_autoptr(GsPluginJobRefine) refine_job = NULL;
	g_autoptr(GsAppList) found = gs_app_list_new ();
	g_autoptr(GsAppList) picked = NULL;
	GsAppList *list;

	g_object_set_data (G_OBJECT (self), "vilna-card-loading", NULL);
	gs_plugin_loader_job_process_finish (plugin_loader, res, (GsPluginJob **) &refine_job, &error);
	if (g_error_matches (error, GS_PLUGIN_ERROR, GS_PLUGIN_ERROR_CANCELLED) ||
	    g_error_matches (error, G_IO_ERROR, G_IO_ERROR_CANCELLED))
		goto out;
	if (refine_job == NULL)
		goto out;

	list = gs_plugin_job_refine_get_result_list (refine_job);
	for (guint i = 0; list != NULL && i < gs_app_list_length (list); i++) {
		GsApp *app = gs_app_list_index (list, i);

		if (!gs_app_has_quirk (app, GS_APP_QUIRK_IS_WILDCARD) &&
		    gs_app_get_name (app) != NULL)
			gs_app_list_add (found, app);
	}
	picked = vilna_showcase_pick (found, "home-card", NULL, NULL);
	vilna_mosaic_set_app (self->featured_carousel,
			      gs_app_list_length (picked) > 0 ? gs_app_list_index (picked, 0) : NULL);

out:
	gs_overview_page_decrement_action_cnt (self);
}

static void
gs_overview_page_vilna_load_card (GsOverviewPage *self)
{
	g_auto(GStrv) ids = vilna_showcase_ids ("home-card");
	g_autoptr(GsAppList) wildcards = NULL;
	g_autoptr(GsPluginJob) plugin_job = NULL;

	if (ids[0] == NULL) {
		vilna_mosaic_set_app (self->featured_carousel, NULL);
		return;
	}
	if (g_object_get_data (G_OBJECT (self), "vilna-card-loading") != NULL)
		return;

	wildcards = gs_app_list_new ();
	for (guint i = 0; ids[i] != NULL; i++) {
		g_autoptr(GsApp) app = gs_app_new (ids[i]);

		gs_app_add_quirk (app, GS_APP_QUIRK_IS_WILDCARD);
		gs_app_list_add (wildcards, app);
	}
	plugin_job = gs_plugin_job_refine_new (wildcards,
					       GS_PLUGIN_REFINE_FLAGS_INTERACTIVE,
					       GS_PLUGIN_REFINE_REQUIRE_FLAGS_ICON);
	g_object_set_data (G_OBJECT (self), "vilna-card-loading", GINT_TO_POINTER (1));
	self->action_cnt++;
	gs_plugin_loader_job_process_async (self->plugin_loader, plugin_job, self->cancellable,
					    gs_overview_page_vilna_card_cb, self);
}

"""


def apply_mosaic(sections: list[dict]) -> None:
    """The Explore page is a mosaic (ADR 0037 point 3): the banner, one app
    and two sections. Runs after apply_carousel()."""
    replace("src/meson.build", r"(?m)^(  )'vilna-layout-search\.c',\n",
            "  'vilna-layout-search.c',\n  'vilna-mosaic.c',\n", "vilna-layout-search.c")

    path = "src/gs-overview-page.c"
    replace(path, r'#include "vilna-showcase\.h"\n',
            '#include "vilna-showcase.h"\n#include "vilna-mosaic.h"\n', "vilna-showcase.h")
    replace(path, r'(?m)^(static void\ngs_overview_page_get_featured_cb \()',
            MOSAIC_C + "static void\ngs_overview_page_get_featured_cb (", "gs_overview_page_get_featured_cb")
    replace(path, r'\tgs_overview_page_vilna_load \(self\);\n',
            "\tgs_overview_page_vilna_load (self);\n\tgs_overview_page_vilna_load_card (self);\n",
            "gs_overview_page_vilna_load")
    # The sections of the cards: with the category tiles, after their sizes
    # are verified.
    replace(path, r'\tif \(added_cnt > 0\)\n\t\tself->empty = FALSE;\n',
            "\tif (added_cnt > 0)\n\t\tself->empty = FALSE;\n"
            "\tvilna_mosaic_set_categories (self->featured_carousel, list);\n",
            "added_cnt > 0")
    replace(path, r'\t/\* avoid a ref cycle \*/\n\tself->shell = shell;\n',
            "\t/* avoid a ref cycle */\n\tself->shell = shell;\n"
            "\tvilna_mosaic_attach (self->featured_carousel, self->flowbox_categories,\n"
            "\t\t\t     vilna_overview_app_clicked,\n"
            "\t\t\t     vilna_overview_category_clicked, self);\n",
            "self->shell = shell;")

    with Path("src/style.css").open("a", encoding="utf-8") as f:
        f.write(mosaic_css(sections))


def mosaic_css(sections: list[dict]) -> str:
    """Each section card: the section's cover (Dmytro Sizmin, the package
    vilna-store-content) with its motif, on the light cover in the light
    style and the dark one in the dark style."""
    out = ["\n/* Vilna: the mosaic of the Explore page. */\n"
           # White on a dark disc reads on whatever the banner shows.
           ".vilna-mosaic-banner button.circular {\n\tcolor: white;\n"
           "\tbackground-color: alpha(black, 0.45);\n"
           "\tborder: 12px solid transparent;\n\tbackground-clip: padding-box;\n}\n"
           ".vilna-mosaic-banner button.circular:hover {\n"
           "\tbackground-color: alpha(black, 0.65);\n}\n"
           ".vilna-mosaic-app {\n\tpadding: 18px 24px;\n\tborder-radius: 18px;\n"
           "\tbackground-color: alpha(@accent_bg_color, 0.10);\n}\n"
           ".vilna-mosaic-app:hover {\n\tbackground-color: alpha(@accent_bg_color, 0.16);\n}\n"
           ".vilna-mosaic-section {\n\tpadding: 16px;\n\tborder-radius: 18px;\n"
           "\tbackground-size: cover;\n\tbackground-repeat: no-repeat;\n"
           "\tbackground-position: 36% 50%;\n}\n"
           ".vilna-mosaic-section:hover {\n\tfilter: brightness(1.04);\n}\n"]
    dark = []
    for s in sections:
        sel = f".vilna-mosaic-section.vilna-mosaic-{s['id']}"
        url = f"file://{COVERS}/{s['id']}"
        out.append(f"{sel} {{\n\tbackground-image: url('{url}-light.svg');\n\tcolor: #13213A;\n}}\n")
        dark.append(f"\t{sel} {{\n\t\tbackground-image: url('{url}-dark.svg');\n\t\tcolor: #FFFFFF;\n\t}}\n")
    out.append("@media (prefers-color-scheme: dark) {\n" + "".join(dark) + "}\n")
    return "".join(out)


ABOUT_CSS = """
/* Vilna: the trust marks of the app page (ADR 0037 point 6). */
.vilna-trust {
  border: 1px solid alpha(currentColor, 0.4);
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 0.9em;
}
.vilna-trust-warning {
  border-style: dashed;
}
"""


def apply_about() -> None:
    """The app page shows the store's own words about the app under its
    summary (ADR 0037 point 6, vilna_showcase_about); the author's
    description stays below."""
    path = "src/gs-details-page.c"
    replace(path, r'#include "gs-toast\.h"\n', '#include "gs-toast.h"\n#include "vilna-showcase.h"\n', "gs-toast.h")
    replace(path, r"(?m)^\tGtkWidget\t\t\*box_details_description;\n",
            "\tGtkWidget\t\t*box_details_description;\n\tGtkWidget\t\t*vilna_about;\n\tGtkWidget\t\t*vilna_privacy;\n",
            "*box_details_description;")
    replace(path,
            r"\t\tgtk_widget_set_visible \(self->application_details_summary, FALSE\);\n\t\}\n",
            "\t\tgtk_widget_set_visible (self->application_details_summary, FALSE);\n\t}\n"
            "\t{\n"
            "\t\tGtkBox *parent = GTK_BOX (gtk_widget_get_parent (self->application_details_summary));\n\n"
            "\t\tif (self->vilna_about != NULL)\n"
            "\t\t\tgtk_box_remove (parent, self->vilna_about);\n"
            "\t\tself->vilna_about = vilna_showcase_about (self->app);\n"
            "\t\tif (self->vilna_about != NULL)\n"
            "\t\t\tgtk_box_insert_child_after (parent, self->vilna_about, self->application_details_summary);\n"
            "\t\t/* The privacy marks go above the texts of the store. */\n"
            "\t\tif (self->vilna_privacy != NULL)\n"
            "\t\t\tgtk_box_remove (parent, self->vilna_privacy);\n"
            "\t\tself->vilna_privacy = vilna_showcase_privacy (self->app);\n"
            "\t\tif (self->vilna_privacy != NULL)\n"
            "\t\t\tgtk_box_insert_child_after (parent, self->vilna_privacy, self->application_details_summary);\n"
            "\t}\n",
            "application_details_summary, FALSE")
    with Path("src/style.css").open("a", encoding="utf-8") as f:
        f.write(ABOUT_CSS)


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
    apply_sidebar(sections)
    apply_name()
    apply_carousel()
    apply_mosaic(sections)
    apply_about()
    print(f"vilna-store-sections: {len(sections)} sections, side panel, name Store/Крамниця, showcase carousel, mosaic: applied")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
