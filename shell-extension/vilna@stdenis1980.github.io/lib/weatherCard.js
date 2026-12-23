// SPDX-License-Identifier: GPL-3.0-or-later
//
// What the weather card shows: the conditions on the front, the days on
// the back. Pure, so the tests run it without the Shell. The widget and
// the Gloxi panel draw the same card (weatherCard.js).

// Days on the back of the card.
export const BACK_DAYS = 7;
// Height in pixels of the temperature bars' field.
export const BAR_FIELD = 64;

const finite = v => typeof v === 'number' && Number.isFinite(v);
const whole = v => finite(v) ? Math.round(v) : null;
const DATE = /^\d{4}-\d{2}-\d{2}$/;

// Open-Meteo's daily block -> [{date, code, high, low, rain, precip}].
export function parseDays(daily) {
    const times = Array.isArray(daily?.time) ? daily.time : [];
    const at = (key, i) => whole(daily[key]?.[i]);
    return times.slice(0, 16).flatMap((date, i) => {
        const high = at('temperature_2m_max', i);
        const low = at('temperature_2m_min', i);
        const code = daily.weather_code?.[i];
        if (!DATE.test(String(date)) || high === null || low === null || !Number.isInteger(code))
            return [];
        const sum = daily.precipitation_sum?.[i];
        return [{date, code, high, low, rain: at('precipitation_probability_max', i),
            precip: finite(sum) ? Math.round(sum * 10) / 10 : null}];
    });
}

// The days for the back: BACK_DAYS of them with the asked date in the
// middle. Near today it starts today (yesterday helps nobody), near the
// end of the forecast it ends there.
export function backDays(days, date = null) {
    const found = days.findIndex(d => d.date === date);
    const selected = Math.max(found, 0);
    const start = Math.max(0, Math.min(selected - Math.floor(BACK_DAYS / 2), days.length - BACK_DAYS));
    return days.slice(start, start + BACK_DAYS).map((d, i) => ({...d, selected: start + i === selected}));
}

// Where each day's bar stands in a field BAR_FIELD high: {top, height}.
export function barLayout(days, field = BAR_FIELD) {
    const top = Math.max(...days.map(d => d.high));
    const span = Math.max(1, top - Math.min(...days.map(d => d.low)));
    return days.map(d => {
        const height = Math.max(8, Math.round((d.high - d.low) / span * field));
        return {top: Math.min(field - height, Math.max(0, Math.round((top - d.high) / span * field))), height};
    });
}

// Degrees the wind comes from -> 0…7, north first, clockwise; or null.
export function compassIndex(degrees) {
    return finite(degrees) ? ((Math.round(degrees / 45) % 8) + 8) % 8 : null;
}

// An arrow that points where the wind blows to.
export function windArrow(degrees) {
    const i = compassIndex(degrees);
    return i === null ? '' : '↓↙←↖↑↗→↘'[i];
}

// 'ca@valencia' and friends -> a tag Intl understands.
function locale(code) {
    return code === 'ca@valencia' ? 'ca-ES-valencia' : code;
}

// {weekday: 'Вт', day: '22'} for '2026-12-22'.
export function dayName(date, code) {
    const [y, m, d] = date.split('-').map(Number);
    const when = new Date(Date.UTC(y, m - 1, d, 12));
    const weekday = new Intl.DateTimeFormat(locale(code), {weekday: 'short', timeZone: 'UTC'}).format(when);
    return {weekday: weekday.replace(/\.$/, '').replace(/^./u, c => c.toUpperCase()), day: String(d)};
}

// '27 грудня', for the title of the back of a date's card.
export function longDate(date, code) {
    const [y, m, d] = date.split('-').map(Number);
    return new Intl.DateTimeFormat(locale(code), {day: 'numeric', month: 'long', timeZone: 'UTC'})
        .format(new Date(Date.UTC(y, m - 1, d, 12)));
}

// The card's words. The extension has no gettext catalogue of its own.
export const CARD_KEYS = ['forecast', 'back', 'feels', 'humidity', 'wind', 'gusts', 'precip', 'direction',
    'rainNote', 'nextDays', 'around', 'kmh', 'mm', 'compass', 'expand', 'collapse'];

