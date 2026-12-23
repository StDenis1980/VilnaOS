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
import PangoCairo from 'gi://PangoCairo';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {
    FACE_SIZES, UPRIGHT_WEEKDAY, barHeights, dayNumber, faceName, facePlacement, faceScale, pickPlayer, rangeLine, tomorrowLine, trackLine, trackOf, weatherLine,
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

    // The weather: the icon and the temperature, then the words and tomorrow.
    // column: the icon over the words (big date, glass card); otherwise a row
    // with the words beside the temperature.
    _weatherBlock(L, column) {
        L.icon = new St.Icon({icon_name: 'weather-overcast-symbolic', style_class: 'vilna-face-weathericon'});
        const make = (name, css) => {
            L[name] = label('', css);
            return L[name];
        };
        const temp = make('temp', 'vilna-face-temp');
        const kind = make('kind', 'vilna-face-kind');
        const range = make('range', 'vilna-face-range');
        let box;
        if (column) {
            box = verticalBox({style_class: 'vilna-face-weatherbox'});
            const row = new St.BoxLayout({style_class: 'vilna-face-weatherrow'});
            row.add_child(L.icon);
            row.add_child(temp);
            box.add_child(row);
            box.add_child(kind);
            box.add_child(range);
        } else {
            box = new St.BoxLayout({style_class: 'vilna-face-weatherbox vilna-face-weatherrow'});
            box.add_child(L.icon);
            box.add_child(temp);
            const words = verticalBox({y_align: Clutter.ActorAlign.CENTER});
            words.add_child(kind);
            words.add_child(range);
            box.add_child(words);
        }
        L.weather = box;
        return box;
    }

    _playerBlock(L) {
        const box = verticalBox({style_class: 'vilna-face-player'});
        box.add_child(label('', 'vilna-face-track'));
        L.track = box.get_last_child();
        this._bars = new St.BoxLayout({style_class: 'vilna-face-bars'});
        this._barActors = Array.from({length: BARS}, () => {
            const bar = new St.Widget({style_class: 'vilna-face-bar', y_align: Clutter.ActorAlign.END});
            this._bars.add_child(bar);
            return bar;
        });
        box.add_child(this._bars);
        const buttons = new St.BoxLayout({style_class: 'vilna-face-buttons'});
        for (const [name, icon, method] of [['prev', 'media-skip-backward-symbolic', 'Previous'],
            ['toggle', 'media-playback-start-symbolic', 'PlayPause'], ['next', 'media-skip-forward-symbolic', 'Next']]) {
            const button = new St.Button({style_class: 'vilna-face-button', reactive: true, can_focus: true,
                child: new St.Icon({icon_name: icon, icon_size: 14}), accessible_name: method});
            button.connect('clicked', () => this._call(method));
            L[name] = button;
            buttons.add_child(button);
        }
        box.add_child(buttons);
        this._playerBox = box;
        return box;
    }

    _build(style) {
        this._root = verticalBox({style_class: `vilna-face vilna-face-${style}`, reactive: false});
        this._root.name = 'vilnaFace';
        const L = this._labels = {};
        const make = (name, css, params = {}) => {
            L[name] = label('', css, params);
            return L[name];
        };
        const START = Clutter.ActorAlign.START;
        const CENTER = Clutter.ActorAlign.CENTER;
        const rule = () => new St.Widget({style_class: 'vilna-face-rule'});
        if (style === 'date') {
            // Mock-up A (v3): the number huge behind; month, weekday (flat) and
            // time stand on its lower half; the weather is a row under it.
            const head = new St.Widget({layout_manager: new Clutter.BinLayout()});
            head.add_child(make('number', 'vilna-face-number', {x_align: START}));
            const names = this._names = verticalBox({x_align: START, y_align: Clutter.ActorAlign.END, style_class: 'vilna-face-names'});
            names.add_child(make('month', 'vilna-face-month'));
            names.add_child(make('weekday', 'vilna-face-weekday'));
            names.add_child(make('time', 'vilna-face-time'));
            names.y_align = START;
            names.y_expand = false;
            head.add_child(names);
            this._head = head;
            head.connect('notify::height', () => this._liftNames());
            names.connect('notify::height', () => this._liftNames());
            names.connect('notify::y', () => this._liftNames());
            this._root.add_child(head);
            this._root.add_child(this._weatherBlock(L, false));
            L.weather.connect('notify::x', () => this._liftNames());
            names.connect('notify::x', () => this._liftNames());
        } else if (style === 'glass') {
            // Mock-up B: one matt card; the weekday upright at the right of the number.
            const card = verticalBox({style_class: 'vilna-face-glasscard'});
            const head = new St.Widget({layout_manager: new Clutter.BinLayout()});
            head.add_child(make('number', 'vilna-face-number', {x_align: START}));
            head.add_child(make('weekday', 'vilna-face-weekday', {x_align: Clutter.ActorAlign.END, y_align: Clutter.ActorAlign.END}));
            card.add_child(head);
            this._glassHead = head;
            L.number.connect('notify::height', () => this._shrinkGlassHead());
            L.number.connect('notify::width', () => this._turnWeekday());
            card.add_child(make('month', 'vilna-face-month'));
            card.add_child(make('time', 'vilna-face-time'));
            card.add_child(rule());
            card.add_child(this._weatherBlock(L, true));
            this._glassRule = rule();
            card.add_child(this._glassRule);
            this._root.add_child(card);
        } else if (style === 'contour') {
            // Mock-up C: the day number only as an outline, one digit over the other.
            const row = new St.BoxLayout({style_class: 'vilna-face-contourrow'});
            this._contour = new St.DrawingArea({style_class: 'vilna-face-contour', x_align: START});
            this._contour.connect('repaint', area => this._paintContour(area));
            row.add_child(this._contour);
            const names = verticalBox({y_align: Clutter.ActorAlign.START, style_class: 'vilna-face-names'});
            names.add_child(make('month', 'vilna-face-month'));
            names.add_child(make('weekday', 'vilna-face-weekday'));
            names.add_child(make('time', 'vilna-face-time'));
            row.add_child(names);
            this._root.add_child(row);
            this._root.add_child(this._weatherBlock(L, false));
        } else if (style === 'thin') {
            // Mock-up D: a big thin time, an accent line with the date, the weather in a row.
            this._root.add_child(make('time', 'vilna-face-thintime'));
            const line = new St.BoxLayout({style_class: 'vilna-face-thinline'});
            line.add_child(new St.Widget({style_class: 'vilna-face-accent', y_align: CENTER}));
            const dates = verticalBox({y_align: CENTER});
            dates.add_child(make('dateline', 'vilna-face-dateline'));
            dates.add_child(make('month', 'vilna-face-dateline'));
            line.add_child(dates);
            this._root.add_child(line);
            this._root.add_child(this._weatherBlock(L, false));
        } else if (style === 'tiles') {
            // Mock-up E: separate see-through tiles.
            const row = new St.BoxLayout({style_class: 'vilna-face-tilerow'});
            const dateTile = verticalBox({style_class: 'vilna-face-tile', x_expand: true});
            dateTile.add_child(make('weekday', 'vilna-face-tilelabel'));
            dateTile.add_child(make('number', 'vilna-face-tilenumber'));
            dateTile.add_child(make('month', 'vilna-face-tilelabel'));
            const timeTile = verticalBox({style_class: 'vilna-face-tile', x_expand: true, y_align: CENTER});
            timeTile.add_child(make('time', 'vilna-face-tiletime'));
            timeTile.add_child(new St.Widget({style_class: 'vilna-face-accent'}));
            row.add_child(dateTile);
            row.add_child(timeTile);
            this._root.add_child(row);
            const weatherTile = new St.BoxLayout({style_class: 'vilna-face-tile', x_expand: true});
            weatherTile.add_child(this._weatherBlock(L, false));
            this._weatherTile = weatherTile;
            this._root.add_child(weatherTile);
        } else if (style === 'time') {
            this._root.add_child(make('time', 'vilna-face-bigtime'));
            const line = new St.BoxLayout({style_class: 'vilna-face-line'});
            line.add_child(make('dateline', 'vilna-face-dateline'));
            line.add_child(make('weather', 'vilna-face-weather'));
            this._root.add_child(line);
        } else {
            this._root.add_child(make('time', 'vilna-face-smalltime'));
            this._root.add_child(make('sentence', 'vilna-face-sentence'));
            this._root.add_child(rule());
            this._root.add_child(make('weather', 'vilna-face-weather vilna-face-weather-words'));
        }
        // The player: the title, the bars, the buttons. In the glass card it
        // stays inside, under the second rule; in the tiles it is a tile.
        const player = this._playerBlock(L);
        if (style === 'glass') {
            this._root.get_first_child().add_child(player);
        } else if (style === 'tiles') {
            const tile = verticalBox({style_class: 'vilna-face-tile'});
            tile.add_child(player);
            this._playerTile = tile;
            this._root.add_child(tile);
        } else {
            this._root.add_child(player);
        }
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
        this._head = this._glassHead = null;
        this._names = this._contour = this._glassRule = this._playerTile = this._weatherTile = null;
        this._scale = 0;
        this._weekdayId = 0;
        this._style = 'off';
    }

    _showParts() {
        if (!this._root)
            return;
        this._root.visible = !Main.overview.visible;
        const showPlayer = this._settings.get_boolean('desktop-face-player') && Boolean(this._player);
        this._playerBox.visible = showPlayer;
        if (this._playerTile)
            this._playerTile.visible = showPlayer;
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

    // The styles are sized to the screen (FACE_SIZES are for 1080 px).
    _applyScale(monitor) {
        const L = this._labels;
        const sizes = FACE_SIZES[this._style];
        if (!sizes || !L)
            return;
        const scale = faceScale(monitor.height);
        if (scale !== this._scale) {
            this._scale = scale;
            const px = key => Math.round(sizes[key] * scale);
            for (const key of Object.keys(sizes)) {
                if (key === 'icon')
                    L.icon?.set_icon_size(px('icon'));
                else if (L[key])
                    L[key].set_style(`font-size: ${px(key)}px;`);
            }
            if (L.number && this._style !== 'tiles')
                L.number.set_style(`font-size: ${px('number')}px; letter-spacing: ${-Math.round(8 * scale)}px;`);
            if (UPRIGHT_WEEKDAY.includes(this._style))
                L.weekday.set_style(`font-size: ${px('weekday')}px; letter-spacing: ${Math.round(6 * scale)}px;`);
            if (this._style === 'glass') {
                // The same room under the digits as in the big date: cut it off,
                // make the digits a fifth narrower so that the upright weekday has
                // its own place at the right, and start them at the text's edge.
                L.number.set_pivot_point(0, 0.5);
                L.number.scale_x = 0.8;
                L.number.translation_x = -Math.round(px('number') * 0.032);
                this._shrinkGlassHead();
            }
            if (this._style === 'date') {
                // The number's box has empty room under its digits: lift the names into
                // the digits and the weather up under them.
                this._liftNames();
                L.weather.translation_y = -Math.round(px('number') * 0.25);
                // The digits as high as before, a fifth narrower, squeezed towards the left edge.
                L.number.set_pivot_point(0, 0.5);
                L.number.scale_x = 0.8;
            }
            if (this._contour)
                this._sizeContour(px('digit'));
        }
        // The upright weekday: turned a quarter, and moved so that its turned
        // box sits at the edge it belongs to (left in the big date, right in the glass card).
        if (UPRIGHT_WEEKDAY.includes(this._style)) {
            const wd = L.weekday;
            wd.set_pivot_point(0.5, 0.5);
            wd.rotation_angle_z = -90;
            this._turnWeekday();
            // The text arrives after the first size: shift again when the box changes.
            if (!this._weekdayId)
                this._weekdayId = wd.connect('notify::width', () => this._turnWeekday());
        }
    }

    // Big date: the names stand on the lower part of the number's digits. The
    // number's box has empty room under the digits (about 28 % of its size),
    // so the names are moved down from the top of the box by hand.
    _liftNames() {
        if (!this._names || !this._head || !this._scale)
            return;
        const slack = Math.round(FACE_SIZES.date.number * this._scale * 0.28);
        // names.y is where the layout put it (the turn below does not change it).
        const top = this._head.height - slack - this._names.height;
        this._names.translation_y = Math.round(top - this._names.y);
        // The left edges: the digits start a little inside their box, so the
        // month, the weekday, the time and the weather line up with the digits.
        const scale = this._scale;
        const left = Math.round(FACE_SIZES.date.number * scale * 0.032);
        this._names.translation_x = Math.round(left - this._names.x - FACE_SIZES.date.month * scale * 0.07);
        if (this._labels?.weather)
            this._labels.weather.translation_x = Math.round(left - this._labels.weather.x);
    }

    _shrinkGlassHead() {
        if (!this._glassHead || !this._labels?.number || !this._scale)
            return;
        const [, natural] = this._labels.number.get_preferred_height(-1);
        const slack = Math.round(FACE_SIZES.glass.number * this._scale * 0.26);
        this._glassHead.set_height(Math.max(1, natural - slack));
    }

    _turnWeekday() {
        const wd = this._labels?.weekday;
        if (!wd)
            return;
        const shift = Math.round((wd.width - wd.height) / 2);
        // In the glass card the digits are a fifth narrower than their box, so the
        // weekday moves right by that, to stand next to the digits.
        const gap = this._style === 'glass' ? Math.round(this._labels.number.width * 0.14) : 0;
        wd.translation_x = this._style === 'glass' ? shift + gap : -shift;
        // The word starts at the lower edge of the digits and grows upwards, so a
        // short or a long weekday keeps its start in the same place.
        wd.translation_y = this._style === 'glass' ? -shift : 0;
    }

    // The outlined day number (contour): the area is as big as two digits
    // one over the other need.
    _contourFont(px) {
        const font = this._contour.get_theme_node().get_font().copy();
        font.set_absolute_size(px * Pango.SCALE);
        return font;
    }

    _sizeContour(px) {
        try {
            const layout = this._contour.create_pango_layout('0');
            layout.set_font_description(this._contourFont(px));
            const [ink] = layout.get_pixel_extents();
            const gap = Math.round(px * 0.06);
            this._contourGeometry = {px, w: ink.width + 8, h: ink.height, gap};
            this._contour.set_size(ink.width + 8, ink.height * 2 + gap + 8);
        } catch (e) {
            console.warn(`Vilna face: cannot size the outline: ${e.message}`);
        }
    }

    _paintContour(area) {
        const g = this._contourGeometry;
        if (!g || !this._digits)
            return;
        const cr = area.get_context();
        try {
            const ink = area.get_theme_node().get_foreground_color();
            cr.setSourceRGBA(ink.red / 255, ink.green / 255, ink.blue / 255, ink.alpha / 255);
            cr.setLineWidth(Math.max(1.5, g.px / 120));
            cr.setLineJoin(0);
            [...this._digits].forEach((digit, i) => {
                const layout = PangoCairo.create_layout(cr);
                layout.set_font_description(this._contourFont(g.px));
                layout.set_text(digit, -1);
                const [extents] = layout.get_pixel_extents();
                cr.moveTo(4 - extents.x, 4 + i * (g.h + g.gap) - extents.y);
                PangoCairo.layout_path(cr, layout);
                cr.stroke();
            });
        } catch (e) {
            console.warn(`Vilna face: cannot draw the outline: ${e.message}`);
        }
        cr.$dispose();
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
        this._digits = dayNumber(now.get_day_of_month());
        if (L.number)
            L.number.text = this._digits;
        this._contour?.queue_repaint();
        if (L.month)
            L.month.text = this._month(now, false).toUpperCase();
        if (L.weekday)
            L.weekday.text = this._style === 'contour' ? weekday : weekday.toUpperCase();
        if (L.time)
            L.time.text = time;
        if (L.dateline) {
            // «Time at the bottom» has the whole date in one line, «thin clock» the month apart.
            L.dateline.text = (this._style === 'thin'
                ? `${weekday} · ${this._digits}`
                : `${weekday} · ${now.get_day_of_month()} ${this._month(now, true)}`).toUpperCase();
        }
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
            // «Tiles»: without the weather its tile goes too.
            if (this._weatherTile)
                this._weatherTile.visible = L.weather.visible;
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
