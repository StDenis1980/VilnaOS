// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {
    GNOME_NOT_UNLOCKED, checkNoticeTables, isNotUnlockedPrompt, keyringNotice,
} from '../vilna@stdenis1980.github.io/lib/keyringNotice.js';

test('only the not-unlocked window is replaced, and only in TPM mode', () => {
    const uk = 'Сховище «Вхід» не було розблоковане під час входу.';
    assert.ok(isNotUnlockedPrompt(GNOME_NOT_UNLOCKED, '', true));
    assert.ok(isNotUnlockedPrompt(uk, uk, true));
    assert.ok(!isNotUnlockedPrompt(GNOME_NOT_UNLOCKED, '', false));
    assert.ok(!isNotUnlockedPrompt('Enter password to unlock the keyring', '', true));
    assert.ok(!isNotUnlockedPrompt('', '', true));
    assert.ok(!isNotUnlockedPrompt(undefined, undefined, true));
});

test('the notice speaks the language of the screen and falls back to English', () => {
    assert.match(keyringNotice(['uk_UA.UTF-8', 'uk', 'C']).title, /Сховище/);
    assert.match(keyringNotice(['tr_TR.UTF-8', 'C']).title, /keyring/);
    assert.notEqual(keyringNotice(['ca_ES.UTF-8@valencia', 'ca']).body, keyringNotice(['ca']).body);
});

test('every language has a title and a body', () => {
    assert.deepEqual(checkNoticeTables(), []);
});
