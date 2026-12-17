// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) The «login keyring did not get unlocked» window of GNOME (pure logic,
// no GNOME imports).
//
// With «Open with the TPM key» on (vilna-keyring-tpm), the keyring has a
// random key, not the login password, so the password GNOME asks for in that
// window can never fit. Vilna replaces the window with a notice that says
// what happened. Without TPM mode the window is GNOME's own and stays.

// The text of gnome-keyring's window, as in its source (a msgid).
export const GNOME_NOT_UNLOCKED = 'The login keyring did not get unlocked when you logged into your computer.';

// [title, body] for each language of Vilna.
const TEXT = {
    en: ['The password keyring is still locked',
        'It opens with the key from the TPM, which did not answer this time. Your login password will not open it. Sign out and in again, or turn the setting off on the Fingerprint page.'],
    uk: ['Сховище паролів ще замкнене',
        'Воно відкривається ключем з TPM, який цього разу не відповів. Пароль входу його не відкриє. Вийдіть із системи й увійдіть знову або вимкніть налаштування на сторінці «Відбиток».'],
    es: ['El depósito de contraseñas sigue bloqueado',
        'Se abre con la clave del TPM, que esta vez no respondió. La contraseña de inicio de sesión no lo abrirá. Cierre la sesión y vuelva a entrar, o desactive el ajuste en la página «Huella».'],
    pl: ['Magazyn haseł jest nadal zablokowany',
        'Otwiera go klucz z TPM, który tym razem nie odpowiedział. Hasło logowania go nie otworzy. Wyloguj się i zaloguj ponownie albo wyłącz ustawienie na stronie „Odcisk palca”.'],
    de: ['Der Passwortspeicher ist noch gesperrt',
        'Er wird mit dem Schlüssel aus dem TPM geöffnet, der diesmal nicht geantwortet hat. Das Anmeldepasswort öffnet ihn nicht. Melden Sie sich ab und wieder an oder schalten Sie die Einstellung auf der Seite „Fingerabdruck“ aus.'],
    fr: ['Le trousseau de mots de passe est encore verrouillé',
        'Il s’ouvre avec la clé du TPM, qui n’a pas répondu cette fois. Le mot de passe de connexion ne l’ouvrira pas. Fermez la session et rouvrez-la, ou désactivez le réglage sur la page « Empreinte ».'],
    it: ['Il portachiavi delle password è ancora bloccato',
        'Si apre con la chiave del TPM, che questa volta non ha risposto. La password di accesso non lo aprirà. Esci e rientra, oppure disattiva l’opzione nella pagina «Impronta».'],
    ro: ['Depozitul de parole este încă blocat',
        'Se deschide cu cheia din TPM, care nu a răspuns de data aceasta. Parola de autentificare nu îl va deschide. Ieșiți din sesiune și intrați din nou sau dezactivați setarea de pe pagina „Amprentă”.'],
    cs: ['Úložiště hesel je stále zamčené',
        'Otevírá se klíčem z TPM, který tentokrát neodpověděl. Přihlašovací heslo ho neotevře. Odhlaste se a přihlaste znovu, nebo nastavení vypněte na stránce „Otisk prstu“.'],
    lt: ['Slaptažodžių saugykla vis dar užrakinta',
        'Ji atrakinama TPM raktu, kuris šįkart neatsakė. Prisijungimo slaptažodis jos neatrakins. Atsijunkite ir prisijunkite iš naujo arba išjunkite nustatymą puslapyje „Piršto atspaudas“.'],
    ca: ['El clauer de contrasenyes encara és blocat',
        'S’obre amb la clau del TPM, que aquesta vegada no ha respost. La contrasenya d’inici de sessió no l’obrirà. Tanqueu la sessió i torneu a entrar, o desactiveu l’ajust a la pàgina «Empremta».'],
    'ca@valencia': ['El clauer de contrasenyes encara és blocat',
        'S’obri amb la clau del TPM, que esta vegada no ha respost. La contrasenya d’inici de sessió no l’obrirà. Tanqueu la sessió i torneu a entrar, o desactiveu l’ajust a la pàgina «Empremta».'],
    gl: ['O chaveiro de contrasinais segue bloqueado',
        'Ábrese coa chave do TPM, que esta vez non respondeu. O contrasinal de inicio de sesión non o abrirá. Peche a sesión e volva entrar, ou desactive o axuste na páxina «Pegada».'],
    eu: ['Pasahitzen giltzatakoa oraindik blokeatuta dago',
        'TPMaren gakoarekin irekitzen da, eta oraingoan ez du erantzun. Saio-hasierako pasahitzak ez du irekiko. Itxi saioa eta hasi berriro, edo desaktibatu ezarpena «Hatz-marka» orrian.'],
    pt: ['O porta-chaves de palavras-passe continua bloqueado',
        'Abre-se com a chave do TPM, que desta vez não respondeu. A palavra-passe de início de sessão não o abrirá. Termine a sessão e entre de novo, ou desligue a opção na página «Impressão digital».'],
};

export const NOTICE_LANGUAGES = Object.keys(TEXT);

function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

// languageNames: GLib.get_language_names(), most wanted first. English when
// no language of Vilna is in the list.
export function keyringNotice(languageNames) {
    for (const name of languageNames ?? []) {
        const code = languageCode(name);
        if (TEXT[code])
            return {title: TEXT[code][0], body: TEXT[code][1]};
    }
    return {title: TEXT.en[0], body: TEXT.en[1]};
}

// Whether a window of the Shell's keyring prompter is that window: its
// description is gnome-keyring's sentence, in English or as the gnome-keyring
// translation (translated) gives it. tpmOn: the sealed key is in use.
export function isNotUnlockedPrompt(description, translated, tpmOn) {
    if (!tpmOn || typeof description !== 'string' || description === '')
        return false;
    return description === GNOME_NOT_UNLOCKED ||
        (typeof translated === 'string' && translated !== '' && description === translated);
}

// Languages whose text is not a title and a body (a test keeps this empty).
export function checkNoticeTables() {
    return NOTICE_LANGUAGES.filter(code => TEXT[code].length !== 2 || TEXT[code].some(s => !s));
}
