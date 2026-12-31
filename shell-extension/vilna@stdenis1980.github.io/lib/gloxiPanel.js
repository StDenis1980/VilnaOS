// SPDX-License-Identifier: GPL-3.0-or-later
//
// The Gloxi side panel (stage B of the Gloxi window), pure logic: what the
// panel shows from gloxid's events (gloxi/docs/service-protocol.md), the
// owl's state, the requests it sends and its words in Vilna's ten
// languages. gloxiPanel.js draws it; nothing here touches the Shell.

import {answerModel} from './weatherCard.js';

// Kept on screen at most; older lines leave the panel (not the history).
export const MAX_MESSAGES = 200;
// A line typed in the panel is at most this long (gloxid takes more, the
// panel is for short asks; longer text belongs in the window).
export const MAX_INPUT = 4000;
// One answer shown at most this long; the window has the rest.
const MAX_TEXT = 20000;
const MAX_FIELD = 300;
const PLACES = ['local', 'masked', 'cloud'];
// Gloxi reads at most this many named files before it answers (file_read.py).
export const MAX_FILES = 3;

// The owl's states as Dmytro Sizmin drew them (docs/design/owl-states/):
// the panel's state → the picture.
export const GLOXI_APP_ID = 'io.github.stdenis1980.Gloxi';

/** Whether a notification source's app id (with or without .desktop) is Gloxi's. */
export function isGloxiSource(appId) {
    return typeof appId === 'string' && appId.replace(/\.desktop$/, '') === GLOXI_APP_ID;
}

export const OWL_PICTURES = {
    idle: 'waiting',
    thinking: 'thinking',
    answering: 'speaking',
    error: 'error',
    offline: 'error',
};

export function owlFile(state, dark) {
    const picture = OWL_PICTURES[state] ?? 'waiting';
    return `gloxi-owl-${picture}-${dark ? 'dark' : 'light'}.svg`;
}

function text(value, max = MAX_FIELD) {
    const s = typeof value === 'string' ? value : '';
    return s.length <= max ? s : `${s.slice(0, max - 1)}…`;
}

/** One request line for gloxid. */
export function requestLine(id, method, params = {}) {
    return `${JSON.stringify({id, method, params})}\n`;
}

/** The language to say hello with: the first real one, like uk_UA.UTF-8. */
export function helloLanguage(languageNames) {
    for (const name of languageNames ?? []) {
        const s = String(name);
        if (s && s !== 'C' && s !== 'POSIX' && /^[A-Za-z0-9_@.:-]{1,100}$/.test(s))
            return s;
    }
    return null;
}

/** A link the panel may open (as the window: https and mailto only). */
export function safeUri(url) {
    return typeof url === 'string' && /^(https:\/\/|mailto:)/i.test(url) && !/\s/.test(url);
}

/**
 * The local paths in a text/uri-list (a file copied in Files, or picked in the
 * file chooser). Anything that is not a file on this computer is left out, as
 * is a name with a control character, which would break the request line.
 */
export function filePaths(uriList) {
    const paths = [];
    for (const line of String(uriList ?? '').split(/\r?\n/)) {
        const match = /^file:\/\/(?:localhost)?(\/.+)$/i.exec(line.trim());
        if (!match)
            continue;
        let path;
        try {
            path = decodeURIComponent(match[1]);
        } catch {
            continue;
        }
        // eslint-disable-next-line no-control-regex
        if (!/[\u0000-\u001f\u007f]/.test(path) && !paths.includes(path))
            paths.push(path);
    }
    return paths;
}

/**
 * What goes into the field for chosen or pasted files. An empty field gets a
 * whole request, as after a drop on the Gloxi window; with the person's own
 * words there, only the quoted paths are added. The person sends it or changes
 * it: the panel reads nothing itself, gloxid reads through Sandro.
 */
