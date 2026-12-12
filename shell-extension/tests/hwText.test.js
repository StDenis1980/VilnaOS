// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {HW_LANGUAGES, attentionText, bytesText, checkHwTables, freqText, hwText, rowsFor} from '../vilna@stdenis1980.github.io/lib/hwText.js';
import {INDICATORS, attention} from '../vilna@stdenis1980.github.io/lib/hwStats.js';
import {LANGUAGES} from '../vilna@stdenis1980.github.io/lib/widgets.js';

test('the card has words in every language the widgets have, all filled in', () => {
    assert.deepEqual(checkHwTables(), []);
    assert.deepEqual([...HW_LANGUAGES].sort(), [...LANGUAGES].sort());
    assert.equal(hwText(['uk_UA.UTF-8', 'uk']).cpu, 'Процесор');
    assert.equal(hwText(['xx']).cpu, 'Processor', 'an unknown language falls back to English');
});

const SAMPLE = {
    cpu: {percent: 23, cores: 8, freqMhz: 2400}, temp: {celsius: 54},
    mem: {total: 16e9, available: 6e9, used: 10e9, swapTotal: 0, swapUsed: 0, waitingPercent: 0},
    disk: {total: 500e9, free: 300e9, used: 200e9, readBps: 3e6, writeBps: 1e6},
    net: {rxBps: 1.2e6, txBps: 80e3, present: true},
    gpu: {kind: 'intel', percent: null, freqMhz: 350}, npu: {kind: 'amd', percent: null, memoryBytes: null},
    battery: {percent: 78, status: 'charging', healthPercent: 90},
};

test('rows follow the indicators that are on and leave out what is missing', () => {
    const t = hwText(['en']);
    const all = rowsFor(SAMPLE, t, INDICATORS);
    assert.deepEqual(all.map(r => r.id), ['cpu', 'mem', 'disk', 'net', 'gpu', 'npu', 'battery']);
    assert.deepEqual(rowsFor(SAMPLE, t, ['net', 'cpu']).map(r => r.id), ['cpu', 'net'], 'always in the card order');
    assert.deepEqual(rowsFor(SAMPLE, t, []), []);
    assert.deepEqual(rowsFor({...SAMPLE, npu: null, battery: null}, t).map(r => r.id).includes('npu'), false);
    // The temperature is its own switch: off, it leaves the processor's line.
    assert.ok(rowsFor(SAMPLE, t, INDICATORS)[0].sub.includes('54'));
    assert.ok(!rowsFor(SAMPLE, t, ['cpu'])[0].sub.includes('54'));
});

test('a load the computer does not give is said so, not drawn as idle', () => {
    const t = hwText(['en']);
    const gpu = rowsFor(SAMPLE, t, ['gpu'])[0];
    assert.equal(gpu.fraction, null);
    assert.equal(gpu.sub, t.unavailable);
    assert.ok(gpu.value.includes('MHz'));
    assert.equal(rowsFor(SAMPLE, t, ['npu'])[0].value, t.present);
});

test('a row with a problem is marked, and the strip says what is wrong in words', () => {
    const t = hwText(['uk']);
    const bad = {...SAMPLE, disk: {...SAMPLE.disk, free: 10e9, used: 490e9}};
    const problems = attention(bad);
    const rows = rowsFor(bad, t, INDICATORS, problems);
    assert.equal(rows.find(r => r.id === 'disk').level, 'warn');
    assert.equal(rows.find(r => r.id === 'cpu').level, 'ok');
    assert.equal(attentionText(problems, t), t.diskFull);
    assert.equal(attentionText([], t), '');
});

test('numbers use the decimal mark of the language', () => {
    assert.ok(bytesText(1.5 * 1024 ** 3, hwText(['de'])).startsWith('1,5'));
    assert.ok(bytesText(1.5 * 1024 ** 3, hwText(['en'])).startsWith('1.5'));
    assert.ok(freqText(2400, hwText(['pl'])).startsWith('2,4'));
    assert.equal(bytesText(null, hwText(['en'])), '—');
});
