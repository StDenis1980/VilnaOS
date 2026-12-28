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

/* The 15 languages of ADR 0009. */
typedef enum {
	VILNA_PRIVACY_UK,
	VILNA_PRIVACY_EN,
	VILNA_PRIVACY_ES,
	VILNA_PRIVACY_PL,
	VILNA_PRIVACY_DE,
	VILNA_PRIVACY_FR,
	VILNA_PRIVACY_IT,
	VILNA_PRIVACY_RO,
	VILNA_PRIVACY_CS,
	VILNA_PRIVACY_LT,
	VILNA_PRIVACY_CA,
	VILNA_PRIVACY_VA,
	VILNA_PRIVACY_GL,
	VILNA_PRIVACY_EU,
	VILNA_PRIVACY_PT,
	VILNA_PRIVACY_N_LANGS
} VilnaPrivacyLang;

typedef struct {
	const gchar		*id;
	VilnaPrivacyLevel	 level;
	const gchar		*text[VILNA_PRIVACY_N_LANGS];
} VilnaPrivacyRule;

/* The marks for an app with @flags, most serious first, then in the order of
 * the table. Never NULL and never empty: an app with no permission gets the
 * one mark "isolated". Free with g_ptr_array_unref (the rules are static). */
GPtrArray		*vilna_privacy_rules_for	(GsAppPermissionsFlags flags);

/* The language of the marks: the first of @names (g_get_language_names) that
 * is one of ours, else English. */
VilnaPrivacyLang	 vilna_privacy_language		(const gchar * const *names);

/* The words of @rule, the heading over the marks and the word that starts a
 * warning, in @lang. */
const gchar		*vilna_privacy_rule_text	(const VilnaPrivacyRule *rule,
							 VilnaPrivacyLang lang);
const gchar		*vilna_privacy_heading		(VilnaPrivacyLang lang);
const gchar		*vilna_privacy_warning		(VilnaPrivacyLang lang);

/* The level shown over the marks. */
typedef enum {
	VILNA_PRIVACY_TIER_ISOLATED,
	VILNA_PRIVACY_TIER_EXTENDED,
	VILNA_PRIVACY_TIER_BROAD,
	VILNA_PRIVACY_N_TIERS
} VilnaPrivacyTier;

/* A title GNOME Software gives a folder of an app (gs-flatpak-utils.c),
 * translated, and where that folder is: "~", "~/.config", "~/.local/share"
 * or "" for a system folder. A "%s" in @title stands for the subfolder. */
typedef struct {
	const gchar	*title;
	const gchar	*base;
} VilnaPrivacyFolder;

/* Whether writing to the folder titled @title lets an app change what runs
 * outside its sandbox: it is, holds or lies in a place of settings, start-up
 * or programs. The flags do not tell this. */
gboolean		 vilna_privacy_folder_is_sensitive	(const gchar *title,
								 const VilnaPrivacyFolder *folders,
								 guint n_folders);

/* @writes_settings: the app may write to such a folder. */
VilnaPrivacyTier	 vilna_privacy_tier		(GsAppPermissionsFlags flags,
							 gboolean writes_settings);
const gchar		*vilna_privacy_tier_name	(VilnaPrivacyTier tier,
							 VilnaPrivacyLang lang);
const gchar		*vilna_privacy_tier_sentence	(VilnaPrivacyTier tier,
							 VilnaPrivacyLang lang);

G_END_DECLS
