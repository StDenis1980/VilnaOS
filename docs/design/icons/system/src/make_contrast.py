#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Контрастні теми значків Vilna (прохання Denys 2.12.2026): Vilna Contrast для
світлого режиму (чорні значки) і Vilna Contrast Dark для темного (білі значки).
Однотонні: кожен значок одного кольору, без градієнтів і тіней, лінії 14 px на
сітці 256 px, тож предмет видно й на 16 px. Ті самі предмети, що й у Vilna
Classic: теки з тими самими емблемами, кошик, диски, програми GNOME і Vilna,
краплі Tinta, аркуші файлів. Намальовано з нуля в коді.

Запуск з docs/design/icons/system:
    python3 src/make_contrast.py Vilna-Contrast
    python3 src/make_contrast.py Vilna-Contrast-Dark
"""
import pathlib
import sys

import classic_apps
import classic_tinta
import make_classic

# Тема -> (колір, назва, опис)
THEMES = {
    "Vilna-Contrast": ("#000000", "Vilna Contrast", "High-contrast Vilna icons in one colour, black, for the light style"),
    "Vilna-Contrast-Dark": ("#FFFFFF", "Vilna Contrast Dark", "High-contrast Vilna icons in one colour, white, for the dark style"),
}

W = 14  # товщина ліній на сітці 256 px


def line(d, c, w=W):
    return f'<path d="{d}" fill="none" stroke="{c}" stroke-width="{w}" stroke-linecap="round" stroke-linejoin="round"/>'


def solid(d, c, extra=""):
    return f'<path d="{d}" fill="{c}"{extra}/>'


def cut(name, body, hole):
    """body without what hole covers (and a gap around it): one colour cannot
    draw one thing over another, so the shape in front cuts the one behind."""
    return (f'<defs><mask id="{name}"><rect width="256" height="256" fill="#fff"/>'
            f'<g fill="#000" stroke="#000" stroke-width="{W * 2}" stroke-linejoin="round">{hole}</g></mask></defs>'
            f'<g mask="url(#{name})">{body}</g>')


FOLDER_D = "M28 72 Q28 52 46 52 H96 Q106 52 112 60 L120 72 H210 Q228 72 228 90 V194 Q228 212 210 212 H46 Q28 212 28 194Z"


def folder(c, emblem=""):
    # контур теки, край передньої стінки і емблема в тих самих місцях, що в Classic
    em = f'<g fill="{c}" transform="translate(128 160) scale(.82) translate(-128 -160)">{emblem}</g>' if emblem else ""
    return line(FOLDER_D, c) + line("M28 104 H228", c) + em


def trash(c, full):
    papers = (line("M92 58 L116 30 L140 54", c, 10) + line("M138 64 L160 30 L180 44", c, 10)) if full else ""
    return (papers + line("M64 84 H192", c) + line("M100 84 V70 Q100 62 108 62 H148 Q156 62 156 70 V84", c, 10)
            + line("M72 84 L84 214 Q85 226 97 226 H159 Q171 226 172 214 L184 84", c)
            + ''.join(line(f"M{x} 110 V198", c, 10) for x in (106, 128, 150)))


def hdd(c):
    return (line("M60 28 H196 Q212 28 212 44 V212 Q212 228 196 228 H60 Q44 228 44 212 V44 Q44 28 60 28Z", c)
            + line("M124 42 A60 60 0 1 0 124.01 42Z", c, 10)
            + solid("M124 90 A12 12 0 1 0 124.01 90Z", c)
            + line("M176 200 L138 124", c, 16)
            + ''.join(solid(f"M{x} {y-6} A6 6 0 1 0 {x+.01} {y-6}Z", c) for x, y in ((62, 46), (194, 46), (62, 210), (194, 210))))


def usb(c):
    return (line("M100 22 H156 V64 H100Z", c, 10) + solid("M114 34 H126 V46 H114Z", c) + solid("M130 34 H142 V46 H130Z", c)
            + line("M96 64 H160 Q178 64 178 82 V210 Q178 228 160 228 H96 Q78 228 78 210 V82 Q78 64 96 64Z", c)
            + solid("M128 184 A12 12 0 1 0 128.01 184Z", c))


def gear_body(c):
    return (line(classic_apps.gear(128, 128, 100, 82, 10), c, 12) + line("M128 88 A40 40 0 1 0 128.01 88Z", c, 12)
            + solid("M128 114 A14 14 0 1 0 128.01 114Z", c))


def apps(c):
    """Icon name -> SVG body, the same programs as classic_apps.apps()."""
    win = "M44 40 H212 Q228 40 228 56 V200 Q228 216 212 216 H44 Q28 216 28 200 V56 Q28 40 44 40Z"
    folder_plain = folder(c)
    cloud = "M118 228 Q92 228 92 204 Q92 182 116 180 Q122 152 152 152 Q176 152 186 172 Q192 168 200 168 Q228 168 232 196 Q246 202 244 216 Q242 228 226 228Z"
    small_hdd = f'<g transform="translate(16 8) scale(.72)">{hdd(c)}</g>'
    unknown = (line("M36 54 H220 V208 H36Z", c) + line("M36 86 H220", c, 10)
               + ''.join(solid(f"M{x} 64 A7 7 0 1 0 {x}.01 64Z", c) for x in (150, 176, 202)))
    return {
        "org.gnome.Nautilus": folder_plain,
        "org.gnome.Settings": gear_body(c),
        "org.gnome.Software": (line("M96 84 V66 Q96 36 128 36 Q160 36 160 66 V84", c, 12)
                               + line("M50 84 H206 L194 212 Q192 226 178 226 H78 Q64 226 62 212Z", c)
                               + solid(classic_apps.sparkle(128, 162, 42), c)),
        "org.gnome.Ptyxis": line(win, c) + line("M28 74 H228", c, 10) + line("M62 112 L96 138 L62 164", c, 16) + line("M114 168 H166", c, 14),
        "org.gnome.TextEditor": (line("M62 30 H160 L196 66 V222 Q196 228 190 228 H68 Q62 228 62 222Z", c)
                                 + line("M160 30 V66 H196", c, 10)
                                 + ''.join(line(f"M84 {y} H{84+w}", c, 10) for y, w in ((96, 86), (124, 70), (152, 86), (180, 52)))),
        "org.gnome.Loupe": (line("M44 46 H212 Q226 46 226 60 V196 Q226 210 212 210 H44 Q30 210 30 196 V60 Q30 46 44 46Z", c)
                            + solid("M38 202 L98 128 L142 172 L164 150 L218 202Z", c)
                            + solid("M172 76 A18 18 0 1 0 172.01 76Z", c)),
        "org.gnome.Calculator": (line("M76 22 H180 Q198 22 198 40 V216 Q198 234 180 234 H76 Q58 234 58 216 V40 Q58 22 76 22Z", c)
                                 + line("M80 48 H176 V86 H80Z", c, 10)
                                 + ''.join(solid(f"M{82+col*34} {108+row*36} h24 v24 h-24Z", c, ' rx="5"') for row in range(3) for col in range(3))),
        "org.gnome.clocks": (line("M128 26 A102 102 0 1 0 128.01 26Z", c)
                             + ''.join(solid(f"M125 44 h6 v{16 if i % 3 == 0 else 8} h-6Z", c, f' transform="rotate({i*30} 128 128)"') for i in range(12))
                             + line("M128 128 L128 76", c, 14) + line("M128 128 L170 150", c, 12)
                             + solid("M128 116 A12 12 0 1 0 128.01 116Z", c)),
        "org.gnome.Weather": _weather(c),
        "org.gnome.SystemMonitor": (line("M44 38 H212 Q226 38 226 52 V170 Q226 184 212 184 H44 Q30 184 30 170 V52 Q30 38 44 38Z", c)
                                    + line("M52 150 L82 120 L104 136 L128 86 L154 120 L176 100 L204 70", c, 12)
                                    + line("M128 184 V208 M84 214 H172", c)),
        "org.gnome.DiskUtility": cut("du", small_hdd, '<path d="M170 172 A40 40 0 1 0 170.01 172Z"/>')
                                 + line("M170 172 A40 40 0 1 0 170.01 172Z", c, 12) + line("M200 212 L228 238", c, 18),
        "org.gnome.Shell.Extensions": (''.join(line(f"M{x+18} {y} H{x+54} Q{x+72} {y} {x+72} {y+18} V{y+54} Q{x+72} {y+72} {x+54} {y+72} H{x+18} Q{x} {y+72} {x} {y+54} V{y+18} Q{x} {y}  {x+18} {y}Z", c)
                                           for x, y in ((38, 38), (38, 146), (146, 38)))
                                       + '<g transform="rotate(8 182 182)">' + line("M164 146 H200 Q218 146 218 164 V200 Q218 218 200 218 H164 Q146 218 146 200 V164 Q146 146 164 146Z", c)
                                       + line("M182 168 V196 M168 182 H196", c, 12) + '</g>'),
        "application-x-executable": unknown,
        "application-default-icon": unknown,
        "vilna-backup": (cut("bk", ''.join(line(f"M60 {y} H178 Q194 {y} 194 {y+16} Q194 {y+32} 178 {y+32} H60 Q44 {y+32} 44 {y+16} Q44 {y} 60 {y}Z", c, 12)
                                           for y in (36, 84, 132)), '<path d="M182 128 A50 50 0 1 0 182.01 128Z"/>')
                         + line("M182 136 A42 42 0 1 1 146 156", c, 12) + solid("M134 138 L162 148 L140 168Z", c)
                         + line("M182 154 V180 L198 190", c, 10)),
        "vilna-installer": (line("M60 40 H196 Q210 40 210 54 V156 H46 V54 Q46 40 60 40Z", c)
                            + line("M22 170 H234 L224 190 Q221 196 214 196 H42 Q35 196 32 190Z", c)
                            + solid("M116 62 H140 V92 H158 L128 126 L98 92 H116Z", c)),
        "vilna-permissions": (line("M128 26 L212 58 V122 Q212 190 128 230 Q44 190 44 122 V58Z", c)
                              + line("M90 128 L118 156 L168 100", c, 18)),
        "vilna-cloud-folders": (cut("cf", f'<g transform="translate(-8 -18) scale(.9)">{folder_plain}</g>', f'<path d="{cloud}"/>')
                                + line(cloud, c, 12) + line("M168 188 V212 M156 200 L168 212 L180 200", c, 10)),
    }


def _weather(c):
    sun = line("M104 46 A52 52 0 1 0 104.01 46Z", c) + ''.join(
        f'<g transform="rotate({a} 104 98)">{line("M104 14 V28", c, 12)}</g>' for a in range(0, 360, 45))
    cloud_d = "M80 206 Q48 206 48 178 Q48 152 76 150 Q82 118 116 118 Q144 118 154 142 Q160 138 170 138 Q204 138 208 172 Q228 178 226 196 Q224 212 204 212 H80Z"
    return cut("wx", sun, f'<path d="{cloud_d}"/>') + line(cloud_d, c)


def drop_d(cx, cy, s):
    return (f"M{cx} {cy-s} C{cx+s*.55} {cy-s*.25} {cx+s*.75} {cy+s*.15} {cx+s*.75} {cy+s*.4} "
            f"A{s*.75} {s*.75} 0 1 1 {cx-s*.75} {cy+s*.4} C{cx-s*.75} {cy+s*.15} {cx-s*.55} {cy-s*.25} {cx} {cy-s}Z")


def one_colour(sym, c):
    """A Tinta sign in one colour: its white highlight goes, and the lines it
    draws over itself (the envelope flap) take the colour of the background."""
    back = "#FFFFFF" if c == "#000000" else "#000000"
    return (sym.replace('fill="#fff" opacity=".45"', 'fill="none"')
            .replace('stroke="#fff" stroke-opacity=".55"', f'stroke="{back}"'))


def tinta_apps(c):
    return {aid: line(drop_d(128, 118, 100), c) + one_colour(classic_tinta.symbol(name, c, 86, 116, 84), c)
            for aid, name, *_ in classic_tinta.APPS}


def tinta_mimetypes(c):
    sheet = line("M60 26 H166 L204 64 V226 Q204 232 198 232 H66 Q60 232 60 226Z", c) + line("M166 26 V64 H204", c, 10)
    out = {}
    for icon, name in classic_tinta.MIMETYPES.items():
        out[icon] = sheet + one_colour(classic_tinta.symbol(name, c, 84, 90, 96), c)
    return out


def svg(name, body):
    return ("<!-- SPDX-License-Identifier: GPL-3.0-or-later -->\n"
            f'<svg xmlns="http://www.w3.org/2000/svg" width="256" height="256" viewBox="0 0 256 256"><title>{name}</title>{body}</svg>\n')


def index_theme(theme):
    _, name, comment = THEMES[theme]
    return "# SPDX-License-Identifier: GPL-3.0-or-later\n" + make_classic.INDEX_THEME.replace("Name=Vilna Classic", f"Name={name}").replace(
        make_classic.INDEX_THEME.splitlines()[2], f"Comment={comment}")


def build(theme="Vilna-Contrast") -> dict[str, str]:
    """Every file of the theme: relative path -> text."""
    c = THEMES[theme][0]
    files = {"index.theme": index_theme(theme)}
    places = {
        "folder": folder(c),
        "user-home": folder(c, make_classic.HOME),
        "folder-documents": folder(c, make_classic.DOCS),
        "folder-download": folder(c, make_classic.DOWN),
        "folder-music": folder(c, make_classic.MUSIC),
        "folder-pictures": folder(c, make_classic.PICS),
        "folder-videos": folder(c, make_classic.VIDEO),
        "user-desktop": folder(c, make_classic.DESK),
        "folder-templates": folder(c, make_classic.TEMPL),
        "folder-publicshare": folder(c, make_classic.SHARE),
        "user-trash": trash(c, False),
        "user-trash-full": trash(c, True),
    }
    for name, body in places.items():
        files[f"scalable/places/{name}.svg"] = svg(name, body)
    files["scalable/devices/drive-harddisk.svg"] = svg("drive-harddisk", hdd(c))
    files["scalable/devices/drive-removable-media.svg"] = svg("drive-removable-media", usb(c))
    for name, body in {**apps(c), **tinta_apps(c)}.items():
        files[f"scalable/apps/{name}.svg"] = svg(name, body)
    for name, body in tinta_mimetypes(c).items():
        files[f"scalable/mimetypes/{name}.svg"] = svg(name, body)
    return files


def main() -> int:
    theme = sys.argv[1] if len(sys.argv) > 1 else "Vilna-Contrast"
    out = pathlib.Path(theme)
    if out.name not in THEMES:
        print(f"unknown theme {out.name}, expected one of {sorted(THEMES)}", file=sys.stderr)
        return 2
    for rel, text in build(out.name).items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
