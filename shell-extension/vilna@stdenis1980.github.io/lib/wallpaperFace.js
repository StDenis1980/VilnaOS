// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The «face» of the desktop: the date, time, weather and the music
// player drawn as text on the wallpaper, with no cards (pure logic, no
// GNOME imports, so that node can test it). Mockups
// design/desktop/2026-12-07-data-pohoda-pleier/ (Denys, 7.12.2026):
// - date:     «Big date»: the day of the month huge and see-through at the
//             top left, the month over it, the weekday under the month
//             (horizontal), then the time, the weather and the player;
// - time:     «Time at the bottom»: the time huge and see-through at the
//             bottom left, the weekday and date and the weather under it,
//             then the player;
// - sentence: «Date as a sentence»: «Monday, 7 December» in large light
//             type at the top left, the weather in words, the player.
// The idea is common to desktop widget styles; no skin or wallpaper of
// anyone else is used.

export const FACES = ['off', 'date', 'time', 'sentence'];
export const FACE_DEFAULT = 'off';

export function faceName(stored) {
    return FACES.includes(stored) ? stored : FACE_DEFAULT;
}

// Where the block goes in the monitor's work area: the top left for the
// big date and the sentence, the bottom left for the time. The logo of
// Vilna sits in the bottom left corner of the wallpapers, so the bottom
// block keeps clear of it.
export const MARGIN = 46;
export const LOGO_CLEARANCE = 96;

export function facePlacement(style, monitor, height) {
    const x = monitor.x + MARGIN;
    if (faceName(style) === 'time')
        return {x, y: monitor.y + monitor.height - LOGO_CLEARANCE - height};
    return {x, y: monitor.y + MARGIN};
}

// 7 -> '07'.
export function dayNumber(day) {
    return String(Math.max(0, Math.floor(Number(day) || 0))).padStart(2, '0');
}

// The weather in one line: «9° · Partly cloudy» and, when known, the
// day's range. weather: {temp, kind, high, low} or null.
export function weatherLine(weather, {range = false} = {}) {
    if (!weather || !Number.isFinite(weather.temp))
        return null;
    const parts = [`${weather.temp}°`];
    if (weather.kind)
        parts.push(weather.kind);
    if (range && Number.isFinite(weather.high) && Number.isFinite(weather.low))
        parts.push(`↑${weather.high}° ↓${weather.low}°`);
    return parts.join(' · ');
}

// The player to show: one that plays, else one that is paused, else none.
// players: [{name, status, title, artists}].
export function pickPlayer(players) {
    const list = Array.isArray(players) ? players : [];
    return list.find(p => p.status === 'Playing') ?? list.find(p => p.status === 'Paused') ?? null;
}

// MPRIS Metadata ({'xesam:title': 'Song', 'xesam:artist': ['Name']}, plain
// values already) -> {title, artists}.
export function trackOf(metadata) {
    const title = metadata?.['xesam:title'];
    const artist = metadata?.['xesam:artist'];
    const artists = Array.isArray(artist) ? artist : typeof artist === 'string' ? [artist] : [];
    return {
        title: typeof title === 'string' ? title : '',
        artists: artists.filter(a => typeof a === 'string' && a),
    };
}

export function trackLine(player, max = 60) {
    if (!player || !player.title)
        return null;
    const text = [player.title, player.artists?.join(', ')].filter(Boolean).join(' · ');
    return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

// Heights (0 to 1) of the equalizer bars at a step of the animation. The
// bars only move while a track plays; they are drawn for the look and do
// not follow the sound. Stays still (low bars) when nothing plays.
export function barHeights(count, step, playing) {
    return Array.from({length: count}, (_, i) => {
        if (!playing)
            return 0.15;
        const wave = Math.sin((i * 0.9) + step * 0.7) + Math.sin((i * 0.37) - step * 1.3);
        return 0.2 + 0.8 * (wave + 2) / 4;
    });
}
