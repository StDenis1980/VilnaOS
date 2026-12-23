// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The "Комп'ютер" card of the desktop widgets (docs/design/desktop,
// mock-up A of 9 December 2026): a row for each indicator the person
// left on — processor, memory, disk, network, graphics, NPU, battery — with
// its value and a line for the last minute. Everything comes from /proc and
// /sys (lib/hwStats.js), nothing is run and nothing leaves the computer.
//
// It reads once a second, twice as rarely on battery, and only while the
// card is on the screen (the panel hidden, the card off or the screen
// locked: no reading at all). A row whose number the computer does not give
// says so instead of drawing a flat line; a problem is marked with "!" and
// words in a strip on top that asks Gloxi when clicked.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';

import {History, HwSampler, INDICATORS, attention, pickMonitor} from './lib/hwStats.js';
import {attentionText, hwText, rowsFor} from './lib/hwText.js';
import {ACCENT} from './lib/widgetLook.js';
import {verticalBox} from './vbox.js';

const SPARK_W = 64; // narrower, so the line under a name wraps less
const SPARK_H = 16;
const FAST_MS = 1000;
const SLOW_MS = 2000;
// Below these a line that scales itself would show noise as a mountain.
const FLOOR = {disk: 256 * 1024, net: 256 * 1024, gpu: 100};

const decoder = new TextDecoder();

export const hwEnv = {
    read(path) {
        try {
            const [ok, bytes] = GLib.file_get_contents(path);
            return ok ? decoder.decode(bytes) : null;
        } catch {
            return null;
        }
    },
    list(path) {
        const names = [];
        try {
            const dir = Gio.File.new_for_path(path).enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
            let info;
            while ((info = dir.next_file(null)))
                names.push(info.get_name());
            dir.close(null);
        } catch {
            // No such directory: no such hardware.
        }
        return names;
    },
    fsInfo(path) {
        try {
            const info = Gio.File.new_for_path(path).query_filesystem_info('filesystem::size,filesystem::free', null);
            return {size: info.get_attribute_uint64('filesystem::size'), free: info.get_attribute_uint64('filesystem::free')};
        } catch {
            return null;
        }
    },
};

// What each row draws: a percentage (fixed 0–100) or a speed (scales itself).
function seriesValue(id, row, sample) {
    switch (id) {
    case 'cpu': case 'npu': case 'battery':
        return row.fraction === null ? null : row.fraction * 100;
    case 'mem':
        return row.fraction * 100;
    case 'disk':
        return sample.disk?.readBps == null ? null : sample.disk.readBps + sample.disk.writeBps;
    case 'net':
        return sample.net?.rxBps == null ? null : sample.net.rxBps + (sample.net.txBps ?? 0);
    case 'gpu':
        return sample.gpu?.percent ?? sample.gpu?.freqMhz ?? null;
    default:
        return null;
    }
}

const FIXED = new Set(['cpu', 'mem', 'npu', 'battery']);

