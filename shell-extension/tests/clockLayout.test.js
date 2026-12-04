// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';
import {LAYOUTS, LAYOUT_DEFAULT, layoutName, clockParts, dialAngles, timeText}
    from '../vilna@stdenis1980.github.io/lib/clockLayout.js';

test('an unknown layout falls back to the default', () => {
    assert.equal(layoutName('nonsense'), LAYOUT_DEFAULT);
    assert.equal(layoutName(null), LAYOUT_DEFAULT);
    for (const l of LAYOUTS)
        assert.equal(layoutName(l), l);
});

test('every layout has parts; only the time-only layout drops the alarm and zones', () => {
    for (const l of LAYOUTS) {
        const p = clockParts(l);
        assert.equal(p.rows, l !== 'time', l);
    }
    assert.equal(clockParts('time').lines.length, 0);
    assert.ok(clockParts('time').timeSize === 'huge');
});

test('the time is large in the default and time layouts, smaller in the row', () => {
    const order = ['medium', 'big', 'huge'];
    assert.ok(order.indexOf(clockParts('row').timeSize) < order.indexOf(clockParts('big').timeSize));
    assert.ok(order.indexOf(clockParts('big').timeSize) < order.indexOf(clockParts('time').timeSize));
});

test('the dial and the day number belong to their layouts only', () => {
    assert.ok(clockParts('dial').dial && !clockParts('date').dial);
    assert.ok(clockParts('date').number && !clockParts('dial').number);
    assert.equal(clockParts('dial').timeSize, null);
});

test('hands: the hour hand moves with the minutes, the minute hand with the seconds', () => {
    const a = dialAngles(3, 0, 0);
    assert.ok(Math.abs(a.hour - 90) < 1e-9 && a.minute === 0);
    assert.ok(dialAngles(3, 30).hour > dialAngles(3, 0).hour);
    assert.ok(dialAngles(3, 30, 30).minute > dialAngles(3, 30, 0).minute);
    assert.equal(dialAngles(12, 0).hour, 0);
    assert.ok(dialAngles(0, 0, 15).second > 0);
});

test('the time text: 24 or 12 hours, with seconds when asked', () => {
    const t = {hour: 14, minute: 5, second: 9};
    assert.equal(timeText(t), '14:05');
    assert.equal(timeText(t, {seconds: true}), '14:05:09');
    assert.equal(timeText(t, {twelve: true}), '2:05');
    assert.equal(timeText({hour: 0, minute: 7, second: 0}, {twelve: true}), '12:07');
});
