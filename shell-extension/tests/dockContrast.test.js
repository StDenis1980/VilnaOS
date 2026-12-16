// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {dockStylesheet, glassAlpha} from '../vilna@stdenis1980.github.io/lib/dock.js';
import {
    MAX_BOOST, MIN_CONTRAST, bandInImage, contrastPlan, contrastRatio, dockBand, effectiveTransparency, firstFileOfXml, luminance,
    sampleBand, visibleRegion, worstContrast,
} from '../vilna@stdenis1980.github.io/lib/dockContrast.js';

const fill = (rgb, n = 50) => Array.from({length: n}, () => rgb);
const MID = [128, 128, 128];

test('black and white are the WCAG extremes', () => {
    assert.ok(Math.abs(contrastRatio(luminance([255, 255, 255]), luminance([0, 0, 0])) - 21) < 1e-9);
});

test('a wallpaper the icons already read on needs nothing', () => {
    // Dark style, icons are light: a near-black wallpaper is fine.
    const plan = contrastPlan(fill([5, 8, 15]), 'vilna-dark', 100);
    assert.equal(plan.boost, 0);
    assert.equal(plan.halo, false);
    assert.ok(plan.contrast >= MIN_CONTRAST);
    // Light style, icons are dark: a pale wallpaper is fine.
    assert.equal(contrastPlan(fill([250, 247, 240]), 'vilna-light', 100).boost, 0);
});

test('the wrong wallpaper for the style gets glass, and reads afterwards', () => {
    // Dark style over bright wallpaper with the glass fully clear.
    const pixels = fill([240, 240, 240]);
    assert.ok(worstContrast(pixels, 'vilna-dark', 0) < MIN_CONTRAST);
    const plan = contrastPlan(pixels, 'vilna-dark', 100);
    assert.ok(plan.boost > 0 && plan.boost <= MAX_BOOST);
    assert.ok(plan.halo === (plan.contrast < MIN_CONTRAST));
});

test('more glass is asked for on a harder wallpaper, never beyond the cap', () => {
    const easy = contrastPlan(fill([60, 60, 70]), 'vilna-dark', 90);
    const hard = contrastPlan(fill([230, 230, 230]), 'vilna-dark', 90);
    assert.ok(hard.boost >= easy.boost);
    assert.ok(hard.boost <= MAX_BOOST);
});

test('when the glass cannot be enough the icons get a halo', () => {
    // White under 100 % transparency in the dark style: 40 points of glass are not enough.
    const plan = contrastPlan(fill([255, 255, 255]), 'vilna-dark', 100);
    assert.equal(plan.boost, MAX_BOOST);
    assert.equal(plan.halo, true);
});

test('the glass the person already chose is not added to twice', () => {
    // Solid glass (0 %) in the dark style is already readable on anything.
    for (const rgb of [[255, 255, 255], MID, [0, 0, 0]]) {
        const plan = contrastPlan(fill(rgb), 'vilna-dark', 0);
        assert.equal(plan.boost, 0);
        assert.equal(plan.halo, false);
    }
});

test('a few bad pixels do not trigger a plate', () => {
    const pixels = [...fill([5, 8, 15], 96), ...fill([250, 250, 250], 4)];
    assert.equal(contrastPlan(pixels, 'vilna-dark', 100).boost, 0);
    const many = [...fill([5, 8, 15], 80), ...fill([250, 250, 250], 20)];
    assert.ok(contrastPlan(many, 'vilna-dark', 100).boost > 0);
});

test('no pixels or an unknown scheme change nothing', () => {
    assert.equal(contrastPlan([], 'vilna-dark', 8).boost, 0);
    assert.equal(contrastPlan(fill(MID), 'nope', 8).boost, 0);
});

test('the band is under the dock: at the bottom, or on the left', () => {
    const bottom = dockBand('BOTTOM', 48, 1920, 1080);
    assert.ok(bottom.y1 === 1 && bottom.y0 > 0.9 && bottom.x0 > 0 && bottom.x1 < 1);
    const left = dockBand('LEFT', 48, 1920, 1080);
    assert.ok(left.x0 === 0 && left.x1 < 0.1 && left.y0 > 0 && left.y1 < 1);
    // A bigger icon makes a taller band.
    assert.ok(dockBand('BOTTOM', 80, 1920, 1080).y0 < bottom.y0);
});

