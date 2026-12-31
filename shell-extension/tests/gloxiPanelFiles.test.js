// SPDX-License-Identifier: GPL-3.0-or-later
import assert from 'node:assert/strict';
import {test} from 'node:test';

import {
    LANGUAGES, MAX_FILES, filePaths, fileWords, panelText,
} from '../vilna@stdenis1980.github.io/lib/gloxiPanel.js';
import {CONTROL_MASK, panelKeyAction} from '../vilna@stdenis1980.github.io/lib/panelKeys.js';

test('only files on this computer come out of a uri list, names decoded', () => {
    const list = '# comment\r\nfile:///home/a/My%20bill.pdf\r\nfile://localhost/home/a/%D0%B0.txt\r\n' +
        'https://example.com/x.pdf\r\nsftp://host/x\r\nfile://otherhost/x\r\nfile:///home/a/bad%zz\r\n' +
        'file:///home/a/two%0Alines.txt\r\nfile:///home/a/My%20bill.pdf\r\n';
    assert.deepEqual(filePaths(list), ['/home/a/My bill.pdf', '/home/a/а.txt']);
    assert.deepEqual(filePaths(null), []);
});

test('an empty field gets a whole request in every language, own words get only the paths', () => {
    const many = Array.from({length: MAX_FILES + 2}, (_, i) => `/home/a/${i}.txt`);
    for (const code of LANGUAGES) {
        const t = panelText([code]);
        const one = fileWords(t, ['/home/a/$& file.txt'], true);
        assert.ok(one.includes('/home/a/$& file.txt') && one.length > 30, code);
        const all = fileWords(t, many, true);
        assert.equal(many.filter(p => all.includes(p)).length, MAX_FILES, code);
        const [open, close] = t.quotes;
        assert.equal(fileWords(t, ['/a/b.txt'], false), `${open}/a/b.txt${close}`, code);
    }
    assert.equal(fileWords(panelText(['en']), [], true), '');
});

test('Ctrl+V is a paste, also with a Cyrillic layout; V alone is typing', () => {
    assert.equal(panelKeyAction(0x076, CONTROL_MASK), 'paste');
    assert.equal(panelKeyAction(0x6cd, CONTROL_MASK), 'paste');
    assert.equal(panelKeyAction(0x076, 0), 'pass');
});
