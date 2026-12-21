// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {MODES, panelEvent, panelMode, panelState, stripLines, tabIconSize} from '../vilna@stdenis1980.github.io/lib/widgetPanel.js';
import {widgetStylesheet} from '../vilna@stdenis1980.github.io/lib/widgetLook.js';

test('an unknown mode falls back to the always visible panel', () => {
    assert.equal(panelMode('floating'), 'always');
    for (const mode of MODES)
        assert.equal(panelMode(mode), mode);
});

test('always visible: under the windows until the key brings it over them', () => {
    assert.equal(panelState({mode: 'always'}).layer, 'desktop');
    const out = panelState({mode: 'always', open: true});
    assert.equal(out.layer, 'top');
    assert.ok(out.visible && out.raised);
});

test('always visible over the windows: the key puts it away and back', () => {
    const state = {mode: 'always', above: true};
    assert.equal(panelState(state).layer, 'top');
    assert.ok(panelState(state).visible);
    const away = panelEvent(state, 'toggle');
    assert.ok(!panelState({...state, ...away}).visible);
    // A click elsewhere or Escape does not bring it back, nor hide it.
    assert.equal(panelEvent({...state, open: true}, 'outside').open, true);
    assert.equal(panelEvent(state, 'escape').open, false);
    assert.equal(panelEvent({...state, ...away}, 'toggle').open, false);
});

test('hidden: only the tab until opened; the tab stays to close it', () => {
    const closed = panelState({mode: 'hidden'});
    assert.ok(closed.tab && !closed.visible && !closed.strip);
    const open = panelState({mode: 'hidden', open: true});
    assert.ok(open.tab && open.visible && open.raised);
    assert.equal(open.layer, 'top');
});

test('compact: the strip, and the whole panel over the windows when opened', () => {
    const closed = panelState({mode: 'compact'});
    assert.ok(closed.strip && !closed.visible && !closed.tab);
    assert.ok(panelState({mode: 'compact', open: true}).visible);
});

test('a click outside or Escape closes an opened panel', () => {
    for (const mode of ['always', 'hidden', 'compact']) {
        for (const event of ['outside', 'escape'])
            assert.equal(panelEvent({mode, open: true}, event).open, false, `${mode} ${event}`);
    }
});

test('hover opens only with the setting, and the leave closes only what hover opened', () => {
    assert.equal(panelEvent({mode: 'hidden'}, 'hover').open, false);
    const byHover = panelEvent({mode: 'hidden', hoverReveals: true}, 'hover');
    assert.deepEqual(byHover, {open: true, byHover: true});
    assert.equal(panelEvent({mode: 'hidden', ...byHover}, 'leave').open, false);
    // Opened by a click: leaving does not close it.
    const clicked = panelEvent({mode: 'hidden'}, 'toggle');
    assert.equal(panelEvent({mode: 'hidden', hoverReveals: true, ...clicked}, 'leave').open, true);
    // The always visible panel has no edge to hover.
    assert.equal(panelEvent({mode: 'always', hoverReveals: true}, 'hover').open, false);
});

test('the strip leaves out what it does not know', () => {
    const bare = stripLines({time: '08:59'});
    assert.deepEqual(bare.map(l => l.kind), ['time']);
    const full = stripLines({time: '08:59', temp: 12, nextEvent: '10:00', backupOk: false});
    assert.deepEqual(full.map(l => l.kind), ['time', 'weather', 'event', 'backup']);
    assert.ok(stripLines({time: '08:59', temp: 0}).some(l => l.kind === 'weather'), 'zero degrees is a temperature');
});

test('the tab takes the bigger drawing with bigger text', () => {
    assert.ok(tabIconSize(140) > tabIconSize(100));
});

const background = (css, selector) => /background-color: (rgba\([^)]*\))/.exec(
    css.split('\n\n').find(b => b.startsWith(`${selector} {`)) ?? '')?.[1];

test('the tab has the panel\'s own background, clear with a clear panel', () => {
    for (const panelTransparency of [0, 40, 100]) {
        const css = widgetStylesheet({panelTransparency});
        for (const scheme of ['vilna-light', 'vilna-dark'])
            assert.equal(background(css, `.${scheme} .vilna-widgets-tab`), background(css, `.${scheme} .vilna-widgets`));
    }
    assert.match(background(widgetStylesheet({}), '.vilna-dark .vilna-widgets-tab'), /, 0\)$/);
});

test('the strip shows the date and the load of the computer, left out when unknown', () => {
    const lines = stripLines({time: '12:40', date: '21 дек', hw: {cpu: 4.2, mem: 67.4, disk: null}});
    assert.deepEqual(lines.map(l => l.text), ['12:40', '21 дек', 'CPU 4%', 'RAM 67%']);
    assert.deepEqual(stripLines({time: '12:40', hw: {}}).map(l => l.text), ['12:40']);
    assert.ok(stripLines({time: '1', hw: {cpu: 0}}).some(l => l.text === 'CPU 0%'), 'zero load is a number');
});
