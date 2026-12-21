// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The face of the desktop: the date, time, weather and the music
// player drawn as text on the wallpaper, with no cards. It lives in the
// group of the wallpapers, so every window covers it; it replaces the
// panel of cards while a style is chosen (widgets.js hides the panel).
// lib/wallpaperFace.js has the logic and the three styles.
//
// Nothing goes to the network. The player is any MPRIS player on the
// session bus (Spotify, Rhythmbox, a browser, …); only the title and the
// artist are read, and the buttons ask it to play, pause or skip. The
// equalizer bars move while a track plays, for the look: they do not
// follow the sound.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {
    DATE_SIZES, barHeights, dayNumber, faceName, facePlacement, faceScale, pickPlayer, rangeLine, tomorrowLine, trackLine, trackOf, weatherLine,
} from './lib/wallpaperFace.js';
import {verticalBox} from './vbox.js';

const MPRIS = 'org.mpris.MediaPlayer2.';
const MPRIS_PATH = '/org/mpris/MediaPlayer2';
const PLAYER_IFACE = 'org.mpris.MediaPlayer2.Player';
const BARS = 28;
const BAR_STEP_MS = 160;
const POLL_SECONDS = 4;

// Never cut with «…»: a long month (DECEMBRIE) takes the room it needs.
function label(text, style, params = {}) {
    const actor = new St.Label({text, style_class: style, ...params});
    actor.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    return actor;
}

export class WallpaperFace {
    // settings: the extension's; text: widgetText(); the date and time
    // come from tick(), the weather from setWeather().
    constructor(settings, text) {
        this._settings = settings;
        this._t = text;
        this._weather = null;
        this._player = null;
        this._step = 0;
        this._root = null;
        this._style = 'off';
        this._allowed = false;
    }

    enable() {
        this._ids = ['desktop-face', 'desktop-face-weather', 'desktop-face-player']
            .map(key => this._settings.connect(`changed::${key}`, () => this._sync()));
        this._monitorsId = Main.layoutManager.connect('monitors-changed', () => this._place());
        this._sync();
    }

    disable() {
        for (const id of this._ids ?? [])
            this._settings.disconnect(id);
        this._ids = [];
        if (this._monitorsId)
            Main.layoutManager.disconnect(this._monitorsId);
        this._monitorsId = 0;
        this._destroy();
    }

    // Whether a style is drawn (widgets.js hides the cards for it).
    get active() {
        return this._allowed && faceName(this._settings.get_string('desktop-face')) !== 'off';
    }

    // Only while the widgets are on.
    setAllowed(allowed) {
        this._allowed = allowed;
        this._sync();
    }

    // For the headless test.
    get root() {
        return this._root;
    }

    get labels() {
        return this._labels;
    }

    get style() {
        return this._style;
    }

    set visible(value) {
        if (this._root)
            this._root.visible = value;
    }

    setWeather(weather) {
        this._weather = weather;
        this._fill();
    }

    // Called every minute (and when the 12/24-hour setting changes).
    tick(twelve) {
        this._twelve = twelve;
        this._fill();
    }

    _sync() {
        const style = this._allowed ? faceName(this._settings.get_string('desktop-face')) : 'off';
        if (style !== this._style || (style !== 'off' && !this._root)) {
            this._destroy();
            this._style = style;
            if (style !== 'off')
                this._build(style);
        }
        if (this._root) {
            this._showParts();
            this._fill();
            this._watchPlayers();
        }
    }

