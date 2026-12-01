// SPDX-License-Identifier: GPL-3.0-or-later
//
// (ф) The Fingerprint page of the preferences (pure logic, no GNOME
// imports, so that node can test it): how many tries and how many seconds
// the fingerprint gets before the system asks for the password. Vilna's
// pam_fprintd reads them from /etc/vilna/fingerprint.conf
// (obs/packages/fprintd: vilna-fingerprint-conf.c), and
// /usr/libexec/vilna/fingerprint-settings writes it as root through pkexec.
// The ranges and defaults here are the same as there. Below them, the
// «Login» keyring: whether a key sealed in the TPM unlocks it after a
// fingerprint login (vilna-keyring-tpm).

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

// The «Login» keyring after a fingerprint login (obs/packages/vilna-keyring-tpm):
// re-encrypted with a key sealed in the TPM for this person, so it opens
// after any login. The page turns it on and off with the login password,
// which goes to the program on stdin, never on the command line.
export const KEYRING_TOOL = '/usr/bin/vilna-keyring-tpm';

export function keyringCommand(on) {
    return [KEYRING_TOOL, on ? 'on' : 'off', '--password-stdin'];
}

// The sealed key's file under GLib.get_user_data_dir(): it is there exactly when it is on.
export function keyringCredPath(dataDir) {
    return `${String(dataDir).replace(/\/+$/, '')}/vilna/keyring/login.cred`;
}

// The password as the program reads it: one line. A newline would end it early.
export function keyringInput(password) {
    const text = String(password ?? '');
    return /[\n\r\0]/.test(text) ? null : `${text}\n`;
}

// The program's last stdout line: {ok, error}. Anything else is a failure.
export function parseKeyringReply(stdout) {
    const lines = String(stdout ?? '').trim().split('\n');
    try {
        const reply = JSON.parse(lines[lines.length - 1]);
        if (reply && typeof reply === 'object' && typeof reply.ok === 'boolean')
            return {ok: reply.ok, error: reply.ok ? null : String(reply.error ?? 'unknown')};
    } catch {
        // Not JSON: the program is missing or crashed.
    }
    return {ok: false, error: 'unknown'};
}

