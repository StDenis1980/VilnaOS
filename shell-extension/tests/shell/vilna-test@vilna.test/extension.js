// SPDX-License-Identifier: GPL-3.0-or-later
//
// Test helper for tests/shell/run.sh: runs inside a headless GNOME Shell
// next to the Vilna extension, drives it, and writes PASS/FAIL lines to
// $VILNA_TEST_OUT. Never installed outside the test.

import Atk from 'gi://Atk';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as LoginDialog from 'resource:///org/gnome/shell/gdm/loginDialog.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as Keyboard from 'resource:///org/gnome/shell/ui/status/keyboard.js';

const UUID = 'vilna@stdenis1980.github.io';
const ENABLED = 1; // ExtensionState.ENABLED
const GLOXI = 'io.github.stdenis1980.Gloxi';
const SANDRO = 'io.github.stdenis1980.Gloxi.SandroDialog';
const OTHER = 'org.example.Other';

const lines = [];
// GNOME 51 removed Clutter.get_default_backend(); the backend now comes from the stage's context.
const defaultSeat = () => (Clutter.get_default_backend
    ? Clutter.get_default_backend()
    : global.stage.context.get_backend()).get_default_seat();

// GNOME 51 gave grab-op-begin/end a third argument (the sprite); older Shells have two.
function emitGrab(name, window, op) {
    try {
        global.display.emit(name, window, op);
    } catch (_e) {
        global.display.emit(name, window, op, null);
    }
}

const sleep = ms => new Promise(resolve => GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
    resolve();
    return GLib.SOURCE_REMOVE;
}));

function check(name, got, want) {
    const ok = JSON.stringify(got) === JSON.stringify(want);
    lines.push(`${ok ? 'PASS' : 'FAIL'} ${name}: got ${JSON.stringify(got)}${ok ? '' : `, want ${JSON.stringify(want)}`}`);
    // Also to the Shell's log, so that a run that hangs shows how far it got.
    console.log(`vilna-test: ${lines.at(-1)}`);
}

function flush() {
    const out = GLib.getenv('VILNA_TEST_OUT');
    if (out)
        GLib.file_set_contents(out, `${lines.join('\n')}\nEND\n`);
}

// Every ease on a window actor, by WM class: what the window motion module
// handed to Clutter (Shell's own path ends in the same prototype method).
const eases = {};
function spyEases() {
    const ease = Clutter.Actor.prototype.ease;
    Clutter.Actor.prototype.ease = function (params) {
        const cls = this instanceof Meta.WindowActor ? this.meta_window?.get_wm_class() : null;
        if (cls)
            (eases[cls] ??= []).push([params.duration, params.mode]);
        return ease.call(this, params);
    };
}
const lastEase = cls => eases[cls]?.at(-1) ?? null;
const Mode = Clutter.AnimationMode;

async function waitFor(predicate, ms = 5000) {
    for (let t = 0; t < ms && !predicate(); t += 100)
        await sleep(100);
    return predicate();
}

// The schema sits in the extension's schemas/ folder (development copy) or
// with the system schemas (the RPM), as Extension.getSettings() looks.
function vilnaSettings() {
    const dir = Main.extensionManager.lookup(UUID).dir.get_child('schemas');
    const source = dir.get_child('gschemas.compiled').query_exists(null)
        ? Gio.SettingsSchemaSource.new_from_directory(
            dir.get_path(), Gio.SettingsSchemaSource.get_default(), false)
        : Gio.SettingsSchemaSource.get_default();
    return new Gio.Settings({settings_schema: source.lookup('org.gnome.shell.extensions.vilna', true)});
}

const manager = () => Keyboard.getInputSourceManager();
const current = () => manager().currentSource?.id ?? null;
const source = id => Object.values(manager().inputSources).find(s => s.id === id);
const indicator = () => Main.layoutManager.uiGroup.get_children()
    .find(a => a.has_style_class_name?.('vilna-layout-indicator'));

async function useLayout(id) {
    source(id).activate(true);
    await sleep(200);
}

async function focus(actor) {
    if (actor)
        actor.grab_key_focus();
    else
        global.stage.set_key_focus(null);
    await sleep(400);
}

async function passwordFields() {
    const entry = new St.PasswordEntry({width: 200});
    const repeat = new St.PasswordEntry({width: 200});
    const plain = new St.Entry({width: 200});
    for (const actor of [entry, repeat, plain])
        Main.layoutManager.addTopChrome(actor);
    entry.set_position(300, 300);
    repeat.set_position(300, 360);
    plain.set_position(300, 420);
    await sleep(300); // allocated and mapped before taking focus
    repeat.set_position(300, 360);
    plain.set_position(300, 420);
    await sleep(300); // allocated and mapped before taking focus

    await useLayout('ua');
    await focus(entry);
    check('password field: purpose', Main.inputMethod.content_purpose, Clutter.InputContentPurpose.PASSWORD);
    check('password field: Latin layout', current(), 'us');
    check('indicator shown with the layout', [indicator()?.visible, indicator()?.label], [true, 'en']);
    await focus(repeat);
    check('repeat-password field keeps Latin', current(), 'us');
    await focus(plain);
    check('plain field: layout given back', current(), 'ua');
    check('indicator hidden', indicator()?.visible ?? false, false);

    await focus(entry);
    await useLayout('pl'); // by hand, inside the field
    await focus(null);
    check('manual switch inside, then leave: original back', current(), 'ua');

    await useLayout('pl');
    await focus(entry);
    check('another Latin layout (Polish) switches to English', current(), 'us');
    await focus(null);
    check('Polish back after the field', current(), 'pl');

    await useLayout('ua');
    await focus(entry);
    const shell = new Gio.Settings({schema_id: 'org.gnome.shell'});
    const enabled = shell.get_strv('enabled-extensions');
    shell.set_strv('enabled-extensions', enabled.filter(u => u !== UUID));
    await waitFor(() => Main.extensionManager.lookup(UUID)?.state !== ENABLED);
    await sleep(300);
    check('disabled inside the field: layout given back', current(), 'ua');
    check('disabled: indicator removed', Boolean(indicator()), false);
    await focus(null);
    shell.set_strv('enabled-extensions', enabled);
    await waitFor(() => Main.extensionManager.lookup(UUID)?.state === ENABLED);
    await useLayout('ua');
    await focus(entry);
    check('enabled again: works', current(), 'us');
    await focus(null);
    for (const actor of [entry, repeat, plain])
        actor.destroy();
}

function nameOwned(name) {
    return new Promise((resolve, reject) => Gio.DBus.session.call('org.freedesktop.DBus',
        '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'NameHasOwner',
        new GLib.Variant('(s)', [name]), null, Gio.DBusCallFlags.NONE, -1, null,
        (connection, result) => {
            try {
                resolve(connection.call_finish(result).deepUnpack()[0]);
            } catch (e) {
                reject(e);
            }
        }));
}

const findWindow = id => global.display.list_all_windows().find(w => w.get_wm_class() === id);
// Every frame of the Gloxi window from its creation, for the log when the
// first placement fails.
const gloxiFrames = [];
function recordGloxiFrames() {
    global.display.connect('window-created', (_d, window) => {
        const note = what => {
            if (window.get_wm_class() === GLOXI)
                gloxiFrames.push([what, GLib.get_monotonic_time() / 1000 | 0, ...frame(window)]);
        };
        for (const signal of ['shown', 'position-changed', 'size-changed'])
            window.connect(signal, () => note(signal));
    });
}

const workArea = () => {
    const a = Main.layoutManager.getWorkAreaForMonitor(Main.layoutManager.primaryIndex);
    return [a.x, a.y, a.width, a.height];
};
const dockPanel = () => {
    const p = Main.layoutManager.uiGroup.get_children().find(a => a.name === 'vilnaGloxiDock');
    return p ? [p.x, p.y, p.width, p.height] : null;
};

function setShellProperty(name, variant) {
    return new Promise((resolve, reject) => Gio.DBus.session.call('io.github.stdenis1980.VilnaShell',
        '/io/github/stdenis1980/VilnaShell', 'org.freedesktop.DBus.Properties', 'Set',
        new GLib.Variant('(ssv)', ['io.github.stdenis1980.VilnaShell1', name, variant]),
        null, Gio.DBusCallFlags.NONE, -1, null, (connection, result) => {
            try {
                connection.call_finish(result);
                resolve(true);
            } catch (e) {
                reject(e);
            }
        }));
}

const frame = w => {
    const r = w.get_frame_rect();
    return [r.x, r.y, r.width, r.height];
};

// Stage A: the Shell keeps the Gloxi window at the right edge.
async function panelPlacement(settings) {
    const gloxi = findWindow(GLOXI);
    const [, top, , height] = workArea();
    const bottom = top + height;
    const tall = h => h - 16;
    // On a slow runner the new position can arrive before the new size (the
    // client resizes in its own time, #1123): wait for the whole frame.
    const first = [1592, top + 8, 320, tall(height)];
    await waitFor(() => frame(gloxi).join() === first.join(), 10000);
    check('panel: a sixth at the right edge on first show', frame(gloxi), first);
    // Should it fail anyway: where the window has been since it appeared.
    if (frame(gloxi).join() !== first.join())
        console.log(`vilna-test: gloxi frames since it appeared: ${JSON.stringify(gloxiFrames)}`);
    settings.set_string('gloxi-panel-size', 'compact');
    await sleep(800);
    check('panel: compact at the bottom right', frame(gloxi), [1592, bottom - 8 - 220, 320, 220]);
    await setShellProperty('GloxiPanelSize', new GLib.Variant('s', 'one-third'));
    await sleep(800);
    check('panel: a third, set over D-Bus', [settings.get_string('gloxi-panel-size'), frame(gloxi)],
        ['one-third', [1272, top + 8, 640, tall(height)]]);
    await setShellProperty('GloxiPanelSize', new GLib.Variant('s', 'half')).catch(() => false);
    await sleep(300);
    check('panel: an unknown size over D-Bus is ignored', settings.get_string('gloxi-panel-size'), 'one-third');
    gloxi.move_resize_frame(true, 300, 200, 500, 600);
    await sleep(500);
    settings.set_string('gloxi-panel-size', 'custom');
    await sleep(800);
    check('panel: custom keeps the size, back at the edge', frame(gloxi), [1920 - 8 - 500, top + 8, 500, 600]);
    await setShellProperty('GloxiPanelEdge', new GLib.Variant('b', false));
    await sleep(300);
    gloxi.move_frame(true, 100, 100);
    settings.set_string('gloxi-panel-size', 'one-sixth');
    await sleep(800);
    check('panel: edge off, the window stays where it is', frame(gloxi).slice(0, 2), [100, 100]);
    settings.set_boolean('gloxi-panel-edge', true);
    await sleep(800);
    check('panel: edge on again', frame(gloxi), [1592, top + 8, 320, tall(height)]);
}

