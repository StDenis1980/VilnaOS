// SPDX-License-Identifier: GPL-3.0-or-later
//
// (і) Keeps the dock's icons readable when the wallpaper changes. It reads
// the wallpaper of the light or dark style (org.gnome.desktop.background),
// shrinks it, takes the pixels where the dock stands and asks
// lib/dockContrast.js whether the icons keep 3:1 against them through the
// glass. If not, dock-transparency is lowered (more glass, by up to 40
// points) so that the slider on the Dock page shows what the dock really is,
// and if that is not enough dockLook.js gets a halo for the icons. What the
// person chose is kept in dock-transparency-wish; the last value written
// here in dock-transparency-auto, so that a change of the slider by the
// person (any other value) is told from ours and becomes the new wish. It looks again when the wallpaper, the style, the dock's place or
// icon size, or the transparency changes. The picture never leaves this
// process and is not stored; a wallpaper it cannot read changes nothing.
//
// (load_contents_finish gives [ok, bytes, etag] in GJS.)
// Approximation: the picture is placed as "zoom" (GNOME's default) on the
// primary monitor, whatever picture-options says; a slideshow is judged by
// its first picture.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GdkPixbuf from 'gi://GdkPixbuf';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {
    bandInImage, contrastPlan, dockBand, effectiveTransparency, firstFileOfXml, sampleBand, visibleRegion,
} from './lib/dockContrast.js';
import {schemeClass} from './lib/colorScheme.js';

const DOCK_SCHEMA = 'org.gnome.shell.extensions.dash-to-dock';
// Long edge of the shrunken picture: a bottom dock is ~70 px of 1080, so
// this still leaves it a dozen rows.
const THUMB = 480;
const DEBOUNCE_MS = 400;

export class DockContrast {
    // onPlan({halo}): called when what the stylesheet needs changes.
    constructor(settings, onPlan) {
        this._settings = settings;
        this._onPlan = onPlan;
        this._background = null;
        this._interface = null;
        this._dock = null;
        this._ids = [];
        this._timeout = 0;
        this._generation = 0;
        this._cancellable = null;
        this._plan = {halo: false};
        this._writing = false;
    }

