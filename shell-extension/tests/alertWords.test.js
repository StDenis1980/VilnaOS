// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {translateHeadline, translateZone, WORD_LANGUAGES} from '../vilna@stdenis1980.github.io/lib/alertWords.js';

test('the warning that a small model got wrong comes out right', () => {
    // «Середній дощовий наголос. Північний літорал Валентини» in the app, 5.12.2026.
    assert.equal(translateHeadline('Moderate rain warning. Litoral norte de Valencia', 'uk'),
        'Попередження про помірний дощ. Північне узбережжя Валенсії');
});

test('the severity follows the gender of the event', () => {
    assert.equal(translateHeadline('Severe thunderstorm warning. Interior de Castellón', 'uk'),
        'Попередження про сильну грозу. Внутрішні райони Кастельйону');
    assert.equal(translateHeadline('Rain warning', 'uk'), 'Попередження про дощ');
});

test('a zone that is not known stays as the service wrote it', () => {
    assert.equal(translateZone('Litoral norte de Narnia', 'uk'), 'Litoral norte de Narnia');
    assert.equal(translateHeadline('Moderate rain warning. Área de prueba', 'uk'),
        'Попередження про помірний дощ. Área de prueba');
});

test('what the table does not know goes to the model (null)', () => {
    assert.equal(translateHeadline('Yellow Fog Warning issued for Spain - Área de prueba', 'uk'), null);
    assert.equal(translateHeadline('Moderate volcanic eruption warning. Valencia', 'uk'), null);
    assert.equal(translateHeadline('Moderate rain warning. Valencia', 'de'), null);
    assert.equal(translateHeadline('', 'uk'), null);
    assert.ok(WORD_LANGUAGES.includes('uk'));
});
