#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Тема значків Vilna Classic Dark: ті самі предмети, що й у Vilna Classic, для
темного режиму GNOME (прохання Denys 2.12.2026). Нічні сині тіла предметів
(калькулятор, термінал, задня стінка теки, флешка) світлішають, щоб не
зливатися з темним доком, а під кожним предметом, крім тіні, тонкий світлий
обідок. Розширення Vilna вмикає цю тему разом із темним режимом.

Запуск з docs/design/icons/system:
    python3 src/make_classic_dark.py Vilna-Classic-Dark
"""
import pathlib
import sys

import make_classic

# Нічні сині тіла предметів -> світліші. Чорнило (#1F345C) на папері,
# циферблаті й екрані лишається, бо там тло світле.
DARK_COLOURS = {
    "#162A4F": "#2E4F8C",  # низ задньої стінки теки, флешка, Копії
    "#2A4A85": "#4467A8",  # верх задньої стінки теки
    "#14243F": "#2C4A80",  # калькулятор, низ «ночі»
    "#34558F": "#5878B8",  # верх «ночі»
    "#0D1830": "#24407A",  # основа термінала
}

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


def darken(text: str) -> str:
    if LIGHT_SHADOW not in text:
        raise ValueError("make_classic.py changed its shadow filter; update make_classic_dark.py")
    text = text.replace(LIGHT_SHADOW, DARK_SHADOW)
    for light, dark in DARK_COLOURS.items():
        text = text.replace(f'"{light}"', f'"{dark}"')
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
