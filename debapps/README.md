<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# vilna-deb

Програми з файлів `.deb` у Vilna ([ADR 0034](../docs/adr/0034-deb-apps.md)). Подвійне клацання на завантаженому `.deb` відкриває вікно: що це за пакет, звідки він, що він робить поза пісочницею, і чи немає цієї програми в магазині як Flatpak. Після «Встановити» (лише справжнє натискання клавіатурою чи мишею, як у вікнах шару безпеки, [ADR 0029](../docs/adr/0029-sandro-real-input.md)) Vilna ставить пакет у прихований контейнер Debian і додає програму в меню.

## Як це працює

- **Контейнер.** Один на людину: `vilna-debian`, з офіційного образу Debian 13 (`docker.io/library/debian:trixie`), робить його distrobox (є в образі разом з podman). Перший раз — близько 300 МБ. У меню контейнера немає (`--no-entry`). Незмінна система Vilna не змінюється: ні `alien`, ні rpm, ні шарів `transactional-update`.
- **Встановлення.** Файл копіюється в `~/.cache/vilna-deb/<sha256>.deb`; вікно показує саме цю копію, і встановлюється саме вона. У контейнері: `dpkg --configure -a` (якщо минулий раз перервали), `apt-get update`, `apt-get install ./файл.deb` — apt сам ставить залежності з Debian.
- **Меню.** Файли пакета дає `dpkg-query -L`, а не пошук за назвою, як у `distrobox-export`. Ярлики з `/usr/share/applications` стають `~/.local/share/applications/vilna-deb-*.desktop` (кожен `Exec` через `distrobox-enter`, `StartupWMClass` для доку, дія «Видалити програму»); значки hicolor і pixmaps — у `~/.local/share/icons`; команди з `/usr/bin` — маленькі скрипти в `~/.local/bin`, лише якщо у Vilna немає команди з такою назвою. Чужий файл ніколи не перезаписується.
- **Оновлення.** Таймер користувача `vilna-deb-update.timer` щотижня: `apt-get full-upgrade` у контейнері й нові ярлики. Якщо пакет додав своє джерело apt (Chrome, VS Code та інші так роблять), нові версії приходять звідти; інакше оновлюються лише бібліотеки Debian, а нову версію програми ставлять з нового файлу.
- **Видалення.** Права кнопка на програмі в доку чи в огляді → «Видалити програму», або `vilna-deb remove НАЗВА`. Разом з останньою програмою можна видалити й контейнер.
- **Магазин спершу.** Для відомих програм (Chrome, Slack, Zoom, Spotify, VS Code, Steam та інші, [`alternatives.py`](src/vilna_deb/alternatives.py)) вікно радить Flatpak з магазину, якщо каталог AppStream на диску його має. Сюди ж входять обгортки Vilna з `thirdparty/` (Claude, Cursor, Devin Desktop), щойно вони є у сховищі Vilna.

## Що Vilna каже перед встановленням

- Не встановлює: пакет для іншого процесора; частину самого Debian (`libc6`, `apt`, `systemd`, `Essential: yes`, `Priority: required`).
- Попереджає: програма працює поза пісочницею і бачить домашню теку; пакет із драйвером ядра (`dkms`, `linux-headers`) у контейнері не працюватиме; у пакета є свої скрипти встановлення; перший раз — 300 МБ.
- Після встановлення: системні служби пакета в контейнері не запускаються (так і пише).

Журнал дій — `~/.local/state/vilna-deb/log.jsonl`, перелік встановленого — `~/.local/share/vilna-deb/installed.json`.

Gloxi `.deb` не встановлює: встановлення з файлу для нього заборонене ([ADR 0012](../docs/adr/0012-recommended-apps-and-install-via-gloxi.md), розд. 4), це робить лише людина.

## Команди

```sh
vilna-deb open файл.deb        # вікно (це запускає подвійне клацання)
vilna-deb inspect файл.deb     # що це за пакет, нічого не встановлюючи (--json)
vilna-deb install файл.deb     # у терміналі, спершу питає (--yes — без питання)
vilna-deb list                 # встановлене з .deb (--json)
vilna-deb remove НАЗВА         # видалити (--gui — у вікні)
vilna-deb update               # оновити все (це робить таймер)
vilna-deb reset                # видалити все і контейнер
```

## Розробка

```sh
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
VILNA_DEB_LIVE=1 uv run pytest tests/test_live.py   # зі справжнім distrobox і мережею
```

`VILNA_DEB_IMAGE` задає інший образ (для перевірок). Тексти вікна — gettext `.po` у [`src/vilna_deb/locale/`](src/vilna_deb/locale/), усі мови Vilna. Ліцензія GPL-3.0-or-later.
