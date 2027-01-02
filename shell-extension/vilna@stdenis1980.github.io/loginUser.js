// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) On the login screen, pick the person at once (lib/loginUser.js says
// whom and why), so a finger on the sensor is enough to log in.
//
// It runs only in the gdm session mode. It does what a click on the name
// does (LoginDialog._onUserListActivated), once per login screen: Cancel
// brings the list back and leaves it there, for whoever else wants to log
// in. After sleep or another virtual console GNOME shows the list again;
// then a person is picked once more. Nothing is picked when the list is turned
// off (disable-user-list), a
// timed login is counting down or somebody is already chosen. Any error
// leaves the login screen as GNOME made it.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as LoginDialog from 'resource:///org/gnome/shell/gdm/loginDialog.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {pickLoginUser} from './lib/loginUser.js';

// The accounts load in the background; give up after this long.
const WAIT_MS = 5000;
const STEP_MS = 100;

export class LoginUser {
    constructor(settings) {
        this._settings = settings;
        this._injections = null;
        this._timeouts = new Set();
        this._seen = new WeakSet();
        this._pending = new WeakSet();
        this._sleepBus = null;
        this._sleepId = 0;
    }

    enable() {
        const Dialog = LoginDialog.LoginDialog;
        if (typeof Dialog?.prototype?._showUserList !== 'function')
            return;
        this._injections = new InjectionManager();
        const self = this;
        this._injections.overrideMethod(Dialog.prototype, '_showUserList', original => function (...args) {
            const result = original.apply(this, args);
            self._schedule(this);
            return result;
        });
        // GNOME calls this when the login screen becomes active again, for
        // example after a switch to another virtual console or after sleep.
        if (typeof Dialog.prototype._loginScreenSessionActivated === 'function') {
            this._injections.overrideMethod(Dialog.prototype, '_loginScreenSessionActivated', original => function (...args) {
                const result = original.apply(this, args);
                self._again(this);
                return result;
            });
        }
        // logind announces the return from sleep, also when the login
        // session itself did not become inactive.
        try {
            const bus = Gio.DBus.system;
            if (bus) {
                this._sleepId = bus.signal_subscribe('org.freedesktop.login1', 'org.freedesktop.login1.Manager',
                    'PrepareForSleep', '/org/freedesktop/login1', null, Gio.DBusSignalFlags.NONE,
                    (_bus, _sender, _path, _iface, _signal, parameters) => {
                        try {
                            const [aboutToSuspend] = parameters.deepUnpack();
                            if (aboutToSuspend !== false)
                                return;
                            const current = Main.screenShield?._dialog;
                            if (!(current instanceof Dialog))
                                return;
                            // An inactive login screen waits until it becomes active.
                            if (current._greeterSessionProxy?.Active === false)
                                return;
                            self._again(current);
                        } catch (e) {
                            console.warn(`Vilna: the login screen did not pick a person after sleep: ${e}`);
                        }
                    });
                this._sleepBus = bus;
            }
        } catch (e) {
            console.warn(`Vilna: the login screen does not follow sleep: ${e}`);
        }
        // The login screen may already show its list.
        const dialog = Main.screenShield?._dialog;
        if (dialog instanceof Dialog)
            this._schedule(dialog);
    }

    disable() {
        this._injections?.clear();
        this._injections = null;
        if (this._sleepBus && this._sleepId)
            this._sleepBus.signal_unsubscribe(this._sleepId);
        this._sleepBus = null;
        this._sleepId = 0;
        this._pending = new WeakSet();
        for (const id of this._timeouts)
            GLib.source_remove(id);
        this._timeouts.clear();
    }

    _again(dialog) {
        try {
            // The resume and the activation of the session may both come:
            // one waiting timer is enough.
            if (this._pending.has(dialog))
                return;
            this._seen.delete(dialog);
            this._schedule(dialog);
        } catch (e) {
            console.warn(`Vilna: the login screen did not pick a person again: ${e}`);
        }
    }

    _schedule(dialog) {
        if (this._seen.has(dialog) || !this._settings.get_boolean('login-pick-user'))
            return;
        this._seen.add(dialog);
        let waited = 0;
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, STEP_MS, () => {
            waited += STEP_MS;
            if (!dialog._userListLoaded && waited < WAIT_MS)
                return GLib.SOURCE_CONTINUE;
            this._timeouts.delete(id);
            this._pending.delete(dialog);
            try {
                this._pick(dialog);
            } catch (e) {
                console.warn(`Vilna: the login screen did not pick a person: ${e}`);
            }
            return GLib.SOURCE_REMOVE;
        });
        this._timeouts.add(id);
        this._pending.add(dialog);
    }

    _pick(dialog) {
        // One line in the journal says why a person was or was not picked,
        // so a login screen that asks for a name can be told from one where
        // this extension never ran.
        const why = !dialog._userListLoaded ? 'the user list did not load'
            : dialog._disableUserList ? 'the user list is turned off'
            : dialog._timedLoginBatch ? 'a timed login is counting down'
            : dialog._user ? 'somebody is already chosen'
            : !dialog._userSelectionBox?.visible || !dialog._userList ? 'the user list is not shown'
            : null;
        if (why) {
            console.warn(`Vilna: login screen: nobody picked, ${why}`);
            return;
        }
        const users = (dialog._userManager?.list_users() ?? [])
            .filter(u => dialog._userList.containsUser(u))
            .map(u => ({name: u.get_user_name(), loginTime: Number(u.get_login_time())}));
        const name = pickLoginUser(users);
        console.warn(`Vilna: login screen: ${users.length} listed, picked ${name ?? 'nobody'}`);
        const item = name ? dialog._userList.getItemFromUserName(name) : null;
        if (item)
            dialog._onUserListActivated(item);
    }
}
