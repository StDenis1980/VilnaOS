// SPDX-License-Identifier: GPL-3.0-or-later
//
// (л) Icons that follow the light or dark style (request of Denys,
// 2.12.2026). GNOME keeps one icon theme for both styles, so a program
// icon drawn for a light dock is lost on a dark one. Vilna has each icon
// style as a pair of themes (Vilna-Classic and Vilna-Classic-Dark,
// Vilna-Contrast and Vilna-Contrast-Dark); this sets the one that matches
// Settings ▸ Appearance, live, and the contrast pair when High Contrast is
// on in Accessibility. A theme that is not Vilna's is left alone.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {nextIconTheme} from './lib/iconTheme.js';

const A11Y_SCHEMA = 'org.gnome.desktop.a11y.interface';

// An icon theme that is installed (vilna-icon-theme older than 0.3 has no
// dark or contrast themes): switching to a missing one would leave GNOME
// without program icons.
function installed(theme) {
    const dirs = [GLib.get_user_data_dir(), ...GLib.get_system_data_dirs()];
    return dirs.some(dir => GLib.file_test(GLib.build_filenamev([dir, 'icons', theme, 'index.theme']), GLib.FileTest.EXISTS));
}

export class IconTheme {
    constructor(settings) {
        this._settings = settings;
        this._interface = null;
        this._a11y = null;
        this._ids = [];
    }

    enable() {
        this._interface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        // High Contrast lives here since GNOME 45; older schemas lack the key.
        const a11y = Gio.SettingsSchemaSource.get_default()?.lookup(A11Y_SCHEMA, true);
        if (a11y?.has_key('high-contrast'))
            this._a11y = new Gio.Settings({settings_schema: a11y});
        this._ids = [
            [this._interface, this._interface.connect('changed::color-scheme', () => this._sync(false))],
            // The person picked a style in the Vilna settings: that is a choice
            // of Vilna's icons, even over another theme.
            [this._settings, this._settings.connect('changed::icon-style', () => this._sync(true))],
            [this._settings, this._settings.connect('changed::icons-follow-high-contrast', () => this._sync(false))],
        ];
        if (this._a11y)
            this._ids.push([this._a11y, this._a11y.connect('changed::high-contrast', () => this._sync(false))]);
        this._sync(false);
    }

    disable() {
        // The theme stays as it is: it is the person's setting, not ours.
        for (const [object, id] of this._ids)
            object.disconnect(id);
        this._ids = [];
        this._a11y = null;
        this._interface = null;
    }

    _sync(claim) {
        const next = nextIconTheme(this._interface.get_string('icon-theme'), {
            style: this._settings.get_string('icon-style'),
            colorScheme: this._interface.get_string('color-scheme'),
            highContrast: this._a11y?.get_boolean('high-contrast') ?? false,
            followHighContrast: this._settings.get_boolean('icons-follow-high-contrast'),
        }, claim);
        if (next && installed(next))
            this._interface.set_string('icon-theme', next);
    }
}
