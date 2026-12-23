#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Тема значків Vilna Classic Dark: ті самі предмети, що й у Vilna Classic, для
темного режиму GNOME (прохання Denys 2.12.2026), але кольори навпаки: синє
стає світло-жовтим, золоте синім, нічні екрани й корпуси світлими, краплі
Tinta світлими зі знаком кольору програми. Під кожним предметом, крім тіні,
тонкий світлий обідок. Розширення Vilna вмикає цю тему разом із темним режимом.

Запуск з docs/design/icons/system:
    python3 src/make_classic_dark.py Vilna-Classic-Dark
"""
import pathlib
import re
import sys

import make_classic

# Кольори навпаки (рішення Denys 2.12.2026): сині корпуси стають світло-жовтими,
# золоті смуги, ручки й важелі синіми, нічні екрани й корпуси світлими. Так
# предмети світяться на темному доку, а не зливаються з ним. Чорнило (#1F345C)
# лишається: на світло-жовтому воно добре видно.
SWAP = [
    # синій -> світло-жовтий (передні стінки тек, флешка, Копії, Дозволи)
    ('stop-color="#8DB2FF"', 'stop-color="#FFF6D2"'),
    ('stop-color="#3F7BFF"', 'stop-color="#FFE08A"'),
    ('stop-color="#1E4FC8"', 'stop-color="#E2B445"'),
    # задня стінка теки — темніше жовта
    ('stop-color="#2A4A85"', 'stop-color="#D9AE4A"'),
    ('stop-color="#162A4F"', 'stop-color="#A9801F"'),
    ('fill="#162A4F"', 'fill="#A9801F"'),
    # нічні корпуси й екрани (калькулятор, термінал, монітор, установник) -> світлі
    ('stop-color="#34558F"', 'stop-color="#FFF3C4"'),
    ('stop-color="#14243F"', 'stop-color="#EBCB72"'),
    ('fill="#14243F"', 'fill="#C49A33"'),
    ('fill="#0D1830"', 'fill="#C49A33"'),
    ('fill="#34558F"', 'fill="#E7C977"'),
    ('stroke="#34558F"', 'stroke="#E7C977"'),
    ('fill="#9DBBFF"', 'fill="#2D6BFF"'),
    # золото -> синій (смуги тек, ручки, важіль диска, кнопки); сонце лишається золотим
    ('<stop offset="0" stop-color="#FFE29A"/><stop offset=".5" stop-color="#F5C24A"/><stop offset="1" stop-color="#C98A1E"/>',
     '<stop offset="0" stop-color="#8DB2FF"/><stop offset=".5" stop-color="#3F7BFF"/><stop offset="1" stop-color="#1E4FC8"/>'),
    ('stroke="#B37A18"', 'stroke="#163A9A"'),
    ('fill="#F5C24A"', 'fill="#3F7BFF"'),
    # витиснена емблема на жовтій теці — коричнево-золота
    ('fill="#1A3E9E"', 'fill="#7A5A10"'),
    # кремові знаки на жовтому губляться -> чорнило
    ('fill="#F2E8D5"', 'fill="#1F345C"'),
    ('stroke="#F2E8D5"', 'stroke="#1F345C"'),
    # плюс «Extensions»: на золотій плитці чорнило, на синій (темна тема) світлий
    ('stroke="#1F345D"', 'stroke="#FFF6D2"'),
]

LIGHT_SHADOW = ('<filter id="sh" x="-20%" y="-20%" width="140%" height="150%"><feGaussianBlur in="SourceAlpha" stdDeviation="5"/>'
                '<feOffset dy="7"/><feComponentTransfer><feFuncA type="linear" slope=".35"/></feComponentTransfer>'
                '<feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge></filter>')
# Темніша тінь і світлий обідок 2.5 px навколо предмета: на темному тлі
# саму тінь не видно, а обідок відділяє предмет від доку.
DARK_SHADOW = ('<filter id="sh" x="-20%" y="-20%" width="140%" height="150%">'
               '<feMorphology in="SourceAlpha" operator="dilate" radius="2.5" result="d"/>'
               '<feFlood flood-color="#DCE6FF" flood-opacity=".28"/><feComposite in2="d" operator="in" result="rim"/>'
               '<feGaussianBlur in="SourceAlpha" stdDeviation="6"/><feOffset dy="7"/>'
               '<feComponentTransfer><feFuncA type="linear" slope=".6"/></feComponentTransfer>'
               '<feMerge><feMergeNode/><feMergeNode in="rim"/><feMergeNode in="SourceGraphic"/></feMerge></filter>')

INDEX_THEME = "# SPDX-License-Identifier: GPL-3.0-or-later\n" + (make_classic.INDEX_THEME
               .replace("Name=Vilna Classic", "Name=Vilna Classic Dark")
               .replace("Comment=Vilna folders", "Comment=For the dark style: Vilna folders")
               .replace("Inherits=Vilna,", "Inherits=Vilna-Classic,Vilna,"))


def _mix(colour: str, white: float) -> str:
    """colour mixed with white (0: as is, 1: white)."""
    rgb = [int(colour[i:i + 2], 16) for i in (1, 3, 5)]
    return "#%02X%02X%02X" % tuple(round(c + (255 - c) * white) for c in rgb)


def tinta_light_drop(text: str) -> str:
    """Tinta (Denys, 2.12.2026): the same glossy 3D drop as in Vilna Classic,
    but light, a pale tint of the programme's colour, with the sign in that
    colour; no outline."""
    m = re.search(r'<radialGradient id="(rt\d)"[^>]*><stop offset="0" stop-color="(#[0-9A-F]{6})"/>'
                  r'<stop offset=".55" stop-color="(#[0-9A-F]{6})"/><stop offset="1" stop-color="(#[0-9A-F]{6})"/>', text)
    if not m:
        return text
    rid, light, main, dark = m.groups()
    k = rid[1:]
    pale = (f'<radialGradient id="p{k}" cx=".35" cy=".3" r=".8"><stop offset="0" stop-color="#FFFFFF"/>'
            f'<stop offset=".5" stop-color="{_mix(light, .78)}"/><stop offset="1" stop-color="{_mix(main, .45)}"/></radialGradient>')
    text = text.replace(m.group(0), pale + m.group(0), 1)
    text = text.replace(f'fill="url(#r{k})"/>', f'fill="url(#p{k})"/>', 1)
    # the highlight stays white and strong, as on glass
    text = text.replace('stroke="#fff" stroke-width="10" stroke-linecap="round" fill="none" opacity=".45"',
                        'stroke="#fff" stroke-width="10" stroke-linecap="round" fill="none" opacity=".9"')
    return text.replace('fill="#F2E8D5"', f'fill="url(#c{k})"')


def darken(text: str) -> str:
    if LIGHT_SHADOW not in text:
        raise ValueError("make_classic.py changed its shadow filter; update make_classic_dark.py")
    text = text.replace(LIGHT_SHADOW, DARK_SHADOW)
    text = tinta_light_drop(text)
    for light, dark in SWAP:
        text = text.replace(light, dark)
    # Every icon of this theme is new, so each carries its licence (REUSE).
    if not text.startswith("<!-- SPDX"):
        text = "<!-- SPDX-License-Identifier: GPL-3.0-or-later -->\n" + text
    return text


def build() -> dict[str, str]:
    """Every file of the theme: relative path -> text."""
    files = {rel: darken(text) for rel, text in make_classic.build().items() if rel != "index.theme"}
    files["index.theme"] = INDEX_THEME
    return files


def main() -> int:
    out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "Vilna-Classic-Dark")
    for rel, text in build().items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
