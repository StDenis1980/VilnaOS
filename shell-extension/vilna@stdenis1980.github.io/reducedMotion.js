// SPDX-License-Identifier: GPL-3.0-or-later
//
// «Reduce motion» of GNOME 51 (Settings ▸ Accessibility). It is not the
// «animations» switch: fades stay, movement (slide, scale, turn, wobble,
// the living sky) goes. Older Shells have no such setting.

import St from 'gi://St';

export function reducedMotion() {
    return St.ReducedMotion !== undefined &&
        St.Settings.get().reducedMotion === St.ReducedMotion.REDUCE;
}
