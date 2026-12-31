// SPDX-License-Identifier: GPL-3.0-or-later
//
// Which windows the extension looks after. Pure logic.

export const GLOXI_APP_ID = 'io.github.stdenis1980.Gloxi';

// The Sandro confirmation dialog: on its own, and inside the Gloxi Flatpak,
// where it must sit under Gloxi's id (sandro/src/sandro/dialog.py).
export const SANDRO_DIALOG_IDS = [
    'io.github.stdenis1980.Sandro.Dialog',
    `${GLOXI_APP_ID}.SandroDialog`,
];

/**
 * 'gloxi', 'sandro-dialog' or null, from the ids a window reports (the
 * Wayland app id, which GNOME exposes as the WM class, and the GTK
 * application id). Matching is exact: the Sandro dialog's id starts with
 * Gloxi's, and it must not be mistaken for the Gloxi window.
 */
export function windowRole(ids) {
    const list = (Array.isArray(ids) ? ids : [])
        .filter(id => typeof id === 'string' && id.length > 0)
        .map(id => id.toLowerCase());
    if (SANDRO_DIALOG_IDS.some(id => list.includes(id.toLowerCase())))
        return 'sandro-dialog';
    if (list.includes(GLOXI_APP_ID.toLowerCase()))
        return 'gloxi';
    return null;
}

// Input this recent means the person is busy at the keyboard or the mouse.
export const TYPING_MS = 1000;

/**
 * Whether the Sandro dialog must leave the keyboard where it was: the person
 * is busy in some other program. In Gloxi the question is what they are
 * waiting for, so the dialog may take the keyboard there.
 */
export function leavesKeyboard(previousRole, idleMs) {
    return previousRole === null && idleMs < TYPING_MS;
}

/**
 * Whether the dialog must give the keyboard back to a text field of the Shell
 * itself (the Gloxi panel, the search field): the person is in the middle of
 * typing there, with text not yet sent (#1095). Right after Enter the field is
 * empty, so the question they are waiting for takes the keyboard.
 */
export function returnsToShellField(text, idleMs) {
    return text.length > 0 && idleMs < TYPING_MS;
}

/**
 * Whether a window should be kept above all others.
 * The Sandro dialog always is: Gloxi above everything must never hide the
 * question Sandro is asking. Gloxi follows the person's setting, except while
 * Sandro asks: two windows kept above share a layer, and a click on Gloxi
 * would put it over the question (#1021).
 * Only top-level windows count; Gloxi's own dialogs follow their parent.
 */
export function wantsAbove(role, {
    gloxiKeepAbove = true, transient = false, sandroAsking = false,
} = {}) {
    if (transient)
        return false;
    if (role === 'sandro-dialog')
        return true;
    if (role === 'gloxi')
        return Boolean(gloxiKeepAbove) && !sandroAsking;
    return false;
}
