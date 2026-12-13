// SPDX-License-Identifier: GPL-3.0-or-later
//
// (і) The glass of the dock (Dash to Dock) at the transparency the person
// chose (dock-transparency, 0–100 %), on whichever side it is. The colours
// and selectors are in lib/dock.js; this writes them as a small stylesheet
// in the runtime folder and loads it into the Shell's theme, again when
// the setting changes and when the Shell reloads its theme. The light or
// dark class on Main.uiGroup comes from colorScheme.js; this adds
// vilna-dock next to it.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {dockStylesheet} from './lib/dock.js';
import {DockContrast} from './dockContrast.js';

const DOCK_CLASS = 'vilna-dock';

export class DockLook {
    constructor(settings) {
        this._settings = settings;
        this._file = null;
        this._serial = 0;
        this._settingsIds = [];
        this._themeId = 0;
        this._theme = null;
        // What dockContrast.js asks for, so the icons read on the wallpaper.
        this._plan = {boost: 0, halo: false};
        this._contrast = new DockContrast(settings, plan => {
            this._plan = plan;
            this._load();
        });
    }

    enable() {
        Main.uiGroup.add_style_class_name(DOCK_CLASS);
        this._settingsIds = ['dock-transparency', 'dock-icon-motion'].map(key =>
            this._settings.connect(`changed::${key}`, () => this._load()));
        this._context = St.ThemeContext.get_for_stage(global.stage);
        // A new theme (a reload, or another Shell theme) drops the
        // stylesheets loaded into the old one. Loading a stylesheet emits
        // 'changed' too, with the same theme: that one is ours.
        this._themeId = this._context.connect('changed', () => {
            if (this._context.get_theme() === this._theme)
                return;
            this._load();
        });
        this._load();
        this._contrast.enable();
    }

    disable() {
        this._contrast.disable();
        this._plan = {boost: 0, halo: false};
        for (const id of this._settingsIds ?? [])
            this._settings.disconnect(id);
        this._settingsIds = [];
        if (this._themeId)
            this._context.disconnect(this._themeId);
        this._themeId = 0;
        this._unload();
        this._context = null;
        this._theme = null;
        Main.uiGroup.remove_style_class_name(DOCK_CLASS);
    }

    // For the headless test: the stylesheet in use.
    get file() {
        return this._file;
    }

    _load() {
        const theme = this._context?.get_theme();
        if (!theme)
            return;
        // Before the unload below: it emits 'changed', which must see the
        // theme as ours and not load again.
        this._theme = theme;
        const dir = GLib.build_filenamev([GLib.get_user_runtime_dir(), 'vilna-shell']);
        // A new name each time: the theme keeps a stylesheet by its file.
        const file = Gio.File.new_for_path(GLib.build_filenamev([dir, `dock-${++this._serial}.css`]));
        try {
            GLib.mkdir_with_parents(dir, 0o700);
            file.replace_contents(new TextEncoder().encode(dockStylesheet(this._settings.get_int('dock-transparency'),
                {springy: this._settings.get_string('dock-icon-motion') === 'spring', ...this._plan})),
                null, false, Gio.FileCreateFlags.REPLACE_DESTINATION, null);
            this._unload();
            theme.load_stylesheet(file);
            this._file = file;
        } catch (e) {
            logError(e, 'Vilna: cannot load the dock stylesheet');
        }
    }

    _unload() {
        if (!this._file)
            return;
        try {
            this._context?.get_theme()?.unload_stylesheet(this._file);
        } catch (e) {
            logError(e, 'Vilna: cannot unload the dock stylesheet');
        }
        try {
            this._file.delete(null);
        } catch {
            // Already gone with the runtime folder.
        }
        this._file = null;
    }
}
