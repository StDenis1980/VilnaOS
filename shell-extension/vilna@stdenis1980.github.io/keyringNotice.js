// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) Replaces GNOME's «login keyring did not get unlocked» window with a
// Vilna notice while the keyring is opened by the TPM key (lib/keyringNotice.js
// says why). The Shell's keyring prompter makes one prompt per request; the
// description of the prompt is read when it arrives. Any error leaves GNOME's
// window as it is.

import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import Gettext from 'gettext';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {GNOME_NOT_UNLOCKED, isNotUnlockedPrompt, keyringNotice} from './lib/keyringNotice.js';
import {keyringCredPath} from './lib/fingerprint.js';

export class KeyringNotice {
    constructor() {
        this._prompter = null;
        this._newPromptId = 0;
        this._prompt = null;
        this._promptId = 0;
        this._idleId = 0;
    }

    enable() {
        this._prompter = Main.keyringPrompter?._prompter ?? null;
        if (!this._prompter)
            return;
        // After the Shell's own handler, which makes the prompt.
        this._newPromptId = this._prompter.connect_after('new-prompt', () => {
            this._idleId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                this._idleId = 0;
                this._watch(Main.keyringPrompter?._currentPrompt ?? null);
                return GLib.SOURCE_REMOVE;
            });
            return null;
        });
    }

    disable() {
        if (this._idleId)
            GLib.source_remove(this._idleId);
        this._idleId = 0;
        this._unwatch();
        if (this._prompter && this._newPromptId)
            this._prompter.disconnect(this._newPromptId);
        this._prompter = null;
        this._newPromptId = 0;
    }

    _unwatch() {
        if (this._prompt && this._promptId)
            this._prompt.disconnect(this._promptId);
        this._prompt = null;
        this._promptId = 0;
    }

    _watch(prompt) {
        this._unwatch();
        if (!prompt)
            return;
        this._prompt = prompt;
        this._promptId = prompt.connect('notify::description', () => this._check(prompt));
        this._check(prompt);
    }

    _tpmOn() {
        const path = keyringCredPath(GLib.get_user_data_dir());
        return Gio.File.new_for_path(path).query_exists(null);
    }

    _check(prompt) {
        try {
            const translated = Gettext.domain('gnome-keyring').gettext(GNOME_NOT_UNLOCKED);
            if (!isNotUnlockedPrompt(prompt.description, translated, this._tpmOn()))
                return;
            const notice = keyringNotice(GLib.get_language_names());
            if (typeof prompt.cancel === 'function')
                prompt.cancel();
            else if (typeof prompt.close === 'function')
                prompt.close();
            Main.notify(notice.title, notice.body);
        } catch (e) {
            console.warn(`Vilna: the keyring window was left as it is: ${e}`);
        }
    }
}
