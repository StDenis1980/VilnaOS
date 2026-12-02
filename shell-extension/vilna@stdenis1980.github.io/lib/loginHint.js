// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) The fingerprint hint under the password field without brackets (pure
// logic, no GNOME imports).
//
// GNOME writes it as an aside, «(or place finger on reader)», in every
// language. On the Vilna login and lock screens the finger is the main way
// in, so the brackets go (Denys, 2026-12-02) and the first letter becomes a
// capital: «Або розташуйте палець на зчитувачі». The words stay GNOME's own
// translation, so every language keeps working.

// A message wholly in round brackets, without the brackets and with a
// capital first letter; any other message as it is.
export function unbracketHint(message) {
    if (typeof message !== 'string')
        return message;
    const match = /^\s*\(([^()]+)\)\s*$/u.exec(message);
    if (!match)
        return message;
    const inner = match[1].trim();
    if (inner === '')
        return message;
    const first = String.fromCodePoint(inner.codePointAt(0));
    return first.toLocaleUpperCase() + inner.slice(first.length);
}
