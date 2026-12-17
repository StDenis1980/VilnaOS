/* SPDX-License-Identifier: GPL-3.0-or-later
 *
 * Vilna: privacy marks in plain words from Flatpak permissions, see
 * vilna-privacy.h. A mark says what the app CAN do, not what it does: the
 * permissions are the limit of the sandbox, and the words say so.
 */

#include "vilna-privacy.h"

#define F(name) GS_APP_PERMISSIONS_FLAGS_##name

static const struct {
	VilnaPrivacyRule	rule;
	guint			flag;		/* the permission that shows the mark */
	guint			hidden_by;	/* a wider permission that makes it redundant */
} vilna_privacy_table[] = {
	{ { "escape-sandbox", VILNA_PRIVACY_WARNING,
	    "Може вийти за межі пісочниці й робити майже все, що ви",
	    "Can leave its sandbox and do almost anything you can" },
	  F (ESCAPE_SANDBOX), 0 },
	{ { "system-bus", VILNA_PRIVACY_WARNING,
	    "Має повний доступ до служб системи",
	    "Has full access to system services" },
	  F (SYSTEM_BUS), 0 },
	{ { "session-bus", VILNA_PRIVACY_WARNING,
	    "Має повний доступ до служб вашого сеансу",
	    "Has full access to the services of your session" },
	  F (SESSION_BUS), 0 },
	{ { "filesystem-full", VILNA_PRIVACY_WARNING,
	    "Читає й змінює файли в усій системі",
	    "Can read and change files across the whole system" },
	  F (FILESYSTEM_FULL), 0 },
	{ { "home-full", VILNA_PRIVACY_WARNING,
	    "Читає й змінює всі файли у вашій домашній теці",
	    "Can read and change all files in your home folder" },
	  F (HOME_FULL), F (FILESYSTEM_FULL) },
	{ { "system-devices", VILNA_PRIVACY_WARNING,
	    "Користується пристроями системи, як-от диски",
	    "Uses system devices such as disks" },
	  F (SYSTEM_DEVICES), 0 },
	{ { "filesystem-read", VILNA_PRIVACY_CAUTION,
	    "Читає файли в усій системі",
	    "Can read files across the whole system" },
	  F (FILESYSTEM_READ), F (FILESYSTEM_FULL) },
	{ { "home-read", VILNA_PRIVACY_CAUTION,
	    "Читає файли у вашій домашній теці",
	    "Can read files in your home folder" },
	  F (HOME_READ), F (HOME_FULL) | F (FILESYSTEM_FULL) | F (FILESYSTEM_READ) },
	{ { "downloads-full", VILNA_PRIVACY_CAUTION,
	    "Читає й змінює файли в Завантаженнях",
	    "Can read and change files in Downloads" },
	  F (DOWNLOADS_FULL), F (HOME_FULL) | F (FILESYSTEM_FULL) },
	{ { "filesystem-other", VILNA_PRIVACY_CAUTION,
	    "Має доступ до окремих тек, які вказав автор",
	    "Can reach other folders chosen by its author" },
	  F (FILESYSTEM_OTHER), 0 },
	{ { "screen", VILNA_PRIVACY_CAUTION,
	    "Бачить вміст екрана",
	    "Can see what is on your screen" },
	  F (SCREEN), 0 },
	{ { "input-devices", VILNA_PRIVACY_CAUTION,
	    "Читає введення з клавіатури й миші",
	    "Can read keyboard and mouse input" },
	  F (INPUT_DEVICES), 0 },
	{ { "audio-devices", VILNA_PRIVACY_CAUTION,
	    "Напряму користується мікрофоном і динаміками",
	    "Uses the microphone and speakers directly" },
	  F (AUDIO_DEVICES), 0 },
	{ { "devices", VILNA_PRIVACY_CAUTION,
	    "Користується пристроями, як-от камера й USB",
	    "Uses devices such as a camera or USB" },
	  F (DEVICES), 0 },
	{ { "x11", VILNA_PRIVACY_CAUTION,
	    "Показує вікна старим способом (X11): може бачити й клавіші інших програм",
	    "Draws its windows the old way (X11): it can watch the keys typed in other apps" },
	  F (X11), 0 },
	{ { "downloads-read", VILNA_PRIVACY_INFO,
	    "Читає файли в Завантаженнях",
	    "Can read files in Downloads" },
	  F (DOWNLOADS_READ),
	  F (DOWNLOADS_FULL) | F (HOME_FULL) | F (HOME_READ) | F (FILESYSTEM_FULL) | F (FILESYSTEM_READ) },
	{ { "settings", VILNA_PRIVACY_INFO,
	    "Читає налаштування системи",
	    "Can read system settings" },
	  F (SETTINGS), 0 },
	{ { "network", VILNA_PRIVACY_INFO,
	    "Має доступ до інтернету",
	    "Can use the internet" },
	  F (NETWORK), 0 },
};

/* An app that can reach other services of the system or leave its sandbox
 * might get online through them, so its missing network permission proves
 * nothing and no "no internet" mark is shown. */
#define VILNA_PRIVACY_LEAKY (F (ESCAPE_SANDBOX) | F (SYSTEM_BUS) | F (SESSION_BUS))

static const VilnaPrivacyRule vilna_privacy_no_network = {
	"no-network", VILNA_PRIVACY_GOOD,
	"Не має доступу до інтернету",
	"Cannot use the internet",
};

static const VilnaPrivacyRule vilna_privacy_isolated = {
	"isolated", VILNA_PRIVACY_GOOD,
	"Працює в ізоляції: без інтернету, ваших файлів і пристроїв",
	"Runs in isolation: no internet, none of your files, no devices",
};

GPtrArray *
vilna_privacy_rules_for (GsAppPermissionsFlags flags)
{
	GPtrArray *rules = g_ptr_array_new ();

	if (flags == GS_APP_PERMISSIONS_FLAGS_NONE) {
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_isolated);
		return rules;
	}
	/* The table is in the order of the levels, most serious first. */
	for (guint i = 0; i < G_N_ELEMENTS (vilna_privacy_table); i++) {
		if ((flags & vilna_privacy_table[i].flag) == 0 ||
		    (flags & vilna_privacy_table[i].hidden_by) != 0)
			continue;
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_table[i].rule);
	}
	if ((flags & (F (NETWORK) | VILNA_PRIVACY_LEAKY)) == 0)
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_no_network);
	if (rules->len == 0)
		g_ptr_array_add (rules, (gpointer) &vilna_privacy_no_network);
	return rules;
}

const gchar *
vilna_privacy_rule_text (const VilnaPrivacyRule *rule, const gchar *lang)
{
	return g_strcmp0 (lang, "uk") == 0 ? rule->uk : rule->en;
}
