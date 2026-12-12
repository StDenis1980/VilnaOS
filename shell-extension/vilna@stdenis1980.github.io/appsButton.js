// SPDX-License-Identifier: GPL-3.0-or-later
//
// (м) The dock button «Показати програми» is called «Програми» (lib/appsButton.js
// says why). GNOME sets the button's label and its accessible name through
// DashItemContainer.setLabelText, from ShowAppsIcon.setDragApp, in GNOME
// Shell 46 to 51; Dash to Dock's button is a subclass of ShowAppsIcon, so one
// wrap on ShowAppsIcon covers both docks. The label is recognised by GNOME's
// translated text, so «Unpin» while dragging stays GNOME's. Any error leaves
// GNOME's name.

import GLib from 'gi://GLib';
import Gettext from 'gettext';

import * as Dash from 'resource:///org/gnome/shell/ui/dash.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';

import {GNOME_SHOW_APPS, appsButtonLabel} from './lib/appsButton.js';

// The buttons that already exist: the overview's dash and each Dash to Dock.
function showAppsButtons() {
    const found = [];
    const walk = actor => {
        if (actor instanceof Dash.ShowAppsIcon) {
            found.push(actor);
            return;
        }
        for (const child of actor.get_children())
            walk(child);
    };
    walk(Main.uiGroup);
    return found;
}

function refresh() {
    for (const button of showAppsButtons()) {
        try {
            button.setDragApp(null);
        } catch (e) {
            console.warn(`Vilna: the apps button label was not refreshed: ${e}`);
        }
    }
}

export class AppsButton {
    constructor() {
        this._injections = null;
    }

    enable() {
        const Icon = Dash.ShowAppsIcon;
        if (typeof Icon?.prototype?.setLabelText !== 'function')
            return;
        this._injections = new InjectionManager();
        this._injections.overrideMethod(Icon.prototype, 'setLabelText', original => function (text, ...rest) {
            let shown = text;
            try {
                // Read each time: the language of the Shell can change.
                const gnome = Gettext.domain('gnome-shell').gettext(GNOME_SHOW_APPS);
                shown = appsButtonLabel(text, gnome, GLib.get_language_names());
            } catch (e) {
                console.warn(`Vilna: the apps button keeps GNOME's name: ${e}`);
            }
            return original.call(this, shown, ...rest);
        });
        refresh();
    }

    disable() {
        this._injections?.clear();
        this._injections = null;
        refresh();
    }
}
