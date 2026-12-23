// SPDX-License-Identifier: GPL-3.0-or-later
import assert from 'node:assert/strict';
import {test} from 'node:test';

import {
    PANEL_COMPACT_HEIGHT, PANEL_MIN_HEIGHT, clearOfStrip, dockMonitor, dockStrip, dockWidth, drawsOwnLayoutHint,
    indicatorAnchor, indicatorPosition, isUnreportedCursor, monitorAt, panelRect, underFieldOffset, underFieldPosition,
} from '../vilna@stdenis1980.github.io/lib/geometry.js';

const fhd = {x: 0, y: 0, width: 1920, height: 1080};
const second = {x: 1920, y: 0, width: 1280, height: 1024};

test('the monitor under a point', () => {
    assert.equal(monitorAt([fhd, second], 2000, 10), second);
    assert.equal(monitorAt([fhd, second], -5, -5), fhd);
    assert.equal(monitorAt([], 0, 0), null);
});

test('the indicator sits below the cursor', () => {
    const cursor = {x: 500, y: 300, width: 1, height: 20};
    assert.deepEqual(indicatorPosition(cursor, {width: 40, height: 24}, fhd), {x: 500, y: 326});
});

test('the indicator stays on screen', () => {
    const size = {width: 40, height: 24};
    // Bottom edge: it goes above the cursor.
    assert.deepEqual(indicatorPosition({x: 10, y: 1070, width: 1, height: 8}, size, fhd), {x: 10, y: 1040});
    // Right edge.
    assert.deepEqual(indicatorPosition({x: 1910, y: 100, width: 1, height: 20}, size, fhd), {x: 1880, y: 126});
});

test('junk cursor values do not throw', () => {
    const p = indicatorPosition({x: NaN, y: Infinity}, {width: -3}, fhd);
    assert.ok(Number.isFinite(p.x) && Number.isFinite(p.y));
    assert.deepEqual(indicatorPosition(null, null, null), {x: 0, y: 6});
});

test('strip width: a sixth or a third, at least 320 px, at most half', () => {
    assert.equal(dockWidth(1920, 'one-sixth'), 320);
    assert.equal(dockWidth(3840, 'one-sixth'), 640);
    assert.equal(dockWidth(1920, 'one-third'), 640);
    assert.equal(dockWidth(1366, 'one-sixth'), 320);
    assert.equal(dockWidth(500, 'one-sixth'), 250);
    assert.equal(dockWidth(1920, 'nonsense'), 320);
});

test('the strip starts below the top bar at the right edge', () => {
    const workArea = {x: 0, y: 32, width: 1920, height: 1048};
    assert.deepEqual(dockStrip(fhd, workArea, 'one-third'), {x: 1280, y: 32, width: 640, height: 1048});
});

test('strip on a second monitor, without or with a strange work area', () => {
    assert.deepEqual(dockStrip(second, null, 'one-sixth'), {x: 2880, y: 0, width: 320, height: 1024});
    assert.deepEqual(dockStrip(second, {x: 0, y: 5000, width: 1, height: 1}), {x: 2880, y: 0, width: 320, height: 1024});
    assert.equal(dockStrip(null, null), null);
    assert.equal(dockStrip({x: 0, y: 0, width: 0, height: 0}, null), null);
});

// The work area of a 1920x1080 monitor under a 32 px top bar.
const wa = {x: 0, y: 32, width: 1920, height: 1048};

test('panel: a sixth or a third, the whole height, at the right edge', () => {
    assert.deepEqual(panelRect(wa, 'one-sixth', null), {x: 1592, y: 40, width: 320, height: 1032});
    assert.deepEqual(panelRect(wa, 'one-third', null), {x: 1272, y: 40, width: 640, height: 1032});
});

test('panel: compact sits at the bottom right', () => {
    assert.deepEqual(panelRect(wa, 'compact', {width: 900, height: 900}),
        {x: 1592, y: 1080 - 8 - PANEL_COMPACT_HEIGHT, width: 320, height: PANEL_COMPACT_HEIGHT});
});

test('panel: custom keeps the window size, clamped to the screen', () => {
    assert.deepEqual(panelRect(wa, 'custom', {width: 500, height: 700}), {x: 1412, y: 40, width: 500, height: 700});
    assert.deepEqual(panelRect(wa, 'custom', {width: 5000, height: 5000}), {x: 8, y: 40, width: 1904, height: 1032});
    assert.equal(panelRect(wa, 'custom', {width: 400, height: 3}).height, PANEL_MIN_HEIGHT);
});

test('panel: a second monitor to the right', () => {
    const r = panelRect({x: 1920, y: 0, width: 1280, height: 1024}, 'one-sixth', null);
    assert.deepEqual(r, {x: 1920 + 1280 - 8 - 320, y: 8, width: 320, height: 1008});
});

