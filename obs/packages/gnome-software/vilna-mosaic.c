/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: the mosaic of cards on the Explore page. See vilna-mosaic.h.
 */

#include "config.h"

#include <adwaita.h>
#include <json-glib/json-glib.h>

#include "vilna-mosaic.h"

/* The sizes keep the column as high as the banner (318), let the two stand
 * side by side in a window of the default width, and let each fit alone
 * beside the side panel in the narrowest window that still shows it. */
#define VILNA_MOSAIC_GAP 14
#define VILNA_MOSAIC_BANNER_WIDTH 300
#define VILNA_MOSAIC_COLUMN_WIDTH 300
#define VILNA_MOSAIC_CARD_HEIGHT 152
#define VILNA_MOSAIC_MAX_SECTIONS 2
#define VILNA_MOSAIC_KEY "vilna-mosaic"

typedef struct {
	GtkWidget *column;
	GtkWidget *app_card;
	GtkWidget *app_icon;
	GtkWidget *app_name;
	GtkWidget *app_summary;
	GtkWidget *sections;
	GsApp *app;
	gulong summary_id;
	VilnaMosaicAppFunc app_clicked;
	VilnaMosaicCategoryFunc category_clicked;
	gpointer user_data;
} VilnaMosaic;

/* «Apps: 48» reads right for every number in every language, so no plural
 * rules are needed. French puts a space before the colon. */
static const struct { const gchar *lang, *word; } vilna_mosaic_counts[] = {
	{ "uk", "Програм" },
	{ "en", "Apps" },
	{ "es", "Aplicaciones" },
	{ "pl", "Aplikacje" },
	{ "de", "Apps" },
	{ "fr", "Applications " },
	{ "it", "Applicazioni" },
	{ "ro", "Aplicații" },
	{ "cs", "Aplikace" },
	{ "lt", "Programos" },
	{ "ca", "Aplicacions" },
	{ "ca@valencia", "Aplicacions" },
	{ "gl", "Aplicacións" },
	{ "eu", "Aplikazioak" },
	{ "pt", "Aplicações" },
};

static const gchar *
vilna_mosaic_count_word (void)
{
	const gchar * const *langs = g_get_language_names ();

	for (guint l = 0; langs[l] != NULL; l++) {
		for (guint i = 0; i < G_N_ELEMENTS (vilna_mosaic_counts); i++) {
			if (g_str_equal (vilna_mosaic_counts[i].lang, langs[l]))
				return vilna_mosaic_counts[i].word;
		}
	}
	return "Apps";
}

static void
vilna_mosaic_free (VilnaMosaic *self)
{
	if (self->app != NULL && self->summary_id != 0)
		g_signal_handler_disconnect (self->app, self->summary_id);
	g_clear_object (&self->app);
	g_free (self);
}

static GtkWidget *
vilna_mosaic_label (const gchar *style_class, gint lines)
{
	GtkWidget *label = gtk_label_new (NULL);

	gtk_label_set_xalign (GTK_LABEL (label), 0.0);
	gtk_label_set_wrap (GTK_LABEL (label), TRUE);
	gtk_label_set_wrap_mode (GTK_LABEL (label), PANGO_WRAP_WORD_CHAR);
	gtk_label_set_lines (GTK_LABEL (label), lines);
	gtk_label_set_ellipsize (GTK_LABEL (label), PANGO_ELLIPSIZE_END);
	/* The card sets the width, not the text. */
	gtk_label_set_max_width_chars (GTK_LABEL (label), 1);
	gtk_label_set_width_chars (GTK_LABEL (label), 1);
	gtk_widget_set_hexpand (label, TRUE);
	gtk_widget_add_css_class (label, style_class);
	return label;
}

static void
vilna_mosaic_app_card_clicked (GtkButton *button, VilnaMosaic *self)
{
	if (self->app != NULL)
		self->app_clicked (self->app, self->user_data);
}

