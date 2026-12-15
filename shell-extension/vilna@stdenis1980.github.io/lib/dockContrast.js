// SPDX-License-Identifier: GPL-3.0-or-later
//
// (і) Do the dock's icons still read on the wallpaper? Pure logic, no GNOME
// imports, so that node can test it. dockContrast.js (the Shell part) reads
// the wallpaper, hands the pixels under the dock to this, and gets back how
// much glass to add and whether the icons need a halo.
//
// The rule is WCAG 1.4.11 (non-text contrast): an icon needs 3:1 against
// what is behind it. What is behind it is the wallpaper seen through the
// glass, so the glass at the person's transparency is part of the sum.

import {glassAlpha, SCHEMES} from './dock.js';

export const MIN_CONTRAST = 3;

// How much glass the automation may add on top of the person's own
// transparency (0.4 = 40 percentage points). Their slider is not changed;
// at 100 % transparency this is the most the dock ever shows.
export const MAX_BOOST = 0.6;
const BOOST_STEP = 0.02;

// Pixels allowed to miss the mark before the dock counts as missing it: a
// bright cloud or a dark corner under one icon is not worth a plate.
export const TOLERATED_SHARE = 0.05;

// Relative luminance of an icon, by scheme. Vilna's icons are mid-toned
// and coloured; the light style uses the dark set, the dark style the light
// one (icon-themes-light-dark). A rough figure on purpose: a colourful
// icon has both lighter and darker parts, and 3:1 against its body is what
// keeps its shape readable.
export const ICON_LUMINANCE = {'vilna-light': 0.03, 'vilna-dark': 0.45};

const linear = c => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
};

// WCAG relative luminance of an [r, g, b] colour, 0..255.
export function luminance([r, g, b]) {
    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b);
}

export function contrastRatio(l1, l2) {
    const hi = Math.max(l1, l2);
    const lo = Math.min(l1, l2);
    return (hi + 0.05) / (lo + 0.05);
}

// The glass laid over a pixel, as the Shell blends it (in sRGB).
export function overGlass(pixel, glass, alpha) {
    return pixel.map((v, i) => glass[i] * alpha + v * (1 - alpha));
}

// The part of the wallpaper the desktop shows, as fractions of the picture
// (x0, y0, x1, y1): the default option, zoom, scales the picture to cover
// the monitor and crops the overflow evenly.
export function visibleRegion(imageW, imageH, monitorW, monitorH) {
    if (!(imageW > 0 && imageH > 0 && monitorW > 0 && monitorH > 0))
        return {x0: 0, y0: 0, x1: 1, y1: 1};
    const imageAspect = imageW / imageH;
    const monitorAspect = monitorW / monitorH;
    if (imageAspect > monitorAspect) {
        const w = monitorAspect / imageAspect;
        return {x0: (1 - w) / 2, y0: 0, x1: (1 + w) / 2, y1: 1};
    }
    const h = imageAspect / monitorAspect;
    return {x0: 0, y0: (1 - h) / 2, x1: 1, y1: (1 + h) / 2};
}

// Where the dock stands, as fractions of the monitor: a bottom dock is the
// icons' size plus its padding high and about as wide as 60 % of the
// screen; a left dock is the mirror image. A guess wide enough to cover a
// dock of 6 to 14 icons, since the real width is Dash to Dock's.
export function dockBand(position, iconSize, monitorW, monitorH) {
    const thick = (clampSize(iconSize) + 24);
    if (position === 'LEFT') {
        return {x0: 0, y0: 0.2, x1: Math.min(1, thick / monitorW), y1: 0.8};
    }
    return {x0: 0.2, y0: Math.max(0, 1 - thick / monitorH), x1: 0.8, y1: 1};
}

function clampSize(size) {
    const n = Number(size);
    return Number.isFinite(n) ? Math.min(80, Math.max(32, n)) : 48;
}

