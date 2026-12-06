/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: the banners of the store come from its showcase. See
 * vilna-showcase.h.
 */

#include "config.h"

#include <string.h>
#include <adwaita.h>
#include <json-glib/json-glib.h>

#include "vilna-showcase.h"

#define VILNA_SHOWCASE_MAX 5
#define VILNA_SHOWCASE_COVERS "/usr/share/vilna-store/covers"

/* The cover of the section as the background of the banner tile (the
 * covers of vilna-store-content, 1200x400: the left third is calm, for the
 * text). The text colours are those covers.py checks the contrast with. The
 * home page has no cover of its own and keeps the look of the app. */
static void
vilna_showcase_set_cover (GsApp *app, const gchar *page_id)
{
	gboolean dark = adw_style_manager_get_dark (adw_style_manager_get_default ());
	const gchar *text = dark ? "#FFFFFF" : "#13213A";
	g_autofree gchar *css = NULL;

	if (g_strcmp0 (page_id, "home") == 0)
		return;
	css = g_strdup_printf ("#tile {\n"
			       "  background-image: url('file://%s/%s-%s.svg');\n"
			       "  background-size: cover;\n"
			       "  background-position: center;\n"
			       "  color: %s;\n"
			       "}\n"
			       "#name { color: %s; }\n"
			       "#summary { color: %s; }\n",
			       VILNA_SHOWCASE_COVERS, page_id, dark ? "dark" : "light",
			       text, text, text);
	gs_app_set_metadata (app, "GnomeSoftware::FeatureTile-css", css);
}

static const gchar *
vilna_showcase_headline (JsonObject *slot)
{
	const gchar * const *langs = g_get_language_names ();
	JsonObject *headline;

	if (!json_object_has_member (slot, "headline") ||
	    !JSON_NODE_HOLDS_OBJECT (json_object_get_member (slot, "headline")))
		return NULL;
	headline = json_object_get_object_member (slot, "headline");

	for (guint i = 0; langs[i] != NULL; i++) {
		g_autofree gchar *lang = g_strdup (langs[i]);
		gchar *cut = strpbrk (lang, "._");

		if (g_strcmp0 (lang, "C") == 0)
			continue;
		if (json_object_get_string_member_with_default (headline, lang, NULL) != NULL)
			return json_object_get_string_member (headline, lang);
		if (cut != NULL) {
			*cut = '\0';
			if (json_object_get_string_member_with_default (headline, lang, NULL) != NULL)
				return json_object_get_string_member (headline, lang);
		}
	}
	return json_object_get_string_member_with_default (headline, "en", NULL);
}

static gint
vilna_showcase_position_cmp (gconstpointer a, gconstpointer b)
{
	JsonObject *sa = *(JsonObject * const *) a;
	JsonObject *sb = *(JsonObject * const *) b;

	return (gint) json_object_get_int_member_with_default (sa, "position", 0) -
	       (gint) json_object_get_int_member_with_default (sb, "position", 0);
}

/* The slots of today for @page_id, by position. The slots belong to @parser,
 * which the caller keeps alive while it uses them. */
