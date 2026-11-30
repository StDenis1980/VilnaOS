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
- **Оболонка в системі.** Чи бере Warp оболонку з `SHELL`, а не з `/etc/passwd`, треба перевірити у VM. Якщо ні, вкладки відкриватимуть оболонку з пісочниці без програм людини.
- **«Рекомендовано Vilna».** Клієнт тепер вільний (AGPL), тож Warp міг би потрапити в добірку за ADR 0012. Це рішення Denys.
- **Публікація, назва й іконка** — як у [Cursor](../cursor/README.md#що-ще-не-зроблено).