export function fileWords(t, paths, fieldEmpty) {
    const taken = paths.slice(0, MAX_FILES);
    if (!taken.length)
        return '';
    const [open, close] = t.quotes;
    if (!fieldEmpty)
        return taken.map(p => `${open}${p}${close}`).join(', ');
    if (taken.length === 1)
        return t.readFile.replace('{path}', () => taken[0]);
    return t.readFiles.replace('{paths}', () => taken.map(p => `${open}${p}${close}`).join(', '));
}

/**
 * The conversation as the panel shows it. Lines are
 * {kind: 'user'|'gloxi'|'note'|'error'|'action', text, caption?, status?}.
 * apply() takes one parsed line from gloxid and says whether anything the
 * panel shows changed.
 */
export class PanelChat {
    constructor() {
        this.lines = [];
        this.busy = false;
        this.error = false;
        this.offline = false;
        this._answer = null;
        // For a screen reader: lines to read out, and whether the person
        // asked from this panel (then the answer is read even after they
        // moved away; one asked from the window is read by the window).
        this._news = [];
        this._asking = false;
        this._mine = false;
    }

    get state() {
        if (this.offline)
            return 'offline';
        if (this.error)
            return 'error';
        if (this.busy)
            return this._answer?.text ? 'answering' : 'thinking';
        return 'idle';
    }

    _tell(line, urgent = false, always = false) {
        this._news.push({line, urgent, always});
        if (this._news.length > MAX_MESSAGES)
            this._news.splice(0, this._news.length - MAX_MESSAGES);
    }

    /** The person sent a question from the panel (before chat.submit). */
    asking(on = true) {
        this._asking = on;
    }

    /**
     * What a screen reader should say now, oldest first, and forget it.
     * Gloxi's words, notes and cards: when the panel has the focus or the
     * question came from it. Errors and notifications always: a notification
     * shown here has no banner that would be read instead.
     */
    takeNews(focused) {
        const news = this._news.filter(n => n.always || focused || this._mine)
            .filter(n => n.line.text || n.line.kind === 'action')
            .map(({line, urgent}) => ({line, urgent}));
        this._news = [];
        return news;
    }

    _push(line) {
        this.lines.push(line);
        if (this.lines.length > MAX_MESSAGES)
            this.lines.splice(0, this.lines.length - MAX_MESSAGES);
        return line;
    }

    /**
     * A notification Gloxi sent while the panel is open: it goes into the
     * panel instead of a banner (it stays in the Shell's notification list).
     */
    notice(title, body) {
        const t = text(title), b = text(body, MAX_TEXT);
        if (!t && !b)
            return false;
        this._tell(this._push({kind: 'notice', text: t && b ? `${t}: ${b}` : t || b}), false, true);
        return true;
    }

    /**
     * gloxid's hello: the kept conversation, newest last. A conversation
     * shown again starts, as every one does, with Gloxi saying it is an AI
     * (`notice`, ADR 0033).
     */
    loadHistory(history, notice = '') {
        this.lines = [];
        this._answer = null;
        this._news = [];
        for (const m of Array.isArray(history) ? history.slice(-MAX_MESSAGES) : []) {
            if (m?.role === 'user' || m?.role === 'assistant') {
                const t = text(m.text, MAX_TEXT);
                if (t)
                    this._push({kind: m.role === 'user' ? 'user' : 'gloxi', text: t,
                        ...m.role === 'assistant' && m.origin ? {origin: text(m.origin)} : {}});
            }
        }
        if (this.lines.length && notice) {
            this.lines.unshift({kind: 'gloxi', text: text(notice)});
            if (this.lines.length > MAX_MESSAGES)
                this.lines.splice(1, this.lines.length - MAX_MESSAGES);
        }
        this.offline = false;
    }

