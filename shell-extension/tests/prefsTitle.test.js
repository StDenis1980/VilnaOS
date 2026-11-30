// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {PREFS_TITLE_LANGUAGES, prefsTitle} from '../vilna@stdenis1980.github.io/lib/prefsTitle.js';
import {FINGERPRINT_LANGUAGES} from '../vilna@stdenis1980.github.io/lib/fingerprint.js';

test('the window title follows the language and falls back to English', () => {
    assert.equal(prefsTitle(['uk_UA.UTF-8', 'uk', 'C']), 'Налаштування системи Вільна');
    assert.equal(prefsTitle(['ca_ES.UTF-8@valencia', 'C']), 'Configuració de Vilna');
    assert.equal(prefsTitle(['ja_JP.UTF-8', 'C']), 'Vilna settings');
    assert.equal(prefsTitle(undefined), 'Vilna settings');
});

test('the title has every language the pages have', () => {
    assert.deepEqual([...PREFS_TITLE_LANGUAGES].sort(), [...FINGERPRINT_LANGUAGES].sort());
});
