// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {unbracketHint} from '../vilna@stdenis1980.github.io/lib/loginHint.js';

test('the hint loses its brackets and starts with a capital', () => {
    assert.equal(unbracketHint('(або розташуйте палець на зчитувачі)'), 'Або розташуйте палець на зчитувачі');
    assert.equal(unbracketHint('(or place finger on reader)'), 'Or place finger on reader');
    assert.equal(unbracketHint('  (o desliza el dedo por el lector) '), 'O desliza el dedo por el lector');
});

test('other messages stay as they are', () => {
    for (const message of [
        'Place your right index finger on the fingerprint reader',
        'Невірний пароль (спробуйте ще раз)',
        '(a) and (b)',
        '()',
        '( )',
        '',
    ])
        assert.equal(unbracketHint(message), message);
});

test('no message and non-text pass through', () => {
    assert.equal(unbracketHint(null), null);
    assert.equal(unbracketHint(undefined), undefined);
    assert.equal(unbracketHint(5), 5);
});
