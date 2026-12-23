// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    CARD_TRANSPARENCY_DEFAULT, SCALE_DEFAULT, SKY_MIN_OPACITY, cleanFamily, clampScale, skyOpacity, widgetLook,
    widgetStylesheet, widgetWidth,
} from '../vilna@stdenis1980.github.io/lib/widgetLook.js';

const alphaOf = (css, selector) => {
    const block = css.split('\n\n').find(b => b.startsWith(`${selector} {`) && b.includes('background-color'));
    return Number(/rgba\([^)]*,\s*([\d.]+)\)/.exec(block ?? '')?.[1]);
};

test('a stored look that makes no sense falls back to the defaults', () => {
    const look = widgetLook({scale: 'big', cardTransparency: -5, border: 'thick', corners: null, width: 'huge'});
    assert.equal(look.scale, SCALE_DEFAULT);
    assert.equal(look.cardTransparency, 0, 'clamped, not dropped');
    assert.deepEqual([look.border, look.corners, look.width], ['thin', 'round', 'normal']);
    assert.equal(clampScale(500) > clampScale(100), true);
    assert.equal(clampScale(500), clampScale(140));
    assert.equal(widgetWidth('wide') > widgetWidth('normal') && widgetWidth('normal') > widgetWidth('narrow'), true);
});

test('more transparency, less glass on the cards and on the panel', () => {
    const solid = widgetStylesheet({cardTransparency: 0, panelTransparency: 0});
    const half = widgetStylesheet({cardTransparency: 50, panelTransparency: 50});
    const clear = widgetStylesheet({cardTransparency: 90, panelTransparency: 100});
    for (const scheme of ['vilna-light', 'vilna-dark']) {
        const card = `.${scheme} .vilna-widgets .vilna-widget`;
        const panel = `.${scheme} .vilna-widgets`;
        assert.ok(alphaOf(solid, card) > alphaOf(half, card) && alphaOf(half, card) > alphaOf(clear, card), scheme);
        assert.ok(alphaOf(solid, panel) > alphaOf(half, panel) && alphaOf(clear, panel) === 0, scheme);
    }
});

test('text over a see-through look gets a halo; on solid glass it needs none', () => {
    assert.doesNotMatch(widgetStylesheet({cardTransparency: CARD_TRANSPARENCY_DEFAULT}), /text-shadow: 0 0/);
    assert.match(widgetStylesheet({cardTransparency: 90, panelTransparency: 100}), /text-shadow: 0 0/);
    // A solid panel behind clear cards is glass enough.
    assert.doesNotMatch(widgetStylesheet({cardTransparency: 90, panelTransparency: 0}), /text-shadow: 0 0/);
    // The weather card's sky keeps its own ink.
    assert.match(widgetStylesheet({cardTransparency: 90}), /on-sky \{[^}]*text-shadow: none/);
});

test('the sky fades with the cards but stays visible', () => {
    assert.ok(skyOpacity(0) > skyOpacity(60));
    assert.equal(skyOpacity(100), SKY_MIN_OPACITY);
});

test('fonts and text size go into the stylesheet, a font name cannot break out of its rule', () => {
    const css = widgetStylesheet({font: 'Inter', clockFont: 'Inter Display', scale: 120});
    assert.match(css, /font-family: "Inter";/);
    assert.match(css, /vilna-widget-time \{\n  font-family: "Inter Display";/);
    const time = size => Number(new RegExp(`vilna-widget-time \\{\\n  font-size: ([\\d.]+)pt`).exec(widgetStylesheet({scale: size}))?.[1]);
    assert.ok(time(140) > time(120) && time(120) > 0, 'bigger text, bigger clock');
    assert.doesNotMatch(widgetStylesheet({}), /font-size/, 'at 100 % stylesheet.css keeps its sizes');
    assert.equal(cleanFamily('Evil"} .x { color: red; '), 'Evil .x  color: red');
    assert.doesNotMatch(widgetStylesheet({font: 'A"}\n.vilna-widget{color:red'}), /\{color:red/);
});

test('every border keeps the clock card\'s focus ring', () => {
    for (const border of ['none', 'thin', 'accent'])
        assert.match(widgetStylesheet({border}), /vilna-widget-clock:focus \{\n  border: 2px solid/, border);
    assert.match(widgetStylesheet({border: 'none'}), /\.vilna-widget \{\n  background-color: [^\n]+\n  border: none;/);
});

test('the shadow of a raised panel needs dense glass and never lands on the weather sky', () => {
    assert.ok(!widgetStylesheet({cardTransparency: 18}).includes('box-shadow'));
    const dense = widgetStylesheet({cardTransparency: 0});
    assert.match(dense, /vilna-widgets-raised \.vilna-widget \{\n  box-shadow: 0 6px 18px/);
    assert.match(dense, /vilna-widget-on-sky \{\n  box-shadow: none;/);
});
