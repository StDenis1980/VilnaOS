<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Kiro для Linux як Flatpak з extra-data

Обгортка, щоб редактор коду Kiro від Amazon Web Services можна було поставити на Vilna з магазину. Зроблено так само, як [Cursor](../cursor/README.md) (ADR 0034, шлях 2).

## Що це за програма

Kiro — редактор коду на основі VS Code, у якому AI-агенти перетворюють опис на специфікацію, план і код. На Flathub його немає. Для Linux AWS дає `.deb` і архів tar для x64 і ARM64 ([сторінка версій](https://kiro.dev/downloads/ide/)); сховища apt немає.

Програма невільна, тому пакунок `io.github.stdenis1980.Kiro` містить лише наші файли. `.deb` завантажує Flatpak на комп'ютері людини й звіряє з розміром і SHA-256 у маніфесті, а [`../electron-deb/apply_extra.sh`](../electron-deb/apply_extra.sh) розпаковує його.

```sh
python3 tools/kiro.py check
python3 tools/kiro.py latest           # найновіший випуск зі стрічок оновлень Kiro
python3 tools/kiro.py latest --write
```

Версію й адресу `.deb` дають стрічки оновлень Kiro (`prod.download.desktop.kiro.dev/stable/metadata-linux-<x64|arm64>-deb-stable.json`): `currentRelease` і `releases[].updateTo.url`. `tools/kiro.py` приймає лише файл з того самого хоста, тієї самої архітектури й версії. Хешів стрічки не дають, тож `latest` завантажує `.deb` через HTTPS і рахує хеш сам, як для Cursor на ARM64.

CI: `.github/workflows/deb-store-apps.yml`.

## Дозволи

Як у Cursor (рішення Denys 27.11.2026): домашня тека, `/media`, а термінал і агенти працюють через `flatpak-spawn --host` ([`host-shell.sh`](../electron-deb/host-shell.sh)). GNOME Software позначає пакунок як «Потенційно небезпечна».

## Що ще не зроблено

- **Хеші.** Контейнер, у якому писали пакунок, не бачить `prod.download.desktop.kiro.dev`, тож перше закріплення (1.5.49) взято з журналу CI 30.11.2026.
- **Підпис.** Поруч із `.deb` Kiro кладе `certificate.pem` і `signature.bin`; їх ще не перевіряємо.
- **Публікація.** За рішенням Denys від 2.12.2026 обгортка входить у сховище Vilna: `.github/workflows/flatpak.yml` збирає її, підписує тим самим ключем (`flatpak build-commit-from`) і перевіряє, що вона є в каталозі магазину. Опублікується з найближчим випуском сховища. Сховище оновлюється лише з випуском, тож новий пін потрапляє до людей тільки тоді. Якщо вендор прибере старий `.deb` раніше, встановлення не вдасться до наступного випуску.
- **«Рекомендовано Vilna», назва й іконка** — як у [Cursor](../cursor/README.md#що-ще-не-зроблено).