async function windows() {
    const settings = vilnaSettings();
    recordGloxiFrames();
    GLib.file_set_contents(`${GLib.getenv('VILNA_TEST_OUT')}.windows`, '');
    const ready = await waitFor(() => [GLOXI, SANDRO, OTHER].every(findWindow), 15000);
    check('test windows appeared', ready, true);
    if (!ready)
        return;
    await sleep(500);
    check('motion: Gloxi opens in 280 ms', eases[GLOXI]?.[0] ?? null, [280, Mode.EASE_OUT_QUINT]);
    check('motion: other window opens in 280 ms', eases[OTHER]?.[0] ?? null, [280, Mode.EASE_OUT_QUINT]);

    // GTK password field (Wayland text-input): each window holds one
    // focused field, a password one in OTHER and a plain one in Gloxi.
    // Start from the plain field: the windows come up in any order, and if
    // OTHER is focused first, choosing 'ua' there is a switch by hand inside
    // the password field, which the extension rightly keeps.
    findWindow(GLOXI).activate(global.get_current_time());
    await waitFor(() => !(indicator()?.visible ?? false), 5000);
    await useLayout('ua');
    findWindow(OTHER).activate(global.get_current_time());
    await waitFor(() => current() === 'us', 5000);
    check('GTK password field: focused window', global.display.focus_window?.get_wm_class() ?? null, OTHER);
    check('GTK password field: Latin layout', current(), 'us');
    check('GTK password field: indicator shown', indicator()?.visible ?? false, true);
    findWindow(GLOXI).activate(global.get_current_time());
    await waitFor(() => current() === 'ua', 2000);
    check('GTK plain field: layout given back', current(), 'ua');

    // While Sandro asks, Gloxi is not kept above, or a click on it would
    // cover the question (#1021).
    check('Sandro asking: Gloxi not above', findWindow(GLOXI).is_above(), false);
    check('Sandro dialog above', findWindow(SANDRO).is_above(), true);
    check('other window not above', findWindow(OTHER).is_above(), false);
    findWindow(GLOXI).activate(global.get_current_time());
    await sleep(300);
    check('click on Gloxi: still not above', findWindow(GLOXI).is_above(), false);
    settings.set_boolean('gloxi-keep-above', false);
    await sleep(300);
    check('setting off: Sandro dialog still above', findWindow(SANDRO).is_above(), true);
    settings.set_boolean('gloxi-keep-above', true);
    await sleep(300);
    findWindow(SANDRO).delete(global.get_current_time());
    check('Sandro answered: Gloxi above again',
        await waitFor(() => findWindow(GLOXI).is_above(), 3000), true);
    settings.set_boolean('gloxi-keep-above', false);
    await sleep(300);
    check('setting off: Gloxi not above', findWindow(GLOXI).is_above(), false);
    settings.set_boolean('gloxi-keep-above', true);
    await sleep(300);
    check('setting on again: Gloxi above', findWindow(GLOXI).is_above(), true);

    // The other window: a drag lift, then each motion style.
    const otherActor = findWindow(OTHER).get_compositor_private();
    emitGrab('grab-op-begin', findWindow(OTHER), Meta.GrabOp.MOVING);
    check('motion: drag lifts the window', lastEase(OTHER), [150, Mode.EASE_OUT_QUAD]);
    await sleep(400);
    check('motion: lifted by 1%', otherActor.scale_x, 1.01);
    emitGrab('grab-op-end', findWindow(OTHER), Meta.GrabOp.MOVING);
    await sleep(400);
    check('motion: set down after the drag', [otherActor.scale_x, otherActor.pivot_point.x], [1, 0]);
    // Rubber window: the far side lags while the window is dragged and
    // springs back afterwards. GNOME Shell turns animations off on
    // software rendering, as here; turn them on for this part only.
    const softwareOnly = !St.Settings.get().enable_animations;
    if (softwareOnly)
        St.Settings.get().uninhibit_animations();
    const wobble = () => otherActor.get_effect('vilna-wobble');
    const other0 = findWindow(OTHER).get_frame_rect();
    emitGrab('grab-op-begin', findWindow(OTHER), Meta.GrabOp.MOVING);
    check('rubber: effect on while dragged', Boolean(wobble()), true);
    findWindow(OTHER).move_frame(true, other0.x + 160, other0.y + 40);
    await sleep(30);
    const bend = wobble()?.jelly.at(1, 1) ?? [0, 0];
    check('rubber: the window bends with the drag', Math.hypot(...bend) > 2, true);
    // The area Clutter repaints covers the bent edges, or they stay on
    // the screen as a trail behind the dragged window.
    const [, paintBox] = otherActor.get_paint_box();
    check('rubber: repaint covers the bend',
        paintBox.get_width() >= otherActor.width * otherActor.scale_x + 2 * Math.abs(bend[0]) &&
        paintBox.get_height() >= otherActor.height * otherActor.scale_y + 2 * Math.abs(bend[1]), true);
    emitGrab('grab-op-end', findWindow(OTHER), Meta.GrabOp.MOVING);
    check('rubber: effect gone once settled', await waitFor(() => !wobble(), 3000), true);
    findWindow(OTHER).move_frame(true, other0.x, other0.y);
    settings.set_boolean('window-wobble', false);
    emitGrab('grab-op-begin', findWindow(OTHER), Meta.GrabOp.MOVING);
    check('rubber: off by the setting', Boolean(wobble()), false);
    emitGrab('grab-op-end', findWindow(OTHER), Meta.GrabOp.MOVING);
    settings.set_boolean('window-wobble', true);
    if (softwareOnly) {
        St.Settings.get().inhibit_animations();
        emitGrab('grab-op-begin', findWindow(OTHER), Meta.GrabOp.MOVING);
        check('rubber: none with animations off', Boolean(wobble()), false);
        emitGrab('grab-op-end', findWindow(OTHER), Meta.GrabOp.MOVING);
    }
    await sleep(400);

    settings.set_string('window-motion', 'reduced');
    findWindow(OTHER).minimize();
    await sleep(600);
    check('motion: reduced minimise is a 100 ms fade', lastEase(OTHER), [100, Mode.EASE_OUT_QUAD]);
    findWindow(OTHER).unminimize();
    await sleep(600);
    check('motion: reduced unminimise settles', [lastEase(OTHER), otherActor.opacity, otherActor.scale_x],
        [[100, Mode.EASE_OUT_QUAD], 255, 1]);
    // «Reduce motion» of GNOME 51 (not the animations switch): the vilna
    // style then behaves as «reduced».
    if (St.ReducedMotion !== undefined) {
        const a11y = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.interface'});
        settings.set_string('window-motion', 'vilna');
        a11y.set_string('reduced-motion', 'reduce');
        check('reduced motion: the Shell sees the setting',
            await waitFor(() => St.Settings.get().reducedMotion === St.ReducedMotion.REDUCE), true);
        findWindow(OTHER).minimize();
        await sleep(600);
        check('reduced motion: minimise is a 100 ms fade', lastEase(OTHER), [100, Mode.EASE_OUT_QUAD]);
        findWindow(OTHER).unminimize();
        await sleep(600);
        emitGrab('grab-op-begin', findWindow(OTHER), Meta.GrabOp.MOVING);
        await sleep(400);
        check('reduced motion: a drag does not lift the window', otherActor.scale_x, 1);
        emitGrab('grab-op-end', findWindow(OTHER), Meta.GrabOp.MOVING);
        a11y.reset('reduced-motion');
        await waitFor(() => St.Settings.get().reducedMotion !== St.ReducedMotion.REDUCE);
    }

    settings.set_string('window-motion', 'gnome');
    findWindow(OTHER).minimize();
    await sleep(800);
    check('motion: gnome style keeps the Shell\'s 400 ms', lastEase(OTHER), [400, Mode.EASE_OUT_EXPO]);
    findWindow(OTHER).unminimize();
    await sleep(800);
    settings.set_string('window-motion', 'vilna');
    findWindow(GLOXI).activate(global.get_current_time());
    await sleep(300);

    check('D-Bus name owned in the user session', await nameOwned('io.github.stdenis1980.VilnaShell'), true);
    await panelPlacement(settings);

    const [mx, mw, mh] = [0, 1920, 1080];
    check('monitor is 1920x1080', [Main.layoutManager.primaryMonitor.width, Main.layoutManager.primaryMonitor.height], [mw, mh]);
    const top = workArea()[1];
    await sidePanel(settings, [mx, mw, mh, top]);
    findWindow(GLOXI).minimize();
    await sleep(800);
    check('motion: minimise in 450 ms', lastEase(GLOXI), [450, Mode.EASE_IN_OUT_CUBIC]);
    findWindow(GLOXI).unminimize();
    await sleep(800);
    check('motion: unminimise in 450 ms', lastEase(GLOXI), [450, Mode.EASE_IN_OUT_CUBIC]);
    check('motion: shown window settled', [findWindow(GLOXI).get_compositor_private()?.opacity,
        findWindow(GLOXI).get_compositor_private()?.scale_x], [255, 1]);
    findWindow(GLOXI).delete(global.get_current_time());
    await sleep(1500);
    check('motion: close in 196 ms', lastEase(GLOXI), [196, Mode.EASE_IN_CUBIC]);
}

const theDock = () => Main.extensionManager.lookup(UUID)?.stateObj?._privateParts
    ?.find(p => p.constructor.name === 'Dock') ?? null;

// A whole-screen picture for the design review, when VILNA_TEST_SHOTS names
// a folder (tests/shell/run.sh passes it on).
async function shot(name) {
    const dir = GLib.getenv('VILNA_TEST_SHOTS');
    if (!dir)
        return;
    await sleep(600);
    const file = Gio.File.new_for_path(`${dir}/${name}.png`);
    const stream = file.replace(null, false, Gio.FileCreateFlags.NONE, null);
    const shooter = new Shell.Screenshot();
    await new Promise(resolve => shooter.screenshot(false, stream, (s, result) => {
        try {
            s.screenshot_finish(result);
        } catch (e) {
            console.warn(`vilna test: no screenshot: ${e.message}`);
        }
        stream.close(null);
        resolve();
    }));
}

// #1113: the Shell gets no data of a drag, so the panel takes a file from
// its button (the file chooser of the portal, faked here) and from a paste.
async function panelFiles(view, press, click) {
    const bus = Gio.DBus.session;
    const asked = [];
    let answer = [0, ['file:///home/a/My%20bill.pdf']];
    const portal = Gio.DBusExportedObject.wrapJSObject(`<node><interface name="org.freedesktop.portal.FileChooser">
        <method name="OpenFile"><arg type="s" direction="in"/><arg type="s" direction="in"/>
        <arg type="a{sv}" direction="in"/><arg type="o" direction="out"/></method></interface></node>`, {
        OpenFileAsync([parent, title, options], invocation) {
            asked.push([parent, title]);
            const sender = invocation.get_sender();
            const handle = `/org/freedesktop/portal/desktop/request/${sender.slice(1).replace(/\./g, '_')}/` +
                options.handle_token.unpack();
            invocation.return_value(new GLib.Variant('(o)', [handle]));
            const [code, uris] = answer;
            bus.emit_signal(sender, handle, 'org.freedesktop.portal.Request', 'Response',
                new GLib.Variant('(ua{sv})', [code, {uris: new GLib.Variant('as', uris)}]));
        },
    });
    portal.export(bus, '/org/freedesktop/portal/desktop');
    const own = Gio.bus_own_name_on_connection(bus, 'org.freedesktop.portal.Desktop',
        Gio.BusNameOwnerFlags.NONE, null, null);
    await sleep(500);

    await click(view._attach);
    check('side panel: the file button asks the chooser, with no parent window',
        asked, [['', view._t.attach]]);
    check('side panel: the chosen file becomes a request the person sends',
        await waitFor(() => view.entry.get_text() !== '', 3000) && view.entry.get_text(),
        'Read the file “/home/a/My bill.pdf” and tell me briefly what it is about.');

    view.entry.set_text('');
    answer = [1, []];
    await click(view._attach);
    check('side panel: a cancelled chooser leaves the field as it was', view.entry.get_text(), '');

    // As after Ctrl+C on a file in Files.
    const clipboard = St.Clipboard.get_default();
    clipboard.set_content(St.ClipboardType.CLIPBOARD, 'text/uri-list',
        new GLib.Bytes(new TextEncoder().encode('file:///home/a/list.txt\r\n')));
    view.entry.set_text('Sum up');
    view.entry.clutter_text.set_cursor_position(-1);
    view.focus();
    // The V key of a Ukrainian layout types м; a virtual keyboard sends
    // only what the current layout has.
    await useLayout('ua');
    await press(Clutter.KEY_Control_L, Clutter.KEY_Cyrillic_em);
    check('side panel: a pasted file adds its path to what is written',
        await waitFor(() => view.entry.get_text() !== 'Sum up', 3000) && view.entry.get_text(),
        'Sum up “/home/a/list.txt”');
    view.entry.set_text('');
    clipboard.set_text(St.ClipboardType.CLIPBOARD, 'words');
    await useLayout('us');
    await press(Clutter.KEY_Control_L, Clutter.KEY_v);
    check('side panel: pasted words are still words', view.entry.get_text(), 'words');
    // #1175: with a Ukrainian layout words paste, and A, C, X work too.
    view.entry.set_text('');
    await useLayout('ua');
    clipboard.set_text(St.ClipboardType.CLIPBOARD, 'words');
    await press(Clutter.KEY_Control_L, Clutter.KEY_Cyrillic_em);
    check('side panel: words paste with a Ukrainian layout',
        await waitFor(() => view.entry.get_text() !== '', 3000) && view.entry.get_text(), 'words');
    await press(Clutter.KEY_Control_L, Clutter.KEY_Cyrillic_ef);
    await press(Clutter.KEY_Control_L, Clutter.KEY_Cyrillic_che);
    check('side panel: Ctrl+A and Ctrl+X empty the field', view.entry.get_text(), '');
    await press(Clutter.KEY_Control_L, Clutter.KEY_Cyrillic_em);
    check('side panel: and the cut words paste back',
        await waitFor(() => view.entry.get_text() !== '', 3000) && view.entry.get_text(), 'words');
    await useLayout('us');
    // #1176: the keyboard reaches the buttons from the field.
    const focused = () => global.stage.get_key_focus()?.accessible_name ?? null;
    view.entry.set_text('ab');
    view.focus();
    await press(Clutter.KEY_Tab);
    check('side panel: Tab goes from the field to Send', focused(), view._t.send);
    view.focus();
    await press(Clutter.KEY_Shift_L, Clutter.KEY_Tab);
    check('side panel: Shift+Tab goes from the field to the file button', focused(), view._t.attach);
    view.focus();
    view.entry.clutter_text.set_selection(0, 0);
    await press(Clutter.KEY_Left);
    check('side panel: Left at the start of the text leaves the field', focused(), view._t.attach);
    // From a button the focus goes on, round the panel and back to the field.
    view.entry.set_text('ab');
    view.focus();
    const seen = [];
    for (let i = 0; i < 5; i++) {
        await press(Clutter.KEY_Tab);
        seen.push(focused() ?? 'field');
    }
    check('side panel: Tab goes round all controls', seen.join(),
        [view._t.send, view._t.openWindow, view._t.close, view._t.attach, 'field'].join());
    view.focus();
    view.entry.clutter_text.set_cursor_position(0);
    view.entry.clutter_text.set_selection(0, 0);
    await press(Clutter.KEY_Left);
    await press(Clutter.KEY_Left);
    check('side panel: arrows go on from a button', focused(), view._t.close);
    view.focus();
    view.entry.clutter_text.set_selection(2, 2);
    await press(Clutter.KEY_Right);
    check('side panel: Right at the end of the text leaves the field', focused(), view._t.send);
    view.entry.set_text('');
    view.focus();
    Gio.bus_unown_name(own);
    portal.unexport();
    await sleep(300);
}

