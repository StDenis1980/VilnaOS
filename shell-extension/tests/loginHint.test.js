// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {
    GNOME_PLACE, GNOME_SWIPE, HINT_LANGUAGES, checkHintTables, loginHint, unbracketHint,
} from '../vilna@stdenis1980.github.io/lib/loginHint.js';

const UK = {place: '(або розташуйте палець на зчитувачі)', swipe: '(або проведіть пальцем по зчитувачу)'};

test('GNOME\'s hint becomes one sentence in the screen\'s language', () => {
    assert.equal(loginHint(UK.place, UK, ['uk_UA.UTF-8', 'uk_UA', 'uk', 'C']),
        'Введіть пароль або покладіть палець на сенсор');
    assert.equal(loginHint(UK.swipe, UK, ['uk_UA.UTF-8', 'uk']),
        'Введіть пароль або проведіть пальцем по сенсору');
    assert.equal(loginHint(GNOME_PLACE, {}, ['C']),
        'Enter your password or place your finger on the sensor');
    assert.equal(loginHint(GNOME_SWIPE, {}, ['en_US.UTF-8']),
        'Enter your password or swipe your finger across the sensor');
    assert.equal(loginHint('(o mettete il dito)', {place: '(o mettete il dito)'}, ['it_IT.UTF-8']),
        'Inserisci la password o appoggia il dito sul sensore');
    assert.equal(loginHint('(x)', {place: '(x)'}, ['ca_ES.UTF-8@valencia', 'ca']),
        'Escriviu la contrasenya o poseu el dit en el sensor');
});

test('in another language GNOME\'s words stay, without brackets', () => {
    assert.equal(loginHint('(veya parmağınızı okuyucuya yerleştirin)', {place: '(veya parmağınızı okuyucuya yerleştirin)'},
        ['tr_TR.UTF-8', 'tr', 'C']), 'Veya parmağınızı okuyucuya yerleştirin');
});

test('other messages stay as they are', () => {
    for (const message of [
        'Place your right index finger on the fingerprint reader',
        'Невірний пароль (спробуйте ще раз)',
        '(a) and (b)',
        '()',
        '',
    ])
        assert.equal(loginHint(message, UK, ['uk']), message);
});

test('brackets go and the first letter is a capital', () => {
    assert.equal(unbracketHint('  (o desliza el dedo por el lector) '), 'O desliza el dedo por el lector');
    assert.equal(unbracketHint('( )'), '( )');
});

test('no message and non-text pass through', () => {
    for (const message of [null, undefined, 5])
        assert.equal(loginHint(message, null, null), message);
});

test('every language of Vilna has both texts', () => {
    assert.deepEqual(checkHintTables(), []);
    assert.equal(HINT_LANGUAGES.length, 15);
});