static GPtrArray *
vilna_showcase_slots (JsonParser *parser, const gchar *page_id)
{
	g_autoptr(GPtrArray) slots = g_ptr_array_new ();
	g_autoptr(GDateTime) now = g_date_time_new_now_local ();
	g_autofree gchar *today = g_date_time_format (now, "%Y-%m-%d");
	g_autoptr(GError) error = NULL;
	const gchar *path = g_getenv ("VILNA_STORE_SHOWCASE");
	JsonObject *root;
	JsonArray *all;
	gboolean sponsored_enabled;

	if (path == NULL)
		path = "/usr/share/vilna-store/showcase.json";
	if (!json_parser_load_from_file (parser, path, &error)) {
		g_debug ("no store showcase: %s", error->message);
		return g_steal_pointer (&slots);
	}
	if (!JSON_NODE_HOLDS_OBJECT (json_parser_get_root (parser)))
		return g_steal_pointer (&slots);
	root = json_node_get_object (json_parser_get_root (parser));
	if (!json_object_has_member (root, "slots") ||
	    !JSON_NODE_HOLDS_ARRAY (json_object_get_member (root, "slots")))
		return g_steal_pointer (&slots);
	all = json_object_get_array_member (root, "slots");
	sponsored_enabled = json_object_get_boolean_member_with_default (root, "sponsored_enabled", FALSE);

	for (guint i = 0; i < json_array_get_length (all); i++) {
		JsonNode *node = json_array_get_element (all, i);
		JsonObject *slot;
		const gchar *start, *end;

		if (!JSON_NODE_HOLDS_OBJECT (node))
			continue;
		slot = json_node_get_object (node);
		if (g_strcmp0 (json_object_get_string_member_with_default (slot, "page", NULL), page_id) != 0)
			continue;
		if (!sponsored_enabled &&
		    g_strcmp0 (json_object_get_string_member_with_default (slot, "kind", NULL), "sponsored") == 0)
			continue;
		start = json_object_get_string_member_with_default (slot, "start", NULL);
		end = json_object_get_string_member_with_default (slot, "end", NULL);
		if (start == NULL || strcmp (start, today) > 0 ||
		    (end != NULL && strcmp (end, today) < 0))
			continue;
		g_ptr_array_add (slots, slot);
	}
	g_ptr_array_sort (slots, vilna_showcase_position_cmp);
	return g_steal_pointer (&slots);
}

static gboolean
vilna_showcase_is_app (GsApp *app, const gchar *app_id)
{
	const gchar *id = gs_app_get_id (app);

	if (id == NULL)
		return FALSE;
	return g_str_equal (id, app_id) ||
	       (g_str_has_prefix (id, app_id) && g_str_equal (id + strlen (app_id), ".desktop"));
}

gchar **
vilna_showcase_ids (const gchar *page_id)
{
	g_autoptr(JsonParser) parser = json_parser_new ();
	g_autoptr(GPtrArray) slots = vilna_showcase_slots (parser, page_id);
	g_autoptr(GPtrArray) ids = g_ptr_array_new_with_free_func (g_free);

	for (guint i = 0; i < slots->len && ids->len < VILNA_SHOWCASE_MAX; i++) {
		const gchar *app_id = json_object_get_string_member_with_default (g_ptr_array_index (slots, i), "app", NULL);

		if (app_id != NULL)
			g_ptr_array_add (ids, g_strdup (app_id));
	}
	g_ptr_array_add (ids, NULL);
	return (gchar **) g_ptr_array_free (g_steal_pointer (&ids), FALSE);
}

GsAppList *
vilna_showcase_pick (GsAppList *apps, const gchar *page_id, VilnaShowcaseFilter filter, gpointer user_data)
{
	g_autoptr(GsAppList) result = gs_app_list_new ();
	g_autoptr(JsonParser) parser = json_parser_new ();
	g_autoptr(GPtrArray) slots = NULL;

	if (apps == NULL)
		return g_steal_pointer (&result);
	slots = vilna_showcase_slots (parser, page_id);

	for (guint i = 0; i < slots->len && gs_app_list_length (result) < VILNA_SHOWCASE_MAX; i++) {
		JsonObject *slot = g_ptr_array_index (slots, i);
		const gchar *app_id = json_object_get_string_member_with_default (slot, "app", NULL);
		const gchar *headline = vilna_showcase_headline (slot);

		if (app_id == NULL)
			continue;
		for (guint j = 0; j < gs_app_list_length (apps); j++) {
			GsApp *app = gs_app_list_index (apps, j);

			if (!vilna_showcase_is_app (app, app_id))
				continue;
			if ((filter != NULL && !filter (app, user_data)) ||
			    gs_app_list_lookup (result, gs_app_get_unique_id (app)) != NULL)
				break;
			if (headline != NULL)
				gs_app_set_summary (app, GS_APP_QUALITY_HIGHEST, headline);
			vilna_showcase_set_cover (app, page_id);
			gs_app_list_add (result, app);
			break;
		}
	}
	return g_steal_pointer (&result);
}
