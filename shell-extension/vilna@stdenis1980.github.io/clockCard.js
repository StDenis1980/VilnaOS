// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The clock card of the desktop widgets: the time and date, the next
// alarm and up to two other time zones from GNOME Clocks, and a menu that
// opens Clocks on its alarms, world clocks, stopwatch or timer, or the
// system's date and time settings. lib/clockInfo.js has the logic and
// says where Clocks keeps its settings.
//
// Nothing goes to the network. Clocks' settings are read when its file
// changes; the only thing written is the tab Clocks opens on, chosen in
// the menu. Clocks rings only while it runs, so with an alarm set and
// Clocks closed the card says so.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GWeather from 'gi://GWeather?version=4.0';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {
    CLOCKS_APP, CLOCKS_BUS_NAME, CLOCKS_GROUP, CLOCKS_STATE_GROUP, FLATPAK_KEYFILE, clockState, firstAlarm, nextAlarm, nextReminder, REMINDERS_FILE,
    whenKind, zoneRows,
} from './lib/clockInfo.js';
import {ACCENT} from './lib/widgetLook.js';
import {clockParts, dialAngles, layoutName, timeText} from './lib/clockLayout.js';
import {verticalBox} from './vbox.js';

const DATE_TIME_PANEL = 'gnome-datetime-panel.desktop';
// Adwaita has an alarm clock; the other three are drawn for Vilna (icons/).
const MENU = [
    ['alarm', 'alarms', 'alarm'],
    ['world', 'world', 'world'],
    ['stopwatch', 'stopwatch', 'stopwatch'],
    ['timer', 'timer', 'timer'],
];

function label(text, style, params = {}) {
    return new St.Label({text, style_class: style, y_align: Clutter.ActorAlign.CENTER, ...params});
}


// An installed GSettings schema, or null.
function lookupSchema(id) {
    return Gio.SettingsSchemaSource.get_default()?.lookup(id, true) ?? null;
}

export class ClockCard {
    // settings: the extension's; text: clockText(); dir: the extension's
    // directory (a Gio.File), for its icons.
    constructor(settings, text, dir) {
        this._settings = settings;
        this._dir = dir;
        this._t = text;
        this._alarms = [];
        this._gloxi = null;
        this._zones = [];
        this._clocksRunning = false;

        this._head = verticalBox({x_expand: true});
        this._extra = verticalBox({style_class: 'vilna-clock-extra', x_expand: true});
        const box = verticalBox({x_expand: true});
        box.add_child(this._head);
        box.add_child(this._extra);
        this.actor = new St.Button({
            style_class: 'vilna-widget vilna-widget-clock', child: box, x_expand: true,
            can_focus: true, reactive: true, track_hover: true, accessible_name: text.menu,
        });
        this.actor.name = 'vilnaClock';
        this.actor.connect('clicked', () => this._toggleMenu());
        this._buildMenu();

        this._home = GLib.get_home_dir();
        this._keyfilePath = GLib.build_filenamev([this._home, ...FLATPAK_KEYFILE]);
        this._keyfile = Gio.File.new_for_path(this._keyfilePath);
        try {
            this._monitor = this._keyfile.monitor_file(Gio.FileMonitorFlags.NONE, null);
            this._monitorId = this._monitor.connect('changed', () => this._read());
        } catch (e) {
            console.warn(`Vilna clock: cannot watch the Clocks settings: ${e.message}`);
        }
        // Gloxi's reminders and alarms (vilna-mcp-reminders): one small file.
        try {
            this._remindersPath = GLib.build_filenamev([GLib.get_user_data_dir(), ...REMINDERS_FILE]);
            this._remindersMonitor = Gio.File.new_for_path(this._remindersPath)
                .monitor_file(Gio.FileMonitorFlags.NONE, null);
            this._remindersMonitorId = this._remindersMonitor.connect('changed', () => this._read());
        } catch (e) {
            console.warn(`Vilna clock: cannot watch the Gloxi reminders: ${e.message}`);
        }
        // Clocks installed as a package (not a Flatpak) uses dconf.
        if (lookupSchema('org.gnome.clocks')) {
            this._clocksSettings = new Gio.Settings({schema_id: 'org.gnome.clocks'});
            this._clocksSettingsId = this._clocksSettings.connect('changed', () => this._read());
        }
        // The Shell's copy of the world clocks, kept while Clocks runs.
        if (lookupSchema('org.gnome.shell.world-clocks')) {
            this._shellClocks = new Gio.Settings({schema_id: 'org.gnome.shell.world-clocks'});
            this._shellClocksId = this._shellClocks.connect('changed::locations', () => this._read());
        }
        this._settingsIds = ['changed::clock-alarm', 'changed::clock-zones']
            .map(signal => this._settings.connect(signal, () => this._sync()));
        // The layout and the seconds (lib/clockLayout.js).
        for (const key of ['clock-layout', 'clock-seconds'])
            this._settingsIds.push(this._settings.connect(`changed::${key}`, () => this._relayout()));
        this._relayout();
        this._watchId = Gio.bus_watch_name(Gio.BusType.SESSION, CLOCKS_BUS_NAME, Gio.BusNameWatcherFlags.NONE,
            () => this._setRunning(true), () => this._setRunning(false));
        this._read();
    }

