// SPDX-License-Identifier: GPL-3.0-or-later
//
// The two sides of the weather card, drawn for the desktop widget and for
// Gloxi's answer in the side panel: the values under the temperature, the
// days on the back, and the turn between them (lib/weatherCard.js says
// what is in them).

import Clutter from 'gi://Clutter';
import St from 'gi://St';

import {BAR_FIELD, backDays, barLayout, cardText, dayName, frontCells, longDate} from './lib/weatherCard.js';
import {skyColours} from './lib/weatherSky.js';
import {weatherKind, weatherScene} from './lib/widgets.js';
import {Sky} from './sky.js';
import {verticalBox} from './vbox.js';
import {reducedMotion} from './reducedMotion.js';

// Half of a turn; the whole is «panel» of docs/design/motion/tokens.json,
// as is the opening of the card.
const TURN_MS = 140;
export const OPEN_MS = 280;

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

// The card of a weather answer in Gloxi's side panel. model: answerModel();
// code: the language; words: widgetText() (its weather and kinds).
export function answerCard(model, code, words) {
    const t = cardText(code);
    const {now} = model;
    const scene = weatherScene(now);
    // As tall as its words: the sky under them would else take the rest of the panel.
    const card = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true, y_expand: false});
    card.name = 'vilnaGloxiWeather';
    const sky = new Sky();
    card.add_child(sky.actor);
    sky.show(scene.kind, scene.day, scene.strength);
    const content = verticalBox({x_expand: true, style_class:
        `vilna-gloxi-weather vilna-widget-on-sky vilna-sky-ink-${skyColours(scene.kind, scene.day).ink}`});
    card.add_child(content);

    const date = model.date ? longDate(model.date, t.code) : null;
    const title = new St.Label({style_class: 'vilna-gloxi-weather-title'});
    content.add_child(title);
    // Both sides in one place of one height, as on the desktop card.
    const front = verticalBox({x_expand: true, style_class: 'vilna-weather-back'});
    front.add_child(new St.Label({text: `${now.temp}°`, style_class: 'vilna-gloxi-weather-temp'}));
    const range = now.high !== null && now.low !== null ? ` · ↑${now.high}° ↓${now.low}°` : '';
    const line = new St.Label({text: `${model.place} · ${words.kinds[scene.index]}${range}`,
        style_class: 'vilna-gloxi-weather-line'});
    line.clutter_text.line_wrap = true;
    front.add_child(line);
    front.add_child(conditions(now, t));
    const days = backDays(model.days, model.date);
    const back = days.length > 1 ? forecast(days, t, words.kinds) : null;
    const faces = new St.Widget({layout_manager: new Clutter.BinLayout(), x_expand: true});
    faces.add_child(front);
    if (back)
        faces.add_child(back);
    content.add_child(faces);

    let turned = false;
    // The hidden side stays laid out, so the card keeps one height: it is
    // only not painted.
    const sync = () => {
        front.opacity = turned ? 0 : 255;
        if (back)
            back.opacity = turned ? 255 : 0;
        const head = turned ? (date ? t.around.replace('%s', date) : t.nextDays) : (date ?? words.weather);
        title.text = head.toUpperCase();
        button.label = turned ? `‹ ${t.back}` : `${t.forecast} ›`;
    };
    const button = turnButton('', () => turn(card, () => {
        turned = !turned;
        sync();
    }));
    button.name = 'vilnaGloxiWeatherTurn';
    button.visible = Boolean(back);
    const credit = new St.Label({text: 'open-meteo.com (CC BY 4.0)', style_class: 'vilna-gloxi-weather-credit',
        x_expand: true, y_align: Clutter.ActorAlign.CENTER});
    const footer = new St.BoxLayout({x_expand: true, style_class: 'vilna-weather-value-row'});
    footer.add_child(credit);
    footer.add_child(button);
    content.add_child(footer);
    sync();
    return card;
}

// Turns the card: half way round, swap() changes what is on it, and it
// comes back. With animations off, ease() jumps to the end.
export function turn(actor, swap) {
    if (reducedMotion()) {
        actor.remove_all_transitions();
        actor.rotation_angle_y = 0;
        swap();
        return;
    }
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
