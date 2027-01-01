// SPDX-License-Identifier: GPL-3.0-or-later
//
// The keys of the Gloxi side panel's message field, as plain logic:
// what a key press does. gloxiPanel.js asks this and then sends, inserts
// the new line or closes the panel. Nothing here touches the Shell, so
// node can test it (tests/panelKeys.test.js).

// Clutter key symbols and the Shift mask (mutter: clutter-keysyms.h,
// clutter-enums.h). The test checks them against the panel's own use of
// Clutter.KEY_* in gloxiPanel.js.
export const KEY_ESCAPE = 0xff1b;
export const KEY_RETURN = 0xff0d;
export const KEY_KP_ENTER = 0xff8d;
export const KEY_ISO_ENTER = 0xfe34;
export const SHIFT_MASK = 1 << 0;
export const CONTROL_MASK = 1 << 2;
export const KEY_TAB = 0xff09;
export const KEY_ISO_LEFT_TAB = 0xfe20;
export const KEY_LEFT = 0xff51;
export const KEY_UP = 0xff52;
export const KEY_RIGHT = 0xff53;
export const KEY_DOWN = 0xff54;
// Where A, C, X and V sit (evdev code + 8), for layouts without these letters.
const EDIT_KEYCODES = new Map([[38, 'a'], [54, 'c'], [53, 'x'], [55, 'v']]);
const EDITS = new Map([['a', 'selectAll'], ['c', 'copy'], ['x', 'cut'], ['v', 'paste']]);
const ENTER_KEYS = new Set([KEY_RETURN, KEY_KP_ENTER, KEY_ISO_ENTER]);

/**
 * What the message field does with a key press.
 *
 * Enter, the keypad Enter and ISO Enter send the message, as in the Gloxi
 * window (gloxi/src/gloxi/gui/input.py, sends()). With Shift held, any of
 * them starts a new line instead. Other modifiers (Ctrl, Alt, Super) do not
 * change that: Enter with them still sends, Shift+Enter with them still
 * starts a new line. Escape closes the panel. Every other key is 'pass':
 * panelEditKey and panelMoveKey look at it next, then the field.
 *
 * The new line is inserted by the panel itself, not left to Clutter.Text:
 * since GNOME 51 Clutter.Text drops the new line of Enter (its key
 * controller treats it as a control character), so a propagated
 * Shift+Enter would do nothing.
 *
 * @param {number} keySymbol event.get_key_symbol()
 * @param {number} state event.get_state()
 * @returns {'send'|'newline'|'close'|'pass'}
 */
export function panelKeyAction(keySymbol, state) {
    if (keySymbol === KEY_ESCAPE)
        return 'close';
    if (!ENTER_KEYS.has(keySymbol))
        return 'pass';
    return (state & SHIFT_MASK) ? 'newline' : 'send';
}

/**
 * Which edit Ctrl and this key ask for, or null. A Latin letter counts by
 * what it types (Dvorak, AZERTY); any other key, as of a Ukrainian or Greek
 * layout, by where it sits (#1175: Ctrl+V did nothing there).
 *
 * @param {number} keySymbol event.get_key_symbol()
 * @param {number} state event.get_state()
 * @param {number} keyCode event.get_key_code()
 * @returns {'selectAll'|'copy'|'cut'|'paste'|null}
 */
export function panelEditKey(keySymbol, state, keyCode) {
    if (!(state & CONTROL_MASK))
        return null;
    const latin = (keySymbol >= 0x41 && keySymbol <= 0x5a) || (keySymbol >= 0x61 && keySymbol <= 0x7a);
    const letter = latin ? String.fromCharCode(keySymbol).toLowerCase() : EDIT_KEYCODES.get(keyCode);
    return EDITS.get(letter) ?? null;
}

/**
 * Whether this key leaves the field for the panel's buttons (#1176): Tab and
 * Shift+Tab, or an arrow with nowhere left to go in the text.
 *
 * @param {number} keySymbol event.get_key_symbol()
 * @param {number} state event.get_state()
 * @param {{atStart: boolean, atEnd: boolean}} cursor nothing selected, and
 *     the cursor at that end of the text
 * @returns {'next'|'previous'|null}
 */
export function panelMoveKey(keySymbol, state, cursor) {
    if (keySymbol === KEY_ISO_LEFT_TAB)
        return 'previous';
    if (keySymbol === KEY_TAB)
        return (state & SHIFT_MASK) ? 'previous' : 'next';
    if (state & (SHIFT_MASK | CONTROL_MASK))
        return null;
    if (cursor.atStart && (keySymbol === KEY_LEFT || keySymbol === KEY_UP))
        return 'previous';
    if (cursor.atEnd && (keySymbol === KEY_RIGHT || keySymbol === KEY_DOWN))
        return 'next';
    return null;
}
