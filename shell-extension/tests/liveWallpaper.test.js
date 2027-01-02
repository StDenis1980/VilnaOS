// SPDX-License-Identifier: GPL-3.0-or-later
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {test} from 'node:test';
import {fileURLToPath} from 'node:url';

import {LANGUAGES, SCENES, liveText, mayRestart, monitorIndex, motionLine, sceneName} from '../vilna@stdenis1980.github.io/lib/liveWallpaper.js';

const path = relative => fileURLToPath(new URL(relative, import.meta.url));
const still = {onBattery: false, locked: false, calm: false, fullscreen: [false, false]};

test('the picture stands still on battery, when locked, calm or under a fullscreen window', () => {
    assert.equal(motionLine(still), '11');
    for (const reason of ['onBattery', 'locked', 'calm'])
        assert.equal(motionLine({...still, [reason]: true}), '00');
    assert.equal(motionLine({...still, fullscreen: [true, false]}), '01');
});

test('off until chosen, and a renderer that keeps ending is left alone', () => {
    assert.equal(sceneName('no such scene'), 'off');
    const schema = readFileSync(path('../vilna@stdenis1980.github.io/schemas/org.gnome.shell.extensions.vilna.gschema.xml'), 'utf8');
    const key = schema.slice(schema.indexOf('name="live-wallpaper"'), schema.indexOf('name="desktop-face"'));
    assert.match(key, /<default>'off'<\/default>/);
    assert.deepEqual([...key.matchAll(/<choice value="(\w+)"/g)].map(m => m[1]), SCENES);
    assert.equal(mayRestart([1000, 2000], 3000), true);
    assert.equal(mayRestart([1000, 2000, 3000], 4000), false);
    assert.equal(mayRestart([1000, 2000, 3000], 100000), true);
});

test('a window names its monitor', () => {
    assert.equal(monitorIndex('vilna-live-wallpaper:1', 2), 1);
    assert.equal(monitorIndex('vilna-live-wallpaper:2', 2), -1);
    assert.equal(monitorIndex('Something else', 2), -1);
});

test('every language has every name', () => {
    assert.equal(LANGUAGES.length, 15);
    for (const language of LANGUAGES)
        assert.equal(liveText(language).names.length, SCENES.length, language);
});

test('the page holds every scene', () => {
    const page = execFileSync('python3', ['-I', '-c',
        'import sys,runpy; sys.stdout.write(runpy.run_path(sys.argv[1])["page"]())',
        path('../livewallpaper/build.py')], {encoding: 'utf8', maxBuffer: 1 << 26});
    for (const scene of SCENES.slice(1))
        assert.ok(page.includes(`"id": "${scene}"`), scene);
});
