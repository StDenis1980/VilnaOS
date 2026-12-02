// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) The fingerprint hint of the login and lock screens without brackets
// (lib/loginHint.js says why). It wraps AuthPrompt.setMessage, which both
// screens use in GNOME Shell 46 to 51, and changes only a message wholly in
// round brackets: GNOME's hints are written that way, errors and the
// prompts of PAM are not. Any error leaves the message as GNOME made it.

import * as AuthPrompt from 'resource:///org/gnome/shell/gdm/authPrompt.js';
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';

import {unbracketHint} from './lib/loginHint.js';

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
                shown = unbracketHint(message);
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
