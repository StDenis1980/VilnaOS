// SPDX-License-Identifier: GPL-3.0-or-later
//
// (a) A Latin layout in password fields, as on macOS.
//
// GNOME already tells the compositor what kind of text a field takes: GTK's
// password entries (through the Wayland text-input protocol) and the Shell's
// own St.PasswordEntry (lock screen, login screen, Wi-Fi, encrypted disk and
// polkit dialogs) set the input purpose to PASSWORD. The Shell's input method
// sees it as its `content-purpose` property. So one mechanism covers every
// field, and no key presses are read: only the purpose and focus.
//
// Focus out has no signal of its own; the Shell's input method hides the
// on-screen keyboard 50 ms after it, through 'input-panel-state', and a new
// field in between changes the purpose. Each of these schedules a check of
// "focus is in a password field".

import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Keyboard from 'resource:///org/gnome/shell/ui/status/keyboard.js';

import {nextSource} from './lib/inputSources.js';
import {PasswordSession} from './lib/passwordSession.js';
import {
    drawsOwnLayoutHint, indicatorAnchor, indicatorPosition, monitorAt, underFieldPosition,
} from './lib/geometry.js';

function sourcesOf(manager) {
    return Object.values(manager?.inputSources ?? {})
        .filter(Boolean)
        .sort((a, b) => a.index - b.index);
}

export class PasswordLayout {
    constructor(settings) {
        this._settings = settings;
        this._session = new PasswordSession();
        this._signals = [];
        this._syncId = 0;
        this._cursor = null;
        this._noLatin = false;
        this._reapply = false;
        this._indicator = null;
        this._bound = null;
        this._retryId = 0;
        this._reportId = 0;
    }

    enable() {
        this._im = Main.inputMethod;
        this._manager = Keyboard.getInputSourceManager();
        if (!this._im || !this._manager)
            return;
        const queue = () => this._queueSync();
        this._connect(this._im, 'notify::content-purpose', queue);
        this._connect(this._im, 'input-panel-state', queue);
        this._connect(this._im, 'cursor-location-changed', (_im, rect) => {
            const cursor = rect
                ? {x: rect.get_x(), y: rect.get_y(), width: rect.get_width(), height: rect.get_height()}
                : null;
            // Anchored where the field's text starts: typing does not move it.
            this._cursor = indicatorAnchor(this._cursor, cursor);
            this._queueSync();
        });
        this._connect(this._manager, 'current-source-changed', () => this._updateIndicator());
        // After 'sources-changed' GNOME activates the usual layout again;
        // check once that has happened.
        this._connect(this._manager, 'sources-changed', () => {
            this._reapply = true;
            this._queueSync();
        });
        this._connect(this._settings, 'changed::password-latin-layout', queue);
        this._queueSync();
    }

    disable() {
        if (this._syncId) {
            GLib.source_remove(this._syncId);
            this._syncId = 0;
        }
        for (const [object, id] of this._signals)
            object.disconnect(id);
        this._signals = [];
        if (this._retryId) {
            GLib.source_remove(this._retryId);
            this._retryId = 0;
        }
        if (this._reportId) {
            GLib.source_remove(this._reportId);
            this._reportId = 0;
        }
        // Give the person's layout back if the field still has focus.
        if (this._session.active)
            this._leave();
        this._unbind();
        this._indicator?.destroy();
        this._indicator = null;
        this._im = null;
        this._manager = null;
    }

    _connect(object, signal, handler) {
        this._signals.push([object, object.connect(signal, handler)]);
    }

