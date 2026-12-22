// SPDX-License-Identifier: GPL-3.0-or-later
//
// The two sides of the weather card, drawn for the desktop widget and for
// Gloxi's answer in the side panel: the values under the temperature, the
// days on the back, and the turn between them (lib/weatherCard.js says
// what is in them).

import Clutter from 'gi://Clutter';
import St from 'gi://St';

import {BAR_FIELD, barLayout, dayName, frontCells} from './lib/weatherCard.js';
import {weatherKind} from './lib/widgets.js';
import {verticalBox} from './vbox.js';

const TURN_MS = 160;

function text(value, style) {
    return new St.Label({text: value, style_class: style, x_align: Clutter.ActorAlign.CENTER});
}

// Six values in two rows of three.
export function conditions(now, t) {
    const panel = verticalBox({style_class: 'vilna-weather-panel vilna-weather-values', x_expand: true,
        y_align: Clutter.ActorAlign.END});
    const cells = frontCells(now, t);
    for (let row = 0; row < cells.length; row += 3) {
        const line = new St.BoxLayout({x_expand: true, style_class: 'vilna-weather-value-row'});
        line.layout_manager.homogeneous = true;
        for (const [name, value] of cells.slice(row, row + 3)) {
            const cell = verticalBox({x_expand: true});
            cell.accessible_name = `${name}: ${value}`;
            cell.add_child(new St.Label({text: name, style_class: 'vilna-weather-value-name'}));
            cell.add_child(new St.Label({text: value, style_class: 'vilna-weather-value'}));
            line.add_child(cell);
        }
        panel.add_child(line);
    }
    return panel;
}

// The days as columns with temperature bars; the asked one stands out.
// kinds: the words for the sky (lib/widgets.js).
export function forecast(days, t, kinds) {
    const box = verticalBox({x_expand: true, style_class: 'vilna-weather-back'});
    const columns = new St.BoxLayout({x_expand: true, style_class: 'vilna-weather-panel vilna-weather-days'});
    columns.layout_manager.homogeneous = true;
    const bars = barLayout(days);
    days.forEach((day, i) => {
        const name = dayName(day.date, t.code);
        const sky = weatherKind(day.code, true);
        const column = verticalBox({x_expand: true,
            style_class: day.selected ? 'vilna-weather-day vilna-weather-day-selected' : 'vilna-weather-day'});
        const rain = day.rain === null ? '—' : `${day.rain}%`;
        column.accessible_name = `${name.weekday} ${name.day}: ${kinds[sky.index]}, ↑${day.high}° ↓${day.low}°, ${rain}`;
        column.add_child(text(name.weekday, 'vilna-weather-weekday'));
        column.add_child(text(name.day, 'vilna-weather-date'));
        column.add_child(new St.Icon({icon_name: sky.icon, style_class: 'vilna-weather-day-icon',
            x_align: Clutter.ActorAlign.CENTER}));
        const {top, height} = bars[i];
        const field = verticalBox({x_expand: true});
        field.add_child(new St.Widget({height: top}));
        field.add_child(text(`${day.high}°`, 'vilna-weather-high'));
        field.add_child(new St.Widget({style_class: 'vilna-weather-bar', height, x_align: Clutter.ActorAlign.CENTER}));
        field.add_child(text(`${day.low}°`, 'vilna-weather-low'));
        field.add_child(new St.Widget({height: BAR_FIELD - top - height}));
        column.add_child(field);
        column.add_child(text(rain, 'vilna-weather-rain'));
        columns.add_child(column);
    });
    box.add_child(columns);
    box.add_child(new St.Label({text: t.rainNote, style_class: 'vilna-weather-note'}));
    return box;
}

// The button that turns the card over.
export function turnButton(label, onClick) {
    const button = new St.Button({label, style_class: 'vilna-weather-turn', can_focus: true, y_align: Clutter.ActorAlign.CENTER});
    button.connect('clicked', onClick);
    return button;
}

// Turns the card: half way round, swap() changes what is on it, and it
// comes back. With animations off, ease() jumps to the end.
export function turn(actor, swap) {
    actor.set_pivot_point(0.5, 0.5);
    actor.ease({
        rotation_angle_y: 90,
        duration: TURN_MS,
        mode: Clutter.AnimationMode.EASE_IN_QUAD,
        onStopped: () => {
            swap();
            actor.rotation_angle_y = -90;
            actor.ease({rotation_angle_y: 0, duration: TURN_MS, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        },
    });
}
