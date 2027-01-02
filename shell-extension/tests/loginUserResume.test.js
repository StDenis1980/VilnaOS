// SPDX-License-Identifier: GPL-3.0-or-later
//
// The login screen picks a person again after sleep or another virtual
// console (#859). The real loginUser.js runs with stand-ins for GNOME.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';

import {pickLoginUser} from '../vilna@stdenis1980.github.io/lib/loginUser.js';

const FILE = new URL('../vilna@stdenis1980.github.io/loginUser.js', import.meta.url);
const source = fs.readFileSync(FILE, 'utf8');
const IMPORT = /^import\s+(?:(\w+)|\*\s+as\s+(\w+)|\{([^}]+)\})\s+from\s+'([^']+)';[ \t]*$/gm;
const body = source.replace(IMPORT, '').replace(/^export class /gm, 'class ');
const factory = new vm.Script(
    '(function(Gio, GLib, InjectionManager, LoginDialog, Main, pickLoginUser, console) {\n' +
    body + '\nreturn LoginUser;\n})',
    {filename: FILE.pathname}).runInThisContext();

const TWO = [['anna', 1764600000], ['boris', 1764700000]];

function start(t, options = {}) {
    const timers = new Map();
    const warnings = [];
    const handlers = new Map();
    let nextId = 1;
    const state = {
        enabled: options.enabled ?? true,
        timers, warnings, handlers,
        users: options.users ?? TWO,
    };
    const GLib = {
        PRIORITY_DEFAULT: 0,
        SOURCE_CONTINUE: true,
        SOURCE_REMOVE: false,
        timeout_add(_priority, _ms, callback) {
            const id = nextId++;
            timers.set(id, callback);
            return id;
        },
        source_remove: id => timers.delete(id),
    };
    class InjectionManager {
        constructor() { this.saved = []; }
        overrideMethod(prototype, name, create) {
            const original = prototype[name];
            this.saved.push([prototype, name, original]);
            prototype[name] = create(original);
        }
        clear() {
            for (const [prototype, name, original] of this.saved)
                prototype[name] = original;
            this.saved = [];
        }
    }
    const emit = aboutToSuspend => {
        const parameters = {deepUnpack: () => [aboutToSuspend]};
        for (const callback of [...handlers.values()])
            callback(null, ':1.5', '/org/freedesktop/login1', 'org.freedesktop.login1.Manager', 'PrepareForSleep', parameters);
    };
    const manager = {
        signal_subscribe(sender, iface, signal, path, _arg, flags, callback) {
            assert.deepEqual([sender, iface, signal, path, flags], [
                'org.freedesktop.login1', 'org.freedesktop.login1.Manager',
                'PrepareForSleep', '/org/freedesktop/login1', 0,
            ]);
            if (options.noSystemBus)
                throw new Error('system bus unavailable');
            const id = nextId++;
            handlers.set(id, callback);
            return id;
        },
        signal_unsubscribe(id) { handlers.delete(id); },
    };
    const Gio = {DBus: {system: manager}, DBusSignalFlags: {NONE: 0}};
    class Dialog {
        constructor() {
            this.activated = [];
            this._user = null;
            this._userListLoaded = !options.unloaded;
            this._disableUserList = false;
            this._timedLoginBatch = null;
            this._userSelectionBox = {visible: true};
            this._greeterSessionProxy = {Active: true};
            this._userManager = {
                list_users: () => state.users.map(([name, time]) => ({
                    get_user_name: () => name,
                    get_login_time: () => time,
                })),
            };
            this._userList = {
                containsUser: () => true,
                getItemFromUserName: name => ({name}),
            };
        }
        _showUserList() {
            this._user = null;
            this._userSelectionBox.visible = true;
            return 'list';
        }
        _onUserListActivated(item) {
            this.activated.push(item.name);
            this._user = {name: item.name};
            this._userSelectionBox.visible = false;
        }
        _loginScreenSessionActivated() {
            if (this._user)
                this._showUserList();
            return 'active';
        }
    }
    if (options.oldShell)
        delete Dialog.prototype._loginScreenSessionActivated;
    const Main = {screenShield: {_dialog: null}};
    const LoginUser = factory(Gio, GLib, InjectionManager, {LoginDialog: Dialog}, Main,
        pickLoginUser, {warn: message => warnings.push(message)});
    const dialog = new Dialog();
    Main.screenShield._dialog = dialog;
    const login = new LoginUser({get_boolean: key => {
        assert.equal(key, 'login-pick-user');
        return state.enabled;
    }});
    const tick = () => {
        for (const [id, callback] of [...timers]) {
            if (timers.has(id) && !callback())
                timers.delete(id);
        }
    };
    const sleepSignal = aboutToSuspend => {
        // In GNOME 51 the screen shield cancels the prompt before sleep.
        if (aboutToSuspend && dialog._user)
            dialog._showUserList();
        emit(aboutToSuspend);
    };
    let disabled = false;
    const disable = () => {
        if (!disabled) {
            disabled = true;
            login.disable();
        }
    };
    login.enable();
    t.after(disable);
    return {
        state, dialog, Dialog, Main, login, tick, disable,
        show: () => {
            dialog._showUserList();
            tick();
        },
        sleep: () => sleepSignal(true),
        resume: () => sleepSignal(false),
        emitResume: () => emit(false),
        returnToLogin: () => dialog._loginScreenSessionActivated(),
    };
}

