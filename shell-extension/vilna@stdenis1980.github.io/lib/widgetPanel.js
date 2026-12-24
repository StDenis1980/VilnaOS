// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) The modes of the widget panel (pure logic, no GNOME imports, so
// that node can test it). Plan «Віджети Вільна», stage 3, decisions of
// Denys 4.12.2026 and 23.12.2026: the cards live on the desktop, under
// the windows, never over them. «Open» shows the desktop: the windows
// step aside, and come back when the panel closes.
// - always: the panel is on the desktop all the time;
// - hidden: only a tab on the left edge; a click on it, Super+W or
//   (widgets-reveal-on-hover) the pointer on it shows the panel; a click
//   outside the cards, Escape, the tab or Super+W again puts it away;
// - compact: a narrow strip (time, weather, the next event, Копії) that
//   windows keep clear of; a click on it opens the panel, as the tab does.
// Turning the widgets off altogether stays the «widgets» switch.

export const MODES = ['always', 'hidden', 'compact'];
export const MODE_DEFAULT = 'always';

export function panelMode(stored) {
    return MODES.includes(stored) ? stored : MODE_DEFAULT;
}

// What shows, for a mode and whether the panel is opened by the tab, the
// strip or the key. visible: the panel itself; tab, strip: the hidden
// mode's tab, the compact strip. An open panel means the desktop shows.
export function panelState({mode, open = false}) {
    const m = panelMode(mode);
    return {visible: m === 'always' || open, tab: m === 'hidden', strip: m === 'compact'};
}

// What an event does to «open»: 'toggle' (the key, the tab, the strip),
// 'hover' (the pointer reaches the tab or the strip), 'leave' (the pointer
// left a panel that the hover opened), 'outside' (a click elsewhere or a
// window taking over), 'escape'. Returns {open, byHover}.
export function panelEvent({mode, open = false, byHover = false, hoverReveals = false}, event) {
    const m = panelMode(mode);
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
