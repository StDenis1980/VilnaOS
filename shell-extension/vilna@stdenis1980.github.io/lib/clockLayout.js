// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The layouts of the clock card (pure logic, no GNOME imports, so that
// node can test it). Plan «Віджети Вільна», stage 4, mockup
// 2-clock-variants.png (Denys, 4.12.2026):
// A big: the time large, the date under it (as before);
// B row: a smaller time with the weekday and the date beside it;
// C dial: a drawn dial with hands, the weekday, the date and the time;
// D time: the time only, very large; no date, no alarm, no zones;
// E date: the day of the month in the accent colour, the weekday, the
//   month and the time beside it.
// The alarm and the other zones show in every layout but D, when they are
// on. «Seconds» adds them to the time (and a hand to the dial).

export const LAYOUTS = ['big', 'row', 'dial', 'time', 'date'];
export const LAYOUT_DEFAULT = 'big';

export function layoutName(stored) {
    return LAYOUTS.includes(stored) ? stored : LAYOUT_DEFAULT;
}

// What the head of the card (above the alarm and zone rows) is made of:
// timeSize: the size class of the time ('big', 'medium', 'huge'), or null
// when the time is one of the text lines; dial, number: the drawn dial and
// the big day number; lines: which date parts follow, in order (weekday,
// date = «Friday, 4 December», dayMonth = «4 December», month, time);
// horizontal: the pieces stand side by side; rows: the alarm and zones.
export function clockParts(layout) {
    switch (layoutName(layout)) {
    case 'row':
        return {timeSize: 'medium', dial: false, number: false, lines: ['weekday', 'dayMonth'], horizontal: true, rows: true};
    case 'dial':
        return {timeSize: null, dial: true, number: false, lines: ['weekday', 'dayMonth', 'time'], horizontal: true, rows: true};
    case 'time':
        return {timeSize: 'huge', dial: false, number: false, lines: [], horizontal: false, rows: false};
    case 'date':
        return {timeSize: null, dial: false, number: true, lines: ['weekday', 'month', 'time'], horizontal: true, rows: true};
    default:
        return {timeSize: 'big', dial: false, number: false, lines: ['date'], horizontal: false, rows: true};
    }
}

// Hand angles in degrees clockwise from 12 o'clock; the hour hand moves
// with the minutes, the minute hand with the seconds.
export function dialAngles(hour, minute, second = 0) {
    return {
        hour: ((hour % 12) + minute / 60 + second / 3600) * 30,
        minute: (minute + second / 60) * 6,
        second: second * 6,
    };
}

// The time as text: 24 or 12 hours, with seconds when asked.
export function timeText({hour, minute, second}, {twelve = false, seconds = false} = {}) {
    const pad = n => String(n).padStart(2, '0');
    const h = twelve ? (hour % 12 || 12) : hour;
    const hh = twelve ? String(h) : pad(h);
    return `${hh}:${pad(minute)}${seconds ? `:${pad(second)}` : ''}`;
}
