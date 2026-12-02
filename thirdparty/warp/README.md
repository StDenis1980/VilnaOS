<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Warp для Linux як Flatpak з extra-data

Обгортка, щоб термінал Warp можна було поставити на Vilna з магазину (ADR 0034, шлях 2).

## Що це за програма

Warp — термінал на Rust із блоками команд, редактором командного рядка й AI-агентами. На Flathub його немає. Warp дає підписане сховище apt (`releases.warp.dev/linux/deb`, гілка `stable`, пакет `warp-terminal`), лише amd64, тож і пакунок лише для x86_64.

За [документацією Warp](https://docs.warp.dev/getting-started/quickstart/installation-and-setup.md) клієнт Warp тепер має відкритий код під AGPL v3. Функції AI й облікові записи — служба Warp за її умовами. Пакунок поки зроблено так само, як для невільних програм: `.deb` Warp завантажує Flatpak на комп'ютері людини й звіряє з розміром і SHA-256 у маніфесті, а [`apply_extra.sh`](apply_extra.sh) розпаковує його. Warp — не Electron, тож скрипт розпакування й запуск ([`warp.sh`](warp.sh)) власні.

```sh
python3 tools/warp.py check
python3 tools/warp.py latest           # підпис InRelease ключем Warp, найновіший warp-terminal
python3 tools/warp.py latest --write
```

Відбиток основного ключа Warp узято з [допису Warp про новий ключ підпису](https://www.warp.dev/blog/updated-gpg-signing-key-for-warp-linux-releases) (04.11.2026); InRelease підписує його підключ.

CI: `.github/workflows/deb-store-apps.yml`.

## Дозволи

Термінал потрібен для власної системи людини: домашня тека, `/media`, а оболонка відкривається в системі через `flatpak-spawn --host` ([`host-shell.sh`](../electron-deb/host-shell.sh), у змінній `SHELL`). GNOME Software позначає пакунок як «Потенційно небезпечна».

## Що ще не зроблено

- **Хеші.** Контейнер, у якому писали пакунок, не бачить `releases.warp.dev`, тож перше закріплення (0.2026.11.18.08.17.stable.06) взято з журналу CI 30.11.2026. Сховище не має `InRelease`: `tools/warp.py` перевіряє `Release` з `Release.gpg` ключем Warp, а самі `.deb` лежать поза `pool/`, у `releases.warp.dev/stable/`.
- **Оболонка в системі.** Warp бере оболонку з `/etc/passwd` пісочниці (`/bin/sh`), а не з `SHELL` (перевірки у VM 1.12 і 2.12.2026). Тому `warp.sh` при першому запуску вибирає в налаштуваннях Warp (`settings.toml`, `[session.new_session_shell_override]`) власну оболонку: скрипт у кеші програми. У пісочниці він запускає `host-shell`, у системі — оболонку людини. Вибір, який людина зробить у налаштуваннях сама, скрипт не чіпає. Обхід з таким скриптом відкрив оболонку Vilna у VM 2.12; збірку з цим `warp.sh` ще треба перевірити.
- **Відома вада.** Оболонка в системі працює через `flatpak-spawn --host` без керівного терміналу. Тому зміна розміру вікна не доходить до запущених програм (`top` малює стару ширину), а на початку вкладки буває `tty: ttyname error`. Простого виправлення в обгортці немає.
- **Публікація.** Оболонка системи пройшла перевірку у VM 2.12.2026 (PR #298), і того ж дня Denys вирішив додати Warp у сховище Vilna. `.github/workflows/flatpak.yml` збирає й підписує обгортку разом з Antigravity і Kiro. Опублікується вона з найближчим випуском сховища.
- **«Рекомендовано Vilna».** Рішення Denys від 2.12.2026: Warp лише в магазині, без добірки. Вхід і ШІ в ньому йдуть через сервіс Warp.
- **Назва й іконка** — як у [Cursor](../cursor/README.md#що-ще-не-зроблено).
