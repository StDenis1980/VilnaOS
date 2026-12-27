/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: the banners of the store come from its showcase. See
 * vilna-showcase.h.
 */

#include "config.h"

#include <string.h>
#include <adwaita.h>
#include <glib/gi18n-lib.h>
#include <json-glib/json-glib.h>

#include "vilna-showcase.h"
#include "vilna-privacy.h"

#define VILNA_SHOWCASE_MAX 5
#define VILNA_SHOWCASE_COVERS "/usr/share/vilna-store/covers"

/* The cover of the section as the background of the banner tile (the
 * covers of vilna-store-content, 1200x400: the left third is calm, for the
 * text). The text colours are those covers.py checks the contrast with. The
 * home page has no cover of its own: its banner is the big card of the
 * mosaic, white on the blue of ADR 0037 variant C in both styles. Without
 * this GNOME Software picks a background from the icon and writes on it in
 * the theme's grey-black, which reads badly on a strong colour. */
static void
vilna_showcase_set_cover (GsApp *app, const gchar *page_id)
{
	gboolean dark = adw_style_manager_get_dark (adw_style_manager_get_default ());
	const gchar *text = dark ? "#FFFFFF" : "#13213A";
	g_autofree gchar *css = NULL;

	/* The small card of the mosaic (vilna-mosaic.c) is no banner tile. */
	if (g_strcmp0 (page_id, "home-card") == 0)
		return;
	if (g_strcmp0 (page_id, "home") == 0) {
		/* White reads at 5.9:1 or more along the whole gradient. */
		gs_app_set_metadata (app, "GnomeSoftware::FeatureTile-css",
				     "#tile {\n"
				     "  background-image: linear-gradient(135deg, #1F345C 0%, #2458D8 100%);\n"
				     "  color: #FFFFFF;\n"
				     "}\n"
				     "#name { color: #FFFFFF; }\n"
				     "#summary { color: #FFFFFF; }\n");
		return;
	}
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

/* The appstream plugin sets the summary of an app at the same, highest,
 * quality as the headline and may do it after the slot was applied (a later
 * refine), which put the English summary of the Flatpak back on the banner
 * (issue #574). So the headline is kept on the app and put back whenever
 * the summary stops being it. Setting the same text again changes nothing,
 * so the handler does not loop. */
#define VILNA_HEADLINE_KEY "vilna-showcase-headline"

static void
vilna_showcase_summary_changed (GsApp *app, GParamSpec *pspec, gpointer user_data)
{
	const gchar *headline = g_object_get_data (G_OBJECT (app), VILNA_HEADLINE_KEY);

	if (headline != NULL && g_strcmp0 (gs_app_get_summary (app), headline) != 0)
		gs_app_set_summary (app, GS_APP_QUALITY_HIGHEST, headline);
}

static void
vilna_showcase_keep_headline (GsApp *app, const gchar *headline)
{
	gboolean watched = g_object_get_data (G_OBJECT (app), "vilna-showcase-watched") != NULL;

	g_object_set_data_full (G_OBJECT (app), VILNA_HEADLINE_KEY, g_strdup (headline), g_free);
	gs_app_set_summary (app, GS_APP_QUALITY_HIGHEST, headline);
	if (!watched) {
		g_object_set_data (G_OBJECT (app), "vilna-showcase-watched", GINT_TO_POINTER (1));
		g_signal_connect (app, "notify::summary", G_CALLBACK (vilna_showcase_summary_changed), NULL);
	}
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
				vilna_showcase_keep_headline (app, headline);
			vilna_showcase_set_cover (app, page_id);
			gs_app_list_add (result, app);
			break;
		}
	}
	return g_steal_pointer (&result);
}

/* The words of the app page that are not data, in the language of the text
 * they stand next to (the texts are in Ukrainian and English so far). */
static const struct {
	const gchar *id;
	const gchar *uk;
	const gchar *en;
} vilna_about_words[] = {
	{ "free", "Вільна програма", "Free software" },
	{ "verified-author", "Перевірений автор", "Verified author" },
	{ "offline", "Працює без інтернету", "Works offline" },
	{ "unofficial", "Неофіційна збірка", "Unofficial build" },
	{ "nonfree", "Невільна програма", "Non-free software" },
	{ "from-author", "Від автора", "From the author" },
};

static const gchar *
vilna_about_word (const gchar *id, const gchar *lang)
{
	for (guint i = 0; i < G_N_ELEMENTS (vilna_about_words); i++) {
		if (g_strcmp0 (vilna_about_words[i].id, id) == 0)
			return g_strcmp0 (lang, "uk") == 0 ? vilna_about_words[i].uk : vilna_about_words[i].en;
	}
	return NULL;
}

