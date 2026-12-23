// SPDX-License-Identifier: GPL-3.0-or-later
//
// Rectangles for the layout indicator and the Gloxi strip. Pure logic.
// Rectangles are {x, y, width, height} in stage pixels.

// Panel widths from the Gloxi window design (1/6 or 1/3 of the screen).
export const DOCK_FRACTIONS = {'one-sixth': 1 / 6, 'one-third': 1 / 3};
export const DOCK_MIN_WIDTH = 320;

function finite(n, fallback = 0) {
    return Number.isFinite(n) ? n : fallback;
}

/** The monitor containing the point, else the first one, else null. */
export function monitorAt(monitors, x, y) {
    const list = Array.isArray(monitors) ? monitors.filter(Boolean) : [];
    return list.find(m => x >= m.x && x < m.x + m.width &&
        y >= m.y && y < m.y + m.height) ?? list[0] ?? null;
}

/**
 * Where the layout indicator goes: just below the text cursor, kept inside
 * the monitor; above the cursor when there is no room below.
 */
export function indicatorPosition(cursor, size, monitor, gap = 6) {
    const cx = finite(cursor?.x), cy = finite(cursor?.y);
    const ch = Math.max(0, finite(cursor?.height));
    const w = Math.max(0, finite(size?.width)), h = Math.max(0, finite(size?.height));
    let x = cx, y = cy + ch + gap;
    if (monitor) {
        const right = monitor.x + monitor.width, bottom = monitor.y + monitor.height;
        if (y + h > bottom)
            y = cy - gap - h;
        x = Math.min(Math.max(x, monitor.x), right - w);
        y = Math.min(Math.max(y, monitor.y), bottom - h);
    }
    return {x: Math.round(x), y: Math.round(y)};
}

/**
 * How far below the top edge of a password field its layout indicator sits
 * when it is bound to the field itself: the field's height and a small gap.
 * Left edges line up. Unlike the cursor place this does not depend on what
 * the input method reports, so the indicator cannot wander when the login
 * dialog moves or its hint line appears (Denys, 2026-12-05).
 */
export function underFieldOffset(fieldHeight, gap = 6) {
    return Math.round(Math.max(0, finite(fieldHeight)) + Math.max(0, finite(gap)));
}

/**
 * Where the indicator goes for a field whose place on the screen is known
 * (its transformed extents: x, y, width, height on the stage): left edges
 * line up, the indicator starts the gap below the bottom edge. A
 * Clutter.BindConstraint was used before, but on the login screen it took the
 * field's place inside its own container (0,0) instead of its place on the
 * screen, and the indicator stood at the left edge of the screen (KLX, 21.12).
 */
export function underFieldPosition(rect, gap = 6) {
    return {
        x: Math.round(finite(rect?.x)),
        y: Math.round(finite(rect?.y) + Math.max(0, finite(rect?.height)) + Math.max(0, finite(gap))),
    };
}

/**
 * Which monitor the Gloxi strip opens on: the first of the candidates that
 * is a monitor now (the focused window's, then the pointer's), else the
 * primary one.
 */
export function dockMonitor(candidates, count, primary) {
    for (const i of candidates) {
        if (Number.isInteger(i) && i >= 0 && i < count)
            return i;
    }
    return primary;
}

/** Width of the Gloxi strip on a monitor of this width. */
export function dockWidth(monitorWidth, size = 'one-sixth') {
    const fraction = DOCK_FRACTIONS[size] ?? DOCK_FRACTIONS['one-sixth'];
    const mw = Math.max(0, finite(monitorWidth));
    // Never wider than half the monitor, whatever the minimum says.
    return Math.round(Math.min(Math.max(mw * fraction, DOCK_MIN_WIDTH), mw / 2));
}

/**
 * The strip reserved for the Gloxi panel at the right edge of a monitor
 * (stage B of the window design): from below the top bar (the work area's
 * top) to the bottom of the monitor. GNOME reads a rectangle touching only
 * the right edge as a right-side strut, so maximised windows and
 * notification banners stay left of it, and the top bar's system menu is not
 * covered. A right strut does not change the work area's top, so the work
 * area may be read before or after the strip is reserved.
 */
export function dockStrip(monitor, workArea, size = 'one-sixth') {
    if (!monitor || !(monitor.width > 0) || !(monitor.height > 0))
        return null;
    const width = dockWidth(monitor.width, size);
    const bottom = monitor.y + monitor.height;
    const top = workArea && workArea.y >= monitor.y && workArea.y < bottom
        ? workArea.y : monitor.y;
    return {x: monitor.x + monitor.width - width, y: top, width, height: bottom - top};
}

