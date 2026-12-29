<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# vilna-welcome

Картки першого запуску ([#1008](https://github.com/StDenis1980/VilnaOS/issues/1008)):
4 картки після першого входу з кнопкою «Пропустити» на кожній, без пропозицій хмари.

- `vilna-welcome` — відкриває картки (пункт «Знайомство з системою Вільна» у списку програм).
- `vilna-welcome --first-login` — так їх запускає автозапуск: лише доки вікно ще не закривали.

Закрите будь-як вікно («Пропустити», «Почати», хрестик, Escape) лишає позначку
`~/.config/vilna-welcome-done`. У живій системі з установником картки не відкриваються.

Щоб побачити їх знову як уперше, видаліть позначку.

```sh
uv run pytest
PYTHONPATH=src python3 -m vilna_welcome    # вікно; потрібні GTK 4 і libadwaita
```
