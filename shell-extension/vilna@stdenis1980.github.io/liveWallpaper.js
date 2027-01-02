// SPDX-License-Identifier: GPL-3.0-or-later
//
// (н) Live wallpapers, off until the person chooses one. The Shell cannot
// draw WebGL, so a small program (vilna-live-wallpaper) draws the picture in
// a window; the window is made invisible and a clone of it is shown among the
// wallpapers, above the static one and under the desktop widgets. The picture
// stands still on battery, under a fullscreen window, on the lock screen and
// with animations off. lib/liveWallpaper.js has the rules.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {mayRestart, monitorIndex, motionLine, sceneName} from './lib/liveWallpaper.js';
import {reducedMotion} from './reducedMotion.js';

const PROGRAM = '/usr/bin/vilna-live-wallpaper';

export class LiveWallpaper {
    constructor(settings) {
        this._settings = settings;
        this._client = null;
        this._process = null;
        this._clones = new Map();
        this._signals = [];
        this._ends = [];
        this._focusId = 0;
    }

    enable() {
        const connect = (object, signal, handler) => this._signals.push([object, object.connect(signal, handler)]);
        connect(this._settings, 'changed::live-wallpaper', () => {
            this._ends = [];
            this._restart();
        });
        connect(Main.layoutManager, 'monitors-changed', () => this._restart());
        connect(global.display, 'in-fullscreen-changed', () => this._send());
        connect(global.window_manager, 'map', (_wm, actor) => this._adopt(actor));
        connect(global.display, 'notify::focus-window', () => this._keepFocusAway());
        connect(Main.sessionMode, 'updated', () => this._send());
        connect(St.Settings.get(), 'notify::enable-animations', () => this._send());
        if (St.ReducedMotion !== undefined)
            connect(St.Settings.get(), 'notify::reduced-motion', () => this._send());
        this._power = null;
        this._cancellable = new Gio.Cancellable();
        Gio.DBusProxy.new_for_bus(Gio.BusType.SYSTEM, Gio.DBusProxyFlags.NONE, null,
            'org.freedesktop.UPower', '/org/freedesktop/UPower', 'org.freedesktop.UPower',
            this._cancellable, (_source, result) => {
                try {
                    this._power = Gio.DBusProxy.new_for_bus_finish(result);
                } catch (error) {
                    if (!error.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        console.warn(`Vilna: no UPower for the live wallpaper: ${error.message}`);
                    return;
                }
                connect(this._power, 'g-properties-changed', () => this._send());
                this._send();
            });
        this._restart();
    }

    disable() {
        this._cancellable.cancel();
        if (this._focusId)
            GLib.source_remove(this._focusId);
        this._focusId = 0;
        for (const [object, id] of this._signals)
            object.disconnect(id);
        this._signals = [];
        this._stop();
        this._power = null;
    }

    _scene() {
        return sceneName(this._settings.get_string('live-wallpaper'));
    }

    _restart() {
        this._stop();
        const scene = this._scene();
        const program = GLib.getenv('VILNA_LIVE_WALLPAPER') ?? PROGRAM;
        const monitors = Main.layoutManager.monitors;
        if (scene === 'off' || !monitors.length || !GLib.file_test(program, GLib.FileTest.IS_EXECUTABLE))
            return;
        const argv = [program, scene, ...monitors.map(m => `${m.width}x${m.height}`)];
        const launcher = new Gio.SubprocessLauncher({flags: Gio.SubprocessFlags.STDIN_PIPE});
        try {
            // GNOME 49 and newer start the process at once; older ones in two steps.
            if (Meta.WaylandClient.new_subprocess) {
                this._client = Meta.WaylandClient.new_subprocess(global.context, launcher, argv);
                this._process = this._client.get_subprocess();
            } else {
                this._client = Meta.WaylandClient.new(global.context, launcher);
                this._process = this._client.spawnv(global.display, argv);
            }
        } catch (error) {
            console.warn(`Vilna: the live wallpaper did not start: ${error.message}`);
            this._client = null;
            return;
        }
        const process = this._process;
        process.wait_async(null, (_process, result) => {
            process.wait_finish(result);
            if (process !== this._process)
                return;
            this._stop();
            const now = Date.now();
            this._ends.push(now);
            if (mayRestart(this._ends, now))
                this._restart();
            else
                console.warn('Vilna: the live wallpaper keeps ending; the static one stays');
        });
        this._send();
    }

    _stop() {
        for (const {clone, actor, ids} of this._clones.values()) {
            ids.forEach(id => actor.disconnect(id));
            clone.destroy();
        }
        this._clones.clear();
        const process = this._process;
        this._process = null;
        this._client = null;
        process?.force_exit();
    }

    // A window of the renderer: off the window list, invisible, its clone
    // among the wallpapers.
    _adopt(actor) {
        const window = actor.meta_window;
        if (!this._client?.owns_window(window))
            return;
        const monitors = Main.layoutManager.monitors;
        const index = monitorIndex(window.get_title(), monitors.length);
        if (index < 0)
            return;
        const monitor = monitors[index];
        window.hide_from_window_list?.();
        this._client.hide_from_window_list?.(window);
        window.stick();
        window.move_resize_frame(false, monitor.x, monitor.y, monitor.width, monitor.height);
        window.lower();

        const clone = new Clutter.Clone({source: actor, reactive: false});
        clone.set_position(monitor.x, monitor.y);
        clone.set_size(monitor.width, monitor.height);
        const group = Main.layoutManager._backgroundGroup;
        const wallpapers = group.get_children().filter(child => child instanceof Meta.BackgroundActor ||
            child.get_children().some(c => c instanceof Meta.BackgroundActor));
        if (wallpapers.length)
            group.insert_child_above(clone, wallpapers.at(-1));
        else
            group.insert_child_at_index(clone, 0);
        // The window itself is never seen; its clone paints it all the same.
        const hide = () => {
            actor.remove_all_transitions();
            if (actor.opacity !== 0)
                actor.opacity = 0;
        };
        const entry = {clone, actor, ids: []};
        entry.ids.push(actor.connect('notify::opacity', hide));
        entry.ids.push(actor.connect('destroy', () => {
            clone.destroy();
            this._clones.delete(window);
        }));
        this._clones.set(window, entry);
        hide();
        this._keepFocusAway();
        this._send();
    }

    // Mutter gives a new window the keyboard, and the renderer's is never
    // seen: hand it back to the person's own window.
    _keepFocusAway() {
        if (this._focusId)
            return;
        this._focusId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._focusId = 0;
            const focused = global.display.focus_window;
            if (!focused || !this._client?.owns_window(focused))
                return GLib.SOURCE_REMOVE;
            const time = global.get_current_time();
            const other = global.display.get_tab_list(Meta.TabList.NORMAL, global.workspace_manager.get_active_workspace())
                .find(w => !this._client.owns_window(w) && w.showing_on_its_workspace());
            if (other)
                other.focus(time);
            else
                global.display.unset_input_focus?.(time);
            return GLib.SOURCE_REMOVE;
        });
    }

    _send() {
        const pipe = this._process?.get_stdin_pipe();
        if (!pipe)
            return;
        const line = motionLine({
            onBattery: this._power?.get_cached_property('OnBattery')?.unpack() === true,
            locked: Main.sessionMode.isLocked,
            calm: !St.Settings.get().enable_animations || reducedMotion(),
            fullscreen: Main.layoutManager.monitors.map((_m, i) => global.display.get_monitor_in_fullscreen(i)),
        });
        try {
            pipe.write_all(`${line}\n`, null);
        } catch (error) {
            console.warn(`Vilna: the live wallpaper does not listen: ${error.message}`);
        }
    }
}
