# Сайт vilnaos.com

Статичний сайт Vilna OS: звичайні HTML-файли в [`public/`](public/), без JavaScript і без жодного ресурсу з інших серверів. Хостинг роздає теку `public/` як є, збірки на його боці немає.

Сайт десятьма мовами з [ADR 0009](../docs/adr/0009-languages.md). Англійська — за замовчуванням, у корені; решта — під `/<мова>/` (`/uk/`, `/es/`, `/pl/`, `/de/`, `/fr/`, `/it/`, `/ro/`, `/cs/`, `/lt/`). Старі адреси `/en/…` ведуть на корінь (301, [`public/_redirects`](public/_redirects)).

| Адреса (англійська; інші мови — з префіксом) | Сторінка |
| --- | --- |
| `/` | головна для нової людини: стан системи, чотири ситуації (стани з `features.toml`), кому пробувати зараз, шкала термінів і часті питання (`#faq`). Меню на всіх сторінках складає `site_nav` у `build_site.py` |
| `/gloxi/` | Gloxi 0.2 preview для тестувальників (індексується) |
| `/features/` | «А Vilna так може?»: що вміє сама система — ситуації й таблиця функцій, кожна з позначкою стану; асистентові (`page = "gloxi"`) — на `/gloxi/`. Список, стани й шляхи в коді — [`src/features.toml`](src/features.toml); коли щось виходить у випуску, змініть там `state` |
| `/privacy/` | політика приватності за GDPR: сайт, відгуки, звіти про збої, Gloxi, обробники, права (`noindex` до релізу) |
| `/feedback/` | форма відгуку без JavaScript і без GitHub; надсилає на `reports.vilnaos.com/v1/feedback` ([протокол](../reports/docs/protocol.md)); помилку сервер повертає якорем `#error-<поле>`, її показує CSS `:target` |
| `/feedback/thanks/` | «Дякуємо», сюди сервер звітів повертає після надсилання |
| `/measurements/` | заміри Gloxi: якість, відомі провали, швидкість, переклад, з умовами кожного заміру. Числа беруться з [`docs/benchmarks.md`](../docs/benchmarks.md): спершу запис туди, потім на сторінку (дату й клітинки таблиць міняти в `src/pages/measurements.html`, тексти в JSON) |
| `/sandro/` | шар безпеки Sandro: «нічого важливого без вашого дозволу». Ілюстрація Дмитра Сізьміна (`assets/shar-bezpeky.svg`, перефарбована під світлу тему, варіант без написів): заголовок вікна і кнопки «Відмовити»/«Дозволити» — справжній текст поверх картинки (`.illus .ov` у `site.css`, місця в координатах рисунка 1200×800), тож кожна мова має свій |
| `/local-ai/` | ШІ у Vilna: асистент думає на вашому комп'ютері, а не в чужій хмарі (`assets/shi-u-vilna.svg`, Дмитро Сізьмін) |
| `/blavet/` | перший випуск Vilna «Blavet»: назва, знак, шпалери (`noindex`, лише за прямим посиланням) |
| `/alpha/` | список тестерів: кого шукаємо й форма запису на `reports.vilnaos.com/v1/tester`; посилання в підвалі всіх сторінок, подяка — `/alpha/thanks/` (`noindex`); план — [`docs/alpha-testers.md`](../docs/alpha-testers.md) |
| `/404.html` | сторінка «не знайдено», для кожної мови своя |
| `/trademarks/` | політика торгових марок: назви й логотипи (`noindex`; юрист ще не перевіряв), посилання в підвалі |
| `/security/` | як приватно повідомити про вразливість (посилання «Безпека» в підвалі) |
| `/.well-known/security.txt` | контакт для вразливостей (RFC 9116) |
| `/llms.txt` | короткий опис проєкту англійською для ШІ-асистентів і пошуку ([llmstxt.org](https://llmstxt.org/)); джерело — [`src/llms.txt`](src/llms.txt), збірка копіює його |
| `/sitemap.xml` | карта сайту: усі сторінки без `noindex` усіма мовами з `hreflang`; генерує `build_site.py`, `robots.txt` посилається на неї |
| `/<ключ>.txt` | ключ IndexNow (32 шістнадцяткові знаки, текст файлу = ключ): через нього Bing та інші пошуковики приймають від нас повідомлення про змінені сторінки. Ключ публічний за задумом. Надіслати: `python3 tools/indexnow.py --send` після того, як хостинг опублікував зміну (без `--send` лише показує запит) |

## Як змінювати текст

Сторінки HTML у `public/` генерує [`tools/build_site.py`](../tools/build_site.py); руками їх не правимо.

- [`src/layout.html`](src/layout.html) — шапка, меню мов, підвал; [`src/pages/*.html`](src/pages/) — вміст сторінок з полями `{{назва}}`.
- [`src/i18n/<мова>.json`](src/i18n/) — тексти. Усі десять файлів мають однаковий набір ключів, інакше збірка падає.
- Після змін: `python3 tools/build_site.py`, і закомітити `src/` разом із `public/`.

Переклади es, pl, de, fr, it, ro, cs, lt зроблено машинно (Claude) і ще не вичитано носіями мов; формат JSON підтримує Weblate.

Відгуки тестувальників приходять через форму [`.github/ISSUE_TEMPLATE/gloxi-feedback.yml`](../.github/ISSUE_TEMPLATE/gloxi-feedback.yml) з міткою `gloxi-feedback` і через `/feedback/` на сервер звітів (ADR 0018).

Власника й контакт на `/privacy/` задають рядки `owner` і `contact` у кожному `src/i18n/<мова>.json`; поки (рішення Denys 12.11.2026) — без імені, контакт через форму. Сторінка правової інформації (Aviso legal / Impressum) уже написана, `src/pages/legal.html` і рядки `legal_*`, але не публікується: щоб увімкнути, додайте `"legal": ("legal.html", "legal/index.html", NOINDEX)` у `PAGES` і посилання в підвал, коли буде рішення про ім'я, адресу й пошту.

## Структуровані дані

Головна й `/gloxi/` несуть розмітку schema.org у `<script type="application/ld+json">` (функція `structured_data` у `build_site.py`): назви, що таке Vilna OS і Gloxi, ліцензія, посилання на код. Браузер її не виконує, CSP не заважає. `check_site.py` дозволяє лише такий `<script>`, без `src`, і перевіряє, що в ньому правильний JSON. Факти в розмітці й у `src/llms.txt` мають збігатися з текстом сторінок: мови — «зараз 10, скоро 15», без внутрішніх назв.

## Перевірка

```sh
python3 tools/check_site.py
```

Скрипт (і CI) перевіряє: жодного `<script>`, `<iframe>`, `style=` чи `on…=`; усі `src` і стилі локальні; локальні посилання існують; кожна сторінка є всіма десятьма мовами з правильним `lang`; `public/` збігається з тим, що генерує `build_site.py`; `security.txt` не прострочений.

Подивитися локально: `python3 -m http.server -d site/public 8000` і відкрити http://127.0.0.1:8000/.

## Як додати сторінку

1. Створіть `src/pages/<назва>.html` (на початку коментарі `<!-- title: … -->`, `<!-- description: … -->`, за потреби `<!-- nav: … -->`).
2. Додайте її в `PAGES` у `tools/build_site.py`, а тексти — в усі десять JSON.
3. `python3 tools/build_site.py && python3 tools/check_site.py`.

## Розгортання: statichost.eu

Сайт має два хости й DNS у двох провайдерів ([ADR 0032](../docs/adr/0032-site-hosts-dns.md)): основний — statichost.eu (нижче), запасний — копія на VPS IONOS ([`deploy/`](deploy/)); записи DNS — у [`dns/`](dns/). Записи в таблиці «Записи DNS в Arsys» нижче діють, доки NS vilnaos.com ще в Arsys.

Хостинг — [statichost.eu](https://statichost.eu/) (рішення Denys 3.11.2026). Публікує й змінює DNS лише Denys або за його згодою.

- [`statichost.yml`](statichost.yml): збірки немає, публікується тека `public/` як є.
- [`public/_headers`](public/_headers): заголовки безпеки для всього сайту (CSP без сторонніх джерел; `form-action` дозволяє лише сервер звітів і повернення на vilnaos.com; HSTS на рік, `no-referrer`; `includeSubDomains` і `preload` не додаємо, доки всі піддомени не перевірено на HTTPS). Самі `_headers` і `_redirects` відвідувачам не віддаються: для них у `_redirects` є примусові правила `404!`, а на запасному хості `update.sh` прибирає їх з копії. Переадресації statichost з `www.vilnaos.com`, `vilnaos.es`, `.eu`, `.online` (відповідь 301) несуть власний заголовок платформи `max-age=31536000; includeSubDomains; preload`; `_headers` на них не діє. Він покриває лише ці імена та їхні підімена, не `flatpak` чи `reports`. У список preload браузерів ці домени не подаємо (пентест, хвиля B, 01.12.2026).
- На кожній сторінці `<link rel="canonical">` на https://vilnaos.com/…, тож копії на інших адресах не заважають пошуку.

### Один раз у панелі statichost.eu

1. Створити сайт (назва, наприклад, `vilnaos`), репозиторій `https://github.com/StDenis1980/VilnaOS.git` (публічний, ключ не потрібен), гілка `main`, **working directory: `site`**.
2. Settings → Domains: додати `vilnaos.com` і `www.vilnaos.com`. Точну адресу для DNS (`<назва>.statichost.page`) показує ця ж сторінка.
3. Автооновлення: у GitHub, Settings → Webhooks → Add webhook, payload URL `https://builder.statichost.eu/<назва сайту>`, content type `application/json`, «Just the push event».

### Записи DNS в Arsys

| Домен | Тип | Значення |
| --- | --- | --- |
| `vilnaos.com` | ALIAS, якщо Arsys його має; інакше A + AAAA | `<назва>.statichost.page.` або `95.217.26.94` і `2a01:4f9:c01f:8002::` ([документація](https://www.statichost.eu/docs/domains/), звірити з панеллю) |
| `www.vilnaos.com` | CNAME | `<назва>.statichost.page.` |
| `vilnaos.com` | CAA | `0 issue "letsencrypt.org"` — лише після того, як statichost підтвердить, який центр сертифікації він використовує |
| `vilnaos.com`, `.es`, `.eu`, `.online` | MX | `0 .` (пошти поки немає) |
| ті самі | TXT | `v=spf1 -all` |
| `_dmarc.` кожного | TXT | `v=DMARC1; p=reject` |

HTTPS-сертифікат statichost випускає сам після першого запиту на домен.

### vilnaos.es, vilnaos.eu, vilnaos.online

Переадресацію за доменом (host → host) документація statichost не описує, а `_redirects` працює лише за шляхом. Поки ці три домени стоять лише із захисними поштовими записами й не відкривають сайт. Варіанти пізніше: спитати підтримку statichost про переадресацію доменів-синонімів або увімкнути переадресацію в Arsys, якщо вона працює через HTTPS.

### Перевірка після підключення

```sh
curl -sI https://vilnaos.com/ | grep -i -E "^(HTTP|content-security|strict-transport)"
curl -s https://vilnaos.com/.well-known/security.txt | head -3   # тека з крапкою має віддаватися
curl -sI http://vilnaos.com/ | head -3                           # має вести на https
```

## Запуск

З випуском нової версії Gloxi: оновити номер і дату (`gloxi_install_soon`, `home_try_p` у JSON, `src/llms.txt`) і стани в [`src/features.toml`](src/features.toml) (`release` та `state`).

Головна й `/gloxi/` відкриті раніше, у грудні 2026 (рецензенти грантів дивляться сайт): `robots.txt` дозволяє все, а сторінки, ще не готові для пошуку (`/privacy/`, `/blavet/`, `/security/`, `/feedback/`), мають `noindex`.

Раз на рік оновлювати `Expires` у `security.txt` (CI нагадає, коли строк мине).
