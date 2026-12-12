// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test';
import assert from 'node:assert/strict';

import {pickLoginUser} from '../vilna@stdenis1980.github.io/lib/loginUser.js';

test('the only person is picked, even before a first login', () => {
    assert.equal(pickLoginUser([{name: 'denys', loginTime: 0}]), 'denys');
});

test('of several, the one who logged in last', () => {
    assert.equal(pickLoginUser([
        {name: 'anna', loginTime: 1764600000},
        {name: 'denys', loginTime: 1764700000},
        {name: 'guest', loginTime: 0},
    ]), 'denys');
});

test('nobody when several have never logged in', () => {
    assert.equal(pickLoginUser([{name: 'anna', loginTime: 0}, {name: 'denys', loginTime: 0}]), null);
});

test('hostile input picks nobody instead of throwing', () => {
    assert.equal(pickLoginUser(undefined), null);
    assert.equal(pickLoginUser([]), null);
    assert.equal(pickLoginUser([null, {name: ''}, {loginTime: 5}]), null);
    assert.equal(pickLoginUser([{name: 'a', loginTime: NaN}, {name: 'b', loginTime: Infinity}]), null);
    assert.equal(pickLoginUser([{name: 'a', loginTime: '9'}, {name: 'b', loginTime: 3}]), 'b');
});