test('the harness knows every import of loginUser.js', () => {
    const known = [
        'gi://Gio',
        'gi://GLib',
        'resource:///org/gnome/shell/extensions/extension.js',
        'resource:///org/gnome/shell/gdm/loginDialog.js',
        'resource:///org/gnome/shell/ui/main.js',
        './lib/loginUser.js',
    ];
    const imports = [...source.matchAll(IMPORT)].map(m => m[4]);
    assert.equal(imports.length, (source.match(/^import\b/gm) ?? []).length);
    for (const name of imports)
        assert.ok(known.includes(name), name);
});

test('after sleep the person who logged in last is picked again', t => {
    const h = start(t);
    h.show();
    assert.deepEqual(h.dialog.activated, ['boris']);
    h.sleep();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris'], 'nothing is picked while going to sleep');
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
});

test('every resume picks again, with the accounts of that moment', t => {
    const h = start(t);
    h.show();
    h.sleep();
    h.resume();
    h.tick();
    h.state.users = [['anna', 1764800000], ['boris', 1764700000]];
    h.sleep();
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris', 'anna']);
});

test('the only person is picked again after sleep', t => {
    const h = start(t, {users: [['anna', 0]]});
    h.show();
    h.sleep();
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['anna', 'anna']);
});

test('returning to the login screen from another virtual console picks again', t => {
    const h = start(t);
    h.show();
    assert.equal(h.returnToLogin(), 'active');
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
});

test('Cancel leaves the list, before and after sleep', t => {
    const h = start(t);
    h.show();
    assert.equal(h.dialog._showUserList(), 'list');
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
    h.sleep();
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
    h.dialog._showUserList();
    h.tick();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
});

for (const order of ['resume first', 'activation first']) {
    test('two signals of one return make one choice: ' + order, t => {
        const h = start(t);
        h.show();
        h.sleep();
        if (order === 'resume first') {
            h.resume();
            h.returnToLogin();
        } else {
            h.returnToLogin();
            h.resume();
        }
        assert.equal(h.state.timers.size, 1);
        h.tick();
        assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
    });

    test('two signals in separate moments still end with one person chosen: ' + order, t => {
        const h = start(t);
        h.show();
        h.sleep();
        const steps = order === 'resume first'
            ? [h.resume, h.returnToLogin]
            : [h.returnToLogin, h.resume];
        for (const step of steps) {
            step();
            h.tick();
        }
        assert.equal(h.dialog._user?.name, 'boris');
        assert.equal(h.state.timers.size, 0);
    });
}