/* The member @name of @object when it is an object, else NULL. */
static JsonObject *
vilna_about_object (JsonObject *object, const gchar *name)
{
	if (object == NULL || !json_object_has_member (object, name) ||
	    !JSON_NODE_HOLDS_OBJECT (json_object_get_member (object, name)))
		return NULL;
	return json_object_get_object_member (object, name);
}

/* The language to show: the person's, when there is a hook in it, else
 * English. */
static gchar *
vilna_about_language (JsonObject *hook)
{
	const gchar * const *langs = g_get_language_names ();

	for (guint i = 0; langs[i] != NULL; i++) {
		g_autofree gchar *lang = g_strdup (langs[i]);
		gchar *cut = strpbrk (lang, "._");

		if (cut != NULL)
			*cut = '\0';
		if (json_object_has_member (hook, lang))
			return g_steal_pointer (&lang);
	}
	return g_strdup ("en");
}

static GtkWidget *
vilna_about_label (const gchar *text, const gchar *style_class)
{
	GtkWidget *label = gtk_label_new (text);

	gtk_label_set_xalign (GTK_LABEL (label), 0);
	gtk_label_set_wrap (GTK_LABEL (label), TRUE);
	gtk_label_set_max_width_chars (GTK_LABEL (label), 60);
	if (style_class != NULL)
		gtk_widget_add_css_class (label, style_class);
	return label;
}

GtkWidget *
vilna_showcase_about (GsApp *app)
{
	g_autoptr(JsonParser) parser = json_parser_new ();
	const gchar *path = g_getenv ("VILNA_STORE_SHOWCASE");
	const gchar *origin = gs_app_get_origin (app);
	JsonObject *texts, *text = NULL, *hook, *reasons;
	g_autoptr(GList) ids = NULL;
	g_autofree gchar *lang = NULL;
	const gchar *sentence;
	GtkWidget *box;

	if (gs_app_get_bundle_kind (app) != AS_BUNDLE_KIND_FLATPAK ||
	    (g_strcmp0 (origin, "flathub") != 0 && g_strcmp0 (origin, "vilna") != 0))
		return NULL;
	if (path == NULL)
		path = "/usr/share/vilna-store/showcase.json";
	if (!json_parser_load_from_file (parser, path, NULL) ||
	    !JSON_NODE_HOLDS_OBJECT (json_parser_get_root (parser)))
		return NULL;
	texts = vilna_about_object (json_node_get_object (json_parser_get_root (parser)), "texts");
	if (texts == NULL)
		return NULL;
	ids = json_object_get_members (texts);
	for (GList *l = ids; l != NULL && text == NULL; l = l->next) {
		if (vilna_showcase_is_app (app, l->data))
			text = vilna_about_object (texts, l->data);
	}
	hook = vilna_about_object (text, "hook");
	reasons = vilna_about_object (text, "reasons");
	if (hook == NULL || reasons == NULL)
		return NULL;
	lang = vilna_about_language (hook);
	sentence = json_object_get_string_member_with_default (hook, lang, NULL);
	if (sentence == NULL)
		return NULL;

	box = gtk_box_new (GTK_ORIENTATION_VERTICAL, 6);
	gtk_box_append (GTK_BOX (box), vilna_about_label (sentence, "title-4"));

	if (json_object_has_member (reasons, lang) &&
	    JSON_NODE_HOLDS_ARRAY (json_object_get_member (reasons, lang))) {
		JsonArray *list = json_object_get_array_member (reasons, lang);

		for (guint i = 0; i < json_array_get_length (list); i++) {
			const gchar *reason = json_array_get_string_element (list, i);
			g_autofree gchar *line = NULL;

			if (reason == NULL)
				continue;
			line = g_strdup_printf ("• %s", reason);
			gtk_box_append (GTK_BOX (box), vilna_about_label (line, NULL));
		}
	}

	if (json_object_has_member (text, "trust") &&
	    JSON_NODE_HOLDS_ARRAY (json_object_get_member (text, "trust"))) {
		JsonArray *trust = json_object_get_array_member (text, "trust");
		GtkWidget *marks = adw_wrap_box_new ();

		adw_wrap_box_set_child_spacing (ADW_WRAP_BOX (marks), 6);
		adw_wrap_box_set_line_spacing (ADW_WRAP_BOX (marks), 6);
		gtk_widget_set_margin_top (marks, 6);
		for (guint i = 0; i < json_array_get_length (trust); i++) {
			const gchar *id = json_array_get_string_element (trust, i);
			const gchar *word = vilna_about_word (id, lang);
			GtkWidget *mark;

			if (word == NULL)
				continue;
			mark = vilna_about_label (word, "vilna-trust");
			/* A warning, not praise: told apart by its border too. */
			if (g_strcmp0 (id, "unofficial") == 0 || g_strcmp0 (id, "nonfree") == 0)
				gtk_widget_add_css_class (mark, "vilna-trust-warning");
			adw_wrap_box_append (ADW_WRAP_BOX (marks), mark);
		}
		gtk_box_append (GTK_BOX (box), marks);
	}

	/* What follows on the page is the author's own description. */
	{
		GtkWidget *from = vilna_about_label (vilna_about_word ("from-author", lang), "heading");

		gtk_widget_set_margin_top (from, 12);
		gtk_box_append (GTK_BOX (box), from);
	}
	return box;
}

