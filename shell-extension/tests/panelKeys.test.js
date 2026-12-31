// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

import {
    KEY_ESCAPE, KEY_ISO_ENTER, KEY_KP_ENTER, KEY_RETURN, SHIFT_MASK, panelKeyAction,
} from '../vilna@stdenis1980.github.io/lib/panelKeys.js';

// Modifier masks, as Clutter reports them in event.get_state().
const LOCK = 1 << 1;
const CONTROL = 1 << 2;
const MOD1 = 1 << 3; // Alt
const MOD2 = 1 << 4; // Num Lock
const MOD5 = 1 << 7;
const SUPER = 1 << 26;

const ENTERS = [['Enter', KEY_RETURN], ['keypad Enter', KEY_KP_ENTER], ['ISO Enter', KEY_ISO_ENTER]];

test('the key symbols are the ones of Clutter', () => {
    assert.equal(KEY_RETURN, 0xff0d);
    assert.equal(KEY_KP_ENTER, 0xff8d);
    assert.equal(KEY_ISO_ENTER, 0xfe34);
    assert.equal(KEY_ESCAPE, 0xff1b);
    assert.equal(SHIFT_MASK, 1);
});

test('Enter, keypad Enter and ISO Enter send', () => {
    for (const [name, key] of ENTERS)
        assert.equal(panelKeyAction(key, 0), 'send', name);
});

test('#669: Shift+Enter starts a new line, on Enter, keypad Enter and ISO Enter', () => {
    for (const [name, key] of ENTERS)
        assert.equal(panelKeyAction(key, SHIFT_MASK), 'newline', name);
});

test('Caps Lock and Num Lock do not turn Enter into a new line', () => {
    for (const [, key] of ENTERS) {
        assert.equal(panelKeyAction(key, LOCK), 'send');
        assert.equal(panelKeyAction(key, MOD2), 'send');
        assert.equal(panelKeyAction(key, LOCK | MOD2), 'send');
        assert.equal(panelKeyAction(key, LOCK | SHIFT_MASK), 'newline');
    }
});

test('Ctrl, Alt, Super and AltGr with Enter still send, as in the Gloxi window', () => {
    for (const [, key] of ENTERS) {
        for (const mod of [CONTROL, MOD1, SUPER, MOD5])
            assert.equal(panelKeyAction(key, mod), 'send');
    }
});

test('Shift with Ctrl, Alt or Super still starts a new line', () => {
    for (const [, key] of ENTERS) {
        for (const mod of [CONTROL, MOD1, SUPER])
            assert.equal(panelKeyAction(key, mod | SHIFT_MASK), 'newline');
    }
});

test('Escape closes the panel, with or without modifiers', () => {
    assert.equal(panelKeyAction(KEY_ESCAPE, 0), 'close');
    assert.equal(panelKeyAction(KEY_ESCAPE, SHIFT_MASK), 'close');
    assert.equal(panelKeyAction(KEY_ESCAPE, CONTROL), 'close');
});

test('other keys are left to the field', () => {
    for (const key of [0x20, 0x61, 0xff08, 0xff09, 0xff51, 0xff53, 0xff0a, 0xfe20])
        assert.equal(panelKeyAction(key, 0), 'pass', key.toString(16));
    // Shift+Tab, Shift+space: not a new line.
    assert.equal(panelKeyAction(0xff09, SHIFT_MASK), 'pass');
    assert.equal(panelKeyAction(0x20, SHIFT_MASK), 'pass');
});

test('unknown values do nothing', () => {
    for (const key of [0, -1, NaN, undefined, null, 'Return'])
        assert.equal(panelKeyAction(key, 0), 'pass', String(key));
    // A missing state counts as no modifier.
    assert.equal(panelKeyAction(KEY_RETURN, undefined), 'send');
});

const panel = fs.readFileSync(new URL('../vilna@stdenis1980.github.io/gloxiPanel.js', import.meta.url), 'utf8');

test('the panel asks panelKeyAction and inserts the new line itself', () => {
    assert.match(panel, /import \{panelKeyAction\} from '\.\/lib\/panelKeys\.js';/);
    const start = panel.indexOf("text.connect('key-press-event'");
    assert.ok(start > 0, 'the field handles key presses');
    const end = panel.indexOf('return Clutter.EVENT_PROPAGATE;', start);
    assert.ok(end > start, 'the handler ends by passing other keys on');
    const handler = panel.slice(start, end);
    assert.match(handler, /panelKeyAction\(event\.get_key_symbol\(\), event\.get_state\(\)\)/);
    assert.match(handler, /action === 'newline'[\s\S]*insert_unichar\('\\n'\)/);
    assert.match(handler, /action === 'send'[\s\S]*this\._submit\(\)/);
    assert.match(handler, /action === 'close'[\s\S]*this\._onClose\(\)/);
    // The new line is never left to Clutter.Text, which drops it on GNOME 51.
    assert.doesNotMatch(handler, /SHIFT_MASK/);
});
