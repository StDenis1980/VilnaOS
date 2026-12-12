// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    FACES, barHeights, dayNumber, faceName, facePlacement, pickPlayer, trackLine, trackOf, weatherLine, LOGO_CLEARANCE,
} from '../vilna@stdenis1980.github.io/lib/wallpaperFace.js';

test('an unknown style is off', () => {
    assert.equal(faceName('sentence'), 'sentence');
    assert.equal(faceName('cards'), 'off');
    assert.ok(FACES.includes(faceName(undefined)));
});

test('the bottom block keeps above the logo, the others start at the top', () => {
    const monitor = {x: 100, y: 0, width: 1920, height: 1080};
    const top = facePlacement('date', monitor, 300);
    const bottom = facePlacement('time', monitor, 200);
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
