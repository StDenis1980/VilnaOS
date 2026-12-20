# Запасна копія vilnaos.com на VPS

Другий хост сайту ([ADR 0032](../../docs/adr/0032-site-hosts-dns.md)): той самий VPS IONOS, що й `reports.vilnaos.com` ([`reports/docs/deploy.md`](../../reports/docs/deploy.md)), той самий Caddy без журналів доступу.

| Файл | Що робить |
| --- | --- |
| [`update.sh`](update.sh) + `vilna-site-update.timer` | раз на 10 хвилин бере `main` з GitHub у `/opt/vilna-site`, перевіряє сайт `tools/check_site.py` і лише тоді перемикає `/var/www/vilnaos.com/current` на нову копію (попередня лишається для відкату) |
| [`caddy_site.py`](caddy_site.py) | пише блок Caddy `/etc/caddy/sites/vilnaos.com.caddy` з `site/public/_headers` і `_redirects`: ті самі заголовки безпеки, переадресація `/en/`, сторінка 404 кожною мовою, `www` → корінь |
| [`cert.sh`](cert.sh) + `vilna-site-cert.timer` | сертифікат Let's Encrypt для `vilnaos.com` і `www` через `lego` і HTTP-01, щодня перевіряє, чи пора продовжити |
| [`acme.caddy`](acme.caddy) | `http://acme.vilnaos.com`: Caddy віддає файли перевірки, які пише `lego`; statichost переадресовує туди `/.well-known/acme-challenge/*` ([`_redirects`](../public/_redirects)) |
| [`../../tools/site_guard.py`](../../tools/site_guard.py) + `vilna-site-guard.timer` | щохвилини питає обидва хости; коли statichost мовчить 3 хвилини поспіль, а запасний хост живий, переводить корінь і `www` на VPS, а коли statichost 20 хвилин стабільний і з перемикання минуло понад 65 хвилин, повертає назад |
| [`install.sh`](install.sh) | ставить усе це на сервер |

Сервер нічого не отримує з GitHub, крім публічного коду: ключів до сервера в GitHub немає.

## Установлення (Denys або хтось із доступом SSH)

Спершу потрібні запис A `acme.vilnaos.com` у deSEC і bunny (`dns.yml` пише його після злиття) і правило `/.well-known/acme-challenge/*` на statichost (публікується разом із сайтом). Перевірка: `curl -sI http://vilnaos.com/.well-known/acme-challenge/test` має віддати `302` з `Location: http://acme.vilnaos.com/...`, а не сторінку 404. Токенів DNS на сервері немає, доки не ввімкнено автоперемикання (розділ нижче).

```sh
ssh <вхід адміністратора>@<адреса VPS>   # своїм ключем, адреса — у запису A acme.vilnaos.com
cd /opt/VilnaOS && git pull
sh reports/deploy/install.sh          # новий Caddyfile з рядком import /etc/caddy/sites/*.caddy
sh site/deploy/install.sh
systemctl start vilna-site-cert.service
journalctl -u vilna-site-cert -u vilna-site-update --since -10min
```

Перевірка з будь-якого комп'ютера, поки DNS ще веде на statichost:

```sh
curl -sI --resolve vilnaos.com:443:217.160.125.31 https://vilnaos.com/ | grep -i -E "^(HTTP|content-security|strict-transport)"
curl -sI --resolve vilnaos.com:443:217.160.125.31 https://vilnaos.com/uk/nema/ | head -1   # 404
curl -sI --resolve www.vilnaos.com:443:217.160.125.31 https://www.vilnaos.com/ | grep -i location
python3 tools/site_dns.py probe
```

## Автоперемикання

Перевірка не з GitHub Actions: 17.12.2026 їхня черга тримала запуск понад 20 хвилин, а сайт лежав майже три години. Тому `tools/site_guard.py` працює на цьому ж VPS щохвилини (systemd timer), питає обидва хости за адресою (так само, як `site_dns.py probe`) і сам викликає той самий код, що й ручне перемикання (`failover`).

Правила (значення за замовчуванням, змінюються в `guard.conf`: `FAILS`, `RETURN_OKS`, `MIN_DWELL`, `MAX_MOVES`):

- statichost не відповідає 3 запуски поспіль, запасний хост у порядку, сайт на statichost → корінь і `www` на VPS;
- сайт перемкнув сам скрипт, statichost 20 запусків поспіль у порядку й минуло понад 65 хвилин (більше за TTL 3600 с) → назад на statichost; перемикання вручну (`site-watch.yml`, «move to») скрипт назад не повертає;
- не більше 4 переміщень за добу, потім скрипт зупиняється й чекає людину; якщо не відповідають обидва хости, не робить нічого й каже про це один раз;
- кожне переміщення й кожна зупинка йдуть у шабат-затвор (`/kuma` на 127.0.0.1:8099), тож ntfy скаже Denys (у тиху пору затвор тримає повідомлення, а саме переміщення не чекає).

Керування: `python3 /opt/VilnaOS/tools/site_guard.py status | pause | resume` (`pause` на час робіт на VPS чи statichost). Журнал: `journalctl -u vilna-site-guard -n 50`.

Токени DNS: файл `/etc/vilna-site/guard.conf` (права 0600, лише root): рядки `DESEC_TOKEN=…` і `BUNNY_API_KEY=…`. Їх створює й кладе на сервер Denys; у git їх немає. Таймер вмикається, лише коли обидва токени є. Поки сайт переведено вручну (або скрипт ще нічого не переміщував), він раз на 10 хвилин читає в провайдерів, куди зараз вказує DNS: тож не тягне назад на statichost сайт, який уже переведено вручну, і помічає ручне повернення. Автоматично повертає лише те, що переніс сам.

Швидкість: виявлення займає 3 хвилини, але DNS-кеші тримають стару адресу до TTL (3600 с, ADR 0032), тож частина відвідувачів побачить зміну лише за годину.

## Обмеження

- Лише IPv4: у VPS немає IPv6. Поки сайт на запасному хості, AAAA для кореня немає.
- Сайт і сервер звітів на одній машині: якщо одночасно ляжуть statichost і VPS, сайту не буде.
- Продовження сертифіката проходить через statichost: якщо statichost лежить у день продовження, `lego` спробує наступного дня (продовжує за 30 днів до кінця). Після перемикання на VPS Let's Encrypt приходить на VPS напряму.
- Caddy з Debian 13 (2.6): `handle_errors` віддає сторінку 404 на будь-яку помилку, з її власним кодом.
