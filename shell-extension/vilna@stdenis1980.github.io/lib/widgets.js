// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) Desktop widgets: the logic without GNOME, so that node can test it.
// Which place the weather is for, the Open-Meteo requests and answers,
// the line about Копії (vilna-backup), the command that hands a question
// to Gloxi, and the words in the 15 languages of Vilna (ADR 0009).
//
// Privacy: by default the weather is for the capital of the country the
// system is set to (its time zone, then its region), so no location of
// the person leaves the computer. Only when the person changes the place
// does something else go out: the text they type into the search, or,
// after they agree, their approximate position rounded to about 10 km.

import {BACK_DAYS, parseDays} from './weatherCard.js';

export const FORECAST_URL = 'https://api.open-meteo.com/v1/forecast';
export const GEOCODE_URL = 'https://geocoding-api.open-meteo.com/v1/search';
// Coordinates sent for "my location" keep one decimal: about 11 km.
export const LOCATION_DECIMALS = 1;
export const REFRESH_MINUTES = 30;
export const RETRY_MINUTES = 10;
export const MAX_EVENTS = 3;
export const MAX_RESULTS = 8;

// Capitals: the country code of zone.tab, the capital's own name, and its
// coordinates (two decimals, public geographic facts).
export const CAPITALS = {
    AD: ['Andorra la Vella', 42.51, 1.52], AL: ['Tiranë', 41.33, 19.82], AM: ['Երևան', 40.18, 44.51],
    AT: ['Wien', 48.21, 16.37], AZ: ['Bakı', 40.41, 49.87], BA: ['Sarajevo', 43.86, 18.41],
    BE: ['Bruxelles', 50.85, 4.35], BG: ['София', 42.70, 23.32], BY: ['Мінск', 53.90, 27.57],
    CA: ['Ottawa', 45.42, -75.70], CH: ['Bern', 46.95, 7.45], CY: ['Λευκωσία', 35.17, 33.36],
    CZ: ['Praha', 50.08, 14.44], DE: ['Berlin', 52.52, 13.40], DK: ['København', 55.68, 12.57],
    EE: ['Tallinn', 59.44, 24.75], ES: ['Madrid', 40.42, -3.70], FI: ['Helsinki', 60.17, 24.94],
    FR: ['Paris', 48.86, 2.35], GB: ['London', 51.51, -0.13], GE: ['თბილისი', 41.72, 44.79],
    GR: ['Αθήνα', 37.98, 23.73], HR: ['Zagreb', 45.81, 15.98], HU: ['Budapest', 47.50, 19.04],
    IE: ['Dublin', 53.35, -6.26], IL: ['ירושלים', 31.77, 35.21], IS: ['Reykjavík', 64.15, -21.94],
    IT: ['Roma', 41.90, 12.50], KZ: ['Астана', 51.17, 71.45], LI: ['Vaduz', 47.14, 9.52],
    LT: ['Vilnius', 54.69, 25.28], LU: ['Luxembourg', 49.61, 6.13], LV: ['Rīga', 56.95, 24.11],
    MC: ['Monaco', 43.73, 7.42], MD: ['Chișinău', 47.01, 28.86], ME: ['Podgorica', 42.44, 19.26],
    MK: ['Скопје', 42.00, 21.43], MT: ['Valletta', 35.90, 14.51], NL: ['Amsterdam', 52.37, 4.90],
    NO: ['Oslo', 59.91, 10.75], PL: ['Warszawa', 52.23, 21.01], PT: ['Lisboa', 38.72, -9.14],
    RO: ['București', 44.43, 26.10], RS: ['Београд', 44.79, 20.45], SE: ['Stockholm', 59.33, 18.07],
    SI: ['Ljubljana', 46.06, 14.51], SK: ['Bratislava', 48.15, 17.11], SM: ['San Marino', 43.94, 12.45],
    TR: ['Ankara', 39.93, 32.86], UA: ['Київ', 50.45, 30.52], US: ['Washington', 38.91, -77.04],
    VA: ['Città del Vaticano', 41.90, 12.45], AU: ['Canberra', -35.28, 149.13], BR: ['Brasília', -15.79, -47.88],
    AR: ['Buenos Aires', -34.60, -58.38], MX: ['Ciudad de México', 19.43, -99.13], JP: ['東京', 35.68, 139.69],
    MA: ['الرباط', 34.02, -6.84], NZ: ['Wellington', -41.29, 174.78], CL: ['Santiago', -33.45, -70.67],
    CO: ['Bogotá', 4.71, -74.07], PE: ['Lima', -12.05, -77.04], ZA: ['Pretoria', -25.75, 28.19],
};

const finite = v => typeof v === 'number' && Number.isFinite(v);

// zoneTab: the text of /usr/share/zoneinfo/zone.tab. Returns 'ES' for
// 'Europe/Madrid', or null.
export function countryOfZone(zone, zoneTab) {
    if (!zone || typeof zoneTab !== 'string')
        return null;
    for (const line of zoneTab.split('\n')) {
        if (line.startsWith('#'))
            continue;
        const [code, , tz] = line.split('\t');
        if (tz === zone && /^[A-Z]{2}$/.test(code ?? ''))
            return code;
    }
    return null;
}

// 'uk_UA.UTF-8' -> 'UA'; '' or 'C' -> null.
export function countryOfLocale(locale) {
    const m = /^[a-z]{2,3}_([A-Z]{2})\b/.exec(String(locale ?? ''));
    return m ? m[1] : null;
}

// The country the default weather place comes from: where the clock is
// set (someone from Ukraine living in Spain gets Madrid), then the
// region format, then the language.
export function homeCountry({zone, zoneTab, region, lang} = {}) {
    for (const code of [countryOfZone(zone, zoneTab), countryOfLocale(region), countryOfLocale(lang)]) {
        if (code && CAPITALS[code])
            return code;
    }
    return null;
}

// The place the weather is for: the person's choice, else the capital.
// chosen: [name, latitude, longitude] from the setting weather-location.
export function weatherPlace(chosen, country) {
    const [name, lat, lon] = Array.isArray(chosen) ? chosen : [];
    if (typeof name === 'string' && name && finite(lat) && finite(lon) && Math.abs(lat) <= 90 && Math.abs(lon) <= 180)
        return {name, lat, lon, capital: false};
    const capital = CAPITALS[country];
    if (!capital)
        return null;
    return {name: capital[0], lat: capital[1], lon: capital[2], capital: true};
}

export function roundForPrivacy(value) {
    const f = 10 ** LOCATION_DECIMALS;
    return finite(value) ? Math.round(value * f) / f : null;
}

// The forecast address: the person's own Open-Meteo server when the setting
// names a valid host, the public one otherwise.
export function forecastBase(host) {
    const name = typeof host === 'string' ? host.trim().toLowerCase() : '';
    const ok = /^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(name) &&
        !name.endsWith('.local');
    return ok ? `https://${name}/v1/forecast` : FORECAST_URL;
}

export function forecastUrl(place, base = FORECAST_URL) {
    const q = [
        `latitude=${place.lat.toFixed(2)}`, `longitude=${place.lon.toFixed(2)}`,
        'current=temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m,wind_gusts_10m,'
            + 'relative_humidity_2m,wind_direction_10m,precipitation',
        'daily=temperature_2m_max,temperature_2m_min,weather_code,precipitation_probability_max,precipitation_sum',
        'timezone=auto', `forecast_days=${BACK_DAYS}`,
    ];
    return `${base}?${q.join('&')}`;
}

// The Open-Meteo answer -> {temp, high, low, code, day, feels, wind, gusts,
// humidity, windDirection, precip, days, tomorrow} (wind in km/h; what is
// missing is null, days may be empty; tomorrow: {high, low, code} or null),
// or null.
export function parseForecast(text) {
    let data;
    try {
        data = JSON.parse(text);
    } catch {
        return null;
    }
    const current = data?.current ?? {};
    const daily = data?.daily ?? {};
    const temp = current.temperature_2m;
    const code = current.weather_code;
    if (!finite(temp) || !Number.isInteger(code))
        return null;
    const first = a => Array.isArray(a) && finite(a[0]) ? Math.round(a[0]) : null;
    const value = v => finite(v) ? Math.round(v) : null;
    const next = a => Array.isArray(a) && finite(a[1]) ? Math.round(a[1]) : null;
    const tomorrowCode = Array.isArray(daily.weather_code) && Number.isInteger(daily.weather_code[1]) ? daily.weather_code[1] : null;
    const tomorrow = next(daily.temperature_2m_max) !== null && tomorrowCode !== null
        ? {high: next(daily.temperature_2m_max), low: next(daily.temperature_2m_min), code: tomorrowCode} : null;
    const days = parseDays(daily);
    return {temp: Math.round(temp), high: first(daily.temperature_2m_max), low: first(daily.temperature_2m_min),
        code, day: current.is_day !== 0, feels: value(current.apparent_temperature),
        wind: value(current.wind_speed_10m), gusts: value(current.wind_gusts_10m),
        humidity: value(current.relative_humidity_2m), windDirection: value(current.wind_direction_10m),
        precip: finite(current.precipitation) ? Math.round(current.precipitation * 10) / 10 : null, days, tomorrow};
}

export function geocodeUrl(query, language, base = GEOCODE_URL) {
    const lang = /^[a-z]{2}$/.test(language ?? '') ? language : 'en';
    return `${base}?name=${encodeURIComponent(String(query).trim().slice(0, 100))}&count=${MAX_RESULTS}&language=${lang}&format=json`;
}

