# Тема значків Vilna

Тема `Vilna` для GNOME (пакет `vilna-icon-theme`, рішення Denys 23.11.2026: «теки + symbolic Vilna»). Свої значки малюємо лише там, де їх видно найбільше і де вони про Vilna. Усе інше тема бере з Adwaita (`Inherits=Adwaita,hicolor`), тож жоден значок GNOME не зникає.

| Що | Значки | Тека |
|---|---|---|
| Теки | `folder`, `user-home`, `user-desktop`, `folder-documents`, `folder-download`, `folder-music`, `folder-pictures`, `folder-videos`, `folder-templates`, `folder-publicshare` | `scalable/places` |
| Кошик | `user-trash`, `user-trash-full` | `scalable/places` |
| Диски | `drive-harddisk`, `drive-removable-media` | `scalable/devices` |
| Gloxi і Sandro (symbolic) | `vilna-masked`, `vilna-local`, `vilna-cloud`, `vilna-risk-0` … `vilna-risk-4` | `symbolic/status` |
| | `vilna-consent`, `vilna-key`, `vilna-model`, `vilna-mic` | `symbolic/actions` |
| Хмарні теки: стан теки у Файлах (symbolic і кольорові значки) | `emblem-vilna-cloud-local` (на пристрої), `-ondemand` (на вимогу), `-only` (лише в хмарі), `-syncing`, `-error` | `symbolic/emblems`, `scalable/emblems` |
| Хмарні теки: порожні сторінки вікна (сітка 64) | `vilna-cloud-folders-empty`, `vilna-cloud-folders-first-sync` | `symbolic/status` |
| «Крамниця»: торбинка й знаки 11 розділів (4.12.2026, ADR 0037 етап 4б) | `org.gnome.Software`; `vilna-store-work`, `-ai`, `-development`, `-internet`, `-creativity`, `-music`, `-games`, `-learning`, `-privacy`, `-system`, `-other` — портфель, іскри, дужки, хмаринка розмови, олівець, нота, пульт, книжка, замок, шестерня, три крапки | `symbolic/apps`, `symbolic/categories` |

Стиль тек: задня стінка нічна синя `#1F345C`, аркуш кремовий `#F2E8D5`, передня стінка — градієнт синього `#5B8CFF → #2D6BFF`, по верхньому краю золота смуга `#F5C24A → #F0963A`, емблема кремова. Symbolic-значки мають 16×16 і один колір, як в Adwaita: GNOME сам перефарбовує їх під світлу й темну тему. Рівні ризику (13.12.2026): чотири ромби знака Sandro, рівно стільки з них суцільні, скільки номер рівня (R0 — усі контурні, R4 — усі суцільні). Емблеми хмарних тек (4.12.2026) відрізняються формою, не кольором: повна хмара з галочкою, контур зі стрілкою вниз, порожній контур, стрілки вгору й униз, знак оклику. «Хмарні теки» ставлять їх на теки через `gio set … metadata::emblems vilna-cloud-…`, а `vilna-windisk` — на теку диска Windows, де є файли лише в хмарі.

## Vilna Classic

Друга тема на вибір (`Vilna-Classic`, прохання Denys 23.11.2026): ті самі теки, кошик і диски, але як справжні предмети в стилі старих настільних систем. Теки скляні, з папером усередині й витисненою емблемою, кошик металевий, диск сталевий з дзеркальною пластиною, і під кожним предметом м'яка тінь. Значки 256×256 малює `src/make_classic.py`. Symbolic-значки тема бере з Vilna (`Inherits=Vilna,Adwaita,hicolor`). За замовчуванням стоїть плоска Vilna, а Classic вмикається так:

```sh
gsettings set org.gnome.desktop.interface icon-theme 'Vilna-Classic'
```

### Значки програм

Vilna Classic малює й значки програм у тому самому стилі, справжніми предметами (рішення Denys 1.12.2026, напрям «предмет»). Тема має перевагу над `hicolor`, куди програми, зокрема Flatpak, кладуть свої значки, тож док, огляд програм і Alt+Tab показують значок Vilna. Саму програму не змінюємо. Значки малює `src/classic_apps.py`, тека `scalable/apps`.

| Програми | Значки |
|---|---|
| GNOME | `org.gnome.Nautilus`, `org.gnome.Settings`, `org.gnome.Software`, `org.gnome.Ptyxis`, `org.gnome.TextEditor`, `org.gnome.Loupe`, `org.gnome.Calculator`, `org.gnome.clocks`, `org.gnome.Weather`, `org.gnome.SystemMonitor`, `org.gnome.DiskUtility`, `org.gnome.Shell.Extensions` (три сині плитки й золота з плюсом), `application-x-executable` і `application-default-icon` (запасний значок: порожнє вікно з кнопками заголовка справа, коли в програми немає свого) |
| Vilna | `vilna-backup` (Копії), `vilna-installer` (Встановлення), `vilna-permissions` (Дозволи), `vilna-cloud-folders` (Хмарні теки) |