    _queueSync() {
        if (this._syncId)
            return;
        this._syncId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._syncId = 0;
            this._sync();
            return GLib.SOURCE_REMOVE;
        });
    }

    _inPasswordField() {
        return this._settings.get_boolean('password-latin-layout') &&
            this._im?.currentFocus != null &&
            this._im.content_purpose === Clutter.InputContentPurpose.PASSWORD;
    }

    _sync() {
        const want = this._inPasswordField();
        if (want && !this._session.active)
            this._enter();
        else if (!want && this._session.active)
            this._leave();
        else if (want && this._reapply)
            this._switchIfNeeded(this._session.reapply(
                sourcesOf(this._manager), this._manager.currentSource, this._preferred()));
        this._reapply = false;
        this._updateIndicator();
    }

    _preferred() {
        return this._settings.get_strv('password-preferred-layouts');
    }

    _enter() {
        this._switchIfNeeded(this._session.enter(
            sourcesOf(this._manager), this._manager.currentSource, this._preferred()));
    }

    _switchIfNeeded(decision) {
        this._noLatin = decision.action === 'no-latin';
        // Not interactive: the person's most-recent order is left alone.
        if (decision.action === 'switch')
            decision.to.activate(false);
    }

    _leave() {
        const decision = this._session.leave(
            sourcesOf(this._manager), this._manager?.currentSource);
        this._noLatin = false;
        this._cursor = null;
        // Interactive, so the saved current layout is the one given back
        // even if the person switched by hand inside the field.
        if (decision.action === 'switch')
            decision.to.activate(true);
    }

    _ensureIndicator() {
        if (this._indicator)
            return this._indicator;
        this._indicator = new St.Button({
            style_class: 'vilna-layout-indicator',
            can_focus: false,
            reactive: true,
            track_hover: true,
            visible: false,
        });
        // Switching by hand: the next configured layout. Inside modal Shell
        // dialogs (lock and login screens) clicks do not reach it; there the
        // usual Super+Space and the top bar keyboard menu still work.
        this._indicator.connect('clicked', () => {
            const next = nextSource(sourcesOf(this._manager), this._manager?.currentSource);
            next?.activate(false);
        });
        Main.layoutManager.addTopChrome(this._indicator);
        return this._indicator;
    }

    // The Shell's own password field that has the keyboard focus, if any
    // (login and lock screens, Wi-Fi, disk and polkit dialogs).
    _focusedEntry() {
        let actor = global.stage.get_key_focus();
        while (actor && !(actor instanceof St.Entry))
            actor = actor.get_parent();
        return actor && actor.mapped ? actor : null;
    }

    // Put the indicator under the field and keep it there. The field's place
    // on the screen is read, not bound to: a Clutter.BindConstraint took the
    // place inside the field's own container on the login screen, and the
    // indicator stood at the left edge (KLX, 21.12). A dialog moves while it
    // fades in and when its hint line appears, so the place is read again
    // 10 times a second as long as the indicator is bound.
    _bindTo(entry) {
        const indicator = this._ensureIndicator();
        if (this._bound?.entry !== entry) {
            this._unbind();
            const destroyId = entry.connect('destroy', () => this._unbind());
            const timerId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
                this._place(entry, indicator);
                return GLib.SOURCE_CONTINUE;
            });
            this._bound = {entry, destroyId, timerId};
            this._place(entry, indicator);
            this._report(entry, indicator, 'bound');
            this._reportLater(entry, indicator);
            return;
        }
        this._place(entry, indicator);
    }

    _place(entry, indicator) {
        try {
            const extents = entry.get_transformed_extents();
            const {x, y} = underFieldPosition({
                x: extents.get_x(), y: extents.get_y(),
                width: extents.get_width(), height: extents.get_height(),
            });
            if (indicator.x !== x || indicator.y !== y)
                indicator.set_position(x, y);
        } catch (e) {
            // The field is going away; the next check unbinds.
        }
    }

    _unbind() {
        const bound = this._bound;
        if (!bound)
            return;
        this._bound = null;
        GLib.source_remove(bound.timerId);
        try {
            bound.entry.disconnect(bound.destroyId);
        } catch (e) {
            // The field is already gone.
        }
    }

    // On the login screen only: where the field and the indicator really are,
    // right after binding and a second later (the dialog animates in), so a
    // layout indicator that is not under the password field can be placed
    // from the journal (KLX, 21.12). One line each, as warnings.
    _report(entry, indicator, when) {
        if (Main.sessionMode.currentMode !== 'gdm')
            return;
        try {
            const [ex, ey] = entry.get_transformed_position();
            const [ix, iy] = indicator.get_transformed_position();
            const box = rect => `${Math.round(rect[0])},${Math.round(rect[1])}`;
            console.warn(`Vilna: layout indicator ${when}: field ${box([ex, ey])} ` +
                `${Math.round(entry.width)}x${Math.round(entry.height)} mapped=${entry.mapped} ` +
                `opacity=${entry.get_paint_opacity()}, indicator ${box([ix, iy])} ` +
                `visible=${indicator.visible} mapped=${indicator.mapped} ` +
                `parent=${indicator.get_parent()?.constructor?.name}, ` +
                `timer=${this._bound?.timerId ?? 0}`);
        } catch (e) {
            console.warn(`Vilna: layout indicator ${when}: ${e}`);
        }
    }

    _reportLater(entry, indicator) {
        if (Main.sessionMode.currentMode !== 'gdm' || this._reportId)
            return;
        this._reportId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 1000, () => {
            this._reportId = 0;
            if (this._bound?.entry === entry)
                this._report(entry, indicator, 'after 1 s');
            return GLib.SOURCE_REMOVE;
        });
    }

    _retryLater() {
        if (this._retryId)
            return;
        this._retryId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
            this._retryId = 0;
            this._queueSync();
            return GLib.SOURCE_REMOVE;
        });
    }

    _updateIndicator() {
        if (!this._session.active) {
            if (this._indicator)
                this._indicator.visible = false;
            this._unbind();
            return;
        }
        // The installer draws the layout under its own fields, in a fixed
        // place (installer/src/vilna_installer/layout_hint.py): a second,
        // floating one there would only be in the way.
        if (drawsOwnLayoutHint(global.display.focus_window?.get_wm_class?.())) {
            if (this._indicator)
                this._indicator.visible = false;
            return;
        }
        const indicator = this._ensureIndicator();
        const current = this._manager?.currentSource;
        indicator.label = current?.shortName ?? '?';
        indicator.accessible_name = current?.displayName ?? '';
        if (this._noLatin)
            indicator.add_style_class_name('vilna-layout-indicator-warning');
        else
            indicator.remove_style_class_name('vilna-layout-indicator-warning');

        // A Shell field: the indicator is bound to it and the cursor place,
        // which the dialogs report unevenly, is not used at all.
        const entry = this._focusedEntry();
        if (entry && (entry.width <= 0 || entry.height <= 0)) {
            // The dialog is not laid out yet: bound now, the indicator would
            // sit at the origin, the top left corner. Wait for the layout.
            this._unbind();
            indicator.visible = false;
            this._retryLater();
            return;
        }
        if (!entry && Main.sessionMode.currentMode === 'gdm')
            console.warn('Vilna: layout indicator: no Shell field has the focus, the indicator is placed by the cursor');
        if (entry) {
            this._bindTo(entry);
            indicator.visible = true;
            return;
        }
        this._unbind();

        // A GTK window: where the cursor is. Where none is reported, the
        // indicator sits at the top centre of the primary monitor.
        const primary = Main.layoutManager.primaryMonitor;
        const [, natWidth] = indicator.get_preferred_width(-1);
        const [, natHeight] = indicator.get_preferred_height(natWidth);
        const cursor = this._cursor ?? (primary
            ? {x: primary.x + (primary.width - natWidth) / 2, y: primary.y + primary.height / 4, width: 0, height: 0}
            : {x: 0, y: 0, width: 0, height: 0});
        const monitor = monitorAt(Main.layoutManager.monitors, cursor.x, cursor.y);
        const {x, y} = indicatorPosition(cursor, {width: natWidth, height: natHeight}, monitor);
        indicator.set_position(x, y);
        indicator.visible = true;
    }
}
