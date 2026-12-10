# Екран завантаження: графіка Дмитра Сізьміна

Автор: **Дмитро Сізьмін**. Ліцензія: [CC-BY-SA-4.0](../../../LICENSES/CC-BY-SA-4.0.txt) (письмова згода автора від 16.11.2026).

| Файл | Що це |
| --- | --- |
| `logo/vilna-logo-01.png` … `-60.png` | 60 кадрів появи логотипа (мазок → коло → ластівка), 1,6 с |
| `logo@2x/` | Ті самі кадри вдвічі більші, для HiDPI |
| `dots-120x35.png` | Три вузли під логотипом |
| `blavet/` | Шар Blavet, хвиля 4 (10.12.2026), див. нижче |

## `blavet/`

Усе для кадру 1920×1080, крім тла файли вдвічі більші. Джерело: `vilna-khvylia4-1-plymouth.zip` Дмитра, а не копії зі спільної теки проєкту (вони мають C2PA-маніфест сховища).

| Файл | Звідки | Що змінено |
| --- | --- | --- |
| `background-1920x1080.png` | `background/vilna-boot-background-fixed-1920x1080.png` | нічого; виправлений Дмитром наш фон (рішення Denys 10.12.2026) |
| `corner-bl.png`, `corner-tr.png` | `corners/blavet-corner-{bl,tr}@2x.png` | обрізано до пікселів кута (в оригіналі повний кадр 3840×2160); місця на кадрі 1920×1080: (11, 675) і (1482, 5) |
| `label.png` | `label/blavet-label@2x.png` | нічого |
| `field.png`, `field-error.png` | `luks/luks-field{,-error}@2x.png` | нічого |
| `bullet.png`, `caret.png` | `luks/luks-{bullet,caret}@2x.png` | нічого |

Це джерела; тему з них збирає `image/plymouth/make_theme.py` ([опис](../../../image/plymouth/README.md)).
