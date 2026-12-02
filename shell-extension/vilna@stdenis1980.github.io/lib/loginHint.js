// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) The fingerprint hint under the password field of the login and lock
// screens (pure logic, no GNOME imports).
//
// GNOME writes it as an aside, «(or place finger on reader)». On the Vilna
// screens the finger is a main way in, so the hint names both ways as one
// sentence: «Введіть пароль або покладіть палець на сенсор» (Denys,
// 2026-12-02). The words are Vilna's own, in the languages of Vilna (ADR
// 0009); in any other language GNOME's hint stays, without the brackets.

// GNOME's two hints, as written in its source (msgids of gnome-shell).
export const GNOME_PLACE = '(or place finger on reader)';
export const GNOME_SWIPE = '(or swipe finger across reader)';

// [place, swipe] for each language.
const TEXT = {
    en: ['Enter your password or place your finger on the sensor',
        'Enter your password or swipe your finger across the sensor'],
    uk: ['Введіть пароль або покладіть палець на сенсор',
        'Введіть пароль або проведіть пальцем по сенсору'],
    es: ['Escriba la contraseña o ponga el dedo en el sensor',
        'Escriba la contraseña o deslice el dedo por el sensor'],
    pl: ['Wpisz hasło lub połóż palec na czytniku',
        'Wpisz hasło lub przesuń palcem po czytniku'],
    de: ['Passwort eingeben oder Finger auf den Sensor legen',
        'Passwort eingeben oder Finger über den Sensor ziehen'],
    fr: ['Saisissez le mot de passe ou posez le doigt sur le capteur',
        'Saisissez le mot de passe ou glissez le doigt sur le capteur'],
    it: ['Inserisci la password o appoggia il dito sul sensore',
        'Inserisci la password o scorri il dito sul sensore'],
    ro: ['Introduceți parola sau puneți degetul pe senzor',
        'Introduceți parola sau glisați degetul pe senzor'],
    cs: ['Zadejte heslo nebo přiložte prst ke snímači',
        'Zadejte heslo nebo přejeďte prstem po snímači'],
    lt: ['Įveskite slaptažodį arba pridėkite pirštą prie jutiklio',
        'Įveskite slaptažodį arba perbraukite pirštu per jutiklį'],
    ca: ['Escriviu la contrasenya o poseu el dit al sensor',
        'Escriviu la contrasenya o passeu el dit pel sensor'],
    'ca@valencia': ['Escriviu la contrasenya o poseu el dit en el sensor',
        'Escriviu la contrasenya o passeu el dit pel sensor'],
    gl: ['Escriba o contrasinal ou poña o dedo no sensor',
        'Escriba o contrasinal ou pase o dedo polo sensor'],
    eu: ['Idatzi pasahitza edo jarri hatza sentsorean',
        'Idatzi pasahitza edo pasatu hatza sentsorearen gainetik'],
    pt: ['Escreva a palavra-passe ou coloque o dedo no sensor',
        'Escreva a palavra-passe ou deslize o dedo pelo sensor'],
};

export const HINT_LANGUAGES = Object.keys(TEXT);

function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

// The language of Vilna the screen speaks, or null for any other.
function hintLanguage(languageNames) {
    for (const name of languageNames ?? []) {
        const code = languageCode(name);
        if (code === 'c' || code === 'posix')
            return 'en';
        if (TEXT[code])
            return code;
        // The first language the person wants is not one of Vilna's: keep
        // GNOME's words in it rather than switch to another language.
        return null;
    }
    return 'en';
}

// A message wholly in round brackets, without them and with a capital
// first letter; any other message as it is.
export function unbracketHint(message) {
    if (typeof message !== 'string')
        return message;
    const match = /^\s*\(([^()]+)\)\s*$/u.exec(message);
    if (!match)
        return message;
    const inner = match[1].trim();
    if (inner === '')
        return message;
    const first = String.fromCodePoint(inner.codePointAt(0));
    return first.toLocaleUpperCase() + inner.slice(first.length);
}

// message: what GNOME is about to show. gnome: {place, swipe}, GNOME's
// hints as translated on this screen (the msgids above when untranslated).
// languageNames: GLib.get_language_names(). The message to show instead.
export function loginHint(message, gnome, languageNames) {
    if (typeof message !== 'string')
        return message;
    const place = [GNOME_PLACE, gnome?.place].includes(message);
    const swipe = !place && [GNOME_SWIPE, gnome?.swipe].includes(message);
    if (place || swipe) {
        const code = hintLanguage(languageNames);
        if (code)
            return TEXT[code][place ? 0 : 1];
    }
    return unbracketHint(message);
}

// Languages whose table is not two non-empty texts (a test keeps it empty).
export function checkHintTables() {
    return HINT_LANGUAGES.filter(code =>
        TEXT[code].length !== 2 || TEXT[code].some(t => typeof t !== 'string' || t === '' || /[()]/.test(t)));
}