export class HwCard {
    // settings: the extension's; ask(text): hands a question to Gloxi, true
    // when it did; dir: the extension's directory (the icons); launch(id):
    // opens an installed app by its desktop id (the full monitor).
    constructor(settings, ask, dir, launch = null, languageNames = GLib.get_language_names()) {
        this._settings = settings;
        this._ask = ask;
        this._launch = launch;
        this._dir = dir;
        this._t = hwText(languageNames);
        this._sampler = new HwSampler(hwEnv, this._enabled());
        this._history = new Map();
        this._rows = new Map();
        this._timer = 0;
        this._problems = [];

        this.actor = verticalBox({style_class: 'vilna-widget vilna-hw', x_expand: true});
        this.actor.name = 'vilnaHardwareWidget';
        // The title, and on its right a button for the full monitor when one
        // is installed (Resources, Mission Center or System Monitor).
        const head = new St.BoxLayout({x_expand: true});
        head.add_child(new St.Label({text: this._t.title.toUpperCase(), style_class: 'vilna-widget-title', x_expand: true}));
        this._open = new St.Button({
            label: `${this._t.openApp} ↗`, style_class: 'vilna-hw-open', can_focus: true, visible: false,
        });
        this._open.accessible_name = this._t.openApp;
        this._open.connect('clicked', () => this._monitor && this._launch?.(this._monitor));
        head.add_child(this._open);
        this.actor.add_child(head);
        this._monitor = null;

        // "Attention": a strip that is there only when something is wrong.
        this._strip = new St.Button({
            style_class: 'vilna-hw-attention', x_expand: true, visible: false, can_focus: true, reactive: true,
        });
        this._stripLabel = new St.Label({style_class: 'vilna-hw-attention-text'});
        this._stripLabel.clutter_text.set({line_wrap: true, ellipsize: Pango.EllipsizeMode.NONE});
        const stripBox = verticalBox({x_expand: true});
        stripBox.add_child(this._stripLabel);
        stripBox.add_child(new St.Label({text: this._t.askGloxi, style_class: 'vilna-hw-attention-ask'}));
        this._strip.set_child(stripBox);
        this._strip.connect('clicked', () => this._ask?.(this._t.askText));
        this.actor.add_child(this._strip);

        this._list = verticalBox({x_expand: true, style_class: 'vilna-hw-list'});
        this.actor.add_child(this._list);

        this._ids = INDICATORS.map(id => this._settings.connect(`changed::hw-${id}`, () => this._indicatorsChanged()));
        this._mappedId = this.actor.connect('notify::mapped', () => this._sync());
        this.actor.connect('style-changed', () => this._rows.forEach(r => r.spark.queue_repaint()));
        this._sync();
    }

    destroy() {
        this._ids.forEach(id => this._settings.disconnect(id));
        this._ids = [];
        this._stop();
        this.actor.destroy();
    }

    // For the headless test.
    get rows() {
        return [...this._rows.keys()];
    }

    get problems() {
        return this._problems;
    }

    _enabled() {
        return INDICATORS.filter(id => this._settings.get_boolean(`hw-${id}`));
    }

    _indicatorsChanged() {
        this._sampler.setEnabled(this._enabled());
        this._history.clear();
        if (this.actor.mapped)
            this._tick(false);
    }

    _sync() {
        if (this.actor.mapped)
            this._findMonitor();
        if (this.actor.mapped && !this._timer) {
            this._sampler.reset();
            this._tick();
        } else if (!this.actor.mapped) {
            this._stop();
        }
    }

    // Looked for whenever the card appears, so an app installed meanwhile counts.
    _findMonitor() {
        this._monitor = this._launch ? pickMonitor(id => Gio.DesktopAppInfo.new(id) !== null) : null;
        this._open.visible = this._monitor !== null;
    }

    get monitor() {
        return this._monitor;
    }

    _stop() {
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
    }

