<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Ліцензування

У Vilna дві ліцензії, залежно від призначення компонента.

| Ліцензія | До чого застосовується |
| --- | --- |
| **GPL-3.0-or-later** ([текст](LICENSES/GPL-3.0-or-later.txt)) | За замовчуванням увесь репозиторій: ОС і образ (`image/`), асистент Gloxi (`gloxi/`), шар безпеки Sandro (`sandro/`), документація |
| **Apache-2.0** ([текст](LICENSES/Apache-2.0.txt)) | Спільні компоненти, які мають вільно використовуватися поза Vilna: шлюз приватності (`privacy-gateway/`), MCP-сервери інструментів (`mcp/`), SDK (`sdk/`). Такий компонент має власний файл `LICENSE` у своїй папці, і саме він діє для цієї папки |

Чому так:

- **GPL-3.0-or-later** для ядра продукту: хто змінює й поширює Vilna, Gloxi чи Sandro, мусить відкрити свої зміни. Відкритий Sandro — це ще й умова довіри до шару безпеки.
- **Apache-2.0** для спільних компонентів: їх можна вбудовувати в будь-які проєкти, зокрема в GPL-проєкти, а явний патентний дозвіл спрощує використання компаніями.

Комерційні продукти (хмара Guamoko, агенти, платні функції) розробляються окремо і з'єднуються з Vilna лише через відкриті інтерфейси (OpenAI-сумісний API, MCP, D-Bus), тому на них ліцензія цього репозиторію не поширюється.

## Графіка під CC-BY-SA-4.0

Частина графіки Vilna має третю ліцензію, **CC-BY-SA-4.0** ([текст](LICENSES/CC-BY-SA-4.0.txt)). Її автор **Дмитро Сізьмін** дав письмову згоду 16.11.2026. Хто використовує ці файли, зазначає автора «Дмитро Сізьмін» і поширює змінені версії на тих самих умовах.

| Що | Де |
| --- | --- |
| Знак випуску Blavet | `docs/design/blavet/` |
| Стани сови Gloxi | `docs/design/owl-states/` |
| Кадри логотипа для екрана завантаження | `docs/design/plymouth/`; у пакеті `plymouth-branding-Vilna` |
| Знак Blavet в установнику (копії) | `installer/src/vilna_installer/data/blavet-mark-*.svg` |
| Сова Gloxi в розмові установника (копії станів) | `installer/src/vilna_installer/data/owl/` |
| Сова Gloxi в бічній панелі (копії станів) | `shell-extension/vilna@stdenis1980.github.io/owl/` |
| Знак Blavet у логотипі «Про систему» | `obs/packages/distribution-logos-Vilna/vilna-logo-text*.svg` (малює `docs/design/logo/make_text_logo.py`) |
| Обкладинки розділів «Крамниці» (22 SVG) | `obs/packages/vilna-store-content/*-light.svg`, `obs/packages/vilna-store-content/*-dark.svg` |
| Ілюстрації сторінок «Шар безпеки» і «ШІ у Vilna» (SVG) | `site/public/assets/shar-bezpeky.svg`, `shi-u-vilna.svg`, `sandro-badge.svg` |
| Токени руху | `docs/design/motion/` |
| Знак шару безпеки Sandro (хвиля 4) | `docs/design/sandro/`, копія `sandro-symbolic.svg` у `sandro/src/sandro/data/icons/` |
| Шпалери (вектор і JPEG) | `docs/design/wallpapers/`, `obs/packages/vilna-backgrounds/*.jpg`, `site/public/assets/blavet-cover.jpg` |
| Картинки для попереднього перегляду посилань (зі шпалер і знака Blavet) | `site/public/assets/og/` |

Логотип Vilna, сова Gloxi в основі станів і шрифти до цього переліку не входять.

Під CC-BY-SA-4.0 також поширюються звукові теми Vilna (`sounds/`, пакет `vilna-sound-themes`), автори — учасники проєкту Vilna. Теми «Птахи» і «Скло» зроблено з уривків записів CC0 і суспільного надбання; перелік джерел — у [`SOURCES.md`](sounds/SOURCES.md).

## Дані GeoNames під CC-BY-4.0

Записи журналу змін пакетів OBS (`obs/packages/*/changes.d/*.changes`) — дані пакунка без заголовка ліцензії, як і самі `.changes`.

Список назв міст `mcp/weather/src/vilna_mcp_weather/data/city_names.txt.gz` — дані [GeoNames](https://www.geonames.org/) під **CC-BY-4.0** ([текст](LICENSES/CC-BY-4.0.txt)), взяті з пакунка `geonamescache` і відфільтровані скриптом `tools/build_city_names.py` (лишено назви латинкою й кирилицею, малими літерами). Код пакунка погоди лишається Apache-2.0. Дані з некомерційними (NC) ліцензіями не використовуються.

## Позначення у файлах

Кожен файл з кодом починається з SPDX-позначки, наприклад:

```
SPDX-License-Identifier: GPL-3.0-or-later
```

або `SPDX-License-Identifier: Apache-2.0` для спільних компонентів.

Кадри гілки з рибалочкою на екрані встановлення (`installer/src/vilna_installer/data/branch/`) і ілюстрація привітання (`data/welcome/`) — графіка Дмитра Сізьміна (хвиля 4, CC-BY-SA-4.0), з його архіву `vilna-khvylia4-2-ustanovnyk.zip`: кадри без змін, ілюстрація привітання — `@2x` PNG.

## Внески

Перед прийомом зовнішніх внесків буде запроваджено угоду автора внеску (CLA), щоб зберегти можливість змінювати ліцензію окремих компонентів. Текст CLA ще готується.