// Stage B: the side panel the Shell draws in the strip, talking to gloxid.
async function sidePanel(settings, [mx, mw, mh, top]) {
    const seat = defaultSeat();
    const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
    const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    const press = async (...keys) => {
        for (const k of keys)
            keyboard.notify_keyval(GLib.get_monotonic_time(), k, Clutter.KeyState.PRESSED);
        for (const k of [...keys].reverse())
            keyboard.notify_keyval(GLib.get_monotonic_time(), k, Clutter.KeyState.RELEASED);
        await sleep(400);
    };
    const click = async actor => {
        const [x, y] = actor.get_transformed_position();
        const [w, h] = actor.get_transformed_size();
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x + w / 2, y + h / 2);
        await sleep(300);
        const picked = () => global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x + w / 2, y + h / 2);
        if (!await waitFor(() => actor.contains(picked()), 3000)) {
            const chain = [];
            for (let a = picked(); a; a = a.get_parent())
                chain.push(`${a.constructor?.name} ${a.name} ${a.get_size()}`);
            lines.push(`NOTE click: under the pointer ${chain.join(' < ')}, starting up ${Main.layoutManager._startingUp}, panel open ${theDock()?.panel !== null}`);
        }
        pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
        await sleep(100);
        pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
        await sleep(600);
    };
    const panelFocused = () => {
        const focus = global.stage.get_key_focus();
        return Boolean(focus && theDock()?.panel?.contains(focus));
    };
    const dock = theDock();

    settings.set_boolean('gloxi-dock', true);
    await sleep(500);
    check('side panel: closed until opened', [dockPanel(), workArea()[2]], [null, mw]);
    const button = Main.panel.statusArea['vilna-gloxi-panel'];
    check('side panel: a button in the top bar with a name', Boolean(button?.accessible_name), true);

    // Super+W with windows open: they step aside for the cards and come
    // back (the cards are never over windows).
    findWindow(OTHER).activate(global.get_current_time());
    await sleep(300);
    const cards = theWidgets();
    cards.toggle();
    check('widgets: the windows step aside', await waitFor(() => findWindow(OTHER).minimized, 3000), true);
    cards.toggle();
    check('widgets: and come back with the focus',
        await waitFor(() => !findWindow(OTHER).minimized && global.display.focus_window !== null, 3000), true);
    cards.toggle();
    await waitFor(() => findWindow(OTHER).minimized, 3000);
    findWindow(OTHER).activate(global.get_current_time());
    check('widgets: a window that takes the focus ends it',
        await waitFor(() => !cards.panel.open && !findWindow(OTHER).minimized, 3000), true);
    await sleep(300);
    await press(Clutter.KEY_Super_L, Clutter.KEY_g);
    await sleep(600);
    check('side panel: Super+G opens it', settings.get_boolean('gloxi-panel-open'), true);
    check('strip: work area without it', workArea(), [mx, top, 1600, mh - top]);
    check('strip: panel below the top bar', dockPanel(), [1600, top, 320, mh - top]);
    const view = dock.view;
    check('side panel: said hello to gloxid as the panel', panelRequests[0]?.params?.client ?? null, 'panel');
    // It starts again with Gloxi saying it is an AI (ADR 0033).
    check('side panel: the kept conversation, only what was said',
        await waitFor(() => view.chat.lines.length === 3, 3000) && view.chat.lines.map(l => `${l.kind}: ${l.text}`),
        [`gloxi: ${view._t.aiNotice}`, 'user: Що сьогодні?', 'gloxi: О 15:00 зустріч з Дмитром.']);
    check('side panel: ready to type', panelFocused(), true);
    check('side panel: the field\'s name starts with what it shows',
        Boolean(view.entry.accessible_name) && view.entry.hint_text.startsWith(view.entry.accessible_name), true);

    // What Orca would read: the list's ATK notifications (AT-SPI Announcement).
    const heard = [];
    const listAccessible = view._list.get_accessible();
    const hearing = listAccessible.connect('notification', (_a, words, politeness) => heard.push([words, politeness]));
    view.entry.set_text('Увімкни темну тему');
    await press(Clutter.KEY_Return);
    check('side panel: Enter sends, the answer streams in',
        await waitFor(() => view.chat.lines.length === 6 && !view.chat.busy, 3000) &&
            view.chat.lines.slice(3).map(l => `${l.kind}: ${l.text}`),
        ['user: Увімкни темну тему', 'gloxi: Готово: темну тему ввімкнено.', 'action: Settings: dark theme']);
    check('side panel: the field is empty again', view.entry.get_text(), '');
    // The field grows with long text, up to a few lines, and Shift+Enter
    // starts a new line instead of sending (Build12.29: one short line).
    const oneLine = view.fieldHeight;
    view.entry.set_text('Нагадай мені завтра зранку '.repeat(3).trim());
    await sleep(300);
    const grown = view.fieldHeight;
    view.entry.set_text('рядок\n'.repeat(60).trim());
    await sleep(300);
    const tall = view.fieldHeight;
    check(`side panel: the field grows with long text, then stops growing (${oneLine}, ${grown}, ${tall} px)`,
        [grown > oneLine * 1.5, tall > grown, tall < 400], [true, true, true]);
    view.entry.set_text('перший рядок');
    view.entry.clutter_text.set_cursor_position(-1);
    const sent = panelRequests.filter(r => r.method === 'chat.submit').length;
    await press(Clutter.KEY_Shift_L, Clutter.KEY_Return);
    check('side panel: Shift+Enter starts a new line and sends nothing',
        [view.entry.get_text(), panelRequests.filter(r => r.method === 'chat.submit').length],
        ['перший рядок\n', sent]);
    view.entry.set_text('');
    await sleep(300);
    check('side panel: empty, the field is one line again', view.fieldHeight, oneLine);
    await panelFiles(view, press, click);
    // A weather answer: the card under it, turned by its button.
    const week = [22, 23, 24, 25, 26, 27, 28].map(d => ({date: `2026-12-${d}`, code: 61, high: 14, low: 8, rain: 60}));
    view._onLine({event: 'weather_card', card: {place: 'Valencia', date: null, days: week,
        now: {temp: 16, code: 0, feels: 14, humidity: 68, wind: 18, gusts: 34, precip: 0, windDirection: 315, high: 18, low: 9}}});
    const inside = (a, name) => a.name === name ? a : a.get_children().map(c => inside(c, name)).find(Boolean) ?? null;
    const turnAt = () => inside(view.actor, 'vilnaGloxiWeatherTurn');
    check('side panel: the weather card is shown', await waitFor(() => turnAt()?.mapped, 3000), true);
    await sleep(500);
    const where = () => turnAt().get_transformed_position()[1];
    const before = where();
    if (GLib.getenv('VILNA_TEST_SHOTS'))
        await shot('gloxi-weather-front');
    turnAt().emit('clicked', 1);
    await sleep(600);
    check('side panel: the card turns, its button stays', [turnAt().label.startsWith('‹'), Math.abs(where() - before) < 2], [true, true]);
    if (GLib.getenv('VILNA_TEST_SHOTS'))
        await shot('gloxi-weather-back');
    view.chat.lines.pop();
    view._render();
    // The card as soon as the action is done, the answer once it is finished.
    check('side panel: a screen reader hears the card, then the whole answer once',
        heard.map(([w]) => w), ['Settings: dark theme · Done', 'Gloxi: Готово: темну тему ввімкнено.']);
    check('side panel: politely', heard.every(([, p]) => p === Atk.Live.POLITE), true);
    // Sandro's warning is under the card on screen, and in what is heard.
    view._onLine({event: 'action', card: {program: 'Files', operation: 'read', status: 'done', warnings: ['x']}});
    await sleep(300);
    check('side panel: a warned card is heard with the warning, at once', heard.at(-1),
        ['Files: read · Done. Suspicious content: see the Gloxi window', Atk.Live.ASSERTIVE]);
    view.chat.lines.pop();
    view._render();
    check('side panel: the owl is ready again, and says so', [view.chat.state, Boolean(view.actor.accessible_description)],
        ['idle', true]);
    check('side panel: the owl picture is there', view._owl.gicon?.get_file?.().query_exists(null) ?? false, true);

    const other = findWindow(OTHER);
    if (Meta.MaximizeFlags)
        other.maximize(Meta.MaximizeFlags.BOTH); // GNOME 46-48
    else
        other.maximize();
    await sleep(800);
    const rect = other.get_frame_rect();
    check('strip: maximised window stays left of it', [rect.x, rect.width], [0, 1600]);
    Main.notify('Vilna test', 'Banner');
    await sleep(800);
    check('strip: banners laid out left of it', Main.messageTray.width, 1600);
    await shot('gloxi-side-panel-light');
    const iface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    iface.set_string('color-scheme', 'prefer-dark');
    await shot('gloxi-side-panel-dark');
    iface.reset('color-scheme');

    // Gloxi's own notifications: in the panel while it is open, no banner.
    const gloxiSource = new MessageTray.Source({
        title: 'Gloxi', policy: new MessageTray.NotificationApplicationPolicy('io.github.stdenis1980.Gloxi'),
    });
    Main.messageTray.add(gloxiSource);
    const reminder = new MessageTray.Notification({source: gloxiSource, title: 'Нагадування', body: 'Зустріч о 15:00'});
    gloxiSource.addNotification(reminder);
    await sleep(300);
    check('side panel: a Gloxi notification shows in it', view.chat.lines.at(-1), {kind: 'notice', text: 'Нагадування: Зустріч о 15:00'});
    check('side panel: and gets no banner', [reminder.acknowledged, Main.messageTray._notification === reminder,
        Main.messageTray._notificationQueue?.includes(reminder) ?? false], [true, false, false]);
    check('side panel: it stays in the notification list', gloxiSource.notifications.includes(reminder), true);
    check('side panel: a screen reader hears it instead of the banner', heard.at(-1)?.[0], 'Нагадування: Зустріч о 15:00');
    // The same with the focus in a window, not in the panel (Build12.26:
    // nothing was read then, and the panel stopped reading gloxid).
    global.stage.set_key_focus(null);
    findWindow(OTHER).activate(global.get_current_time());
    await sleep(300);
    const away = new MessageTray.Notification({source: gloxiSource, title: 'Нагадування', body: 'Обід о 13:00'});
    gloxiSource.addNotification(away);
    await sleep(300);
    check('side panel: focus in a window, a Gloxi notification is still read, and no banner',
        [panelFocused(), heard.at(-1)?.[0], away.acknowledged], [false, 'Нагадування: Обід о 13:00', true]);
    listAccessible.disconnect(hearing);

    // The panel's button raises a Gloxi window that is already there, also a
    // minimised one with the keyboard in another window (#1160).
    const own = findWindow(GLOXI);
    own.minimize();
    findWindow(OTHER).activate(global.get_current_time());
    await sleep(500);
    view._openWindow();
    check('side panel: the button brings the Gloxi window forward',
        await waitFor(() => !own.minimized && global.display.focus_window === own, 3000), true);

    settings.set_string('gloxi-dock-size', 'one-third');
    await sleep(800);
    check('strip: one third', dockPanel(), [1280, top, 640, mh - top]);
    settings.set_string('gloxi-dock-size', 'one-sixth');
    await sleep(500);

    view.focus();
    await sleep(200);
    await press(Clutter.KEY_Escape);
    await sleep(500);
    check('side panel: Escape closes it and gives the space back',
        [settings.get_boolean('gloxi-panel-open'), workArea()[2]], [false, mw]);
    check('side panel: no focus left in it', panelFocused(), false);
    const later = new MessageTray.Notification({source: gloxiSource, title: 'Gloxi', body: 'Готово'});
    gloxiSource.addNotification(later);
    await sleep(300);
    check('side panel: closed, a Gloxi notification is a banner again', later.acknowledged, false);
    gloxiSource.destroy();
    check('side panel: the strip is gone after sliding out', await waitFor(() => dockPanel() === null, 2000), true);

    // A window that is not maximised: the strut alone leaves it under the
    // panel (Build12.29), so the panel moves it out and back.
    const loose = findWindow(OTHER);
    if (Meta.MaximizeFlags)
        loose.unmaximize(Meta.MaximizeFlags.BOTH);
    else
        loose.unmaximize();
    await sleep(500);
    loose.move_resize_frame(true, 1300, 200, 500, 400);
    const placed = await waitFor(() => loose.get_frame_rect().x === 1300, 2000);
    const rightOf = r => r.x + r.width;
    settings.set_boolean('gloxi-panel-open', true);
    await sleep(800);
    const stripX = dockPanel()?.[0] ?? 0;
    check('strip: a window under it moves left of it, same width',
        placed && await waitFor(() => rightOf(loose.get_frame_rect()) <= stripX, 2000) &&
            loose.get_frame_rect().width, 500);
    settings.set_boolean('gloxi-panel-open', false);
    check('strip: closed, the window goes back',
        await waitFor(() => loose.get_frame_rect().x === 1300, 2000), true);
    settings.set_boolean('gloxi-panel-open', true);
    await sleep(800);
    emitGrab('grab-op-begin', loose, Meta.GrabOp.MOVING);
    emitGrab('grab-op-end', loose, Meta.GrabOp.MOVING);
    const kept = loose.get_frame_rect().x;
    settings.set_boolean('gloxi-panel-open', false);
    await sleep(800);
    check('strip: a window the person moved meanwhile stays where they left it',
        [kept < 1300, loose.get_frame_rect().x], [true, kept]);
    await waitFor(() => dockPanel() === null, 2000);

    await setShellProperty('GloxiPanelOpen', new GLib.Variant('b', true));
    await sleep(800);
    check('side panel: Gloxi opens it over D-Bus', Boolean(dockPanel()), true);
    // Wait for the state, not a set time: on a busy CI runner the virtual
    // pointer's press can arrive after the pause, and the next click then
    // looked like it had done nothing.
    await click(button);
    check('side panel: the top-bar button closes it',
        await waitFor(() => !settings.get_boolean('gloxi-panel-open'), 3000), true);
    await click(button);
    check('side panel: and opens it',
        await waitFor(() => settings.get_boolean('gloxi-panel-open'), 3000), true);
    await sleep(300);
    check('side panel: a new panel says hello again', panelRequests.filter(r => r.method === 'hello').length >= 2, true);
    const reopened = dock.view;
    // A click on the message field, with the typing cursor in a window:
    // on the text itself, and on the field's padding beside it.
    for (const [where, actor, edge] of [['text', reopened.entry, false], ['padding', reopened._field, true]]) {
        reopened.entry.set_text('');
        global.stage.set_key_focus(null);
        findWindow(OTHER).activate(global.get_current_time());
        await sleep(400);
        const [fx, fy] = actor.get_transformed_position();
        const [fw, fh] = actor.get_transformed_size();
        const x = fx + (edge ? 3 : fw / 2), y = fy + fh / 2;
        pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
        await sleep(300);
        const chain = [];
        for (let a = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x, y); a; a = a.get_parent())
            chain.push(a.style_class || a.constructor?.name);
        lines.push(`NOTE field ${where}: under the pointer ${chain.join(' < ')}`);
        pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
        await sleep(100);
        pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
        await sleep(600);
        // A space: the same in every keyboard layout.
        await press(Clutter.KEY_space);
        const focus = global.stage.get_key_focus();
        lines.push(`NOTE field ${where}: key focus ${focus?.constructor?.name} ${focus?.style_class ?? ''}, is the text ${focus === reopened.entry.clutter_text}, focus window ${global.display.focus_window?.get_wm_class() ?? null}`);
        check(`side panel: a click on the field's ${where} takes the typing`,
            [panelFocused(), reopened.entry.get_text()], [true, ' ']);
    }
    // The control: the same key after the panel focused the field itself.
    reopened.entry.set_text('');
    global.stage.set_key_focus(null);
    findWindow(OTHER).activate(global.get_current_time());
    await sleep(400);
    reopened.focus();
    await sleep(200);
    await press(Clutter.KEY_space);
    check('side panel: focused by the panel, the field takes the typing', reopened.entry.get_text(), ' ');
    // Sandro's question appears while the person is typing there (#1095):
    // the field keeps the keyboard.
    const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.NONE});
    launcher.setenv('WAYLAND_DISPLAY', 'wayland-0', true);
    launcher.setenv('GDK_BACKEND', 'wayland', true);
    launcher.setenv('GSK_RENDERER', 'cairo', true);
    const asking = launcher.spawnv(['gjs', '-m', `${GLib.getenv('VILNA_TEST_HERE')}/window.js`, SANDRO, 'plain']);
    for (let n = 0; n < 40 && !findWindow(SANDRO); n++)
        await press(Clutter.KEY_space);
    const typed = reopened.entry.get_text().length;
    await press(Clutter.KEY_space);
    check('side panel: Sandro asks while typing, the field keeps the keyboard',
        [Boolean(findWindow(SANDRO)), panelFocused(), reopened.entry.get_text().length],
        [true, true, typed + 1]);
    findWindow(SANDRO)?.delete(global.get_current_time());
    asking.force_exit();
    await waitFor(() => !findWindow(SANDRO), 3000);
    reopened.entry.set_text('');

    // A second monitor: the panel opens where the focused window is, and
    // only that monitor gives up the strip, also on the edge between them.
    if (Main.layoutManager.monitors.length > 1) {
        settings.set_boolean('gloxi-panel-open', false);
        await sleep(800);
        const second = Main.layoutManager.monitors[1];
        const away = findWindow(OTHER);
        if (Meta.MaximizeFlags)
            away.unmaximize(Meta.MaximizeFlags.BOTH);
        else
            away.unmaximize();
        away.move_to_monitor(1);
        away.activate(global.get_current_time());
        await sleep(500);
        // What Super+G and the top-bar button call (both checked above). Not
        // the key itself: by now the layout is 'ua', which has no keysym g
        // for the virtual keyboard to send; a real keyboard sends the key.
        theDock().toggle();
        await sleep(800);
        const strip = dockPanel();
        const area = Main.layoutManager.getWorkAreaForMonitor(1);
        check('second monitor: the panel opens on the focused window\'s monitor',
            Boolean(strip) && [strip[0] > second.x, strip[0] + strip[2], strip[3]],
            [true, second.x + second.width, second.height]);
        check('second monitor: its work area stops at the strip, the primary keeps all of its width',
            [area.x + area.width, workArea()[2]], [strip?.[0], mw]);
        if (Meta.MaximizeFlags)
            away.maximize(Meta.MaximizeFlags.BOTH);
        else
            away.maximize();
        await sleep(800);
        const r = away.get_frame_rect();
        check('second monitor: a maximised window there stays left of the strip',
            [r.x >= second.x, r.x + r.width <= (strip?.[0] ?? 0)], [true, true]);
        check('second monitor: ready to type there too', panelFocused(), true);
        await press(Clutter.KEY_Escape);
        await sleep(600);
        check('second monitor: closed, the space comes back',
            [settings.get_boolean('gloxi-panel-open'), Main.layoutManager.getWorkAreaForMonitor(1).width],
            [false, second.width]);
        away.move_to_monitor(0);
        settings.set_boolean('gloxi-panel-open', true);
        await sleep(800);
    }

    settings.set_boolean('gloxi-dock', false);
    await sleep(800);
    check('side panel: off, no strip and no button',
        [dockPanel(), workArea()[2], Boolean(Main.panel.statusArea['vilna-gloxi-panel'])], [null, mw, false]);
    settings.reset('gloxi-panel-open');
}

