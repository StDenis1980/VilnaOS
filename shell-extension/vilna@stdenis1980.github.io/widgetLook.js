// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) How the desktop widgets look: fonts, text size, the transparency of
// the panel and of the cards, the border and the corners (widgets-*). The
// rules are in lib/widgetLook.js; this writes them as a small stylesheet
// in the runtime folder and loads it into the Shell's theme, again when a
// setting changes and when the Shell reloads its theme, as dockLook.js
// does for the dock. The light or dark class on Main.uiGroup comes from
// colorScheme.js.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import {widgetStylesheet} from './lib/widgetLook.js';

export const LOOK_KEYS = ['widgets-font', 'widgets-clock-font', 'widgets-text-scale', 'widgets-card-transparency',
    'widgets-panel-transparency', 'widgets-border', 'widgets-corners'];

export class WidgetLook {
    constructor(settings) {
        this._settings = settings;
        this._file = null;
        this._serial = 0;
        this._settingsIds = [];
        this._themeId = 0;
        this._theme = null;
    }

    enable() {
        this._settingsIds = LOOK_KEYS.map(key =>
            this._settings.connect(`changed::${key}`, () => this._load()));
        this._context = St.ThemeContext.get_for_stage(global.stage);
        // A new theme (a reload, or another Shell theme). The Shell copies
        // the custom stylesheets of the old theme into the new one and may
        // read them again on the next reload, so the file is not deleted
        // here: _load() unloads it from the new theme first, then deletes
        // it. Loading a stylesheet emits 'changed' too, with the same
        // theme: that one is ours.
        this._themeId = this._context.connect('changed', () => {
            if (this._context.get_theme() === this._theme)
                return;
            this._load();
        });
        this._load();
    }

    disable() {
        for (const id of this._settingsIds ?? [])
            this._settings.disconnect(id);
        this._settingsIds = [];
        if (this._themeId)
            this._context.disconnect(this._themeId);
        this._themeId = 0;
        this._unload();
        this._context = null;
        this._theme = null;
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
        const file = Gio.File.new_for_path(GLib.build_filenamev([dir, `widgets-${++this._serial}.css`]));
        try {
            GLib.mkdir_with_parents(dir, 0o700);
            const g = this._settings;
            file.replace_contents(new TextEncoder().encode(widgetStylesheet({
                font: g.get_string('widgets-font'), clockFont: g.get_string('widgets-clock-font'),
                scale: g.get_int('widgets-text-scale'), cardTransparency: g.get_int('widgets-card-transparency'),
                panelTransparency: g.get_int('widgets-panel-transparency'), border: g.get_string('widgets-border'),
                corners: g.get_string('widgets-corners'),
            })),
                null, false, Gio.FileCreateFlags.REPLACE_DESTINATION, null);
            this._unload();
            theme.load_stylesheet(file);
            this._file = file;
        } catch (e) {
            logError(e, 'Vilna: cannot load the widgets stylesheet');
        }
    }

    _unload() {
        if (!this._file)
            return;
        try {
            this._context?.get_theme()?.unload_stylesheet(this._file);
        } catch (e) {
            logError(e, 'Vilna: cannot unload the widgets stylesheet');
        }
        try {
            this._file.delete(null);
        } catch {
            // Already gone with the runtime folder.
        }
        this._file = null;
    }
}
