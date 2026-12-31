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

function startWithFocus(focused, idleMs, clock = () => 0, screenReader = () => false) {
    const handlers = {};
    let time = 0;
    globalThis.display = {
        focus_window: focused,
        connect: (name, fn) => { handlers[name] = fn; return name; },
        disconnect: name => { delete handlers[name]; },
    };
    globalThis.get_window_actors = () => [{meta_window: focused}];
    globalThis.backend = {get_core_idle_monitor: () => ({get_idletime: () => idleMs})};
    globalThis.get_current_time = () => ++time;
    const activated = [];
    focused.activate = () => { activated.push(focused); display.focus_window = focused; };
    const keep = new KeepAbove(
        {get_boolean: () => true, connect: () => 9, disconnect: () => {}}, clock, screenReader);
    keep.enable();
    const appear = window => {
        handlers['window-created'](null, window);
        if (window.focusOnAppear !== false)
            display.focus_window = window;
        handlers['notify::focus-window']?.();
    };
    const turnTo = window => {
        display.focus_window = window;
        handlers['notify::focus-window']?.();
    };
    return {appear, turnTo, activated};
}

test('the question does not take the keyboard from a person busy elsewhere', () => {
    const editor = fakeWindow('org.gnome.TextEditor');
    const {appear, turnTo, activated} = startWithFocus(editor, 100);
    const dialog = fakeWindow(SANDRO);
    appear(dialog);
    assert.equal(activated.length, 1);
    assert.equal(dialog.is_above(), true);
    turnTo(dialog);
    assert.equal(activated.length, 1, 'their own turn to the dialog stays');
});

test('the question takes the keyboard after a pause, and over Gloxi', () => {
    for (const [id, idle] of [['org.gnome.TextEditor', 5000], [GLOXI, 100]]) {
        const {appear, activated} = startWithFocus(fakeWindow(id), idle);
        appear(fakeWindow(SANDRO));
        assert.equal(activated.length, 0, id);
    }
});

test('a later turn to a question that did not get the keyboard is the person\'s', () => {
    let now = 0;
    const editor = fakeWindow('org.gnome.TextEditor');
    const {appear, turnTo, activated} = startWithFocus(editor, 100, () => now);
    const dialog = fakeWindow(SANDRO);
    dialog.focusOnAppear = false;
    appear(dialog);
    now = 5000;
    turnTo(dialog);
    assert.equal(activated.length, 0);
});

test('with a screen reader the question takes the keyboard, or it goes unannounced', () => {
    const {appear, activated} = startWithFocus(
        fakeWindow('org.gnome.TextEditor'), 100, () => 0, () => true);
    appear(fakeWindow(SANDRO));
    assert.equal(activated.length, 0);
});

function typingInShell(text, idleMs, screenReader = () => false) {
    const panel = startWithFocus(fakeWindow('org.gnome.TextEditor'), idleMs, () => 0, screenReader);
    let grabbed = 0;
    const field = {get_text: () => text, grab_key_focus: () => { grabbed++; }};
    globalThis.stage = {get_key_focus: () => field};
    panel.appear(fakeWindow(SANDRO));
    delete globalThis.stage;
    return {grabbed, activated: panel.activated};
}

test('the question does not break into a message being typed in the panel', () => {
    assert.deepEqual(typingInShell('send it to', 100), {grabbed: 1, activated: []});
});

test('the question takes the keyboard after Enter, after a pause or with a screen reader', () => {
    assert.equal(typingInShell('', 100).grabbed, 0);
    assert.equal(typingInShell('send it to', 5000).grabbed, 0);
    assert.equal(typingInShell('send it to', 100, () => true).grabbed, 0);
});