test('a picture wider than the monitor is cropped at the sides, a taller one top and bottom', () => {
    const wide = visibleRegion(4000, 1000, 1920, 1080);
    assert.ok(wide.x0 > 0 && wide.y0 === 0 && Math.abs(wide.x0 + wide.x1 - 1) < 1e-9);
    const tall = visibleRegion(1000, 4000, 1920, 1080);
    assert.ok(tall.y0 > 0 && tall.x0 === 0);
    const band = bandInImage({x0: 0, y0: 0.9, x1: 1, y1: 1}, tall);
    assert.ok(band.y1 === tall.y1 && band.y0 < band.y1 && band.y0 > tall.y0);
});

test('only the band\'s pixels are read, with the stride of the picture', () => {
    // 4x4 RGB, rowstride padded to 16; the bottom row is white, the rest black.
    const width = 4, height = 4, channels = 3, rowstride = 16;
    const data = new Uint8Array(rowstride * height);
    for (let x = 0; x < width; x++)
        data.fill(255, 3 * rowstride + x * channels, 3 * rowstride + x * channels + 3);
    const bottom = sampleBand({width, height, rowstride, channels, data}, {x0: 0, y0: 0.75, x1: 1, y1: 1});
    assert.equal(bottom.length, 4);
    assert.ok(bottom.every(p => p.every(v => v === 255)));
    const top = sampleBand({width, height, rowstride, channels, data}, {x0: 0, y0: 0, x1: 1, y1: 0.25});
    assert.ok(top.every(p => p.every(v => v === 0)));
});

test('a dynamic wallpaper names its first picture', () => {
    assert.equal(firstFileOfXml('<background><static><duration>3</duration><file>/usr/share/a.jpg</file></static></background>'),
        '/usr/share/a.jpg');
    // Vilna's own wallpapers list their sizes inside <file>.
    assert.equal(firstFileOfXml(`<background><static><duration>3</duration>
  <file>
    <size width="1920" height="1080">/usr/share/backgrounds/vilna/sonce-1920.jpg</size>
    <size width="3840" height="2160">/usr/share/backgrounds/vilna/sonce-3840.jpg</size>
  </file></static></background>`), '/usr/share/backgrounds/vilna/sonce-1920.jpg');
    assert.equal(firstFileOfXml('<background/>'), null);
});

test('the slider shows the glass that was added, and never goes below solid', () => {
    const wish = 70;
    const plan = contrastPlan(fill([240, 240, 240]), 'vilna-dark', wish);
    assert.ok(plan.boost > 0);
    const shown = effectiveTransparency(wish, plan.boost);
    assert.ok(shown < wish);
    // The dock really is that much glass: what the plan checked.
    assert.ok(Math.abs((1 - shown / 100) - Math.min(1, glassAlpha(wish) + plan.boost)) < 0.01);
    assert.equal(effectiveTransparency(wish, 0), wish);
    assert.equal(effectiveTransparency(10, MAX_BOOST), 0);
});

test('the same wallpaper and wish always give the same slider (no drift, no loop)', () => {
    // Re-planning from the wish, not from the lowered slider, is what stops
    // the glass from piling up each time the check runs.
    const pixels = fill([240, 240, 240]);
    const a = effectiveTransparency(80, contrastPlan(pixels, 'vilna-dark', 80).boost);
    const b = effectiveTransparency(80, contrastPlan(pixels, 'vilna-dark', 80).boost);
    assert.equal(a, b);
    // Planning from the lowered value would ask for yet more glass.
    assert.ok(effectiveTransparency(a, contrastPlan(pixels, 'vilna-dark', a).boost) <= a);
});

test('the stylesheet draws a halo only when asked', () => {
    assert.ok(!dockStylesheet(50).includes('icon-shadow'));
    assert.ok(dockStylesheet(50, {halo: true}).includes('icon-shadow'));
});

test('the light style on a black wallpaper gets glass: dark icons must not vanish', () => {
    const black = Array.from({length: 400}, () => [4, 4, 8]);
    const plan = contrastPlan(black, 'vilna-light', 100);
    assert.ok(plan.boost > 0.3);
    assert.ok(plan.contrast >= MIN_CONTRAST);
    // The dark style on the same wallpaper needs nothing.
    assert.equal(contrastPlan(black, 'vilna-dark', 100).boost, 0);
});
