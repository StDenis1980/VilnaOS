<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Antigravity для Linux як Flatpak з extra-data

Обгортка, щоб редактор коду Antigravity від Google можна було поставити на Vilna з магазину. Зроблено так само, як [Cursor](../cursor/README.md) і [Devin Desktop](../devin-desktop/README.md) (ADR 0034, шлях 2).

## Що це за програма

Antigravity — редактор коду від Google на основі VS Code, з AI-агентами. На Flathub його немає. Для Debian і Ubuntu Google дає підписане сховище apt на Artifact Registry (`us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev`, гілка `antigravity-debian`, пакет `antigravity`), лише amd64. Тож і пакунок лише для x86_64.

Програма невільна, тому пакунок `io.github.stdenis1980.Antigravity` містить лише наші файли. `.deb` завантажує Flatpak на комп'ютері людини й звіряє з розміром і SHA-256 у маніфесті, а [`../electron-deb/apply_extra.sh`](../electron-deb/apply_extra.sh) розпаковує його.

```sh
python3 tools/antigravity.py check
python3 tools/antigravity.py latest           # підпис InRelease ключем, найновіший antigravity
python3 tools/antigravity.py latest --write
```

`tools/antigravity.py` — це `tools/claude_desktop.py` зі сховищем, ключем і пакетом Google. Відбиток ключа Artifact Registry взято з інструкцій до цього сховища, CI звіряє його з ключем і підписом.

CI: `.github/workflows/deb-store-apps.yml`.

## Дозволи

Як у Cursor (рішення Denys 27.11.2026): домашня тека, `/media`, а термінал і агенти працюють через `flatpak-spawn --host` ([`host-shell.sh`](../electron-deb/host-shell.sh)). GNOME Software позначає пакунок як «Потенційно небезпечна».

## Що ще не зроблено

- **Хеші.** Контейнер, у якому писали пакунок, не бачить сховища Google, тож перше закріплення (1.23.2) взято з журналу CI 30.11.2026; підпис InRelease перевірився закріпленим ключем.
- **Версія в apt.** Окремі інструкції пишуть, що сховище apt дає старішу гілку, ніж архіви tar на сайті. Якщо 1.23.2 відстає від сайту, перейдемо на архів.
- **Публікація.** За рішенням Denys від 2.12.2026 обгортка входить у сховище Vilna: `.github/workflows/flatpak.yml` збирає її, підписує тим самим ключем (`flatpak build-commit-from`) і перевіряє, що вона є в каталозі магазину. Опублікується з найближчим випуском сховища. Сховище оновлюється лише з випуском, тож новий пін потрапляє до людей тільки тоді. Якщо вендор прибере старий `.deb` раніше, встановлення не вдасться до наступного випуску.
- **«Рекомендовано Vilna», назва й іконка** — як у [Cursor](../cursor/README.md#що-ще-не-зроблено).
