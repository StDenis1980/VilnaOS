// SPDX-License-Identifier: GPL-3.0-or-later
//
// (b) Gloxi above all windows on Wayland.
//
// A Wayland client cannot ask to stay on top, so the Shell does it: when a
// Gloxi window appears, make it "above" (the same flag as "Always on Top" in
// the window menu). The setting is read when a window appears and when it
// changes; if the person turns "Always on Top" off by hand, that is left as
// it is. The Sandro confirmation dialog is always kept above, and while one
// is open Gloxi is not, so Gloxi never hides the question.

import {wantsAbove, windowRole} from './lib/windowRules.js';

export function roleOf(window) {
    return windowRole([window.get_wm_class(), window.get_gtk_application_id()]);
}

export class KeepAbove {
    constructor(settings) {
        this._settings = settings;
        this._signals = [];
        // Windows we made "above", so we only ever undo our own change.
        this._raised = new Set();
        // Open Sandro dialogs, and Gloxi windows lowered until they close.
        this._dialogs = new Set();
        this._lowered = new Set();
        // Per-window handlers, for ids that arrive after the window does.
        this._windowSignals = new Map();
    }

    enable() {
        this._connect(global.display, 'window-created', (_d, window) => this._track(window));
        this._connect(this._settings, 'changed::gloxi-keep-above', () => this._applyAll());
        for (const actor of global.get_window_actors())
            this._track(actor.meta_window);
    }

    disable() {
        for (const [object, id] of this._signals)
            object.disconnect(id);
        this._signals = [];
        for (const [window, ids] of this._windowSignals) {
            for (const id of ids)
                window.disconnect(id);
        }
        this._windowSignals.clear();
        this._dialogs.clear();
        this._restore();
        for (const window of this._raised) {
            if (window.is_above())
                window.unmake_above();
        }
        this._raised.clear();
    }

    _connect(object, signal, handler) {
        this._signals.push([object, object.connect(signal, handler)]);
    }

    _track(window) {
        if (!window || this._windowSignals.has(window))
            return;
        const recheck = () => this._apply(window);
        this._windowSignals.set(window, [
            window.connect('notify::wm-class', recheck),
            window.connect('notify::gtk-application-id', recheck),
            window.connect('unmanaged', () => this._forget(window)),
        ]);
        this._apply(window);
    }

    _forget(window) {
        for (const id of this._windowSignals.get(window) ?? [])
            window.disconnect(id);
        this._windowSignals.delete(window);
        this._raised.delete(window);
        this._lowered.delete(window);
        if (this._dialogs.delete(window) && this._dialogs.size === 0) {
            this._restore();
            this._applyAll(false);
        }
    }

    _applyAll(settingChanged = true) {
        for (const window of this._windowSignals.keys())
            this._apply(window, settingChanged);
    }

    // Give back "above" to what a Sandro dialog took it from.
    _restore() {
        for (const window of this._lowered)
            window.make_above();
        this._lowered.clear();
    }

    _apply(window, settingChanged = false) {
        const role = roleOf(window);
        if (!role)
            return;
        if (role === 'sandro-dialog' && !this._dialogs.has(window)) {
            this._dialogs.add(window);
            this._applyAll(false);
        }
        const sandroAsking = this._dialogs.size > 0;
        // Above by our hand or the person's: either would cover the question.
        if (role === 'gloxi' && sandroAsking && window.is_above()) {
            window.unmake_above();
            this._lowered.add(window);
            return;
        }
        const want = wantsAbove(role, {
            gloxiKeepAbove: this._settings.get_boolean('gloxi-keep-above'),
            transient: window.get_transient_for() !== null,
            sandroAsking,
        });
        if (want && !window.is_above()) {
            // A window seen before keeps the person's own choice, unless the
            // setting itself has just changed.
            if (this._raised.has(window) && !settingChanged)
                return;
            window.make_above();
            this._raised.add(window);
        } else if (!want && !sandroAsking && this._raised.has(window)) {
            if (window.is_above())
                window.unmake_above();
            this._raised.delete(window);
        }
    }
}

// Used by the D-Bus service and the dock to find the Gloxi window.
export function findGloxiWindow() {
    return global.display.list_all_windows()
        .find(window => window && roleOf(window) === 'gloxi' &&
            window.get_transient_for() === null) ?? null;
}