const theWidgets = () => Main.extensionManager.lookup(UUID)?.stateObj?._privateParts
    ?.find(p => p.constructor.name === 'Widgets') ?? null;
const theSky = () => theWidgets()?.sky ?? null;

// The live sky moves only when it can be seen and animations are on.
// windows() leaves the other window maximised, over the widgets.
async function skyMotion() {
    const softwareOnly = !St.Settings.get().enable_animations;
    if (softwareOnly)
        St.Settings.get().uninhibit_animations();
    const sky = theSky();
    const other = findWindow(OTHER);
    check('sky: still under a window', await waitFor(() => sky?.moving === false, 2500), true);
    other.minimize();
    check('sky: moves once the window is gone', await waitFor(() => sky?.moving === true, 2500), true);
    check('sky: sized like the card', [sky._sky?.w, sky._sky?.h] , [Math.round(sky.actor.width), Math.round(sky.actor.height)]);
    check('sky: as wide as the column', sky._sky?.w, 340);
    Main.overview.show();
    check('sky: still in the overview', await waitFor(() => sky?.moving === false, 2500), true);
    Main.overview.hide();
    check('sky: moves after the overview', await waitFor(() => sky?.moving === true, 3000), true);
    St.Settings.get().inhibit_animations();
    check('sky: still with animations off', await waitFor(() => sky?.moving === false, 2500), true);
    if (!softwareOnly)
        St.Settings.get().uninhibit_animations();
    other.unminimize();
    check('sky: still under the window again', await waitFor(() => sky?.moving === false, 2500), true);
}

async function locked() {
    const entry = new St.PasswordEntry({width: 200});
    Main.layoutManager.addTopChrome(entry);
    await useLayout('ua');
    Main.sessionMode.pushMode('unlock-dialog');
    await sleep(800);
    check('lock: mode', Main.sessionMode.currentMode, 'unlock-dialog');
    check('lock: extension stays enabled', Main.extensionManager.lookup(UUID)?.state, ENABLED);
    check('lock: no Gloxi panel, owl button or widgets',
        [dockPanel(), Boolean(Main.panel.statusArea['vilna-gloxi-panel']), widgetsRoot()], [null, false, null]);
    await focus(entry);
    check('lock: password field Latin', current(), 'us');
    await focus(null);
    check('lock: layout given back', current(), 'ua');
    Main.sessionMode.popMode('unlock-dialog');
    await sleep(800);
    check('unlocked: extension enabled', Main.extensionManager.lookup(UUID)?.state, ENABLED);
    check('unlocked: widgets back', Boolean(widgetsRoot()), true);
    entry.destroy();
}

// The dock's Vilna colours (colorScheme.js, dockLook.js, lib/dock.js) and
// its springy icons (dockMotion.js). Dash to Dock is not installed here: a
// stand-in with its names and shape takes the styles and the motion.
function fakeDock(side) {
    const container = new St.Widget({name: 'dashtodockContainer', style_class: side, layout_manager: new Clutter.BinLayout()});
    const dash = new St.Widget({name: 'dash', layout_manager: new Clutter.BinLayout()});
    const background = new St.Widget({style_class: 'dash-background'});
    const dashContainer = new St.BoxLayout({name: 'dashtodockDashContainer'});
    const boxContainer = new St.BoxLayout({name: 'dashtodockBoxContainer'});
    const box = new St.BoxLayout();
    dash.add_child(background);
    dash.add_child(dashContainer);
    dashContainer.add_child(boxContainer);
    boxContainer.add_child(box);
    container.add_child(dash);
    const icons = [];
    for (let i = 0; i < 3; i++) {
        const button = new St.Button({track_hover: true, reactive: true});
        button.icon = new St.Widget({style_class: 'overview-icon', width: 48, height: 48});
        button.set_child(button.icon);
        const item = new St.Bin({child: button});
        box.add_child(item);
        icons.push(button);
    }
    Main.uiGroup.add_child(container);
    return {container, background, icons};
}

const dockParts = () => {
    const ext = Main.extensionManager.lookup(UUID)?.stateObj;
    return [...(ext?._userParts ?? []), ...(ext?._privateParts ?? [])];
};
const theDockMotion = () => dockParts().find(p => p.constructor.name === 'DockMotion') ?? null;

