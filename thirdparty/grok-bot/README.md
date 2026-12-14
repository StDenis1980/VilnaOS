<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Grok Bot для Linux як Flatpak з extra-data

Обгортка, щоб офіційну програму Grok Bot від xAI можна було поставити на Vilna з магазину. Зроблено так само, як [Claude](../claude-desktop/README.md) і [Cursor](../cursor/README.md).

## Що це за програма

Чат Grok для Linux програми не має, лише сайт grok.com. Grok Bot — агенти xAI, які виконують завдання на комп'ютері у хмарі xAI, навіть коли програму закрито. З листопада 2026 Grok Bot підтримує Linux x64 і ARM64 (`.deb`, `.rpm`, AppImage; [документація xAI](https://docs.x.ai/grok-bot/get-started)). Будує й роздає її Anysphere, яка робить Cursor: той самий обліковий запис Cursor, та сама служба оновлень (`api2.cursor.sh`, назва програми `sand`) і ті самі адреси `downloads.cursor.com`.

Програма невільна. Пакунок `io.github.stdenis1980.GrokBot` містить лише наші файли; `.deb` завантажує Flatpak на комп'ютері людини й звіряє з розміром і SHA-256 у маніфесті, а [`../electron-deb/apply_extra.sh`](../electron-deb/apply_extra.sh) розпаковує його в `/app/extra/app`.

```sh
python3 tools/cursor_apps.py check grok-bot
python3 tools/cursor_apps.py latest --write grok-bot
```

Підписаного сховища apt для Grok Bot ми не знайшли, тож хеш береться з файлу, завантаженого через HTTPS з `downloads.cursor.com`. Якщо Anysphere додасть його в `downloads.cursor.com/aptrepo`, `latest` сам звірить хеш і з підписаним індексом.

## Дозволи

Агенти працюють у хмарі xAI, а не на цьому комп'ютері, тож доступу до системи програмі не треба: мережа, Wayland, GPU, звук, сповіщення, сховище секретів, `login1` і тека «Завантаження». Інші файли — лише через портал вибору файлів.

## Значок для світлого й темного режиму

Значок xAI — білий привид на чорному квадраті. У темах значків Vilna малюнок вендора (привид, обрізаний власним квадратом) — той самий, лише зменшений і перефарбований, — стоїть на закругленій плитці з відступами, як значки Claude і Cursor (рішення Denys 14.12.2026; 2.12 квадрат прибирали зовсім, і привид у доку вийшов завеликим). Плитка чорна з білим привидом у `Vilna-Classic` і `Vilna-Contrast`, майже чорна з тонким обідком у `Vilna-Classic-Dark`, біла з чорним привидом у `Vilna-Contrast-Dark`. Логотип у репо й пакунку не лежить: [`theme_icons.py`](theme_icons.py) (у Flatpak `/app/bin/vilna-theme-icons`) запускає [`../electron-deb/apply_extra.sh`](../electron-deb/apply_extra.sh) на комп'ютері людини, коли той уже взяв значок з `.deb`. Він пише копії в `export/share/icons/<тема>/scalable/apps/` для чотирьох тем, а Flatpak їх експортує. Без Python у середовищі чи з незвичним PNG лишається значок xAI. Тему за режимом перемикає розширення Vilna. Тест: `python3 tools/test_grok_theme_icons.py`.

## Що ще не зроблено

- **Вхід.** Вхід завершується в браузері й повертається в програму посиланням `grokbot://` або `sand://` (схеми з `.desktop` пакета, CI 27.11.2026); наш `.desktop` реєструє обидві. Перевірити у VM.
- **AppImage замість пакета з магазину.** Якщо людина ставить AppImage з сайту xAI, програма сама пише `~/.local/share/applications/grok-bot.desktop` з тими ж схемами, і посилання входу йде вже до AppImage. Його runtime (FUSE 2) монтується через `/usr/bin/fusermount`, якого в Aeon немає (є лише `fusermount3`), тож вхід падав з «Cannot mount AppImage, please check your FUSE setup» (ноутбук, 1.12.2026). Відтоді `patterns-vilna` 0.21 вимагає пакет `fuse`.
- **Публікація, «Рекомендовано Vilna», назва й іконка** — як у [Cursor](../cursor/README.md#що-ще-не-зроблено).
