// SPDX-License-Identifier: GPL-3.0-or-later
//
// (к) Whom the login screen picks by itself (pure logic, no GNOME imports).
//
// GNOME's login screen checks a fingerprint only for a person it already
// knows: fprintd compares the finger with that one person's prints. So the
// sensor waited until somebody clicked their name, unlike Windows, where a
// touch is enough (Denys, 2026-12-01). The login screen now picks the person
// itself: the only one, or the one who logged in last, and the password
// field with the fingerprint check is there at once. The finger is still
// compared with one person only; whoever else comes presses Cancel and
// chooses from the list.

// users: [{name, loginTime}] as the list of the login screen shows them,
// loginTime in seconds since 1970 (0: never). The name to pick, or null.
export function pickLoginUser(users) {
    const listed = (Array.isArray(users) ? users : [])
        .filter(u => u && typeof u.name === 'string' && u.name !== '');
    if (listed.length === 1)
        return listed[0].name;
    let best = null;
    for (const u of listed) {
        const time = Number.isFinite(u.loginTime) ? u.loginTime : 0;
        if (time > 0 && (best === null || time > best.time))
            best = {name: u.name, time};
    }
    return best?.name ?? null;
}