async function dockColours(settings) {
    const iface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    const classes = () => ['vilna-light', 'vilna-dark'].filter(c => Main.uiGroup.has_style_class_name(c));
    let {container, background} = fakeDock('bottom');
    const colour = () => background.get_theme_node().get_background_color();
    const rgb = () => [colour().red, colour().green, colour().blue];

    iface.set_string('color-scheme', 'default');
    await waitFor(() => classes().length === 1 && classes()[0] === 'vilna-light');
    check('dock: light style by default', classes(), ['vilna-light']);
    check('dock: cream glass in the light style', rgb(), [255, 252, 246]);
    const solid = colour().alpha;
    check('dock: the glass is nearly solid by default', solid > 200 && solid < 255, true);
    iface.set_string('color-scheme', 'prefer-dark');
    await waitFor(() => classes()[0] === 'vilna-dark');
    check('dock: dark style follows the setting', classes(), ['vilna-dark']);
    check('dock: night glass in the dark style', rgb(), [14, 26, 46]);

    // Transparency: more of it, less of the glass; 100 % leaves none.
    settings.set_int('dock-transparency', 50);
    check('dock: more transparent at 50 %', await waitFor(() => colour().alpha < solid && colour().alpha > 0), true);
    settings.set_int('dock-transparency', 100);
    check('dock: no glass at 100 %', await waitFor(() => colour().alpha === 0), true);
    settings.set_int('dock-transparency', 0);
    check('dock: solid at 0 %', await waitFor(() => colour().alpha === 255), true);
    settings.reset('dock-transparency');
    await waitFor(() => colour().alpha === solid);

    // Every side takes the glass, not only the bottom.
    container.destroy();
    const column = () => widgetsRoot()?.x ?? null;
    const alone = column();
    ({container, background} = fakeDock('left'));
    check('dock: night glass on the left too', rgb(), [14, 26, 46]);
    check('dock: widgets keep to the right of a dock on the left',
        await waitFor(() => column() !== null && column() >= alone + container.width), true);
    container.destroy();
    check('dock: widgets back at the edge without it', await waitFor(() => column() === alone), true);

    iface.set_string('color-scheme', 'default');
    await waitFor(() => classes()[0] === 'vilna-light');
    check('dock: back to light', classes(), ['vilna-light']);
}

// Icons that follow the light or dark style (iconTheme.js, lib/iconTheme.js).
// run.sh puts the Vilna icon themes in the throwaway home.
async function iconThemes(settings) {
    const iface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    const theme = () => iface.get_string('icon-theme');
    iface.set_string('color-scheme', 'default');
    iface.set_string('icon-theme', 'Vilna-Classic');
    await sleep(300);
    check('icons: classic in the light style', theme(), 'Vilna-Classic');
    iface.set_string('color-scheme', 'prefer-dark');
    check('icons: the dark set follows the dark style', await waitFor(() => theme() === 'Vilna-Classic-Dark'), true);
    settings.set_string('icon-style', 'contrast');
    check('icons: contrast style, white in the dark', await waitFor(() => theme() === 'Vilna-Contrast-Dark'), true);
    iface.set_string('color-scheme', 'default');
    check('icons: contrast style, black in the light', await waitFor(() => theme() === 'Vilna-Contrast'), true);
    settings.reset('icon-style');
    check('icons: back to classic', await waitFor(() => theme() === 'Vilna-Classic'), true);

    // Another theme is the person's choice: the style switch leaves it.
    iface.set_string('icon-theme', 'Adwaita');
    iface.set_string('color-scheme', 'prefer-dark');
    await sleep(500);
    check('icons: another theme stays', theme(), 'Adwaita');
    // Picking a Vilna style in the Vilna settings brings the Vilna icons back.
    settings.set_string('icon-style', 'flat');
    check('icons: a picked style replaces another theme', await waitFor(() => theme() === 'Vilna'), true);
    settings.set_string('icon-style', 'classic');
    check('icons: classic again, dark', await waitFor(() => theme() === 'Vilna-Classic-Dark'), true);

    const a11y = Gio.SettingsSchemaSource.get_default()?.lookup('org.gnome.desktop.a11y.interface', true);
    if (a11y?.has_key('high-contrast')) {
        const hc = new Gio.Settings({settings_schema: a11y});
        hc.set_boolean('high-contrast', true);
        check('icons: High Contrast asks for the contrast set', await waitFor(() => theme() === 'Vilna-Contrast-Dark'), true);
        settings.set_boolean('icons-follow-high-contrast', false);
        check('icons: unless the person turned that off', await waitFor(() => theme() === 'Vilna-Classic-Dark'), true);
        settings.reset('icons-follow-high-contrast');
        hc.reset('high-contrast');
        await sleep(300);
    }
    settings.reset('icon-style');
    iface.set_string('color-scheme', 'default');
    await waitFor(() => theme() === 'Vilna-Classic');
    iface.reset('icon-theme');
}

async function dockIcons(settings) {
    // GNOME Shell turns animations off when it draws in software.
    const softwareOnly = !St.Settings.get().enable_animations;
    if (softwareOnly)
        St.Settings.get().uninhibit_animations();
    const {container, icons} = fakeDock('bottom');
    const motion = theDockMotion();
    const [a, b] = icons;
    check('icons: the motion follows the stand-in', await waitFor(() => motion?.stateOf(a) === 'still'), true);

    a.hover = true;
    check('icons: an icon grows under the pointer', await waitFor(() => a.icon.scale_x > 1.05, 2000), true);
    check('icons: it grows from the dock edge, upwards', [a.icon.pivot_point.x, a.icon.pivot_point.y], [0.5, 1]);
    check('icons: the others stay as they are', b.icon.scale_x, 1);
    a.hover = false;
    check('icons: and settles when the pointer leaves', await waitFor(() => a.icon.scale_x === 1, 2000), true);

    Main.overview.emit('item-drag-begin', a);
    check('icons: the others sway while one is dragged',
        await waitFor(() => motion.stateOf(b) === 'jiggle' && b.icon.rotation_angle_z !== 0, 2000), true);
    check('icons: the dragged one does not', motion.stateOf(a) !== 'jiggle' && a.icon.rotation_angle_z === 0, true);
    Main.overview.emit('item-drag-end');
    check('icons: still after the drag', await waitFor(() => b.icon.rotation_angle_z === 0, 2000), true);

    settings.set_string('dock-icon-motion', 'off');
    a.hover = true;
    await sleep(400);
    check('icons: off by the setting', a.icon.scale_x, 1);
    a.hover = false;
    settings.reset('dock-icon-motion');

    St.Settings.get().inhibit_animations();
    a.hover = true;
    await sleep(400);
    check('icons: none with animations off', a.icon.scale_x, 1);
    a.hover = false;
    St.Settings.get().uninhibit_animations();
    if (softwareOnly)
        St.Settings.get().inhibit_animations();
    container.destroy();
}

// The login screen picks the person by itself (loginUser.js). The container
// has no GDM, so a stand-in login dialog: GNOME's own _showUserList runs on
// stubs, and the accounts are fakes with a name and a last login time.
function fakeLoginDialog(users, {disabled = false} = {}) {
    const items = new Map(users.map(([name]) => [name, {name}]));
    const accounts = users.map(([name, time]) => ({get_user_name: () => name, get_login_time: () => time}));
    const nothing = () => {};
    const dialog = Object.create(LoginDialog.LoginDialog.prototype);
    Object.assign(dialog, {
        activated: [],
        _userListLoaded: true,
        _disableUserList: disabled,
        _userSelectionBox: {visible: true},
        _userManager: {list_users: () => accounts},
        _userList: {
            containsUser: u => items.has(u.get_user_name()),
            getItemFromUserName: n => items.get(n) ?? null,
            grab_key_focus: nothing,
        },
        _authPrompt: {hide: nothing},
        _loginOptionsButton: {clearItems: nothing, updateSensitivity: nothing},
        _sessionMenuButton: {updateSensitivity: nothing},
        // GNOME 51 added a button for the authentication method.
        _authMenuButton: new Proxy({}, {get: () => nothing}),
        _notListedButton: {show: nothing},
        _ensureUserListLoaded: nothing,
        _hideBannerView: nothing,
        _setUserListExpanded: nothing,
    });
    dialog._onUserListActivated = item => dialog.activated.push(item.name);
    return dialog;
}

async function loginPick() {
    const two = [['anna', 1764600000], ['denys', 1764700000]];
    const dialog = fakeLoginDialog(two);
    dialog._showUserList();
    check('login screen: the person who logged in last is picked',
        await waitFor(() => dialog.activated.length > 0, 3000) ? dialog.activated : [], ['denys']);
    dialog._showUserList();
    await sleep(500);
    check('login screen: after Cancel the list stays', dialog.activated, ['denys']);
    const one = fakeLoginDialog([['denys', 0]]);
    one._showUserList();
    check('login screen: the only person is picked before a first login',
        await waitFor(() => one.activated.length > 0, 3000) ? one.activated : [], ['denys']);
    const hidden = fakeLoginDialog(two, {disabled: true});
    hidden._showUserList();
    await sleep(500);
    check('login screen: nothing picked without a list', hidden.activated, []);
    const settings = vilnaSettings();
    settings.set_boolean('login-pick-user', false);
    const off = fakeLoginDialog(two);
    off._showUserList();
    await sleep(500);
    check('login screen: nothing picked when turned off', off.activated, []);
    settings.reset('login-pick-user');
}

// The login screen draws its background on the actor named lockDialogGroup
// (screenShield.js). The container has no logind, so the Shell makes no
// screen shield here: style a stand-in with the same name.
// Every label text under an actor, in order.
function texts(actor) {
    const out = [];
    const walk = a => {
        if (a instanceof St.Label)
            out.push(a.text);
        for (const child of a.get_children())
            walk(child);
    };
    if (actor)
        walk(actor);
    return out;
}

// Under the windows (the wallpapers' group) or over them (the chrome).
const widgetsRoot = () => [Main.layoutManager._backgroundGroup, Main.layoutManager.uiGroup]
    .flatMap(group => group.get_children()).find(a => a.name === 'vilnaWidgets') ?? null;
const widget = name => {
    const find = a => a.name === name ? a : a.get_children().map(find).find(Boolean) ?? null;
    const root = widgetsRoot();
    return root ? find(root) : null;
};

