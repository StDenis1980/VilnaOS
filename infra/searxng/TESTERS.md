<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# SearXNG для тестерів: пароль замість адреси

Перший етап вебпошуку: кожен тестер має своє ім'я й пароль. Це доповнення до
[`RUNBOOK.md`](RUNBOOK.md); наживо ще не перевірялось.

## Сервер

Перед початком: `docker`, `docker compose`, `nginx`, DNS-ім'я, сертифікат і
вільна пам'ять (`free -h`; на хості можуть працювати інші служби).

Виконайте кроки 1–2, 4, 6 розділу «Перший запуск» з RUNBOOK. Замість кроків 3 і 5:

```sh
cp /opt/vilna/searxng/compose.testers.yaml /opt/vilna/searxng/compose.override.yaml
# у копії сайту впишіть справжнє ім'я хоста й шляхи сертифікатів
ln -s /opt/vilna/searxng/nginx/searxng-testers-site.conf /etc/nginx/sites-enabled/
```

Фрагмент `nginx/http-rate-limit.conf` підключіть у контекст `http`.

## Додати тестера

Ім'я — латиницею, без пошти й прізвища (`tester-1`). Пароль:

```sh
openssl rand -base64 24          # пароль, передати тестеру особисто
printf 'tester-1:%s\n' "$(openssl passwd -6)" >> /etc/nginx/vilna-searxng.htpasswd
chown root:www-data /etc/nginx/vilna-searxng.htpasswd
chmod 640 /etc/nginx/vilna-searxng.htpasswd
nginx -t && systemctl reload nginx
```

`openssl passwd -6` сам спитає пароль, тож він не лишається в історії команд.
Щоб забрати доступ, видаліть рядок і перезавантажте nginx.

## Комп'ютер тестера

```sh
sudo mkdir -p /etc/vilna
echo 'VILNA_SEARXNG_URL=https://search.example.invalid' | sudo tee /etc/vilna/websearch.env
secret-tool store --label="Vilna search" service vilna-websearch provider searxng
# на запит введіть: tester-1:пароль
```

## Перевірити

- Без пароля `https://search.example.invalid/search?q=test&format=json` дає `401`.
- З паролем (`curl -u tester-1 …`, пароль curl спитає сам) дає JSON.
- Пошук із Gloxi повертає результати; які рушії блокують сервер, видно тут.
- У error-логу nginx при хибному паролі є ім'я й адреса клієнта: це треба
  врахувати в тому, що кажемо тестерам про збір даних.
