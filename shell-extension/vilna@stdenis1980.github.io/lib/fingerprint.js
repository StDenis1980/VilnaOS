// SPDX-License-Identifier: GPL-3.0-or-later
//
// (ф) The Fingerprint page of the preferences (pure logic, no GNOME
// imports, so that node can test it): how many tries and how many seconds
// the fingerprint gets before the system asks for the password. Vilna's
// pam_fprintd reads them from /etc/vilna/fingerprint.conf
// (obs/packages/fprintd: vilna-fingerprint-conf.c), and
// /usr/libexec/vilna/fingerprint-settings writes it as root through pkexec.
// The ranges and defaults here are the same as there.

export const CONF_PATH = '/etc/vilna/fingerprint.conf';
export const HELPER_PATH = '/usr/libexec/vilna/fingerprint-settings';

export const TRIES_DEFAULT = 5;
export const TRIES_MIN = 1;
export const TRIES_MAX = 10;
export const TIMEOUT_DEFAULT = 30;
export const TIMEOUT_MIN = 10;
export const TIMEOUT_MAX = 120;
export const TIMEOUT_STEP = 5;

const READ_LIMIT = 4096;

// A whole number from low to high written with 1 to 3 ASCII digits, or null.
function numberIn(text, low, high) {
    if (!/^[0-9]{1,3}$/.test(text))
        return null;
    const n = Number(text);
    return n >= low && n <= high ? n : null;
}

// The values in the file's text, with the defaults where one is missing or
// wrong: the same rules as the C reader.
export function parseConf(text) {
    const values = {tries: TRIES_DEFAULT, timeout: TIMEOUT_DEFAULT};
    const head = new TextDecoder().decode(new TextEncoder().encode(String(text ?? '')).slice(0, READ_LIMIT));
    for (const raw of head.split('\n')) {
        const line = raw.replace(/^[ \t]+|[ \t\r]+$/g, '');
        if (!line || line.startsWith('#') || !line.includes('='))
            continue;
        const eq = line.indexOf('=');
        const key = line.slice(0, eq).replace(/^[ \t]+|[ \t]+$/g, '');
        const value = line.slice(eq + 1).replace(/^[ \t]+|[ \t]+$/g, '');
        if (key === 'MAX_TRIES') {
            const n = numberIn(value, TRIES_MIN, TRIES_MAX);
            if (n !== null)
                values.tries = n;
        } else if (key === 'TIMEOUT') {
            const n = numberIn(value, TIMEOUT_MIN, TIMEOUT_MAX);
            if (n !== null)
                values.timeout = n;
        }
    }
    return values;
}

// The values the page may send, clamped and whole.
export function clampTries(n) {
    const v = Math.round(Number(n));
    return Number.isFinite(v) ? Math.min(TRIES_MAX, Math.max(TRIES_MIN, v)) : TRIES_DEFAULT;
}

export function clampTimeout(n) {
    const v = Math.round(Number(n));
    return Number.isFinite(v) ? Math.min(TIMEOUT_MAX, Math.max(TIMEOUT_MIN, v)) : TIMEOUT_DEFAULT;
}

// The command that writes the file; pkexec asks for an administrator.
export function saveCommand(tries, timeout) {
    return ['pkexec', HELPER_PATH, 'set', String(clampTries(tries)), String(clampTimeout(timeout))];
}

// The words of the page, in the languages of Vilna (ADR 0009).
const UI_KEYS = [
    'page', 'group', 'groupHint', 'tries', 'triesHint', 'timeout', 'timeoutHint', 'save', 'saved', 'failed',
    'missing', 'defaults',
];

function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