Сову Gloxi не перемальовуємо: вона вже предмет і знак Gloxi. Логотипів інших компаній (Firefox, KeePassXC, Proton VPN, Mullvad, NetBird, програми з магазину) не малюємо: це торгові марки, тож вони лишаються як є. Tinta Office (рішення Denys 1.12.2026, `src/classic_tinta.py`): програми — велика глянцева крапля чорнила кольору програми зі знаком усередині (`io.github.stdenis1980.tintatexto`, `tintacalculo`, `tintapresenta`, `tintapdf`, `ibercorreo`), а файли — кремовий аркуш зі знаком і чорнильною плямою (`x-office-document`, `x-office-spreadsheet`, `x-office-presentation`, `application-pdf`, `message-rfc822`, тека `scalable/mimetypes`). Код Tinta не змінюємо, тож поза Вільною вона має свої плитки. Плоска тема Vilna значків програм не має, вони там з Adwaita.

## Світлий і темний режим, контрастні значки

Прохання Denys 2.12.2026. GNOME має одну тему значків на обидва режими й під темний перефарбовує лише symbolic-значки, тож кольорові значки програм, намальовані для світлого доку, губляться на темному. Тому кожен стиль має пару тем, а розширення Vilna ([`shell-extension`](../../../../shell-extension/README.md), розділ (л)) ставить ту, що пасує до режиму в «Налаштування ▸ Вигляд». Стиль людина вибирає на сторінці «Значки» налаштувань Vilna.

| Тема | Для чого | Генератор |
|---|---|---|
| `Vilna-Classic` | класичні, світлий режим (за замовчуванням) | `src/make_classic.py` |
| `Vilna-Classic-Dark` | класичні, темний режим: ті самі предмети з кольорами навпаки (рішення Denys 2.12.2026): синє стає світло-жовтим, золоте синім, нічні екрани й корпуси світлими, краплі Tinta світлими й об'ємними (той самий глянець, без контуру) зі знаком кольору програми; навколо предмета тонкий світлий обідок | `src/make_classic_dark.py` |
| `Vilna-Contrast` | контрастні, світлий режим: однотонні чорні | `src/make_contrast.py` |
| `Vilna-Contrast-Dark` | контрастні, темний режим: однотонні білі | `src/make_contrast.py` |

Контрастні значки — ті самі предмети, що в Classic (теки з тими самими емблемами, кошик, диски, програми GNOME і Vilna, краплі й аркуші Tinta), але одного кольору, без градієнтів і тіней, лініями 14 px на сітці 256 px, тож їх видно й на 16–24 px. Де одна фігура лежить на іншій, передня вирізає задню (маска), бо одним кольором накладання не намалюєш. Коли в «Доступності» ввімкнено «Високий контраст», розширення само бере контрастну пару.

**Grok Bot.** Логотип xAI ми не перемальовуємо і не кладемо в тему. На комп'ютері людини, коли Flatpak встановлює Grok Bot, [`thirdparty/grok-bot/theme_icons.py`](../../../../thirdparty/grok-bot/theme_icons.py) бере значок з пакета xAI, зменшує привида й ставить його на закруглену плитку з відступами, як у значків Claude і Cursor: чорну з білим привидом у світлих темах, майже чорну з обідком у Classic-Dark, білу з чорним привидом у Contrast-Dark (рішення Denys 14.12.2026). Копії лягають у `scalable/apps` цих тем серед файлів, які експортує Flatpak. Інші чужі значки лишаються як є.

## Як змінити

Значки малює код, руками SVG не правимо:

```sh
cd docs/design/icons/system
python3 src/make_icons.py Vilna                    # перемалювати Vilna
python3 src/make_classic.py Vilna-Classic          # перемалювати Vilna Classic
python3 src/make_classic_dark.py Vilna-Classic-Dark
python3 src/make_contrast.py Vilna-Contrast
python3 src/make_contrast.py Vilna-Contrast-Dark
python3 src/check_icons.py Vilna Vilna-Classic Vilna-Classic-Dark Vilna-Contrast Vilna-Contrast-Dark   # те саме, що %check пакета
```

`check_icons.py` перевіряє, що закомічені файли збігаються з генератором, `index.theme` перелічує всі теки й успадковує Adwaita, а symbolic-значки мають один колір. Він працює в `%check` пакета, тож CI пакетів OBS ловить розбіжності.

Після зміни підніміть `VERSION` і додайте запис у `obs/packages/vilna-icon-theme/vilna-icon-theme.changes`.

## Ліцензія і чистота

Усе намальовано в коді з нуля з простих фігур, GPL-3.0-or-later. Нічого не взято з Adwaita, Yaru, Papirus чи інших тем, і жоден значок не обведено з чужого. Якщо Дмитро Сізьмін доведе теки до чистового вигляду, його файли підуть під CC-BY-SA-4.0 і в перелік у `LICENSING.md`.

## Що далі

- Перевірити у VM: Файли, док, діалог вибору файлу; перемикання світлого й темного режиму і «Високого контрасту» міняє тему значків; значок Grok Bot у темах Vilna (експорт Flatpak).
- Підключити symbolic-значки в Gloxi і Sandro замість тимчасових значків GNOME (чип Sandro, картки дій, перемикач моделі).
- Дмитро: затвердити або доробити стиль тек; аркуш стилю значків програм (світло, тінь, сітка 256 px) і чистові головні значки.
- Перевірити у VM, які ще системні програми видно в сітці програм, і домалювати їх.