    _build(style) {
        this._root = verticalBox({style_class: `vilna-face vilna-face-${style}`, reactive: false});
        this._root.name = 'vilnaFace';
        const L = this._labels = {};
        const make = (name, css, params = {}) => {
            L[name] = label('', css, params);
            return L[name];
        };
        if (style === 'date') {
            const head = new St.Widget({layout_manager: new Clutter.BinLayout()});
            head.add_child(make('number', 'vilna-face-number', {x_align: Clutter.ActorAlign.START}));
            // The weekday stands upright along the left edge (mock-up A).
            head.add_child(make('weekday', 'vilna-face-weekday', {x_align: Clutter.ActorAlign.START,
                y_align: Clutter.ActorAlign.CENTER}));
            const names = verticalBox({x_align: Clutter.ActorAlign.START, y_align: Clutter.ActorAlign.CENTER,
                style_class: 'vilna-face-names'});
            this._names = names;
            names.add_child(make('month', 'vilna-face-month'));
            names.add_child(make('time', 'vilna-face-time'));
            // The weather: the icon and the big temperature, then words and the range.
            const weather = verticalBox({style_class: 'vilna-face-weatherbox'});
            const row = new St.BoxLayout({style_class: 'vilna-face-weatherrow'});
            L.icon = new St.Icon({icon_name: 'weather-overcast-symbolic', style_class: 'vilna-face-weathericon'});
            row.add_child(L.icon);
            row.add_child(make('temp', 'vilna-face-temp'));
            weather.add_child(row);
            weather.add_child(make('kind', 'vilna-face-kind'));
            weather.add_child(make('range', 'vilna-face-range'));
            L.weather = weather;
            names.add_child(weather);
            head.add_child(names);
            this._root.add_child(head);
        } else if (style === 'time') {
            this._root.add_child(make('time', 'vilna-face-bigtime'));
            const line = new St.BoxLayout({style_class: 'vilna-face-line'});
            line.add_child(make('dateline', 'vilna-face-dateline'));
            line.add_child(make('weather', 'vilna-face-weather'));
            this._root.add_child(line);
        } else {
            this._root.add_child(make('time', 'vilna-face-smalltime'));
            this._root.add_child(make('sentence', 'vilna-face-sentence'));
            this._root.add_child(new St.Widget({style_class: 'vilna-face-rule'}));
            this._root.add_child(make('weather', 'vilna-face-weather vilna-face-weather-words'));
        }
        // The player: the title, the bars, the buttons.
        this._playerBox = verticalBox({style_class: 'vilna-face-player'});
        this._playerBox.add_child(make('track', 'vilna-face-track'));
        this._bars = new St.BoxLayout({style_class: 'vilna-face-bars'});
        this._barActors = Array.from({length: BARS}, () => {
            const bar = new St.Widget({style_class: 'vilna-face-bar', y_align: Clutter.ActorAlign.END});
            this._bars.add_child(bar);
            return bar;
        });
        this._playerBox.add_child(this._bars);
        const buttons = new St.BoxLayout({style_class: 'vilna-face-buttons'});
        for (const [name, icon, method] of [['prev', 'media-skip-backward-symbolic', 'Previous'],
            ['toggle', 'media-playback-start-symbolic', 'PlayPause'], ['next', 'media-skip-forward-symbolic', 'Next']]) {
            const button = new St.Button({style_class: 'vilna-face-button', reactive: true, can_focus: true,
                child: new St.Icon({icon_name: icon, icon_size: 14}), accessible_name: method});
            button.connect('clicked', () => this._call(method));
            L[name] = button;
            buttons.add_child(button);
        }
        this._playerBox.add_child(buttons);
        this._root.add_child(this._playerBox);
        Main.layoutManager._backgroundGroup.add_child(this._root);
        this._overviewIds = [
            Main.overview.connect('showing', () => this._showParts()),
            Main.overview.connect('hidden', () => this._showParts()),
        ];
        this._rootSizeId = this._root.connect('notify::allocation', () => this._place());
    }

    _destroy() {
        this._stopPolling();
        if (this._overviewIds) {
            this._overviewIds.forEach(id => Main.overview.disconnect(id));
            this._overviewIds = null;
        }
        if (this._root) {
            this._root.disconnect(this._rootSizeId);
            this._root.destroy();
        }
        this._root = this._labels = this._playerBox = this._bars = this._barActors = null;
        this._style = 'off';
    }