const TEXT = {
    en: ['Fingerprint', 'Checking the fingerprint',
        'After this many failed tries, or when the time runs out, the system asks for the password. Saving asks for an administrator.',
        'Tries before the password', 'From 1 to 10', 'Time to touch the sensor', 'From 10 to 120 seconds',
        'Save', 'Saved', 'Not saved: the administrator did not confirm, or the change failed',
        'This version of the system cannot change it', 'Back to 5 tries and 30 seconds'],
    uk: ['Відбиток', 'Перевірка відбитка',
        'Після стількох невдалих спроб або коли мине час система попросить пароль. Збереження потребує адміністратора.',
        'Спроб до пароля', 'Від 1 до 10', 'Час на дотик до сенсора', 'Від 10 до 120 секунд',
        'Зберегти', 'Збережено', 'Не збережено: адміністратор не підтвердив або зміна не вдалася',
        'Ця версія системи не може цього змінити', 'Повернути 5 спроб і 30 секунд'],
    es: ['Huella', 'Comprobación de la huella',
        'Tras tantos intentos fallidos, o cuando se acaba el tiempo, el sistema pide la contraseña. Guardar requiere un administrador.',
        'Intentos antes de la contraseña', 'De 1 a 10', 'Tiempo para tocar el sensor', 'De 10 a 120 segundos',
        'Guardar', 'Guardado', 'No guardado: el administrador no lo confirmó o el cambio falló',
        'Esta versión del sistema no puede cambiarlo', 'Volver a 5 intentos y 30 segundos'],
    pl: ['Odcisk palca', 'Sprawdzanie odcisku palca',
        'Po tylu nieudanych próbach albo po upływie czasu system poprosi o hasło. Zapisanie wymaga administratora.',
        'Próby przed hasłem', 'Od 1 do 10', 'Czas na dotknięcie czytnika', 'Od 10 do 120 sekund',
        'Zapisz', 'Zapisano', 'Nie zapisano: administrator nie potwierdził albo zmiana się nie udała',
        'Ta wersja systemu nie może tego zmienić', 'Przywróć 5 prób i 30 sekund'],
    de: ['Fingerabdruck', 'Prüfung des Fingerabdrucks',
        'Nach so vielen Fehlversuchen oder wenn die Zeit abläuft, fragt das System nach dem Passwort. Speichern erfordert einen Administrator.',
        'Versuche vor dem Passwort', '1 bis 10', 'Zeit zum Berühren des Sensors', '10 bis 120 Sekunden',
        'Speichern', 'Gespeichert', 'Nicht gespeichert: Der Administrator hat nicht bestätigt oder die Änderung schlug fehl',
        'Diese Systemversion kann das nicht ändern', 'Zurück zu 5 Versuchen und 30 Sekunden'],
    fr: ['Empreinte', 'Vérification de l’empreinte',
        'Après ce nombre d’essais manqués, ou quand le temps est écoulé, le système demande le mot de passe. L’enregistrement demande un administrateur.',
        'Essais avant le mot de passe', 'De 1 à 10', 'Temps pour toucher le capteur', 'De 10 à 120 secondes',
        'Enregistrer', 'Enregistré', 'Non enregistré : l’administrateur n’a pas confirmé ou la modification a échoué',
        'Cette version du système ne peut pas le modifier', 'Revenir à 5 essais et 30 secondes'],
    it: ['Impronta', 'Verifica dell’impronta',
        'Dopo questi tentativi falliti, o quando scade il tempo, il sistema chiede la password. Il salvataggio richiede un amministratore.',
        'Tentativi prima della password', 'Da 1 a 10', 'Tempo per toccare il sensore', 'Da 10 a 120 secondi',
        'Salva', 'Salvato', 'Non salvato: l’amministratore non ha confermato o la modifica non è riuscita',
        'Questa versione del sistema non può cambiarlo', 'Torna a 5 tentativi e 30 secondi'],
    ro: ['Amprentă', 'Verificarea amprentei',
        'După atâtea încercări eșuate sau când expiră timpul, sistemul cere parola. Salvarea necesită un administrator.',
        'Încercări înainte de parolă', 'De la 1 la 10', 'Timp pentru atingerea senzorului', 'De la 10 la 120 de secunde',
        'Salvează', 'Salvat', 'Nesalvat: administratorul nu a confirmat sau schimbarea a eșuat',
        'Această versiune a sistemului nu o poate schimba', 'Revino la 5 încercări și 30 de secunde'],
    cs: ['Otisk prstu', 'Ověřování otisku prstu',
        'Po tolika neúspěšných pokusech nebo po uplynutí času systém požádá o heslo. Uložení vyžaduje správce.',
        'Pokusy před heslem', '1 až 10', 'Čas na dotyk snímače', '10 až 120 sekund',
        'Uložit', 'Uloženo', 'Neuloženo: správce nepotvrdil nebo se změna nezdařila',
        'Tato verze systému to nemůže změnit', 'Vrátit na 5 pokusů a 30 sekund'],
    lt: ['Piršto atspaudas', 'Piršto atspaudo tikrinimas',
        'Po tiek nesėkmingų bandymų arba pasibaigus laikui sistema paprašys slaptažodžio. Įrašyti reikia administratoriaus.',
        'Bandymai iki slaptažodžio', 'Nuo 1 iki 10', 'Laikas paliesti jutiklį', 'Nuo 10 iki 120 sekundžių',
        'Įrašyti', 'Įrašyta', 'Neįrašyta: administratorius nepatvirtino arba pakeitimas nepavyko',
        'Ši sistemos versija negali to pakeisti', 'Grąžinti 5 bandymus ir 30 sekundžių'],
    ca: ['Empremta', 'Comprovació de l’empremta',
        'Després de tants intents fallits, o quan s’acaba el temps, el sistema demana la contrasenya. Desar requereix un administrador.',
        'Intents abans de la contrasenya', 'D’1 a 10', 'Temps per a tocar el sensor', 'De 10 a 120 segons',
        'Desa', 'Desat', 'No desat: l’administrador no ho ha confirmat o el canvi ha fallat',
        'Aquesta versió del sistema no ho pot canviar', 'Torna a 5 intents i 30 segons'],
    'ca@valencia': ['Empremta', 'Comprovació de l’empremta',
        'Després de tants intents fallits, o quan s’acaba el temps, el sistema demana la contrasenya. Guardar requerix un administrador.',
        'Intents abans de la contrasenya', 'D’1 a 10', 'Temps per a tocar el sensor', 'De 10 a 120 segons',
        'Guarda', 'Guardat', 'No guardat: l’administrador no ho ha confirmat o el canvi ha fallat',
        'Esta versió del sistema no ho pot canviar', 'Torna a 5 intents i 30 segons'],
    gl: ['Pegada', 'Comprobación da pegada',
        'Despois de tantos intentos fallidos, ou cando remata o tempo, o sistema pide o contrasinal. Gardar require un administrador.',
        'Intentos antes do contrasinal', 'De 1 a 10', 'Tempo para tocar o sensor', 'De 10 a 120 segundos',
        'Gardar', 'Gardado', 'Non gardado: o administrador non o confirmou ou o cambio fallou',
        'Esta versión do sistema non o pode cambiar', 'Volver a 5 intentos e 30 segundos'],
    eu: ['Hatz-marka', 'Hatz-markaren egiaztapena',
        'Huts egindako hainbeste saiakeraren ondoren, edo denbora amaitzean, sistemak pasahitza eskatuko du. Gordetzeko administratzailea behar da.',
        'Saiakerak pasahitzaren aurretik', '1etik 10era', 'Sentsorea ukitzeko denbora', '10etik 120 segundora',
        'Gorde', 'Gordeta', 'Ez da gorde: administratzaileak ez du berretsi edo aldaketak huts egin du',
        'Sistemaren bertsio honek ezin du aldatu', 'Itzuli 5 saiakerara eta 30 segundora'],
    pt: ['Impressão digital', 'Verificação da impressão digital',
        'Após estas tentativas falhadas, ou quando o tempo acaba, o sistema pede a palavra-passe. Guardar requer um administrador.',
        'Tentativas antes da palavra-passe', 'De 1 a 10', 'Tempo para tocar no sensor', 'De 10 a 120 segundos',
        'Guardar', 'Guardado', 'Não guardado: o administrador não confirmou ou a alteração falhou',
        'Esta versão do sistema não o pode alterar', 'Voltar a 5 tentativas e 30 segundos'],
};

export const FINGERPRINT_LANGUAGES = Object.keys(TEXT);

// languageNames: GLib.get_language_names(), most wanted first.
export function fingerprintText(languageNames) {
    let code = 'en';
    for (const name of languageNames ?? []) {
        const c = languageCode(name);
        if (TEXT[c]) {
            code = c;
            break;
        }
    }
    return Object.fromEntries(UI_KEYS.map((key, i) => [key, TEXT[code][i]]));
}

// Languages whose tables are not the right length (a test keeps this empty).
export function checkFingerprintTables() {
    return FINGERPRINT_LANGUAGES.filter(code => TEXT[code].length !== UI_KEYS.length);
}