    enable() {
        this._background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
        this._interface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        const source = Gio.SettingsSchemaSource.get_default();
        this._dock = source?.lookup(DOCK_SCHEMA, true) ? new Gio.Settings({schema_id: DOCK_SCHEMA}) : null;
        const watch = (obj, keys) => {
            for (const key of keys)
                this._ids.push([obj, obj.connect(`changed::${key}`, () => this._schedule())]);
        };
        watch(this._background, ['picture-uri', 'picture-uri-dark', 'picture-options']);
        watch(this._interface, ['color-scheme']);
        watch(this._settings, ['dock-auto-contrast']);
        this._ids.push([this._settings, this._settings.connect('changed::dock-transparency', () => this._onTransparency())]);
        this._adoptWish();
        if (this._dock)
            watch(this._dock, ['dock-position', 'dash-max-icon-size']);
        // The primary monitor's size changes the band and the crop.
        this._ids.push([Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => this._schedule())]);
        this._schedule();
    }

    disable() {
        for (const [obj, id] of this._ids)
            obj.disconnect(id);
        this._ids = [];
        if (this._timeout)
            GLib.source_remove(this._timeout);
        this._timeout = 0;
        this._generation++;
        this._cancellable?.cancel();
        this._cancellable = null;
        this._background = this._interface = this._dock = null;
    }

    // The person's wish: kept while we have not touched the slider, and
    // taken from the slider when it is not where we last put it (the person
    // moved it, here or while the Shell was not running).
    _adoptWish() {
        const now = this._settings.get_int('dock-transparency');
        const auto = this._settings.get_int('dock-transparency-auto');
        if (this._settings.get_int('dock-transparency-wish') < 0 || (auto >= 0 && now !== auto))
            this._settings.set_int('dock-transparency-wish', now);
    }

    _onTransparency() {
        if (this._writing)
            return; // our own write (the signal comes back at once)
        const now = this._settings.get_int('dock-transparency');
        if (now === this._settings.get_int('dock-transparency-auto'))
            return;
        this._settings.set_int('dock-transparency-wish', now);
        this._settings.set_int('dock-transparency-auto', -1);
        this._schedule();
    }

    // Puts dock-transparency where the plan says; the wish stays.
    _apply(boost) {
        const wish = this._settings.get_int('dock-transparency-wish');
        const target = boost > 0 ? effectiveTransparency(wish, boost) : wish;
        if (boost === 0 && this._settings.get_int('dock-transparency-auto') < 0)
            return; // never touched: nothing to give back
        this._writing = true;
        try {
            this._settings.set_int('dock-transparency-auto', boost > 0 ? target : -1);
            if (this._settings.get_int('dock-transparency') !== target)
                this._settings.set_int('dock-transparency', target);
        } finally {
            this._writing = false;
        }
    }

    _schedule() {
        if (this._timeout)
            GLib.source_remove(this._timeout);
        this._timeout = GLib.timeout_add(GLib.PRIORITY_DEFAULT, DEBOUNCE_MS, () => {
            this._timeout = 0;
            this._update().catch(e => logError(e, 'Vilna: dock contrast check failed'));
            return GLib.SOURCE_REMOVE;
        });
    }

    _publish(plan) {
        if (plan.halo === this._plan.halo)
            return;
        this._plan = plan;
        this._onPlan(plan);
    }

    _release() {
        this._apply(0);
        this._publish({halo: false});
    }

    async _update() {
        const generation = ++this._generation;
        this._cancellable?.cancel();
        if (!this._settings.get_boolean('dock-auto-contrast')) {
            this._release();
            return;
        }
        const scheme = schemeClass(this._interface.get_string('color-scheme'));
        const dark = scheme === 'vilna-dark';
        let uri = dark ? this._background.get_string('picture-uri-dark') : '';
        if (!uri)
            uri = this._background.get_string('picture-uri');
        const monitor = Main.layoutManager.primaryMonitor;
        if (!uri || !monitor) {
            this._release();
            return;
        }
        this._cancellable = new Gio.Cancellable();
        const cancellable = this._cancellable;
        let pixbuf;
        try {
            pixbuf = await this._load(uri, cancellable);
        } catch (e) {
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                log(`Vilna: dock contrast: cannot read the wallpaper (${e.message})`);
            if (generation === this._generation)
                this._release();
            return;
        }
        if (generation !== this._generation)
            return;
        const position = this._dock?.get_string('dock-position') ?? 'BOTTOM';
        const size = this._dock?.get_int('dash-max-icon-size') ?? 48;
        const band = bandInImage(dockBand(position, size, monitor.width, monitor.height),
            visibleRegion(pixbuf.get_width(), pixbuf.get_height(), monitor.width, monitor.height));
        const pixels = sampleBand({
            width: pixbuf.get_width(), height: pixbuf.get_height(), rowstride: pixbuf.get_rowstride(),
            channels: pixbuf.get_n_channels(), data: pixbuf.get_pixels(),
        }, band);
        const plan = contrastPlan(pixels, scheme, this._settings.get_int('dock-transparency-wish'));
        this._apply(plan.boost);
        this._publish({halo: plan.halo});
    }

    // The wallpaper's file as a small pixbuf. A dynamic wallpaper (XML)
    // gives its first picture.
    async _load(uri, cancellable) {
        let file = Gio.File.new_for_uri(uri);
        if (file.get_basename()?.endsWith('.xml')) {
            const [, bytes] = await new Promise((resolve, reject) => file.load_contents_async(cancellable, (f, res) => {
                try {
                    resolve(f.load_contents_finish(res));
                } catch (e) {
                    reject(e);
                }
            }));
            const name = firstFileOfXml(new TextDecoder().decode(bytes));
            if (!name)
                throw new Error('no picture in the XML wallpaper');
            file = name.startsWith('/') ? Gio.File.new_for_path(name) : file.get_parent().resolve_relative_path(name);
        }
        const stream = await new Promise((resolve, reject) => file.read_async(GLib.PRIORITY_LOW, cancellable, (f, res) => {
            try {
                resolve(f.read_finish(res));
            } catch (e) {
                reject(e);
            }
        }));
        try {
            return await new Promise((resolve, reject) => GdkPixbuf.Pixbuf.new_from_stream_at_scale_async(
                stream, THUMB, THUMB, true, cancellable, (_o, res) => {
                    try {
                        resolve(GdkPixbuf.Pixbuf.new_from_stream_finish(res));
                    } catch (e) {
                        reject(e);
                    }
                }));
        } finally {
            stream.close_async(GLib.PRIORITY_LOW, null, null);
        }
    }
}