static void
vilna_mosaic_update_app (VilnaMosaic *self)
{
	const gchar *name = gs_app_get_name (self->app);
	const gchar *summary = gs_app_get_summary (self->app);
	g_autofree gchar *label = NULL;

	gtk_label_set_label (GTK_LABEL (self->app_name), name);
	gtk_label_set_label (GTK_LABEL (self->app_summary), summary);
	label = g_strdup_printf ("%s. %s", name != NULL ? name : "", summary != NULL ? summary : "");
	gtk_accessible_update_property (GTK_ACCESSIBLE (self->app_card),
					GTK_ACCESSIBLE_PROPERTY_LABEL, label, -1);
}

static void
vilna_mosaic_app_notify (GsApp *app, GParamSpec *pspec, gpointer user_data)
{
	vilna_mosaic_update_app (user_data);
}

/* The side panel is an ancestor of the page only once the window is built,
 * so the binding waits until the mosaic is on show. */
static void
vilna_mosaic_follow_sidebar (GtkWidget *wrap, GtkWidget *tiles_box)
{
	GtkWidget *split = gtk_widget_get_ancestor (wrap, ADW_TYPE_OVERLAY_SPLIT_VIEW);

	if (split == NULL || g_object_get_data (G_OBJECT (tiles_box), "vilna-bound") != NULL)
		return;
	g_object_set_data (G_OBJECT (tiles_box), "vilna-bound", GINT_TO_POINTER (1));
	g_object_bind_property (split, "collapsed", tiles_box, "visible", G_BINDING_SYNC_CREATE);
}

void
vilna_mosaic_attach (GtkWidget               *carousel,
                     GtkWidget               *tiles,
                     VilnaMosaicAppFunc       app_clicked,
                     VilnaMosaicCategoryFunc  category_clicked,
                     gpointer                 user_data)
{
	GtkWidget *parent = gtk_widget_get_parent (carousel);
	GtkWidget *before = gtk_widget_get_prev_sibling (carousel);
	GtkWidget *wrap, *box, *texts, *tiles_box, *tiles_before;
	VilnaMosaic *self;

	g_return_if_fail (GTK_IS_BOX (parent));

	self = g_new0 (VilnaMosaic, 1);
	self->app_clicked = app_clicked;
	self->category_clicked = category_clicked;
	self->user_data = user_data;

	wrap = adw_wrap_box_new ();
	adw_wrap_box_set_child_spacing (ADW_WRAP_BOX (wrap), VILNA_MOSAIC_GAP);
	adw_wrap_box_set_line_spacing (ADW_WRAP_BOX (wrap), VILNA_MOSAIC_GAP);
	adw_wrap_box_set_justify (ADW_WRAP_BOX (wrap), ADW_JUSTIFY_FILL);
	adw_wrap_box_set_justify_last_line (ADW_WRAP_BOX (wrap), TRUE);
	/* Wrap only when the minimum widths below no longer fit. */
	adw_wrap_box_set_wrap_policy (ADW_WRAP_BOX (wrap), ADW_WRAP_MINIMUM);

	/* The arrows of this carousel get a backing of their own (style.css). */
	gtk_widget_add_css_class (carousel, "vilna-mosaic-banner");
	g_object_ref (carousel);
	gtk_box_remove (GTK_BOX (parent), carousel);
	gtk_widget_set_size_request (carousel, VILNA_MOSAIC_BANNER_WIDTH,
				     2 * VILNA_MOSAIC_CARD_HEIGHT + VILNA_MOSAIC_GAP);
	adw_wrap_box_append (ADW_WRAP_BOX (wrap), carousel);
	g_object_unref (carousel);

	self->column = gtk_box_new (GTK_ORIENTATION_VERTICAL, VILNA_MOSAIC_GAP);
	gtk_widget_set_size_request (self->column, VILNA_MOSAIC_COLUMN_WIDTH, -1);
	gtk_widget_set_visible (self->column, FALSE);
	adw_wrap_box_append (ADW_WRAP_BOX (wrap), self->column);

	/* The card of one app: icon, name, one sentence; the whole card is a
	 * button. */
	self->app_card = gtk_button_new ();
	gtk_widget_add_css_class (self->app_card, "card");
	gtk_widget_add_css_class (self->app_card, "vilna-mosaic-app");
	gtk_widget_set_size_request (self->app_card, -1, VILNA_MOSAIC_CARD_HEIGHT);
	gtk_widget_set_vexpand (self->app_card, TRUE);
	gtk_widget_set_visible (self->app_card, FALSE);
	box = gtk_box_new (GTK_ORIENTATION_HORIZONTAL, 18);
	self->app_icon = gtk_image_new ();
	gtk_image_set_pixel_size (GTK_IMAGE (self->app_icon), 96);
	gtk_widget_add_css_class (self->app_icon, "icon-dropshadow");
	gtk_box_append (GTK_BOX (box), self->app_icon);
	texts = gtk_box_new (GTK_ORIENTATION_VERTICAL, 4);
	gtk_widget_set_valign (texts, GTK_ALIGN_CENTER);
	self->app_name = vilna_mosaic_label ("title-2", 2);
	self->app_summary = vilna_mosaic_label ("dim-label", 3);
	gtk_box_append (GTK_BOX (texts), self->app_name);
	gtk_box_append (GTK_BOX (texts), self->app_summary);
	gtk_box_append (GTK_BOX (box), texts);
	gtk_button_set_child (GTK_BUTTON (self->app_card), box);
	g_signal_connect (self->app_card, "clicked",
			  G_CALLBACK (vilna_mosaic_app_card_clicked), self);
	gtk_box_append (GTK_BOX (self->column), self->app_card);

	self->sections = gtk_box_new (GTK_ORIENTATION_HORIZONTAL, VILNA_MOSAIC_GAP);
	gtk_box_set_homogeneous (GTK_BOX (self->sections), TRUE);
	gtk_widget_set_vexpand (self->sections, TRUE);
	gtk_widget_set_visible (self->sections, FALSE);
	gtk_box_append (GTK_BOX (self->column), self->sections);

	gtk_box_insert_child_after (GTK_BOX (parent), wrap, before);

	/* A box around the grid of sections: upstream keeps deciding whether
	 * the grid itself has enough apps to show. */
	g_return_if_fail (gtk_widget_get_parent (tiles) == parent);
	tiles_before = gtk_widget_get_prev_sibling (tiles);
	tiles_box = gtk_box_new (GTK_ORIENTATION_VERTICAL, 0);
	g_object_ref (tiles);
	gtk_box_remove (GTK_BOX (parent), tiles);
	gtk_box_append (GTK_BOX (tiles_box), tiles);
	g_object_unref (tiles);
	gtk_box_insert_child_after (GTK_BOX (parent), tiles_box, tiles_before);
	g_signal_connect (wrap, "map", G_CALLBACK (vilna_mosaic_follow_sidebar), tiles_box);
	g_object_set_data_full (G_OBJECT (carousel), VILNA_MOSAIC_KEY, self,
				(GDestroyNotify) vilna_mosaic_free);
}

