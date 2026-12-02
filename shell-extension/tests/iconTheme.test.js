// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

import {
    ICON_STYLES, ICON_THEME_PAIRS, VILNA_ICON_THEMES, checkIconTables, iconText, iconThemeFor, nextIconTheme,
} from '../vilna@stdenis1980.github.io/lib/iconTheme.js';

test('each style follows the light or dark style of the system', () => {
    assert.equal(iconThemeFor({style: 'classic', colorScheme: 'default'}), 'Vilna-Classic');
    assert.equal(iconThemeFor({style: 'classic', colorScheme: 'prefer-light'}), 'Vilna-Classic');
    assert.equal(iconThemeFor({style: 'classic', colorScheme: 'prefer-dark'}), 'Vilna-Classic-Dark');
    assert.equal(iconThemeFor({style: 'contrast', colorScheme: 'default'}), 'Vilna-Contrast');
    assert.equal(iconThemeFor({style: 'contrast', colorScheme: 'prefer-dark'}), 'Vilna-Contrast-Dark');
    // Junk in the setting falls back to the classic pair, never to a path.
    assert.equal(iconThemeFor({style: '../../etc', colorScheme: 'prefer-dark'}), 'Vilna-Classic-Dark');
});

test('High Contrast asks for the contrast icons unless the person turned that off', () => {
    const dark = {style: 'classic', colorScheme: 'prefer-dark', highContrast: true};
    assert.equal(iconThemeFor(dark), 'Vilna-Contrast-Dark');
    assert.equal(iconThemeFor({...dark, followHighContrast: false}), 'Vilna-Classic-Dark');
});

test('another icon theme is the person\'s choice until they pick a Vilna style', () => {
    const state = {style: 'classic', colorScheme: 'prefer-dark'};
    assert.equal(nextIconTheme('Vilna-Classic', state), 'Vilna-Classic-Dark');
    assert.equal(nextIconTheme('Vilna-Classic-Dark', state), null);
    assert.equal(nextIconTheme('Papirus', state), null);
    assert.equal(nextIconTheme('Papirus', state, true), 'Vilna-Classic-Dark');
});

test('every theme the extension sets is drawn by the icon package', () => {
    const spec = fs.readFileSync(new URL('../../obs/packages/vilna-icon-theme/vilna-icon-theme.spec', import.meta.url), 'utf8');
    const installed = spec.match(/^for theme in (.+); do$/m)[1].split(/\s+/);
    for (const theme of VILNA_ICON_THEMES) {
        assert.ok(installed.includes(theme), `${theme} is not installed by vilna-icon-theme`);
        const index = new URL(`../../docs/design/icons/system/${theme}/index.theme`, import.meta.url);
        assert.ok(fs.existsSync(index), `${theme}/index.theme is missing`);
    }
    assert.deepEqual(Object.keys(ICON_THEME_PAIRS), ICON_STYLES);
});

test('the schema offers the same styles', () => {
    const schema = fs.readFileSync(new URL('../vilna@stdenis1980.github.io/schemas/org.gnome.shell.extensions.vilna.gschema.xml', import.meta.url), 'utf8');
    const key = schema.slice(schema.indexOf('<key name="icon-style"'));
    const choices = [...key.slice(0, key.indexOf('</key>')).matchAll(/<choice value="([a-z]+)"\/>/g)].map(m => m[1]);
    assert.deepEqual(choices, ICON_STYLES);
});

test('the Icons page speaks every language of Vilna', () => {
    assert.deepEqual(checkIconTables(), []);
    assert.equal(iconText(['uk_UA.UTF-8', 'en']).styles.contrast, 'Контрастні');
    assert.equal(iconText(['ca_ES.UTF-8@valencia']).foreign.includes('ací'), true);
    assert.equal(iconText(['xx_XX']).page, 'Icons');
});
