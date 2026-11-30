// SPDX-License-Identifier: GPL-3.0-or-later
//
// The title of the preferences window, in the languages of Vilna
// (ADR 0009). Without it the window kept libadwaita's own title, which
// showed «Preferences» in English above Ukrainian pages (Denys, 2026-11-30).
// In Ukrainian the system is «Вільна», always in the nominative with a
// generic word taking the case: «системи Вільна» (Denys, 2026-11-30).

const TITLE = {
    en: 'Vilna settings',
    uk: 'Налаштування системи Вільна',
    es: 'Ajustes de Vilna',
    pl: 'Ustawienia Vilna',
    de: 'Vilna-Einstellungen',
    fr: 'Paramètres de Vilna',
    it: 'Impostazioni di Vilna',
    ro: 'Setări Vilna',
    cs: 'Nastavení Vilna',
    lt: 'Vilna nustatymai',
    ca: 'Configuració de Vilna',
    'ca@valencia': 'Configuració de Vilna',
    gl: 'Configuración de Vilna',
    eu: 'Vilnaren ezarpenak',
    pt: 'Definições do Vilna',
};

export const PREFS_TITLE_LANGUAGES = Object.keys(TITLE);

// "uk_UA.UTF-8" → "uk"; "ca_ES.UTF-8@valencia" → "ca@valencia".
function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

// languageNames: GLib.get_language_names(), most wanted first.
export function prefsTitle(languageNames) {
    for (const name of languageNames ?? []) {
        const title = TITLE[languageCode(name)];
        if (title)
            return title;
    }
    return TITLE.en;
}
