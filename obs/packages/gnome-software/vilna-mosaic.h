/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: the mosaic of cards on the Explore page (ADR 0037 point 3,
 * variant C): the banner as the big card, beside it one app chosen in the
 * showcase and two sections. Added to GNOME Software by Vilna
 * (obs/packages/gnome-software in the VilnaOS repository).
 */

#pragma once

#include <gtk/gtk.h>

#include "gnome-software.h"

G_BEGIN_DECLS

typedef void (*VilnaMosaicAppFunc)      (GsApp *app, gpointer user_data);
typedef void (*VilnaMosaicCategoryFunc) (GsCategory *category, gpointer user_data);

/* Put @carousel, where it stands, into a mosaic with a column of cards
 * beside it; a narrow window puts the column under the banner. @tiles, the
 * grid of all sections, shows only while the side panel is hidden: beside
 * the panel it would say the same twice. @app_clicked and @category_clicked
 * open the page of the card that was pressed. */
void vilna_mosaic_attach         (GtkWidget               *carousel,
                                  GtkWidget               *tiles,
                                  VilnaMosaicAppFunc       app_clicked,
                                  VilnaMosaicCategoryFunc  category_clicked,
                                  gpointer                 user_data);

/* The app of the small card (the "home-card" slot of today), or NULL to
 * hide the card. */
void vilna_mosaic_set_app        (GtkWidget *carousel,
                                  GsApp     *app);

/* The cards of the sections named by "home_sections" of the showcase, from
 * @categories (element-type GsCategory). A section that is not there or has
 * no apps gets no card. */
void vilna_mosaic_set_categories (GtkWidget *carousel,
                                  GPtrArray *categories);

G_END_DECLS