export const CARD_TEXT = {
    en: ['Forecast', 'Back', 'Feels like', 'Humidity', 'Wind', 'Gusts', 'Precipitation', 'Direction',
        'Below: chance of precipitation', '7-day forecast', '%s ± 3 days', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'], 'Expand', 'Collapse'],
    uk: ['Прогноз', 'Назад', 'Відчувається', 'Вологість', 'Вітер', 'Пориви', 'Опади', 'Напрямок',
        'Унизу: ймовірність опадів', 'Прогноз на 7 днів', '%s ± 3 дні', 'км/год', 'мм',
        ['Пн', 'Пн-Сх', 'Сх', 'Пд-Сх', 'Пд', 'Пд-Зх', 'Зх', 'Пн-Зх'], 'Розгорнути', 'Згорнути'],
    es: ['Previsión', 'Atrás', 'Sensación', 'Humedad', 'Viento', 'Rachas', 'Precipitación', 'Dirección',
        'Abajo: probabilidad de precipitación', 'Previsión de 7 días', '%s ± 3 días', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'], 'Ampliar', 'Contraer'],
    pl: ['Prognoza', 'Wstecz', 'Odczuwalna', 'Wilgotność', 'Wiatr', 'Porywy', 'Opady', 'Kierunek',
        'Na dole: szansa opadów', 'Prognoza na 7 dni', '%s ± 3 dni', 'km/h', 'mm',
        ['Pn', 'Pn-Wsch', 'Wsch', 'Pd-Wsch', 'Pd', 'Pd-Zach', 'Zach', 'Pn-Zach'], 'Rozwiń', 'Zwiń'],
    de: ['Vorhersage', 'Zurück', 'Gefühlt', 'Feuchte', 'Wind', 'Böen', 'Niederschlag', 'Richtung',
        'Unten: Niederschlagsrisiko', '7-Tage-Vorhersage', '%s ± 3 Tage', 'km/h', 'mm',
        ['N', 'NO', 'O', 'SO', 'S', 'SW', 'W', 'NW'], 'Ausklappen', 'Einklappen'],
    fr: ['Prévisions', 'Retour', 'Ressenti', 'Humidité', 'Vent', 'Rafales', 'Précipitations', 'Direction',
        'En bas : risque de précipitations', 'Prévisions sur 7 jours', '%s ± 3 jours', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'], 'Développer', 'Réduire'],
    it: ['Previsioni', 'Indietro', 'Percepita', 'Umidità', 'Vento', 'Raffiche', 'Precipitazioni', 'Direzione',
        'In basso: probabilità di precipitazioni', 'Previsioni a 7 giorni', '%s ± 3 giorni', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'], 'Espandi', 'Comprimi'],
    ro: ['Prognoză', 'Înapoi', 'Se simte ca', 'Umiditate', 'Vânt', 'Rafale', 'Precipitații', 'Direcție',
        'Jos: șansa de precipitații', 'Prognoza pe 7 zile', '%s ± 3 zile', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SV', 'V', 'NV'], 'Extinde', 'Restrânge'],
    cs: ['Předpověď', 'Zpět', 'Pocitově', 'Vlhkost', 'Vítr', 'Nárazy', 'Srážky', 'Směr',
        'Dole: pravděpodobnost srážek', 'Předpověď na 7 dní', '%s ± 3 dny', 'km/h', 'mm',
        ['S', 'SV', 'V', 'JV', 'J', 'JZ', 'Z', 'SZ'], 'Rozbalit', 'Sbalit'],
    lt: ['Prognozė', 'Atgal', 'Jaučiama', 'Drėgmė', 'Vėjas', 'Gūsiai', 'Krituliai', 'Kryptis',
        'Apačioje: kritulių tikimybė', '7 dienų prognozė', '%s ± 3 dienos', 'km/h', 'mm',
        ['Š', 'ŠR', 'R', 'PR', 'P', 'PV', 'V', 'ŠV'], 'Išskleisti', 'Suskleisti'],
    ca: ['Previsió', 'Enrere', 'Sensació', 'Humitat', 'Vent', 'Ràfegues', 'Precipitació', 'Direcció',
        'A baix: probabilitat de precipitació', 'Previsió de 7 dies', '%s ± 3 dies', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'], 'Desplega', 'Plega'],
    'ca@valencia': ['Previsió', 'Arrere', 'Sensació', 'Humitat', 'Vent', 'Ràfegues', 'Precipitació', 'Direcció',
        'Baix: probabilitat de precipitació', 'Previsió de 7 dies', '%s ± 3 dies', 'km/h', 'mm',
        ['N', 'NE', 'E', 'SE', 'S', 'SO', 'O', 'NO'], 'Desplega', 'Plega'],
    gl: ['Previsión', 'Atrás', 'Sensación', 'Humidade', 'Vento', 'Refachos', 'Precipitación', 'Dirección',
        'Abaixo: probabilidade de precipitación', 'Previsión de 7 días', '%s ± 3 días', 'km/h', 'mm',
        ['N', 'NL', 'L', 'SL', 'S', 'SO', 'O', 'NO'], 'Despregar', 'Pregar'],
    eu: ['Iragarpena', 'Atzera', 'Sentsazioa', 'Hezetasuna', 'Haizea', 'Boladak', 'Prezipitazioa', 'Norabidea',
        'Behean: euria egiteko aukera', '7 eguneko iragarpena', '%s ± 3 egun', 'km/h', 'mm',
        ['I', 'IE', 'E', 'HE', 'H', 'HM', 'M', 'IM'], 'Zabaldu', 'Tolestu'],
    pt: ['Previsão', 'Voltar', 'Sensação', 'Humidade', 'Vento', 'Rajadas', 'Precipitação', 'Direção',
        'Em baixo: probabilidade de precipitação', 'Previsão para 7 dias', '%s ± 3 dias', 'km/h', 'mm',
        ['N', 'NE', 'L', 'SE', 'S', 'SO', 'O', 'NO'], 'Expandir', 'Recolher'],
};

export function cardText(code) {
    const words = CARD_TEXT[code] ?? CARD_TEXT.en;
    return {code: CARD_TEXT[code] ? code : 'en', ...Object.fromEntries(CARD_KEYS.map((k, i) => [k, words[i]]))};
}

// The card gloxid sends (gloxi/weather_card.py), checked: null when it
// cannot be drawn.
export function answerModel(card) {
    const now = card?.now;
    if (!now || !finite(now.temp) || !Number.isInteger(now.code) || !Array.isArray(card.days))
        return null;
    const days = card.days.slice(0, 16).filter(d => DATE.test(String(d?.date)) &&
        finite(d.high) && finite(d.low) && Number.isInteger(d.code))
        .map(d => ({date: d.date, code: d.code, high: Math.round(d.high), low: Math.round(d.low), rain: whole(d.rain)}));
    const value = v => finite(v) ? v : null;
    const date = days.some(d => d.date === card.date) ? card.date : null;
    return {
        place: String(card.place ?? '').slice(0, 80), date,
        now: {
            temp: Math.round(now.temp), code: now.code, day: now.day !== false,
            feels: whole(now.feels), humidity: whole(now.humidity), wind: whole(now.wind), gusts: whole(now.gusts),
            precip: value(now.precip), windDirection: value(now.windDirection), high: whole(now.high), low: whole(now.low),
        },
        days,
    };
}

// The six values under the temperature: [[label, value]].
export function frontCells(now, t) {
    const show = (v, unit) => finite(v) ? `${v}${unit}` : '—';
    const compass = compassIndex(now.windDirection);
    return [
        [t.feels, show(now.feels, '°')],
        [t.humidity, show(now.humidity, '%')],
        [t.wind, show(now.wind, ` ${t.kmh}`)],
        [t.gusts, show(now.gusts, ` ${t.kmh}`)],
        [t.precip, show(now.precip, ` ${t.mm}`)],
        [t.direction, compass === null ? '—' : `${t.compass[compass]} ${windArrow(now.windDirection)}`],
    ];
}
