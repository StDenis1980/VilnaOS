// SPDX-License-Identifier: GPL-3.0-or-later
//
// (з) How the desktop widgets look (pure logic, no GNOME imports, so that
// node can test it): fonts, text size, the transparency of the panel and
// of the cards, the border, the corners and the width. widgetLook.js
// writes the stylesheet below and loads it into the Shell's theme, as
// dockLook.js does for the dock (plan «Віджети Вільна», stage 2, Denys
// 4.12.2026). The tokens are in docs/design/desktop/README.md.

// Text size in per cent of the design sizes in stylesheet.css.
export const SCALE_MIN = 80;
export const SCALE_MAX = 140;
export const SCALE_STEP = 10;
export const SCALE_DEFAULT = 100;

// Transparency, 0 % solid, 100 % none at all. The cards keep the glass
// they had (cream at 86 %, night blue at 78 % opacity: about 18 %); the
// panel behind them is invisible by default, as the column was before.
export const CARD_TRANSPARENCY_DEFAULT = 18;
export const PANEL_TRANSPARENCY_DEFAULT = 100;
// From this much transparency on (of the card and the panel together),
// text over the wallpaper gets a halo in the colour of the glass, so it
// still reads on any picture.
export const HALO_FROM = 50;

export const BORDERS = ['none', 'thin', 'accent'];
export const CORNERS = ['square', 'round', 'extra'];
export const WIDTHS = ['narrow', 'normal', 'wide'];

// Tokens (px): card corner radius, the column's width; the panel's radius
// is the card's plus its padding, so the corners stay concentric.
export const RADIUS = {square: 6, round: 20, extra: 28};
export const WIDTH = {narrow: 300, normal: 340, wide: 400};
export const PANEL_PADDING = 12;

// Cards with less opacity than this (0..1) get no shadow over the windows.
export const SHADOW_MIN_CARD = 0.9;
export const ACCENT = [45, 107, 255]; // blue, as the focus ring

const clamp = (v, lo, hi, fallback) => {
    const n = Number(v);
    return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : fallback;
};

export function clampScale(scale) {
    const n = clamp(scale, SCALE_MIN, SCALE_MAX, SCALE_DEFAULT);
    return Math.round(n / SCALE_STEP) * SCALE_STEP;
}

export function opacity(transparency, fallback) {
    return Math.round((1 - clamp(transparency, 0, 100, fallback) / 100) * 1000) / 1000;
}

// The live sky behind the weather card fades with the cards, but stays
// visible: it is what that card shows.
export const SKY_MIN_OPACITY = 0.4;

export function skyOpacity(cardTransparency) {
    return Math.max(SKY_MIN_OPACITY, opacity(cardTransparency, CARD_TRANSPARENCY_DEFAULT));
}

export function widgetWidth(name) {
    return WIDTH[name] ?? WIDTH.normal;
}

// The look as stored: unknown values fall back to the defaults.
export function widgetLook(stored = {}) {
    return {
        font: cleanFamily(stored.font),
        clockFont: cleanFamily(stored.clockFont),
        scale: clampScale(stored.scale),
        cardTransparency: clamp(stored.cardTransparency, 0, 100, CARD_TRANSPARENCY_DEFAULT),
        panelTransparency: clamp(stored.panelTransparency, 0, 100, PANEL_TRANSPARENCY_DEFAULT),
        border: BORDERS.includes(stored.border) ? stored.border : 'thin',
        corners: CORNERS.includes(stored.corners) ? stored.corners : 'round',
        width: WIDTHS.includes(stored.width) ? stored.width : 'normal',
    };
}