    apply(message) {
        if (!message || typeof message !== 'object' || typeof message.event !== 'string')
            return false;
        switch (message.event) {
        case 'user_message':
            this.error = false;
            this._mine = this._asking;
            this._asking = false;
            this._push({kind: 'user', text: text(message.text, MAX_TEXT)});
            return true;
        case 'start_answer':
            this._answer = this._push({kind: 'gloxi', text: '', caption: text(message.label)});
            return true;
        case 'answer_place':
            // Where the answer is thought: local, masked or cloud (colour class only).
            if (this._answer && PLACES.includes(message.place))
                this._answer.place = message.place;
            return true;
        case 'append_answer':
            if (!this._answer)
                this._answer = this._push({kind: 'gloxi', text: ''});
            this._answer.text = text(this._answer.text + String(message.piece ?? ''), MAX_TEXT);
            return true;
        case 'answer_origin':
            // Who wrote the answer and what came from the internet, under it.
            if (!this._answer?.text)
                return false;
            this._answer.origin = text(message.text);
            return true;
        case 'finish_answer':
            // An answer that never got a word is not left as an empty line.
            if (this._answer && !this._answer.text)
                this.lines.splice(this.lines.indexOf(this._answer), 1);
            else if (this._answer)
                this._tell(this._answer);
            this._answer = null;
            return true;
        case 'busy':
            this.busy = Boolean(message.busy);
            return true;
        case 'note':
            this._tell(this._push({kind: 'note', text: text(message.text)}));
            return true;
        case 'error':
            this.error = true;
            this._tell(this._push({kind: 'error', text: text(message.text)}), true, true);
            return true;
        case 'weather_card': {
            const card = answerModel(message.card);
            if (!card)
                return false;
            // Drawn under the answer's words, which say the same for a
            // screen reader: the card is not announced on its own.
            this._push({kind: 'weather', text: '', card});
            return true;
        }
        case 'action': {
            const card = message.card && typeof message.card === 'object' ? message.card : {};
            const status = ['done', 'denied', 'error'].includes(card.status) ? card.status : 'error';
            const program = text(card.program), operation = text(card.operation);
            const title = program && operation ? `${program}: ${operation}` : program || operation;
            const warned = Array.isArray(card.warnings) && card.warnings.length > 0;
            this._tell(this._push({kind: 'action', text: title, status, warned}), warned || status !== 'done');
            return true;
        }
        default:
            return false;
        }
    }
}

// The panel's words. English is the key; the rest are Vilna's languages
// (ADR 0009). A missing language shows English.
const KEYS = ['indicator', 'ready', 'thinking', 'answering', 'error', 'offline', 'hint', 'send', 'openWindow',
    'close', 'you', 'empty', 'replaced', 'done', 'denied', 'failed', 'suspicious', 'messages', 'aiNotice',
    'attach', 'readFile', 'readFiles', 'notLocal', 'noChooser', 'quotes'];

// The table's key for a GLib language name: "uk_UA.UTF-8" → "uk", and
// Valencian, "ca_ES.UTF-8@valencia" → "ca@valencia" (ADR 0009).
function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