/* The column is on show only while it holds a card. */
static void
vilna_mosaic_sync (VilnaMosaic *self)
{
	gtk_widget_set_visible (self->column,
				gtk_widget_get_visible (self->app_card) ||
				gtk_widget_get_visible (self->sections));
}

void
vilna_mosaic_set_app (GtkWidget *carousel, GsApp *app)
{
	VilnaMosaic *self = g_object_get_data (G_OBJECT (carousel), VILNA_MOSAIC_KEY);

	if (self == NULL)
		return;
	if (self->app != NULL && self->summary_id != 0)
		g_signal_handler_disconnect (self->app, self->summary_id);
	self->summary_id = 0;
	g_set_object (&self->app, app);

	if (app != NULL) {
		g_autoptr(GIcon) icon = gs_app_get_icon_for_size (app, 96,
								  gtk_widget_get_scale_factor (carousel),
								  "system-component-application");

		gtk_image_set_from_gicon (GTK_IMAGE (self->app_icon), icon);
		/* A later refine may change the words. */
		self->summary_id = g_signal_connect (app, "notify::summary",
						     G_CALLBACK (vilna_mosaic_app_notify), self);
		vilna_mosaic_update_app (self);
	}
	gtk_widget_set_visible (self->app_card, app != NULL);
	vilna_mosaic_sync (self);
}