    destroy() {
        this._stopSeconds();
        if (this._watchId)
            Gio.bus_unwatch_name(this._watchId);
        this._watchId = 0;
        this._settingsIds.forEach(id => this._settings.disconnect(id));
        this._settingsIds = [];
        if (this._remindersMonitor) {
            this._remindersMonitor.disconnect(this._remindersMonitorId);
            this._remindersMonitor.cancel();
            this._remindersMonitor = null;
        }
        if (this._monitor) {
            this._monitor.disconnect(this._monitorId);
            this._monitor.cancel();
            this._monitor = null;
        }
        this._clocksSettings?.disconnect(this._clocksSettingsId);
        this._clocksSettings = null;
        this._shellClocks?.disconnect(this._shellClocksId);
        this._shellClocks = null;
        this._manager?.removeMenu(this._menu);
        this._menu?.destroy();
        this._menu = null;
        this.actor.destroy();
    }

    // For the headless test.
    get menu() {
        return this._menu;
    }

    get zones() {
        return this._zones.map(z => z.name);
    }

    // Called every minute and when the 12/24-hour setting changes.
    tick(twelve) {
        this._twelve = twelve;
        this._refresh();
        this._sync();
    }

    // For the headless test: the layout's labels and dial.
    get parts() {
        return {...this._labels, dial: this._dial};
    }

    // The head of the card for the layout (clockParts): the labels, the
    // dial and the day number that layout is made of.
    _relayout() {
        const parts = clockParts(layoutName(this._settings.get_string('clock-layout')));
        this._parts = parts;
        this._head.destroy_all_children();
        this._labels = {};
        this._dial = null;
        // The head is a column; a horizontal layout puts a row in it.
        const box = parts.horizontal ? new St.BoxLayout({x_expand: true, style: 'spacing: 14px;'}) : this._head;
        if (parts.horizontal)
            this._head.add_child(box);
        const make = (name, style, params = {}) => {
            this._labels[name] = label('', style, params);
            return this._labels[name];
        };
        const lines = [];
        const add = name => {
            if (name === 'weekday')
                lines.push(make('weekday', 'vilna-widget-heading'));
            else if (name === 'date')
                lines.push(make('date', 'vilna-widget-date', {x_expand: true}));
            else
                lines.push(make(name, 'vilna-widget-date'));
        };
        parts.lines.forEach(add);
        if (parts.dial) {
            this._dial = new St.DrawingArea({style_class: 'vilna-clock-dial', y_align: Clutter.ActorAlign.CENTER});
            this._dial.connect('repaint', area => this._paintDial(area));
            box.add_child(this._dial);
        }
        if (parts.number)
            box.add_child(make('number', 'vilna-widget-time vilna-clock-daynumber', {y_align: Clutter.ActorAlign.CENTER}));
        if (parts.timeSize) {
            const style = parts.timeSize === 'big' ? 'vilna-widget-time' : `vilna-widget-time vilna-widget-time-${parts.timeSize}`;
            const time = make('time', style, {x_expand: true, y_align: Clutter.ActorAlign.CENTER});
            box.insert_child_at_index(time, 0);
            if (parts.timeSize === 'huge')
                time.x_align = Clutter.ActorAlign.CENTER;
        }
        if (lines.length) {
            // The date parts stand in a column (beside the time, dial or number), or under the time.
            if (parts.horizontal) {
                const column = verticalBox({y_align: Clutter.ActorAlign.CENTER, x_expand: true});
                lines.forEach(l => column.add_child(l));
                box.add_child(column);
            } else {
                lines.forEach(l => box.add_child(l));
            }
        }
        this._syncSeconds();
        if (this._twelve !== undefined)
            this._refresh();
        this._sync();
    }

