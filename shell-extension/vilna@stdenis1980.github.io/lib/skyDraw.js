// SPDX-License-Identifier: GPL-3.0-or-later
//
// Cairo for the shapes of lib/weatherSky.js. No Shell imports: the sky
// demo (tests/sky-demo.js) draws with it too.

import Cairo from 'cairo';

function roundedRect(cr, w, h, r) {
    r = Math.min(r, w / 2, h / 2);
    cr.newSubPath();
    cr.arc(w - r, r, r, -Math.PI / 2, 0);
    cr.arc(w - r, h - r, r, 0, Math.PI / 2);
    cr.arc(r, h - r, r, Math.PI / 2, Math.PI);
    cr.arc(r, r, r, Math.PI, 1.5 * Math.PI);
    cr.closePath();
}

// Cairo for one frame of shapes (lib/weatherSky.js skyShapes).
export function drawShapes(cr, shapes, w, h) {
    for (const s of shapes) {
        switch (s.op) {
        case 'sky': {
            roundedRect(cr, w, h, s.radius);
            cr.clip();
            const g = new Cairo.LinearGradient(0, 0, 0, h);
            g.addColorStopRGBA(0, ...s.top);
            g.addColorStopRGBA(1, ...s.bottom);
            cr.setSource(g);
            cr.paint();
            break;
        }
        case 'glow': {
            const g = new Cairo.RadialGradient(s.x, s.y, 0, s.x, s.y, s.r);
            g.addColorStopRGBA(0, ...s.colour);
            g.addColorStopRGBA(1, s.colour[0], s.colour[1], s.colour[2], 0);
            cr.setSource(g);
            cr.arc(s.x, s.y, s.r, 0, 2 * Math.PI);
            cr.fill();
            break;
        }
        case 'circle':
            cr.setSourceRGBA(...s.colour);
            cr.arc(s.x, s.y, s.r, 0, 2 * Math.PI);
            cr.fill();
            break;
        case 'cloud':
            cr.setSourceRGBA(...s.colour);
            cr.newPath();
            for (const [x, y, r] of s.circles) {
                cr.newSubPath();
                cr.arc(x, y, r, 0, 2 * Math.PI);
            }
            cr.fill(); // the default winding fills the union once
            break;
        case 'line':
            if (s.points.length < 2)
                break;
            cr.setSourceRGBA(...s.colour);
            cr.setLineWidth(s.width);
            cr.setLineCap(Cairo.LineCap.ROUND);
            cr.moveTo(...s.points[0]);
            for (const p of s.points.slice(1))
                cr.lineTo(...p);
            cr.stroke();
            break;
        case 'flash':
            cr.setSourceRGBA(...s.colour);
            cr.paint();
            break;
        }
    }
}

