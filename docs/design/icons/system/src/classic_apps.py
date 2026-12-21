# SPDX-License-Identifier: GPL-3.0-or-later
"""Значки програм для Vilna Classic (рішення Denys 1.12.2026, напрям B «предмет»):
кожна програма — справжній предмет з об'ємом, відблиском і м'якою тінню, як теки
й кошик цієї теми. Тема має перевагу над hicolor, куди програми, зокрема Flatpak,
кладуть свої значки, тож док, огляд і Alt+Tab показують ці. Чужих торгових марок
(Firefox, KeePassXC, VPN тощо) не малюємо. Намальовано з нуля в коді.
make_classic.py додає ці значки в тему через apps()."""
import math

EXTRA = '''<defs>
<linearGradient id="tile" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFDF8"/><stop offset="1" stop-color="#EADFC9"/></linearGradient>
<linearGradient id="night" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#34558F"/><stop offset="1" stop-color="#14243F"/></linearGradient>
<radialGradient id="sun" cx=".4" cy=".35" r=".7"><stop offset="0" stop-color="#FFF1C2"/><stop offset=".5" stop-color="#F5C24A"/><stop offset="1" stop-color="#E08A2A"/></radialGradient>
<linearGradient id="cloud" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFFFFF"/><stop offset="1" stop-color="#C9D6F2"/></linearGradient>
<linearGradient id="orange" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FFB46A"/><stop offset="1" stop-color="#D9722A"/></linearGradient>
<radialGradient id="face" cx=".45" cy=".4" r=".7"><stop offset="0" stop-color="#FFFFFF"/><stop offset="1" stop-color="#EFE5D0"/></radialGradient>
</defs>'''

G = '<g filter="url(#sh)">'

def gloss_rect(x, y, w, h, r):
    return f'<path d="M{x} {y+r} Q{x} {y} {x+r} {y} H{x+w-r} Q{x+w} {y} {x+w} {y+r} V{y+h*0.42} Q{x+w/2} {y+h*0.34} {x} {y+h*0.42}Z" fill="url(#gloss)" opacity=".8"/>'

TEXT = (G +
  '<rect x="58" y="30" width="140" height="190" rx="10" fill="url(#paper)" stroke="#CDBF9F" stroke-width="2"/>'
  + ''.join(f'<rect x="78" y="{y}" width="{w}" height="8" rx="4" fill="#1F345C" opacity=".75"/>' for y, w in [(62,100),(84,88),(106,96),(128,70),(150,92)]) +
  '<g transform="rotate(38 170 170)"><rect x="156" y="70" width="28" height="120" rx="4" fill="url(#gold)"/>'
  '<rect x="156" y="70" width="28" height="18" rx="4" fill="url(#orange)"/><rect x="156" y="86" width="28" height="6" fill="url(#metal)"/>'
  '<path d="M156 190 L170 222 L184 190Z" fill="#F2E8D5"/><path d="M165 211 L170 222 L175 211Z" fill="#1F345C"/></g>'
  '</g>')

CALC = (G +
  '<rect x="54" y="24" width="148" height="208" rx="18" fill="#14243F"/>'
  '<rect x="54" y="20" width="148" height="206" rx="18" fill="url(#night)"/>'
  + gloss_rect(54, 20, 148, 206, 18) +
  '<rect x="70" y="38" width="116" height="44" rx="6" fill="#DDE8D0"/><rect x="70" y="38" width="116" height="10" rx="5" fill="#000" opacity=".08"/>'
  '<text x="178" y="72" font-family="sans-serif" font-size="28" font-weight="700" fill="#1F345C" text-anchor="end">128</text>'
  + ''.join(f'<rect x="{70+c*31}" y="{96+r*31}" width="24" height="24" rx="6" fill="{"url(#gold)" if c==3 else "url(#metalv)"}"/>' for r in range(4) for c in range(4)) +
  '</g>')