    // Fills the labels from the clock; with seconds on, once a second.
    _refresh() {
        if (!this._labels)
            return;
        const now = GLib.DateTime.new_now_local();
        const seconds = this._settings.get_boolean('clock-seconds');
        const text = timeText({hour: now.get_hour(), minute: now.get_minute(), second: now.get_second()},
            {twelve: this._twelve, seconds});
        const cap = s => (s ?? '').charAt(0).toLocaleUpperCase() + (s ?? '').slice(1);
        const set = (name, value) => {
            if (this._labels[name])
                this._labels[name].text = value;
        };
        set('time', text);
        set('date', cap(now.format('%A, %-d %B')));
        set('weekday', cap(now.format('%A')));
        set('dayMonth', now.format('%-d %B') ?? '');
        // The month by itself is in its own form (grudень, not grudня).
        set('month', cap(now.format('%OB') ?? now.format('%B')));
        set('number', String(now.get_day_of_month()));
        this._dial?.queue_repaint();
    }

    _syncSeconds() {
        if (this._settings.get_boolean('clock-seconds')) {
            if (!this._secondsTimer) {
                this._secondsTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                    // Only while the card is on screen.
                    if (this.actor?.mapped)
                        this._refresh();
                    return GLib.SOURCE_CONTINUE;
                });
            }
        } else {
            this._stopSeconds();
        }
    }

    _stopSeconds() {
        if (this._secondsTimer)
            GLib.source_remove(this._secondsTimer);
        this._secondsTimer = 0;
    }

    // The dial: twelve ticks, the hour and minute hands in the card's text
    // colour, the second hand and the centre in the accent colour.
    _paintDial(area) {
        const [width, height] = area.get_surface_size();
        const cr = area.get_context();
        const ink = area.get_theme_node().get_foreground_color();
        const rgba = (c, alpha = 1) => cr.setSourceRGBA(c.red / 255, c.green / 255, c.blue / 255, (c.alpha / 255) * alpha);
        const cx = width / 2;
        const cy = height / 2;
        const radius = Math.min(width, height) / 2 - 2;
        const now = GLib.DateTime.new_now_local();
        const seconds = this._settings.get_boolean('clock-seconds');
        const angles = dialAngles(now.get_hour(), now.get_minute(), seconds ? now.get_second() : 0);
        const polar = (deg, r) => [cx + Math.sin(deg * Math.PI / 180) * r, cy - Math.cos(deg * Math.PI / 180) * r];
        cr.setLineCap(1);
        for (let i = 0; i < 12; i++) {
            const major = i % 3 === 0;
            const [x1, y1] = polar(i * 30, radius);
            const [x2, y2] = polar(i * 30, radius - (major ? 7 : 4));
            rgba(ink, major ? 1 : 0.6);
            cr.setLineWidth(major ? 2.2 : 1.2);
            cr.moveTo(x1, y1);
            cr.lineTo(x2, y2);
            cr.stroke();
        }
        const hand = (deg, length, lineWidth) => {
            const [x, y] = polar(deg, length);
            cr.setLineWidth(lineWidth);
            cr.moveTo(cx, cy);
            cr.lineTo(x, y);
            cr.stroke();
        };
        rgba(ink);
        hand(angles.hour, radius * 0.5, 3);
        hand(angles.minute, radius * 0.75, 2);
        const [ar, ag, ab] = ACCENT;
        cr.setSourceRGBA(ar / 255, ag / 255, ab / 255, 1);
        if (seconds)
            hand(angles.second, radius * 0.82, 1.2);
        cr.arc(cx, cy, 3.4, 0, 2 * Math.PI);
        cr.fill();
        cr.$dispose();
    }

    _setRunning(running) {
        this._clocksRunning = running;
        this._sync();
    }

    _gicon(name) {
        if (name === 'alarm')
            return Gio.ThemedIcon.new_from_names(['alarm-symbolic', 'preferences-system-time-symbolic']);
        const file = this._dir?.get_child('icons').get_child(`vilna-clock-${name}-symbolic.svg`);
        return file ? new Gio.FileIcon({file}) : Gio.ThemedIcon.new('preferences-system-time-symbolic');
    }

    _hhmm(dateTime) {
        return dateTime.format(this._twelve ? '%l:%M' : '%H:%M').trim();
    }

    // Clocks' alarms and world clocks, from its keyfile (Flatpak) or dconf.
    _read() {
        const keyfile = new GLib.KeyFile();
        let fromFile = false;
        try {
            fromFile = keyfile.load_from_file(this._keyfilePath, GLib.KeyFileFlags.NONE);
        } catch {
            fromFile = false;
        }
        const value = key => {
            if (fromFile) {
                try {
                    return GLib.Variant.parse(new GLib.VariantType('aa{sv}'), keyfile.get_value(CLOCKS_GROUP, key), null, null);
                } catch {
                    // Not in the file: Clocks keeps its default, an empty list.
                }
            }
            return this._clocksSettings?.get_value(key) ?? null;
        };

        this._gloxi = null;
        try {
            const [ok, bytes] = Gio.File.new_for_path(this._remindersPath).load_contents(null);
            if (ok)
                this._gloxi = JSON.parse(new TextDecoder().decode(bytes));
        } catch {
            // No reminders yet, or a file that is not ours: nothing to show.
        }

        const alarms = value('alarms');
        try {
            this._alarms = alarms?.recursiveUnpack() ?? [];
        } catch {
            this._alarms = [];
        }

        let locations = [];
        const world = value('world-clocks');
        for (let i = 0; i < (world?.n_children() ?? 0); i++) {
            const location = world.get_child_value(i).lookup_value('location', null);
            if (location)
                locations.push(location);
        }
        if (!locations.length && this._shellClocks)
            locations = this._shellClocks.get_value('locations').deepUnpack();
        this._zones = [];
        const earth = GWeather.Location.get_world();
        for (const v of locations) {
            try {
                const place = earth?.deserialize(v);
                const zone = place?.get_timezone();
                if (zone)
                    this._zones.push({name: place.get_city_name() || place.get_name(), zone});
            } catch (e) {
                console.warn(`Vilna clock: a world clock could not be read: ${e.message}`);
            }
        }
        this._sync();
    }

    _sync() {
        if (!this._extra)
            return;
        this._extra.destroy_all_children();
        // The time-only layout shows nothing else.
        if (!this._parts?.rows) {
            this._extra.remove_style_class_name('vilna-clock-extra-shown');
            return;
        }
        const now = new Date();
        const alarm = this._settings.get_boolean('clock-alarm')
            ? firstAlarm(nextAlarm(this._alarms, now), nextReminder(this._gloxi, now)) : null;
        if (alarm) {
            const at = GLib.DateTime.new_from_unix_local(Math.floor(alarm.at.getTime() / 1000));
            const kind = whenKind(alarm.at, now);
            const when = kind === 'today' ? this._t.today : kind === 'tomorrow' ? this._t.tomorrow
                : at.format(kind === 'week' ? '%A' : '%-d %B') ?? '';
            this._row('vilnaClockAlarm', 'alarm', this._hhmm(at), alarm.name ? `${when} · ${alarm.name}` : when);
            if (alarm.clocks && !this._clocksRunning)
                this._extra.add_child(label(this._t.closed, 'vilna-widget-line vilna-clock-warning', {x_expand: true}));
        }
        if (this._settings.get_boolean('clock-zones')) {
            const local = GLib.DateTime.new_now_local();
            const zones = this._zones.map(z => ({name: z.name, offset: GLib.DateTime.new_now(z.zone).get_utc_offset() / 1e6, zone: z.zone}));
            for (const row of zoneRows(zones, local.get_utc_offset() / 1e6)) {
                const zone = zones.find(z => z.name === row.name).zone;
                this._row('vilnaClockZone', 'world', this._hhmm(GLib.DateTime.new_now(zone)),
                    `${row.name} · ${this._t.hours.replace('%s', row.diff)}`);
            }
        }
        // A thin line between the date and the rows, only when there are rows.
        if (this._extra.get_n_children())
            this._extra.add_style_class_name('vilna-clock-extra-shown');
        else
            this._extra.remove_style_class_name('vilna-clock-extra-shown');
    }

    _row(name, iconName, time, text) {
        const row = new St.BoxLayout({style_class: 'vilna-clock-row', x_expand: true});
        row.name = name;
        row.add_child(new St.Icon({gicon: this._gicon(iconName), style_class: 'vilna-clock-icon',
            y_align: Clutter.ActorAlign.CENTER}));
        row.add_child(label(time, 'vilna-clock-row-time'));
        row.add_child(label(text, 'vilna-widget-line', {x_expand: true}));
        this._extra.add_child(row);
    }

    _buildMenu() {
        // Under the card, starting near its left edge, so that it stays in
        // the column of widgets.
        this._menu = new PopupMenu.PopupMenu(this.actor, 0.1, St.Side.TOP);
        this._menu.setSourceAlignment(0.15);
        this._menu.actor.add_style_class_name('vilna-clock-menu');
        Main.uiGroup.add_child(this._menu.actor);
        this._menu.actor.hide();
        this._manager = new PopupMenu.PopupMenuManager(this.actor);
        this._manager.addMenu(this._menu);
        for (const [panel, key, iconName] of MENU) {
            const item = new PopupMenu.PopupImageMenuItem(this._t[key], this._gicon(iconName));
            item.connect('activate', () => this._openClocks(panel));
            this._menu.addMenuItem(item);
        }
        this._menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const settings = new PopupMenu.PopupImageMenuItem(this._t.dateTime,
            Gio.ThemedIcon.new('preferences-system-time-symbolic'));
        settings.connect('activate', () => this._openDateTime());
        this._menu.addMenuItem(settings);
    }

    _toggleMenu() {
        this._menu.toggle();
        // Mouse or keyboard alike: the first item takes the focus, so that
        // the arrows, Enter and Escape work at once.
        if (this._menu.isOpen)
            this._menu.actor.navigate_focus(null, St.DirectionType.TAB_FORWARD, false);
    }

    // Opens Clocks on a tab: Clocks opens on the tab its settings name, so
    // that one value is set first. A window already open keeps its tab.
    _openClocks(panel) {
        const app = Shell.AppSystem.get_default().lookup_app(CLOCKS_APP);
        if (!app) {
            console.warn(`Vilna clock: ${CLOCKS_APP} is not installed`);
            return;
        }
        const state = clockState(panel);
        try {
            if (state && app.get_app_info()?.get_string('X-Flatpak')) {
                const keyfile = new GLib.KeyFile();
                try {
                    keyfile.load_from_file(this._keyfilePath, GLib.KeyFileFlags.KEEP_COMMENTS);
                } catch {
                    // No file yet: Clocks has not run. Start one.
                }
                keyfile.set_value(CLOCKS_STATE_GROUP, 'panel-id', state);
                GLib.mkdir_with_parents(GLib.path_get_dirname(this._keyfilePath), 0o700);
                keyfile.save_to_file(this._keyfilePath);
            } else if (state && lookupSchema('org.gnome.clocks.state.window')) {
                new Gio.Settings({schema_id: 'org.gnome.clocks.state.window'}).set_string('panel-id', panel);
            }
        } catch (e) {
            console.warn(`Vilna clock: cannot choose the Clocks tab: ${e.message}`);
        }
        app.activate();
    }

    _openDateTime() {
        const panel = Shell.AppSystem.get_default().lookup_app(DATE_TIME_PANEL);
        if (panel) {
            panel.activate();
            return;
        }
        try {
            GLib.spawn_async(null, ['gnome-control-center', 'system', 'datetime'], null, GLib.SpawnFlags.SEARCH_PATH, null);
        } catch (e) {
            console.warn(`Vilna clock: cannot open the date and time settings: ${e.message}`);
        }
    }
}
