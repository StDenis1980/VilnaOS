// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    BAR_FIELD, CARD_KEYS, CARD_TEXT, backDays, barLayout, cardText, dayName, frontCells, parseDays, windArrow,
} from '../vilna@stdenis1980.github.io/lib/weatherCard.js';

const daily = n => ({
    time: Array.from({length: n}, (_, i) => `2026-12-${String(22 + i).padStart(2, '0')}`),
    weather_code: Array(n).fill(61),
    temperature_2m_max: Array.from({length: n}, (_, i) => 18 - i),
    temperature_2m_min: Array(n).fill(5),
    precipitation_probability_max: Array(n).fill(40),
});
const dates = list => list.map(d => d.date.slice(8));
const selected = list => list.filter(d => d.selected).map(d => d.date.slice(8));

test('the back shows today and the days after it, or the asked date in the middle', () => {
    const days = parseDays(daily(9));
    assert.deepEqual([dates(backDays(days))[0], selected(backDays(days))], ['22', ['22']]);
    assert.deepEqual(dates(backDays(days, '2026-12-23'))[0], '22', 'no days before today');
    const middle = backDays(days, '2026-12-26');
    assert.deepEqual([dates(middle), selected(middle)], [['23', '24', '25', '26', '27', '28', '29'], ['26']]);
    assert.deepEqual(dates(backDays(days, '2026-12-30')).at(-1), '30', 'stops where the forecast ends');
});

test('a day with anything missing is left out', () => {
    const broken = daily(3);
    broken.temperature_2m_max[1] = null;
    assert.deepEqual(dates(parseDays(broken)), ['22', '24']);
    assert.deepEqual(parseDays(undefined), []);
});

test('the bars stay inside their field, warmer days higher', () => {
    const bars = barLayout(parseDays(daily(7)));
    assert.ok(bars.every(b => b.top >= 0 && b.top + b.height <= BAR_FIELD));
    assert.ok(bars[0].top < bars[6].top);
    assert.ok(barLayout([{high: 3, low: 3}]).every(b => b.height > 0));
});

test('the words are complete and missing values show a dash', () => {
    for (const [code, words] of Object.entries(CARD_TEXT))
        assert.equal(words.length, CARD_KEYS.length, code);
    const cells = frontCells({feels: 14, humidity: null, wind: 18, gusts: 34, precip: 0, windDirection: 315},
        cardText('uk'));
    assert.deepEqual(cells.map(c => c[1]), ['14°', '—', '18 км/год', '34 км/год', '0 мм', 'Пн-Зх ↘']);
    assert.equal(windArrow(0), '↓', 'a north wind blows south');
    assert.deepEqual(dayName('2026-12-22', 'uk'), {weekday: 'Вт', day: '22'});
});