CLOCK = (G +
  '<circle cx="128" cy="128" r="100" fill="url(#metal)"/>'
  '<circle cx="128" cy="128" r="86" fill="url(#face)" stroke="#7D879A" stroke-width="2"/>'
  + ''.join(f'<rect x="125" y="50" width="6" height="{16 if i%3==0 else 9}" rx="3" fill="#1F345C" transform="rotate({i*30} 128 128)"/>' for i in range(12)) +
  '<rect x="122" y="76" width="12" height="58" rx="6" fill="#1F345C" transform="rotate(-50 128 128)"/>'
  '<rect x="123" y="62" width="10" height="72" rx="5" fill="#2D6BFF" transform="rotate(62 128 128)"/>'
  '<rect x="126.5" y="58" width="3" height="86" rx="1.5" fill="#F0963A" transform="rotate(160 128 128)"/>'
  '<circle cx="128" cy="128" r="9" fill="url(#gold)"/>'
  '<path d="M60 92 A80 80 0 0 1 150 46" stroke="#fff" stroke-width="7" stroke-linecap="round" fill="none" opacity=".7"/>'
  '</g>')

WEATHER = (G +
  '<circle cx="104" cy="98" r="58" fill="url(#sun)"/>'
  '<circle cx="88" cy="80" r="16" fill="#fff" opacity=".5"/>'
  '<path d="M80 200 Q48 200 48 172 Q48 146 76 144 Q82 112 116 112 Q144 112 154 136 Q160 132 170 132 Q204 132 208 166 Q228 172 226 190 Q224 206 204 206 H80Z" fill="url(#cloud)" stroke="#AFC1E8" stroke-width="2"/>'
  '<path d="M70 158 Q84 128 116 126" stroke="#fff" stroke-width="6" stroke-linecap="round" fill="none" opacity=".9"/>'
  '</g>')

def gear(cx, cy, R, r, n):
    pts = []
    for i in range(n * 4):
        a = 2 * math.pi * i / (n * 4)
        rad = R if (i % 4) in (1, 2) else r
        pts.append(f'{cx + rad*math.cos(a):.1f} {cy + rad*math.sin(a):.1f}')
    return 'M' + ' L'.join(pts) + 'Z'

SETTINGS = (G +
  f'<path d="{gear(128,132,98,80,10)}" fill="#5C6678"/>'
  f'<path d="{gear(128,128,98,80,10)}" fill="url(#metal)" stroke="#7D879A" stroke-width="2"/>'
  '<circle cx="128" cy="128" r="56" fill="url(#metalv)" stroke="#8A94A6" stroke-width="2"/>'
  '<circle cx="128" cy="128" r="34" fill="url(#blue)"/>'
  '<circle cx="128" cy="128" r="14" fill="url(#gold)"/>'
  '<path d="M104 112 A30 30 0 0 1 140 100" stroke="#fff" stroke-width="5" stroke-linecap="round" fill="none" opacity=".7"/>'
  '</g>')

def sparkle(cx, cy, r):
    """Чотирипроменева зірка-іскра (знак «Крамниці»)."""
    k = r * 0.18
    return (f'M{cx} {cy-r} Q{cx+k} {cy-k} {cx+r} {cy} Q{cx+k} {cy+k} {cx} {cy+r} '
            f'Q{cx-k} {cy+k} {cx-r} {cy} Q{cx-k} {cy-k} {cx} {cy-r}Z')

# «Крамниця» (магазин, ADR 0037; Denys 2.12.2026 обрав торбинку A): синя торбинка,
# нічна ручка, золота іскра.
SOFTWARE = (G +
  '<path d="M96 84 V64 Q96 34 128 34 Q160 34 160 64 V84" fill="none" stroke="#1F345C" stroke-width="12" stroke-linecap="round"/>'
  '<path d="M48 82 H208 L196 212 Q194 228 178 228 H78 Q62 228 60 212Z" fill="url(#blue)"/>'
  '<path d="M48 82 H208 L204 122 Q128 108 52 122Z" fill="url(#gloss)" opacity=".8"/>'
  '<circle cx="96" cy="96" r="7" fill="#1F345C"/><circle cx="160" cy="96" r="7" fill="#1F345C"/>'
  f'<path d="{sparkle(128, 164, 44)}" fill="url(#gold)"/>'
  '</g>')

