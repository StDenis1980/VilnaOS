// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) The fingerprint hint of the login and lock screens as one sentence,
// «Введіть пароль або покладіть палець на сенсор» (lib/loginHint.js says
// why). It wraps AuthPrompt.setMessage, which both screens use in GNOME
// Shell 46 to 51, and recognises GNOME's hint by its translated text, since
// the numbers of the message types differ between versions. Any other
// message is left alone, apart from brackets around a whole message; any
// error leaves the message as GNOME made it.

import GLib from 'gi://GLib';
import Gettext from 'gettext';

import * as AuthPrompt from 'resource:///org/gnome/shell/gdm/authPrompt.js';
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';

import {GNOME_PLACE, GNOME_SWIPE, loginHint} from './lib/loginHint.js';

export class LoginHint {
    constructor() {
        this._injections = null;
    }

    enable() {
        const Prompt = AuthPrompt.AuthPrompt;
        if (typeof Prompt?.prototype?.setMessage !== 'function')
            return;
        this._injections = new InjectionManager();
        this._injections.overrideMethod(Prompt.prototype, 'setMessage', original => function (message, ...rest) {
            let shown = message;
            try {
                // Read at each message: the language of the screen can change.
                const shell = Gettext.domain('gnome-shell');
                const gnome = {place: shell.gettext(GNOME_PLACE), swipe: shell.gettext(GNOME_SWIPE)};
                shown = loginHint(message, gnome, GLib.get_language_names());
            } catch (e) {
                console.warn(`Vilna: the login hint was left as it is: ${e}`);
            }
            return original.call(this, shown, ...rest);
        });
    }

    disable() {
        this._injections?.clear();
        this._injections = null;
    }
}