// The geocoding answer -> [{name, detail, lat, lon}].
export function parseGeocode(text) {
    let data;
    try {
        data = JSON.parse(text);
    } catch {
        return [];
    }
    const results = Array.isArray(data?.results) ? data.results : [];
    return results.slice(0, MAX_RESULTS).flatMap(r => {
        if (typeof r?.name !== 'string' || !finite(r.latitude) || !finite(r.longitude))
            return [];
        const detail = [r.admin1, r.country].filter(s => typeof s === 'string' && s && s !== r.name).join(', ');
        return [{name: r.name, detail, lat: r.latitude, lon: r.longitude}];
    });
}

// WMO weather codes -> one of ten kinds, each with an Adwaita icon, and
// how strong it is. Two more come from the wind and the heat (weatherScene).
const KINDS = [
    ['clear', 'weather-clear-symbolic', 'weather-clear-night-symbolic'],
    ['cloudy', 'weather-few-clouds-symbolic', 'weather-few-clouds-night-symbolic'],
    ['overcast', 'weather-overcast-symbolic'],
    ['fog', 'weather-fog-symbolic'],
    ['drizzle', 'weather-showers-scattered-symbolic'],
    ['rain', 'weather-showers-symbolic'],
    ['snow', 'weather-snow-symbolic'],
    ['storm', 'weather-storm-symbolic'],
    ['wind', 'weather-windy-symbolic'],
    ['heat', 'weather-clear-symbolic', 'weather-clear-night-symbolic'],
    // Added after the first ten, so that their indexes stay.
    ['hail', 'weather-storm-symbolic'],
    ['ice', 'weather-showers-symbolic'],
];

// How strong the rain, snow or storm is: 0 light, 1 moderate, 2 heavy.
// The sky draws fewer or more drops and flakes for it.
const STRENGTH = {
    51: 0, 53: 1, 55: 2, 56: 0, 57: 2, 61: 0, 63: 1, 65: 2, 66: 1, 67: 2,
    71: 0, 73: 1, 75: 2, 77: 0, 80: 0, 81: 1, 82: 2, 85: 0, 86: 2, 95: 1, 96: 1, 99: 2,
};

// Above these, a dry sky becomes windy (km/h) or hot (°C, as it feels).
// 50 km/h gusts are where Spain's yellow wind warnings begin inland;
// 35 °C is a hot day almost anywhere in Europe.
export const WINDY_GUSTS = 50;
export const WINDY_WIND = 30;
export const HOT = 35;

export function weatherKind(code, day = true) {
    let i;
    if (code === 0) i = 0;
    else if (code === 1 || code === 2) i = 1;
    else if (code === 3) i = 2;
    else if (code === 45 || code === 48) i = 3;
    else if (code === 56 || code === 57 || code === 66 || code === 67) i = 11; // freezing drizzle and rain
    else if (code >= 51 && code <= 55) i = 4;
    else if ((code >= 61 && code <= 65) || (code >= 80 && code <= 82)) i = 5;
    else if ((code >= 71 && code <= 77) || code === 85 || code === 86) i = 6;
    else if (code === 96 || code === 99) i = 10; // a thunderstorm with hail
    else if (code === 95) i = 7;
    else i = 2;
    const [kind, icon, night] = KINDS[i];
    return {kind, index: i, icon: !day && night ? night : icon, strength: STRENGTH[code] ?? 1};
}

// The forecast -> what the card shows and draws: a weatherKind, where
// a clear or cloudy sky may be hot instead, and a dry sky windy.
export function weatherScene(forecast) {
    if (!forecast)
        return null;
    const base = weatherKind(forecast.code, forecast.day);
    const pick = i => ({kind: KINDS[i][0], index: i, icon: !forecast.day && KINDS[i][2] ? KINDS[i][2] : KINDS[i][1],
        strength: 1});
    const dry = base.index <= 2;
    const feels = forecast.feels ?? forecast.temp;
    if (dry && base.index <= 1 && finite(feels) && feels >= HOT)
        return {...pick(9), day: forecast.day};
    if (dry && ((forecast.gusts ?? 0) >= WINDY_GUSTS || (forecast.wind ?? 0) >= WINDY_WIND))
        return {...pick(8), day: forecast.day};
    return {...base, day: forecast.day};
}

// runsJsonl: the text of ~/.local/state/vilna-backup/runs.jsonl. Returns
// the last backup run as {time (s), ok}, or null when there is none.
export function lastBackup(runsJsonl) {
    const lines = String(runsJsonl ?? '').split('\n');
    for (let i = lines.length - 1; i >= 0; i--) {
        let rec;
        try {
            rec = JSON.parse(lines[i]);
        } catch {
            continue;
        }
        if (rec?.kind === 'backup' && finite(rec.time))
            return {time: rec.time, ok: rec.ok === true};
    }
    return null;
}

// When the last copy was, said as today / yesterday / a date. now and
// time are seconds; offset is the local offset from UTC in seconds;
// clock formats a time as HH:MM, date formats a day.
export function backupWhen(time, now, offset, clock, date) {
    const day = s => Math.floor((s + offset) / 86400);
    const diff = day(now) - day(time);
    if (diff === 0)
        return ['today', clock(time)];
    if (diff === 1)
        return ['yesterday', clock(time)];
    return ['on', date(time)];
}

// commandline: the Exec line of Gloxi's .desktop file (for the Flatpak,
// 'flatpak run ... io.github.stdenis1980.Gloxi'); argv: GLib.shell_parse_argv
// of it. Returns the argv that asks Gloxi the question.
export function askArgv(argv, question) {
    const text = String(question ?? '').trim();
    if (!Array.isArray(argv) || !argv.length || !text)
        return null;
    return [...argv.filter(a => !/^%[a-zA-Z]$/.test(a)), '--ask', text];
}

// The words, in the 15 languages of Vilna. The extension has no gettext
// catalogue of its own.
const KEYS = ['gloxi', 'help', 'askPlaceholder', 'today', 'nothing', 'allDay', 'weather', 'noWeather',
    'chooseCity', 'kinds', 'backupOk', 'backupFailed', 'backupNone', 'last', 'prefsTitle', 'showWidgets',
    'showWeather', 'place', 'capital', 'search', 'searchHint', 'useMine', 'consentTitle', 'consentBody', 'send',
    'cancel', 'backToCapital', 'notFound', 'locFailed', 'myPlace', 'dataBy', 'servicesOff', 'searchFailed', 'tomorrow'];

// The table's key for a GLib language name: "uk_UA.UTF-8" → "uk", and
// Valencian, "ca_ES.UTF-8@valencia" → "ca@valencia" (ADR 0009).
function languageCode(name) {
    const s = String(name);
    const code = s.split(/[_.@-]/)[0].toLowerCase();
    return code === 'ca' && /@valencia/i.test(s) ? 'ca@valencia' : code;
}