TERMINAL = (G +
  '<rect x="28" y="44" width="200" height="168" rx="16" fill="#0D1830"/>'
  '<rect x="28" y="40" width="200" height="168" rx="16" fill="url(#night)"/>'
  '<rect x="28" y="40" width="200" height="30" rx="16" fill="url(#metalv)"/><rect x="28" y="58" width="200" height="12" fill="url(#metalv)"/>'
  '<circle cx="48" cy="55" r="6" fill="#F0963A"/><circle cx="66" cy="55" r="6" fill="#F5C24A"/>'
  '<path d="M58 106 L92 132 L58 158" stroke="url(#gold)" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
  '<rect x="108" y="150" width="56" height="12" rx="6" fill="#9DBBFF"/>'
  '<path d="M28 70 H228 V110 Q128 96 28 110Z" fill="#fff" opacity=".08"/>'
  '</g>')

PHOTO = (G +
  '<rect x="34" y="44" width="188" height="160" rx="10" fill="url(#metal)"/>'
  '<rect x="46" y="56" width="164" height="136" rx="4" fill="#9DBBFF"/>'
  '<rect x="46" y="56" width="164" height="136" rx="4" fill="url(#gloss)" opacity=".5"/>'
  '<circle cx="172" cy="92" r="16" fill="url(#sun)"/>'
  '<path d="M46 192 V160 L96 110 L140 154 L162 134 L210 182 V192Z" fill="#1F345C"/>'
  '<path d="M96 110 L110 124 L100 128 L88 120Z" fill="#F2E8D5"/>'
  '</g>')


BACKUP = (G +
  ''.join(f'<rect x="44" y="{y+6}" width="150" height="40" rx="14" fill="#162A4F"/>'
          f'<rect x="44" y="{y}" width="150" height="40" rx="14" fill="url(#blue)"/>'
          f'<rect x="54" y="{y+4}" width="130" height="12" rx="6" fill="#fff" opacity=".35"/>'
          f'<rect x="100" y="{y+18}" width="38" height="7" rx="3.5" fill="#1F345C" opacity=".6"/>'
          for y in (130, 84, 38)) +
  '<circle cx="182" cy="178" r="50" fill="url(#gold)" stroke="#B37A18" stroke-width="3"/>'
  '<path d="M156 178 A26 26 0 1 0 166 158" fill="none" stroke="#1F345C" stroke-width="10" stroke-linecap="round"/>'
  '<path d="M150 146 L172 150 L162 170Z" fill="#1F345C"/>'
  '<path d="M182 164 V180 L194 188" fill="none" stroke="#1F345C" stroke-width="7" stroke-linecap="round"/>'
  '<path d="M148 160 A40 40 0 0 1 196 136" stroke="#fff" stroke-width="5" stroke-linecap="round" fill="none" opacity=".6"/>'
  '</g>')

INSTALLER = (G +
  '<rect x="46" y="40" width="164" height="118" rx="10" fill="url(#metal)"/>'
  '<rect x="56" y="50" width="144" height="98" rx="4" fill="url(#night)"/>'
  '<path d="M56 50 H200 V84 Q128 74 56 84Z" fill="#fff" opacity=".1"/>'
  '<path d="M116 64 H140 V90 H156 L128 120 L100 90 H116Z" fill="url(#gold)"/>'
  '<rect x="80" y="128" width="96" height="8" rx="4" fill="#34558F"/><rect x="80" y="128" width="60" height="8" rx="4" fill="#9DBBFF"/>'
  '<path d="M22 166 H234 L222 188 Q220 194 212 194 H44 Q36 194 34 188Z" fill="url(#metalv)" stroke="#8A94A6" stroke-width="2"/>'
  '<rect x="108" y="166" width="40" height="7" rx="3.5" fill="#8A94A6"/>'
  '</g>')