// What the page says after a try: on, off, wrong password or failed.
export function keyringOutcome(wantOn, reply) {
    if (reply.ok || (wantOn && reply.error === 'already-on') || (!wantOn && reply.error === 'not-on'))
        return wantOn ? 'keyringOn' : 'keyringOff';
    return reply.error === 'wrong-password' ? 'keyringWrong' : 'keyringFailed';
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

// The keyring group of the page, in the same languages.
const KEYRING_KEYS = [
    'keyring', 'keyringHint', 'keyringSwitch', 'keyringSwitchHint', 'keyringAsk', 'cancel', 'confirm',
    'keyringOn', 'keyringOff', 'keyringWrong', 'keyringFailed',
];

const KEYRING_TEXT = {
    en: ['Password keyring',
        'After a fingerprint login no password is typed, so the keyring with saved passwords stays locked. A key sealed in this computer’s TPM can unlock it after every login. The password is not stored.',
        'Unlock with the TPM key', 'Asks for the login password once', 'Type the password you log in with.',
        'Cancel', 'Continue', 'On: the keyring opens after a fingerprint login too',
        'Off: the login password opens the keyring again', 'The password did not fit',
        'It did not work: the TPM or the keyring did not answer'],
    uk: ['Сховище паролів',
        'Після входу відбитком пароль не вводиться, тому сховище збережених паролів лишається замкненим. Ключ, запечатаний у TPM цього комп’ютера, може відкривати його після кожного входу. Пароль ніде не зберігається.',
        'Відкривати ключем з TPM', 'Пароль входу знадобиться один раз', 'Введіть пароль, яким ви входите в систему.',
        'Скасувати', 'Продовжити', 'Увімкнено: сховище відкривається і після входу відбитком',
        'Вимкнено: сховище знову відкриває пароль входу', 'Пароль не підійшов',
        'Не вдалося: TPM або сховище не відповіли'],
    es: ['Depósito de contraseñas',
        'Tras entrar con la huella no se escribe ninguna contraseña, así que el depósito de contraseñas guardadas queda bloqueado. Una clave sellada en el TPM de este equipo puede desbloquearlo tras cada inicio de sesión. La contraseña no se guarda.',
        'Desbloquear con la clave del TPM', 'Pide la contraseña de inicio de sesión una vez',
        'Escribe la contraseña con la que inicias sesión.',
        'Cancelar', 'Continuar', 'Activado: el depósito se abre también tras entrar con la huella',
        'Desactivado: la contraseña de inicio de sesión vuelve a abrir el depósito', 'La contraseña no es correcta',
        'No funcionó: el TPM o el depósito no respondieron'],
    pl: ['Magazyn haseł',
        'Po zalogowaniu odciskiem palca nie wpisuje się hasła, więc magazyn zapisanych haseł pozostaje zablokowany. Klucz zapieczętowany w module TPM tego komputera może go odblokowywać po każdym logowaniu. Hasło nie jest nigdzie zapisywane.',
        'Odblokowuj kluczem z TPM', 'Hasło logowania będzie potrzebne raz', 'Wpisz hasło, którym logujesz się do systemu.',
        'Anuluj', 'Dalej', 'Włączone: magazyn otwiera się także po logowaniu odciskiem palca',
        'Wyłączone: magazyn znów otwiera hasło logowania', 'Hasło nie pasuje',
        'Nie udało się: TPM lub magazyn nie odpowiedział'],
    de: ['Passwortspeicher',
        'Nach der Anmeldung per Fingerabdruck wird kein Passwort eingegeben, daher bleibt der Speicher der gespeicherten Passwörter gesperrt. Ein im TPM dieses Computers versiegelter Schlüssel kann ihn nach jeder Anmeldung entsperren. Das Passwort wird nirgends gespeichert.',
        'Mit dem TPM-Schlüssel entsperren', 'Fragt einmal nach dem Anmeldepasswort',
        'Geben Sie das Passwort ein, mit dem Sie sich anmelden.',
        'Abbrechen', 'Weiter', 'Ein: Der Speicher öffnet sich auch nach der Anmeldung per Fingerabdruck',
        'Aus: Das Anmeldepasswort öffnet den Speicher wieder', 'Das Passwort passt nicht',
        'Fehlgeschlagen: Das TPM oder der Speicher hat nicht geantwortet'],
    fr: ['Trousseau de mots de passe',
        'Après une connexion par empreinte, aucun mot de passe n’est saisi, donc le trousseau des mots de passe enregistrés reste verrouillé. Une clé scellée dans le TPM de cet ordinateur peut le déverrouiller après chaque connexion. Le mot de passe n’est enregistré nulle part.',
        'Déverrouiller avec la clé du TPM', 'Demande une fois le mot de passe de connexion',
        'Saisissez le mot de passe avec lequel vous vous connectez.',
        'Annuler', 'Continuer', 'Activé : le trousseau s’ouvre aussi après une connexion par empreinte',
        'Désactivé : le mot de passe de connexion ouvre de nouveau le trousseau', 'Le mot de passe ne convient pas',
        'Échec : le TPM ou le trousseau n’a pas répondu'],
    it: ['Portachiavi delle password',
        'Dopo l’accesso con l’impronta non si digita alcuna password, quindi il portachiavi delle password salvate resta bloccato. Una chiave sigillata nel TPM di questo computer può sbloccarlo dopo ogni accesso. La password non viene salvata da nessuna parte.',
        'Sblocca con la chiave del TPM', 'Chiede una volta la password di accesso',
        'Digita la password con cui accedi al sistema.',
        'Annulla', 'Continua', 'Attivo: il portachiavi si apre anche dopo l’accesso con l’impronta',
        'Disattivo: la password di accesso apre di nuovo il portachiavi', 'La password non è corretta',
        'Non riuscito: il TPM o il portachiavi non ha risposto'],
    ro: ['Depozitul de parole',
        'După autentificarea cu amprenta nu se tastează nicio parolă, așa că depozitul parolelor salvate rămâne blocat. O cheie sigilată în TPM-ul acestui calculator îl poate debloca după fiecare autentificare. Parola nu este salvată nicăieri.',
        'Deblochează cu cheia din TPM', 'Cere o singură dată parola de autentificare',
        'Tastați parola cu care vă autentificați.',
        'Anulează', 'Continuă', 'Activat: depozitul se deschide și după autentificarea cu amprenta',
        'Dezactivat: parola de autentificare deschide din nou depozitul', 'Parola nu se potrivește',
        'Nu a reușit: TPM-ul sau depozitul nu a răspuns'],
    cs: ['Úložiště hesel',
        'Po přihlášení otiskem prstu se nezadává heslo, takže úložiště uložených hesel zůstává zamčené. Klíč zapečetěný v TPM tohoto počítače ho může odemykat po každém přihlášení. Heslo se nikde neukládá.',
        'Odemykat klíčem z TPM', 'Přihlašovací heslo bude potřeba jednou', 'Zadejte heslo, kterým se přihlašujete.',
        'Zrušit', 'Pokračovat', 'Zapnuto: úložiště se otevře i po přihlášení otiskem prstu',
        'Vypnuto: úložiště opět otevírá přihlašovací heslo', 'Heslo nesedí',
        'Nezdařilo se: TPM nebo úložiště neodpovědělo'],
    lt: ['Slaptažodžių saugykla',
        'Prisijungus piršto atspaudu slaptažodis neįvedamas, todėl išsaugotų slaptažodžių saugykla lieka užrakinta. Šio kompiuterio TPM užantspauduotas raktas gali ją atrakinti po kiekvieno prisijungimo. Slaptažodis niekur nesaugomas.',
        'Atrakinti TPM raktu', 'Prisijungimo slaptažodžio prireiks vieną kartą', 'Įveskite slaptažodį, kuriuo prisijungiate.',
        'Atšaukti', 'Tęsti', 'Įjungta: saugykla atsidaro ir prisijungus piršto atspaudu',
        'Išjungta: saugyklą vėl atidaro prisijungimo slaptažodis', 'Slaptažodis netinka',
        'Nepavyko: TPM arba saugykla neatsakė'],
    ca: ['Clauer de contrasenyes',
        'Després d’entrar amb l’empremta no s’escriu cap contrasenya, així que el clauer de les contrasenyes desades queda blocat. Una clau segellada al TPM d’aquest ordinador el pot desblocar després de cada inici de sessió. La contrasenya no es desa enlloc.',
        'Desbloca amb la clau del TPM', 'Demana una vegada la contrasenya d’inici de sessió',
        'Escriviu la contrasenya amb què inicieu la sessió.',
        'Cancel·la', 'Continua', 'Activat: el clauer s’obre també després d’entrar amb l’empremta',
        'Desactivat: la contrasenya d’inici de sessió torna a obrir el clauer', 'La contrasenya no és correcta',
        'No ha funcionat: el TPM o el clauer no han respost'],
    'ca@valencia': ['Clauer de contrasenyes',
        'Després d’entrar amb l’empremta no s’escriu cap contrasenya, així que el clauer de les contrasenyes guardades queda blocat. Una clau segellada al TPM d’este ordinador el pot desblocar després de cada inici de sessió. La contrasenya no es guarda enlloc.',
        'Desbloca amb la clau del TPM', 'Demana una vegada la contrasenya d’inici de sessió',
        'Escriviu la contrasenya amb què inicieu la sessió.',
        'Cancel·la', 'Continua', 'Activat: el clauer s’obri també després d’entrar amb l’empremta',
        'Desactivat: la contrasenya d’inici de sessió torna a obrir el clauer', 'La contrasenya no és correcta',
        'No ha funcionat: el TPM o el clauer no han respost'],
    gl: ['Chaveiro de contrasinais',
        'Despois de entrar coa pegada non se escribe ningún contrasinal, así que o chaveiro dos contrasinais gardados queda bloqueado. Unha chave selada no TPM deste ordenador pode desbloquealo despois de cada inicio de sesión. O contrasinal non se garda en ningures.',
        'Desbloquear coa chave do TPM', 'Pide unha vez o contrasinal de inicio de sesión',
        'Escriba o contrasinal co que inicia a sesión.',
        'Cancelar', 'Continuar', 'Activado: o chaveiro ábrese tamén despois de entrar coa pegada',
        'Desactivado: o contrasinal de inicio de sesión volve abrir o chaveiro', 'O contrasinal non é correcto',
        'Non funcionou: o TPM ou o chaveiro non responderon'],
    eu: ['Pasahitzen giltzatakoa',
        'Hatz-markarekin saioa hastean ez da pasahitzik idazten, eta gordetako pasahitzen giltzatakoa blokeatuta geratzen da. Ordenagailu honen TPMan zigilatutako gako batek desblokea dezake saio-hasiera bakoitzaren ondoren. Pasahitza ez da inon gordetzen.',
        'Desblokeatu TPMaren gakoarekin', 'Saio-hasierako pasahitza behin eskatzen du',
        'Idatzi saioa hasteko erabiltzen duzun pasahitza.',
        'Utzi', 'Jarraitu', 'Aktibatuta: giltzatakoa hatz-markarekin saioa hastean ere irekitzen da',
        'Desaktibatuta: saio-hasierako pasahitzak irekitzen du berriro giltzatakoa', 'Pasahitza ez da zuzena',
        'Ez du funtzionatu: TPMak edo giltzatakoak ez du erantzun'],
    pt: ['Porta-chaves de palavras-passe',
        'Depois de entrar com a impressão digital não se escreve nenhuma palavra-passe, por isso o porta-chaves das palavras-passe guardadas fica bloqueado. Uma chave selada no TPM deste computador pode desbloqueá-lo depois de cada início de sessão. A palavra-passe não é guardada em lado nenhum.',
        'Desbloquear com a chave do TPM', 'Pede uma vez a palavra-passe de início de sessão',
        'Escreva a palavra-passe com que inicia sessão.',
        'Cancelar', 'Continuar', 'Ligado: o porta-chaves abre-se também depois de entrar com a impressão digital',
        'Desligado: a palavra-passe de início de sessão volta a abrir o porta-chaves', 'A palavra-passe não está correta',
        'Não funcionou: o TPM ou o porta-chaves não respondeu'],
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
    return Object.fromEntries([
        ...UI_KEYS.map((key, i) => [key, TEXT[code][i]]),
        ...KEYRING_KEYS.map((key, i) => [key, KEYRING_TEXT[code][i]]),
    ]);
}

// Languages whose tables are not the right length (a test keeps this empty).
export function checkFingerprintTables() {
    return FINGERPRINT_LANGUAGES.filter(code =>
        TEXT[code].length !== UI_KEYS.length || KEYRING_TEXT[code]?.length !== KEYRING_KEYS.length);
}