const TEXT = {
    en: ['Gloxi', 'How can I help?', 'Ask Gloxi…',
        'Today · Calendar', 'Nothing planned', 'All day', 'Weather', 'No forecast yet', 'Choose a town',
        ['Clear', 'Partly cloudy', 'Overcast', 'Fog', 'Drizzle', 'Rain', 'Snow', 'Thunderstorm', 'Windy', 'Hot', 'Hail', 'Freezing rain'],
        'Backups: all saved', 'Backups: the last one failed', 'Backups are not set up',
        {today: 'Last: today at %s', yesterday: 'Last: yesterday at %s', on: 'Last: %s'},
        'Desktop widgets', 'Show the widgets', 'Show the weather', 'Place for the weather', '%s (the capital, by default)',
        'Search for a town', 'Only the text you type is sent to Open-Meteo.', 'Use my location', 'Send your location?',
        'Vilna will ask the system for your approximate location, rounded to about 10 km, and send it to Open-Meteo for the forecast. Nothing else is sent.',
        'Send', 'Cancel', 'Back to the capital', 'Nothing found', 'Could not find your location. Type a town instead.',
        'My location', 'Weather data: Open-Meteo.com (CC BY 4.0)',
        'Location services are off in the system settings. Send turns them on; other apps will still have to ask you first.',
        'Could not reach Open-Meteo. Check the connection and try again.', 'Tomorrow'],
    uk: ['Gloxi', 'Чим допомогти?', 'Запитайте Gloxi…',
        'Сьогодні · календар', 'Нічого не заплановано', 'Увесь день', 'Погода', 'Прогнозу ще немає', 'Оберіть місто',
        ['Ясно', 'Мінлива хмарність', 'Хмарно', 'Туман', 'Мряка', 'Дощ', 'Сніг', 'Гроза', 'Вітряно', 'Спека', 'Град', 'Ожеледь'],
        'Копії: усе збережено', 'Копії: остання не вдалася', 'Копії ще не налаштовано',
        {today: 'Остання сьогодні о %s', yesterday: 'Остання вчора о %s', on: 'Остання %s'},
        'Віджети стільниці', 'Показувати віджети', 'Показувати погоду', 'Місце для погоди', '%s (столиця, за замовчуванням)',
        'Пошук міста', 'В Open-Meteo йде лише текст, який ви вводите.', 'Моє розташування', 'Передати розташування?',
        'Вільна попросить у системи ваше приблизне розташування, округлене до близько 10 км, і передасть його Open-Meteo для прогнозу. Більше нічого не передається.',
        'Передати', 'Скасувати', 'Повернути столицю', 'Нічого не знайдено', 'Не вдалося визначити розташування. Введіть місто.',
        'Моє розташування', 'Дані погоди: Open-Meteo.com (CC BY 4.0)',
        'Служби розташування в налаштуваннях системи вимкнено. «Передати» їх увімкне; інші програми однаково мусять спершу спитати вас.',
        'Не вдалося зв’язатися з Open-Meteo. Перевірте з’єднання і спробуйте ще раз.', 'Завтра'],
    es: ['Gloxi', '¿En qué te ayudo?', 'Pregunta a Gloxi…',
        'Hoy · Calendario', 'Nada previsto', 'Todo el día', 'Tiempo', 'Aún no hay previsión', 'Elige una ciudad',
        ['Despejado', 'Parcialmente nublado', 'Nublado', 'Niebla', 'Llovizna', 'Lluvia', 'Nieve', 'Tormenta', 'Viento', 'Calor', 'Granizo', 'Lluvia helada'],
        'Copias: todo guardado', 'Copias: la última falló', 'Las copias no están configuradas',
        {today: 'Última: hoy a las %s', yesterday: 'Última: ayer a las %s', on: 'Última: %s'},
        'Widgets del escritorio', 'Mostrar los widgets', 'Mostrar el tiempo', 'Lugar para el tiempo', '%s (la capital, por defecto)',
        'Buscar una ciudad', 'Solo se envía a Open-Meteo el texto que escribes.', 'Usar mi ubicación', '¿Enviar tu ubicación?',
        'Vilna pedirá al sistema tu ubicación aproximada, redondeada a unos 10 km, y la enviará a Open-Meteo para la previsión. No se envía nada más.',
        'Enviar', 'Cancelar', 'Volver a la capital', 'No se encontró nada', 'No se pudo encontrar tu ubicación. Escribe una ciudad.',
        'Mi ubicación', 'Datos del tiempo: Open-Meteo.com (CC BY 4.0)',
        'Los servicios de ubicación están desactivados en la configuración del sistema. «Enviar» los activa; las demás aplicaciones tendrán que preguntarte antes.',
        'No se pudo conectar con Open-Meteo. Revisa la conexión e inténtalo de nuevo.', 'Mañana'],
    pl: ['Gloxi', 'W czym pomóc?', 'Zapytaj Gloxi…',
        'Dziś · kalendarz', 'Nic nie zaplanowano', 'Cały dzień', 'Pogoda', 'Brak prognozy', 'Wybierz miasto',
        ['Bezchmurnie', 'Częściowe zachmurzenie', 'Pochmurno', 'Mgła', 'Mżawka', 'Deszcz', 'Śnieg', 'Burza', 'Wietrznie', 'Upał', 'Grad', 'Marznący deszcz'],
        'Kopie: wszystko zapisane', 'Kopie: ostatnia się nie udała', 'Kopie nie są skonfigurowane',
        {today: 'Ostatnia: dziś o %s', yesterday: 'Ostatnia: wczoraj o %s', on: 'Ostatnia: %s'},
        'Widżety pulpitu', 'Pokazuj widżety', 'Pokazuj pogodę', 'Miejsce dla pogody', '%s (stolica, domyślnie)',
        'Szukaj miasta', 'Do Open-Meteo trafia tylko wpisany tekst.', 'Użyj mojej lokalizacji', 'Wysłać lokalizację?',
        'Vilna poprosi system o przybliżoną lokalizację, zaokrągloną do około 10 km, i wyśle ją do Open-Meteo po prognozę. Nic więcej nie jest wysyłane.',
        'Wyślij', 'Anuluj', 'Wróć do stolicy', 'Nic nie znaleziono', 'Nie udało się ustalić lokalizacji. Wpisz miasto.',
        'Moja lokalizacja', 'Dane pogodowe: Open-Meteo.com (CC BY 4.0)',
        'Usługi lokalizacji są wyłączone w ustawieniach systemu. „Wyślij” je włączy; inne programy nadal muszą najpierw zapytać.',
        'Nie udało się połączyć z Open-Meteo. Sprawdź połączenie i spróbuj ponownie.', 'Jutro'],
    de: ['Gloxi', 'Wobei kann ich helfen?', 'Gloxi fragen …',
        'Heute · Kalender', 'Nichts geplant', 'Ganztägig', 'Wetter', 'Noch keine Vorhersage', 'Ort wählen',
        ['Klar', 'Teils bewölkt', 'Bedeckt', 'Nebel', 'Nieselregen', 'Regen', 'Schnee', 'Gewitter', 'Windig', 'Hitze', 'Hagel', 'Eisregen'],
        'Sicherungen: alles gesichert', 'Sicherungen: die letzte ist fehlgeschlagen', 'Sicherungen sind nicht eingerichtet',
        {today: 'Zuletzt: heute um %s', yesterday: 'Zuletzt: gestern um %s', on: 'Zuletzt: %s'},
        'Schreibtisch-Widgets', 'Widgets anzeigen', 'Wetter anzeigen', 'Ort für das Wetter', '%s (Hauptstadt, Standard)',
        'Ort suchen', 'An Open-Meteo geht nur der eingegebene Text.', 'Meinen Standort verwenden', 'Standort senden?',
        'Vilna fragt das System nach Ihrem ungefähren Standort, auf etwa 10 km gerundet, und sendet ihn für die Vorhersage an Open-Meteo. Sonst wird nichts gesendet.',
        'Senden', 'Abbrechen', 'Zurück zur Hauptstadt', 'Nichts gefunden', 'Standort nicht gefunden. Bitte einen Ort eingeben.',
        'Mein Standort', 'Wetterdaten: Open-Meteo.com (CC BY 4.0)',
        'Die Ortungsdienste sind in den Systemeinstellungen aus. „Senden“ schaltet sie ein; andere Programme müssen Sie trotzdem zuerst fragen.',
        'Open-Meteo ist nicht erreichbar. Prüfen Sie die Verbindung und versuchen Sie es erneut.', 'Morgen'],
    fr: ['Gloxi', 'Comment puis-je aider ?', 'Demander à Gloxi…',
        'Aujourd’hui · Agenda', 'Rien de prévu', 'Toute la journée', 'Météo', 'Pas encore de prévisions', 'Choisir une ville',
        ['Dégagé', 'Partiellement nuageux', 'Couvert', 'Brouillard', 'Bruine', 'Pluie', 'Neige', 'Orage', 'Venteux', 'Chaleur', 'Grêle', 'Pluie verglaçante'],
        'Sauvegardes : tout est enregistré', 'Sauvegardes : la dernière a échoué', 'Les sauvegardes ne sont pas configurées',
        {today: 'Dernière : aujourd’hui à %s', yesterday: 'Dernière : hier à %s', on: 'Dernière : %s'},
        'Widgets du bureau', 'Afficher les widgets', 'Afficher la météo', 'Lieu pour la météo', '%s (la capitale, par défaut)',
        'Chercher une ville', 'Seul le texte saisi est envoyé à Open-Meteo.', 'Utiliser ma position', 'Envoyer votre position ?',
        'Vilna demandera au système votre position approximative, arrondie à environ 10 km, et l’enverra à Open-Meteo pour les prévisions. Rien d’autre n’est envoyé.',
        'Envoyer', 'Annuler', 'Revenir à la capitale', 'Aucun résultat', 'Position introuvable. Saisissez une ville.',
        'Ma position', 'Données météo : Open-Meteo.com (CC BY 4.0)',
        'Les services de localisation sont désactivés dans les paramètres du système. « Envoyer » les active ; les autres applications devront toujours vous demander d’abord.',
        'Impossible de joindre Open-Meteo. Vérifiez la connexion et réessayez.', 'Demain'],
    it: ['Gloxi', 'Come posso aiutarti?', 'Chiedi a Gloxi…',
        'Oggi · Calendario', 'Niente in programma', 'Tutto il giorno', 'Meteo', 'Nessuna previsione', 'Scegli una città',
        ['Sereno', 'Parzialmente nuvoloso', 'Coperto', 'Nebbia', 'Pioviggine', 'Pioggia', 'Neve', 'Temporale', 'Ventoso', 'Caldo', 'Grandine', 'Pioggia gelata'],
        'Copie: tutto salvato', 'Copie: l’ultima non è riuscita', 'Le copie non sono configurate',
        {today: 'Ultima: oggi alle %s', yesterday: 'Ultima: ieri alle %s', on: 'Ultima: %s'},
        'Widget del desktop', 'Mostra i widget', 'Mostra il meteo', 'Luogo per il meteo', '%s (la capitale, predefinita)',
        'Cerca una città', 'A Open-Meteo va solo il testo che scrivi.', 'Usa la mia posizione', 'Inviare la posizione?',
        'Vilna chiederà al sistema la tua posizione approssimativa, arrotondata a circa 10 km, e la invierà a Open-Meteo per le previsioni. Non viene inviato altro.',
        'Invia', 'Annulla', 'Torna alla capitale', 'Nessun risultato', 'Posizione non trovata. Scrivi una città.',
        'La mia posizione', 'Dati meteo: Open-Meteo.com (CC BY 4.0)',
        'I servizi di localizzazione sono disattivati nelle impostazioni di sistema. «Invia» li attiva; le altre app dovranno comunque chiederti prima.',
        'Impossibile raggiungere Open-Meteo. Controlla la connessione e riprova.', 'Domani'],
    ro: ['Gloxi', 'Cu ce te pot ajuta?', 'Întreabă-l pe Gloxi…',
        'Azi · Calendar', 'Nimic planificat', 'Toată ziua', 'Vremea', 'Încă nu există prognoză', 'Alege un oraș',
        ['Senin', 'Parțial noros', 'Înnorat', 'Ceață', 'Burniță', 'Ploaie', 'Ninsoare', 'Furtună', 'Vânt', 'Caniculă', 'Grindină', 'Ploaie înghețată'],
        'Copii: totul salvat', 'Copii: ultima nu a reușit', 'Copiile nu sunt configurate',
        {today: 'Ultima: azi la %s', yesterday: 'Ultima: ieri la %s', on: 'Ultima: %s'},
        'Widgeturi pe desktop', 'Arată widgeturile', 'Arată vremea', 'Locul pentru vreme', '%s (capitala, implicit)',
        'Caută un oraș', 'La Open-Meteo ajunge doar textul pe care îl scrii.', 'Folosește locația mea', 'Trimiți locația?',
        'Vilna va cere sistemului locația ta aproximativă, rotunjită la circa 10 km, și o va trimite la Open-Meteo pentru prognoză. Nu se trimite nimic altceva.',
        'Trimite', 'Anulează', 'Înapoi la capitală', 'Nu s-a găsit nimic', 'Locația nu a putut fi găsită. Scrie un oraș.',
        'Locația mea', 'Date meteo: Open-Meteo.com (CC BY 4.0)',
        'Serviciile de localizare sunt oprite în setările sistemului. „Trimite” le pornește; celelalte aplicații vor trebui totuși să te întrebe mai întâi.',
        'Open-Meteo nu a putut fi contactat. Verifică conexiunea și încearcă din nou.', 'Mâine'],
    cs: ['Gloxi', 'S čím pomoci?', 'Zeptejte se Gloxi…',
        'Dnes · kalendář', 'Nic naplánováno', 'Celý den', 'Počasí', 'Zatím bez předpovědi', 'Vyberte město',
        ['Jasno', 'Polojasno', 'Zataženo', 'Mlha', 'Mrholení', 'Déšť', 'Sníh', 'Bouřka', 'Větrno', 'Vedro', 'Kroupy', 'Mrznoucí déšť'],
        'Zálohy: vše uloženo', 'Zálohy: poslední se nezdařila', 'Zálohy nejsou nastavené',
        {today: 'Poslední: dnes v %s', yesterday: 'Poslední: včera v %s', on: 'Poslední: %s'},
        'Widgety plochy', 'Zobrazit widgety', 'Zobrazit počasí', 'Místo pro počasí', '%s (hlavní město, výchozí)',
        'Hledat město', 'Do Open-Meteo jde jen text, který napíšete.', 'Použít mou polohu', 'Odeslat polohu?',
        'Vilna požádá systém o vaši přibližnou polohu zaokrouhlenou asi na 10 km a pošle ji Open-Meteo kvůli předpovědi. Nic jiného se neposílá.',
        'Odeslat', 'Zrušit', 'Zpět na hlavní město', 'Nic nenalezeno', 'Polohu se nepodařilo zjistit. Napište město.',
        'Moje poloha', 'Data o počasí: Open-Meteo.com (CC BY 4.0)',
        'Služby určování polohy jsou v nastavení systému vypnuté. „Odeslat“ je zapne; ostatní aplikace se vás i tak musí nejdřív zeptat.',
        'Open-Meteo se nepodařilo kontaktovat. Zkontrolujte připojení a zkuste to znovu.', 'Zítra'],
    lt: ['Gloxi', 'Kuo galiu padėti?', 'Klauskite Gloxi…',
        'Šiandien · kalendorius', 'Nieko nesuplanuota', 'Visą dieną', 'Orai', 'Prognozės dar nėra', 'Pasirinkite miestą',
        ['Giedra', 'Nepastovus debesuotumas', 'Debesuota', 'Rūkas', 'Dulksna', 'Lietus', 'Sniegas', 'Perkūnija', 'Vėjuota', 'Karšta', 'Kruša', 'Lijundra'],
        'Kopijos: viskas išsaugota', 'Kopijos: paskutinė nepavyko', 'Kopijos nenustatytos',
        {today: 'Paskutinė: šiandien %s', yesterday: 'Paskutinė: vakar %s', on: 'Paskutinė: %s'},
        'Darbalaukio valdikliai', 'Rodyti valdiklius', 'Rodyti orus', 'Vieta orams', '%s (sostinė, numatytoji)',
        'Ieškoti miesto', 'Į Open-Meteo siunčiamas tik jūsų įvestas tekstas.', 'Naudoti mano vietą', 'Siųsti vietą?',
        'Vilna paprašys sistemos apytikslės jūsų vietos, suapvalintos iki maždaug 10 km, ir nusiųs ją Open-Meteo prognozei. Daugiau nieko nesiunčiama.',
        'Siųsti', 'Atšaukti', 'Grįžti į sostinę', 'Nieko nerasta', 'Nepavyko nustatyti vietos. Įveskite miestą.',
        'Mano vieta', 'Orų duomenys: Open-Meteo.com (CC BY 4.0)',
        'Vietos nustatymo paslaugos sistemos nustatymuose išjungtos. „Siųsti“ jas įjungs; kitos programos vis tiek turės pirmiausia jūsų paklausti.',
        'Nepavyko susisiekti su Open-Meteo. Patikrinkite ryšį ir bandykite dar kartą.', 'Rytoj'],
    ca: ['Gloxi', 'En què et puc ajudar?', 'Pregunta a Gloxi…',
        'Avui · Calendari', 'Res previst', 'Tot el dia',
        'Temps', 'Encara no hi ha previsió', 'Tria una ciutat',
        ['Serè', 'Parcialment ennuvolat', 'Cobert', 'Boira', 'Plugim', 'Pluja', 'Neu', 'Tempesta', 'Vent', 'Calor', 'Calamarsa', 'Pluja gelant'],
        'Còpies: tot desat', 'Còpies: l’última ha fallat', 'Les còpies no estan configurades',
        {today: 'Última: avui a les %s', yesterday: 'Última: ahir a les %s', on: 'Última: %s'},
        'Ginys de l’escriptori', 'Mostra els ginys', 'Mostra el temps', 'Lloc per al temps',
        '%s (la capital, per defecte)', 'Cerca una ciutat', 'Només s’envia a Open-Meteo el text que escrius.',
        'Utilitza la meva ubicació', 'Vols enviar la teva ubicació?',
        'Vilna demanarà al sistema la teva ubicació aproximada, arrodonida a uns 10 km, i l’enviarà a Open-Meteo per a la previsió. No s’envia res més.',
        'Envia', 'Cancel·la', 'Torna a la capital', 'No s’ha trobat res',
        'No s’ha pogut trobar la teva ubicació. Escriu una ciutat.', 'La meva ubicació',
        'Dades del temps: Open-Meteo.com (CC BY 4.0)',
        'Els serveis d’ubicació estan desactivats a la configuració del sistema. «Envia» els activarà; les altres aplicacions t’hauran de preguntar igualment primer.',
        'No s’ha pogut connectar amb Open-Meteo. Comprova la connexió i torna-ho a provar.', 'Demà'],
    'ca@valencia': ['Gloxi', 'En què et puc ajudar?', 'Pregunta a Gloxi…',
        'Hui · Calendari', 'Res previst', 'Tot el dia',
        'Temps', 'Encara no hi ha previsió', 'Tria una ciutat',
        ['Serè', 'Parcialment ennuvolat', 'Cobert', 'Boira', 'Plugim', 'Pluja', 'Neu', 'Tempesta', 'Vent', 'Calor', 'Calamarsa', 'Pluja gelant'],
        'Còpies: tot guardat', 'Còpies: l’última ha fallat', 'Les còpies no estan configurades',
        {today: 'Última: hui a les %s', yesterday: 'Última: ahir a les %s', on: 'Última: %s'},
        'Ginys de l’escriptori', 'Mostra els ginys', 'Mostra el temps', 'Lloc per al temps',
        '%s (la capital, per defecte)', 'Cerca una ciutat', 'Només s’envia a Open-Meteo el text que escrius.',
        'Utilitza la meua ubicació', 'Vols enviar la teua ubicació?',
        'Vilna demanarà al sistema la teua ubicació aproximada, arrodonida a uns 10 km, i l’enviarà a Open-Meteo per a la previsió. No s’envia res més.',
        'Envia', 'Cancel·la', 'Torna a la capital', 'No s’ha trobat res',
        'No s’ha pogut trobar la teua ubicació. Escriu una ciutat.', 'La meua ubicació',
        'Dades del temps: Open-Meteo.com (CC BY 4.0)',
        'Els servicis d’ubicació estan desactivats en la configuració del sistema. «Envia» els activarà; les altres aplicacions t’hauran de preguntar igualment primer.',
        'No s’ha pogut connectar amb Open-Meteo. Comprova la connexió i torna-ho a provar.', 'Demà'],
    gl: ['Gloxi', 'En que che axudo?', 'Pregúntalle a Gloxi…',
        'Hoxe · Calendario', 'Nada previsto',
        'Todo o día', 'Tempo', 'Aínda non hai previsión', 'Escolle unha cidade',
        ['Despexado', 'Parcialmente anubrado', 'Cuberto', 'Néboa', 'Orballo', 'Choiva', 'Neve', 'Treboada', 'Vento', 'Calor', 'Sarabia', 'Choiva conxelada'],
        'Copias: todo gardado', 'Copias: a última fallou', 'As copias non están configuradas',
        {today: 'Última: hoxe ás %s', yesterday: 'Última: onte ás %s', on: 'Última: %s'}, 'Widgets do escritorio',
        'Mostrar os widgets', 'Mostrar o tempo', 'Lugar para o tempo', '%s (a capital, de forma predeterminada)',
        'Buscar unha cidade', 'Só se envía a Open-Meteo o texto que escribes.', 'Usar a miña localización',
        'Enviar a túa localización?',
        'Vilna pedirá ao sistema a túa localización aproximada, arredondada a uns 10 km, e enviaraa a Open-Meteo para a previsión. Non se envía nada máis.',
        'Enviar', 'Cancelar', 'Volver á capital', 'Non se atopou nada',
        'Non se puido atopar a túa localización. Escribe unha cidade.', 'A miña localización',
        'Datos do tempo: Open-Meteo.com (CC BY 4.0)',
        'Os servizos de localización están desactivados na configuración do sistema. «Enviar» activaraos; as outras aplicacións aínda terán que preguntarche primeiro.',
        'Non se puido conectar con Open-Meteo. Comproba a conexión e téntao de novo.', 'Mañá'],
    eu: ['Gloxi', 'Zertan lagun zaitzaket?', 'Galdetu Gloxiri…',
        'Gaur · Egutegia', 'Ezer ez aurreikusita',
        'Egun osoa', 'Eguraldia', 'Oraindik ez dago iragarpenik', 'Aukeratu herri bat',
        ['Oskarbi', 'Partzialki hodeitsu', 'Estalita', 'Lainoa', 'Zirimiria', 'Euria', 'Elurra', 'Ekaitza', 'Haizea', 'Beroa', 'Txingorra', 'Euri izoztua'],
        'Babeskopiak: dena gordeta', 'Babeskopiak: azkenak huts egin du', 'Babeskopiak ez daude konfiguratuta',
        {today: 'Azkena: gaur, %s', yesterday: 'Azkena: atzo, %s', on: 'Azkena: %s'}, 'Mahaigaineko widgetak',
        'Erakutsi widgetak', 'Erakutsi eguraldia', 'Eguraldiaren lekua', '%s (hiriburua, lehenespenez)',
        'Bilatu herri bat', 'Idazten duzun testua bakarrik bidaltzen da Open-Meteora.', 'Erabili nire kokapena',
        'Zure kokapena bidali?',
        'Vilnak zure gutxi gorabeherako kokapena eskatuko dio sistemari, 10 km ingurura biribilduta, eta Open-Meteora bidaliko du iragarpenerako. Ez da beste ezer bidaltzen.',
        'Bidali', 'Utzi', 'Itzuli hiriburura', 'Ez da ezer aurkitu',
        'Ezin izan da zure kokapena aurkitu. Idatzi herri bat.', 'Nire kokapena',
        'Eguraldiaren datuak: Open-Meteo.com (CC BY 4.0)',
        'Kokapen-zerbitzuak desaktibatuta daude sistemaren ezarpenetan. «Bidali» sakatzean aktibatuko dira; beste aplikazioek lehenik zuri galdetu beharko dizute hala ere.',
        'Ezin izan da Open-Meteorekin konektatu. Egiaztatu konexioa eta saiatu berriro.', 'Bihar'],
    pt: ['Gloxi', 'Em que posso ajudar?', 'Pergunte ao Gloxi…',
        'Hoje · Calendário', 'Nada previsto',
        'Todo o dia', 'Tempo', 'Ainda sem previsão', 'Escolha uma localidade',
        ['Limpo', 'Parcialmente nublado', 'Encoberto', 'Nevoeiro', 'Chuvisco', 'Chuva', 'Neve', 'Trovoada', 'Vento', 'Calor', 'Granizo', 'Chuva gelada'],
        'Cópias: tudo guardado', 'Cópias: a última falhou', 'As cópias não estão configuradas',
        {today: 'Última: hoje às %s', yesterday: 'Última: ontem às %s', on: 'Última: %s'},
        'Widgets do ambiente de trabalho', 'Mostrar os widgets', 'Mostrar o tempo', 'Local para o tempo',
        '%s (a capital, por predefinição)', 'Procurar uma localidade',
        'Só o texto que escreve é enviado para o Open-Meteo.', 'Usar a minha localização',
        'Enviar a sua localização?',
        'O Vilna vai pedir ao sistema a sua localização aproximada, arredondada a cerca de 10 km, e enviá-la para o Open-Meteo para a previsão. Nada mais é enviado.',
        'Enviar', 'Cancelar', 'Voltar à capital', 'Nada encontrado',
        'Não foi possível encontrar a sua localização. Escreva uma localidade.', 'A minha localização',
        'Dados meteorológicos: Open-Meteo.com (CC BY 4.0)',
        'Os serviços de localização estão desligados nas definições do sistema. «Enviar» liga-os; as outras aplicações continuam a ter de lhe perguntar primeiro.',
        'Não foi possível contactar o Open-Meteo. Verifique a ligação e tente novamente.', 'Amanhã'],
};

