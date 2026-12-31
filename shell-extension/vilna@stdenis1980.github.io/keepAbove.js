// SPDX-License-Identifier: GPL-3.0-or-later
//
// (b) Gloxi above all windows on Wayland.
//
// A Wayland client cannot ask to stay on top, so the Shell does it: when a
// Gloxi window appears, make it "above" (the same flag as "Always on Top" in
// the window menu). The setting is read when a window appears and when it
// changes; if the person turns "Always on Top" off by hand, that is left as
// it is. The Sandro confirmation dialog is always kept above, and while one
// is open Gloxi is not, so Gloxi never hides the question. A dialog that
// appears while the person is busy in another program does not take the
// keyboard from it: it waits on top until they turn to it (not with a screen
// reader on, which would then not announce it). The same for somebody typing
// in a field of the Shell itself, such as the Gloxi side panel.

import {
    TYPING_MS, leavesKeyboard, returnsToShellField, wantsAbove, windowRole,
} from './lib/windowRules.js';

export function roleOf(window) {
    return windowRole([window.get_wm_class(), window.get_gtk_application_id()]);
}

export class KeepAbove {
    constructor(settings, clock = Date.now, screenReader = () => false, later = run => run()) {
        this._settings = settings;
        this._clock = clock;
        this._screenReader = screenReader;
        this._later = later;
        this._signals = [];
        // Windows we made "above", so we only ever undo our own change.
        this._raised = new Set();
        // Open Sandro dialogs, and Gloxi windows lowered until they close.
        this._dialogs = new Set();
        this._lowered = new Set();
        // Per-window handlers, for ids that arrive after the window does.
        this._windowSignals = new Map();
        // Who had the keyboard when each window appeared, and the waits for a
        // dialog to take it.
        this._before = new Map();
        // The Shell's own text field that had it, if any.
        this._fields = new Map();
        this._focusWaits = new Map();
    }

    enable() {
        this._connect(global.display, 'window-created', (_d, window) => {
            this._before.set(window, global.display.focus_window ?? null);
            const field = global.stage?.get_key_focus() ?? null;
            if (typeof field?.get_text === 'function')
                this._fields.set(window, field);
            this._track(window);
        });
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
        for (const window of this._focusWaits.keys())
            this._stopWaiting(window);
        this._before.clear();
        this._fields.clear();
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
        this._stopWaiting(window);
        this._before.delete(window);
        this._fields.delete(window);
        this._raised.delete(window);
        this._lowered.delete(window);
        if (this._dialogs.delete(window) && this._dialogs.size === 0) {
            this._restore();
            this._applyAll(false);
        }
    }

    _leaveKeyboard(dialog) {
        // A screen reader says nothing about a window that has no focus: the
        // person would not know they are asked.
        if (this._screenReader())
            return;
        const giveBack = this._wayBack(dialog);
        if (!giveBack)
            return;
        const appeared = this._clock();
        const onFocus = () => {
            // Mutter did not focus it on appearing: a later focus is theirs.
            if (this._clock() - appeared >= TYPING_MS) {
                this._stopWaiting(dialog);
                return;
            }
            if (global.display.focus_window !== dialog)
                return;
            // Once only: a later turn to the dialog is the person's own.
            this._stopWaiting(dialog);
            giveBack();
        };
        this._focusWaits.set(dialog,
            global.display.connect('notify::focus-window', onFocus));
        onFocus();
    }

    // How to return the keyboard to where the person is typing, or null if the
    // dialog may have it.
    _wayBack(dialog) {
        const idle = () => global.backend.get_core_idle_monitor().get_idletime();
        const field = this._fields.get(dialog);
        if (field) {
            return returnsToShellField(field.get_text(), idle())
                // Later: the Shell takes the stage's focus away from the
                // field for the new window after this signal.
                ? () => this._later(() => {
                    if (this._windowSignals.has(dialog))
                        field.grab_key_focus();
                }) : null;
        }
        const previous = this._before.get(dialog);
        if (!previous || previous === dialog || !leavesKeyboard(roleOf(previous), idle()))
            return null;
        return () => {
            if (this._windowSignals.has(previous))
                previous.activate(global.get_current_time());
        };
    }

    _stopWaiting(window) {
        const id = this._focusWaits.get(window);
        if (id !== undefined)
            global.display.disconnect(id);
        this._focusWaits.delete(window);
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
            this._leaveKeyboard(window);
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
