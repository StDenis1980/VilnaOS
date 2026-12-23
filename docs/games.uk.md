<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Ігри у Вільній

[English](games.md) · **Українська** · [Español](games.es.md)

Стан: 15 грудня 2026. Кожне твердження має посилання, де його можна перевірити; посилання прочитано того ж дня. Де щось ще не пробували в самій Вільній, текст каже **не перевірено на Вільній**. Посібник нічого не обіцяє щодо швидкості: як піде гра, залежить від самої гри, відеокарти, драйвера і версії Proton.

## 1. Steam, Heroic і Lutris із Flatpak

Вільна ставить програми як Flatpak із Flathub ([ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md)). Три програми запуску охоплюють більшість ігор:

| Програма | Flatpak id | Ліцензія на Flathub | У «Крамниці» |
| --- | --- | --- | --- |
| [Steam](https://flathub.org/apps/com.valvesoftware.Steam) | `com.valvesoftware.Steam` | `LicenseRef-proprietary`, не підтверджено ([дані Flathub](https://flathub.org/api/v2/appstream/com.valvesoftware.Steam)) | «Ігри», вибір редакції з позначкою «Невільна програма» ([ADR 0037](adr/0037-store-showcase.md), п. 5) |
| [Heroic](https://flathub.org/apps/com.heroicgameslauncher.hgl) | `com.heroicgameslauncher.hgl` | `GPL-3.0`, перевірений автор ([дані Flathub](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)) | «Рекомендує Вільна», «Ігри» |
| [Lutris](https://flathub.org/apps/net.lutris.Lutris) | `net.lutris.Lutris` | `GPL-3.0-or-later`, перевірений автор ([дані Flathub](https://flathub.org/api/v2/appstream/net.lutris.Lutris)) | «Рекомендує Вільна», «Ігри» |

- Flatpak Steam — тонка обгортка навколо Steam, яку робить спільнота Flathub, а не Valve ([репозиторій](https://github.com/flathub/com.valvesoftware.Steam)).
- Heroic запускає ігри з Epic Games Store, GOG і Amazon Games, ігри для Windows — через Wine або Proton ([опис на Flathub](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)).
- Lutris встановлює й запускає ігри з GOG, Steam, Battle.net та інших джерел ([lutris.net](https://lutris.net/)).

Поставити можна з «Крамниці» (розділ «Ігри») або в терміналі:

```sh
flatpak install flathub com.valvesoftware.Steam
flatpak install flathub com.heroicgameslauncher.hgl
flatpak install flathub net.lutris.Lutris
```

Робота цих трьох програм в образі Вільної: **не перевірено на Вільній**.

## 2. Proton: ігри для Windows

Proton — інструмент сумісності від Valve, яким Steam запускає ігри для Windows. Steam має кілька версій Proton; гра бере одну за замовчуванням, іншу можна обрати на сторінці Steam Play в налаштуваннях Steam ([Proton](https://github.com/ValveSoftware/Proton)). Heroic сам підбирає Wine чи Proton для ігор Windows ([опис на Flathub](https://flathub.org/api/v2/appstream/com.heroicgameslauncher.hgl)).

Чи йде конкретна гра, можна подивитися у звітах інших гравців на [ProtonDB](https://www.protondb.com/): це звіти, а не гарантія. Будь-яка конкретна гра у Вільній: **не перевірено на Вільній**.

## 3. Драйвери відеокарт (Vulkan)

За замовчуванням Proton малює ігри через DXVK, який працює на Vulkan ([Proton](https://github.com/ValveSoftware/Proton)), тож важить драйвер Vulkan. Що є в образі Вільної, видно з [patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec) і [таблиці заліза](hardware.md):

| Графіка | Драйвер Vulkan | В образі | Пробували у Вільній |
| --- | --- | --- | --- |
| Intel | Mesa [ANV](https://docs.mesa3d.org/drivers/anv.html) (`libvulkan_intel`) | так | Ноутбук А, Iris Xe: GNOME і Vulkan, без ігор ([hardware.md](hardware.md)) |
| AMD | Mesa [RADV](https://docs.mesa3d.org/drivers/radv.html) (`libvulkan_radeon`) | так | **не перевірено на Вільній** |
| NVIDIA, відкритий | Mesa [NVK](https://docs.mesa3d.org/drivers/nvk.html) (`libvulkan_nouveau`) | так | **не перевірено на Вільній** |
| NVIDIA, закритий драйвер | NVIDIA | ні | **не перевірено на Вільній** |

- RADV — драйвер Vulkan для карт AMD GCN і RDNA, і він же драйвер Vulkan у Steam Deck ([Mesa: RADV](https://docs.mesa3d.org/drivers/radv.html)).
- NVK підтримує карти NVIDIA від Kepler (GeForce 600 і 700) до Ada (RTX 4000) і споживчих Blackwell (RTX 5000), за даними Mesa, пройшла тести відповідності Khronos (CTS) для Vulkan 1.4 і потребує Linux 6.6 або новішого ([Mesa: NVK](https://docs.mesa3d.org/drivers/nvk.html)).
- Закритого драйвера NVIDIA в образі немає, і перевірка образу не пропускає пакетів закритих драйверів ([check_thirdparty_repos.py](../tools/check_thirdparty_repos.py)). openSUSE описує, як поставити його на Aeon, на якому зібрано Вільну ([openSUSE: NVIDIA drivers](https://en.opensuse.org/SDB:NVIDIA_drivers)); у Вільній: **не перевірено на Вільній**. Програмам Flatpak тоді потрібне відповідне розширення `org.freedesktop.Platform.GL.nvidia`, яке Flathub збирає з драйверів NVIDIA ([репозиторій](https://github.com/flathub/org.freedesktop.Platform.GL.nvidia)).

Які графічні розширення вже поставив Flatpak:

```sh
flatpak list --runtime --columns=application,branch | grep -i GL
```

## 4. Контролери й правила udev

Більшості контролерів потрібні правила udev у самій системі; Flatpak Steam не може їх поставити, і Flathub радить пакет `steam-devices` дистрибутива ([вікі Flatpak Steam](https://github.com/flathub/com.valvesoftware.Steam/wiki)). Вільна за замовчуванням не ставить `steam-devices`: його правила змінюють, кому дозволено пристрої введення, а образ лишає їх лише root ([склад образу, розділ 5](../image/docs/composition.md)). Якщо граєте з контролером, поставте набір «Ігри»: `transactional-update pkg install patterns-vilna-games`, потім перезавантажтеся. Перевірити, що правила на місці:

```sh
ls /usr/lib/udev/rules.d/ | grep -i steam
```

Власне перепризначення кнопок у Steam може сховати справжній контролер за віртуальним, який працює лише тоді, коли вікно гри у фокусі ([вікі Flatpak Steam](https://github.com/flathub/com.valvesoftware.Steam/wiki)). Справжні контролери у Вільній: **не перевірено на Вільній**.

## 5. GameMode і MangoHud

[GameMode](https://github.com/FeralInteractive/gamemode) дає грі попросити систему ввімкнути набір налаштувань, поки гра працює. Гра без вбудованої підтримки просить через `gamemoderun`, наприклад як параметр запуску в Steam:

```text
gamemoderun %command%
```

З Flatpak запит іде через портал GameMode, який передає його GameMode в системі ([портал](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.GameMode.html)). В образі Вільної GameMode немає ([patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec)), тож такому запиту нема до кого дійти в системі: **не перевірено на Вільній**.

[MangoHud](https://github.com/flightlessmango/MangoHud) — накладка, що показує частоту кадрів, температури й навантаження. Для програм Flatpak це шар Vulkan із Flathub ([дані Flathub](https://flathub.org/api/v2/appstream/org.freedesktop.Platform.VulkanLayer.MangoHud)); README вмикає його для всіх ігор Steam так:

```sh
flatpak install flathub org.freedesktop.Platform.VulkanLayer.MangoHud
flatpak override --user --env=MANGOHUD=1 com.valvesoftware.Steam
```

Для однієї гри те саме робить параметр запуску Steam `mangohud %command%` ([MangoHud](https://github.com/flightlessmango/MangoHud)). У Вільній: **не перевірено на Вільній**.

## 6. 32-бітні програми лише у Flatpak

В образі Вільної немає 32-бітних системних бібліотек для ігор ([patterns-vilna.spec](../obs/packages/patterns-vilna/patterns-vilna.spec)). Steam, Heroic і Lutris приносять свої 32-бітні частини як розширення Flatpak: `org.freedesktop.Platform.Compat.i386` і 32-бітні графічні драйвери `org.freedesktop.Platform.GL32` (маніфести [Steam](https://github.com/flathub/com.valvesoftware.Steam/blob/master/com.valvesoftware.Steam.yml), [Heroic](https://github.com/flathub/com.heroicgameslauncher.hgl/blob/master/com.heroicgameslauncher.hgl.yml), [Lutris](https://github.com/flathub/net.lutris.Lutris/blob/master/net.lutris.Lutris.yml)). 32-бітній грі поза цими Flatpak нема на чому працювати: **не перевірено на Вільній**.

## 7. Що не працює

- **Античит рівня ядра.** Proton підтримує Easy Anti-Cheat і BattlEye, але розробник кожної гри має цю підтримку ввімкнути ([Steamworks: Proton](https://partner.steamgames.com/doc/steamdeck/proton)). Список спільноти [Are We Anti-Cheat Yet?](https://areweanticheatyet.com/) позначає такі ігри, як Valorant, Apex Legends, Battlefield 2042 і Rainbow Six Siege, як «Denied» (відмовлено); стани змінюються, тож дивіться список для своєї гри.
- **DRM з обмеженнями.** Denuvo Anti-Piracy, наприклад, дозволяє обмежену кількість активацій гри на день і час від часу вимагає мережі ([PCGamingWiki: Denuvo](https://www.pcgamingwiki.com/wiki/Denuvo)). Як такі ігри поводяться з Proton у Вільній: **не перевірено на Вільній**.

## 8. Як Sandro ставиться до невільних програм

- Вільна не забороняє невільних програм, а позначає їх. У «Крамниці» невільна програма стоїть лише на місці вибору редакції й має позначку «Невільна програма», як Steam в «Іграх»; у «Рекомендує Вільна» вона не потрапляє ніколи, бо туди беруть лише вільні програми ([ADR 0037](adr/0037-store-showcase.md), п. 5; [ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md), п. 2).
- Якщо попросити Gloxi поставити програму, Sandro попросить підтвердження і покаже ліцензію, чи підтверджений автор на Flathub і чи є програма в «Рекомендує Вільна»; для програми поза добіркою вікно прямо каже, що Вільна її не перевіряла. Додати нове джерело програм Gloxi не може ([ADR 0012](adr/0012-recommended-apps-and-install-via-gloxi.md), п. 4 і 5). Для Steam: **не перевірено на Вільній**.
- Якщо завантажити Steam як `.deb`, вікно Вільної спершу запропонує Flatpak із «Крамниці» ([ADR 0034](adr/0034-deb-apps.md), п. 2).