/* The ids of the sections that get a card: "home_sections" of the showcase. */
static gchar **
vilna_mosaic_section_ids (void)
{
	g_autoptr(JsonParser) parser = json_parser_new ();
	g_autoptr(GStrvBuilder) ids = g_strv_builder_new ();
	const gchar *path = g_getenv ("VILNA_STORE_SHOWCASE");
	JsonObject *root;
	JsonArray *list;

	if (path == NULL)
		path = "/usr/share/vilna-store/showcase.json";
	if (!json_parser_load_from_file (parser, path, NULL) ||
	    !JSON_NODE_HOLDS_OBJECT (json_parser_get_root (parser)))
		return g_strv_builder_end (ids);
	root = json_node_get_object (json_parser_get_root (parser));
	if (!json_object_has_member (root, "home_sections") ||
	    !JSON_NODE_HOLDS_ARRAY (json_object_get_member (root, "home_sections")))
		return g_strv_builder_end (ids);
	list = json_object_get_array_member (root, "home_sections");
	for (guint i = 0; i < json_array_get_length (list) && i < VILNA_MOSAIC_MAX_SECTIONS; i++) {
		const gchar *id = json_array_get_string_element (list, i);

		if (id != NULL)
			g_strv_builder_add (ids, id);
	}
	return g_strv_builder_end (ids);
}

static void
vilna_mosaic_section_clicked (GtkButton *button, VilnaMosaic *self)
{
	self->category_clicked (g_object_get_data (G_OBJECT (button), "vilna-category"),
				self->user_data);
}

void
vilna_mosaic_set_categories (GtkWidget *carousel, GPtrArray *categories)
{
	VilnaMosaic *self = g_object_get_data (G_OBJECT (carousel), VILNA_MOSAIC_KEY);
	g_auto(GStrv) ids = NULL;
	GtkWidget *child;
	gboolean any = FALSE;

	if (self == NULL)
		return;
	while ((child = gtk_widget_get_first_child (self->sections)) != NULL)
		gtk_box_remove (GTK_BOX (self->sections), child);

	ids = vilna_mosaic_section_ids ();
	for (guint i = 0; ids[i] != NULL; i++) {
		for (guint j = 0; categories != NULL && j < categories->len; j++) {
			GsCategory *category = g_ptr_array_index (categories, j);
			g_autofree gchar *count = NULL;
			g_autofree gchar *label = NULL;
			g_autofree gchar *tint = NULL;
			GtkWidget *card, *texts, *name, *number;

			if (g_strcmp0 (gs_category_get_id (category), ids[i]) != 0 ||
			    gs_category_get_size (category) == 0)
				continue;

			card = gtk_button_new ();
			gtk_widget_add_css_class (card, "card");
			gtk_widget_add_css_class (card, "vilna-mosaic-section");
			tint = g_strdup_printf ("vilna-mosaic-%s", ids[i]);
			gtk_widget_add_css_class (card, tint);
			gtk_widget_set_size_request (card, -1, VILNA_MOSAIC_CARD_HEIGHT);

			texts = gtk_box_new (GTK_ORIENTATION_VERTICAL, 2);
			gtk_widget_set_valign (texts, GTK_ALIGN_START);
			name = vilna_mosaic_label ("title-4", 2);
			gtk_label_set_label (GTK_LABEL (name), gs_category_get_name (category));
			count = g_strdup_printf ("%s: %u", vilna_mosaic_count_word (),
						 gs_category_get_size (category));
			number = vilna_mosaic_label ("caption", 1);
			gtk_label_set_label (GTK_LABEL (number), count);
			gtk_box_append (GTK_BOX (texts), name);
			gtk_box_append (GTK_BOX (texts), number);
			gtk_button_set_child (GTK_BUTTON (card), texts);

			label = g_strdup_printf ("%s. %s", gs_category_get_name (category), count);
			gtk_accessible_update_property (GTK_ACCESSIBLE (card),
							GTK_ACCESSIBLE_PROPERTY_LABEL, label, -1);
			g_object_set_data_full (G_OBJECT (card), "vilna-category",
						g_object_ref (category), g_object_unref);
			g_signal_connect (card, "clicked",
					  G_CALLBACK (vilna_mosaic_section_clicked), self);
			gtk_box_append (GTK_BOX (self->sections), card);
			any = TRUE;
			break;
		}
	}
	gtk_widget_set_visible (self->sections, any);
	vilna_mosaic_sync (self);
}
