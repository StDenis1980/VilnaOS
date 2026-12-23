// SPDX-License-Identifier: GPL-3.0-or-later
//
// Every sky of the weather card, one after another, in a window of its
// own: to check the motion without waiting for the weather. It changes
// nothing: no settings, no forecast, not the widgets. For testing only.
//
//   gjs -m shell-extension/tests/sky-demo.js
//
// A click or the space bar goes to the next sky; Escape closes.

import Gdk from 'gi://Gdk?version=4.0';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk?version=4.0';
import System from 'system';

const here = GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]);
const lib = `file://${here}/../vilna@stdenis1980.github.io/lib`;
const {drawShapes} = await import(`${lib}/skyDraw.js`);
const {FPS, newSky, skyShapes, stepSky} = await import(`${lib}/weatherSky.js`);

const SKIES = [
    ['clear', true, 'Ясно: сонце дихає, промені повільно обертаються'],
    ['cloudy', true, 'Мінлива хмарність: пливуть хмари, сонце з променями'],
    ['overcast', true, 'Хмарно: пливуть хмари'],
    ['fog', true, 'Туман: пливуть смуги туману'],
    ['drizzle', true, 'Мряка: хмари й дрібний дощ'],
    ['rain', true, 'Дощ: краплі падають навскіс'],
    ['snow', true, 'Сніг: сніжинки падають і гойдаються'],
    ['storm', true, 'Гроза: злива й спалахи блискавки'],
    ['wind', true, 'Вітер: швидкі хмари та смуги вітру'],
    ['heat', true, 'Спека: велике сонце й марево'],
    ['hail', true, 'Град: градинки підстрибують, спалахи'],
    ['ice', true, 'Ожеледиця: дощ і відблиски внизу'],
    ['clear', false, 'Ясна ніч: мерехтять зорі, місяць дихає, зрідка падає зоря'],
    ['cloudy', false, 'Хмарна ніч: хмари, зорі, місяць'],
];
const SECONDS = 6;
const [WIDTH, HEIGHT] = [640, 260];

const loop = GLib.MainLoop.new(null, false);
Gtk.init();
const window = new Gtk.Window({title: 'Небо картки погоди (перевірка)', resizable: false});
const box = new Gtk.Box({orientation: Gtk.Orientation.VERTICAL, spacing: 12,
    margin_top: 16, margin_bottom: 16, margin_start: 16, margin_end: 16});
const caption = new Gtk.Label({wrap: true, max_width_chars: 40});
const area = new Gtk.DrawingArea({content_width: WIDTH, content_height: HEIGHT});
box.append(area);
box.append(caption);
window.set_child(box);

let index = -1;
let sky = null;
let started = 0;
function next() {
    index = (index + 1) % SKIES.length;
    const [kind, day, words] = SKIES[index];
    sky = newSky(kind, day, WIDTH, HEIGHT);
    started = GLib.get_monotonic_time();
    caption.label = `${index + 1}/${SKIES.length}. ${words}`;
}
next();

area.set_draw_func((_area, cr) => {
    drawShapes(cr, skyShapes(sky), WIDTH, HEIGHT);
    cr.$dispose();
});
let last = GLib.get_monotonic_time();
GLib.timeout_add(GLib.PRIORITY_DEFAULT, Math.round(1000 / FPS), () => {
    const now = GLib.get_monotonic_time();
    stepSky(sky, (now - last) / 1e6);
    last = now;
    if (now - started > SECONDS * 1e6)
        next();
    area.queue_draw();
    return GLib.SOURCE_CONTINUE;
});

const click = new Gtk.GestureClick();
click.connect('pressed', next);
area.add_controller(click);
const keys = new Gtk.EventControllerKey();
keys.connect('key-pressed', (_c, keyval) => {
    if (keyval === Gdk.KEY_space)
        next();
    else if (keyval === Gdk.KEY_Escape)
        window.close();
    return true;
});
window.add_controller(keys);
window.connect('close-request', () => {
    loop.quit();
    return false;
});
window.present();
loop.run();
System.exit(0);
