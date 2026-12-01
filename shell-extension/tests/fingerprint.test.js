// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    FINGERPRINT_LANGUAGES, TIMEOUT_MAX, TIMEOUT_MIN, TRIES_MAX, TRIES_MIN, checkFingerprintTables, clampTimeout,
    clampTries, fingerprintText, parseConf, saveCommand,
} from '../vilna@stdenis1980.github.io/lib/fingerprint.js';

// The same cases as tools/test_fingerprint_settings.py (Python and C).
const CASES = [
    ['written by the program', 'MAX_TRIES=7\nTIMEOUT=45\n', [7, 45]],
    ['spaces and CRLF', '  MAX_TRIES = 2 \r\n\tTIMEOUT\t=\t120\r\n', [2, 120]],
    ['empty', '', [5, 30]],
    ['out of range', 'MAX_TRIES=0\nTIMEOUT=9\n', [5, 30]],
    ['too big', 'MAX_TRIES=11\nTIMEOUT=121\n', [5, 30]],
    ['not numbers', 'MAX_TRIES=-3\nTIMEOUT=30s\n', [5, 30]],
    ['overflowing', 'MAX_TRIES=99999999999999999999\nTIMEOUT=0x20\n', [5, 30]],
    ['quoted and unknown keys', 'MAX_TRIES="4"\nFOO=1\nTIMEOUT\n=3\n', [5, 30]],
    ['last one wins', 'MAX_TRIES=3\nMAX_TRIES=8\n', [8, 30]],
    ['commented out', '#MAX_TRIES=9\n', [5, 30]],
    ['unicode digits', 'MAX_TRIES=٥\nTIMEOUT=３０\n', [5, 30]],
];

test('the file is read like pam_fprintd reads it', () => {
    for (const [what, text, [tries, timeout]] of CASES)
        assert.deepEqual(parseConf(text), {tries, timeout}, what);
    assert.deepEqual(parseConf(null), {tries: 5, timeout: 30});
    assert.equal(parseConf('# padding\n'.repeat(420) + 'MAX_TRIES=9\n').tries, 5);
});

test('values sent to the helper stay in range', () => {
    assert.equal(clampTries(0), TRIES_MIN);
    assert.equal(clampTries(99), TRIES_MAX);
    assert.equal(clampTries('x'), 5);
    assert.equal(clampTimeout(1), TIMEOUT_MIN);
    assert.equal(clampTimeout(1e9), TIMEOUT_MAX);
    assert.equal(clampTimeout(NaN), 30);
    assert.deepEqual(saveCommand(5.4, 30), ['pkexec', '/usr/libexec/vilna/fingerprint-settings', 'set', '5', '30']);
    assert.deepEqual(saveCommand(-1, 500).slice(3), ['1', '120']);
});

test('every language has every word', () => {
    assert.deepEqual(checkFingerprintTables(), []);
    assert.equal(FINGERPRINT_LANGUAGES.length, 15);
    assert.equal(fingerprintText(['uk_UA.UTF-8']).tries, 'Спроб до пароля');
    assert.equal(fingerprintText(['ca_ES.UTF-8@valencia']).save, 'Guarda');
    assert.equal(fingerprintText(['xx', 'C']).page, 'Fingerprint');
});