/**
 * Where a window goes so that the Gloxi strip does not cover it: moved left
 * until its right edge meets the strip, and made narrower only when it is
 * wider than the room left of the strip (never past the work area's left
 * edge). Null when the window is clear of the strip already, or there is no
 * room. A right strut moves only maximised and tiled windows, so the panel
 * makes room for the others itself (Build12.29: a window stayed under it).
 * canResize false: the window keeps its width and only moves.
 */
export function clearOfStrip(rect, strip, workArea, canResize = true) {
    if (!rect || !strip)
        return null;
    const x = finite(rect.x), y = finite(rect.y);
    const width = Math.max(0, finite(rect.width)), height = Math.max(0, finite(rect.height));
    const limit = finite(strip.x);
    if (x + width <= limit || y >= strip.y + strip.height || y + height <= strip.y)
        return null;
    const left = Math.min(finite(workArea?.x, limit), limit);
    const room = limit - left;
    if (room <= 0)
        return null;
    const newWidth = canResize ? Math.min(width, room) : width;
    const newX = Math.max(left, Math.min(x, limit - newWidth));
    if (newX === x && newWidth === width)
        return null;
    return {x: Math.round(newX), y, width: Math.round(newWidth), height};
}

// Stage A of the Gloxi window: an ordinary GTK window that the Shell keeps at
// the right edge of the work area. Gloxi uses the same numbers when the Shell
// is missing (gloxi/src/gloxi/gui/panel.py; a Gloxi test reads them here).
export const PANEL_SIZES = ['compact', 'one-sixth', 'one-third', 'custom'];
export const PANEL_MARGIN = 8;
// Compact: the owl, the last two or three lines of the chat and the input.
export const PANEL_COMPACT_HEIGHT = 220;
export const PANEL_MIN_HEIGHT = 160;

/**
 * Where the Gloxi window goes in a work area (stage A).
 *  - one-sixth, one-third: that share of the width (as the strip), the whole
 *    height, a small margin all round;
 *  - compact: a sixth wide, PANEL_COMPACT_HEIGHT tall, at the bottom right,
 *    next to where one types;
 *  - custom: the window's own size (the person dragged an edge), at the top
 *    right.
 * Sizes are clamped to the work area. Junk in, a sane rectangle out.
 */
export function panelRect(workArea, size, current, margin = PANEL_MARGIN) {
    const wa = {
        x: finite(workArea?.x), y: finite(workArea?.y),
        width: Math.max(0, finite(workArea?.width)), height: Math.max(0, finite(workArea?.height)),
    };
    const m = Math.min(Math.max(0, finite(margin)), Math.floor(Math.min(wa.width, wa.height) / 4));
    const maxW = Math.max(1, wa.width - 2 * m), maxH = Math.max(1, wa.height - 2 * m);
    const kind = PANEL_SIZES.includes(size) ? size : 'one-sixth';
    let width, height;
    if (kind === 'custom') {
        width = Math.max(1, finite(current?.width, dockWidth(wa.width)));
        height = Math.max(1, finite(current?.height, maxH));
    } else {
        width = dockWidth(wa.width, kind === 'one-third' ? 'one-third' : 'one-sixth');
        height = kind === 'compact' ? PANEL_COMPACT_HEIGHT : maxH;
    }
    width = Math.max(1, Math.round(Math.min(width, maxW)));
    height = Math.round(Math.min(Math.max(height, Math.min(PANEL_MIN_HEIGHT, maxH)), maxH));
    const x = wa.x + wa.width - m - width;
    const y = kind === 'compact' ? wa.y + wa.height - m - height : wa.y + m;
    return {x, y, width, height};
}

/** The «no place known» rectangle: all zeros, as the input method sends it. */
export function isUnreportedCursor(cursor) {
    return !!cursor && !finite(cursor.x) && !finite(cursor.y) &&
        !finite(cursor.width) && !finite(cursor.height);
}

/**
 * Where the layout indicator is anchored while focus stays in one password
 * field: the first cursor place in it, where its text starts. Typing moves
 * the cursor along the same line and the indicator stays put (Denys,
 * 2026-11-24: «it must sit in one place and not slide away»). A cursor on
 * another line is another field: the anchor moves there.
 */
export function indicatorAnchor(anchor, cursor) {
    // An input method that knows no cursor place reports an empty rectangle at
    // the origin; taking it for a place put the indicator in the top left corner
    // of the login screen (KLX, 2026-12-14).
    if (!cursor || isUnreportedCursor(cursor))
        return anchor ?? null;
    if (anchor && finite(anchor.y) === finite(cursor.y) &&
        finite(anchor.height) === finite(cursor.height))
        return anchor;
    return cursor;
}

/** The Vilna installer's windows draw the layout under their own fields. */
export function drawsOwnLayoutHint(wmClass) {
    return typeof wmClass === 'string' &&
        wmClass.startsWith('io.github.stdenis1980.VilnaInstaller');
}
