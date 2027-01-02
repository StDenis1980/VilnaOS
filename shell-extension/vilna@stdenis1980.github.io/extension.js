// SPDX-License-Identifier: GPL-3.0-or-later
//
// Vilna's GNOME Shell extension. See ../README.md.
//
// It runs in three session modes:
//  - user: everything (password layout, Gloxi above, Gloxi at the right
//    edge, the Gloxi side panel, D-Bus, the VPN offer after a Wi-Fi login page,
//    the light or dark Vilna colours of the dock, its transparency and springy icons, the Vilna icon theme of the light or dark style, Vilna's window motion and rubber windows, the desktop widgets,
//    the sound theme, the «keyring not unlocked» window replaced by a notice while the TPM key opens the keyring (keyringNotice.js), one notification after an automatic rollback of an update,
//    the dock button «Show Apps» named «Apps», «Програми» (appsButton.js));
//  - unlock-dialog: kept enabled while the screen is locked, so the
//    password field of the lock screen gets the Latin layout too; the
//    Gloxi panel (with its chat) and the desktop widgets are stopped
//    while locked and come back on unlock;
//  - in every mode: the fingerprint hint of the login and lock screens
//    as one sentence, «Enter your password or place your finger on the
//    sensor» (loginHint.js);
//  - gdm: the login screen: the password layout, and the person picked at
//    once so that a finger on the sensor is enough (loginUser.js).

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {ColorSchemeClass} from './colorScheme.js';
import {Dock} from './dock.js';
import {DockLook} from './dockLook.js';
import {DockMotion} from './dockMotion.js';
import {IconTheme} from './iconTheme.js';
import {AppsButton} from './appsButton.js';
import {KeepAbove} from './keepAbove.js';
import {KeyringNotice} from './keyringNotice.js';
import {LiveWallpaper} from './liveWallpaper.js';
import {LoginHint} from './loginHint.js';
import {LoginUser} from './loginUser.js';
import {PanelPlacement} from './panel.js';
import {PasswordLayout} from './passwordLayout.js';
import {RollbackNotice} from './rollbackNotice.js';
import {VilnaShellService} from './dbus.js';
import {VpnOffer} from './vpnOffer.js';
import {WindowMotion} from './windowMotion.js';
import {Sounds} from './sounds.js';
import {Wobble} from './wobble.js';
import {WidgetLook} from './widgetLook.js';
import {Widgets} from './widgets.js';

export default class VilnaExtension extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._password = new PasswordLayout(this._settings);
        this._password.enable();
        this._loginHint = new LoginHint();
        this._loginHint.enable();
        this._userParts = null;
        this._privateParts = null;
        this._loginUser = null;
        this._sessionId = Main.sessionMode.connect('updated', () => this._syncSessionMode());
        this._syncSessionMode();
        console.warn(`Vilna: extension ${this.metadata['version-name']} enabled, session mode ${Main.sessionMode.currentMode}`);
    }

    disable() {
        // Called on logout and when the extension is turned off; while the
        // screen is locked it stays enabled (unlock-dialog).
        Main.sessionMode.disconnect(this._sessionId);
        this._sessionId = 0;
        this._stopPrivateParts();
        this._stopUserParts();
        this._loginUser?.disable();
        this._loginUser = null;
        this._loginHint.disable();
        this._loginHint = null;
        this._password.disable();
        this._password = null;
        this._settings = null;
    }

    _syncSessionMode() {
        // Windows exist only in the person's own session, not on the login
        // screen. While locked the parts keep running: the windows are
        // hidden anyway, and stopping would reshuffle them on every unlock.
        const greeter = Main.sessionMode.isGreeter;
        if (!greeter && !this._userParts)
            this._startUserParts();
        else if (greeter && this._userParts)
            this._stopUserParts();
        // What shows the person's own things (the Gloxi panel with its chat,
        // the desktop widgets) is not shown on the lock screen: it is
        // stopped while locked and started again on unlock.
        const private_ = !greeter && !Main.sessionMode.isLocked;
        if (private_ && !this._privateParts)
            this._startPrivateParts();
        else if (!private_ && this._privateParts)
            this._stopPrivateParts();
        if (greeter && !this._loginUser) {
            this._loginUser = new LoginUser(this._settings);
            this._loginUser.enable();
        } else if (!greeter && this._loginUser) {
            this._loginUser.disable();
            this._loginUser = null;
        }
    }

    _startPrivateParts() {
        const dock = new Dock(this._settings, this.dir);
        this._privateParts = [
            dock,
            new Widgets(this._settings, () => this.openPreferences(), this.dir, text => dock.ask(text)),
        ];
        for (const part of this._privateParts)
            part.enable();
    }

    _stopPrivateParts() {
        for (const part of (this._privateParts ?? []).reverse())
            part.disable();
        this._privateParts = null;
    }

    _startUserParts() {
        this._userParts = [
            new KeepAbove(this._settings, Date.now, () => new Gio.Settings(
                {schema_id: 'org.gnome.desktop.a11y.applications'},
            ).get_boolean('screen-reader-enabled'), run => GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
                run();
                return GLib.SOURCE_REMOVE;
            })),
            new PanelPlacement(this._settings),
            new VilnaShellService(this._settings),
            new VpnOffer(this._settings),
            new KeyringNotice(),
            new RollbackNotice(this._settings),
            new ColorSchemeClass(),
            new IconTheme(this._settings),
            new DockLook(this._settings),
            new AppsButton(),
            new DockMotion(this._settings),
            new WindowMotion(this._settings),
            new Wobble(this._settings),
            new Sounds(this._settings),
            new WidgetLook(this._settings),
            new LiveWallpaper(this._settings),
        ];
        for (const part of this._userParts)
            part.enable();
    }

    _stopUserParts() {
        for (const part of (this._userParts ?? []).reverse())
            part.disable();
        this._userParts = null;
    }
}