async function widgets() {
    const settings = vilnaSettings();
    const root = widgetsRoot();
    check('widgets: shown by default', Boolean(root), true);
    if (!root)
        return;
    // The wallpapers are a group at the bottom of the window group.
    const backgrounds = Main.layoutManager._backgroundGroup;
    check('widgets: above the wallpaper, under the windows',
        [backgrounds.get_last_child() === root, global.window_group.get_first_child() === backgrounds], [true, true]);
    check('widgets: left, below the top bar', [root.x, root.y], [24, Main.panel.height + 24]);
    const [time] = texts(widget('vilnaClock'));
    check('widgets: the clock shows the time', /^\d{1,2}:\d{2}$/.test(time ?? ''), true);
    const weatherText = () => texts(widget('vilnaWeatherWidget'));
    // Nothing chosen: nothing is asked for, although the clock is in Madrid.
    check('widgets: no weather until a town is chosen',
        await waitFor(() => weatherText().includes('Choose a town'), 5000)
            && !weatherText().some(s => s.includes('Madrid')) || weatherText(), true);
    check('widgets: and no warnings', [theWidgets()?.weatherAlerts?.status, theWidgets()?.weatherAlerts?.alerts.length],
        ['off', 0]);
    const madrid = new GLib.Variant('(sdd)', ['Madrid', 40.42, -3.70]);
    settings.set_value('weather-location', madrid);
    check('widgets: the weather of the chosen town',
        await waitFor(() => weatherText().includes('Madrid · Clear · ↑21° ↓11°'), 5000) && weatherText().includes('18°') || weatherText(),
        true);
    // Small by default: no values, no forecast until «Expand».
    const expand = () => widget('vilnaWeatherExpand');
    check('widgets: the weather card starts small', await waitFor(() => expand()?.visible, 2000) &&
        [expand().label, widget('vilnaWeatherTurn').visible], ['Expand', false]);
    const height = () => widget('vilnaWeatherWidget').height;
    await sleep(300);
    const small = height();
    if (GLib.getenv('VILNA_TEST_SHOTS'))
        await shot('weather-card-small');
    check('widgets: «Expand» is at the bottom of the small card, clear of the sun',
        expand().get_transformed_position()[1] > widget('vilnaWeatherWidget').get_transformed_position()[1] + 80, true);
    const softwareOnly = !St.Settings.get().enable_animations;
    if (softwareOnly)
        St.Settings.get().uninhibit_animations();
    // Every height the card passes through, not one sample after a fixed
    // time: on a busy machine the sleep outlasted the animation (#1188). Ten
    // times slower, so that late frames still fall inside it.
    const slowDown = St.Settings.get().slow_down_factor;
    St.Settings.get().slow_down_factor = 10;
    const card = widget('vilnaWeatherWidget');
    const heights = [];
    const watch = card.connect('notify::height', () => heights.push(card.height));
    expand().emit('clicked', 1);
    await waitFor(() => !card.get_transition('height') && height() > small, 15000);
    card.disconnect(watch);
    St.Settings.get().slow_down_factor = slowDown;
    check('widgets: «Expand» grows the card, not in one step',
        heights.some(h => h > small && h < height()) || [small, heights, height()], true);
    if (softwareOnly)
        St.Settings.get().inhibit_animations();
    check('widgets: «Expand» shows the values and the button to the forecast',
        await waitFor(() => widget('vilnaWeatherTurn').visible && height() > small, 2000) &&
        [expand().label, settings.get_boolean('widgets-weather-expanded')], ['Collapse', true]);
    // The card turns to the week ahead and back.
    const turnCard = () => widget('vilnaWeatherTurn').emit('clicked', 1);
    const days = () => widget('vilnaWeatherForecast');
    check('widgets: humidity and wind on the front of the card',
        await waitFor(() => ['61%', '12 km/h'].every(v => weatherText().includes(v)), 2000) || weatherText(), true);
    const buttonAt = () => widget('vilnaWeatherTurn').get_transformed_position()[1];
    await sleep(300);
    const frontAt = buttonAt();
    turnCard();
    check('widgets: «Collapse» and «Forecast» are one height',
        Math.abs(expand().height - widget('vilnaWeatherTurn').height) < 1 || [expand().height, widget('vilnaWeatherTurn').height], true);
    check('widgets: the back shows seven days', await waitFor(() => days().visible, 3000)
        ? days().get_child().get_first_child().get_n_children() : weatherText(), 7);
    await sleep(400);
    check('widgets: the button stays where it was', Math.abs(buttonAt() - frontAt) < 2, true);
    if (GLib.getenv('VILNA_TEST_SHOTS'))
        await shot('weather-card-back');
    turnCard();
    check('widgets: and turns back', await waitFor(() => !days().visible, 3000), true);
    await sleep(400);
    check('widgets: and it is still there after turning back', Math.abs(buttonAt() - frontAt) < 2, true);
    if (GLib.getenv('VILNA_TEST_SHOTS'))
        await shot('weather-card-front');
    turnCard();
    await waitFor(() => days().visible, 3000);
    await sleep(400);
    expand().emit('clicked', 1);
    check('widgets: «Collapse» makes it small again, from the back too',
        await waitFor(() => !days().visible && !widget('vilnaWeatherTurn').visible && Math.abs(height() - small) < 2, 2000) ||
        [height(), small], true);
    const sky = theSky();
    check('sky: a clear day behind the weather, with dark text',
        [sky?.kind, sky?.actor.visible, widget('vilnaWeatherWidget')?.get_last_child().has_style_class_name('vilna-sky-ink-dark')],
        ['clear', true, true]);
    const alertTexts = () => texts(widget('vilnaWeatherAlerts'));
    check('warnings: the zone is found on this computer', await waitFor(() =>
        settings.get_value('alert-zones').deepUnpack()[2].join() === 'ES219', 15000)
        ? settings.get_value('alert-zones').deepUnpack()[2]
        : [settings.get_value('alert-zones').deepUnpack(), theWidgets()?.weatherAlerts?.status], ['ES219']);
    check('warnings: orange wind in the zone and yellow fog around it, the original words and the service',
        await waitFor(() => alertTexts().length === 6, 10000)
            ? alertTexts().map(s => s.replace(/(\b[A-Z][a-z]{2} )?\d{1,2}:\d{2}/g, 'T'))
            : alertTexts(),
        ['Orange warning: Wind · until T', 'Strong test gusts expected. Test zone', 'Test Service · issued T',
            'Yellow warning: Fog · until T', 'Yellow Fog Warning issued for Spain - Área de prueba',
            'EUMETNET – MeteoAlarm · issued T']);
    check('warnings: words already in the person\u2019s language, Gloxi not asked', gloxiRequests.length, 0);
    // The town was chosen just now, so the warning's notification has come.
    // Starting the widgets again takes it away; the warning is remembered,
    // so it does not come again.
    const stateFile = GLib.build_filenamev([GLib.get_user_state_dir(), 'vilna', 'alerts-notified.json']);
    const notified = () => {
        try {
            return new TextDecoder().decode(GLib.file_get_contents(stateFile)[1]);
        } catch {
            return '';
        }
    };
    const warningNotes = () => Main.messageTray.getSources().flatMap(s => s.notifications ?? [])
        .filter(n => /warning:/.test(n.title)).map(n => [n.title, n.urgency]);
    await waitFor(() => notified() && warningNotes().length === 1, 5000);
    settings.set_boolean('widgets', false);
    settings.set_boolean('widgets', true);
    await waitFor(() => alertTexts().length === 6, 10000);
    await sleep(500);
    check('warnings: remembered, so it comes once', [notified(), warningNotes()], ['["test.orange.wind"]', []]);
    // Forget it and start the widgets again: the orange one comes, the
    // yellow one does not.
    GLib.unlink(stateFile);
    settings.set_boolean('widgets', false);
    settings.set_boolean('widgets', true);
    check('warnings: one notification, for the orange one only',
        await waitFor(() => warningNotes().length > 0, 10000) ? warningNotes() : [warningNotes(), notified()],
        [['Orange warning: Wind', 2]]);
    // A person reading Ukrainian: the service gave no Ukrainian words, so
    // Gloxi translates them and the translation stands above the original.
    const alerts = theWidgets()?.weatherAlerts;
    alerts._languages = ['uk_UA.UTF-8', 'uk'];
    alerts._caps.clear();
    alerts.update();
    check('warnings: Gloxi\u2019s translation above the unchanged original',
        await waitFor(() => alertTexts().length === 8, 10000)
            ? alertTexts().map(s => s.replace(/(\b[A-Z][a-z]{2} )?\d{1,2}:\d{2}/g, 'T'))
            : [alertTexts(), alerts.status],
        ['Orange warning: Wind · until T', '[uk] Strong test gusts expected. Test zone', 'Strong test gusts expected. Test zone',
            'Test Service · issued T · translated by Gloxi',
            'Yellow warning: Fog · until T', '[uk] Yellow Fog Warning issued for Spain - Área de prueba',
            'Yellow Fog Warning issued for Spain - Área de prueba',
            'EUMETNET – MeteoAlarm · issued T · translated by Gloxi']);
    check('warnings: Gloxi was asked for Ukrainian, once per text',
        gloxiRequests.map(r => [r.method, r.params.language]), [['text.translate', 'uk'], ['text.translate', 'uk']]);
    alerts.update();
    await sleep(1000);
    check('warnings: a translation is kept, not asked for again', gloxiRequests.length, 2);
    settings.set_boolean('weather-alerts', false);
    check('warnings: off by the setting', await waitFor(() => !widget('vilnaWeatherAlerts')?.visible, 3000), true);
    settings.set_boolean('weather-alerts', true);
    check('sky: the icon gives way to the sky', widget('vilnaWeatherWidget')?.get_last_child()
        .get_children().flatMap(c => c.get_children?.() ?? []).some(c => c instanceof St.Icon && c.visible), false);
    settings.set_value('weather-location', new GLib.Variant('(sdd)', ['València', 39.47, -0.38]));
    check('widgets: a chosen place wins', await waitFor(() => weatherText()[2]?.startsWith('València · '), 5000), true);
    settings.set_value('weather-location', new GLib.Variant('(sdd)', ['', 0, 0]));
    check('widgets: a forgotten town takes its weather with it',
        await waitFor(() => weatherText().includes('Choose a town'), 5000), true);
    settings.set_value('weather-location', madrid);
    await waitFor(() => weatherText()[2]?.startsWith('Madrid · '), 5000);
    settings.set_boolean('weather', false);
    await sleep(200);
    check('widgets: weather can be hidden', widget('vilnaWeatherWidget')?.visible, false);
    settings.set_boolean('weather', true);

    // The clock card: GNOME Clocks' settings (its Flatpak keyfile) bring
    // the next alarm and the other time zones; Madrid is our own time.
    const clockTexts = () => texts(widget('vilnaClock'));
    check('clock: only time and date without Clocks', clockTexts().length, 2);
    const clocksFile = GLib.build_filenamev([GLib.get_home_dir(), '.var', 'app', 'org.gnome.clocks', 'config',
        'glib-2.0', 'settings', 'keyfile']);
    GLib.mkdir_with_parents(GLib.path_get_dirname(clocksFile), 0o700);
    const ring = GLib.DateTime.new_now_local().add_days(1);
    const ringAt = GLib.DateTime.new_local(ring.get_year(), ring.get_month(), ring.get_day_of_month(), 7, 0, 0);
    const place = (name, code, lat, lon) =>
        `{'location': <(uint32 2, <('${name}', '${code}', true, [(${lat}, ${lon})], @a(dd) [])>)>}`;
    GLib.file_set_contents(clocksFile, [
        '[org/gnome/clocks]',
        `alarms=[{'name': <'Work'>, 'id': <'a1'>, 'hour': <int32 7>, 'minute': <int32 0>, 'ring_time': <'${ringAt.format_iso8601()}'>, 'days': <@ai []>}, {'name': <'Off'>, 'hour': <int32 6>, 'minute': <int32 0>, 'days': <[1, 2]>}]`,
        `world-clocks=[${[place('Madrid', 'LEMD', 0.7051, -0.0644), place('Kyiv', 'UKKK', 0.8802, 0.5292),
            place('New York', 'KNYC', 0.7118, -1.2910), place('Tokyo', 'RJTT', 0.6227, 2.4405)].join(', ')}]`,
        '',
    ].join('\n'));
    // The alarm was set for the day after the day the test began; if the
    // clock passed midnight meanwhile, that day is already today.
    const ringWord = () => GLib.DateTime.new_now_local().get_day_of_month() === ringAt.get_day_of_month()
        ? 'today' : 'tomorrow';
    check('clock: the next alarm that is on, tomorrow', await waitFor(() => clockTexts()[3] === `${ringWord()} · Work`, 5000)
        ? clockTexts()[2] : clockTexts(), '07:00');
    check('clock: Clocks is closed, so the card warns', clockTexts()[4], 'Rings only while Clocks is open');
    check('clock: two other zones, without our own', clockTexts().slice(5).filter((_, i) => i % 2 === 1),
        ['Kyiv · +1 h', 'New York · −6 h']);
    settings.set_boolean('clock-alarm', false);
    check('clock: the alarm can be hidden', await waitFor(() => clockTexts()[2] !== '07:00', 2000), true);
    settings.set_boolean('clock-zones', false);
    check('clock: the zones can be hidden', await waitFor(() => clockTexts().length === 2, 2000), true);
    settings.set_boolean('clock-alarm', true);
    settings.set_boolean('clock-zones', true);

    // The layouts of the clock (lib/clockLayout.js).
    const hasDial = () => {
        const walk = a => a.get_style_class_name?.()?.includes('vilna-clock-dial') || a.get_children().some(walk);
        return !!walk(widget('vilnaClock'));
    };
    const layoutIs = async (name, ready) => {
        settings.set_string('clock-layout', name);
        return await waitFor(() => ready(clockTexts()), 3000);
    };
    const day = String(new Date().getDate());
    check('clock row: time, weekday and date, the alarm stays',
        await layoutIs('row', t => /^\d{1,2}:\d{2}$/.test(t[0]) && t.length > 3 && t.includes('07:00')), true);
    check('clock row: no dial', hasDial(), false);
    check('clock dial: a drawn dial with the time beside it',
        await layoutIs('dial', t => t.length > 3 && /^\d{1,2}:\d{2}$/.test(t[2]) && hasDial()), true);
    check('clock date: the day of the month first, the alarm stays',
        await layoutIs('date', t => t[0] === day && t.includes('07:00')), true);
    check('clock time: only the time, no alarm and no zones',
        await layoutIs('time', t => t.length === 1 && /^\d{1,2}:\d{2}$/.test(t[0])), true);
    settings.set_boolean('clock-seconds', true);
    check('clock seconds: HH:MM:SS', await waitFor(() => /^\d{1,2}:\d{2}:\d{2}$/.test(clockTexts()[0] ?? ''), 3000), true);
    settings.set_boolean('clock-seconds', false);
    check('clock seconds off: HH:MM', await waitFor(() => /^\d{1,2}:\d{2}$/.test(clockTexts()[0] ?? ''), 3000), true);
    check('clock big: back to the time, the date and the alarm',
        await layoutIs('big', t => /^\d{1,2}:\d{2}$/.test(t[0]) && t[2] === '07:00' && !hasDial()), true);

    check('widgets: Копії not set up yet', texts(widget('vilnaBackupWidget'))[0], 'Backups are not set up');
    const dir = GLib.build_filenamev([GLib.get_user_state_dir(), 'vilna-backup']);
    GLib.mkdir_with_parents(dir, 0o700);
    const now = Math.floor(Date.now() / 1000);
    GLib.file_set_contents(`${dir}/runs.jsonl`, `${JSON.stringify({time: now, kind: 'backup', ok: true})}\n`);
    check('widgets: Копії saved today', await waitFor(() => texts(widget('vilnaBackupWidget'))[0] === 'Backups: all saved', 5000)
        ? texts(widget('vilnaBackupWidget'))[1]?.startsWith('Last: today at ') : texts(widget('vilnaBackupWidget')), true);
    check('widgets: calendar card says nothing is planned', texts(widget('vilnaCalendarWidget')).slice(1), ['Nothing planned']);
    const gloxiTexts = () => texts(widget('vilnaGloxiWidget'));
    check('widgets: Gloxi card with a message, no ready-made questions',
        [gloxiTexts()[0], (gloxiTexts()[1] ?? '').length > 0, widget('vilnaGloxiWidget')?.get_children().some(c => c instanceof St.BoxLayout && c.style_class?.includes('chips'))],
        ['GLOXI', true, false]);
    const part = dockParts().find(p => p.gloxiCard);
    // Gloxi's own notification becomes the card's message.
    const noticeSource = new MessageTray.Source({
        title: 'Gloxi', policy: new MessageTray.NotificationApplicationPolicy('io.github.stdenis1980.Gloxi'),
    });
    Main.messageTray.add(noticeSource);
    noticeSource.addNotification(new MessageTray.Notification({source: noticeSource, title: 'Переклад', body: 'Попередження AEMET перекладено'}));
    check('widgets: Gloxi\'s notification on its card',
        await waitFor(() => part?.gloxiCard.message.includes('AEMET'), 3000) || part?.gloxiCard.message, true);
    noticeSource.destroy();
    // Enter in the card's field asks in the side panel.
    settings.set_boolean('gloxi-dock', true);
    const submits = () => panelRequests.filter(r => r.method === 'chat.submit');
    const before = submits().length;
    part?.gloxiCard.entry.set_text('Яка погода завтра?');
    part?.gloxiCard.entry.clutter_text.emit('activate');
    check('widgets: Enter in the Gloxi card asks in the side panel',
        await waitFor(() => submits().length > before, 3000) && [settings.get_boolean('gloxi-panel-open'), submits().at(-1).params.text],
        [true, 'Яка погода завтра?']);
    check('widgets: the card\'s field is empty again', part?.gloxiCard.entry.get_text(), '');
    settings.set_boolean('gloxi-panel-open', false);
    settings.reset('gloxi-dock');

    // Cards: the order and each card on or off.
    const names = () => (widgetsRoot()?.get_children() ?? []).filter(c => c.visible).map(c => c.name);
    check('widgets: cards in the default order', names(),
        ['vilnaClock', 'vilnaGloxiWidget', 'vilnaCalendarWidget', 'vilnaWeatherWidget', 'vilnaBackupWidget']);
    settings.set_strv('widgets-order', ['backup', 'weather', 'nonsense']);
    check('widgets: the order follows the setting', names(),
        ['vilnaBackupWidget', 'vilnaWeatherWidget', 'vilnaClock', 'vilnaGloxiWidget', 'vilnaCalendarWidget']);
    settings.set_boolean('widget-gloxi', false);
    settings.set_boolean('widget-calendar', false);
    check('widgets: a card can be turned off', names(), ['vilnaBackupWidget', 'vilnaWeatherWidget', 'vilnaClock']);
    await shot('widgets-reordered');
    settings.reset('widget-gloxi');
    settings.reset('widget-calendar');
    settings.reset('widgets-order');
    check('widgets: back to the default', names().length, 5);
    await shot('widgets-gloxi-card');

    // A right click on the column offers the preferences.
    const [rx, ry] = widgetsRoot().get_transformed_position();
    part?._openMenu(rx + 10, ry + 10);
    check('widgets: the menu offers «Set up the widgets…»',
        await waitFor(() => part?._menu?.isOpen, 2000) && texts(part._menu.actor).includes('Set up the widgets…'), true);
    await shot('widgets-menu');
    part?._menu?.close();

    // The look (widgetLook.js): the cards' glass, the panel, the width.
    const glass = name => widget(name)?.get_theme_node().get_background_color().alpha ?? -1;
    const solidGlass = glass('vilnaGloxiWidget');
    settings.set_int('widgets-card-transparency', 90);
    check('look: more transparency, less glass on the cards',
        await waitFor(() => glass('vilnaGloxiWidget') < solidGlass / 2, 3000) || [solidGlass, glass('vilnaGloxiWidget')], true);
    check('look: the panel has no glass by default', widgetsRoot()?.get_theme_node().get_background_color().alpha, 0);
    settings.set_int('widgets-panel-transparency', 40);
    check('look: the panel gets glass', await waitFor(() => widgetsRoot()?.get_theme_node().get_background_color().alpha > 100, 3000), true);
    const normalWidth = widgetsRoot().width;
    settings.set_string('widgets-width', 'wide');
    check('look: a wider column', await waitFor(() => widgetsRoot().width > normalWidth, 2000), true);
    const findTime = a => a instanceof St.Label && a.has_style_class_name('vilna-widget-time') ? a
        : a.get_children().map(findTime).find(Boolean) ?? null;
    const timeSize = () => findTime(widgetsRoot())?.get_theme_node().get_font().get_size() ?? 0;
    const smallTime = timeSize();
    settings.set_int('widgets-text-scale', 140);
    check('look: bigger text', await waitFor(() => timeSize() > smallTime, 3000) || [smallTime, timeSize()], true);
    for (const key of ['widgets-card-transparency', 'widgets-panel-transparency', 'widgets-width', 'widgets-text-scale'])
        settings.reset(key);

    // Panel modes (stage 3, lib/widgetPanel.js).
    {
        const seat = defaultSeat();
        const keyboard = seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
        const pointer = seat.create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        const moveTo = async (x, y) => {
            pointer.notify_absolute_motion(GLib.get_monotonic_time(), x, y);
            await sleep(200);
        };
        const centre = actor => {
            const [x, y] = actor.get_transformed_position();
            const [w, h] = actor.get_transformed_size();
            return [x + w / 2, y + h / 2];
        };
        const clickAt = async (x, y, actor = null) => {
            await moveTo(x, y);
            // Wait until the Shell has laid the actor out under the pointer.
            if (actor)
                await waitFor(() => actor.contains(global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x, y)), 2000);
            pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
            await sleep(80);
            pointer.notify_button(GLib.get_monotonic_time(), Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
            await sleep(300);
        };
        const escape = async () => {
            keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Escape, Clutter.KeyState.PRESSED);
            keyboard.notify_keyval(GLib.get_monotonic_time(), Clutter.KEY_Escape, Clutter.KeyState.RELEASED);
            await sleep(300);
        };
        // Stay on the primary monitor: the pointer picks the monitor of
        // the Gloxi panel checked later.
        const primary = Main.layoutManager.primaryMonitor;
        const away = () => moveTo(primary.x + primary.width - 60, primary.y + primary.height / 2);
        // The pointer goes back where it was: the rubber window later bends
        // away from where the pointer holds it.
        const [startX, startY] = global.get_pointer();
        const panel = () => part.panel;
        await away();
        check('panel: always visible, under the windows, no tab or strip',
            [widgetsRoot().get_parent() === Main.layoutManager._backgroundGroup, widgetsRoot().visible,
                panel().tab.visible, panel().strip.visible], [true, true, false, false]);
        // Any change of fullscreen used to show the tab and the strip again
        // (the layout manager's trackFullscreen), next to the whole panel.
        global.display.emit('in-fullscreen-changed');
        await sleep(100);
        check('panel: a change of fullscreen does not bring back the tab and the strip',
            [panel().tab.visible, panel().strip.visible, widgetsRoot().visible], [false, false, true]);
        // The windows step aside for the cards and come back (never cards
        // over windows, Denys 23.12.2026).
        const shown = () => global.get_window_actors().map(a => a.meta_window)
            .filter(w => !w.skip_taskbar && !w.minimized);
        const before = shown().length;
        part.toggle();
        check('panel: the key shows the desktop',
            await waitFor(() => shown().length === 0, 3000) || shown().map(w => w.title), true);
        check('panel: and gives it the keyboard', [panel().grab, Boolean(global.stage.key_focus && widgetsRoot().contains(global.stage.key_focus))], [true, true]);
        const named = a => a.name === 'vilnaWeatherExpand' ? a : a.get_children().map(named).find(Boolean) ?? null;
        const turnButton = named(widgetsRoot());
        check('panel: the weather card has its button', Boolean(turnButton?.visible), true);
        if (turnButton?.visible) {
            await sleep(400);
            await clickAt(...centre(turnButton), turnButton);
            check('panel: a button on a card takes a click',
                await waitFor(() => settings.get_boolean('widgets-weather-expanded'), 3000), true);
            settings.reset('widgets-weather-expanded');
            await sleep(400);
        }
        await escape();
        check('panel: Escape brings the windows back',
            await waitFor(() => !panel().open && shown().length === before, 3000) || [shown().length, before], true);

        settings.set_string('widgets-mode', 'hidden');
        check('panel: hidden shows only the tab',
            await waitFor(() => panel().tab.visible && !widgetsRoot().visible, 2000) || [panel().tab.visible, widgetsRoot().visible], true);
        check('panel: the tab has a name for screen readers', panel().tab.accessible_name.length > 0, true);
        await shot('widgets-panel-hidden');
        await waitFor(() => panel().tab.get_transformed_size()[1] > 0, 2000);
        await sleep(300);
        await clickAt(...centre(panel().tab), panel().tab);
        check('panel: a click on the tab slides it out',
            await waitFor(() => panel().open && widgetsRoot().visible, 2000) || panel().open, true);
        check('panel: the tab moves to the panel\'s edge', panel().tab.x >= widgetsRoot().x + widgetsRoot().width - 1, true);
        await shot('widgets-panel-hidden-open');
        await clickAt(primary.x + primary.width - 60, primary.y + primary.height / 2);
        check('panel: a click outside hides it', await waitFor(() => !panel().open && !widgetsRoot().visible, 2000), true);

        settings.set_boolean('widgets-reveal-on-hover', true);
        await moveTo(...centre(panel().tab));
        check('panel: with the box ticked, the pointer on the tab opens it',
            await waitFor(() => panel().open && panel().byHover, 2000) || [panel().open, panel().byHover], true);
        await away();
        check('panel: leaving closes what the hover opened', await waitFor(() => !panel().open, 2000), true);
        settings.reset('widgets-reveal-on-hover');

        settings.set_string('widgets-mode', 'compact');
        check('panel: compact shows the strip with the time',
            await waitFor(() => panel().strip.visible && !widgetsRoot().visible, 2000)
                ? /\d:\d\d/.test(texts(panel().strip)[0] ?? '') : [panel().strip.visible, texts(panel().strip)], true);
        await shot('widgets-panel-compact');
        await waitFor(() => panel().strip.get_transformed_size()[1] > 0, 2000);
        await sleep(300);
        await clickAt(...centre(panel().strip), panel().strip);
        check('panel: a click on the strip opens the panel', await waitFor(() => panel().open && widgetsRoot().visible, 2000), true);
        await shot('widgets-panel-compact-open');
        await escape();
        check('panel: Escape closes it', await waitFor(() => !panel().open, 2000), true);

        settings.set_string('widgets-mode', 'always');
        // The old «over the windows» setting changes nothing now.
        settings.set_boolean('widgets-above-windows', true);
        check('panel: the old over-windows setting keeps it on the desktop',
            await waitFor(() => widgetsRoot().visible && widgetsRoot().get_parent() === Main.layoutManager._backgroundGroup, 2000), true);
        settings.set_int('widgets-text-scale', 130);
        settings.set_string('widgets-mode', 'hidden');
        await waitFor(() => panel().tab.visible, 2000);
        await shot('widgets-panel-tab-24');
        for (const key of ['widgets-mode', 'widgets-above-windows', 'widgets-text-scale'])
            settings.reset(key);
        check('panel: back to the always visible panel', await waitFor(() => widgetsRoot().visible, 2000), true);
        await moveTo(startX, startY);
    }

    // Pictures for the design review: 0, 50 and 90 % on «Сонце» and
    // «Blavet», light and dark.
    if (GLib.getenv('VILNA_TEST_SHOTS')) {
        const background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
        const iface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        const wallpapers = `${GLib.getenv('VILNA_TEST_HERE')}/../../../docs/design/wallpapers/svg`;
        for (const paper of ['sonce', 'blavet']) {
            for (const style of ['light', 'dark']) {
                background.set_string('picture-uri', `file://${wallpapers}/vilna-${paper}-${style}.svg`);
                background.set_string('picture-uri-dark', `file://${wallpapers}/vilna-${paper}-${style}.svg`);
                iface.set_string('color-scheme', style === 'dark' ? 'prefer-dark' : 'default');
                // The wallpaper loads in the background.
                await sleep(2500);
                // The cards over no panel, then the panel under the
                // default cards.
                for (const [part, key] of [['cards', 'widgets-card-transparency'], ['panel', 'widgets-panel-transparency']]) {
                    for (const t of [0, 50, 90]) {
                        settings.set_int(key, t);
                        await sleep(400);
                        await shot(`widgets-look-${paper}-${style}-${part}-${t}`);
                    }
                    settings.reset(key);
                }
            }
        }
        background.reset('picture-uri');
        background.reset('picture-uri-dark');
        iface.reset('color-scheme');
    }

    Main.overview.show();
    await waitFor(() => Main.overview.visible && !Main.overview.animationInProgress);
    check('widgets: hidden in the overview', widgetsRoot()?.visible, false);
    Main.overview.hide();
    await waitFor(() => !Main.overview.visible && !Main.overview.animationInProgress);
    check('widgets: back after the overview', widgetsRoot()?.visible, true);

    // The wallpaper styles: text on the wallpaper in place of the cards.
    const faceActor = () => Main.layoutManager._backgroundGroup.get_children().find(a => a.name === 'vilnaFace');
    const faceTexts = () => {
        const labels = theWidgets()?._face?.labels ?? {};
        return Object.fromEntries(Object.entries(labels).filter(([, a]) => a.text !== undefined).map(([k, a]) => [k, a.text]));
    };
    // A player on the session bus, for the player line.
    const playerXml = `<node><interface name="org.mpris.MediaPlayer2.Player">
        <property name="PlaybackStatus" type="s" access="read"/><property name="Metadata" type="a{sv}" access="read"/>
        <method name="PlayPause"/></interface></node>`;
    let played = 0;
    const playerReg = Gio.DBus.session.register_object('/org/mpris/MediaPlayer2',
        Gio.DBusNodeInfo.new_for_xml(playerXml).interfaces[0], (_c, _s, _p, _i, method, _a, inv) => {
            if (method === 'PlayPause')
                played++;
            inv.return_value(null);
        }, (_c, _s, _p, _i, prop) => {
            if (prop === 'PlaybackStatus')
                return new GLib.Variant('s', 'Playing');
            return new GLib.Variant('a{sv}', {
                'xesam:title': new GLib.Variant('s', 'Vital Signs'), 'xesam:artist': new GLib.Variant('as', ['Azxal']),
            });
        }, null);
    const playerName = Gio.bus_own_name(Gio.BusType.SESSION, 'org.mpris.MediaPlayer2.vilnatest', Gio.BusNameOwnerFlags.NONE, null, null, null);
    for (const style of ['date', 'time', 'sentence']) {
        settings.set_string('desktop-face', style);
        check(`face ${style}: drawn on the wallpaper`, await waitFor(() => Boolean(faceActor()), 3000), true);
        check(`face ${style}: the cards are away`, widgetsRoot()?.visible, false);
        const texts = faceTexts();
        check(`face ${style}: the time`, /^\d{1,2}:\d{2}$/.test(texts.time ?? ''), true);
        // «Big date» draws the weather as a block: the temperature and the
        // words apart; the other two write one line.
        check(`face ${style}: the weather`, await waitFor(() => {
            const {temp, kind} = theWidgets()._face.labels;
            if (style === 'date')
                return /^-?\d+°$/.test(temp?.text ?? '') && Boolean(kind?.text);
            return /^\d+° · /.test(faceTexts().weather ?? '');
        }, 5000), true);
        check(`face ${style}: the player`, await waitFor(() => faceTexts().track === 'Vital Signs · Azxal', 8000), true);
        check(`face ${style}: the player is shown`, theWidgets()._face._playerBox.visible, true);
        await shot(`face-${style}-light`);
    }
    // The player's button reaches the player.
    theWidgets()._face.labels.toggle.emit('clicked', 1);
    check('face: the button asks the player', await waitFor(() => played === 1, 3000), true);
    settings.set_boolean('desktop-face-player', false);
    check('face: the player can be hidden', await waitFor(() => theWidgets()._face._playerBox.visible === false, 2000), true);
    settings.set_boolean('desktop-face-weather', false);
    check('face: the weather can be hidden', theWidgets()._face.labels.weather.visible, false);
    settings.set_boolean('desktop-face-player', true);
    settings.set_boolean('desktop-face-weather', true);
    Main.overview.show();
    await waitFor(() => Main.overview.visible && !Main.overview.animationInProgress);
    check('face: hidden in the overview', faceActor()?.visible, false);
    Main.overview.hide();
    await waitFor(() => !Main.overview.visible && !Main.overview.animationInProgress);
    check('face: back after the overview', faceActor()?.visible, true);
    settings.set_string('desktop-face', 'date');
    settings.set_string('desktop-face', 'off');
    check('face: off removes it', await waitFor(() => !faceActor(), 2000), true);
    check('face: off brings the cards back', widgetsRoot()?.visible, true);
    Gio.bus_unown_name(playerName);
    Gio.DBus.session.unregister_object(playerReg);

    // The clock card and its menu, on the desktop.
    for (const l of ['row', 'dial', 'time', 'date']) {
        settings.set_string('clock-layout', l);
        await sleep(400);
        await shot(`clock-${l}-light`);
    }
    settings.set_string('clock-layout', 'big');
    await sleep(300);
    await shot('clock-card-light');
    const clockInterface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
    clockInterface.set_string('color-scheme', 'prefer-dark');
    await shot('clock-card-dark');
    for (const l of ['row', 'dial', 'time', 'date']) {
        settings.set_string('clock-layout', l);
        await sleep(400);
        await shot(`clock-${l}-dark`);
    }
    settings.set_string('clock-layout', 'big');
    await sleep(300);
    const clockMenu = theWidgets()?.clock?.menu;
    widget('vilnaClock')?.emit('clicked', 1);
    check('clock: a press opens the menu', await waitFor(() => clockMenu?.isOpen, 2000), true);
    check('clock: menu items', clockMenu?._getMenuItems().map(i => i.label?.text).filter(Boolean),
        ['Alarms', 'World clocks', 'Stopwatch', 'Timer', 'Date & time']);
    check('clock: the first item has the focus', clockMenu?._getMenuItems()[0]?.has_key_focus(), true);
    // Read both places inside the wait: right after the overview the card
    // may not be laid out yet, and its place is then NaN.
    const menuPlace = () => {
        const card = widget('vilnaClock');
        const [cardX, cardY] = card?.get_transformed_position() ?? [NaN, NaN];
        const [x, y] = clockMenu?.actor.get_transformed_position() ?? [NaN, NaN];
        return {ok: y + 20 >= cardY + (card?.height ?? 0) && x < cardX + (card?.width ?? 0) / 2,
            got: [x, y, cardX, cardY, card?.width, card?.height]};
    };
    check('clock: the menu opens below the card, in the column',
        await waitFor(() => menuPlace().ok, 3000) || menuPlace().got, true);
    await shot('clock-menu-dark');
    clockMenu?.close();
    clockInterface.reset('color-scheme');

    settings.set_boolean('widgets', false);
    await sleep(200);
    check('widgets: off by the setting', widgetsRoot(), null);
    settings.set_boolean('widgets', true);
    await sleep(200);
    check('widgets: on again', Boolean(widgetsRoot()), true);
}

