// SPDX-License-Identifier: GPL-3.0-or-later
//
// One notification after an automatic rollback (milestone V2).
//
// When an update fails its boot health check, health-checker goes back to
// a snapshot that worked, and vilna-health-last-working (vilna-branding)
// leaves a note in /var/lib/misc/vilna-auto-rollback:
//
//   failed=<snapshot that failed>
//   restored=<snapshot booted instead, or empty>
//   time=<seconds since 1970>
//
// After the next login the Shell tells the person once, so that a rollback
// is not silent. Each person sees it once per failed snapshot (the setting
// rollback-noticed), and an old note is not shown to someone who logs in
// weeks later. Pure logic, no GNOME imports, so that node can test it.

export const NOTE_PATH = '/var/lib/misc/vilna-auto-rollback';
// Older notes are history, not news.
export const MAX_AGE_SECONDS = 14 * 24 * 3600;
// The note is three short lines; anything longer is not ours.
const MAX_NOTE_LENGTH = 4096;

// vilna-boot-retry (vilna-branding) leaves this one when an update whose boot
// tries ran out before it was ever checked gets them back:
//
//   retried=<snapshot>
//   time=<seconds since 1970>
export const RETRY_NOTE_PATH = '/var/lib/misc/vilna-boot-retry';

export function parseRetryNote(text) {
    if (typeof text !== 'string' || text.length > MAX_NOTE_LENGTH)
        return null;
    const m = /^retried=([0-9]+)\ntime=([0-9]+)\n?$/.exec(text);
    return m ? {retried: m[1], time: Number(m[2])} : null;
}

// text: the file's contents. Returns {failed, restored, time} or null.
export function parseNote(text) {
    if (typeof text !== 'string' || text.length > MAX_NOTE_LENGTH)
        return null;
    const fields = {};
    for (const line of text.split('\n')) {
        const m = /^(failed|restored|time)=([0-9]*)$/.exec(line.trim());
        if (m)
            fields[m[1]] = m[2];
    }
    if (!fields.failed || !fields.time)
        return null;
    return {
        failed: fields.failed,
        restored: fields.restored || null,
        time: Number(fields.time),
    };
}

// note: from parseNote; shown: the setting rollback-noticed; now: seconds.
export function shouldShow(note, shown, now) {
    if (!note || (note.failed ?? note.retried) === shown)
        return false;
    const age = now - note.time;
    // A clock before the note (a wrong RTC) still shows it.
    return age <= MAX_AGE_SECONDS;
}

// The words, in the ten languages of Vilna (ADR 0009).
// The table's key for a GLib language name: "uk_UA.UTF-8" → "uk", and
// Valencian, "ca_ES.UTF-8@valencia" → "ca@valencia" (ADR 0009).
function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

const TEXT = {
    en: ['Update undone', 'The last update did not start properly, so Vilna went back to a state that worked before. Your files were not changed.'],
    uk: ['Оновлення скасовано', 'Останнє оновлення не запустилося як слід, тому Вільна повернулася до стану, який працював раніше. Ваші файли не змінено.'],
    es: ['Actualización deshecha', 'La última actualización no arrancó bien, así que Vilna volvió a un estado que funcionaba antes. Tus archivos no se han modificado.'],
    pl: ['Aktualizacja cofnięta', 'Ostatnia aktualizacja nie uruchomiła się poprawnie, więc Vilna wróciła do stanu, który wcześniej działał. Twoje pliki nie zostały zmienione.'],
    de: ['Update zurückgenommen', 'Das letzte Update ist nicht richtig gestartet, daher ist Vilna zu einem Zustand zurückgekehrt, der vorher funktioniert hat. Ihre Dateien wurden nicht verändert.'],
    fr: ['Mise à jour annulée', 'La dernière mise à jour n’a pas démarré correctement, Vilna est donc revenu à un état qui fonctionnait avant. Vos fichiers n’ont pas été modifiés.'],
    it: ['Aggiornamento annullato', 'L’ultimo aggiornamento non si è avviato correttamente, quindi Vilna è tornata a uno stato che prima funzionava. I file non sono stati modificati.'],
    ro: ['Actualizare anulată', 'Ultima actualizare nu a pornit corect, așa că Vilna a revenit la o stare care funcționa înainte. Fișierele nu au fost modificate.'],
    cs: ['Aktualizace vrácena', 'Poslední aktualizace se nespustila správně, proto se Vilna vrátila do stavu, který dříve fungoval. Vaše soubory se nezměnily.'],
    lt: ['Atnaujinimas atšauktas', 'Paskutinis atnaujinimas tinkamai nepasileido, todėl Vilna grįžo į anksčiau veikusią būseną. Jūsų failai nepakeisti.'],
    ca: ['Actualització desfeta',
        'L’última actualització no s’ha iniciat bé, així que Vilna ha tornat a un estat que funcionava abans. Els teus fitxers no s’han modificat.'],
    'ca@valencia': ['Actualització desfeta',
        'L’última actualització no s’ha iniciat bé, així que Vilna ha tornat a un estat que funcionava abans. Els teus fitxers no s’han modificat.'],
    gl: ['Actualización desfeita',
        'A última actualización non arrincou ben, así que Vilna volveu a un estado que funcionaba antes. Os teus ficheiros non se modificaron.'],
    eu: ['Eguneratzea desegin da',
        'Azken eguneratzea ez da ondo abiarazi; beraz, Vilna lehen funtzionatzen zuen egoera batera itzuli da. Zure fitxategiak ez dira aldatu.'],
    pt: ['Atualização anulada',
        'A última atualização não arrancou corretamente, por isso o Vilna voltou a um estado que funcionava antes. Os seus ficheiros não foram alterados.'],
};