test('a resume during the first wait does not add another timer', t => {
    const h = start(t, {unloaded: true});
    h.show();
    assert.equal(h.state.timers.size, 1);
    h.sleep();
    h.resume();
    assert.equal(h.state.timers.size, 1);
    h.dialog._userListLoaded = true;
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
});

const blocked = [
    ['the setting is off', h => { h.state.enabled = false; }],
    ['the user list is turned off', h => { h.dialog._disableUserList = true; }],
    ['a timed login is counting down', h => { h.dialog._timedLoginBatch = {}; }],
    ['the user list is not shown', h => { h.dialog._userSelectionBox.visible = false; }],
    ['several people never logged in', h => { h.state.users = [['anna', 0], ['boris', 0]]; }],
];
for (const [reason, change] of blocked) {
    test('nothing is picked after sleep or a return when ' + reason, t => {
        const h = start(t);
        h.show();
        h.sleep();
        change(h);
        h.resume();
        h.tick();
        assert.deepEqual(h.dialog.activated, ['boris']);

        const k = start(t);
        k.show();
        k.dialog._showUserList();
        change(k);
        k.returnToLogin();
        k.tick();
        assert.deepEqual(k.dialog.activated, ['boris']);
    });
}

test('a person still chosen is left alone after sleep', t => {
    const h = start(t);
    h.show();
    h.emitResume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
    assert.equal(h.dialog._user.name, 'boris');
});

test('an inactive login screen waits until it becomes active', t => {
    const h = start(t);
    h.show();
    h.sleep();
    h.dialog._greeterSessionProxy.Active = false;
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
    h.dialog._greeterSessionProxy.Active = true;
    h.returnToLogin();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
});

test('a resume touches no other dialog', t => {
    const h = start(t);
    h.show();
    for (const other of [null, {}, {_userListLoaded: true}]) {
        h.Main.screenShield._dialog = other;
        h.resume();
        assert.equal(h.state.timers.size, 0);
    }
    h.Main.screenShield = null;
    h.resume();
    assert.equal(h.state.timers.size, 0);
    assert.deepEqual(h.dialog.activated, ['boris']);
});

test('accounts that never load do not keep the timer forever', t => {
    const h = start(t);
    h.show();
    h.sleep();
    h.dialog._userListLoaded = false;
    h.resume();
    assert.equal(h.state.timers.size, 1);
    for (let i = 0; i < 50; i++)
        h.tick();
    assert.equal(h.state.timers.size, 0);
    assert.deepEqual(h.dialog.activated, ['boris']);
});

test('disabling removes the sleep signal, the timers and both overrides', t => {
    const h = start(t);
    h.show();
    assert.equal(h.state.handlers.size, 1);
    h.sleep();
    h.resume();
    assert.equal(h.state.timers.size, 1);
    h.disable();
    assert.equal(h.state.handlers.size, 0);
    assert.equal(h.state.timers.size, 0);
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
    h.returnToLogin();
    h.dialog._showUserList();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
});

test('a Shell without the return hook still picks after sleep', t => {
    const h = start(t, {oldShell: true});
    h.show();
    h.sleep();
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
});

test('without a system bus the first choice and the return still work', t => {
    const h = start(t, {noSystemBus: true});
    h.show();
    assert.deepEqual(h.dialog.activated, ['boris']);
    h.returnToLogin();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris', 'boris']);
});

test('an error on return leaves the original call intact', t => {
    const h = start(t);
    h.show();
    h.login._settings = {get_boolean() { throw new Error('settings unavailable'); }};
    assert.equal(h.returnToLogin(), 'active');
    h.resume();
    h.tick();
    assert.deepEqual(h.dialog.activated, ['boris']);
    assert.ok(h.state.warnings.some(w => w.includes('settings unavailable')));
});
