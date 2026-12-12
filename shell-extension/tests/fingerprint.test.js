// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    FINGERPRINT_LANGUAGES, TRIES_MAX, TRIES_MIN, checkFingerprintTables, clampTries, fingerprintText, keyringCommand, keyringCredPath, keyringInput, keyringOutcome, parseConf,
    parseKeyringReply, saveCommand,
} from '../vilna@stdenis1980.github.io/lib/fingerprint.js';

// The same cases as tools/test_fingerprint_settings.py (Python and C).
const CASES = [
    ['written by the program', 'MAX_TRIES=7\nTIMEOUT=45\n', 7],
    ['spaces and CRLF', '  MAX_TRIES = 2 \r\n\tTIMEOUT\t=\t120\r\n', 2],
    ['empty', '', 5],
    ['out of range', 'MAX_TRIES=0\nTIMEOUT=9\n', 5],
    ['too big', 'MAX_TRIES=11\nTIMEOUT=121\n', 5],
    ['not numbers', 'MAX_TRIES=-3\nTIMEOUT=30s\n', 5],
    ['overflowing', 'MAX_TRIES=99999999999999999999\nTIMEOUT=0x20\n', 5],
    ['quoted and unknown keys', 'MAX_TRIES="4"\nFOO=1\nTIMEOUT\n=3\n', 5],
    ['last one wins', 'MAX_TRIES=3\nMAX_TRIES=8\n', 8],
    ['commented out', '#MAX_TRIES=9\n', 5],
    ['unicode digits', 'MAX_TRIES=٥\nTIMEOUT=３０\n', 5],
];

test('the file is read like pam_fprintd reads it', () => {
    for (const [what, text, tries] of CASES)
        assert.deepEqual(parseConf(text), {tries}, what);
    assert.deepEqual(parseConf(null), {tries: 5});
    assert.equal(parseConf('# padding\n'.repeat(420) + 'MAX_TRIES=9\n').tries, 5);
});

test('the value sent to the helper stays in range, and no seconds go with it', () => {
    assert.equal(clampTries(0), TRIES_MIN);
    assert.equal(clampTries(99), TRIES_MAX);
    assert.equal(clampTries('x'), 5);
    assert.deepEqual(saveCommand(5.4), ['pkexec', '/usr/libexec/vilna/fingerprint-settings', 'set', '5']);
    assert.deepEqual(saveCommand(-1).slice(3), ['1']);
    assert.deepEqual(saveCommand(99).slice(3), ['10']);
});

test('every language has every word', () => {
    assert.deepEqual(checkFingerprintTables(), []);
    assert.equal(FINGERPRINT_LANGUAGES.length, 15);
    assert.equal(fingerprintText(['uk_UA.UTF-8']).tries, 'Спроб до пароля');
    assert.equal(fingerprintText(['ca_ES.UTF-8@valencia']).save, 'Guarda');
    assert.equal(fingerprintText(['uk']).timeout, undefined);
    for (const code of FINGERPRINT_LANGUAGES)
        assert.ok(!/30/.test(fingerprintText([code === 'ca@valencia' ? 'ca_ES@valencia' : code]).defaults), code);
    assert.equal(fingerprintText(['xx', 'C']).page, 'Fingerprint');
});

test('the keyring switch runs the program with the password on stdin', () => {
    assert.deepEqual(keyringCommand(true), ['/usr/bin/vilna-keyring-tpm', 'on', '--password-stdin']);
    assert.deepEqual(keyringCommand(false).slice(1), ['off', '--password-stdin']);
    assert.ok(!keyringCommand(true).some(arg => arg.includes('secret')));
    assert.equal(keyringInput('пароль 1'), 'пароль 1\n');
    assert.equal(keyringInput(''), '\n');
    assert.equal(keyringInput('two\nlines'), null);
    assert.equal(keyringInput('nul\0'), null);
    assert.equal(keyringCredPath('/home/d/.local/share/'), '/home/d/.local/share/vilna/keyring/login.cred');
});

test('the keyring program\'s answer is read safely', () => {
    assert.deepEqual(parseKeyringReply('{"ok": true, "on": true}\n'), {ok: true, error: null});
    assert.deepEqual(parseKeyringReply('{"ok": false, "error": "wrong-password"}'), {ok: false, error: 'wrong-password'});
    for (const junk of ['', 'Traceback', '[]', '{"ok": "yes"}', null, '{"ok": true'])
        assert.deepEqual(parseKeyringReply(junk), {ok: false, error: 'unknown'}, String(junk));
    assert.equal(keyringOutcome(true, {ok: true, error: null}), 'keyringOn');
    assert.equal(keyringOutcome(false, {ok: true, error: null}), 'keyringOff');
    assert.equal(keyringOutcome(true, {ok: false, error: 'already-on'}), 'keyringOn');
    assert.equal(keyringOutcome(false, {ok: false, error: 'not-on'}), 'keyringOff');
    assert.equal(keyringOutcome(true, {ok: false, error: 'wrong-password'}), 'keyringWrong');
    assert.equal(keyringOutcome(false, {ok: false, error: 'tpm'}), 'keyringFailed');
});

test('every language has the keyring words', () => {
    for (const code of FINGERPRINT_LANGUAGES) {
        const t = fingerprintText([code === 'ca@valencia' ? 'ca_ES@valencia' : code]);
        for (const key of ['keyring', 'keyringHint', 'keyringSwitch', 'keyringAsk', 'cancel', 'confirm', 'keyringOn',
            'keyringOff', 'keyringWrong', 'keyringFailed'])
            assert.ok(t[key] && t[key].length > 1, `${code} ${key}`);
    }
    assert.equal(fingerprintText(['uk']).keyring, 'Сховище паролів');
    assert.equal(fingerprintText(['ca_ES@valencia']).keyringHint.includes('guardades'), true);
});
