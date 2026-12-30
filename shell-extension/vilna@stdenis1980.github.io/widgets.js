// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) Desktop widgets (docs/design/desktop/README.md): a column of cards
// on the left of the desktop, above the wallpaper and under every window.
// The clock and date with the next alarm and other time zones
// (clockCard.js), Gloxi (a short message from it and a field whose
// question goes to the Gloxi side panel), today in the calendar (GNOME's
// own calendar server, nothing leaves the computer), the weather and the
// state of Копії (vilna-backup's own log). Each card can be turned off and
// the order changed (widgets-order, widget-*); a right click on the
// column, or the Menu key on a card, offers the preferences.
//
// The panel has three modes (widgets-mode, lib/widgetPanel.js): always on
// the desktop under the windows, never over them;
// hidden behind a tab on the left edge; compact, a narrow strip. Super+W
// (widgets-key), the tab or the strip slide it out over the windows; a
// click outside or Escape puts it back.
//
// The weather is for the capital of the system's country unless the
// person picked a place in the preferences (lib/widgets.js says why): the
// only request is the forecast for that place, to Open-Meteo, every 30
// minutes while the widgets are on. Behind the card a live sky
// (sky.js) shows the weather, and stops whenever a window covers it.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GnomeDesktop from 'gi://GnomeDesktop';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import Soup from 'gi://Soup?version=3.0';
import St from 'gi://St';

import * as Calendar from 'resource:///org/gnome/shell/ui/calendar.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {
    languageOf,
    CARD_KEYS, REFRESH_MINUTES, RETRY_MINUTES, askArgv, backupWhen, cardOrder, forecastBase, forecastUrl, gloxiMessage,
    homeCountry, lastBackup, parseForecast, todayEvents, weatherKind, weatherPlace, weatherScene, widgetText,
} from './lib/widgets.js';
import {isGloxiSource} from './lib/gloxiPanel.js';
import {skyOpacity, widgetWidth} from './lib/widgetLook.js';
import {panelEvent, panelMode, panelState, stripLines, tabIconSize} from './lib/widgetPanel.js';
import {clockText} from './lib/clockInfo.js';
import {skyColours} from './lib/weatherSky.js';
import {backDays, cardText} from './lib/weatherCard.js';
import {conditions, forecast as forecastBack, OPEN_MS, turn, turnButton} from './weatherCard.js';
import {ClockCard} from './clockCard.js';
import {HwCard, hwEnv} from './hwCard.js';
import {HwSampler} from './lib/hwStats.js';
import {WallpaperFace} from './wallpaperFace.js';
import {Sky} from './sky.js';
import {WeatherAlerts} from './weatherAlerts.js';
import {verticalBox} from './vbox.js';
import {reducedMotion} from './reducedMotion.js';

const GLOXI = 'io.github.stdenis1980.Gloxi.desktop';
const BACKUP = 'io.github.stdenis1980.VilnaBackup.desktop';
const MARGIN = 24;
// The compact strip's gap from the screen edge (or a dock on the left).
const STRIP_MARGIN = 8;
// The hover-opened panel closes this long after the pointer leaves it.
const LEAVE_MS = 300;
const SLIDE_MS = 180;
// Tests only: a JSON file read instead of asking Open-Meteo, so that the
// headless Shell test checks the whole weather path without the network.
const WEATHER_FILE = GLib.getenv('VILNA_TEST_WEATHER_FILE');

function label(text, style) {
    return new St.Label({text, style_class: style, x_expand: true});
}

function card(name, title) {
    const box = verticalBox({style_class: 'vilna-widget', x_expand: true});
    if (name)
        box.name = name;
    if (title)
        box.add_child(label(title.toUpperCase(), 'vilna-widget-title'));
    return box;
}

function ensureStyles(actor) {
    actor.ensure_style?.();
    actor.get_children().forEach(ensureStyles);
}

function readText(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        return ok ? new TextDecoder().decode(bytes) : null;
    } catch {
        return null;
    }
}

export class Widgets {
    // dir: the extension's directory, for alertZones.js; ask(text): hands
    // a question to the Gloxi side panel, false when the panel is off.
    constructor(settings, openPreferences, dir, ask = null) {
        this._settings = settings;
        this._openPreferences = openPreferences;
        this._dir = dir;
        this._askPanel = ask;
        this._root = null;
        this._open = false;
        this._byHover = false;
    }

    enable() {
        this._text = widgetText(GLib.get_language_names());
        this._settingsIds = ['changed::widgets', 'changed::weather', 'changed::weather-location']
            .map(signal => this._settings.connect(signal, () => this._sync()));
        for (const key of ['widgets-order', ...Object.values(CARD_KEYS)].filter(k => k !== 'weather'))
            this._settingsIds.push(this._settings.connect(`changed::${key}`, () => this._arrange()));
        // The width and the sky's fade; the rest of the look is a
        // stylesheet (widgetLook.js).
        for (const key of ['widgets-width', 'widgets-card-transparency', 'widgets-text-scale'])
            this._settingsIds.push(this._settings.connect(`changed::${key}`, () => this._syncLook()));
        // The wallpaper style replaces the cards (wallpaperFace.js).
        this._face = new WallpaperFace(this._settings, this._text);
        this._face.enable();
        this._settingsIds.push(this._settings.connect('changed::desktop-face', () => this._syncMode()));
        this._settingsIds.push(this._settings.connect('changed::widgets-weather-expanded', () => this._openCard()));
        // A new mode starts with the panel put back.
        for (const key of ['widgets-mode']) {
            this._settingsIds.push(this._settings.connect(`changed::${key}`, () => {
                this._setOpen(false, false);
                this._syncMode();
            }));
        }
        this._sync();
    }

    disable() {
        for (const id of this._settingsIds ?? [])
            this._settings.disconnect(id);
        this._settingsIds = [];
        this._face?.disable();
        this._face = null;
        this._hide();
    }

    // For the headless test.
    get root() {
        return this._root;
    }