async function loginBackground() {
    const group = new St.Widget({name: 'lockDialogGroup'});
    Main.layoutManager.uiGroup.add_child(group);
    await sleep(100);
    const node = group.get_theme_node();
    check('login screen: Vilna background',
        node.get_background_image()?.get_path() ?? null,
        '/usr/share/backgrounds/vilna/vilna-login.jpg');
    check('login screen: night colour beneath it', node.get_background_color().to_string(), '#0e1a2eff');
    group.destroy();
}

async function run() {
    spyEases();
    const ok = await waitFor(() => Main.extensionManager.lookup(UUID)?.state === ENABLED, 10000);
    check('extension enabled', ok, true);
    check('no extension error', Main.extensionManager.lookup(UUID)?.error ?? '', '');
    if (!ok)
        return;
    const mode = Main.sessionMode.currentMode;
    // Until the startup animation ends, the Shell keeps an invisible pane
    // over the whole stage that takes every click (a busy CI runner saw it
    // under the top-bar button). Let the animation end on its own
    // before closing the overview, so the test never cuts it short.
    check('shell: the startup animation ends', await waitFor(() => !Main.layoutManager._startingUp, 20000), true);
    // A session starts in the overview with its search entry focused; when
    // the overview closes, focus goes back to the stage. Let that settle
    // first, or it takes focus from the first test field.
    if (Main.overview.visible)
        Main.overview.hide();
    await waitFor(() => !Main.overview.visible && !Main.overview.animationInProgress);
    await sleep(500);
    // The virtual pointer starts in the top-left corner, which is the hot
    // corner: on GNOME 51 it opens the overview, where the widget panel is
    // hidden by design, and the tests that move the pointer then act on the
    // overview. Hot corners are off for the whole run (this session's own
    // settings, not the person's).
    new Gio.Settings({schema_id: 'org.gnome.desktop.interface'}).set_boolean('enable-hot-corners', false);
    if (mode !== 'gdm') {
        const inputSources = new Gio.Settings({schema_id: 'org.gnome.desktop.input-sources'});
        inputSources.set_value('sources', new GLib.Variant('a(ss)', [['xkb', 'ua'], ['xkb', 'us'], ['xkb', 'pl']]));
    }
    // On the login screen the layouts come from localed (run.sh fakes it).
    check('three layouts', await waitFor(() => ['ua', 'us', 'pl'].every(source)), true);

    await passwordFields();
    if (mode === 'gdm') {
        check('login screen: no D-Bus service', await nameOwned('io.github.stdenis1980.VilnaShell'), false);
        check('login screen: no dock style class',
            ['vilna-light', 'vilna-dark'].some(c => Main.uiGroup.has_style_class_name(c)), false);
        check('login screen: no widgets', widgetsRoot(), null);
        await loginBackground();
        await loginPick();
        return;
    }
    await dockColours(vilnaSettings());
    await dockIcons(vilnaSettings());
    await iconThemes(vilnaSettings());
    await widgets();
    await locked();
    await windows();
    await skyMotion();
}

