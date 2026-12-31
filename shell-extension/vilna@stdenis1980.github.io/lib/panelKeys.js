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

const ENTER_KEYS = new Set([KEY_RETURN, KEY_KP_ENTER, KEY_ISO_ENTER]);

/**
 * What the message field does with a key press.
 *
 * Enter, the keypad Enter and ISO Enter send the message, as in the Gloxi
 * window (gloxi/src/gloxi/gui/input.py, sends()). With Shift held, any of
 * them starts a new line instead. Other modifiers (Ctrl, Alt, Super) do not
 * change that: Enter with them still sends, Shift+Enter with them still
 * starts a new line. Escape closes the panel. Every other key is left to
 * the field.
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
