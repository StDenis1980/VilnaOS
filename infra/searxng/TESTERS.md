<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Пошук для тестерів: search.vilnaos.com

Перший етап вебпошуку Gloxi: SearXNG на нашому IONOS (2 ГБ) поруч зі звітами й
моніторингом, під Caddy і podman. Кожен тестер має своє ім'я й пароль.
Перший шаблон (`compose.yaml`, `nginx/`) тут не використовується.

## Сервер

1. Запис DNS `search` (`site/dns/vilnaos.com.toml`) має бути опублікований:
   PR злито, workflow DNS зелений.
2. На IONOS, root, із checkout:
   ```sh
   cd /opt/VilnaOS && git pull
   bash infra/searxng/vps/install.sh
   bash infra/searxng/vps/install.sh add tester-1
   ```
   Останній рядок друкує `tester-1:пароль` один раз. Передайте особисто, у чат
   і репозиторій не пишіть. Ім'я без пошти й прізвища.
   Паролі довгі й випадкові, тому Caddy порівнює заголовок без bcrypt: потік
   хибних паролів не навантажує процесор. Список `/etc/caddy/searxng-testers`
   (root і caddy) містить паролі у відкритому для сервера вигляді; вони годяться
   лише для цього пошуку.

3. Забрати доступ: `bash infra/searxng/vps/install.sh remove tester-1`.

SearXNG займає близько 80 МБ у спокої (замір локально), ліміт контейнера
400 МБ. Навантаження на сервері й блокування пошуковиками видно лише наживо.

## Комп'ютер тестера

Потрібен пакет `vilna-mcp-websearch` (є в `patterns-vilna` від 0.29; на встановленій
системі: `sudo transactional-update pkg install vilna-mcp-websearch` і перезавантаження).

У вікні Gloxi натисніть «Пошук в інтернеті» (значок глобуса): увімкніть пошук,
залиште адресу `https://search.vilnaos.com`, введіть ім'я та пароль і натисніть
«Зберегти». Пошук запрацює після перезапуску Gloxi.

Без вікна, через термінал (і ввімкнути `websearch = true` у `[tools]` налаштувань
Gloxi):

```sh
sudo mkdir -p /etc/vilna
echo 'VILNA_SEARXNG_URL=https://search.vilnaos.com' | sudo tee /etc/vilna/websearch.env
secret-tool store --label="Vilna search" service vilna-websearch provider searxng
# на запит введіть: tester-1:пароль
```

## Перевірити

- `curl -s -o /dev/null -w '%{http_code}\n' 'https://search.vilnaos.com/search?q=test&format=json'` дає `401`.
- `curl -u tester-1 'https://search.vilnaos.com/search?q=test&format=json'`
  (пароль curl спитає) дає JSON; `unresponsive_engines` покаже, які пошуковики
  не відповідають.
- `free -h` і `systemctl status vilna-searxng-testers` на сервері.

## Що лишається в журналах

Access-логу немає. Коли SearXNG не відповідає, Caddy пише помилку без запиту,
адрес і заголовків (фільтр у `reports/deploy/Caddyfile`). Запити бачать
пошуковики, яким SearXNG їх передає.