test('panel: junk does not throw and stays finite', () => {
    for (const args of [[null, null, null], [{width: NaN, height: -1}, 'what', {width: Infinity}],
        [{x: 0, y: 0, width: 10, height: 10}, 'compact', null]]) {
        const r = panelRect(...args);
        for (const v of Object.values(r))
            assert.ok(Number.isFinite(v), JSON.stringify(args));
        assert.ok(r.width >= 1 && r.height >= 1);
    }
    // An unknown size falls back to a sixth.
    assert.deepEqual(panelRect(wa, 'half', null), panelRect(wa, 'one-sixth', null));
});

test('typing does not move the indicator: it stays where the text starts', () => {
    const start = {x: 300, y: 200, width: 1, height: 18};
    let anchor = indicatorAnchor(null, start);
    for (const x of [309, 318, 327, 336])
        anchor = indicatorAnchor(anchor, {x, y: 200, width: 1, height: 18});
    assert.deepEqual(anchor, start);
    // Deleting back does not move it either.
    assert.deepEqual(indicatorAnchor(anchor, {x: 300, y: 200, width: 1, height: 18}), start);
});

test('the next field moves the anchor there', () => {
    const first = {x: 300, y: 200, width: 1, height: 18};
    const next = {x: 300, y: 258, width: 1, height: 18};
    assert.deepEqual(indicatorAnchor(first, next), next);
    assert.deepEqual(indicatorAnchor(first, null), first);
    assert.equal(indicatorAnchor(null, null), null);
});

test('an empty cursor rectangle is no place: the indicator is not sent to the corner', () => {
    const empty = {x: 0, y: 0, width: 0, height: 0};
    assert.ok(isUnreportedCursor(empty));
    assert.ok(!isUnreportedCursor({x: 0, y: 0, width: 1, height: 18}));
    assert.equal(indicatorAnchor(null, empty), null);
    const start = {x: 300, y: 200, width: 1, height: 18};
    assert.deepEqual(indicatorAnchor(start, empty), start);
});

test('the installer draws its own layout hint', () => {
    assert.ok(drawsOwnLayoutHint('io.github.stdenis1980.VilnaInstaller'));
    assert.ok(drawsOwnLayoutHint('io.github.stdenis1980.VilnaInstaller.Confirm'));
    assert.ok(!drawsOwnLayoutHint('org.gnome.Settings'));
    assert.ok(!drawsOwnLayoutHint(null));
});

test('the Gloxi strip opens where the person works, else on the primary monitor', () => {
    assert.equal(dockMonitor([1, 0], 2, 0), 1);
    assert.equal(dockMonitor([undefined, 1], 2, 0), 1);
    assert.equal(dockMonitor([5, -1, 0.5, null], 2, 0), 0);
    assert.equal(dockMonitor([], 3, 2), 2);
});

test('a window under the Gloxi strip moves left of it, and narrows only when it must', () => {
    const area = {x: 0, y: 32, width: 1920, height: 1048};
    const strip = dockStrip(fhd, area);
    const fits = clearOfStrip({x: 1000, y: 100, width: 800, height: 500}, strip, area);
    assert.equal(fits.x + fits.width, strip.x);
    assert.equal(fits.width, 800);
    const wide = clearOfStrip({x: 200, y: 60, width: 1700, height: 900}, strip, area);
    assert.ok(wide.x >= area.x && wide.x + wide.width <= strip.x && wide.width < 1700);
    const fixed = clearOfStrip({x: 200, y: 60, width: 1700, height: 900}, strip, area, false);
    assert.equal(fixed.width, 1700);
    assert.ok(fixed.x < 200);
    assert.equal(clearOfStrip({x: 100, y: 100, width: 800, height: 500}, strip, area), null);
    // On the second monitor, the work area's left edge is that monitor's.
    const area2 = {x: 1920, y: 0, width: 1280, height: 1024};
    const strip2 = dockStrip(second, area2);
    const there = clearOfStrip({x: 2000, y: 0, width: 1200, height: 600}, strip2, area2);
    assert.ok(there.x >= second.x && there.x + there.width <= strip2.x);
});

test('the indicator sits under a password field by the field\'s own height', () => {
    assert.equal(underFieldOffset(40), 46);
    assert.equal(underFieldOffset(40.4, 8), 48);
    for (const bad of [undefined, null, NaN, -5, Infinity])
        assert.ok(Number.isFinite(underFieldOffset(bad, bad)));
    assert.equal(underFieldOffset(-5, -3), 0);
});

test('the indicator goes under the field by its place on the screen', () => {
    // The login screen's field: 608,447, 320x45 (KLX, 21.12).
    assert.deepEqual(underFieldPosition({x: 608, y: 447, width: 320, height: 45}), {x: 608, y: 498});
    assert.deepEqual(underFieldPosition({x: 10.4, y: 20.4, width: 5, height: 40}, 8), {x: 10, y: 68});
    for (const bad of [null, undefined, {}, {x: NaN, y: Infinity, height: NaN}]) {
        const {x, y} = underFieldPosition(bad);
        assert.ok(Number.isFinite(x) && Number.isFinite(y));
    }
});