export const LANGUAGES = Object.keys(TEXT);

export function languageOf(languageNames) {
    for (const name of languageNames ?? []) {
        const code = languageCode(name);
        if (TEXT[code])
            return code;
    }
    return 'en';
}

// The words of the card settings and of Gloxi's message on its card.
// greetings: morning, afternoon, evening, night; {what} and {time} stand
// for an event and its start.
const MORE_KEYS = ['greetings', 'nextEvent', 'allDayEvent', 'clock', 'cards', 'cardsHint', 'moveUp', 'moveDown',
    'customise', 'look', 'font', 'clockFont', 'systemFont', 'textSize', 'cardTransparency', 'panelTransparency',
    'haloHint', 'border', 'borders', 'corners', 'cornerNames', 'width', 'widths', 'panel', 'panelMode', 'modes',
    'aboveWindows', 'aboveHint', 'revealOnHover', 'hoverHint', 'shortcut', 'tabShow', 'tabHide',
    'clockLayout', 'clockLayouts', 'clockSeconds', 'face', 'faces', 'facePlayer', 'faceWeather', 'faceHint'];
const MORE = {
    en: [['Good morning!', 'Good afternoon!', 'Good evening!', 'Hello!'], 'Next: {what} at {time}.', 'Today: {what}.',
        'Clock', 'Cards', 'Turn cards on or off. To change the order, drag a card or use the arrows.',
        'Move up', 'Move down', 'Set up the widgets…',
        'Look', 'Font', 'Clock font', 'System font', 'Text size', 'Card transparency', 'Panel transparency', 'From 50 % the text gets a soft halo, so it reads on any wallpaper.',
        'Border', ['None', 'Thin', 'Accent colour'], 'Corners', ['Square', 'Rounded', 'Very rounded'], 'Width', ['Narrow', 'Normal', 'Wide'],
        'Panel', 'Mode', ['Always visible', 'Hidden', 'Compact'], 'Over windows', 'Only when always visible; windows do not move aside.', 'Open when the pointer reaches the edge', 'For the hidden and the compact panel.', 'Keyboard shortcut', 'Show the widgets', 'Hide the widgets', 'Layout', ['Big time', 'Time and date in a row', 'Dial', 'Time only', 'Date first'], 'Show seconds', 'Wallpaper style', ['Off (the cards)', 'Big date', 'Glass card', 'Outline', 'Thin clock', 'Tiles', 'Time at the bottom', 'Date as a sentence'], 'Show the player', 'Show the weather', 'Replaces the panel of cards with text drawn on the wallpaper. Needs «Show the widgets».'],
    uk: [['Доброго ранку!', 'Доброго дня!', 'Доброго вечора!', 'Доброї ночі!'], 'Далі: {what} о {time}.', 'Сьогодні: {what}.',
        'Годинник', 'Картки', 'Вмикайте й вимикайте картки. Щоб змінити порядок, перетягніть картку або скористайтеся стрілками.',
        'Вище', 'Нижче', 'Налаштувати віджети…',
        'Вигляд', 'Шрифт', 'Шрифт годинника', 'Системний шрифт', 'Розмір тексту', 'Прозорість карток', 'Прозорість панелі', 'Від 50 % текст отримує м’який ореол, щоб читатися на будь-яких шпалерах.',
        'Рамка', ['Немає', 'Тонка', 'Кольорова'], 'Кути', ['Гострі', 'Заокруглені', 'Дуже заокруглені'], 'Ширина', ['Вузька', 'Звичайна', 'Широка'],
        'Панель', 'Режим', ['Завжди видима', 'Прихована', 'Зменшена'], 'Над вікнами', 'Лише для «Завжди видима»; вікна не посуваються.', 'Розгортати при наведенні на край', 'Для прихованої та зменшеної панелі.', 'Сполучення клавіш', 'Показати віджети', 'Сховати віджети', 'Вигляд', ['Великий час', 'Час і дата в рядок', 'Циферблат', 'Лише час', 'Спершу дата'], 'Показувати секунди', 'Стиль на шпалерах', ['Вимкнено (картки)', 'Велика дата', 'Скляна смужка', 'Контур', 'Тонкий годинник', 'Плитки', 'Час унизу', 'Дата реченням'], 'Показувати плеєр', 'Показувати погоду', 'Замінює панель карток текстом на шпалерах. Потрібно ввімкнути «Показувати віджети».'],
    es: [['¡Buenos días!', '¡Buenas tardes!', '¡Buenas noches!', '¡Hola!'], 'Después: {what} a las {time}.', 'Hoy: {what}.',
        'Reloj', 'Tarjetas', 'Activa o desactiva las tarjetas. Para cambiar el orden, arrastra una tarjeta o usa las flechas.',
        'Subir', 'Bajar', 'Configurar los widgets…',
        'Aspecto', 'Tipo de letra', 'Tipo de letra del reloj', 'Tipo de letra del sistema', 'Tamaño del texto', 'Transparencia de las tarjetas', 'Transparencia del panel', 'A partir del 50 % el texto lleva un halo suave para leerse sobre cualquier fondo.',
        'Borde', ['Ninguno', 'Fino', 'Color de acento'], 'Esquinas', ['Rectas', 'Redondeadas', 'Muy redondeadas'], 'Anchura', ['Estrecha', 'Normal', 'Ancha'],
        'Panel', 'Modo', ['Siempre visible', 'Oculto', 'Compacto'], 'Sobre las ventanas', 'Solo con «Siempre visible»; las ventanas no se apartan.', 'Abrir al llevar el puntero al borde', 'Para el panel oculto y el compacto.', 'Atajo de teclado', 'Mostrar los widgets', 'Ocultar los widgets', 'Diseño', ['Hora grande', 'Hora y fecha en fila', 'Esfera', 'Solo la hora', 'Primero la fecha'], 'Mostrar segundos', 'Estilo sobre el fondo', ['Desactivado (tarjetas)', 'Fecha grande', 'Tarjeta de cristal', 'Contorno', 'Reloj fino', 'Mosaico', 'Hora abajo', 'Fecha como frase'], 'Mostrar el reproductor', 'Mostrar el tiempo', 'Sustituye el panel de tarjetas por texto dibujado sobre el fondo. Requiere «Mostrar los widgets».'],
    pl: [['Dzień dobry!', 'Dzień dobry!', 'Dobry wieczór!', 'Witaj!'], 'Dalej: {what} o {time}.', 'Dziś: {what}.',
        'Zegar', 'Karty', 'Włączaj i wyłączaj karty. Aby zmienić kolejność, przeciągnij kartę lub użyj strzałek.',
        'W górę', 'W dół', 'Ustawienia widżetów…',
        'Wygląd', 'Czcionka', 'Czcionka zegara', 'Czcionka systemowa', 'Rozmiar tekstu', 'Przezroczystość kart', 'Przezroczystość panelu', 'Od 50 % tekst dostaje miękką poświatę, by był czytelny na każdej tapecie.',
        'Obramowanie', ['Brak', 'Cienkie', 'Kolor akcentu'], 'Narożniki', ['Proste', 'Zaokrąglone', 'Mocno zaokrąglone'], 'Szerokość', ['Wąska', 'Zwykła', 'Szeroka'],
        'Panel', 'Tryb', ['Zawsze widoczny', 'Ukryty', 'Zwinięty'], 'Nad oknami', 'Tylko dla „Zawsze widoczny”; okna się nie przesuwają.', 'Rozwijaj po najechaniu na krawędź', 'Dla panelu ukrytego i zwiniętego.', 'Skrót klawiszowy', 'Pokaż widżety', 'Ukryj widżety', 'Układ', ['Duży czas', 'Czas i data w rzędzie', 'Tarcza', 'Tylko czas', 'Najpierw data'], 'Pokazuj sekundy', 'Styl na tapecie', ['Wyłączony (karty)', 'Duża data', 'Szklana karta', 'Kontur', 'Cienki zegar', 'Kafelki', 'Czas na dole', 'Data jako zdanie'], 'Pokaż odtwarzacz', 'Pokaż pogodę', 'Zastępuje panel kart tekstem na tapecie. Wymaga „Pokaż widżety”.'],
    de: [['Guten Morgen!', 'Guten Tag!', 'Guten Abend!', 'Hallo!'], 'Als Nächstes: {what} um {time}.', 'Heute: {what}.',
        'Uhr', 'Karten', 'Karten ein- oder ausschalten. Zum Umordnen eine Karte ziehen oder die Pfeile verwenden.',
        'Nach oben', 'Nach unten', 'Widgets einrichten …',
        'Aussehen', 'Schrift', 'Schrift der Uhr', 'Systemschrift', 'Textgröße', 'Transparenz der Karten', 'Transparenz der Leiste', 'Ab 50 % erhält der Text einen weichen Schein, damit er auf jedem Hintergrund lesbar bleibt.',
        'Rahmen', ['Keiner', 'Dünn', 'Akzentfarbe'], 'Ecken', ['Eckig', 'Abgerundet', 'Stark abgerundet'], 'Breite', ['Schmal', 'Normal', 'Breit'],
        'Leiste', 'Modus', ['Immer sichtbar', 'Versteckt', 'Kompakt'], 'Über den Fenstern', 'Nur bei „Immer sichtbar“; Fenster weichen nicht aus.', 'Beim Zeigen auf den Rand öffnen', 'Für die versteckte und die kompakte Leiste.', 'Tastenkürzel', 'Widgets zeigen', 'Widgets verbergen', 'Anordnung', ['Große Uhrzeit', 'Uhrzeit und Datum in einer Zeile', 'Zifferblatt', 'Nur die Uhrzeit', 'Datum zuerst'], 'Sekunden anzeigen', 'Stil auf dem Hintergrund', ['Aus (Karten)', 'Großes Datum', 'Glaskarte', 'Kontur', 'Dünne Uhr', 'Kacheln', 'Uhrzeit unten', 'Datum als Satz'], 'Player zeigen', 'Wetter zeigen', 'Ersetzt die Kartenleiste durch Text auf dem Hintergrund. Erfordert „Widgets zeigen“.'],
    fr: [['Bonjour !', 'Bonjour !', 'Bonsoir !', 'Bonsoir !'], 'Ensuite : {what} à {time}.', 'Aujourd’hui : {what}.',
        'Horloge', 'Cartes', 'Activez ou désactivez les cartes. Pour changer l’ordre, faites glisser une carte ou utilisez les flèches.',
        'Monter', 'Descendre', 'Configurer les widgets…',
        'Apparence', 'Police', 'Police de l’horloge', 'Police du système', 'Taille du texte', 'Transparence des cartes', 'Transparence du panneau', 'À partir de 50 %, le texte reçoit un halo doux pour rester lisible sur tout fond d’écran.',
        'Bordure', ['Aucune', 'Fine', 'Couleur d’accent'], 'Coins', ['Droits', 'Arrondis', 'Très arrondis'], 'Largeur', ['Étroite', 'Normale', 'Large'],
        'Panneau', 'Mode', ['Toujours visible', 'Masqué', 'Compact'], 'Au-dessus des fenêtres', 'Seulement en « Toujours visible » ; les fenêtres ne se déplacent pas.', 'Ouvrir quand le pointeur atteint le bord', 'Pour le panneau masqué ou compact.', 'Raccourci clavier', 'Afficher les widgets', 'Masquer les widgets', 'Disposition', ['Grande heure', 'Heure et date en ligne', 'Cadran', 'Heure seule', 'Date d’abord'], 'Afficher les secondes', 'Style sur le fond d’écran', ['Désactivé (cartes)', 'Grande date', 'Carte de verre', 'Contour', 'Horloge fine', 'Tuiles', 'Heure en bas', 'Date en phrase'], 'Afficher le lecteur', 'Afficher la météo', 'Remplace le panneau de cartes par du texte sur le fond d’écran. Nécessite « Afficher les widgets ».'],
    it: [['Buongiorno!', 'Buon pomeriggio!', 'Buonasera!', 'Ciao!'], 'Poi: {what} alle {time}.', 'Oggi: {what}.',
        'Orologio', 'Schede', 'Attiva o disattiva le schede. Per cambiare l’ordine, trascina una scheda o usa le frecce.',
        'Sposta su', 'Sposta giù', 'Configura i widget…',
        'Aspetto', 'Carattere', 'Carattere dell’orologio', 'Carattere di sistema', 'Dimensione del testo', 'Trasparenza delle schede', 'Trasparenza del pannello', 'Dal 50 % il testo ha un alone leggero, per leggersi su qualsiasi sfondo.',
        'Bordo', ['Nessuno', 'Sottile', 'Colore d’accento'], 'Angoli', ['Squadrati', 'Arrotondati', 'Molto arrotondati'], 'Larghezza', ['Stretta', 'Normale', 'Larga'],
        'Pannello', 'Modalità', ['Sempre visibile', 'Nascosto', 'Compatto'], 'Sopra le finestre', 'Solo con «Sempre visibile»; le finestre non si spostano.', 'Apri quando il puntatore raggiunge il bordo', 'Per il pannello nascosto e quello compatto.', 'Scorciatoia da tastiera', 'Mostra i widget', 'Nascondi i widget', 'Disposizione', ['Ora grande', 'Ora e data in riga', 'Quadrante', 'Solo l’ora', 'Prima la data'], 'Mostra i secondi', 'Stile sullo sfondo', ['Disattivato (schede)', 'Data grande', 'Scheda di vetro', 'Contorno', 'Orologio sottile', 'Tessere', 'Ora in basso', 'Data come frase'], 'Mostra il lettore', 'Mostra il meteo', 'Sostituisce il pannello di schede con testo sullo sfondo. Richiede «Mostra i widget».'],
    ro: [['Bună dimineața!', 'Bună ziua!', 'Bună seara!', 'Salut!'], 'Urmează: {what} la {time}.', 'Azi: {what}.',
        'Ceas', 'Carduri', 'Porniți sau opriți cardurile. Pentru a schimba ordinea, trageți un card sau folosiți săgețile.',
        'Mută în sus', 'Mută în jos', 'Configurați widgeturile…',
        'Aspect', 'Font', 'Fontul ceasului', 'Fontul sistemului', 'Dimensiunea textului', 'Transparența cardurilor', 'Transparența panoului', 'De la 50 % textul primește un halou discret, ca să se citească pe orice fundal.',
        'Chenar', ['Fără', 'Subțire', 'Culoare de accent'], 'Colțuri', ['Drepte', 'Rotunjite', 'Foarte rotunjite'], 'Lățime', ['Îngustă', 'Normală', 'Lată'],
        'Panou', 'Mod', ['Mereu vizibil', 'Ascuns', 'Compact'], 'Peste ferestre', 'Doar pentru „Mereu vizibil”; ferestrele nu se mută.', 'Deschide când indicatorul ajunge la margine', 'Pentru panoul ascuns și cel compact.', 'Comandă rapidă', 'Arată widgeturile', 'Ascunde widgeturile', 'Aspect', ['Ora mare', 'Ora și data pe un rând', 'Cadran', 'Doar ora', 'Întâi data'], 'Arată secundele', 'Stil pe fundal', ['Dezactivat (carduri)', 'Dată mare', 'Card de sticlă', 'Contur', 'Ceas subțire', 'Dale', 'Ora jos', 'Data ca propoziție'], 'Arată playerul', 'Arată vremea', 'Înlocuiește panoul de carduri cu text pe fundal. Necesită „Arată widgeturile”.'],
    cs: [['Dobré ráno!', 'Dobrý den!', 'Dobrý večer!', 'Ahoj!'], 'Dále: {what} v {time}.', 'Dnes: {what}.',
        'Hodiny', 'Karty', 'Karty zapněte nebo vypněte. Pořadí změníte přetažením karty nebo šipkami.',
        'Posunout nahoru', 'Posunout dolů', 'Nastavit widgety…',
        'Vzhled', 'Písmo', 'Písmo hodin', 'Systémové písmo', 'Velikost textu', 'Průhlednost karet', 'Průhlednost panelu', 'Od 50 % dostane text jemnou záři, aby byl čitelný na každé tapetě.',
        'Okraj', ['Žádný', 'Tenký', 'Barva zvýraznění'], 'Rohy', ['Ostré', 'Zaoblené', 'Hodně zaoblené'], 'Šířka', ['Úzká', 'Běžná', 'Široká'],
        'Panel', 'Režim', ['Vždy viditelný', 'Skrytý', 'Zmenšený'], 'Nad okny', 'Jen pro „Vždy viditelný“; okna neuhýbají.', 'Rozbalit po najetí na okraj', 'Pro skrytý a zmenšený panel.', 'Klávesová zkratka', 'Zobrazit widgety', 'Skrýt widgety', 'Vzhled', ['Velký čas', 'Čas a datum v řádku', 'Ciferník', 'Jen čas', 'Nejdřív datum'], 'Zobrazit sekundy', 'Styl na tapetě', ['Vypnuto (karty)', 'Velké datum', 'Skleněná karta', 'Obrys', 'Tenké hodiny', 'Dlaždice', 'Čas dole', 'Datum jako věta'], 'Zobrazit přehrávač', 'Zobrazit počasí', 'Nahradí panel karet textem na tapetě. Vyžaduje „Zobrazit widgety“.'],
    lt: [['Labas rytas!', 'Laba diena!', 'Labas vakaras!', 'Labas!'], 'Toliau: {what}, {time}.', 'Šiandien: {what}.',
        'Laikrodis', 'Kortelės', 'Įjunkite arba išjunkite korteles. Norėdami pakeisti tvarką, vilkite kortelę arba naudokite rodykles.',
        'Perkelti aukštyn', 'Perkelti žemyn', 'Nustatyti valdiklius…',
        'Išvaizda', 'Šriftas', 'Laikrodžio šriftas', 'Sistemos šriftas', 'Teksto dydis', 'Kortelių skaidrumas', 'Skydelio skaidrumas', 'Nuo 50 % tekstas gauna švelnų švytėjimą, kad būtų įskaitomas ant bet kokio fono.',
        'Rėmelis', ['Nėra', 'Plonas', 'Akcento spalva'], 'Kampai', ['Statūs', 'Užapvalinti', 'Labai užapvalinti'], 'Plotis', ['Siauras', 'Įprastas', 'Platus'],
        'Skydelis', 'Režimas', ['Visada matomas', 'Paslėptas', 'Sutrauktas'], 'Virš langų', 'Tik režimui „Visada matomas“; langai nepasislenka.', 'Išskleisti užvedus žymeklį ant krašto', 'Paslėptam ir sutrauktam skydeliui.', 'Spartusis klavišas', 'Rodyti valdiklius', 'Slėpti valdiklius', 'Išdėstymas', ['Didelis laikas', 'Laikas ir data eilutėje', 'Ciferblatas', 'Tik laikas', 'Pirma data'], 'Rodyti sekundes', 'Stilius ant fono', ['Išjungta (kortelės)', 'Didelė data', 'Stiklo kortelė', 'Kontūras', 'Plonas laikrodis', 'Plytelės', 'Laikas apačioje', 'Data sakiniu'], 'Rodyti grotuvą', 'Rodyti orus', 'Kortelių skydelį pakeičia tekstu ant fono. Reikia įjungti „Rodyti valdiklius“.'],
    ca: [['Bon dia!', 'Bona tarda!', 'Bon vespre!', 'Hola!'], 'Després: {what} a les {time}.', 'Avui: {what}.',
        'Rellotge', 'Targetes', 'Activa o desactiva les targetes. Per canviar l’ordre, arrossega una targeta o usa les fletxes.',
        'Puja', 'Baixa', 'Configura els ginys…',
        'Aspecte', 'Lletra', 'Lletra del rellotge', 'Lletra del sistema', 'Mida del text', 'Transparència de les targetes', 'Transparència del plafó', 'A partir del 50 % el text té un halo suau perquè es llegeixi sobre qualsevol fons.',
        'Vora', ['Cap', 'Fina', 'Color d’accent'], 'Cantonades', ['Rectes', 'Arrodonides', 'Molt arrodonides'], 'Amplada', ['Estreta', 'Normal', 'Ampla'],
        'Plafó', 'Mode', ['Sempre visible', 'Amagat', 'Compacte'], 'Damunt de les finestres', 'Només amb «Sempre visible»; les finestres no s’aparten.', 'Obre quan el punter arriba a la vora', 'Per al plafó amagat i el compacte.', 'Drecera de teclat', 'Mostra els ginys', 'Amaga els ginys', 'Disposició', ['Hora gran', 'Hora i data en fila', 'Esfera', 'Només l’hora', 'Primer la data'], 'Mostra els segons', 'Estil sobre el fons', ['Desactivat (targetes)', 'Data gran', 'Targeta de vidre', 'Contorn', 'Rellotge fi', 'Rajoles', 'Hora a baix', 'Data com a frase'], 'Mostra el reproductor', 'Mostra el temps', 'Substitueix el tauler de targetes per text sobre el fons. Cal «Mostra els ginys».'],
    'ca@valencia': [['Bon dia!', 'Bona vesprada!', 'Bona nit!', 'Hola!'], 'Després: {what} a les {time}.', 'Hui: {what}.',
        'Rellotge', 'Targetes', 'Activa o desactiva les targetes. Per a canviar l’orde, arrossega una targeta o usa les fletxes.',
        'Puja', 'Baixa', 'Configura els ginys…',
        'Aspecte', 'Lletra', 'Lletra del rellotge', 'Lletra del sistema', 'Mida del text', 'Transparència de les targetes', 'Transparència del plafó', 'A partir del 50 % el text té un halo suau perquè es llegeixi sobre qualsevol fons.',
        'Vora', ['Cap', 'Fina', 'Color d’accent'], 'Cantonades', ['Rectes', 'Arrodonides', 'Molt arrodonides'], 'Amplada', ['Estreta', 'Normal', 'Ampla'],
        'Plafó', 'Mode', ['Sempre visible', 'Amagat', 'Compacte'], 'Damunt de les finestres', 'Només amb «Sempre visible»; les finestres no s’aparten.', 'Obre quan el punter arriba a la vora', 'Per al plafó amagat i el compacte.', 'Drecera de teclat', 'Mostra els ginys', 'Amaga els ginys', 'Disposició', ['Hora gran', 'Hora i data en fila', 'Esfera', 'Només l’hora', 'Primer la data'], 'Mostra els segons', 'Estil sobre el fons', ['Desactivat (targetes)', 'Data gran', 'Targeta de vidre', 'Contorn', 'Rellotge fi', 'Rajoles', 'Hora a baix', 'Data com a frase'], 'Mostra el reproductor', 'Mostra el temps', 'Substitueix el tauler de targetes per text sobre el fons. Cal «Mostra els ginys».'],
    gl: [['Bos días!', 'Boas tardes!', 'Boas noites!', 'Ola!'], 'Despois: {what} ás {time}.', 'Hoxe: {what}.',
        'Reloxo', 'Tarxetas', 'Activa ou desactiva as tarxetas. Para cambiar a orde, arrastra unha tarxeta ou usa as frechas.',
        'Subir', 'Baixar', 'Configurar os widgets…',
        'Aspecto', 'Tipo de letra', 'Tipo de letra do reloxo', 'Tipo de letra do sistema', 'Tamaño do texto', 'Transparencia das tarxetas', 'Transparencia do panel', 'Desde o 50 % o texto leva un halo suave para lerse sobre calquera fondo.',
        'Bordo', ['Ningún', 'Fino', 'Cor de acento'], 'Esquinas', ['Rectas', 'Redondeadas', 'Moi redondeadas'], 'Largura', ['Estreita', 'Normal', 'Larga'],
        'Panel', 'Modo', ['Sempre visible', 'Agochado', 'Compacto'], 'Sobre as xanelas', 'Só con «Sempre visible»; as xanelas non se apartan.', 'Abrir cando o punteiro chega ao bordo', 'Para o panel agochado e o compacto.', 'Atallo de teclado', 'Amosar os widgets', 'Agochar os widgets', 'Disposición', ['Hora grande', 'Hora e data nunha fila', 'Mostrador', 'Só a hora', 'Primeiro a data'], 'Amosar os segundos', 'Estilo sobre o fondo', ['Desactivado (tarxetas)', 'Data grande', 'Tarxeta de vidro', 'Contorno', 'Reloxo fino', 'Mosaico', 'Hora abaixo', 'Data como frase'], 'Amosar o reprodutor', 'Amosar o tempo', 'Substitúe o panel de tarxetas por texto sobre o fondo. Precisa «Amosar os trebellos».'],
    eu: [['Egun on!', 'Arratsalde on!', 'Gabon!', 'Kaixo!'], 'Hurrengoa: {what}, {time}.', 'Gaur: {what}.',
        'Erlojua', 'Txartelak', 'Aktibatu edo desaktibatu txartelak. Ordena aldatzeko, arrastatu txartel bat edo erabili geziak.',
        'Igo', 'Jaitsi', 'Konfiguratu widgetak…',
        'Itxura', 'Letra-tipoa', 'Erlojuaren letra-tipoa', 'Sistemaren letra-tipoa', 'Testuaren tamaina', 'Txartelen gardentasuna', 'Panelaren gardentasuna', '% 50etik aurrera testuak distira leun bat du, edozein hormapaperretan irakurtzeko.',
        'Ertza', ['Bat ere ez', 'Mehea', 'Nabarmentze-kolorea'], 'Izkinak', ['Zuzenak', 'Biribilduak', 'Oso biribilduak'], 'Zabalera', ['Estua', 'Arrunta', 'Zabala'],
        'Panela', 'Modua', ['Beti ikusgai', 'Ezkutatuta', 'Trinkoa'], 'Leihoen gainean', '«Beti ikusgai» moduan soilik; leihoak ez dira mugitzen.', 'Ireki erakuslea ertzera iristean', 'Panel ezkutatu eta trinkorako.', 'Lasterbidea', 'Erakutsi widgetak', 'Ezkutatu widgetak', 'Antolaera', ['Ordu handia', 'Ordua eta data lerro batean', 'Esfera', 'Ordua soilik', 'Data lehenik'], 'Erakutsi segundoak', 'Atzeko estiloa', ['Desgaituta (txartelak)', 'Data handia', 'Beirazko txartela', 'Eskema', 'Erloju mehea', 'Lauzak', 'Ordua behean', 'Data esaldi gisa'], 'Erakutsi erreproduzigailua', 'Erakutsi eguraldia', 'Txartel-panela atzeko planoko testuarekin ordezkatzen du. «Erakutsi trepetak» behar du.'],
    pt: [['Bom dia!', 'Boa tarde!', 'Boa noite!', 'Olá!'], 'A seguir: {what} às {time}.', 'Hoje: {what}.',
        'Relógio', 'Cartões', 'Ligue ou desligue os cartões. Para mudar a ordem, arraste um cartão ou use as setas.',
        'Mover para cima', 'Mover para baixo', 'Configurar os widgets…',
        'Aspeto', 'Tipo de letra', 'Tipo de letra do relógio', 'Tipo de letra do sistema', 'Tamanho do texto', 'Transparência dos cartões', 'Transparência do painel', 'A partir de 50 % o texto ganha um halo suave para se ler sobre qualquer fundo.',
        'Contorno', ['Nenhum', 'Fino', 'Cor de destaque'], 'Cantos', ['Retos', 'Arredondados', 'Muito arredondados'], 'Largura', ['Estreita', 'Normal', 'Larga'],
        'Painel', 'Modo', ['Sempre visível', 'Oculto', 'Compacto'], 'Sobre as janelas', 'Só com «Sempre visível»; as janelas não se afastam.', 'Abrir quando o ponteiro chega à borda', 'Para o painel oculto e o compacto.', 'Atalho de teclado', 'Mostrar os widgets', 'Ocultar os widgets', 'Disposição', ['Hora grande', 'Hora e data numa linha', 'Mostrador', 'Só a hora', 'Primeiro a data'], 'Mostrar segundos', 'Estilo sobre o fundo', ['Desligado (cartões)', 'Data grande', 'Cartão de vidro', 'Contorno', 'Relógio fino', 'Mosaico', 'Hora em baixo', 'Data como frase'], 'Mostrar o leitor', 'Mostrar o tempo', 'Substitui o painel de cartões por texto sobre o fundo. Requer «Mostrar os widgets».'],
};