export const LANGUAGES = Object.keys(TEXT);

// languageNames: GLib.get_language_names(), most wanted first.
export function noticeText(languageNames, table = TEXT) {
    for (const name of languageNames ?? []) {
        const code = languageCode(name);
        if (table[code]) {
            const [title, body] = table[code];
            return {title, body};
        }
    }
    const [title, body] = table.en;
    return {title, body};
}

const RETRY_TEXT = {
    en: ['The update gets another try', 'Several starts in a row were cut off before the new update could be checked. Vilna will try it again at the next restart.'],
    uk: ['Ще одна спроба оновлення', 'Кілька запусків поспіль перервалися ще до перевірки нового оновлення. Після наступного перезапуску Вільна спробує його знову.'],
    es: ['La actualización tendrá otra oportunidad', 'Varios arranques seguidos se interrumpieron antes de poder comprobar la nueva actualización. Vilna la probará de nuevo en el próximo reinicio.'],
    pl: ['Aktualizacja dostanie jeszcze jedną szansę', 'Kilka uruchomień z rzędu zostało przerwanych, zanim udało się sprawdzić nową aktualizację. Vilna spróbuje jej ponownie przy następnym uruchomieniu.'],
    de: ['Das Update bekommt einen neuen Versuch', 'Mehrere Starts hintereinander wurden abgebrochen, bevor das neue Update geprüft werden konnte. Vilna versucht es beim nächsten Neustart noch einmal.'],
    fr: ['Nouvel essai pour la mise à jour', 'Plusieurs démarrages de suite ont été interrompus avant que la nouvelle mise à jour puisse être vérifiée. Vilna la réessaiera au prochain redémarrage.'],
    it: ['Un altro tentativo per l’aggiornamento', 'Diversi avvii di seguito si sono interrotti prima che il nuovo aggiornamento potesse essere controllato. Vilna lo riproverà al prossimo riavvio.'],
    ro: ['Actualizarea mai primește o încercare', 'Mai multe porniri la rând au fost întrerupte înainte ca noua actualizare să poată fi verificată. Vilna o va încerca din nou la următoarea repornire.'],
    cs: ['Aktualizace dostane další pokus', 'Několik spuštění za sebou bylo přerušeno dřív, než šlo novou aktualizaci zkontrolovat. Vilna ji zkusí znovu při příštím restartu.'],
    lt: ['Atnaujinimas bus bandomas dar kartą', 'Keli paleidimai iš eilės nutrūko anksčiau, nei buvo galima patikrinti naują atnaujinimą. Vilna jį vėl išbandys per kitą paleidimą iš naujo.'],
    ca: ['L’actualització tindrà un altre intent',
        'Diverses arrencades seguides s’han interromput abans que es pogués comprovar la nova actualització. Vilna la tornarà a provar en el pròxim reinici.'],
    'ca@valencia': ['L’actualització tindrà un altre intent',
        'Diverses arrancades seguides s’han interromput abans que es poguera comprovar la nova actualització. Vilna la tornarà a provar en el pròxim reinici.'],
    gl: ['A actualización terá outra oportunidade',
        'Varios arranques seguidos interrompéronse antes de poder comprobar a nova actualización. Vilna probaraa de novo no próximo reinicio.'],
    eu: ['Eguneratzeak beste saiakera bat izango du',
        'Hainbat abiarazte jarraian eten dira eguneratze berria egiaztatu aurretik. Vilnak berriro probatuko du hurrengo berrabiaraztean.'],
    pt: ['A atualização terá outra tentativa',
        'Vários arranques seguidos foram interrompidos antes de ser possível verificar a nova atualização. O Vilna vai tentá-la de novo no próximo reinício.'],
};

export function retryText(languageNames) {
    return noticeText(languageNames, RETRY_TEXT);
}