const TEXT = {
    en: ['Gloxi side panel', 'Gloxi is ready', 'Gloxi is thinking', 'Gloxi is answering', 'Something went wrong',
        'Gloxi is not running here. Open the Gloxi window.', 'Write to Gloxi…', 'Send', 'Open the Gloxi window',
        'Close the panel', 'You', 'How can I help?', 'Gloxi is open in another panel.', 'Done', 'Denied', 'Failed',
        'Suspicious content: see the Gloxi window', 'Conversation with Gloxi',
        'I am Gloxi, an AI assistant: a language model writes my answers, and they can be wrong.',
        'Choose a file',
        'Read the file “{path}” and tell me briefly what it is about.',
        'Read the files {paths} and tell me briefly what each is about.',
        'Only a file on this computer can be taken.',
        'The file chooser did not open.',
        '“”'],
    uk: ['Бічна панель Gloxi', 'Gloxi готовий', 'Gloxi думає', 'Gloxi відповідає', 'Щось пішло не так',
        'Gloxi тут не запущено. Відкрийте вікно Gloxi.', 'Напишіть Gloxi…', 'Надіслати', 'Відкрити вікно Gloxi',
        'Закрити панель', 'Ви', 'Чим допомогти?', 'Gloxi відкрито на іншій панелі.', 'Готово', 'Відхилено',
        'Не вдалося', 'Підозрілий вміст: подробиці у вікні Gloxi', 'Розмова з Gloxi',
        'Я Gloxi, ШІ-помічник: мої відповіді пише мовна модель, і вони можуть бути хибними.',
        'Вибрати файл',
        'Прочитай файл «{path}» і коротко скажи, про що він.',
        'Прочитай файли {paths} і коротко скажи, про що кожен.',
        'Узяти можна лише файл на цьому комп\'ютері.',
        'Вікно вибору файлу не відкрилося.',
        '«»'],
    es: ['Panel lateral de Gloxi', 'Gloxi está listo', 'Gloxi está pensando', 'Gloxi está respondiendo',
        'Algo ha salido mal', 'Gloxi no se está ejecutando aquí. Abra la ventana de Gloxi.', 'Escriba a Gloxi…',
        'Enviar', 'Abrir la ventana de Gloxi', 'Cerrar el panel', 'Usted', '¿En qué puedo ayudar?',
        'Gloxi está abierto en otro panel.', 'Hecho', 'Denegado', 'Falló',
        'Contenido sospechoso: vea la ventana de Gloxi', 'Conversación con Gloxi',
        'Soy Gloxi, un asistente de IA: mis respuestas las escribe un modelo de lenguaje y pueden contener errores.',
        'Elegir un archivo',
        'Lee el archivo «{path}» y dime brevemente de qué trata.',
        'Lee los archivos {paths} y dime brevemente de qué trata cada uno.',
        'Solo se puede tomar un archivo de este equipo.',
        'No se abrió el selector de archivos.',
        '«»'],
    pl: ['Panel boczny Gloxi', 'Gloxi jest gotowy', 'Gloxi myśli', 'Gloxi odpowiada', 'Coś poszło nie tak',
        'Gloxi nie działa tutaj. Otwórz okno Gloxi.', 'Napisz do Gloxi…', 'Wyślij', 'Otwórz okno Gloxi',
        'Zamknij panel', 'Ty', 'W czym mogę pomóc?', 'Gloxi jest otwarty w innym panelu.', 'Gotowe', 'Odmówiono',
        'Nie udało się', 'Podejrzana treść: szczegóły w oknie Gloxi', 'Rozmowa z Gloxi',
        'Jestem Gloxi, asystent AI: moje odpowiedzi pisze model językowy i mogą zawierać błędy.',
        'Wybierz plik',
        'Przeczytaj plik „{path}” i powiedz krótko, o czym jest.',
        'Przeczytaj pliki {paths} i powiedz krótko, o czym jest każdy z nich.',
        'Można wziąć tylko plik z tego komputera.',
        'Okno wyboru pliku się nie otworzyło.',
        '„”'],
    de: ['Gloxi-Seitenleiste', 'Gloxi ist bereit', 'Gloxi denkt nach', 'Gloxi antwortet', 'Etwas ist schiefgelaufen',
        'Gloxi läuft hier nicht. Öffnen Sie das Gloxi-Fenster.', 'An Gloxi schreiben…', 'Senden',
        'Gloxi-Fenster öffnen', 'Seitenleiste schließen', 'Sie', 'Wie kann ich helfen?',
        'Gloxi ist in einer anderen Seitenleiste geöffnet.', 'Erledigt', 'Abgelehnt', 'Fehlgeschlagen',
        'Verdächtiger Inhalt: siehe Gloxi-Fenster', 'Gespräch mit Gloxi',
        'Ich bin Gloxi, ein KI-Assistent: Meine Antworten schreibt ein Sprachmodell, und sie können falsch sein.',
        'Datei auswählen',
        'Lies die Datei „{path}“ und sag mir kurz, worum es geht.',
        'Lies die Dateien {paths} und sag mir kurz, worum es in jeder geht.',
        'Nur eine Datei auf diesem Computer kann genommen werden.',
        'Die Dateiauswahl ließ sich nicht öffnen.',
        '„“'],
    fr: ['Panneau latéral de Gloxi', 'Gloxi est prêt', 'Gloxi réfléchit', 'Gloxi répond', 'Un problème est survenu',
        'Gloxi ne fonctionne pas ici. Ouvrez la fenêtre de Gloxi.', 'Écrire à Gloxi…', 'Envoyer',
        'Ouvrir la fenêtre de Gloxi', 'Fermer le panneau', 'Vous', 'Comment puis-je aider ?',
        'Gloxi est ouvert dans un autre panneau.', 'Fait', 'Refusé', 'Échec',
        'Contenu suspect : voir la fenêtre de Gloxi', 'Conversation avec Gloxi',
        'Je suis Gloxi, un assistant IA : mes réponses sont rédigées par un modèle de langage et peuvent être erronées.',
        'Choisir un fichier',
        'Lis le fichier «{path}» et dis-moi brièvement de quoi il parle.',
        'Lis les fichiers {paths} et dis-moi brièvement de quoi parle chacun.',
        'Seul un fichier de cet ordinateur peut être pris.',
        'Le sélecteur de fichiers ne s’est pas ouvert.',
        '«»'],
    it: ['Pannello laterale di Gloxi', 'Gloxi è pronto', 'Gloxi sta pensando', 'Gloxi sta rispondendo',
        'Qualcosa è andato storto', 'Gloxi non è in esecuzione qui. Apri la finestra di Gloxi.', 'Scrivi a Gloxi…',
        'Invia', 'Apri la finestra di Gloxi', 'Chiudi il pannello', 'Tu', 'Come posso aiutarti?',
        'Gloxi è aperto in un altro pannello.', 'Fatto', 'Negato', 'Non riuscito',
        'Contenuto sospetto: vedi la finestra di Gloxi', 'Conversazione con Gloxi',
        'Sono Gloxi, un assistente IA: le mie risposte sono scritte da un modello linguistico e possono essere sbagliate.',
        'Scegli un file',
        'Leggi il file «{path}» e dimmi in breve di cosa parla.',
        'Leggi i file {paths} e dimmi in breve di cosa parla ciascuno.',
        'Si può prendere solo un file di questo computer.',
        'Il selettore dei file non si è aperto.',
        '«»'],
    ro: ['Panoul lateral Gloxi', 'Gloxi este gata', 'Gloxi se gândește', 'Gloxi răspunde', 'Ceva nu a mers bine',
        'Gloxi nu rulează aici. Deschideți fereastra Gloxi.', 'Scrieți-i lui Gloxi…', 'Trimite',
        'Deschide fereastra Gloxi', 'Închide panoul', 'Dvs.', 'Cu ce vă pot ajuta?',
        'Gloxi este deschis în alt panou.', 'Gata', 'Refuzat', 'Nu a reușit',
        'Conținut suspect: vedeți fereastra Gloxi', 'Conversație cu Gloxi',
        'Sunt Gloxi, un asistent AI: răspunsurile mele sunt scrise de un model lingvistic și pot fi greșite.',
        'Alegeți un fișier',
        'Citește fișierul „{path}” și spune-mi pe scurt despre ce este.',
        'Citește fișierele {paths} și spune-mi pe scurt despre ce este fiecare.',
        'Se poate lua doar un fișier de pe acest calculator.',
        'Selectorul de fișiere nu s-a deschis.',
        '„”'],
    cs: ['Boční panel Gloxi', 'Gloxi je připraven', 'Gloxi přemýšlí', 'Gloxi odpovídá', 'Něco se pokazilo',
        'Gloxi zde neběží. Otevřete okno Gloxi.', 'Napište Gloxi…', 'Odeslat', 'Otevřít okno Gloxi',
        'Zavřít panel', 'Vy', 'S čím mohu pomoci?', 'Gloxi je otevřen v jiném panelu.', 'Hotovo', 'Zamítnuto',
        'Nezdařilo se', 'Podezřelý obsah: podrobnosti v okně Gloxi', 'Rozhovor s Gloxi',
        'Jsem Gloxi, asistent AI: mé odpovědi píše jazykový model a mohou být chybné.',
        'Vybrat soubor',
        'Přečti soubor „{path}“ a stručně mi řekni, o čem je.',
        'Přečti soubory {paths} a stručně mi řekni, o čem je každý z nich.',
        'Vzít lze jen soubor z tohoto počítače.',
        'Okno pro výběr souboru se neotevřelo.',
        '„“'],
    lt: ['Gloxi šoninis skydelis', 'Gloxi pasiruošęs', 'Gloxi galvoja', 'Gloxi atsako', 'Kažkas nepavyko',
        'Gloxi čia neveikia. Atverkite Gloxi langą.', 'Parašykite Gloxi…', 'Siųsti', 'Atverti Gloxi langą',
        'Uždaryti skydelį', 'Jūs', 'Kuo galiu padėti?', 'Gloxi atvertas kitame skydelyje.', 'Atlikta', 'Atmesta',
        'Nepavyko', 'Įtartinas turinys: žr. Gloxi langą', 'Pokalbis su Gloxi',
        'Esu Gloxi, dirbtinio intelekto asistentas: mano atsakymus rašo kalbos modelis, ir jie gali būti klaidingi.',
        'Pasirinkti failą',
        'Perskaityk failą „{path}“ ir trumpai pasakyk, apie ką jis.',
        'Perskaityk failus {paths} ir trumpai pasakyk, apie ką kiekvienas.',
        'Galima paimti tik šio kompiuterio failą.',
        'Failų parinkiklis neatsivėrė.',
        '„“'],
    ca: ['Plafó lateral de Gloxi', 'Gloxi està a punt', 'Gloxi està pensant', 'Gloxi està responent',
        'Alguna cosa ha anat malament', 'Gloxi no s’està executant aquí. Obre la finestra de Gloxi.',
        'Escriu a Gloxi…', 'Envia', 'Obre la finestra de Gloxi', 'Tanca el plafó', 'Tu', 'En què et puc ajudar?',
        'Gloxi està obert en un altre plafó.', 'Fet', 'Denegat', 'Ha fallat',
        'Contingut sospitós: mira la finestra de Gloxi', 'Conversa amb Gloxi',
        'Soc Gloxi, un assistent d\'IA: les meves respostes les escriu un model de llenguatge i poden ser errònies.',
        'Tria un fitxer',
        'Llegeix el fitxer «{path}» i digues-me breument de què tracta.',
        'Llegeix els fitxers {paths} i digues-me breument de què tracta cadascun.',
        'Només es pot agafar un fitxer d’aquest ordinador.',
        'El selector de fitxers no s’ha obert.',
        '«»'],
    'ca@valencia': ['Plafó lateral de Gloxi', 'Gloxi està a punt', 'Gloxi està pensant', 'Gloxi està responent',
        'Alguna cosa ha anat malament', 'Gloxi no s’està executant ací. Obre la finestra de Gloxi.',
        'Escriu a Gloxi…', 'Envia', 'Obre la finestra de Gloxi', 'Tanca el plafó', 'Tu', 'En què et puc ajudar?',
        'Gloxi està obert en un altre plafó.', 'Fet', 'Denegat', 'Ha fallat',
        'Contingut sospitós: mira la finestra de Gloxi', 'Conversa amb Gloxi',
        'Soc Gloxi, un assistent d\'IA: les meues respostes les escriu un model de llenguatge i poden ser errònies.',
        'Tria un fitxer',
        'Llig el fitxer «{path}» i digues-me breument de què tracta.',
        'Llig els fitxers {paths} i digues-me breument de què tracta cadascun.',
        'Només es pot agafar un fitxer d’este ordinador.',
        'El selector de fitxers no s’ha obert.',
        '«»'],
    gl: ['Panel lateral de Gloxi', 'Gloxi está listo', 'Gloxi está a pensar', 'Gloxi está a responder',
        'Algo saíu mal', 'Gloxi non se está a executar aquí. Abre a xanela de Gloxi.', 'Escríbelle a Gloxi…',
        'Enviar', 'Abrir a xanela de Gloxi', 'Pechar o panel', 'Ti', 'En que che podo axudar?',
        'Gloxi está aberto noutro panel.', 'Feito', 'Denegado', 'Fallou',
        'Contido sospeitoso: mira a xanela de Gloxi', 'Conversa con Gloxi',
        'Son Gloxi, un asistente de IA: as miñas respostas escríbeas un modelo de linguaxe e poden ser erróneas.',
        'Escoller un ficheiro',
        'Le o ficheiro «{path}» e dime brevemente de que trata.',
        'Le os ficheiros {paths} e dime brevemente de que trata cada un.',
        'Só se pode coller un ficheiro deste computador.',
        'Non se abriu o selector de ficheiros.',
        '«»'],
    eu: ['Gloxiren alboko panela', 'Gloxi prest dago', 'Gloxi pentsatzen ari da', 'Gloxi erantzuten ari da',
        'Zerbaitek huts egin du', 'Gloxi ez dabil hemen. Ireki Gloxiren leihoa.', 'Idatzi Gloxiri…', 'Bidali',
        'Ireki Gloxiren leihoa', 'Itxi panela', 'Zu', 'Zertan lagun zaitzaket?',
        'Gloxi beste panel batean irekita dago.', 'Eginda', 'Ukatuta', 'Huts egin du',
        'Eduki susmagarria: ikusi Gloxiren leihoa', 'Elkarrizketa Gloxirekin',
        'Gloxi naiz, AA laguntzailea: hizkuntza-eredu batek idazten ditu nire erantzunak, eta okerrak izan daitezke.',
        'Aukeratu fitxategi bat',
        'Irakurri «{path}» fitxategia eta esan laburki zertaz den.',
        'Irakurri {paths} fitxategiak eta esan laburki bakoitza zertaz den.',
        'Ordenagailu honetako fitxategiak bakarrik har daitezke.',
        'Fitxategi-hautatzailea ez da ireki.',
        '«»'],
    pt: ['Painel lateral do Gloxi', 'O Gloxi está pronto', 'O Gloxi está a pensar', 'O Gloxi está a responder',
        'Algo correu mal', 'O Gloxi não está a ser executado aqui. Abra a janela do Gloxi.', 'Escreva ao Gloxi…',
        'Enviar', 'Abrir a janela do Gloxi', 'Fechar o painel', 'Você', 'Em que posso ajudar?',
        'O Gloxi está aberto noutro painel.', 'Feito', 'Recusado', 'Falhou',
        'Conteúdo suspeito: veja a janela do Gloxi', 'Conversa com o Gloxi',
        'Sou o Gloxi, um assistente de IA: as minhas respostas são escritas por um modelo de linguagem e podem estar erradas.',
        'Escolher um ficheiro',
        'Lê o ficheiro «{path}» e diz-me brevemente de que trata.',
        'Lê os ficheiros {paths} e diz-me brevemente de que trata cada um.',
        'Só se pode usar um ficheiro deste computador.',
        'O seletor de ficheiros não abriu.',
        '«»'],
};

export const LANGUAGES = Object.keys(TEXT);

function languageOf(languageNames) {
    for (const name of languageNames ?? []) {
        const code = languageCode(name);
        if (TEXT[code])
            return code;
    }
    return 'en';
}

// languageNames: GLib.get_language_names(), most wanted first.
export function panelText(languageNames) {
    const values = TEXT[languageOf(languageNames)];
    return Object.fromEntries(KEYS.map((key, i) => [key, values[i]]));
}

export function checkTables() {
    return LANGUAGES.filter(code => TEXT[code].length !== KEYS.length);
}

/** What screen readers and the state line say for the owl's state. */
export function stateText(t, state) {
    return {idle: t.ready, thinking: t.thinking, answering: t.answering, error: t.error, offline: t.offline}[state] ??
        t.ready;
}
