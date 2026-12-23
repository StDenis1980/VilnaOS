<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# SearXNG для Gloxi (конфігурація)

Шаблони для **власного** приватного екземпляра [SearXNG](https://docs.searxng.org/) на VPS, з якого клієнт веб-пошуку Gloxi бере JSON-API. Це не публічна метапошукова служба.

Цей каталог **нічого не розгортає**. Живого екземпляра з цієї здачі немає і не перевірялось. У файлах лише заглушки (`search.example.invalid`, `replace-on-the-host`, діапазони документації RFC 5737 / RFC 3849). Справжніх імен хостів, адрес, ключів і контактів тут немає.

## Що входить

| Файл | Призначення |
| --- | --- |
| [`core-config/settings.yml`](core-config/settings.yml) | Налаштування SearXNG: JSON увімкнено, обмеження формату — на nginx; без метрик; `safe_search`; limiter; короткий список європейських і відкритих рушіїв |
| [`core-config/limiter.toml`](core-config/limiter.toml) | Ліміт частоти: довірений проксі лише localhost, `pass_searxng_org` вимкнено |
| [`compose.yaml`](compose.yaml) | SearXNG + Valkey; порт ядра лише на `127.0.0.1:8080`; Valkey не публікується |
| [`env.example`](env.example) | Зразок змінних для `.env` на хості (секрет сюди не вписувати) |
| [`nginx/http-rate-limit.conf`](nginx/http-rate-limit.conf) | Зона `limit_req` / `limit_conn` для контексту `http` |
| [`nginx/searxng-site.conf`](nginx/searxng-site.conf) | Сайт: rate limit, `access_log off`, JSON і весь сайт лише з локальних і довірених адрес |
| [`systemd/vilna-searxng.service`](systemd/vilna-searxng.service) | Unit, який піднімає compose з `/opt/vilna/searxng` |
| [`TESTERS.md`](TESTERS.md), `compose.testers.yaml`, `nginx/searxng-testers-site.conf` | Доступ тестерів за паролем замість адреси |
| [`RUNBOOK.md`](RUNBOOK.md) | Оновлення, перевірка, відкат |
| [`WHAT-IS-COLLECTED.md`](WHAT-IS-COLLECTED.md) | Що сервіс збирає — і що ще треба перевірити наживо |

Клієнт Gloxi (окрема задача) читає адресу з конфігурації; у постачанні вона порожня. Сюди її не записуємо.

## Рушії

Увімкнено лише те, що в `keep_only`: європейські загальні пошуковики (Qwant, Mojeek, Seznam, Swisscows, Marginalia, Mwmbl) і відкриті джерела (Вікімедіа, OpenStreetMap / Photon, arXiv, CORE, Europe PMC, MDN). Google, Bing, Startpage, DuckDuckGo, Brave, Yandex та інші зайві рушії **не завантажуються**. Імена звірено з типовим `searx/settings.yml` SearXNG master станом на 5 грудня 2026; після закріплення версії образу їх треба звірити ще раз.

## Як перевірити шаблони (без розгортання)

З кореня репозиторію, лише стандартна бібліотека й pytest:

```sh
python3 -m pytest -q infra/searxng/tests
```

Тести не звертаються до мережі, не запускають контейнери і не контактують із VPS.
