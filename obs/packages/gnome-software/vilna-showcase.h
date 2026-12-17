/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: the banners of the store come from its showcase
 * (/usr/share/vilna-store/showcase.json of vilna-store-content, ADR 0037
 * point 4), not from chance. Added to GNOME Software by Vilna
 * (obs/packages/gnome-software in the VilnaOS repository).
 */

#pragma once

#include <gtk/gtk.h>

#include "gnome-software.h"

G_BEGIN_DECLS

/* May @app stand in the banner (for example: it has a big enough icon)? */
typedef gboolean (*VilnaShowcaseFilter) (GsApp *app, gpointer user_data);

/* The ids of the apps of today's slots of the page ("home" or the id of a
 * section) in the order of the slots, at most 5. NULL-terminated, never
 * NULL; empty when there is no showcase or no slot for today. Sponsored
 * slots count only when the showcase says sponsored_enabled. */
gchar     **vilna_showcase_ids  (const gchar *page_id);

/* The apps of @apps that fill today's slots of the page, in the order of the
 * slots, each with the headline of its slot (in the person's language, else
 * English) as its summary. Never NULL; empty when no slot has an app in
 * @apps, and then the caller keeps what upstream does. @filter may be NULL. */
GsAppList  *vilna_showcase_pick (GsAppList           *apps,
                                 const gchar         *page_id,
                                 VilnaShowcaseFilter  filter,
                                 gpointer             user_data);

/* The store's own words about @app (ADR 0037 point 6): the hook, three
 * reasons and the trust marks, for the app page. NULL when the showcase has
 * none, or when @app is not the build they are about (a Flatpak from Flathub
 * or from the Vilna repository). */
GtkWidget  *vilna_showcase_about (GsApp *app);

/* Privacy marks in plain words from the permissions of a Flatpak @app (ADR
 * 0037 point 12; the rules are in vilna-privacy.c). NULL when @app is not a
 * Flatpak or its permissions are not loaded: no mark rather than a wrong one. */
GtkWidget  *vilna_showcase_privacy (GsApp *app);

G_END_DECLS