// The band of the monitor in the picture's own fractions.
export function bandInImage(band, region) {
    const w = region.x1 - region.x0;
    const h = region.y1 - region.y0;
    return {
        x0: region.x0 + band.x0 * w, y0: region.y0 + band.y0 * h,
        x1: region.x0 + band.x1 * w, y1: region.y0 + band.y1 * h,
    };
}

// The pixels inside a band of the picture. pixels: {width, height,
// rowstride, channels, data} as a Gdk.Pixbuf gives them. At most about
// maxSamples colours come back, evenly spread.
export function sampleBand(pixels, rect, maxSamples = 2000) {
    const {width, height, rowstride, channels, data} = pixels;
    const x0 = Math.max(0, Math.min(width - 1, Math.floor(rect.x0 * width)));
    const x1 = Math.max(x0 + 1, Math.min(width, Math.ceil(rect.x1 * width)));
    const y0 = Math.max(0, Math.min(height - 1, Math.floor(rect.y0 * height)));
    const y1 = Math.max(y0 + 1, Math.min(height, Math.ceil(rect.y1 * height)));
    const step = Math.max(1, Math.ceil(Math.sqrt(((x1 - x0) * (y1 - y0)) / maxSamples)));
    const out = [];
    for (let y = y0; y < y1; y += step) {
        for (let x = x0; x < x1; x += step) {
            const i = y * rowstride + x * channels;
            if (channels === 4 && data[i + 3] < 128)
                continue;
            out.push([data[i], data[i + 1], data[i + 2]]);
        }
    }
    return out;
}

// The contrast the icons get against the worst of the pixels (the
// tolerated share of them left out), with this much glass on.
export function worstContrast(pixels, scheme, alpha) {
    const c = SCHEMES[scheme];
    const icon = ICON_LUMINANCE[scheme];
    if (!c || icon === undefined || pixels.length === 0)
        return Infinity;
    const ratios = pixels.map(p => contrastRatio(luminance(overGlass(p, c.glass, alpha)), icon))
        .sort((a, b) => a - b);
    return ratios[Math.min(ratios.length - 1, Math.floor(ratios.length * TOLERATED_SHARE))];
}

// The transparency (0–100) that gives this much extra glass: the slider
// of the Dock page shows it, so that it matches what the dock really is.
export function effectiveTransparency(wish, boost) {
    return Math.max(0, Math.round(Number(wish) - boost * 100));
}

// What to do for these pixels at this transparency (what the person asked
// for, 0–100): {boost, halo, contrast}. boost: glass to add (0..MAX_BOOST).
// halo: the plate was not enough, so the icons get a halo as well.
// contrast: what the icons end up with. No pixels: nothing to do.
export function contrastPlan(pixels, scheme, transparency) {
    const base = glassAlpha(transparency);
    if (!pixels?.length || !SCHEMES[scheme])
        return {boost: 0, halo: false, contrast: Infinity};
    let boost = 0;
    let contrast = worstContrast(pixels, scheme, base);
    while (contrast < MIN_CONTRAST && boost < MAX_BOOST && base + boost < 1) {
        boost = Math.round(Math.min(MAX_BOOST, 1 - base, boost + BOOST_STEP) * 1000) / 1000;
        contrast = worstContrast(pixels, scheme, Math.min(1, base + boost));
    }
    return {boost, halo: contrast < MIN_CONTRAST, contrast};
}

// The first picture a dynamic wallpaper (GNOME's XML) names, or null. The
// file is either the path itself, <file>/a.jpg</file>, or a list of sizes,
// <file><size width="1920" height="1080">/a.jpg</size>…</file> (Vilna's
// own wallpapers); the first size stands in, since the picture is shrunk
// anyway.
export function firstFileOfXml(text) {
    const m = /<file[^>]*>\s*(?:<size[^>]*>\s*)?([^<\s][^<]*?)\s*<\/(?:size|file)>/.exec(String(text));
    return m ? m[1] : null;
}