    _tick(rearm = true) {
        if (!this.actor.mapped && rearm) {
            this._timer = 0;
            return GLib.SOURCE_REMOVE;
        }
        const sample = this._sampler.sample(GLib.get_monotonic_time() / 1000);
        this._show(sample);
        if (!rearm)
            return GLib.SOURCE_REMOVE;
        const slow = sample.battery?.status === 'discharging';
        this._stop();
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, slow ? SLOW_MS : FAST_MS, () => this._tick());
        return GLib.SOURCE_REMOVE;
    }

    _show(sample) {
        const on = this._enabled();
        this._problems = attention(sample, undefined, this._problems.some(a => a.kind === 'too_hot'));
        const rows = rowsFor(sample, this._t, on, this._problems);
        const words = attentionText(this._problems, this._t);
        this._strip.visible = words !== '';
        this._stripLabel.text = words === '' ? '' : `⚠ ${this._t.attention}: ${words}`;
        this._strip.accessible_name = words === '' ? '' : `${this._t.attention}: ${words}. ${this._t.askGloxi}`;

        const seen = new Set();
        rows.forEach((row, index) => {
            seen.add(row.id);
            let r = this._rows.get(row.id);
            if (!r) {
                r = this._makeRow(row.id);
                this._rows.set(row.id, r);
            }
            this._list.set_child_at_index(r.actor, index);
            r.name.text = row.level === 'warn' ? `${row.name} !` : row.name;
            r.value.text = row.value;
            r.sub.text = row.sub;
            r.sub.visible = row.sub !== '';
            r.actor.accessible_name = `${row.name}: ${row.value}${row.sub ? `, ${row.sub}` : ''}${row.level === 'warn' ? `, ${this._t.attention}` : ''}`;
            r.warn = row.level === 'warn';
            let h = this._history.get(row.id);
            if (!h) {
                h = new History();
                this._history.set(row.id, h);
            }
            h.push(seriesValue(row.id, row, sample));
            r.spark.queue_repaint();
        });
        for (const [id, r] of this._rows) {
            if (!seen.has(id)) {
                r.actor.destroy();
                this._rows.delete(id);
                this._history.delete(id);
            }
        }
    }

    _makeRow(id) {
        const actor = new St.BoxLayout({style_class: 'vilna-hw-row', x_expand: true, reactive: false});
        const file = this._dir?.get_child('icons').get_child(`vilna-hw-${id === 'mem' ? 'memory' : id}-symbolic.svg`);
        const icon = new St.Icon({
            gicon: file ? new Gio.FileIcon({file}) : null,
            style_class: 'vilna-hw-icon', y_align: Clutter.ActorAlign.CENTER,
        });
        const names = verticalBox({x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        const name = new St.Label({style_class: 'vilna-hw-name'});
        const sub = new St.Label({style_class: 'vilna-widget-line vilna-hw-sub'});
        names.add_child(name);
        names.add_child(sub);
        // The value is never cut ("6,9 GB of 15,7 GB"): the line under the name
        // wraps instead and the name column takes what is left.
        sub.clutter_text.set({line_wrap: true, line_wrap_mode: Pango.WrapMode.WORD_CHAR, ellipsize: Pango.EllipsizeMode.NONE});
        const value = new St.Label({style_class: 'vilna-hw-value', y_align: Clutter.ActorAlign.CENTER});
        value.clutter_text.set({ellipsize: Pango.EllipsizeMode.NONE});
        const spark = new St.DrawingArea({style_class: 'vilna-hw-spark', width: SPARK_W, height: SPARK_H, y_align: Clutter.ActorAlign.CENTER});
        const r = {actor, name, sub, value, spark, warn: false};
        spark.connect('repaint', area => this._paint(area, id, r));
        for (const child of [icon, names, value, spark])
            actor.add_child(child);
        this._list.add_child(actor);
        return r;
    }

    // The last minute as a filled line. A speed scales itself to the highest
    // value of the minute, but never below FLOOR; nothing is drawn for the
    // moments the computer gave no number.
    _paint(area, id, r) {
        const [width, height] = area.get_surface_size();
        const values = this._history.get(id)?.values ?? [];
        const cr = area.get_context();
        const ink = area.get_theme_node().get_foreground_color();
        const max = FIXED.has(id) ? 100 : Math.max(FLOOR[id] ?? 1, ...values.filter(v => v !== null));
        const step = values.length > 1 ? width / (60 - 1) : 0;
        const x0 = width - (values.length - 1) * step;
        const point = (v, i) => [x0 + i * step, height - 1 - (Math.min(v, max) / max) * (height - 2)];
        const [ar, ag, ab] = ACCENT;
        const colour = (a) => r.warn ? cr.setSourceRGBA(0.78, 0.48, 0, a) : cr.setSourceRGBA(ar / 255, ag / 255, ab / 255, a);
        // Without a number for this row, a dotted base line: "no reading".
        if (!values.some(v => v !== null)) {
            cr.setSourceRGBA(ink.red / 255, ink.green / 255, ink.blue / 255, 0.4);
            cr.setLineWidth(1);
            cr.setDash([2, 3], 0);
            cr.moveTo(0, height - 1);
            cr.lineTo(width, height - 1);
            cr.stroke();
            cr.$dispose();
            return;
        }
        let run = [];
        const flush = () => {
            if (run.length > 1) {
                colour(0.2);
                cr.moveTo(run[0][0], height);
                run.forEach(([x, y]) => cr.lineTo(x, y));
                cr.lineTo(run.at(-1)[0], height);
                cr.closePath();
                cr.fill();
                colour(1);
                cr.setLineWidth(1.4);
                cr.moveTo(...run[0]);
                run.slice(1).forEach(([x, y]) => cr.lineTo(x, y));
                cr.stroke();
            }
            run = [];
        };
        values.forEach((v, i) => {
            if (v === null)
                flush();
            else
                run.push(point(v, i));
        });
        flush();
        cr.$dispose();
    }
}
