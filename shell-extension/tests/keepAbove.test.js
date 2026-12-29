// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {KeepAbove} from '../vilna@stdenis1980.github.io/keepAbove.js';

function fakeWindow(id, above = false) {
    const handlers = {};
    return {
        handlers,
        get_wm_class: () => id,
        get_gtk_application_id: () => id,
        get_transient_for: () => null,
        is_above: () => above,
        make_above: () => { above = true; },
        unmake_above: () => { above = false; },
        connect: (name, fn) => { handlers[name] = fn; return name; },
        disconnect: () => {},
    };
}

function start(windows, gloxiKeepAbove = true) {
    let created;
    globalThis.display = {
        connect: (_name, fn) => { created = fn; return 1; },
        disconnect: () => {},
    };
    globalThis.get_window_actors = () => windows.map(meta_window => ({meta_window}));
    const keep = new KeepAbove({
        get_boolean: () => gloxiKeepAbove,
        connect: () => 2,
        disconnect: () => {},
    });
    keep.enable();
    return window => created(null, window);
}

const GLOXI = 'io.github.stdenis1980.Gloxi';
const SANDRO = 'io.github.stdenis1980.Sandro.Dialog';

test('Gloxi is not above while Sandro asks, and is again afterwards', () => {
    const gloxi = fakeWindow(GLOXI);
    const open = start([gloxi]);
    assert.equal(gloxi.is_above(), true);
    const first = fakeWindow(SANDRO);
    const second = fakeWindow(SANDRO);
    open(first);
    open(second);
    assert.equal(first.is_above(), true);
    assert.equal(gloxi.is_above(), false);
    first.handlers.unmanaged();
    assert.equal(gloxi.is_above(), false);
    second.handlers.unmanaged();
    assert.equal(gloxi.is_above(), true);
});

test('a Gloxi the person put above is lowered for the question and given back', () => {
    const gloxi = fakeWindow(GLOXI, true);
    const open = start([gloxi], false);
    const dialog = fakeWindow(SANDRO);
    open(dialog);
    assert.equal(gloxi.is_above(), false);
    dialog.handlers.unmanaged();
    assert.equal(gloxi.is_above(), true);
});

test('a Gloxi opened while Sandro asks stays under the question', () => {
    const open = start([]);
    const dialog = fakeWindow(SANDRO);
    open(dialog);
    const gloxi = fakeWindow(GLOXI);
    open(gloxi);
    assert.equal(gloxi.is_above(), false);
    dialog.handlers.unmanaged();
    assert.equal(gloxi.is_above(), true);
});