// A stand-in for gloxid (gloxi/docs/service-protocol.md) on
// GLOXI_SERVICE_SOCKET. text.translate answers "[uk] " + the text and keeps
// the requests, so the checks see what the weather card asked. The side
// panel's hello gets a short history, and chat.submit an answer streamed
// as events, as gloxid sends them.
const gloxiRequests = [];
const panelRequests = [];
const PANEL_HISTORY = [{role: 'user', text: 'Що сьогодні?'}, {role: 'tool', text: 'never shown'},
    {role: 'assistant', text: 'О 15:00 зустріч з Дмитром.'}];
function fakeAnswer(request) {
    if (request.method === 'text.translate') {
        gloxiRequests.push(request);
        // An event first, as a busy gloxid may send: it is not the answer.
        return [{event: 'busy', busy: false},
            {id: request.id, result: {text: `[${request.params.language}] ${request.params.text}`}}];
    }
    panelRequests.push(request);
    if (request.method === 'hello')
        return [{id: request.id, result: {protocol: 2, version: 'test', state: {busy: false}, history: PANEL_HISTORY}}];
    if (request.method === 'chat.submit') {
        return [{id: request.id, result: {accepted: true}}, {event: 'busy', busy: true},
            {event: 'user_message', text: request.params.text}, {event: 'start_answer', label: 'On this computer'},
            {event: 'append_answer', piece: 'Готово: '}, {event: 'append_answer', piece: 'темну тему ввімкнено.'},
            {event: 'action', card: {status: 'done', program: 'Settings', operation: 'dark theme'}},
            {event: 'finish_answer'}, {event: 'busy', busy: false}];
    }
    return [{id: request.id, error: {code: 'unknown_method', message: request.method}}];
}

function fakeGloxid() {
    const path = GLib.getenv('GLOXI_SERVICE_SOCKET');
    if (!path)
        return;
    const service = new Gio.SocketService();
    service.add_address(Gio.UnixSocketAddress.new(path), Gio.SocketType.STREAM, Gio.SocketProtocol.DEFAULT, null);
    service.connect('incoming', (_s, conn) => {
        const input = new Gio.DataInputStream({base_stream: conn.get_input_stream()});
        const next = () => input.read_line_async(GLib.PRIORITY_DEFAULT, null, (_i, result) => {
            try {
                const [line] = input.read_line_finish_utf8(result);
                if (line === null)
                    return;
                const lines = fakeAnswer(JSON.parse(line));
                conn.get_output_stream().write_all(new TextEncoder().encode(
                    lines.map(l => `${JSON.stringify(l)}\n`).join('')), null);
                next();
            } catch (e) {
                console.warn(`vilna fake gloxid: ${e.message}`);
            }
        });
        next();
        return true;
    });
    service.start();
    globalThis.__vilnaFakeGloxid = service;
}

export default class VilnaTest extends Extension {
    enable() {
        // Enabled again whenever the Vilna extension is; run only once.
        if (globalThis.__vilnaTestRan)
            return;
        globalThis.__vilnaTestRan = true;
        fakeGloxid();
        run().catch(e => check('no exception', `${e}\n${e.stack}`, null)).finally(flush);
    }

    disable() {
    }
}