    _showParts() {
        if (!this._root)
            return;
        this._root.visible = !Main.overview.visible;
        this._playerBox.visible = this._settings.get_boolean('desktop-face-player') && Boolean(this._player);
        if (this._labels.weather && !this._labels.temp)
            this._labels.weather.visible = this._settings.get_boolean('desktop-face-weather');
        this._place();
    }

    _place() {
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor || !this._root)
            return;
        this._applyScale(monitor);
        const {x, y} = facePlacement(this._style, monitor, this._root.height);
        this._root.set_position(Math.round(x), Math.round(y));
        // New monitors bring new wallpapers; stay above them.
        this._root.get_parent()?.set_child_above_sibling(this._root, null);
    }

    // The big date is sized to the screen (DATE_SIZES are for 1080 px).
    _applyScale(monitor) {
        const L = this._labels;
        if (this._style !== 'date' || !L?.number)
            return;
        const scale = faceScale(monitor.height);
        if (scale !== this._scale) {
            this._scale = scale;
            const px = key => Math.round(DATE_SIZES[key] * scale);
            L.number.set_style(`font-size: ${px('number')}px; letter-spacing: ${-Math.round(8 * scale)}px;`);
            L.month.set_style(`font-size: ${px('month')}px;`);
            L.weekday.set_style(`font-size: ${px('weekday')}px; letter-spacing: ${Math.round(6 * scale)}px;`);
            L.time.set_style(`font-size: ${px('time')}px;`);
            L.temp.set_style(`font-size: ${px('temp')}px;`);
            L.kind.set_style(`font-size: ${px('kind')}px;`);
            L.range.set_style(`font-size: ${px('range')}px;`);
            L.icon.set_icon_size(px('icon'));
            L.track.set_style(`font-size: ${px('track')}px;`);
            this._names.set_style(`padding: 0 0 0 ${Math.round(DATE_SIZES.weekday * scale * 2.4)}px;`);
        }
        // The upright weekday: turned a quarter, and moved so that its
        // turned box starts at the left edge.
        const wd = L.weekday;
        wd.set_pivot_point(0.5, 0.5);
        wd.rotation_angle_z = -90;
        wd.translation_x = -Math.round((wd.width - wd.height) / 2);
    }

    // "%B" is the form the locale uses after a day number (the genitive in
    // Ukrainian and Polish), "%OB" the one on its own.
    _month(now, withDay) {
        const standalone = now.format('%OB');
        const plain = now.format('%B');
        return withDay || standalone.includes('OB') ? plain : standalone;
    }

    _fill() {
        if (!this._root)
            return;
        const L = this._labels;
        const now = GLib.DateTime.new_now_local();
        const time = now.format(this._twelve ? '%-l:%M' : '%H:%M');
        const weekday = now.format('%A');
        if (L.number)
            L.number.text = dayNumber(now.get_day_of_month());
        if (L.month)
            L.month.text = this._month(now, false).toUpperCase();
        if (L.weekday)
            L.weekday.text = weekday.toUpperCase();
        if (L.time)
            L.time.text = time;
        if (L.dateline)
            L.dateline.text = `${weekday} · ${now.get_day_of_month()} ${this._month(now, true)}`.toUpperCase();
        if (L.sentence) {
            const day = weekday.charAt(0).toLocaleUpperCase() + weekday.slice(1);
            L.sentence.text = `${day},\n${now.get_day_of_month()} ${this._month(now, true)}`;
        }
        if (L.temp) {
            const w = this._weather;
            L.temp.text = w && Number.isFinite(w.temp) ? `${w.temp}°` : '';
            L.kind.text = w?.kind ?? '';
            L.range.text = tomorrowLine(w, this._t.tomorrow) ?? rangeLine(w) ?? '';
            if (w?.icon)
                L.icon.icon_name = w.icon;
            L.weather.visible = Boolean(w) && this._settings.get_boolean('desktop-face-weather');
        } else if (L.weather) {
            L.weather.text = weatherLine(this._weather, {range: this._style === 'sentence'}) ?? '';
        }
        if (L.track)
            L.track.text = trackLine(this._player) ?? '';
        if (L.toggle) {
            L.toggle.child.icon_name = this._player?.status === 'Playing'
                ? 'media-playback-pause-symbolic' : 'media-playback-start-symbolic';
        }
        this._showParts();
    }

    // MPRIS players: found by their names on the session bus; read again
    // every few seconds while a style is chosen and the player is on.
    _watchPlayers() {
        this._stopPolling();
        if (!this._settings.get_boolean('desktop-face-player') || !this._root) {
            this._player = null;
            this._fill();
            return;
        }
        this._cancellable = new Gio.Cancellable();
        this._poll();
        this._pollTimer = GLib.timeout_add_seconds(GLib.PRIORITY_LOW, POLL_SECONDS, () => {
            this._poll();
            return GLib.SOURCE_CONTINUE;
        });
        this._barTimer = GLib.timeout_add(GLib.PRIORITY_LOW, BAR_STEP_MS, () => {
            this._animate();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _stopPolling() {
        this._cancellable?.cancel();
        this._cancellable = null;
        for (const key of ['_pollTimer', '_barTimer']) {
            if (this[key])
                GLib.source_remove(this[key]);
            this[key] = 0;
        }
    }

    _animate() {
        if (!this._barActors || !this._root?.visible || !this._playerBox?.visible)
            return;
        const playing = this._player?.status === 'Playing';
        if (!playing && this._rested)
            return;
        this._rested = !playing;
        this._step++;
        const heights = barHeights(BARS, this._step, playing);
        this._barActors.forEach((bar, i) => bar.set_height(Math.round(heights[i] * 26)));
    }

    async _poll() {
        const cancellable = this._cancellable;
        if (!cancellable)
            return;
        try {
            const bus = Gio.DBus.session;
            const names = (await this._call0(bus, 'org.freedesktop.DBus', '/org/freedesktop/DBus',
                'org.freedesktop.DBus', 'ListNames', null, cancellable)).deepUnpack()[0]
                .filter(n => n.startsWith(MPRIS));
            const players = [];
            for (const name of names) {
                const reply = await this._call0(bus, name, MPRIS_PATH, 'org.freedesktop.DBus.Properties', 'GetAll',
                    new GLib.Variant('(s)', [PLAYER_IFACE]), cancellable);
                const props = reply.recursiveUnpack()[0];
                players.push({name, status: props.PlaybackStatus, ...trackOf(props.Metadata)});
            }
            if (cancellable.is_cancelled())
                return;
            this._player = pickPlayer(players);
            this._fill();
        } catch (e) {
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.warn(`Vilna face: cannot read the players: ${e.message}`);
        }
    }

    _call0(bus, name, path, iface, method, args, cancellable) {
        return new Promise((resolve, reject) => {
            bus.call(name, path, iface, method, args, null, Gio.DBusCallFlags.NONE, 2000, cancellable, (_c, res) => {
                try {
                    resolve(bus.call_finish(res));
                } catch (e) {
                    reject(e);
                }
            });
        });
    }

    _call(method) {
        if (!this._player)
            return;
        Gio.DBus.session.call(this._player.name, MPRIS_PATH, PLAYER_IFACE, method, null, null,
            Gio.DBusCallFlags.NONE, 2000, null, (bus, res) => {
                try {
                    bus.call_finish(res);
                } catch (e) {
                    console.warn(`Vilna face: ${method}: ${e.message}`);
                }
            });
        // The state changes a moment later.
        GLib.timeout_add(GLib.PRIORITY_DEFAULT, 400, () => {
            this._poll();
            return GLib.SOURCE_REMOVE;
        });
    }
}
