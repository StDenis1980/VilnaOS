# 0024. Gloxi поза Vilna: власне сховище Flatpak замість Flathub

- Стан: Прийнято (Denys, 2026-11-09)
- Дата: 2026-11-09
- Пов'язано: [ADR 0002](0002-first-desktop.md) (GNOME), [ADR 0011](0011-default-office-suite.md) (Tinta Office і Flathub), [ADR 0012](0012-recommended-apps-and-install-via-gloxi.md) (встановлення програм), [`gloxi/README.md`](../../gloxi/README.md) розд. «Flatpak», [roadmap](../roadmap.md)

## Контекст

У Vilna Gloxi ставиться як RPM. Для людей на інших дистрибутивах він уже виходить як Flatpak: CI збирає `gloxi.flatpak`, перевіряє його і за тегом `gloxi-v<версія>` кладе на GitHub Releases. Так можна встановити, але не оновлювати: кожну нову версію людина має завантажити й поставити вручну. План до альфи передбачав Flathub (пункт 6 переліку робіт, березень 2027).

Перевірка вимог Flathub 2026-11-09 ([Requirements](https://docs.flathub.org/docs/for-app-authors/requirements), розділи «Generative AI policy», «Stable releases», «Insufficient development history») показала три перешкоди:

1. **AI.** Маніфести на Flathub не можуть містити нічого, що згенерував AI або написано з його допомогою, і розкриття від цього не звільняє. AI-агенти не можуть відкривати PR із поданням чи автоматизувати його, писати коміти, описи або відповіді рецензентам, а запити на винятки лінтера теж не можна готувати за допомогою LLM. Згенерований AI код самої програми треба розкрити (які частини і в якому обсязі), і рецензенти можуть відхилити подання без розгляду. Gloxi і його маніфест написав Claude, тож подання майже напевно відхилять, а порушення правила може закінчитися забороною публікуватися на Flathub.
2. **Стабільність.** Stable на Flathub приймає лише стабільні версії, а в beta нових програм одразу не беруть. Gloxi до альфи — попередні версії (0.1.0~a1, 0.2).
3. **Історія розробки.** Нові проєкти з короткою історією, як правило, не приймають.

## Рішення

1. **Gloxi на Flathub не подаємо.** Маніфест і PR для Flathub Claude не готує. Якщо колись Denys захоче подати сам, він пише маніфест і PR власноруч і розкриває, що код згенеровано; це окреме рішення.
2. **Власне сховище Flatpak «Vilna».** Це звичайне сховище OSTree, яке можна роздавати з будь-якого статичного хостингу. У нього потрапляє той самий `gloxi.flatpak`, що пройшов перевірки в CI: CI імпортує пакет у сховище (`flatpak build-import-bundle`), підписує коміт і зведення ключем GPG Vilna (`flatpak build-update-repo`) і додає статичні дельти, тож оновлення завантажуються частинами.
3. **Як людина ставить Gloxi:** файл `io.github.stdenis1980.Gloxi.flatpakref` (одне клацання в GNOME Software або `flatpak install --from …`) чи `vilna.flatpakrepo` (джерело програм). Обидва несуть відкритий ключ, тож Flatpak перевіряє підпис кожного завантаження. Рантайм GNOME береться з Flathub (`RuntimeRepo`). Далі GNOME Software сам пропонує оновлення. Файли пише `gloxi/tools/flatpak_repo.py`.
4. **Ключ і адреса.** Ключ підпису створює Denys і зберігає копію поза GitHub; у репозиторії VilnaOS він лежить лише як секрет `VILNA_FLATPAK_KEY`. Адреса сховища — змінна `VILNA_FLATPAK_URL` (лише https). Доки їх немає, справжнє сховище не збирається, а CI на кожному PR перевіряє весь шлях з одноразовим ключем: пакет → підписане сховище → `.flatpakref` → встановлення з перевіркою підпису → запуск.
5. **Хостинг — bunny.net** (Словенія; рішення Denys 2026-11-09): зона Edge Storage у Франкфурті і Pull Zone з власним іменем `flatpak.vilnaos.com` і безкоштовним сертифікатом Let's Encrypt. CI викладає сховище через Edge Storage API (`gloxi/tools/upload_bunny.py`): спершу об'єкти й дельти, потім решту, і лише наприкінці `summary.sig` і `summary`, тож Flatpak ніколи не бачить зведення, яке вказує на ще не викладені об'єкти. statichost.eu, як для сайту, не підходить: він збирає сайт із git, а тисячі двійкових об'єктів OSTree в git не кладуть.
6. **Публікація — лише за згодою Denys.** Крок викладання (`publish` у `flatpak.yml`) працює лише за тегом, лише коли змінна `VILNA_FLATPAK_PUBLISH` дорівнює `true`, і в середовищі GitHub `flatpak-publish`, де Denys може вимагати свого підтвердження для кожного запуску. До 1.0 сховище для тестувальників, і сторінка завантаження про це каже.
7. **Одне сховище для всіх програм Vilna.** Склад образу вже передбачає власне сховище Flatpak для Tinta Office (`image/docs/composition.md`). Це те саме сховище: інші програми додаються в нього тим самим шляхом. З 2026-11-16 у ньому й Tinta Office: закріплені бандли з релізів Tinta ([`image/tinta-bundles.toml`](../../image/tinta-bundles.toml), [ADR 0011](0011-default-office-suite.md)).

## Наслідки

- Люди поза Vilna отримують Gloxi з автоматичними оновленнями без Flathub і без порушення його правил.
- Сховище підписане одним ключем. Якщо ключ втрачено, людям доведеться додати сховище заново з новим ключем; якщо ключ украдено, його треба відкликати й замінити. Тому копія ключа поза GitHub обов'язкова.
- Хостинг потребує місця й трафіку: кожна версія займає приблизно стільки, скільки `gloxi.flatpak` на Releases (без моделі), а модель завантажується окремо з Hugging Face, як і раніше. bunny.net бере $0,01 за ГБ сховища і $0,01 за ГБ трафіку в Європі й Північній Америці, мінімум $1 на місяць (bunny.net/pricing, 2026-11-09). CI щоразу збирає сховище з одного пакета, тож старі об'єкти на сервері лишаються; Flatpak іде лише за зведенням, а прибрати їх можна вручну, коли їх назбирається багато.
- Видимість менша, ніж на Flathub: Gloxi не з'явиться в пошуку GNOME Software, доки людина не додасть сховище. Шлях до людей — сайт vilnaos.com і сама Vilna.
- Правила Flathub про AI так само зачіпають мету ADR 0011 опублікувати Tinta Office на Flathub. Це питання для Tinta (issue #14 у tintaoffice-web), тут його не вирішуємо.
- Пункт 6 переліку робіт до альфи стає «Сховище Flatpak Vilna для Gloxi».
- Далі: Denys створює ключ і налаштовує bunny.net (нижче), записує їх у каталог ресурсів; за його згодою — перша публікація і посилання на сторінці `/gloxi/`.

### Ключ підпису (робить Denys)

```sh
gpg --quick-gen-key 'Vilna Flatpak' ed25519 sign never   # без пароля: CI підписує сам
gpg --export-secret-keys --armor <відбиток> > vilna-flatpak-secret.asc   # копія поза GitHub
```

Вміст `vilna-flatpak-secret.asc` іде в секрет `VILNA_FLATPAK_KEY` (Settings → Secrets and variables → Actions), адреса сховища, наприклад `https://flatpak.vilnaos.com/repo/`, — у змінну `VILNA_FLATPAK_URL` там само. Ключ без пароля, бо CI підписує без людини; захищає його доступ до секретів репозиторію.

### bunny.net (робить Denys)

1. Зареєструватися на bunny.net, додати оплату.
2. **Storage → Add Storage Zone**: назва, наприклад `vilna-flatpak`, тип Standard, основний регіон Frankfurt (DE), без реплікацій. У розділі **FTP & API Access** зони — її пароль (не ключ API облікового запису).
3. **CDN → Add Pull Zone**: назва, наприклад `vilna-flatpak`, походження — **Storage Zone** `vilna-flatpak`, рівень Standard, лише регіони Європи й Північної Америки.
4. У Pull Zone → **Hostnames** додати `flatpak.vilnaos.com`; в Arsys — запис CNAME `flatpak` → `vilna-flatpak.b-cdn.net`; після перевірки — **Add Free Let's Encrypt Certificate** і **Force SSL**.
5. Pull Zone → **Edge Rules → Add Edge Rule**: дія **Override Cache Time** = 0, умова **Request URL**, «Match Any»: `*/summary*`, `*/refs/*`, `*.flatpakref`, `*.flatpakrepo`, `*/delta-indexes/*` (ліміт bunny — 5 умов; `summary*` покриває `summary`, `summary.sig`, `summary.idx`, `summary.idx.sig`). Flatpak від 1.9 читає саме `summary.idx`: без нього клієнти бачать старий каталог (9.12.2026 на bunny він тримався 30 днів, і Lumo з Mistral Vibe не з'являлися до Purge Cache). Ці файли змінюються з кожною версією; об'єкти незмінні й кешуються як звичайно. Правило треба додати до першої публікації: кешоване вже до нього так і лишається до закінчення терміну.
6. У репозиторії VilnaOS (Settings → Secrets and variables → Actions): секрет `BUNNY_STORAGE_PASSWORD` (пароль зони), змінні `BUNNY_STORAGE_ZONE` = `vilna-flatpak`, `VILNA_FLATPAK_URL` = `https://flatpak.vilnaos.com/repo/`. Settings → Environments → `flatpak-publish` → Required reviewers: Denys.
7. Коли все готово і Denys вирішив публікувати — змінна `VILNA_FLATPAK_PUBLISH` = `true`; з наступного тегу `gloxi-v…` сховище викладається після схвалення запуску.

Перевірити після першої публікації: `flatpak install --user --from https://flatpak.vilnaos.com/io.github.stdenis1980.Gloxi.flatpakref`.

## Розглянуті варіанти

- **Flathub, маніфест пише Denys власноруч.** Правила дозволяють, якщо розкрити згенерований код, але рецензенти можуть відмовити без розгляду, а приймають лише стабільні версії з історією. Високий ризик відмови і багато ручної роботи для Denys.
- **Лише GitHub Releases.** Уже працює, але без оновлень і без перевірки підпису: людина мусить сама стежити за версіями і звіряти SHA-256.
- **Hetzner Object Storage** для хостингу: один рахунок із сервером звітів, але свій домен з TLS, найпевніше, потребує CDN чи проксі попереду.
- **OBS (build.opensuse.org) як сховище Flatpak.** OBS уміє збирати Flatpak, але збирав би пакет наново, а не з перевіреного в CI, і прив'язав би Gloxi поза Vilna до інфраструктури openSUSE.