PERMISSIONS = (G +
  '<path d="M128 26 L214 58 V122 Q214 190 128 230 Q42 190 42 122 V58Z" fill="url(#gold)"/>'
  '<path d="M128 40 L200 67 V122 Q200 180 128 214 Q56 180 56 122 V67Z" fill="url(#blue)"/>'
  '<path d="M128 40 L200 67 V104 Q128 90 56 104 V67Z" fill="url(#gloss)" opacity=".8"/>'
  '<path d="M92 128 L118 154 L168 100" fill="none" stroke="#F2E8D5" stroke-width="18" stroke-linecap="round" stroke-linejoin="round"/>'
  '</g>')

# Хмара більша, ніж була (погляд 4.12.2026): на 24 px її видно, і значок не
# плутається з Файлами; темніший обідок відділяє її від світлої теки Classic Dark.
CLOUD_FOLDER_CLOUD = ('<g filter="url(#sh)" transform="translate(246 234) scale(1.3) translate(-244 -228)">'
  '<path d="M118 228 Q92 228 92 204 Q92 182 116 180 Q122 152 152 152 Q176 152 186 172 Q192 168 200 168 Q228 168 232 196 Q246 202 244 216 Q242 228 226 228Z"'
  ' fill="url(#cloud)" stroke="#6F8FD6" stroke-width="3"/>'
  '<path d="M106 196 Q118 170 150 166" stroke="#fff" stroke-width="5" stroke-linecap="round" fill="none"/>'
  '<path d="M168 186 V212 M155 199 L168 212 L181 199" stroke="#2D6BFF" stroke-width="8" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
  '</g>')

MONITOR = (G +
  '<rect x="30" y="38" width="196" height="146" rx="12" fill="url(#metal)"/>'
  '<rect x="42" y="50" width="172" height="122" rx="4" fill="url(#night)"/>'
  + ''.join(f'<path d="M42 {y} H214" stroke="#34558F" stroke-width="1.5"/>' for y in (80, 110, 140)) +
  '<path d="M50 150 L78 128 L98 140 L124 86 L150 118 L172 100 L206 70" fill="none" stroke="url(#gold)" stroke-width="7" stroke-linecap="round" stroke-linejoin="round"/>'
  '<path d="M50 160 L82 152 L110 156 L140 146 L170 150 L206 138" fill="none" stroke="#9DBBFF" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>'
  '<path d="M42 50 H214 V88 Q128 76 42 88Z" fill="#fff" opacity=".08"/>'
  '<rect x="112" y="184" width="32" height="20" fill="url(#metalv)"/>'
  '<rect x="78" y="202" width="100" height="14" rx="7" fill="url(#metalv)" stroke="#8A94A6" stroke-width="1.5"/>'
  '</g>')

MAGNIFIER = ('<g filter="url(#sh)">'
  '<path d="M196 200 L232 236" stroke="url(#gold)" stroke-width="18" stroke-linecap="round"/>'
  '<circle cx="176" cy="180" r="38" fill="#fff" fill-opacity=".35" stroke="url(#metal)" stroke-width="12"/>'
  '<path d="M156 166 A24 24 0 0 1 180 152" stroke="#fff" stroke-width="5" stroke-linecap="round" fill="none"/>'
  '</g>')

# Деталь пазла для «Extensions» (org.gnome.Shell.Extensions): сюди відкривається
# вікно налаштувань розширення Vilna, тож у доці стояв чужий зелений пазл GNOME.
# Синя деталь із золотою іскрою, як торбинка «Крамниці».
PUZZLE_PATH = ("M80 72 H112 C112 60 104 58 104 46 C104 34 114 28 128 28 C142 28 152 34 152 46 C152 58 144 60 144 72 H176 Q184 72 184 80 "
               "V108 C196 108 198 100 208 100 C220 100 226 110 226 124 C226 138 220 148 208 148 C198 148 196 140 184 140 "
               "V176 Q184 184 176 184 H80 Q72 184 72 176 V80 Q72 72 80 72Z")
