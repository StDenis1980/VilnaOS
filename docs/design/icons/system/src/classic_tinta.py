# SPDX-License-Identifier: GPL-3.0-or-later
"""Tinta Office у Vilna Classic (рішення Denys 1.12.2026): програми — велика
глянцева крапля чорнила кольору програми зі знаком усередині, файли (документ,
таблиця, презентація, PDF, лист) — кремовий аркуш зі знаком і чорнильною плямою.
Кольори й знаки — з плиток Tinta, тож програму легко впізнати. Код Tinta не
змінюємо: тема лише має перевагу над значками з її пакета Flatpak."""


# id, назва, основний, світлий, темний (кольори Tinta)
APPS = [
    ("io.github.stdenis1980.tintatexto", "Texto", "#2D4BA0", "#768AC1", "#1C3170"),
    ("io.github.stdenis1980.tintacalculo", "Calculo", "#4F7A28", "#8DA973", "#33521A"),
    ("io.github.stdenis1980.tintapresenta", "Presenta", "#C7780F", "#E3A548", "#8A5208"),
    ("io.github.stdenis1980.tintapdf", "PDF", "#B03A2E", "#D9786E", "#7A2219"),
    ("io.github.stdenis1980.ibercorreo", "Correo", "#1F7A8C", "#6DA9B4", "#145361"),
]

def grads(k, m, l, d):
    return (f'<defs><linearGradient id="c{k}" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{l}"/>'
            f'<stop offset=".5" stop-color="{m}"/><stop offset="1" stop-color="{d}"/></linearGradient>'
            f'<radialGradient id="r{k}" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="{l}"/>'
            f'<stop offset=".55" stop-color="{m}"/><stop offset="1" stop-color="{d}"/></radialGradient></defs>')

def symbol(name, col, x, y, s):
    """Знак програми у квадраті s×s з лівим верхнім кутом (x, y)."""
    u = s / 100
    def R(a, b, w, h, r=0): return f'<rect x="{x+a*u:.1f}" y="{y+b*u:.1f}" width="{w*u:.1f}" height="{h*u:.1f}" rx="{r*u:.1f}" fill="{col}"/>'
    if name == "Texto":
        return ''.join(R(14, 18 + i * 17, w, 9, 4.5) for i, w in enumerate((72, 62, 72, 46)))
    if name == "Calculo":
        return ''.join(R(12 + c * 26, 14 + r * 25, 22, 21, 3) for r in range(3) for c in range(3)) + R(12, 89, 74, 0)
    if name == "Presenta":
        return f'<path d="M{x+30*u:.1f} {y+16*u:.1f} L{x+82*u:.1f} {y+50*u:.1f} L{x+30*u:.1f} {y+84*u:.1f}Z" fill="{col}" stroke="{col}" stroke-width="{8*u:.1f}" stroke-linejoin="round"/>'
    if name == "PDF":
        return (f'<path d="M{x+20*u:.1f} {y+8*u:.1f} H{x+60*u:.1f} L{x+82*u:.1f} {y+30*u:.1f} V{y+92*u:.1f} H{x+20*u:.1f}Z" fill="{col}"/>'
                f'<path d="M{x+60*u:.1f} {y+8*u:.1f} V{y+30*u:.1f} H{x+82*u:.1f}Z" fill="#fff" opacity=".45"/>')
    if name == "Correo":
        return (R(6, 22, 88, 58, 8) +
                f'<path d="M{x+10*u:.1f} {y+28*u:.1f} L{x+50*u:.1f} {y+56*u:.1f} L{x+90*u:.1f} {y+28*u:.1f}" fill="none" stroke="#fff" stroke-opacity=".55" stroke-width="{7*u:.1f}" stroke-linecap="round" stroke-linejoin="round"/>')
    return ''

def blot(cx, cy, r, fill):  # чорнильна пляма Tinta: кругла пляма і бризки
    return (f'<path d="M{cx-r} {cy} C{cx-r} {cy-r*.7} {cx-r*.5} {cy-r*1.05} {cx+r*.1} {cy-r} '
            f'C{cx+r*.8} {cy-r*.95} {cx+r*1.1} {cy-r*.3} {cx+r} {cy+r*.2} C{cx+r*.9} {cy+r*.9} {cx+r*.2} {cy+r*1.1} {cx-r*.3} {cy+r*.95} '
            f'C{cx-r*.85} {cy+r*.8} {cx-r} {cy+r*.5} {cx-r} {cy}Z" fill="{fill}"/>'
            f'<circle cx="{cx+r*1.25}" cy="{cy-r*.9}" r="{r*.18}" fill="{fill}"/>'
            f'<circle cx="{cx+r*1.45}" cy="{cy+r*.35}" r="{r*.12}" fill="{fill}"/>'
            f'<circle cx="{cx-r*.2}" cy="{cy-r*1.35}" r="{r*.14}" fill="{fill}"/>')

def drop(cx, cy, s, k):  # крапля чорнила
    return (f'<path d="M{cx} {cy-s} C{cx+s*.55} {cy-s*.25} {cx+s*.75} {cy+s*.15} {cx+s*.75} {cy+s*.4} '
            f'A{s*.75} {s*.75} 0 1 1 {cx-s*.75} {cy+s*.4} C{cx-s*.75} {cy+s*.15} {cx-s*.55} {cy-s*.25} {cx} {cy-s}Z" fill="url(#r{k})"/>')

def sheet(k, name, m, l, d):
    return (grads(k, m, l, d) + '<g filter="url(#sh)">'
            +
            '<path d="M60 26 H166 L204 64 V226 Q204 232 198 232 H66 Q60 232 60 226Z" fill="url(#paper)" stroke="#CDBF9F" stroke-width="2"/>'
            '<path d="M166 26 V58 Q166 64 172 64 H204Z" fill="#E2D6BD"/>'
            + symbol(name, f'url(#c{k})', 82, 78, 104)
            + blot(66, 204, 30, f'url(#r{k})') +
            '<path d="M48 186 A18 18 0 0 1 66 172" stroke="#fff" stroke-width="5" stroke-linecap="round" fill="none" opacity=".6"/>'
            '</g>')

def droplet(k, name, m, l, d):
    return (grads(k, m, l, d) + '<g filter="url(#sh)">' + drop(128, 118, 106, k)
            + '<path d="M96 60 Q112 40 128 26" stroke="#fff" stroke-width="10" stroke-linecap="round" fill="none" opacity=".45"/>'
            + symbol(name, '#F2E8D5', 84, 112, 88) + '</g>')

# file icon name -> Tinta program whose sheet it shows
MIMETYPES = {
    "x-office-document": "Texto",
    "x-office-spreadsheet": "Calculo",
    "x-office-presentation": "Presenta",
    "application-pdf": "PDF",
    "message-rfc822": "Correo",
}


def apps():
    """Icon name -> (preview name, SVG body) for the five Tinta programs."""
    return {aid: (f"Tinta {name}", droplet(f"t{i}", name, m, l, d))
            for i, (aid, name, m, l, d) in enumerate(APPS)}


def mimetypes():
    """Icon name -> (preview name, SVG body) for documents, sheets, slides, PDF and mail."""
    by_name = {name: (i, m, l, d) for i, (_, name, m, l, d) in enumerate(APPS)}
    out = {}
    for icon, name in MIMETYPES.items():
        i, m, l, d = by_name[name]
        out[icon] = (icon, sheet(f"f{i}", name, m, l, d))
    return out