// A font family name as it goes into CSS: no quotes, braces, semicolons
// or line breaks, so that a name cannot break out of the rule.
export function cleanFamily(name) {
    return String(name ?? '').replace(/["'\\{};<>\n\r]/g, '').trim().slice(0, 80);
}

// Sizes of stylesheet.css (pt) that grow with the text size.
const SIZES = [
    ['.vilna-widget-time', 40], ['.vilna-widget-time-medium', 28], ['.vilna-widget-time-huge', 48], ['.vilna-clock-daynumber', 40], ['.vilna-widget-temp', 30], ['.vilna-widget-heading', 14],
    ['.vilna-widget-date', 11], ['.vilna-widget-heading-small', 11], ['.vilna-clock-row-time', 11],
    ['.vilna-widget-message', 10.5], ['.vilna-widget-field', 10.5], ['.vilna-widget-line', 9.5],
    ['.vilna-widget-title', 8],
    ['.vilna-hw-name', 11], ['.vilna-hw-value', 10.5], ['.vilna-hw-sub', 8.5], ['.vilna-hw-attention-text', 9.5], ['.vilna-hw-attention-ask', 9], ['.vilna-hw-open', 8.5],
];

const SCHEMES = {
    'vilna-light': {glass: [255, 252, 246], panel: [255, 252, 246], line: [19, 33, 58], halo: [255, 252, 246]},
    'vilna-dark': {glass: [14, 26, 46], panel: [14, 26, 46], line: [255, 255, 255], halo: [8, 16, 30]},
};

const rgba = ([r, g, b], a) => `rgba(${r}, ${g}, ${b}, ${Math.round(a * 1000) / 1000})`;
const pt = v => `${Math.round(v * 100) / 100}pt`;

// The stylesheet widgetLook.js loads. Its selectors start with the scheme
// class on Main.uiGroup and carry .vilna-widgets, so they outrank
// stylesheet.css; the weather card over its sky keeps no glass.
export function widgetStylesheet(stored) {
    const look = widgetLook(stored);
    const card = opacity(look.cardTransparency, CARD_TRANSPARENCY_DEFAULT);
    const panel = opacity(look.panelTransparency, PANEL_TRANSPARENCY_DEFAULT);
    const radius = RADIUS[look.corners];
    // How much glass is behind the text: the card's over the panel's.
    const behind = 1 - (1 - card) * (1 - panel);
    const halo = behind <= 1 - HALO_FROM / 100;
    const out = [];
    for (const [scheme, c] of Object.entries(SCHEMES)) {
        const root = `.${scheme} .vilna-widgets`;
        out.push(`${root} {\n  background-color: ${rgba(c.panel, panel)};\n` +
            `  padding: ${panel > 0 ? PANEL_PADDING : 0}px;\n  border-radius: ${radius + PANEL_PADDING}px;\n}`);
        const border = look.border === 'none' ? 'none'
            : look.border === 'accent' ? `2px solid ${rgba(ACCENT, 0.9)}`
                : `1px solid ${rgba(c.line, scheme === 'vilna-light' ? 0.08 + 0.1 * (1 - card) : 0.1 + 0.12 * (1 - card))}`;
        out.push(`${root} .vilna-widget {\n  background-color: ${rgba(c.glass, card)};\n  border: ${border};\n` +
            `  border-radius: ${radius}px;\n}`);
        out.push(`${root} .vilna-widget.vilna-widget-on-sky {\n  background-color: transparent;\n  border: none;\n  text-shadow: none;\n}`);
        // The clock card is a button: hover and the keyboard focus ring
        // stay whatever the border.
        out.push(`${root} .vilna-widget-clock:hover {\n  border-color: ${rgba(ACCENT, 1)};\n}`);
        out.push(`${root} .vilna-widget-clock:focus {\n  border: 2px solid ${rgba(ACCENT, 1)};\n}`);
        if (halo)
            out.push(`${root} .vilna-widget {\n  text-shadow: 0 0 6px ${rgba(c.halo, 0.95)};\n}`);
        // Out over the windows (widgetPanel.js): the cards get a shadow. Shell
        // does not clip a shadow inside the box, so under glass or sky it
        // shows through as a grey haze: the shadow is only for glass dense
        // enough to hide it, and never for the weather card over its sky.
        if (card >= SHADOW_MIN_CARD) {
            out.push(`${root}.vilna-widgets-raised .vilna-widget {\n  box-shadow: 0 6px 18px rgba(0, 0, 0, 0.3);\n}`);
            out.push(`${root}.vilna-widgets-raised .vilna-widget.vilna-widget-on-sky {\n  box-shadow: none;\n}`);
        }
        // The hidden panel's tab has the panel's own background: with a
        // clear panel only its icon shows, accent blue with a halo.
        out.push(`.${scheme} .vilna-widgets-tab {\n  background-color: ${rgba(c.panel, panel)};\n` +
            `  border-radius: 0 ${radius}px ${radius}px 0;\n}`);
        out.push(`.${scheme} .vilna-widgets-tab:hover, .${scheme} .vilna-widgets-tab:focus {\n` +
            `  background-color: ${rgba(c.panel, Math.max(panel, 0.5))};\n}`);
        out.push(`.${scheme} .vilna-widgets-tab .vilna-widgets-tab-icon {\n  color: ${rgba(ACCENT, 1)};\n` +
            `  icon-shadow: 0 0 4px ${rgba(c.halo, 0.9)};\n}`);
        // The compact strip is a card of its own: it sits over the windows'
        // edge, so it keeps the cards' glass and border.
        out.push(`.${scheme} .vilna-widgets-strip {\n  background-color: ${rgba(c.glass, Math.max(card, 0.6))};\n` +
            `  border: ${border};\n  border-radius: ${radius}px;\n}`);
    }
    if (look.font)
        out.push(`.vilna-widgets .vilna-widget {\n  font-family: "${look.font}";\n}`);
    if (look.clockFont)
        out.push(`.vilna-widgets .vilna-widget-time {\n  font-family: "${look.clockFont}";\n}`);
    if (look.scale !== SCALE_DEFAULT) {
        for (const [selector, size] of SIZES)
            out.push(`.vilna-widgets ${selector} {\n  font-size: ${pt(size * look.scale / 100)};\n}`);
    }
    return `${out.join('\n\n')}\n`;
}