    _sync() {
        if (!this._settings.get_boolean('widgets')) {
            this._hide();
            return;
        }
        if (!this._root)
            this._show();
        this._face?.setAllowed(true);
        this._syncMode();
        this._arrange();
        this._refreshWeather();
        this._alerts.update();
    }

    _show() {
        const t = this._text;
        this._root = verticalBox({style_class: 'vilna-widgets'});
        this._root.name = 'vilnaWidgets';

        // Clock and date, the next alarm and other time zones; a menu
        // opens Clocks.
        this._clock = new ClockCard(this._settings, clockText(GLib.get_language_names()), this._dir);
        this._root.add_child(this._clock.actor);

        // Gloxi: a short message from it, and a field; Enter sends the
        // question to the Gloxi side panel (or the Gloxi app without it).
        const gloxi = card('vilnaGloxiWidget', t.gloxi);
        this._gloxiMessage = label('', 'vilna-widget-message');
        this._gloxiMessage.clutter_text.set({line_wrap: true, ellipsize: Pango.EllipsizeMode.NONE});
        gloxi.add_child(this._gloxiMessage);
        this._gloxiEntry = new St.Entry({
            style_class: 'vilna-widget-field', hint_text: t.askPlaceholder, can_focus: true, x_expand: true,
        });
        this._gloxiEntry.clutter_text.connect('activate', () => this._askFromCard());
        this._gloxiEntry.clutter_text.accessible_name = t.askPlaceholder;
        gloxi.add_child(this._gloxiEntry);
        this._gloxi = gloxi;
        this._root.add_child(gloxi);

        // Today in the calendar.
        this._events = card('vilnaCalendarWidget', t.today);
        this._eventList = verticalBox();
        this._events.add_child(this._eventList);
        this._root.add_child(this._events);

        // Weather: the card over its live sky.
        this._weatherCard = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true});
        this._weatherCard.name = 'vilnaWeatherWidget';
        this._sky = new Sky();
        this._sky.actor.visible = false;
        this._weatherCard.add_child(this._sky.actor);
        this._weatherContent = card(null, null);
        this._weatherCard.add_child(this._weatherContent);
        this._weatherTitle = label(t.weather.toUpperCase(), 'vilna-widget-title');
        this._weatherContent.add_child(this._weatherTitle);
        const row = new St.BoxLayout({x_expand: true});
        const temps = verticalBox({x_expand: true});
        this._temp = label('—', 'vilna-widget-temp');
        this._weatherLine = label(t.noWeather, 'vilna-widget-line');
        temps.add_child(this._temp);
        this._weatherLine.clutter_text.line_wrap = true;
        this._weatherLine.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
        temps.add_child(this._weatherLine);
        this._weatherIcon = new St.Icon({icon_name: 'weather-overcast-symbolic', style_class: 'vilna-widget-weather-icon',
            y_align: Clutter.ActorAlign.CENTER});
        row.add_child(temps);
        row.add_child(this._weatherIcon);
        const weatherButton = new St.Button({child: row, x_expand: true, style_class: 'vilna-widget-plain'});
        weatherButton.connect('clicked', () => this._openPreferences?.());
        this._weatherFront = verticalBox({x_expand: true, y_expand: true, style_class: 'vilna-weather-back'});
        this._weatherFront.add_child(weatherButton);
        this._weatherValues = new St.Bin({x_expand: true, y_expand: true});
        this._weatherFront.add_child(this._weatherValues);
        // Both sides stand in one place of one height, so the button
        // under them does not move when the card turns.
        this._weatherFaces = verticalBox({x_expand: true});
        this._weatherFaces.add_child(this._weatherFront);
        this._weatherContent.add_child(this._weatherFaces);
        this._weatherDays = new St.Bin({x_expand: true, visible: false});
        this._weatherDays.name = 'vilnaWeatherForecast';
        this._weatherFaces.add_child(this._weatherDays);
        this._weatherTurned = false;
        // Open-Meteo's licence asks for a link next to the data shown.
        this._credit = new St.Button({child: label(t.dataBy, 'vilna-widget-line vilna-widget-credit'), x_expand: true,
            x_align: Clutter.ActorAlign.START, style_class: 'vilna-widget-plain', visible: false});
        this._credit.connect('clicked', () => Gio.AppInfo.launch_default_for_uri('https://open-meteo.com/', null));
        // Turns the card to the days ahead and back.
        this._turnButton = turnButton('', () => turn(this._weatherCard, () => {
            this._weatherTurned = !this._weatherTurned;
            this._syncSide();
        }));
        this._turnButton.name = 'vilnaWeatherTurn';
        this._turnButton.visible = false;
        // Opens and closes the card; at the bottom, clear of the sun.
        this._expandButton = turnButton('', () => {
            this._weatherTurned = false;
            this._settings.set_boolean('widgets-weather-expanded', !this._settings.get_boolean('widgets-weather-expanded'));
        });
        this._expandButton.name = 'vilnaWeatherExpand';
        this._expandButton.visible = false;
        // The licence line is long: it wraps rather than being cut.
        const credit = this._credit.get_child().clutter_text;
        credit.line_wrap = true;
        credit.ellipsize = Pango.EllipsizeMode.NONE;
        const footer = new St.BoxLayout({x_expand: true, style_class: 'vilna-weather-value-row'});
        this._weatherFooter = footer;
        footer.add_child(this._credit);
        footer.add_child(this._expandButton);
        footer.add_child(this._turnButton);
        this._weatherContent.add_child(footer);
        // Warnings below the forecast (weatherAlerts.js).
        this._alerts = new WeatherAlerts(this._settings, this._dir, () => this.currentPlace(), () => this._country());
        this._weatherContent.add_child(this._alerts.actor);
        this._root.add_child(this._weatherCard);

        // Копії.
        this._backupTitle = label('', 'vilna-widget-heading-small');
        this._backupLine = label('', 'vilna-widget-line');
        const backupBox = verticalBox({x_expand: true});
        backupBox.add_child(this._backupTitle);
        backupBox.add_child(this._backupLine);
        const backupButton = new St.Button({child: backupBox, x_expand: true, style_class: 'vilna-widget-plain'});
        backupButton.connect('clicked', () => this._launch(BACKUP));
        const backup = card('vilnaBackupWidget');
        backup.add_child(backupButton);
        this._root.add_child(backup);

        // Computer: how busy the hardware is (hwCard.js); a click on its
        // "Attention" strip asks Gloxi.
        this._hardware = new HwCard(this._settings, text => this._askText(text), this._dir, id => this._launch(id));
        this._root.add_child(this._hardware.actor);

        this._cards = {
            clock: this._clock.actor, gloxi, calendar: this._events, weather: this._weatherCard, backup,
            hardware: this._hardware.actor,
        };
        this._arrange();

        // A right click on the column, or the Menu key (Shift+F10) on a
        // card: «Set up the widgets…».
        this._root.reactive = true;
        this._root.connect('button-press-event', (_a, event) => {
            if (event.get_button() !== Clutter.BUTTON_SECONDARY)
                return Clutter.EVENT_PROPAGATE;
            this._openMenu(...event.get_coords());
            return Clutter.EVENT_STOP;
        });
        this._root.connect('key-press-event', (_a, event) => {
            const key = event.get_key_symbol();
            const shift = (event.get_state() & Clutter.ModifierType.SHIFT_MASK) !== 0;
            if (key !== Clutter.KEY_Menu && !(shift && key === Clutter.KEY_F10))
                return Clutter.EVENT_PROPAGATE;
            const focus = global.stage.key_focus;
            const [x, y] = focus && this._root.contains(focus) ? focus.get_transformed_position() : this._root.get_transformed_position();
            this._openMenu(x, y);
            return Clutter.EVENT_STOP;
        });
        this._menuAnchor = new St.Widget({width: 1, height: 1, opacity: 0});
        Main.uiGroup.add_child(this._menuAnchor);
        this._menu = new PopupMenu.PopupMenu(this._menuAnchor, 0, St.Side.TOP);
        this._menu.addAction(t.customise, () => this._openPreferences?.());
        Main.uiGroup.add_child(this._menu.actor);
        this._menu.actor.hide();
        this._menuManager = new PopupMenu.PopupMenuManager(this._menuAnchor);
        this._menuManager.addMenu(this._menu);

        // Gloxi's own notifications, for the message on its card.
        this._notice = null;
        this._sources = new Map();
        this._trayIds = [Main.messageTray.connect('source-added', (_t, source) => this._watchSource(source))];
        for (const source of Main.messageTray.getSources?.() ?? [])
            this._watchSource(source);

        // Above the wallpapers, in their own group at the bottom of the
        // window group, so that every window covers the panel.
        Main.layoutManager._backgroundGroup.add_child(this._root);
        this._root.track_hover = true;
        this._root.connect('notify::hover', () => this._pointerMoved());
        // While the panel is out and holds the keyboard: Escape or a click
        // outside puts it back.
        this._root.connect('captured-event', (_a, event) => this._outsideEvent(event));
        this._buildTab();
        this._buildStrip();
        this._syncMode();
        // The panel's padding comes from the stylesheet (widgetLook.js).
        this._root.connect('style-changed', () => this._syncLook());
        this._syncLook();

        this._wallClock = new GnomeDesktop.WallClock();
        this._interface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        this._clockIds = [
            this._wallClock.connect('notify::clock', () => this._tick()),
            this._interface.connect('changed::clock-format', () => this._tick()),
        ];
        this._tick();

        this._calendar = new Calendar.DBusEventSource();
        this._calendarId = this._calendar.connect('changed', () => this._syncEvents());
        this._syncEvents();

        this._backupFile = Gio.File.new_for_path(GLib.build_filenamev([GLib.get_user_state_dir(), 'vilna-backup', 'runs.jsonl']));
        try {
            this._backupMonitor = this._backupFile.monitor_file(Gio.FileMonitorFlags.NONE, null);
            this._backupMonitorId = this._backupMonitor.connect('changed', () => this._syncBackup());
        } catch (e) {
            console.warn(`Vilna widgets: cannot watch the Копії log: ${e.message}`);
        }
        this._syncBackup();

        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => this._place());
        // Not trackFullscreen: the layout manager would show the hidden tab
        // and strip again at every change of fullscreen (the panel, the tab
        // and the strip next to each other, 0.25); the mode decides, and
        // a fullscreen window on the primary monitor hides them (_syncMode).
        this._fullscreenId = global.display.connect('in-fullscreen-changed', () => this._syncMode());
        // A dock on the left (dock-position LEFT) would cover the column:
        // follow the docks Dash to Dock builds and keep to the right of one.
        this._docks = new Map();
        this._dockIds = [
            Main.uiGroup.connect('child-added', (_g, actor) => this._watchDock(actor)),
            Main.uiGroup.connect('child-removed', (_g, actor) => this._forgetDock(actor)),
        ];
        for (const actor of Main.uiGroup.get_children())
            this._watchDock(actor);
        this._overviewIds = [
            Main.overview.connect('showing', () => {
                this._setOpen(false, false);
                this._syncMode();
            }),
            Main.overview.connect('hidden', () => this._syncMode()),
        ];
        this._syncMode();
        Main.wm.addKeybinding('widgets-key', this._settings, Meta.KeyBindingFlags.NONE,
            Shell.ActionMode.NORMAL | Shell.ActionMode.POPUP, () => this.toggle());
        this._network();
    }

    // The session and the cancellable of the forecast. Made on first use
    // too, so that nothing that goes wrong while the cards are built can
    // leave the weather without them.
    _network() {
        this._session ??= new Soup.Session({user_agent: 'Vilna desktop widgets', timeout: 20});
        this._cancellable ??= new Gio.Cancellable();
    }

    _hide() {
        this._face?.setAllowed(false);
        if (!this._root)
            return;
        Main.wm.removeKeybinding('widgets-key');
        this._setOpen(false, false);
        if (this._leaveTimer)
            GLib.source_remove(this._leaveTimer);
        this._leaveTimer = 0;
        this._strip.visible = false;
        this._syncStripHw();
        for (const actor of [this._tab, this._strip])
            Main.layoutManager.removeChrome(actor);
        this._tab.destroy();
        this._strip.destroy();
        this._tab = this._strip = this._stripBox = this._tabIcon = null;
        this._root.get_parent()?.remove_child(this._root);
        this._cancellable?.cancel();
        this._cancellable = null;
        if (this._weatherTimer)
            GLib.source_remove(this._weatherTimer);
        this._weatherTimer = 0;
        this._session?.abort();
        this._session = null;
        Main.layoutManager.disconnect(this._monitorsId);
        global.display.disconnect(this._fullscreenId);
        this._dockIds.forEach(id => Main.uiGroup.disconnect(id));
        this._dockIds = [];
        for (const [dock, ids] of this._docks)
            ids.forEach(id => dock.disconnect(id));
        this._docks.clear();
        for (const id of this._overviewIds)
            Main.overview.disconnect(id);
        this._wallClock.disconnect(this._clockIds[0]);
        this._interface.disconnect(this._clockIds[1]);
        this._wallClock.run_dispose?.();
        this._wallClock = null;
        this._clock.destroy();
        this._clock = null;
        this._hardware.destroy();
        this._hardware = null;
        this._calendar.disconnect(this._calendarId);
        this._calendar.destroy();
        this._calendar = null;
        this._trayIds.forEach(id => Main.messageTray.disconnect(id));
        this._trayIds = [];
        for (const [source, ids] of this._sources)
            ids.forEach(id => source.disconnect(id));
        this._sources.clear();
        this._menuManager.removeMenu(this._menu);
        this._menu.destroy();
        this._menu = null;
        this._menuAnchor.destroy();
        this._menuAnchor = null;
        this._cards = null;
        this._gloxi = this._gloxiMessage = this._gloxiEntry = null;
        if (this._backupMonitor) {
            this._backupMonitor.disconnect(this._backupMonitorId);
            this._backupMonitor.cancel();
        }
        this._backupMonitor = null;
        this._alerts.destroy();
        this._alerts = null;
        this._sky.destroy();
        this._sky = null;
        this._root.destroy();
        this._root = null;
    }

    _watchDock(actor) {
        if (actor?.name !== 'dashtodockContainer' || this._docks.has(actor))
            return;
        this._docks.set(actor, [
            actor.connect('notify::width', () => this._place()),
            actor.connect('notify::x', () => this._place()),
            actor.connect('notify::style-class', () => this._place()),
        ]);
        this._place();
    }

    _forgetDock(actor) {
        const ids = this._docks?.get(actor);
        if (!ids)
            return;
        ids.forEach(id => actor.disconnect(id));
        this._docks.delete(actor);
        this._place();
    }

    // Width of a dock on the left edge of the monitor, or 0.
    _leftDock(monitor) {
        let width = 0;
        for (const dock of this._docks?.keys() ?? []) {
            if (dock.has_style_class_name('left') && dock.x >= monitor.x && dock.x < monitor.x + monitor.width / 2)
                width = Math.max(width, dock.x - monitor.x + dock.width);
        }
        return width;
    }

    _place() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor || !this._root)
            return;
        // New monitors bring new wallpapers; stay above them.
        this._root.get_parent()?.set_child_above_sibling(this._root, null);
        const left = monitor.x + this._leftDock(monitor);
        const top = monitor.y + Main.panel.height + MARGIN;
        this._root.set_position(left + MARGIN, top);
        if (this._strip)
            this._strip.set_position(left + STRIP_MARGIN, top);
        if (this._tab) {
            // Out of the way of the panel once it is out: at its right edge.
            const [, height] = this._tab.get_preferred_height(-1);
            const x = this._open && this._root.visible ? this._root.x + this._root.width : left;
            this._tab.set_position(Math.round(x), Math.round(monitor.y + (monitor.height - height) / 2));
        }
    }

    // Super+W, the tab, the strip.
    toggle() {
        this._panelEvent('toggle');
    }

    // For the headless test.
    get panel() {
        return this._root ? {
            open: this._open, byHover: this._byHover, cleared: this._cleared?.length ?? 0, tab: this._tab, strip: this._strip,
            grab: Boolean(this._grab),
        } : null;
    }

    _panelEvent(event) {
        if (!this._root)
            return;
        const was = this._open;
        const next = panelEvent({...this._modeInput(), byHover: this._byHover,
            hoverReveals: this._settings.get_boolean('widgets-reveal-on-hover')}, event);
        // Nothing changes: leave it (a closing grab gives the strip its
        // hover back, in the middle of the close).
        if (next.open === was && next.byHover === this._byHover)
            return;
        this._setOpen(next.open, next.byHover);
        this._syncMode();
        if (next.open && !was)
            this._slideIn();
        // The keyboard goes to the first card, once the panel is shown.
        const focus = global.stage.key_focus;
        if (this._grab && !(focus && this._root.contains(focus)) &&
            !this._root.navigate_focus(null, St.DirectionType.TAB_FORWARD, false))
            this._root.grab_key_focus();
    }

    _modeInput() {
        return {
            mode: panelMode(this._settings.get_string('widgets-mode')),
            open: this._open,
        };
    }

    // Opening by a click or the key takes the keyboard (so Escape, Tab
    // and the Gloxi field work, and a click outside puts the panel back);
    // opening by hover does not, and closes when the pointer leaves.
    _setOpen(open, byHover) {
        this._open = open;
        this._byHover = open && byHover;
        if (open && this._root)
            this._showDesktop();
        else
            this._restoreWindows();
        const takesKeyboard = open && !byHover;
        if (takesKeyboard && !this._grab && this._root) {
            this._grab = Main.pushModal(this._root, {actionMode: Shell.ActionMode.POPUP});
        } else if (!takesKeyboard && this._grab) {
            // Forgotten first: popModal emits signals that come back here.
            const grab = this._grab;
            this._grab = null;
            Main.popModal(grab);
        }
    }

    // The windows step aside, so that the cards are seen and used where
    // they live. A window that opens or takes the focus ends it.
    _showDesktop() {
        if (this._cleared)
            return;
        const workspace = global.workspace_manager.get_active_workspace();
        this._cleared = global.display.sort_windows_by_stacking(workspace.list_windows())
            .filter(w => !w.minimized && !w.skip_taskbar && w.can_minimize());
        this._cleared.forEach(w => w.minimize());
        this._windowIds = [
            [global.display, global.display.connect('window-created', (_d, w) => {
                if (!w.skip_taskbar)
                    this._panelEvent('outside');
            })],
            [global.display, global.display.connect('notify::focus-window', () => {
                const window = global.display.focus_window;
                if (window && !window.minimized && !window.skip_taskbar) {
                    this._panelEvent('outside');
                    window.activate(global.get_current_time());
                }
            })],
            [global.workspace_manager, global.workspace_manager.connect('active-workspace-changed',
                () => this._panelEvent('outside'))],
        ];
        // One of them brought back (the dock, Alt+Tab): the desktop is no
        // longer shown. The grab may hold the focus, so this says it.
        for (const window of this._cleared) {
            this._windowIds.push([window, window.connect('notify::minimized', () => {
                if (window.minimized)
                    return;
                this._panelEvent('outside');
                window.activate(global.get_current_time());
            })]);
        }
    }

    // Bottom to top, so they stand as they stood; those closed meanwhile
    // or already brought back are left alone.
    _restoreWindows() {
        if (!this._cleared)
            return;
        for (const [source, id] of this._windowIds)
            source.disconnect(id);
        this._windowIds = null;
        const windows = this._cleared.filter(w => w.get_compositor_private() && w.minimized);
        this._cleared = null;
        windows.forEach(w => w.unminimize());
        if (windows.length && !global.display.focus_window && !Main.overview.visible)
            windows.at(-1).activate(global.get_current_time());
    }

    _syncMode() {
        if (!this._root)
            return;
        const overview = Main.overview.visible;
        const hidden = overview || Boolean(Main.layoutManager.primaryMonitor?.inFullscreen);
        // A wallpaper style replaces the cards.
        const face = Boolean(this._face?.active);
        if (this._open && (hidden || face))
            this._setOpen(false, false);
        const state = panelState(this._modeInput());
        this._root.visible = state.visible && !hidden && !face;
        this._tab.visible = state.tab && !hidden && !face;
        this._tab.accessible_name = this._open ? this._text.tabHide : this._text.tabShow;
        this._tab.checked = this._open;
        this._strip.visible = state.strip && !hidden && !face;
        // Under the opened panel the strip fades but stays, so that its
        // strut keeps the windows where they are.
        this._strip.opacity = this._open ? 0 : 255;
        this._syncStripHw();
        this._place();
    }

    _slideIn() {
        // The panel that was not there slides in.
        if (!this._root.visible || reducedMotion() || panelMode(this._settings.get_string('widgets-mode')) === 'always')
            return;
        this._root.remove_all_transitions();
        this._root.translation_x = -(this._root.width + MARGIN);
        this._root.ease({translation_x: 0, duration: SLIDE_MS, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
    }

    _outsideEvent(event) {
        if (!this._grab)
            return Clutter.EVENT_PROPAGATE;
        const type = event.type();
        if (type === Clutter.EventType.KEY_PRESS && event.get_key_symbol() === Clutter.KEY_Escape) {
            this._panelEvent('escape');
            return Clutter.EVENT_STOP;
        }
        if (type !== Clutter.EventType.BUTTON_PRESS && type !== Clutter.EventType.TOUCH_BEGIN)
            return Clutter.EVENT_PROPAGATE;
        const [x, y] = event.get_coords();
        const [rx, ry] = this._root.get_transformed_position();
        const [rw, rh] = this._root.get_transformed_size();
        if (x >= rx && x < rx + rw && y >= ry && y < ry + rh)
            return Clutter.EVENT_PROPAGATE;
        this._panelEvent('outside');
        return Clutter.EVENT_STOP;
    }

    // The pointer came onto the tab or the strip, or left the panel.
    _pointerMoved() {
        if (this._tab?.hover || this._strip?.hover) {
            this._panelEvent('hover');
            return;
        }
        if (!this._byHover || this._leaveTimer)
            return;
        this._leaveTimer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, LEAVE_MS, () => {
            this._leaveTimer = 0;
            if (!this._root?.hover && !this._tab?.hover && !this._strip?.hover)
                this._panelEvent('leave');
            return GLib.SOURCE_REMOVE;
        });
    }

    // The hidden mode's tab: the «tiles» on the left edge (icons/).
    _buildTab() {
        this._tabIcon = new St.Icon({style_class: 'vilna-widgets-tab-icon'});
        this._tab = new St.Button({
            style_class: 'vilna-widgets-tab', child: this._tabIcon, can_focus: true, track_hover: true,
            toggle_mode: false, reactive: true,
        });
        this._tab.name = 'vilnaWidgetsTab';
        this._tab.connect('clicked', () => this.toggle());
        this._tab.connect('notify::hover', () => this._pointerMoved());
        Main.layoutManager.addChrome(this._tab);
        this._syncTabIcon();
    }

    _syncTabIcon() {
        if (!this._tabIcon)
            return;
        const large = tabIconSize(this._settings.get_int('widgets-text-scale')) === 24;
        const file = this._dir?.get_child('icons').get_child(large ? 'vilna-widgets-tiles-24-symbolic.svg'
            : 'vilna-widgets-tiles-symbolic.svg');
        this._tabIcon.gicon = file ? new Gio.FileIcon({file}) : Gio.ThemedIcon.new('view-grid-symbolic');
        if (large)
            this._tabIcon.add_style_class_name('vilna-widgets-tab-icon-large');
        else
            this._tabIcon.remove_style_class_name('vilna-widgets-tab-icon-large');
    }

    // The compact strip: the time, the weather, the next event, Копії.
    // Windows keep clear of it (a strut), as of a dock.
    _buildStrip() {
        this._stripBox = verticalBox({x_align: Clutter.ActorAlign.CENTER});
        this._strip = new St.Button({
            style_class: 'vilna-widget vilna-widgets-strip', child: this._stripBox, can_focus: true,
            track_hover: true, reactive: true,
        });
        this._strip.name = 'vilnaWidgetsStrip';
        this._strip.accessible_name = this._text.tabShow;
        this._strip.connect('clicked', () => this.toggle());
        this._strip.connect('notify::hover', () => this._pointerMoved());
        Main.layoutManager.addChrome(this._strip, {affectsStruts: true});
        this._syncStrip();
    }

    // The computer's load for the strip: processor, memory and disk, read every
    // three seconds, and only while the strip is on the screen and the
    // "Computer" card is on (the card itself reads nothing while hidden).
    _syncStripHw() {
        const want = Boolean(this._strip?.visible) && this._settings.get_boolean('widget-hardware');
        if (!want) {
            if (this._stripHwTimer)
                GLib.source_remove(this._stripHwTimer);
            this._stripHwTimer = 0;
            this._stripSampler = null;
            if (this._stripHw) {
                this._stripHw = null;
                this._syncStrip();
            }
            return;
        }
        if (this._stripHwTimer)
            return;
        this._stripSampler = new HwSampler(hwEnv, ['cpu', 'mem', 'disk'].filter(id => this._settings.get_boolean(`hw-${id}`)));
        const tick = () => {
            const sample = this._stripSampler?.sample(GLib.get_monotonic_time() / 1000);
            if (!sample)
                return GLib.SOURCE_REMOVE;
            this._stripHw = {
                cpu: sample.cpu?.percent ?? null,
                mem: sample.mem?.total ? 100 * sample.mem.used / sample.mem.total : null,
                disk: sample.disk?.total ? 100 * sample.disk.used / sample.disk.total : null,
            };
            this._syncStrip();
            return GLib.SOURCE_CONTINUE;
        };
        tick();
        this._stripHwTimer = GLib.timeout_add_seconds(GLib.PRIORITY_LOW, 3, tick);
    }

    _syncStrip() {
        if (!this._stripBox)
            return;
        const now = GLib.DateTime.new_now_local();
        const twelve = this._interface?.get_string('clock-format') === '12h';
        const hhmm = d => GLib.DateTime.new_from_unix_local(Math.floor(d.getTime() / 1000)).format('%H:%M');
        const next = (this._todayEvents ?? []).find(e => !e.allDay && e.start > new Date());
        const lines = stripLines({
            time: now.format(twelve ? '%-l:%M' : '%H:%M'),
            date: now.format('%-d %b'),
            temp: this._weatherNow?.temp ?? null,
            hw: this._stripHw ?? null,
            nextEvent: next ? hhmm(next.start) : null,
            backupOk: this._backupOk ?? null,
        });
        this._stripBox.destroy_all_children();
        for (const line of lines) {
            this._stripBox.add_child(new St.Label({
                text: line.text,
                style_class: line.kind === 'time' ? 'vilna-widgets-strip-time' : 'vilna-widgets-strip-line vilna-widget-line',
            }));
        }
    }

    _tick() {
        const now = GLib.DateTime.new_now_local();
        const twelve = this._interface.get_string('clock-format') === '12h';
        this._clock.tick(twelve);
        this._face?.tick(twelve);
        this._syncMessage();
        this._syncStrip();
        // A new day: today's events change too.
        if (this._day !== now.get_day_of_year()) {
            this._day = now.get_day_of_year();
            this._syncEvents();
        }
        if (this._backupFile)
            this._syncBackup();
    }

    _syncEvents() {
        if (!this._calendar)
            return;
        const now = new Date();
        const begin = new Date(now.getFullYear(), now.getMonth(), now.getDate());
        const end = new Date(begin.getTime() + 86400000);
        this._calendar.requestRange(begin, end);
        const events = todayEvents(this._calendar.getEvents(begin, end), now);
        this._todayEvents = events;
        this._syncMessage();
        this._syncStrip();
        this._eventList.destroy_all_children();
        if (!events.length) {
            this._eventList.add_child(label(this._text.nothing, 'vilna-widget-line'));
            return;
        }
        const time = d => GLib.DateTime.new_from_unix_local(Math.floor(d.getTime() / 1000)).format('%H:%M');
        for (const e of events) {
            const box = verticalBox({style_class: 'vilna-widget-event'});
            box.add_child(label(e.summary, 'vilna-widget-event-title'));
            box.add_child(label(e.allDay ? this._text.allDay : `${time(e.start)}–${time(e.end)}`, 'vilna-widget-line'));
            this._eventList.add_child(box);
        }
    }

    _syncBackup() {
        const t = this._text;
        const last = lastBackup(readText(this._backupFile.get_path()));
        this._backupOk = last ? last.ok : null;
        this._syncStrip();
        if (!last) {
            this._backupTitle.text = t.backupNone;
            this._backupLine.text = '';
            this._backupLine.visible = false;
            return;
        }
        this._backupTitle.text = last.ok ? t.backupOk : t.backupFailed;
        const local = s => GLib.DateTime.new_from_unix_local(Math.floor(s));
        const now = GLib.DateTime.new_now_local();
        const [when, value] = backupWhen(last.time, now.to_unix(), now.get_utc_offset() / 1e6,
            s => local(s).format('%H:%M'), s => local(s).format('%-d %B'));
        this._backupLine.text = t.last[when].replace('%s', value);
        this._backupLine.visible = true;
    }

    // The place the person chose, or null: then nothing is asked for.
    currentPlace() {
        return weatherPlace(this._settings.get_value('weather-location').deepUnpack());
    }

    _country() {
        const region = new Gio.Settings({schema_id: 'org.gnome.system.locale'}).get_string('region');
        return homeCountry({
            zone: GLib.TimeZone.new_local().get_identifier(),
            zoneTab: readText('/usr/share/zoneinfo/zone.tab'),
            region,
            lang: GLib.getenv('LANG'),
        });
    }

    // For the headless test.
    get weatherAlerts() {
        return this._alerts;
    }

    async _refreshWeather() {
        if (!this._root || !this._settings.get_boolean('weather'))
            return;
        if (this._weatherTimer)
            GLib.source_remove(this._weatherTimer);
        this._weatherTimer = 0;
        const place = this.currentPlace();
        if (!place) {
            this._showWeather(null, null);
            return;
        }
        let forecast = null;
        let why = '';
        try {
            forecast = parseForecast(await this._fetch(forecastUrl(place, forecastBase(this._settings.get_string('weather-host')))));
            if (!forecast)
                why = 'bad answer';
        } catch (e) {
            if (e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                return;
            console.warn(`Vilna widgets: no forecast: ${e.message}`);
            why = String(e.message ?? e).slice(0, 60);
        }
        if (!this._root)
            return;
        this._showWeather(place, forecast, why);
        const minutes = forecast ? REFRESH_MINUTES : RETRY_MINUTES;
        this._weatherTimer = GLib.timeout_add_seconds(GLib.PRIORITY_LOW, minutes * 60, () => {
            this._weatherTimer = 0;
            this._refreshWeather();
            return GLib.SOURCE_REMOVE;
        });
    }

    async _fetch(url) {
        if (WEATHER_FILE)
            return readText(WEATHER_FILE) ?? '';
        this._network();
        const message = Soup.Message.new('GET', url);
        const bytes = await this._session.send_and_read_async(message, GLib.PRIORITY_LOW, this._cancellable);
        if (message.get_status() !== Soup.Status.OK)
            throw new Error(`HTTP ${message.get_status()}`);
        return new TextDecoder().decode(bytes.get_data());
    }

    // why: what went wrong, shown after the words, so that a person (and
    // whoever helps them) can see it without the log.
    _showWeather(place, forecast, why = '') {
        const t = this._text;
        const scene = place ? weatherScene(forecast) : null;
        this._weatherNow = scene ? {temp: forecast.temp, kind: t.kinds[scene.index], high: forecast.high, low: forecast.low, icon: scene.icon,
            tomorrow: forecast.tomorrow ? {high: forecast.tomorrow.high, low: forecast.tomorrow.low,
                kind: t.kinds[weatherKind(forecast.tomorrow.code, true).index]} : null} : null;
        this._face?.setWeather(this._weatherNow);
        this._syncMessage();
        this._syncStrip();
        this._setSky(scene);
        this._credit.visible = Boolean(scene);
        this._fillCard(scene ? forecast : null);
        if (!place) {
            this._temp.text = '—';
            this._weatherLine.text = t.chooseCity;
            return;
        }
        if (!scene) {
            this._temp.text = '—';
            this._weatherLine.text = `${place.name} · ${t.noWeather}${why ? ` (${why})` : ''}`;
            return;
        }
        this._temp.text = `${forecast.temp}°`;
        const range = forecast.high !== null && forecast.low !== null ? ` · ↑${forecast.high}° ↓${forecast.low}°` : '';
        const wind = scene.kind === 'wind' && forecast.gusts !== null ? ` · ${forecast.gusts} km/h` : '';
        this._weatherLine.text = `${place.name} · ${t.kinds[scene.index]}${wind}${range}`;
        this._weatherIcon.icon_name = scene.icon;
    }

    // The sky behind the card, and text that reads on it; without a
    // forecast the card is plain glass like the others.
    // The values on the front and the days on the back.
    _fillCard(forecast) {
        const card = cardText(languageOf(GLib.get_language_names()));
        const days = forecast ? backDays(forecast.days) : [];
        this._weatherValues.get_child()?.destroy();
        this._weatherDays.get_child()?.destroy();
        if (forecast)
            this._weatherValues.set_child(conditions(forecast, card));
        if (days.length > 1)
            this._weatherDays.set_child(forecastBack(days, card, this._text.kinds));
        else
            this._weatherTurned = false;
        this._expandButton.visible = Boolean(forecast);
        this._syncSide();
    }

    // The card grows or shrinks to its other size; with animations off
    // ease() jumps there.
    _openCard() {
        const card = this._weatherCard;
        if (!this._root || !card.mapped || reducedMotion()) {
            card.remove_all_transitions();
            card.set_height(-1);
            this._syncSide();
            return;
        }
        const from = card.height;
        card.remove_all_transitions();
        card.set_height(-1);
        this._syncSide();
        ensureStyles(card);
        const [, to] = card.get_preferred_height(card.width);
        this._sky.hold(true);
        card.clip_to_allocation = true;
        card.set_height(from);
        card.ease({
            height: to,
            duration: OPEN_MS,
            mode: Clutter.AnimationMode.EASE_OUT_QUINT,
            onStopped: () => {
                card.set_height(-1);
                card.clip_to_allocation = false;
                this._sky?.hold(false);
            },
        });
    }

    // Collapsed: the temperature and its line, as the card was. Expanded:
    // the values too, and the turn to the days.
    _syncSide() {
        if (!this._root)
            return;
        const card = cardText(languageOf(GLib.get_language_names()));
        const open = this._expandButton.visible && this._settings.get_boolean('widgets-weather-expanded');
        const days = open && Boolean(this._weatherDays.get_child());
        const back = days && this._weatherTurned;
        const sides = days ? [this._weatherFront, this._weatherDays] : [];
        const width = this._weatherFaces.get_stage() && this._weatherFaces.width > 0 ? this._weatherFaces.width : -1;
        this._weatherValues.visible = open;
        this._turnButton.visible = days;
        // set_height(-1) first: the side's own size, not the one set before.
        this._weatherFaces.set_height(-1);
        if (sides.length && this._weatherFaces.get_stage()) {
            // A side not shown yet has no style: measured without it, it
            // comes out lower than it will be.
            sides.forEach(ensureStyles);
            this._weatherFaces.set_height(Math.max(...sides.map(side => side.get_preferred_height(width)[1])));
        }
        this._weatherFront.visible = !back;
        this._weatherDays.visible = back;
        // Two buttons leave the licence line too narrow: it takes its own row.
        const creditRow = open ? this._weatherContent : this._weatherFooter;
        if (this._credit.get_parent() !== creditRow) {
            this._credit.get_parent().remove_child(this._credit);
            if (open)
                creditRow.insert_child_below(this._credit, this._weatherFooter);
            else
                creditRow.insert_child_at_index(this._credit, 0);
        }
        // With the line gone from their row, the buttons stay at the right.
        this._expandButton.x_expand = open;
        this._expandButton.x_align = open ? Clutter.ActorAlign.END : Clutter.ActorAlign.FILL;
        // Small beside the licence line; beside «Forecast», like it.
        if (open)
            this._expandButton.remove_style_class_name('vilna-weather-expand');
        else
            this._expandButton.add_style_class_name('vilna-weather-expand');
        this._expandButton.label = open ? card.collapse : card.expand;
        this._turnButton.label = back ? `‹ ${card.back}` : `${card.forecast} ›`;
        this._weatherTitle.text = (back ? card.nextDays : this._text.weather).toUpperCase();
    }

    _setSky(scene) {
        const content = this._weatherContent;
        for (const name of ['vilna-widget-on-sky', 'vilna-sky-ink-dark', 'vilna-sky-ink-light'])
            content.remove_style_class_name(name);
        this._sky.actor.visible = Boolean(scene);
        // The sky itself shows the weather, the sun or moon where the icon was.
        this._weatherIcon.visible = !scene;
        if (!scene)
            return;
        this._sky.show(scene.kind, scene.day, scene.strength);
        content.add_style_class_name('vilna-widget-on-sky');
        content.add_style_class_name(`vilna-sky-ink-${skyColours(scene.kind, scene.day).ink}`);
    }

    // For the headless test.
    get clock() {
        return this._clock;
    }

    get sky() {
        return this._sky;
    }

    _launch(desktopId) {
        const app = Shell.AppSystem.get_default().lookup_app(desktopId);
        if (app)
            app.activate();
        else
            console.warn(`Vilna widgets: ${desktopId} is not installed`);
    }

    _syncLook() {
        if (!this._root?.get_stage())
            return;
        // The panel's padding is in the stylesheet: the cards keep the width.
        this._root.width = widgetWidth(this._settings.get_string('widgets-width')) +
            this._root.get_theme_node().get_horizontal_padding();
        this._sky.actor.opacity = Math.round(255 * skyOpacity(this._settings.get_int('widgets-card-transparency')));
        this._syncTabIcon();
        this._place();
    }

    // Each card in widgets-order, shown when its key is on.
    _arrange() {
        if (!this._cards)
            return;
        cardOrder(this._settings.get_strv('widgets-order')).forEach((id, i) => {
            const actor = this._cards[id];
            this._root.set_child_at_index(actor, i);
            actor.visible = this._settings.get_boolean(CARD_KEYS[id]);
        });
    }

    _openMenu(x, y) {
        if (!this._menu)
            return;
        this._menuAnchor.set_position(Math.round(x), Math.round(y));
        this._menu.open(true);
    }

    _watchSource(source) {
        if (this._sources.has(source) || !isGloxiSource(source?.policy?.id ?? source?.app?.get_id?.()))
            return;
        this._sources.set(source, [
            source.connect('notification-added', (_s, notification) => {
                this._notice = {
                    title: notification.title ?? '',
                    body: notification.body ?? notification.bannerBodyText ?? '',
                    time: new Date(),
                };
                this._syncMessage();
            }),
            source.connect('destroy', () => this._sources?.delete(source)),
        ]);
    }

    // For the headless test.
    get gloxiCard() {
        return this._gloxi ? {message: this._gloxiMessage.text, entry: this._gloxiEntry} : null;
    }

    _syncMessage() {
        if (!this._gloxiMessage)
            return;
        const time = d => GLib.DateTime.new_from_unix_local(Math.floor(d.getTime() / 1000)).format('%H:%M');
        const {text, fromGloxi} = gloxiMessage({
            now: new Date(), notice: this._notice, events: this._todayEvents ?? [], weather: this._weatherNow ?? null,
            time, t: this._text,
        });
        this._gloxiMessage.text = text;
        if (fromGloxi)
            this._gloxiMessage.add_style_class_name('vilna-widget-message-gloxi');
        else
            this._gloxiMessage.remove_style_class_name('vilna-widget-message-gloxi');
    }

    // Enter in the card's field: the side panel takes the question when it
    // is on; else the Gloxi app asks it.
    _askFromCard() {
        const text = this._gloxiEntry.get_text().trim();
        if (!text)
            return;
        this._askText(text);
        this._gloxiEntry.set_text('');
    }

    // A question to the Gloxi side panel, or to the Gloxi app without it.
    _askText(text) {
        let handled = false;
        try {
            handled = Boolean(this._askPanel?.(text));
        } catch (e) {
            console.warn(`Vilna widgets: the Gloxi panel did not take the question: ${e.message}`);
        }
        if (!handled)
            this._ask(text);
        return true;
    }

    _ask(question) {
        const info = Gio.DesktopAppInfo.new(GLOXI);
        if (!info) {
            console.warn('Vilna widgets: Gloxi is not installed');
            return;
        }
        try {
            const [, argv] = GLib.shell_parse_argv(info.get_commandline());
            const command = askArgv(argv, question);
            if (command)
                Gio.Subprocess.new(command, Gio.SubprocessFlags.NONE);
        } catch (e) {
            console.warn(`Vilna widgets: cannot ask Gloxi: ${e.message}`);
        }
    }
}
