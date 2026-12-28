/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Tests for vilna-privacy.c, run by gnome-software.spec %check.
 */

#include "vilna-privacy.h"

static gboolean
has (GPtrArray *rules, const gchar *id)
{
	for (guint i = 0; i < rules->len; i++) {
		const VilnaPrivacyRule *rule = g_ptr_array_index (rules, i);

		if (g_strcmp0 (rule->id, id) == 0)
			return TRUE;
	}
	return FALSE;
}

static void
test_nothing_asked_is_isolated (void)
{
	g_autoptr(GPtrArray) rules = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_NONE);

	g_assert_cmpuint (rules->len, ==, 1);
	g_assert_true (has (rules, "isolated"));
}

static void
test_network_is_told_and_its_absence_too (void)
{
	g_autoptr(GPtrArray) online = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_NETWORK);
	g_autoptr(GPtrArray) offline = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_X11);

	g_assert_true (has (online, "network"));
	g_assert_false (has (online, "no-network"));
	g_assert_true (has (offline, "no-network"));
	g_assert_false (has (offline, "network"));
}

static void
test_no_network_claim_when_it_could_be_bypassed (void)
{
	g_autoptr(GPtrArray) bus = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_SESSION_BUS);
	g_autoptr(GPtrArray) escape = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_ESCAPE_SANDBOX);

	g_assert_false (has (bus, "no-network"));
	g_assert_false (has (escape, "no-network"));
}

static void
test_wider_access_hides_the_narrower (void)
{
	g_autoptr(GPtrArray) rules = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_HOME_FULL |
							       GS_APP_PERMISSIONS_FLAGS_HOME_READ |
							       GS_APP_PERMISSIONS_FLAGS_DOWNLOADS_READ);

	g_assert_true (has (rules, "home-full"));
	g_assert_false (has (rules, "home-read"));
	g_assert_false (has (rules, "downloads-read"));
}

static void
test_most_serious_first (void)
{
	g_autoptr(GPtrArray) rules = vilna_privacy_rules_for (GS_APP_PERMISSIONS_FLAGS_NETWORK |
							       GS_APP_PERMISSIONS_FLAGS_DEVICES |
							       GS_APP_PERMISSIONS_FLAGS_HOME_FULL);

	for (guint i = 1; i < rules->len; i++) {
		const VilnaPrivacyRule *before = g_ptr_array_index (rules, i - 1);
		const VilnaPrivacyRule *after = g_ptr_array_index (rules, i);

		g_assert_cmpint (before->level, >=, after->level);
	}
}

static void
test_every_mark_has_every_language (void)
{
	guint all = 0;

	for (guint bit = 1; bit < GS_APP_PERMISSIONS_FLAGS_LAST; bit <<= 1)
		all |= bit;
	for (guint pass = 0; pass < 2; pass++) {
		g_autoptr(GPtrArray) rules = vilna_privacy_rules_for (pass == 0 ? all & ~GS_APP_PERMISSIONS_FLAGS_FILESYSTEM_FULL : GS_APP_PERMISSIONS_FLAGS_NONE);

		for (guint i = 0; i < rules->len; i++) {
			const VilnaPrivacyRule *rule = g_ptr_array_index (rules, i);

			for (guint lang = 0; lang < VILNA_PRIVACY_N_LANGS; lang++) {
				const gchar *words = vilna_privacy_rule_text (rule, lang);

				g_assert_nonnull (words);
				if (lang != VILNA_PRIVACY_EN)
					g_assert_cmpstr (words, !=, rule->text[VILNA_PRIVACY_EN]);
			}
		}
	}
	for (guint lang = 0; lang < VILNA_PRIVACY_N_LANGS; lang++) {
		g_assert_nonnull (vilna_privacy_heading (lang));
		g_assert_nonnull (vilna_privacy_warning (lang));
	}
}

static void
test_language_of_the_person (void)
{
	const gchar *valencian[] = { "ca_ES.UTF-8@valencia", "ca_ES", "ca", "C", NULL };
	const gchar *catalan[] = { "ca_ES.UTF-8", "ca_ES", "ca", "C", NULL };
	const gchar *portuguese[] = { "pt_PT.UTF-8", "pt", "C", NULL };
	const gchar *second_choice[] = { "nl_NL", "nl", "de", "C", NULL };
	const gchar *unknown[] = { "ja_JP.UTF-8", "ja", "C", NULL };

	g_assert_cmpint (vilna_privacy_language (valencian), ==, VILNA_PRIVACY_VA);
	g_assert_cmpint (vilna_privacy_language (catalan), ==, VILNA_PRIVACY_CA);
	g_assert_cmpint (vilna_privacy_language (portuguese), ==, VILNA_PRIVACY_PT);
	g_assert_cmpint (vilna_privacy_language (second_choice), ==, VILNA_PRIVACY_DE);
	g_assert_cmpint (vilna_privacy_language (unknown), ==, VILNA_PRIVACY_EN);
}

