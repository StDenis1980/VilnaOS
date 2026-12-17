/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: privacy marks in plain words for the app page of the store, from the
 * permissions a Flatpak app asks for (ADR 0037 point 12). The rules have no
 * GTK in them so that vilna-privacy-test.c can run them in %check. Added to
 * GNOME Software by Vilna (obs/packages/gnome-software in the VilnaOS
 * repository).
 */

#pragma once

#include <glib.h>

#include "gs-app-permissions.h"

G_BEGIN_DECLS

typedef enum {
	VILNA_PRIVACY_GOOD,	/* what the app cannot do */
	VILNA_PRIVACY_INFO,	/* what the app can do, small reach */
	VILNA_PRIVACY_CAUTION,	/* it can see or change what is yours */
	VILNA_PRIVACY_WARNING,	/* it can reach beyond its sandbox */
} VilnaPrivacyLevel;

typedef struct {
	const gchar		*id;
	VilnaPrivacyLevel	 level;
	const gchar		*uk;
	const gchar		*en;
} VilnaPrivacyRule;

/* The marks for an app with @flags, most serious first, then in the order of
 * the table. Never NULL and never empty: an app with no permission gets the
 * one mark "isolated". Free with g_ptr_array_unref (the rules are static). */
GPtrArray		*vilna_privacy_rules_for	(GsAppPermissionsFlags flags);

/* The words of @rule in @lang ("uk"; anything else gets English). */
const gchar		*vilna_privacy_rule_text	(const VilnaPrivacyRule *rule,
							 const gchar *lang);

G_END_DECLS