// languageNames: GLib.get_language_names(), most wanted first.
export function widgetText(languageNames) {
    const code = languageOf(languageNames);
    return {
        ...Object.fromEntries(KEYS.map((key, i) => [key, TEXT[code][i]])),
        ...Object.fromEntries(MORE_KEYS.map((key, i) => [key, MORE[code][i]])),
    };
}

export function checkTables() {
    return LANGUAGES.filter(code => TEXT[code].length !== KEYS.length || MORE[code]?.length !== MORE_KEYS.length);
}

// The cards of the widget column, top to bottom by default, and the key
// that turns each on (the weather keeps its older key).
export const CARDS = ['clock', 'gloxi', 'calendar', 'weather', 'backup', 'hardware'];
export const CARD_KEYS = {
    clock: 'widget-clock', gloxi: 'widget-gloxi', calendar: 'widget-calendar', weather: 'weather', backup: 'widget-backup',
    hardware: 'widget-hardware',
};

// widgets-order as stored: whatever it holds, every card once, known ones
// only, those it leaves out after it in the default order.
export function cardOrder(stored) {
    const known = (Array.isArray(stored) ? stored : []).filter(id => CARDS.includes(id));
    const order = [...new Set(known)];
    return [...order, ...CARDS.filter(id => !order.includes(id))];
}