static void
test_the_level (void)
{
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_NONE, FALSE), ==, VILNA_PRIVACY_TIER_ISOLATED);
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_NETWORK, FALSE), ==, VILNA_PRIVACY_TIER_ISOLATED);
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_DOWNLOADS_READ, FALSE), ==, VILNA_PRIVACY_TIER_EXTENDED);
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_BUS_POLICY_OTHER, FALSE), ==, VILNA_PRIVACY_TIER_EXTENDED);
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_HOME_FULL, FALSE), ==, VILNA_PRIVACY_TIER_BROAD);
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_ESCAPE_SANDBOX, FALSE), ==, VILNA_PRIVACY_TIER_BROAD);
	g_assert_cmpint (vilna_privacy_tier (GS_APP_PERMISSIONS_FLAGS_NONE, TRUE), ==, VILNA_PRIVACY_TIER_BROAD);
	for (guint tier = 0; tier < VILNA_PRIVACY_N_TIERS; tier++) {
		for (guint lang = 0; lang < VILNA_PRIVACY_N_LANGS; lang++) {
			g_assert_nonnull (vilna_privacy_tier_name (tier, lang));
			g_assert_nonnull (vilna_privacy_tier_sentence (tier, lang));
		}
	}
}

static void
test_folders_that_lead_out (void)
{
	const VilnaPrivacyFolder folders[] = {
		{ "User configuration folder", "~/.config" },
		{ "User configuration subfolder %s", "~/.config" },
		{ "User data folder", "~/.local/share" },
		{ "User data subfolder %s", "~/.local/share" },
		{ "Home subfolder %s", "~" },
		{ "System folder %s", "" },
		{ "%s in your music", "~/Music" },
	};
	const gchar *out[] = {
		"User configuration folder", "User data folder",
		"User configuration subfolder autostart", "User configuration subfolder systemd/user",
		"User data subfolder flatpak/overrides", "Home subfolder .config",
		"Home subfolder .config/autostart/", "Home subfolder .local/share",
		"Home subfolder .local", "Home subfolder .bashrc", "System folder /var/home",
	};
	const gchar *in[] = {
		"User configuration subfolder gtk-3.0", "User data subfolder Steam",
		"Home subfolder .bashrc-backup", "Home subfolder Games", "Home subfolder .var/app/x",
		"System folder /media", "Live in your music", "Music folder",
	};

	for (guint i = 0; i < G_N_ELEMENTS (out); i++) {
		g_test_message ("%s", out[i]);
		g_assert_true (vilna_privacy_folder_is_sensitive (out[i], folders, G_N_ELEMENTS (folders)));
	}
	for (guint i = 0; i < G_N_ELEMENTS (in); i++) {
		g_test_message ("%s", in[i]);
		g_assert_false (vilna_privacy_folder_is_sensitive (in[i], folders, G_N_ELEMENTS (folders)));
	}
}

int
main (int argc, char **argv)
{
	g_test_init (&argc, &argv, NULL);
	g_test_add_func ("/vilna-privacy/isolated", test_nothing_asked_is_isolated);
	g_test_add_func ("/vilna-privacy/network", test_network_is_told_and_its_absence_too);
	g_test_add_func ("/vilna-privacy/no-network-bypass", test_no_network_claim_when_it_could_be_bypassed);
	g_test_add_func ("/vilna-privacy/wider-hides-narrower", test_wider_access_hides_the_narrower);
	g_test_add_func ("/vilna-privacy/order", test_most_serious_first);
	g_test_add_func ("/vilna-privacy/words", test_every_mark_has_every_language);
	g_test_add_func ("/vilna-privacy/language", test_language_of_the_person);
	g_test_add_func ("/vilna-privacy/level", test_the_level);
	g_test_add_func ("/vilna-privacy/folders", test_folders_that_lead_out);
	return g_test_run ();
}
