// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The modes of the widget panel (pure logic, no GNOME imports, so
// that node can test it). Plan «Віджети Вільна», stage 3, decisions of
// Denys 4.12.2026:
// - always: the panel on the desktop, under the windows; with
//   widgets-above-windows it is drawn over them instead;
// - hidden: only a tab on the left edge; a click on it, Super+W or
//   (widgets-reveal-on-hover) the pointer on it slides the panel out over
//   the windows; a click outside, Escape, the tab or Super+W again hides it;
// - compact: a narrow strip (time, weather, the next event, Копії) that
//   windows keep clear of; a click on it opens the whole panel over the
//   windows, as the tab does.
// Turning the widgets off altogether stays the «widgets» switch.

export const MODES = ['always', 'hidden', 'compact'];
export const MODE_DEFAULT = 'always';

export function panelMode(stored) {
    return MODES.includes(stored) ? stored : MODE_DEFAULT;
}

// Where the panel is drawn and what else shows, for a mode and whether
// the panel is out (opened by the tab, the strip or the key; for an
// always visible panel over the windows, put away by the key).
// layer: 'desktop' (under the windows) or 'top' (over them); visible: the
// panel itself; tab, strip: the hidden mode's tab, the compact strip;
// raised: the panel floats over the windows and gets a shadow.
export function panelState({mode, above = false, open = false}) {
    const m = panelMode(mode);
    if (m === 'always') {
        // Over the windows already: the key puts the panel away instead.
        if (above)
            return {layer: 'top', visible: !open, tab: false, strip: false, raised: false};
        return {layer: open ? 'top' : 'desktop', visible: true, tab: false, strip: false, raised: open};
    }
    return {layer: 'top', visible: open, tab: m === 'hidden', strip: m === 'compact', raised: open};
}

// What an event does to «open»: 'toggle' (the key, the tab, the strip),
// 'hover' (the pointer reaches the tab or the strip), 'leave' (the pointer
// left a panel that the hover opened), 'outside' (a click elsewhere),
// 'escape'. Returns {open, byHover}.
export function panelEvent({mode, above = false, open = false, byHover = false, hoverReveals = false}, event) {
    const m = panelMode(mode);
    // An always visible panel over the windows: only the key puts it
    // away and brings it back.
    if (m === 'always' && above)
        return {open: event === 'toggle' ? !open : open, byHover: false};
    switch (event) {
    case 'toggle':
        return {open: !open, byHover: false};
    case 'hover':
        if (m === 'always' || !hoverReveals || open)
            return {open, byHover};
        return {open: true, byHover: true};
    case 'leave':
        return byHover ? {open: false, byHover: false} : {open, byHover};
    case 'outside':
    case 'escape':
        return {open: false, byHover: false};
    default:
        return {open, byHover};
    }
}

// The compact strip: short lines, top to bottom; missing parts are left out.
// hw: {cpu, mem, disk} in percent (any of them may be missing or null).
export function stripLines({time, date = null, temp = null, nextEvent = null, backupOk = null, hw = null}) {
    const lines = [{kind: 'time', text: time}];
    if (date)
        lines.push({kind: 'date', text: date});
    if (temp !== null && temp !== undefined)
        lines.push({kind: 'weather', text: `${temp}°`});
    if (nextEvent)
        lines.push({kind: 'event', text: nextEvent});
    if (backupOk !== null)
        lines.push({kind: 'backup', text: backupOk ? '✓' : '!'});
    // The names are the ones every computer screen uses, so they need no
    // translation in the 15 languages.
    for (const [key, name] of [['cpu', 'CPU'], ['mem', 'RAM'], ['disk', 'DISK']]) {
        const v = hw?.[key];
        if (v !== null && v !== undefined)
            lines.push({kind: 'hw', text: `${name} ${Math.round(v)}%`});
    }
    return lines;
}

// The tab's icon: 24 px once the text is 120 % or bigger.
export function tabIconSize(scale) {
    return Number(scale) >= 120 ? 24 : 16;
}
