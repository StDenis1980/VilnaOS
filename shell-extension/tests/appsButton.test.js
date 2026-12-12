// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    APPS_LANGUAGES, GNOME_SHOW_APPS, appsButtonLabel,
} from '../vilna@stdenis1980.github.io/lib/appsButton.js';

const UK_GNOME = 'Показати програми';

test('GNOME\'s «Show Apps» becomes the short Vilna name', () => {
    const uk = appsButtonLabel(UK_GNOME, UK_GNOME, ['uk_UA.UTF-8', 'uk', 'C']);
    assert.notEqual(uk, UK_GNOME);
    assert.ok(uk.length < UK_GNOME.length);
    const en = appsButtonLabel(GNOME_SHOW_APPS, GNOME_SHOW_APPS, ['en_GB.UTF-8', 'C']);
    assert.notEqual(en, GNOME_SHOW_APPS);
});

test('the untranslated msgid is recognised too', () => {
    // A Shell without the Ukrainian catalogue shows the English msgid.
    assert.notEqual(appsButtonLabel(GNOME_SHOW_APPS, GNOME_SHOW_APPS, ['uk_UA.UTF-8']), GNOME_SHOW_APPS);
});

test('other labels, such as «Unpin» while dragging, stay GNOME\'s', () => {
    assert.equal(appsButtonLabel('Відкріпити', UK_GNOME, ['uk_UA.UTF-8']), 'Відкріпити');
    assert.equal(appsButtonLabel(null, UK_GNOME, ['uk']), null);
});

test('a language outside Vilna keeps GNOME\'s name', () => {
    assert.equal(appsButtonLabel('Mostra le app', 'Mostra le app', ['ja_JP.UTF-8', 'it']), 'Mostra le app');
});

test('every Vilna language has its own name, different from English', () => {
    const en = appsButtonLabel(GNOME_SHOW_APPS, GNOME_SHOW_APPS, ['en']);
    assert.ok(APPS_LANGUAGES.length >= 15);
    for (const code of APPS_LANGUAGES.filter(c => c !== 'en')) {
        const name = code === 'ca@valencia' ? 'ca_ES.UTF-8@valencia' : code;
        const label = appsButtonLabel(GNOME_SHOW_APPS, GNOME_SHOW_APPS, [name]);
        assert.ok(label && label !== GNOME_SHOW_APPS, code);
        if (!['fr'].includes(code))
            assert.notEqual(label, en, code);
    }
});