// The order with the card id moved to index (clamped); for the arrows
// and for dragging in the preferences.
export function placeCard(stored, id, index) {
    const order = cardOrder(stored);
    const from = order.indexOf(id);
    if (from < 0)
        return order;
    order.splice(from, 1);
    const to = Math.max(0, Math.min(order.length, Math.trunc(Number(index) || 0)));
    order.splice(to, 0, id);
    return order;
}

// How long Gloxi's own last notification stays on its card.
export const NOTICE_HOURS = 12;
export const MESSAGE_CHARS = 160;

function shorten(text, max = MESSAGE_CHARS) {
    const s = String(text ?? '').replace(/\s+/g, ' ').trim();
    return s.length > max ? `${s.slice(0, max - 1).trimEnd()}…` : s;
}

// The part of the day for a greeting: 0 morning (5–12), 1 afternoon
// (12–18), 2 evening (18–23), 3 night.
export function dayPart(hour) {
    if (hour >= 5 && hour < 12)
        return 0;
    if (hour >= 12 && hour < 18)
        return 1;
    if (hour >= 18 && hour < 23)
        return 2;
    return 3;
}

// The message on Gloxi's card. now: a Date; notice: Gloxi's last
// notification {title, body, time: Date} or null; events: todayEvents();
// weather: {temp, kind} (kind: words of the sky) or null; time: Date →
// "HH:MM"; t: widgetText(). Gloxi's own fresh notification first; else a
// greeting, in the morning with the next event and the weather, later
// with "How can I help?".
export function gloxiMessage({now, notice = null, events = [], weather = null, time = d => String(d), t}) {
    if (notice?.time instanceof Date && now - notice.time >= 0 && now - notice.time < NOTICE_HOURS * 3600000) {
        const title = shorten(notice.title);
        const body = shorten(notice.body);
        const text = title && body && title !== 'Gloxi' ? `${title}: ${body}` : body || title;
        if (text)
            return {text: shorten(text), fromGloxi: true};
    }
    const part = dayPart(now.getHours());
    const words = [t.greetings[part]];
    if (part === 0) {
        const next = (events ?? []).find(e => !e.allDay && e.start >= now) ?? (events ?? []).find(e => e.allDay);
        if (next) {
            words.push(next.allDay
                ? t.allDayEvent.replace('{what}', next.summary)
                : t.nextEvent.replace('{what}', next.summary).replace('{time}', time(next.start)));
        }
        if (weather && Number.isFinite(weather.temp) && weather.kind)
            words.push(`${weather.kind}, ${weather.temp}°.`);
        if (words.length === 1)
            words.push(t.help);
    } else {
        words.push(t.help);
    }
    return {text: shorten(words.join(' '), MESSAGE_CHARS * 2), fromGloxi: false};
}

// events: GNOME Shell calendar events ({date, end: Date, summary}) for
// today; now: a Date. Returns what is still ahead or going on today, at
// most MAX_EVENTS, as {summary, start, end, allDay}.
export function todayEvents(events, now, max = MAX_EVENTS) {
    const dayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    return (events ?? [])
        .filter(e => e?.date instanceof Date && e?.end instanceof Date && e.end > now)
        .map(e => ({
            summary: String(e.summary ?? '').trim() || '…',
            start: e.date,
            end: e.end,
            allDay: e.date <= dayStart && e.end - e.date >= 86400000 - 1000,
        }))
        .sort((a, b) => Number(b.allDay) - Number(a.allDay) || a.start - b.start)
        .slice(0, Math.max(0, max));
}
