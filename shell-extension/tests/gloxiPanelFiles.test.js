// SPDX-License-Identifier: GPL-3.0-or-later
import assert from 'node:assert/strict';
import {test} from 'node:test';

import {
    LANGUAGES, MAX_FILES, filePaths, fileWords, panelText,
} from '../vilna@stdenis1980.github.io/lib/gloxiPanel.js';
import {CONTROL_MASK, SHIFT_MASK, panelEditKey, panelMoveKey} from '../vilna@stdenis1980.github.io/lib/panelKeys.js';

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

test('Ctrl edits work in any layout, by letter for Latin and by place for the rest', () => {
    const ctrl = (sym, code) => panelEditKey(sym, CONTROL_MASK, code);
    assert.equal(ctrl(0x6cd, 55), 'paste'); // Cyrillic м on the V key
    assert.equal(ctrl(0x6c6, 38), 'selectAll'); // ф on the A key
    assert.equal(ctrl(0x6d3, 54), 'copy');
    assert.equal(ctrl(0x6de, 53), 'cut');
    assert.equal(ctrl(0x076, 0), 'paste');
    // A Latin layout with other letters on those keys keeps its own.
    assert.equal(ctrl(0x6b, 55), null); // Dvorak: k on the QWERTY V key
    assert.equal(panelEditKey(0x076, 0, 55), null);
});

test('Tab leaves the field, an arrow only from the end it points to', () => {
    const inside = {atStart: false, atEnd: false};
    const start = {atStart: true, atEnd: false};
    const end = {atStart: false, atEnd: true};
    assert.equal(panelMoveKey(0xff09, 0, inside), 'next');
    assert.equal(panelMoveKey(0xfe20, SHIFT_MASK, inside), 'previous');
    assert.equal(panelMoveKey(0xff51, 0, start), 'previous');
    assert.equal(panelMoveKey(0xff53, 0, end), 'next');
    assert.equal(panelMoveKey(0xff51, 0, end), null);
    assert.equal(panelMoveKey(0xff51, SHIFT_MASK, start), null);
});
