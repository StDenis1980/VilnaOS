// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The usual words of a MeteoAlarm warning, translated from a table
// (pure logic, no GNOME imports, so that node can test it). A small model
// turned «Moderate rain warning. Litoral norte de Valencia» into «Середній
// дощовий наголос. Північний літорал Валентини» (Denys, 5–6.12.2026), so the
// headlines of the common form «[severity] [event] warning. [zone]» do not
// go to the model: the severity, the event and the zone are looked up.
// What the table does not know it leaves to the caller (null, the model
// asks), and a zone it does not know stays as the service wrote it.
// Only Ukrainian so far; a language is a table below. Wrong grammar would
// be worse than the model, so a table is added only by someone who speaks
// the language.

// The service's English words: the event -> its key; the severity (CAP).
const EVENTS = {
    rain: 'rain', 'heavy rain': 'rain', wind: 'wind', 'strong wind': 'wind', thunderstorm: 'storm',
    thunderstorms: 'storm', storm: 'storm', storms: 'storm', snow: 'snow', 'snow fall': 'snow',
    snowfall: 'snow', fog: 'fog', hail: 'hail',
};
const SEVERITIES = ['minor', 'moderate', 'severe', 'extreme'];

// Spanish zone words. A zone is «[litoral] [direction] de [place]».
const DIRECTIONS = {
    norte: 'north', sur: 'south', este: 'east', oeste: 'west', noroeste: 'northwest', noreste: 'northeast',
    suroeste: 'southwest', sureste: 'southeast', centro: 'centre', interior: 'interior',
};

const TABLES = {
    uk: {
        // «Попередження про …»: the event in the accusative, with the gender
        // that the severity adjective follows (m, f).
        warning: 'Попередження',
        about: 'про',
        events: {
            rain: ['m', 'дощ'], wind: ['m', 'вітер'], storm: ['f', 'грозу'], snow: ['m', 'сніг'],
            fog: ['m', 'туман'], hail: ['m', 'град'],
        },
        severities: {
            minor: {m: 'незначний', f: 'незначну'},
            moderate: {m: 'помірний', f: 'помірну'},
            severe: {m: 'сильний', f: 'сильну'},
            extreme: {m: 'надзвичайно сильний', f: 'надзвичайно сильну'},
        },
        // The zone: a direction as the adjective of «узбережжя» (neuter) and
        // as a noun («північ»); «interior» as «внутрішні райони».
        coast: 'узбережжя',
        inland: 'внутрішні райони',
        directionAdjective: {
            north: 'Північне', south: 'Південне', east: 'Східне', west: 'Західне', northwest: 'Північно-західне',
            northeast: 'Північно-східне', southwest: 'Південно-західне', southeast: 'Південно-східне',
        },
        directionNoun: {
            north: 'північ', south: 'південь', east: 'схід', west: 'захід', northwest: 'північний захід',
            northeast: 'північний схід', southwest: 'південний захід', southeast: 'південний схід',
            centre: 'центр',
        },
        // Place: [nominative, genitive].
        places: {
            valencia: ['Валенсія', 'Валенсії'], castellon: ['Кастельйон', 'Кастельйону'],
            alicante: ['Аліканте', 'Аліканте'], murcia: ['Мурсія', 'Мурсії'], barcelona: ['Барселона', 'Барселони'],
            girona: ['Жирона', 'Жирони'], tarragona: ['Таррагона', 'Таррагони'], lleida: ['Льєйда', 'Льєйди'],
            madrid: ['Мадрид', 'Мадрида'], sevilla: ['Севілья', 'Севільї'], malaga: ['Малага', 'Малаги'],
            almeria: ['Альмерія', 'Альмерії'], cadiz: ['Кадіс', 'Кадіса'], huelva: ['Уельва', 'Уельви'],
            granada: ['Гранада', 'Гранади'], cordoba: ['Кордова', 'Кордови'], jaen: ['Хаен', 'Хаена'],
            mallorca: ['Мальорка', 'Мальорки'], menorca: ['Менорка', 'Менорки'], ibiza: ['Ібіца', 'Ібіци'],
            cantabria: ['Кантабрія', 'Кантабрії'], asturias: ['Астурія', 'Астурії'], galicia: ['Галісія', 'Галісії'],
            navarra: ['Наварра', 'Наварри'], zaragoza: ['Сарагоса', 'Сарагоси'], huesca: ['Уеска', 'Уески'],
            teruel: ['Теруель', 'Теруеля'], badajoz: ['Бадахос', 'Бадахоса'], caceres: ['Касерес', 'Касереса'],
            toledo: ['Толедо', 'Толедо'], sagunto: ['Сагунто', 'Сагунто'],
        },
    },
};

export const WORD_LANGUAGES = Object.keys(TABLES);

// A key for a place or a direction: lower case, without accents.
function plain(text) {
    return String(text ?? '').normalize('NFD').replace(/[̀-ͯ]/g, '').toLowerCase().trim();
}

// The zone in the language of the table, or the zone unchanged when a word of
// it is not known.
export function translateZone(zone, language) {
    const t = TABLES[language];
    const text = String(zone ?? '').trim();
    if (!t || !text)
        return text;
    const words = plain(text).replace(/\.$/, '');
    let m = /^litoral(?: (\w+))? de (.+)$/.exec(words);
    if (m) {
        const place = t.places[m[2]];
        const dir = m[1] ? DIRECTIONS[m[1]] : null;
        if (place && (!m[1] || (dir && t.directionAdjective[dir])))
            return `${m[1] ? `${t.directionAdjective[dir]} ` : ''}${m[1] ? t.coast : 'Узбережжя'} ${place[1]}`;
        return text;
    }
    m = /^(norte|sur|este|oeste|noroeste|noreste|suroeste|sureste|centro) de (.+)$/.exec(words);
    if (m) {
        const place = t.places[m[2]];
        const noun = t.directionNoun[DIRECTIONS[m[1]]];
        return place && noun ? `${noun[0].toUpperCase()}${noun.slice(1)} ${place[1]}` : text;
    }
    m = /^interior de (.+)$/.exec(words);
    if (m)
        return t.places[m[1]] ? `${t.inland[0].toUpperCase()}${t.inland.slice(1)} ${t.places[m[1]][1]}` : text;
    return t.places[words] ? t.places[words][0] : text;
}

// A headline of the form «[Severity] [event] warning. [zone]» in the language
// of the table, or null (an unknown language, event or form): then the model
// is asked.
export function translateHeadline(headline, language) {
    const t = TABLES[language];
    if (!t)
        return null;
    const m = /^\s*(?:(minor|moderate|severe|extreme)\s+)?([a-z][a-z -]*?)\s+warning\s*[.:-]?\s*(.*?)\s*$/i.exec(String(headline ?? ''));
    if (!m)
        return null;
    const [, severity, eventWords, zone] = m;
    const key = EVENTS[eventWords.toLowerCase()];
    const event = key ? t.events[key] : null;
    if (!event)
        return null;
    const [gender, noun] = event;
    const sev = severity ? `${t.severities[severity.toLowerCase()][gender]} ` : '';
    const head = `${t.warning} ${t.about} ${sev}${noun}`;
    const place = zone ? translateZone(zone, language) : '';
    return place ? `${head}. ${place}` : head;
}

export {SEVERITIES};
