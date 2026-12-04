// SPDX-License-Identifier: GPL-3.0-or-later
//
// (м) The name of the dock button that opens the grid of programs (pure
// logic, no GNOME imports).
//
// GNOME calls it «Show Apps», in Ukrainian «Показати програми». In Vilna the
// program catalogue is the «Крамниця» (ADR 0037), so the button is simply
// «Програми» (Denys, 2026-12-02): a noun, like the other dock labels, which
// are the names of programs. The words are Vilna's own, in the languages of
// Vilna (ADR 0009); in any other language GNOME's name stays.

// GNOME's name, as written in its source (msgid of gnome-shell).
export const GNOME_SHOW_APPS = 'Show Apps';

const TEXT = {
    en: 'Apps',
    uk: 'Програми',
    es: 'Aplicaciones',
    pl: 'Aplikacje',
    de: 'Anwendungen',
    fr: 'Applications',
    it: 'Applicazioni',
    ro: 'Aplicații',
    cs: 'Aplikace',
    lt: 'Programos',
    ca: 'Aplicacions',
    'ca@valencia': 'Aplicacions',
    gl: 'Aplicacións',
    eu: 'Aplikazioak',
    pt: 'Aplicações',
};

export const APPS_LANGUAGES = Object.keys(TEXT);

function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

// The language of Vilna the Shell speaks, or null for any other.
function buttonLanguage(languageNames) {
    for (const name of languageNames ?? []) {
        const code = languageCode(name);
        if (code === 'c' || code === 'posix')
            return 'en';
        if (TEXT[code])
            return code;
        // The first language the person wants is not one of Vilna's: keep
        // GNOME's name in it rather than switch to another language.
        return null;
    }
    return 'en';
}

// The label to show instead of text, or text itself. gnomeShowApps: GNOME's
// «Show Apps» in the Shell's language; any other label («Unpin» while an
// icon is dragged over the button) is left alone.
export function appsButtonLabel(text, gnomeShowApps, languageNames) {
    if (typeof text !== 'string' || (text !== gnomeShowApps && text !== GNOME_SHOW_APPS))
        return text;
    const code = buttonLanguage(languageNames);
    return code ? TEXT[code] : text;
}
