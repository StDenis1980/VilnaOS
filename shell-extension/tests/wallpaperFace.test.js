// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    FACES, barHeights, dayNumber, faceName, facePlacement, pickPlayer, trackLine, trackOf, weatherLine, LOGO_CLEARANCE, faceScale, rangeLine, tomorrowLine,
} from '../vilna@stdenis1980.github.io/lib/wallpaperFace.js';

test('an unknown style is off', () => {
    assert.equal(faceName('sentence'), 'sentence');
    assert.equal(faceName('cards'), 'off');
    assert.ok(FACES.includes(faceName(undefined)));
});

test('the bottom block keeps above the logo, the big date stands in the middle, the sentence at the top', () => {
    const monitor = {x: 100, y: 0, width: 1920, height: 1080};
    const top = facePlacement('sentence', monitor, 300);
    const bottom = facePlacement('time', monitor, 200);
    const date = facePlacement('date', monitor, 500);
    assert.ok(date.y > top.y && date.y + 500 < monitor.height - LOGO_CLEARANCE, 'the big date is in the middle');
    assert.ok(bottom.y > top.y);
    assert.ok(bottom.y + 200 <= monitor.height - LOGO_CLEARANCE + 1);
    assert.ok(top.x > monitor.x && bottom.x === top.x);
});

test('the day number has two digits', () => {
    assert.equal(dayNumber(7), '07');
    assert.equal(dayNumber(24), '24');
    assert.equal(dayNumber('x'), '00');
});

test('the weather line has the range only when asked and known', () => {
    const w = {temp: 9, kind: 'Rain', high: 12, low: 4};
    assert.equal(weatherLine(w), '9° · Rain');
    assert.equal(weatherLine(w, {range: true}), '9° · Rain · ↑12° ↓4°');
    assert.equal(weatherLine({temp: 9, kind: 'Rain', high: null, low: null}, {range: true}), '9° · Rain');
    assert.equal(weatherLine(null), null);
});

test('a playing player wins over a paused one, and none gives null', () => {
    const paused = {name: 'a', status: 'Paused', title: 'A'};
    const playing = {name: 'b', status: 'Playing', title: 'B'};
    assert.equal(pickPlayer([paused, playing]), playing);
    assert.equal(pickPlayer([paused]), paused);
    assert.equal(pickPlayer([{name: 'c', status: 'Stopped'}]), null);
    assert.equal(pickPlayer(undefined), null);
});

test('the track line joins title and artists and is cut when long', () => {
    assert.equal(trackLine({title: 'Vital Signs', artists: ['Azxal']}), 'Vital Signs · Azxal');
    assert.equal(trackLine({title: 'Song', artists: []}), 'Song');
    assert.equal(trackLine({title: '', artists: ['X']}), null);
    assert.ok(trackLine({title: 'x'.repeat(200), artists: []}, 20).length <= 20);
    assert.deepEqual(trackOf({'xesam:title': 'T', 'xesam:artist': ['A', 'B']}), {title: 'T', artists: ['A', 'B']});
    assert.deepEqual(trackOf(null), {title: '', artists: []});
});

test('the bars move while playing and rest when not', () => {
    const rest = barHeights(10, 3, false);
    assert.ok(rest.every(h => h < 0.3));
    const a = barHeights(10, 1, true);
    const b = barHeights(10, 2, true);
    assert.notDeepEqual(a, b);
    assert.ok([...a, ...b].every(h => h >= 0.2 && h <= 1));
});

test('the big date follows the size of the screen', () => {
    assert.equal(faceScale(1080), 1);
    assert.equal(faceScale(2160), 2);
    assert.equal(faceScale(300), 0.6, 'not smaller than 0.6');
    assert.equal(faceScale(10000), 2.5, 'not bigger than 2.5');
    assert.equal(faceScale(undefined), 1);
});

test('the range line of the weather', () => {
    assert.equal(rangeLine({high: 17, low: 10}), '↑17° ↓10°');
    assert.equal(rangeLine({high: 3, low: -2}), '↑3° ↓-2°');
    assert.equal(rangeLine({temp: 9}), null);
    assert.equal(rangeLine(null), null);
});

test('the line about tomorrow', () => {
    const w = {temp: 9, tomorrow: {high: 14, low: 8, kind: 'Дощ'}};
    assert.equal(tomorrowLine(w, 'Завтра'), 'Завтра 14° · дощ');
    assert.equal(tomorrowLine({tomorrow: {high: 0}}, 'Tomorrow'), 'Tomorrow 0°');
    assert.equal(tomorrowLine({temp: 9}, 'Завтра'), null);
    assert.equal(tomorrowLine(w, ''), null);
});

test('every style of the mock-ups is known, and each has sizes', () => {
    for (const name of ['off', 'date', 'glass', 'contour', 'thin', 'tiles', 'time', 'sentence']) {
        assert.ok(FACES.includes(name), name);
        assert.equal(faceName(name), name);
    }
    assert.equal(FACES.length, 8);
});