/* Whether the app may write where settings, start-up files or programs of
 * the person are. GNOME Software keeps such folders only as translated titles
 * (gs-flatpak-utils.c), so they are read as those. */
static gboolean
vilna_privacy_writes_settings (GsAppPermissions *permissions)
{
	const VilnaPrivacyFolder folders[] = {
		{ _("User configuration folder"), "~/.config" },
		{ _("User configuration subfolder %s"), "~/.config" },
		{ _("User data folder"), "~/.local/share" },
		{ _("User data subfolder %s"), "~/.local/share" },
		{ _("Home subfolder %s"), "~" },
		{ _("System folder %s"), "" },
	};
	const GPtrArray *titles = gs_app_permissions_get_filesystem_full (permissions);

	for (guint i = 0; titles != NULL && i < titles->len; i++) {
		if (vilna_privacy_folder_is_sensitive (g_ptr_array_index (titles, i),
						       folders, G_N_ELEMENTS (folders)))
			return TRUE;
	}
	return FALSE;
}

/* The privacy marks of the app page (ADR 0037 point 12): what the app is
 * allowed to do, in plain words, from the permissions of its Flatpak. */
GtkWidget *
vilna_showcase_privacy (GsApp *app)
{
	g_autoptr(GsAppPermissions) permissions = NULL;
	g_autoptr(GPtrArray) rules = NULL;
	VilnaPrivacyLang lang = vilna_privacy_language (g_get_language_names ());
	GtkWidget *box, *marks, *level;
	VilnaPrivacyTier tier;

	if (gs_app_get_bundle_kind (app) != AS_BUNDLE_KIND_FLATPAK)
		return NULL;
	/* No permissions loaded is not "no permission": say nothing then. */
	permissions = gs_app_dup_permissions (app);
	if (permissions == NULL)
		return NULL;
	rules = vilna_privacy_rules_for (gs_app_permissions_get_flags (permissions));

	box = gtk_box_new (GTK_ORIENTATION_VERTICAL, 6);
	gtk_widget_set_margin_top (box, 6);
	gtk_box_append (GTK_BOX (box), vilna_about_label (vilna_privacy_heading (lang),
							 "heading"));
	tier = vilna_privacy_tier (gs_app_permissions_get_flags (permissions),
				   vilna_privacy_writes_settings (permissions));
	level = vilna_about_label (vilna_privacy_tier_name (tier, lang), "vilna-trust");
	gtk_widget_set_halign (level, GTK_ALIGN_START);
	/* Told by its words and a border, not by colour. */
	if (tier == VILNA_PRIVACY_TIER_BROAD)
		gtk_widget_add_css_class (level, "vilna-trust-warning");
	gtk_box_append (GTK_BOX (box), level);
	gtk_box_append (GTK_BOX (box), vilna_about_label (vilna_privacy_tier_sentence (tier, lang),
							 "body"));
	marks = adw_wrap_box_new ();
	adw_wrap_box_set_child_spacing (ADW_WRAP_BOX (marks), 6);
	adw_wrap_box_set_line_spacing (ADW_WRAP_BOX (marks), 6);
	for (guint i = 0; i < rules->len; i++) {
		const VilnaPrivacyRule *rule = g_ptr_array_index (rules, i);
		const gchar *words = vilna_privacy_rule_text (rule, lang);
		g_autofree gchar *text = NULL;
		GtkWidget *mark;

		/* A warning is told by a word and a dashed border, not by colour. */
		if (rule->level == VILNA_PRIVACY_WARNING)
			text = g_strdup_printf ("%s %s", vilna_privacy_warning (lang), words);
		else
			text = g_strdup (words);
		mark = vilna_about_label (text, "vilna-trust");
		if (rule->level == VILNA_PRIVACY_WARNING)
			gtk_widget_add_css_class (mark, "vilna-trust-warning");
		adw_wrap_box_append (ADW_WRAP_BOX (marks), mark);
	}
	gtk_box_append (GTK_BOX (box), marks);
	return box;
}