# The piece (x 72..226, y 28..184) is moved so that it sits in the middle of
# the 256 square; the spark is in the middle of its square body.
PUZZLE_SHIFT = 'translate(-21 22)'
PUZZLE = (G + f'<g transform="{PUZZLE_SHIFT}">'
  f'<path d="{PUZZLE_PATH}" transform="translate(0 8)" fill="#162A4F"/>'
  f'<path d="{PUZZLE_PATH}" fill="url(#blue)"/>'
  f'<path d="{PUZZLE_PATH}" fill="url(#gloss)" opacity=".35"/>'
  f'<path d="{sparkle(128, 128, 28)}" fill="url(#gold)"/>'
  '</g></g>')

# Запасний значок для програми без свого: порожнє вікно. Кнопки заголовка
# справа й кружечками, як у GNOME (згорнути, розгорнути, закрити), а не зліва,
# як у macOS. Тема Vilna Classic дає його під назвами, до яких GNOME вдається,
# коли значка програми немає (`application-x-executable`, `application-default-icon`).
UNKNOWN = (G +
  '<rect x="36" y="50" width="184" height="164" rx="16" fill="#14243F"/>'
  '<rect x="36" y="44" width="184" height="164" rx="16" fill="url(#tile)" stroke="#CDBF9F" stroke-width="2"/>'
  '<path d="M36 60 Q36 44 52 44 H204 Q220 44 220 60 V82 H36Z" fill="url(#night)"/>'
  '<rect x="54" y="60" width="52" height="7" rx="3.5" fill="#fff" opacity=".45"/>'
  '<circle cx="150" cy="63" r="10" fill="#fff" opacity=".16"/><circle cx="174" cy="63" r="10" fill="#fff" opacity=".16"/>'
  '<circle cx="198" cy="63" r="10" fill="#fff" opacity=".16"/>'
  '<path d="M145 67 H155" stroke="#fff" stroke-width="3" stroke-linecap="round"/>'
  '<rect x="169.5" y="58.5" width="9" height="9" rx="1.5" fill="none" stroke="#fff" stroke-width="3"/>'
  '<path d="M193 58 L203 68 M203 58 L193 68" stroke="#fff" stroke-width="3" stroke-linecap="round"/>'
  '</g>')


def apps(folder, hdd):
    """Icon name -> (Ukrainian name for the preview, SVG body). folder and hdd
    come from make_classic.py, so the Files and Disks icons match the theme."""
    return {
        "org.gnome.Nautilus": ("Файли", folder()),
        "org.gnome.Settings": ("Налаштування", SETTINGS),
        "org.gnome.Software": ("Крамниця", SOFTWARE),
        "org.gnome.Ptyxis": ("Термінал", TERMINAL),
        "org.gnome.TextEditor": ("Текстовий редактор", TEXT),
        "org.gnome.Loupe": ("Перегляд зображень", PHOTO),
        "org.gnome.Calculator": ("Калькулятор", CALC),
        "org.gnome.clocks": ("Годинник", CLOCK),
        "org.gnome.Weather": ("Погода", WEATHER),
        "org.gnome.SystemMonitor": ("Системний монітор", MONITOR),
        "org.gnome.DiskUtility": ("Диски", f'<g transform="translate(16 8) scale(.8)">{hdd}</g>' + MAGNIFIER),
        "org.gnome.Shell.Extensions": ("Розширення", PUZZLE),
        "application-x-executable": ("Невідома програма", UNKNOWN),
        "application-default-icon": ("Невідома програма", UNKNOWN),
        "vilna-backup": ("Копії", BACKUP),
        "vilna-installer": ("Встановлення", INSTALLER),
        "vilna-permissions": ("Дозволи", PERMISSIONS),
        "vilna-cloud-folders": ("Хмарні теки", f'<g transform="translate(-4 -22) scale(.84)">{folder()}</g>' + CLOUD_FOLDER_CLOUD),
    }
