// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The "Комп'ютер" card: its words in the 15 languages of Vilna, the
// number formats and the rows (name, value, a line under it, a mark) built
// from a reading of lib/hwStats.js. No GNOME in here, so that node tests it.
// The translations were written by Claude without a native speaker (as in
// lib/widgets.js) and are checked by checkHwTables().

import {INDICATORS} from './hwStats.js';
import {LANGUAGES, languageOf} from './widgets.js';

const KEYS = [
    'title', 'askGloxi', 'askText', 'attention', 'cpu', 'mem', 'disk', 'net', 'gpu', 'npu', 'battery', 'temp',
    'unavailable', 'present', 'available', 'read', 'write', 'memory', 'charging', 'discharging', 'full', 'of',
    'diskFull', 'memLow', 'memSlow', 'swapBusy', 'batWorn', 'batLow', 'hot',
    'indicators', 'indicatorsHint', 'cardName', 'openApp',
];

// key order of the rows below: KEYS, then units: [B, KB, MB, GB, TB], '/s', MHz, GHz.
const TEXT = {
    en: ["Computer", 'Ask Gloxi', "What is wrong with my computer?", 'Attention', 'Processor', 'Memory', 'Disk', 'Network',
        'Graphics', 'NPU', 'Battery', 'Temperature', 'load unavailable', 'present', 'available', 'read', 'write', 'memory',
        'charging', 'discharging', 'full', 'of', 'Disk almost full', 'Little free memory', 'Short of memory, the computer is slow',
        'Memory overflowing to disk', 'Battery worn', 'Battery almost empty', 'Too hot',
        'Indicators', 'Choose what the card shows. An indicator that is off is not read at all.', 'Computer', 'Open the full monitor',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    uk: ["Комп'ютер", 'Запитати Gloxi', "Що не так з моїм комп'ютером?", 'Увага', 'Процесор', "Пам'ять", 'Диск', 'Мережа',
        'Відео', 'NPU', 'Батарея', 'Температура', 'навантаження недоступне', 'є', 'доступно', 'читання', 'запис', "пам'ять",
        'заряджається', 'розряджається', 'заряджена', 'з', 'Диск майже повний', "Мало вільної пам'яті", "Пам'яті бракує, комп'ютер гальмує",
        "Пам'ять переповнена, дані йдуть на диск", 'Батарея зношена', 'Батарея майже розряджена', 'Забагато тепла',
        'Індикатори', 'Оберіть, що показує картка. Вимкнений індикатор не опитується взагалі.', "Комп'ютер", 'Відкрити повний монітор',
        ['Б', 'КБ', 'МБ', 'ГБ', 'ТБ'], '/с', 'МГц', 'ГГц'],
    es: ['Ordenador', 'Preguntar a Gloxi', '¿Qué le pasa a mi ordenador?', 'Atención', 'Procesador', 'Memoria', 'Disco', 'Red',
        'Gráficos', 'NPU', 'Batería', 'Temperatura', 'carga no disponible', 'presente', 'disponible', 'lectura', 'escritura', 'memoria',
        'cargando', 'descargando', 'llena', 'de', 'Disco casi lleno', 'Poca memoria libre', 'Falta memoria, el ordenador va lento',
        'La memoria desborda al disco', 'Batería desgastada', 'Batería casi vacía', 'Demasiado calor',
        'Indicadores', 'Elige qué muestra la tarjeta. Un indicador apagado no se lee en absoluto.', 'Ordenador', 'Abrir el monitor completo',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    pl: ['Komputer', 'Zapytaj Gloxi', 'Co jest nie tak z moim komputerem?', 'Uwaga', 'Procesor', 'Pamięć', 'Dysk', 'Sieć',
        'Grafika', 'NPU', 'Bateria', 'Temperatura', 'obciążenie niedostępne', 'jest', 'dostępne', 'odczyt', 'zapis', 'pamięć',
        'ładowanie', 'rozładowywanie', 'naładowana', 'z', 'Dysk prawie pełny', 'Mało wolnej pamięci', 'Brakuje pamięci, komputer zwalnia',
        'Pamięć przepełnia się na dysk', 'Bateria zużyta', 'Bateria prawie pusta', 'Za gorąco',
        'Wskaźniki', 'Wybierz, co pokazuje karta. Wyłączony wskaźnik nie jest w ogóle odczytywany.', 'Komputer', 'Otwórz pełny monitor',
        ['B', 'kB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    de: ['Computer', 'Gloxi fragen', 'Was ist mit meinem Computer los?', 'Achtung', 'Prozessor', 'Speicher', 'Festplatte', 'Netzwerk',
        'Grafik', 'NPU', 'Akku', 'Temperatur', 'Auslastung nicht verfügbar', 'vorhanden', 'verfügbar', 'Lesen', 'Schreiben', 'Speicher',
        'lädt', 'entlädt', 'voll', 'von', 'Festplatte fast voll', 'Wenig freier Speicher', 'Speicher knapp, der Computer ist langsam',
        'Speicher läuft auf die Festplatte über', 'Akku verschlissen', 'Akku fast leer', 'Zu heiß',
        'Anzeigen', 'Wähle, was die Karte zeigt. Eine ausgeschaltete Anzeige wird gar nicht gelesen.', 'Computer', 'Vollständigen Monitor öffnen',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    fr: ['Ordinateur', 'Demander à Gloxi', 'Qu’est-ce qui ne va pas avec mon ordinateur ?', 'Attention', 'Processeur', 'Mémoire', 'Disque', 'Réseau',
        'Graphique', 'NPU', 'Batterie', 'Température', 'charge indisponible', 'présent', 'disponible', 'lecture', 'écriture', 'mémoire',
        'en charge', 'en décharge', 'pleine', 'sur', 'Disque presque plein', 'Peu de mémoire libre', 'Manque de mémoire, l’ordinateur est lent',
        'La mémoire déborde sur le disque', 'Batterie usée', 'Batterie presque vide', 'Trop chaud',
        'Indicateurs', 'Choisissez ce que la carte affiche. Un indicateur désactivé n’est pas lu du tout.', 'Ordinateur', 'Ouvrir le moniteur complet',
        ['o', 'Ko', 'Mo', 'Go', 'To'], '/s', 'MHz', 'GHz'],
    it: ['Computer', 'Chiedi a Gloxi', 'Cosa non va nel mio computer?', 'Attenzione', 'Processore', 'Memoria', 'Disco', 'Rete',
        'Grafica', 'NPU', 'Batteria', 'Temperatura', 'carico non disponibile', 'presente', 'disponibile', 'lettura', 'scrittura', 'memoria',
        'in carica', 'in scarica', 'piena', 'su', 'Disco quasi pieno', 'Poca memoria libera', 'Poca memoria, il computer è lento',
        'La memoria trabocca sul disco', 'Batteria usurata', 'Batteria quasi scarica', 'Troppo caldo',
        'Indicatori', 'Scegli cosa mostra la scheda. Un indicatore spento non viene letto affatto.', 'Computer', 'Apri il monitor completo',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    ro: ['Calculator', 'Întreabă Gloxi', 'Ce are calculatorul meu?', 'Atenție', 'Procesor', 'Memorie', 'Disc', 'Rețea',
        'Grafică', 'NPU', 'Baterie', 'Temperatură', 'încărcare indisponibilă', 'prezent', 'disponibil', 'citire', 'scriere', 'memorie',
        'se încarcă', 'se descarcă', 'plină', 'din', 'Disc aproape plin', 'Memorie liberă puțină', 'Lipsește memorie, calculatorul e lent',
        'Memoria se revarsă pe disc', 'Baterie uzată', 'Baterie aproape goală', 'Prea cald',
        'Indicatori', 'Alege ce arată cardul. Un indicator oprit nu este citit deloc.', 'Calculator', 'Deschide monitorul complet',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    cs: ['Počítač', 'Zeptat se Gloxi', 'Co je s mým počítačem?', 'Pozor', 'Procesor', 'Paměť', 'Disk', 'Síť',
        'Grafika', 'NPU', 'Baterie', 'Teplota', 'zatížení není k dispozici', 'je', 'dostupné', 'čtení', 'zápis', 'paměť',
        'nabíjí se', 'vybíjí se', 'plná', 'z', 'Disk je skoro plný', 'Málo volné paměti', 'Chybí paměť, počítač zpomaluje',
        'Paměť přetéká na disk', 'Baterie je opotřebená', 'Baterie je skoro vybitá', 'Příliš horko',
        'Ukazatele', 'Vyberte, co karta ukazuje. Vypnutý ukazatel se vůbec nečte.', 'Počítač', 'Otevřít úplný monitor',
        ['B', 'kB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    lt: ['Kompiuteris', 'Paklausti Gloxi', 'Kas negerai su mano kompiuteriu?', 'Dėmesio', 'Procesorius', 'Atmintis', 'Diskas', 'Tinklas',
        'Vaizdas', 'NPU', 'Baterija', 'Temperatūra', 'apkrova nepasiekiama', 'yra', 'laisva', 'skaitymas', 'rašymas', 'atmintis',
        'kraunasi', 'senka', 'pilna', 'iš', 'Diskas beveik pilnas', 'Mažai laisvos atminties', 'Trūksta atminties, kompiuteris lėtas',
        'Atmintis persipildo į diską', 'Baterija nusidėvėjusi', 'Baterija beveik tuščia', 'Per karšta',
        'Rodikliai', 'Pasirinkite, ką rodo kortelė. Išjungtas rodiklis visai neskaitomas.', 'Kompiuteris', 'Atidaryti pilną monitorių',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    ca: ['Ordinador', 'Pregunta a Gloxi', 'Què li passa al meu ordinador?', 'Atenció', 'Processador', 'Memòria', 'Disc', 'Xarxa',
        'Gràfics', 'NPU', 'Bateria', 'Temperatura', 'càrrega no disponible', 'present', 'disponible', 'lectura', 'escriptura', 'memòria',
        'carregant', 'descarregant', 'plena', 'de', 'Disc gairebé ple', 'Poca memòria lliure', 'Falta memòria, l’ordinador va lent',
        'La memòria desborda al disc', 'Bateria desgastada', 'Bateria gairebé buida', 'Massa calor',
        'Indicadors', 'Tria què mostra la targeta. Un indicador apagat no es llegeix gens.', 'Ordinador', 'Obre el monitor complet',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    'ca@valencia': ['Ordinador', 'Pregunta a Gloxi', 'Què li passa al meu ordinador?', 'Atenció', 'Processador', 'Memòria', 'Disc', 'Xarxa',
        'Gràfics', 'NPU', 'Bateria', 'Temperatura', 'càrrega no disponible', 'present', 'disponible', 'lectura', 'escriptura', 'memòria',
        'carregant', 'descarregant', 'plena', 'de', 'Disc quasi ple', 'Poca memòria lliure', 'Falta memòria, l’ordinador va lent',
        'La memòria desborda cap al disc', 'Bateria gastada', 'Bateria quasi buida', 'Massa calor',
        'Indicadors', 'Tria què mostra la targeta. Un indicador apagat no es llig gens.', 'Ordinador', 'Obri el monitor complet',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    gl: ['Ordenador', 'Preguntarlle a Gloxi', 'Que lle pasa ao meu ordenador?', 'Atención', 'Procesador', 'Memoria', 'Disco', 'Rede',
        'Gráficos', 'NPU', 'Batería', 'Temperatura', 'carga non dispoñible', 'presente', 'dispoñible', 'lectura', 'escritura', 'memoria',
        'cargando', 'descargando', 'chea', 'de', 'Disco case cheo', 'Pouca memoria libre', 'Falta memoria, o ordenador vai lento',
        'A memoria desborda ao disco', 'Batería desgastada', 'Batería case baleira', 'Demasiada calor',
        'Indicadores', 'Escolle o que mostra a tarxeta. Un indicador apagado non se le en absoluto.', 'Ordenador', 'Abrir o monitor completo',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    eu: ['Ordenagailua', 'Galdetu Gloxiri', 'Zer gertatzen zaio nire ordenagailuari?', 'Kontuz', 'Prozesadorea', 'Memoria', 'Diskoa', 'Sarea',
        'Grafikoak', 'NPU', 'Bateria', 'Tenperatura', 'karga ez dago eskuragarri', 'badago', 'erabilgarri', 'irakurketa', 'idazketa', 'memoria',
        'kargatzen', 'deskargatzen', 'beteta', '/', 'Diskoa ia beteta', 'Memoria libre gutxi', 'Memoria falta da, ordenagailua motel dabil',
        'Memoria diskora gainezka ari da', 'Bateria higatuta', 'Bateria ia hutsik', 'Beroegi',
        'Adierazleak', 'Aukeratu txartelak zer erakusten duen. Itzalitako adierazlea ez da batere irakurtzen.', 'Ordenagailua', 'Ireki monitore osoa',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
    pt: ['Computador', 'Perguntar ao Gloxi', 'O que se passa com o meu computador?', 'Atenção', 'Processador', 'Memória', 'Disco', 'Rede',
        'Gráficos', 'NPU', 'Bateria', 'Temperatura', 'carga indisponível', 'presente', 'disponível', 'leitura', 'escrita', 'memória',
        'a carregar', 'a descarregar', 'cheia', 'de', 'Disco quase cheio', 'Pouca memória livre', 'Falta memória, o computador está lento',
        'A memória transborda para o disco', 'Bateria gasta', 'Bateria quase vazia', 'Demasiado quente',
        'Indicadores', 'Escolha o que o cartão mostra. Um indicador desligado não é lido de todo.', 'Computador', 'Abrir o monitor completo',
        ['B', 'KB', 'MB', 'GB', 'TB'], '/s', 'MHz', 'GHz'],
};

export const HW_LANGUAGES = Object.keys(TEXT);

// KEYS, then the four unit entries.
const WIDTH = KEYS.length + 4;

export function hwText(languageNames) {
    const code = languageOf(languageNames);
    const v = TEXT[code] ?? TEXT.en;
    const t = Object.fromEntries(KEYS.map((key, i) => [key, v[i]]));
    const [bytes, perSecond, mhz, ghz] = v.slice(KEYS.length);
    return {...t, bytes, perSecond, mhz, ghz, code};
}

// Languages whose table is not complete (empty when all is well).
export function checkHwTables() {
    const bad = LANGUAGES.filter(code => !TEXT[code] || TEXT[code].length !== WIDTH);
    for (const code of HW_LANGUAGES) {
        if (TEXT[code].length !== WIDTH && !bad.includes(code))
            bad.push(code);
        if (TEXT[code].slice(0, KEYS.length).some(s => typeof s !== 'string' || !s))
            bad.push(code);
    }
    return [...new Set(bad)];
}

// Numbers in the person's language: decimal comma where it is used.
export function numberFormat(code) {
    const locale = code === 'ca@valencia' ? 'ca' : code;
    try {
        return new Intl.NumberFormat(locale, {maximumFractionDigits: 1});
    } catch {
        return new Intl.NumberFormat('en', {maximumFractionDigits: 1});
    }
}

export function bytesText(n, t, nf = numberFormat(t.code)) {
    if (n === null || n === undefined)
        return '—';
    let v = n;
    let i = 0;
    while (v >= 1000 && i < t.bytes.length - 1) {
        v /= 1024;
        i++;
    }
    // One decimal below 10, none above, so that the width of a row stays put.
    const f = v >= 10 || i === 0 ? new Intl.NumberFormat(nf.resolvedOptions().locale, {maximumFractionDigits: 0}) : nf;
    return `${f.format(v)} ${t.bytes[i]}`;
}

export const rateText = (n, t, nf) => (n === null || n === undefined ? '—' : `${bytesText(n, t, nf)}${t.perSecond}`);

export function freqText(mhz, t, nf = numberFormat(t.code)) {
    if (mhz === null || mhz === undefined)
        return null;
    return mhz >= 1000 ? `${nf.format(mhz / 1000)} ${t.ghz}` : `${Math.round(mhz)} ${t.mhz}`;
}

const percent = n => `${Math.round(n)} %`;

// The rows of the card, in order, for the indicators in `on` that have
// something to show. level 'warn' marks a row with a problem (the card adds
// a "!" and the words, so colour is never the only signal).
// value: the big text; sub: the muted line under the name; fraction: 0..1
// for a bar, or null.
export function rowsFor(sample, t, on = INDICATORS, problems = []) {
    const nf = numberFormat(t.code);
    const warn = id => problems.some(p => p.id === id);
    const rows = [];
    const has = id => on.includes(id);

    if (has('cpu') && sample.cpu) {
        const c = sample.cpu;
        const temp = has('temp') && sample.temp?.celsius != null ? `${sample.temp.celsius} °C` : null;
        rows.push({
            id: 'cpu', name: t.cpu, value: c.percent === null ? '—' : percent(c.percent),
            sub: [freqText(c.freqMhz, t, nf), temp].filter(Boolean).join(' · '), level: warn('temp') ? 'warn' : 'ok',
            fraction: c.percent === null ? null : c.percent / 100,
        });
    }
    if (has('mem') && sample.mem) {
        const m = sample.mem;
        rows.push({
            id: 'mem', name: t.mem, value: `${bytesText(m.used, t, nf)} ${t.of} ${bytesText(m.total, t, nf)}`,
            sub: `${t.available} ${bytesText(m.available, t, nf)}`, level: warn('mem') ? 'warn' : 'ok', fraction: m.used / m.total,
        });
    }
    if (has('disk') && sample.disk && sample.disk.total) {
        const d = sample.disk;
        rows.push({
            id: 'disk', name: t.disk, value: `${bytesText(d.used, t, nf)} ${t.of} ${bytesText(d.total, t, nf)}`,
            sub: d.readBps === null ? '' : `${t.read} ${rateText(d.readBps, t, nf)} · ${t.write} ${rateText(d.writeBps, t, nf)}`,
            level: warn('disk') ? 'warn' : 'ok', fraction: d.used / d.total,
        });
    }
    if (has('net') && sample.net?.present) {
        const n = sample.net;
        rows.push({
            id: 'net', name: t.net, value: `↓ ${rateText(n.rxBps, t, nf)}`, sub: `↑ ${rateText(n.txBps, t, nf)}`, level: 'ok',
            fraction: null,
        });
    }
    if (has('gpu') && sample.gpu) {
        const g = sample.gpu;
        // Where the load is not given, the clock speed stands in and the
        // row says so, instead of a line that looks like "idle".
        rows.push({
            id: 'gpu', name: t.gpu, value: g.percent !== null ? percent(g.percent) : (freqText(g.freqMhz, t, nf) ?? t.present),
            sub: g.percent !== null ? (freqText(g.freqMhz, t, nf) ?? '') : t.unavailable, level: 'ok',
            fraction: g.percent === null ? null : g.percent / 100,
        });
    }
    if (has('npu') && sample.npu) {
        const n = sample.npu;
        rows.push({
            id: 'npu', name: t.npu, value: n.percent !== null ? percent(n.percent) : t.present,
            sub: n.memoryBytes !== null ? `${t.memory} ${bytesText(n.memoryBytes, t, nf)}` : (n.percent === null ? t.unavailable : ''),
            level: 'ok', fraction: n.percent === null ? null : n.percent / 100,
        });
    }
    if (has('battery') && sample.battery) {
        const b = sample.battery;
        const state = {charging: t.charging, discharging: t.discharging, full: t.full}[b.status] ?? '';
        rows.push({
            id: 'battery', name: t.battery, value: b.percent === null ? '—' : percent(b.percent), sub: state,
            level: warn('battery') ? 'warn' : 'ok', fraction: b.percent === null ? null : b.percent / 100,
        });
    }
    return rows;
}

const KIND_WORDS = {
    disk_almost_full: 'diskFull', memory_low: 'memLow', slow_for_memory: 'memSlow', swap_busy: 'swapBusy',
    battery_worn: 'batWorn', battery_low: 'batLow', too_hot: 'hot',
};

// One line for the "Attention" strip: the words of every problem.
export function attentionText(problems, t) {
    const words = [...new Set(problems.map(p => t[KIND_WORDS[p.kind]]).filter(Boolean))];
    return words.length ? words.join('. ') : '';
}
