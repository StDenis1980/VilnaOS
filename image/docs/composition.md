# Структура і склад образу Vilna

Стан: **чернетка v0.5** (2 листопада 2026). Документ визначає, з яких шарів складається Vilna, що ми беремо з Aeon Desktop без змін, що замінюємо і що додаємо. Машиночитний список пакетів — [`../packages.yaml`](../packages.yaml).

Збірка образу запланована на етап 2 дорожньої карти (квітень–вересень 2027, див. [`../../docs/roadmap.md`](../../docs/roadmap.md)). Склад визначаємо вже зараз, паралельно з Gloxi 0.1, щоб компоненти Gloxi й Sandro одразу писалися під реальну систему.

Склад Aeon взято з `patterns-aeon.spec` (джерело: [src.opensuse.org/rpm/patterns-aeon](https://src.opensuse.org/rpm/patterns-aeon)). Aeon — rolling-дистрибутив на базі Tumbleweed, тому список треба звіряти з актуальною версією перед кожною збіркою.

## 1. Принципи

1. **Vilna = Aeon + тонкий шар Vilna.** Беремо вимоги патерна `aeon_base` майже цілком (без брендування Aeon) у свій патерн `vilna_base`. Чим менше ми змінюємо Aeon, тим менше роботи при кожному оновленні Tumbleweed. Для одного розробника це головне правило.
2. **Нічого не видаляємо з Aeon без причини.** Видалення пакета з базового патерна означає вічну підтримку розбіжності. Видаляємо лише те, що конфліктує з Vilna або порушує її обіцянки (приватність, безпека).
3. **Замінюємо лише брендування.** Логотипи, назва ОС, шпалери, тема входу — через стандартні пакети `*-branding-*`, як це робить сам openSUSE.
4. **Хост мінімальний, програми — Flatpak.** Як і в Aeon: у системному образі лише те, що мусить бути частиною ОС. Користувацькі програми ставляться як Flatpak, інструменти розробника — у Distrobox, а програми з файлів `.deb` — у прихований контейнер Debian ([ADR 0034](../../docs/adr/0034-deb-apps.md)).
5. **Компоненти Vilna — звичайні RPM-пакети** в нашому проєкті Open Build Service. Їх можна встановити й прибрати окремо, і вони оновлюються через `transactional-update` разом із системою.
6. **Мала модель — в образі.** Ваги локальної моделі за замовчуванням (пропозиція — Qwen3 4B Q4_K_M, ≈2,5 ГБ, [ADR 0008](../../docs/adr/0008-default-local-model.md)) входять в ISO і систему, бо Gloxi веде встановлення без мережі ([ADR 0006](../../docs/adr/0006-conversational-installer.md), [`installer.md`](installer.md)). Більші моделі завантажуються за бажанням.

## 2. Шари системи

```
┌──────────────────────────────────────────────────────────────────────────┐
│ 6. Дані користувача: /home (окремий підтом btrfs, знімки Mitos)          │
├──────────────────────────────────────────────────────────────────────────┤
│ 5. Програми: Flatpak (Flathub) + Distrobox для інструментів              │
├──────────────────────────────────────────────────────────────────────────┤
│ 4. Шар Vilna (наші RPM):                                                 │
│    Sandro · Gloxi (системний сервіс + клієнт сеансу) · шлюз приватності  │
│    MCP-сервери · рушій локальної моделі · брендування · перший запуск   │
├──────────────────────────────────────────────────────────────────────────┤
│ 3. Робоче середовище: GNOME (Wayland), portals, AT-SPI, GNOME Online     │
│    Accounts, Nautilus, gnome-software з Flatpak                          │
├──────────────────────────────────────────────────────────────────────────┤
│ 2. База Aeon: systemd, NetworkManager, PipeWire, CUPS, SELinux, polkit,  │
│    snapper, transactional-update, zypper, podman                         │
├──────────────────────────────────────────────────────────────────────────┤
│ 1. Завантаження: shim + systemd-boot, шифрування диска з TPM2, ядро      │
│    kernel-default (openSUSE), прошивки                                   │
└──────────────────────────────────────────────────────────────────────────┘
       Шари 1–4 — незмінна коренева система (btrfs, лише читання)
```

## 3. Що беремо з Aeon без змін

Групи взято з коментарів у `patterns-aeon.spec`. Колонка «Навіщо Vilna» показує, на що з цього спираються Gloxi та Sandro.

| Група Aeon | Основне | Навіщо Vilna |
| --- | --- | --- |
| bootloader | shim, systemd-boot (`sdbootutil`), `dracut-pcr-signature`, efibootmgr | Secure Boot і шифрування диска з TPM2 з коробки |
| base | systemd, NetworkManager (Wi‑Fi, Bluetooth), sudo, chrony, curl | NetworkManager — інструмент Sandro для мережевих дій R3 |
| base_zypper | `transactional-update`, zypper | Атомарні оновлення і встановлення наших RPM |
| snapper, btrfsmaintenance | знімки btrfs | Основа відкату Mitos |
| selinux | `selinux-policy-targeted`, policycoreutils, container-selinux | Aeon працює з **SELinux enforcing**. Sandro і Gloxi потребують власного модуля політики (розд. 5) |
| defaults | audit, systemd-coredump | Журнал аудиту ядра доповнює журнал Mitos |
| desktop-common | PipeWire, CUPS і драйвери принтерів, sane, udisks2, upower, `xdg-desktop-portal-gtk`, `kernel-firmware-all`, `sof-firmware` | Залізо «просто працює»; udisks2 і upower — інструменти для R0-запитів |
| desktop-gnome | GNOME Shell (Wayland), gdm, Nautilus, gnome-software, flatpak, `xdg-desktop-portal-gnome`, `at-spi2-core`, `polkit-gnome`, `gnome-online-accounts`, `gnome-keyring`, `power-profiles-daemon`, шрифти Noto/DejaVu/Source | Portals і AT-SPI — інтерфейси Sandro (розд. 9 permissions.md); GNOME Online Accounts — джерело календаря й пошти для MCP-серверів |
| x11 | xorg-x11-server, libinput | Сумісність для старих програм (XWayland) |
| systemd-zram | `systemd-zram-service` | Важливо для 8 ГБ RAM з локальною моделлю |
| Containers | podman, distrobox | Інструменти розробника і програми з файлів `.deb` ([ADR 0034](../../docs/adr/0034-deb-apps.md), пакет `vilna-deb`) поза незмінною системою |
| TPM2 | tpm2.0-tools, tss | Шифрування диска; у майбутньому — захист ключів журналу Mitos |
| Firstboot | ignition, combustion, `gnome-initial-setup` | Перший запуск; додаємо сторінки Vilna (розд. 4.6) |
| Virtualisation | spice-vdagent, qemu-guest-agent | Тестування образу у віртуальних машинах |

Мінімальне залізо Vilna (Intel Core 8-го покоління / AMD Ryzen 2000) підтримує набір інструкцій x86-64-v3 (AVX2) і має вбудований TPM2 (Intel PTT / AMD fTPM), тож оптимізовані збірки Aeon і шифрування з TPM2 на ньому працюють. Перевірити на реальному ноутбуці на етапі 2.

## 4. Що додає Vilna

Усі пакети нижче — наші, збираються в OBS-проєкті Vilna. Ліцензії — за [`../../LICENSING.md`](../../LICENSING.md).

### 4.1. Патерн і реліз

| Пакет | Що робить | Ліцензія |
| --- | --- | --- |
| `patterns-vilna` | Патерн `vilna_base`: вимоги `aeon_base` без `Aeon-release`, логотипів Aeon і `malcontent-control` (сам `aeon_base` вимагає брендування Aeon) і всі пакети Vilna | GPL-3.0-or-later |
| `Vilna-release` | `/etc/os-release` (`NAME="Vilna"`, `ID=vilna`, `ID_LIKE="opensuse-tumbleweed opensuse suse"`), адреси оновлень і підтримки | GPL-3.0-or-later |

### 4.2. Sandro

| Пакет | Що робить |
| --- | --- |
| `sandro` | Сервіс шлюзу дозволів (systemd-юніт, окремий системний користувач `sandro`), Keros, Mitos |
| `sandro-polkit` | Увійшов у пакет `sandro`: дії `org.vilna.sandro.*` (`org.vilna.sandro.policy`), правило `50-sandro-actions.rules` (адміністратор біля комп'ютера ставить програми без пароля) і `40-sandro-gloxi.rules`, яке не дає користувачам Gloxi (`gloxi-<uid>`, `vilna-llm`) жодної дії polkit (розд. 9.2 permissions.md) |
| `sandro-selinux` | Модуль SELinux: домени `sandro_t` і `gloxi_t`, що Gloxi може говорити лише з сокетом Sandro |
| `sandro-dialog` | Діалог підтвердження в сеансі GNOME (окремий процес, приймає лише реальне введення) |
| `sandro-manifests` | Маніфести програм із Flatpak, якими Gloxi користується через Sandro, і їхні юніти `vilna-mcp-ext-*@` ([`../../sandro/catalogue/`](../../sandro/catalogue/README.md): спершу п'ять програм Tinta Office). Пізніше — D-Bus-інтерфейси GNOME |

### 4.3. Gloxi

| Пакет | Що робить |
| --- | --- |
| `gloxi` | Системний сервіс асистента (окремий користувач `gloxi`, обмеження systemd з розд. 9.1 permissions.md), маршрутизатор моделей |
| `gloxi-session` | Клієнт у сеансі користувача: вікно чату, гаряча клавіша, сповіщення. У Vilna — **RPM** (рішення 2.11.2026), бо говорить із системним сокетом Sandro; для звичайного Linux той самий код іде як Flatpak |
| `gnome-shell-extension-vilna` | Розширення GNOME Shell Vilna ([`../../shell-extension/`](../../shell-extension/)): латинська розкладка в полях паролів (зокрема на екранах входу й блокування), Gloxi поверх усіх вікон, смуга екрана під панель Gloxi на етапі B. Увімкнене для всіх користувачів і для `gdm`. Малює док у кольорах Vilna. Пізніше — кнопка й швидкий виклик Gloxi з верхньої панелі |
| `gnome-shell-extension-dash-to-dock` | Док стільниці: [Dash to Dock](https://github.com/micheleg/dash-to-dock) без змін (GPL-2.0-or-later), з тегу випуску, SHA-256 у `_service`. Знизу, ховається, коли вікно в фокусі його закриває; налаштування — у `30_Vilna.gschema.override` (`vilna-branding`), вигляд — з розширення Vilna. Чому так — [`docs/design/desktop/`](../../docs/design/desktop/README.md) |

### 4.4. Шлюз приватності, MCP-сервери, модель

| Пакет | Що робить | Ліцензія |
| --- | --- | --- |
| `vilna-privacy-gateway` | Бібліотека шлюзу приватності | Apache-2.0 |
| `vilna-mcp-files` | MCP-сервер «файли» | Apache-2.0 |
| `vilna-mcp-settings` | MCP-сервер «налаштування GNOME»: тема, акцент, розмір тексту, нічне світло, «не турбувати», звук (GSettings і PipeWire, [ADR 0023](../../docs/adr/0023-gloxi-calendar-settings-hotkey.md)) | Apache-2.0 |
| `vilna-mcp-calendar` | MCP-сервер «календар»: читання і запис простих подій (без повторів і запрошених), календарі GNOME і GNOME Online Accounts через Evolution Data Server ([ADR 0023](../../docs/adr/0023-gloxi-calendar-settings-hotkey.md)) | Apache-2.0 |
| `vilna-mcp-mail` | MCP-сервер «пошта»: читання (IMAP), чернетки, надсилання (SMTP) лише після «так» людини щоразу; облікові записи з GNOME Online Accounts ([ADR 0030](../../docs/adr/0030-gloxi-mail.md)) | Apache-2.0 |
| `vilna-mcp-desktop` | MCP-сервери стільниці: батарея, сповіщення, програвачі, блокування екрана (`vilna-mcp-desktop`), дозволи порталів Flatpak (`vilna-mcp-portals`), вікна інших програм через доступність AT-SPI без захищених програм (`vilna-mcp-atspi`); кожен за фільтром D-Bus зі свого маніфесту Sandro ([ADR 0031](../../docs/adr/0031-sandro-portals-dbus-atspi.md)) | Apache-2.0 |
| `xdg-dbus-proxy` | Фільтр D-Bus для інструментів Sandro (ADR 0031) | LGPL-2.1-or-later |
| `vilna-mcp-apps` | MCP-сервер «програми»: пошук, встановлення, оновлення і видалення Flatpak через libflatpak від системного користувача `vilna-apps` (polkit дає йому лише це, без нових джерел), і `vilna-mcp-launcher` — запуск встановленої програми; лише через Sandro ([ADR 0012](../../docs/adr/0012-recommended-apps-and-install-via-gloxi.md), [`mcp/apps`](../../mcp/apps/README.md)) | Apache-2.0 |
| `vilna-software-picks` | Добірка «Рекомендовано Vilna»: метадані AppStream, за якими GNOME Software показує вибрані програми Flathub (ADR 0012) | GPL-3.0-or-later |
| `vilna-windisk` | Диск Windows поруч ([ADR 0035](../../docs/adr/0035-windows-disk.md)): знімає заборону openSUSE на драйвер `ntfs3`, розділи NTFS на внутрішніх дисках відкриває через ntfs3 лише для читання (теки OneDrive і Dropbox з «Файлами на вимогу» стають теками), служба користувача каже про файли лише в хмарі | GPL-3.0-or-later |
| `vilna-welcome` | Картки першого запуску ([#1008](https://github.com/StDenis1980/VilnaOS/issues/1008)): 4 картки після першого входу з «Пропустити», знову відкриваються зі списку програм | GPL-3.0-or-later |
| `vilna-pdf-search` | «Створити PDF із пошуком» у «Файлах» для сканів і фото: OCRmyPDF і Tesseract з мовними даними Вільна, усе на комп'ютері (#1122) | GPL-3.0-or-later |
| `vilna-erase` | «Стерти все» перед продажем чи передачею комп'ютера ([ADR 0044](../../docs/adr/0044-erase-computer.md)): знищує ключі зашифрованого диска й вимикає комп'ютер; лише людина з паролем адміністратора | GPL-3.0-or-later |
| `vilna-mcp-mail` | MCP-сервер «пошта» (IMAP / SMTP) | Apache-2.0 |
| `llama.cpp` (`llama-server`) | Рушій локальної моделі. Перевірити, чи є актуальний пакет у Tumbleweed; якщо ні — збираємо самі | MIT (upstream) |
| `vilna-model-default` | Ваги моделі за замовчуванням (GGUF; пропозиція — Qwen3 4B Q4_K_M, ≈2,5 ГБ, ADR 0008) у `/usr/share/vilna/models`; оновлюється рідко | Ліцензія моделі |
| `vilna-model-fetch` | Завантаження більших моделей (7–8B) за бажанням, перевірка підпису й хешу | GPL-3.0-or-later |

Ліцензія моделі за замовчуванням має дозволяти її **розповсюдження в складі ОС**, зокрема комерційне. Це умова вибору моделі.

### 4.5. Брендування (замість пакетів Aeon)

Замінюємо пакети Aeon з `branding` у назві на власні з тими самими `Provides`. Це стандартний механізм openSUSE, він не вимагає змін у решті пакетів.

| Пакет Aeon / openSUSE | Замість нього | Що містить |
| --- | --- | --- |
| `Aeon-release` | `Vilna-release` | Назва й версія ОС, репозиторій `vilna.repo` з ключем; сервіс `openSUSE-repos-Tumbleweed` вимагає `patterns-vilna-base`, бо `Vilna-release` KIWI ставить ще в bootstrap |
| `distribution-logos-openSUSE-Aeon`, `distribution-logos-openSUSE-icons` | `distribution-logos-Vilna` | Логотип (поки заглушка), іконки |
| `hicolor-icon-theme-branding-openSUSE` | `hicolor-icon-theme-branding-Vilna` | Іконка `distributor` |
| `gnome-branding-Aeon` | `gnome-branding-Vilna` | Налаштування GNOME (світла тема, шпалери «Сонце», логотип на екрані входу, Gloxi в доку), права адміністратора для wheel (sudo, polkit), logind, transactional-update, сторінки GNOME Initial Setup. Без `aeon-firstboot`: Flatpak ставить `vilna-flatpak-defaults` |
| `systemd-presets-branding-Aeon` | `systemd-presets-branding-Vilna` | Служби за замовчуванням, як в Aeon; власні рішення Vilna — у `vilna-presets` |
| `x86_64_v3-branding-Aeon` | `x86_64_v3-branding-Vilna` | Бібліотеки x86_64_v3 після оновлень |
| `NetworkManager-branding-openSUSE` | `NetworkManager-branding-Vilna` | Перевірка з'єднання для captive portal (поки сервер openSUSE) |
| тема Plymouth `bgrt` | `plymouth-branding-Vilna` | Екран завантаження Vilna: коло-мазок, ластівка, мотиви в манері петриківки, поле пароля диска ([`../plymouth/`](../plymouth/)) |
| `systemd-repart-branding-Aeon` | — (прибрано) | Розмітка для установника tik, ламала перший запуск образу |
| `branding-openSUSE`, `gdm-branding-Aeon`, `gtk2/3/4-branding-openSUSE`, `gnome-menus-branding-openSUSE`, `systemd-default-settings-branding-openSUSE` | `*-branding-upstream` | Нейтральні налаштування самих програм |
| `systemd-icon-branding-openSUSE` | — (прибрано) | Нікому в образі не потрібен |
| `gnome-backgrounds` (лишається) | `vilna-backgrounds` | Сім пар шпалер (світла й темна): «Сонце» (за замовчуванням), «Схід», «Тюльпан», «Соняшник», «Волошка», «Мальва», «Blavet»; петриківський розпис майстрів — пізніше, після договорів |

`gio-branding-openSUSE` і `distrobox-branding-openSUSE` замінено власними `gio-branding-Vilna` і `distrobox-branding-Vilna` (пакет `vilna-branding`). `obs/tools/check_images.py --resolve` у CI і `config.sh` під час збірки образу зупиняються з помилкою, якщо в образі з'являється пакет брендування openSUSE чи Aeon.

Ще лишаються пакети openSUSE без `branding` в назві брендування, але з налаштуваннями openSUSE: `libcontainers-openSUSE-policy`, `openSUSE-build-key`, `aeon-check`. Їх замінимо, коли будуть свої налаштування або сервери. Замість `chrony-pool-openSUSE` стоїть `chrony-pool-Vilna`: час з NTS від Netnod (Швеція), PTB (Німеччина) й TimeNL (Нідерланди), а якщо NTS заблоковано, звичайний NTP від PTB.

#### Правила торгових марок openSUSE

Перевірено 2.11.2026 за [openSUSE:Trademark guidelines](https://en.opensuse.org/openSUSE:Trademark_guidelines). Що вони вимагають від похідного дистрибутива, який змінює openSUSE:

- **Прибрати всі знаки openSUSE** з образу: назву, логотипи, брендування. Кожен пакет, назва якого закінчується на `branding-openSUSE`, треба видалити або замінити: власним пакетом (як у таблиці вище) або нейтральним. Пакетів `*-branding-basedonopensuse` у Tumbleweed немає (перевірено 5.11.2026), тому там, де брендувати самим нічого, беремо `*-branding-upstream`.
- Заголовки пакетів, README і журнали змін можна не чистити, якщо вони не створюють враження офіційного зв'язку з проєктом openSUSE.
- **Можна писати «Based on openSUSE»** (а також «Powered by openSUSE», «Built on openSUSE») поруч із власною маркою: на сайті, в «Про систему», у документації. Дозволу на це не потрібно.
- **Не можна** включати «openSUSE» у назву продукту, компанії чи домену без дозволу. «Vilna», vilnaos.com і gloxi.eu цим правилам не суперечать.
- Збирати можна через KIWI, OBS або власний процес; окремого погодження для цього не потрібно.
- Контакт для питань і дозволів — правління openSUSE (board@lists.opensuse.org).

Брендування Aeon (`*-branding-Aeon`, логотипи Aeon) замінюємо так само: це частина айдентики проєкту openSUSE.

Перед першою публікацією образу треба перевірити, що жоден пакет не тягне брендування openSUSE через залежності: зібрати образ і пошукати в ньому файли й пакети з `openSUSE` та `Aeon` у назві. Перевірку додати в CI збірки образу.

### 4.6. Встановлення, перший запуск і локалізація

| Пакет | Що робить |
| --- | --- |
| `vilna-installer` | Діалогове встановлення з Gloxi і звичайний майстер на тому самому плані ([`installer.md`](installer.md)); з етапу 3 |
| `vilna-mcp-installer` | MCP-сервер встановлення: огляд заліза, дисків, мереж; змінює лише план |
| `vilna-initial-setup` | Додаткові сторінки `gnome-initial-setup`: продовження розмови з Gloxi після встановлення, перенесення файлів, згода на хмару |
| `vilna-locale` | Переклади Gloxi і Sandro; мови за дорожньою картою: uk, en, de, fr, es, pl, lt, далі решта мов ЄС |

Системні локалі (`glibc-locale`), шрифти з кирилицею, латиницею з діакритиками й грецькою (Noto) і розкладки клавіатури вже є в Aeon.

## 5. Що змінюємо в поведінці Aeon

| Що | Зміна | Чому |
| --- | --- | --- |
| Служби за замовчуванням | Вмикаємо `sandrod.socket` (Sandro стартує на вимогу), `sandro-agent.service` у сесії людини і `vilna-flatpak-defaults.service` (програми з Flathub при першому запуску); `gloxi.service` — коли з'явиться системна служба Gloxi | Асистент і вікна підтвердження Sandro працюють з першого запуску |
| SELinux | Додаємо модуль `sandro-selinux`, режим enforcing не змінюємо | Ізоляція Gloxi на рівні ядра на додачу до systemd |
| Знімки snapper | Домашня тека кожної людини — окремий підтом (`BTRFS_SUBVOLUME_HOME=yes` у `/etc/default/useradd`) зі своєю конфігурацією snapper `mitos-<uid>`, яку робить `sandrod mitos-setup`; знімки 30 днів ([ADR 0026](../../docs/adr/0026-mitos-btrfs-snapshots.md)) | Відкат змін Gloxi у файлах людини (у Aeon знімки лише для кореня), без доступу до файлів інших людей |
| Автоматичні оновлення | Залишаємо як в Aeon; Mitos записує кожне оновлення в журнал | Користувач бачить, що змінилося |
| samba, openssh | **Вимкнені за замовчуванням** (рішення 2.11.2026): пакети залишаються, служби не вмикаються через `vilna-presets`. Користувач вмикає в налаштуваннях; через Gloxi — як дія R3 | Принцип найменшої поверхні атаки. Пакети не видаляємо, щоб не розходитися з Aeon |
| Avahi | **Увімкнений** (`vilna-presets`, [#776](https://github.com/StDenis1980/VilnaOS/issues/776)) | Без mDNS мережеві принтери й сканери не знаходяться самі. Ціна: відкритий UDP 5353, і комп'ютер відповідає в мережі на ім'я `vilna-xxxx.local`. Імена `.local` розв'язує `nss-mdns`, а в `systemd-resolved` mDNS вимкнено, щоб не було двох відповідачів |
| Фаєрвол | **`firewalld` увімкнений**, типова зона `public` пропускає лише `ssh` (служба `sshd` вимкнена), `dhcpv6-client` і `mdns` ([#769](https://github.com/StDenis1980/VilnaOS/issues/769)); LLMNR у `systemd-resolved` вимкнено | Пресет openSUSE вмикав `firewalld`, а пакета в образі не було. `mdns` потрібен Avahi. Пошук сканерів лише за WSD (UDP 3702) фаєрвол не пропускає; eSCL і mDNS працюють. LLMNR дає змогу будь-кому в мережі відповісти чужою адресою |
| Шрифти документів | До Carlito з Aeon додано Caladea і Liberation (метрики Cambria, Arial, Times New Roman, Courier New) | Документи з Windows не «їдуть». Flatpak-програма бачить системні шрифти в `/run/host/fonts`, але мусить там їх шукати |
| Друк і сканування | `sane-airscan` (eSCL, WSD), `ipp-usb`, «Сканер документів» (`simple-scan`); друк — CUPS з Aeon | Принтери й МФП з IPP Everywhere/AirPrint працюють без драйверів виробника |
| Розкладка | `Alt+Shift` перемикає мову поряд із `Super+Пробіл`. `Ctrl+Shift` замість нього: `gsettings set org.gnome.desktop.input-sources xkb-options "['grp:ctrl_shift_toggle']"` | Звичка з Windows. Обидва водночас GNOME не вміє, а `Ctrl+Shift` заважав би скороченням на кшталт `Ctrl+Shift+T` |
| Вимкнення | `DefaultTimeoutStopSec=15s` замість 90 с (система й сеанс) | Одна програма, що не відповідає, не тримає вимкнення півтори хвилини |
| kdump | Залишаємо | Видалення не дає переваг і створює розбіжність з Aeon |
| `steam-devices` | Не ставимо за замовчуванням (15.12.2026) | Його правила udev змінюють доступ до `/dev/uinput`, а образ тримає цей вузол лише для root. Контролери Steam працюють в тих, хто ставить окремий набір «Ігри» (`patterns-vilna-games`, патерн `vilna_games`): `transactional-update pkg install patterns-vilna-games`. Перевірка: `tools/test_image_uinput.py` і команда з розділу «Перевірка у VM» нижче |

Перевірка пунктів [#776](https://github.com/StDenis1980/VilnaOS/issues/776) на зібраному образі:

```sh
fc-match Cambria; fc-match Calibri; fc-match Arial        # Caladea, Carlito, Liberation Sans
systemctl is-active avahi-daemon cups                     # active
systemctl show -p DefaultTimeoutStopUSec                  # 15s; те саме з --user
gsettings get org.gnome.desktop.input-sources xkb-options # ['grp:alt_shift_toggle']
getent hosts "$(hostname).local"                          # знаходиться (nss-mdns)
scanimage -L; lpstat -e                                   # пристрої з мережі
```

Фаєрвол і порти ([#769](https://github.com/StDenis1980/VilnaOS/issues/769)):

```sh
systemctl is-active firewalld                             # active
firewall-cmd --get-default-zone                           # public
sudo firewall-cmd --list-services                         # dhcpv6-client mdns ssh
resolvectl status | grep Protocols                        # -LLMNR -mDNS
sudo ss -tulpn | grep -vE '127\.0\.0\.|\[::1\]'        # назовні: лише Avahi (5353) і клієнти DHCP
```

Руками: `Alt+Shift` перемикає мову в сеансі й на екрані входу, значок у панелі змінюється; `Alt+Shift+Tab` не ламає перемикання вікон; мережевий принтер з'являється в діалозі друку без драйвера.

## 6. Програми за замовчуванням (Flatpak)

Встановлюються під час першого запуску з Flathub, а Tinta Office — з власного підписаного Flatpak-сховища Vilna ([ADR 0024](../../docs/adr/0024-vilna-flatpak-repository.md)), куди CI кладе закріплені бандли з релізів Tinta ([`../tinta-bundles.toml`](../tinta-bundles.toml); як саме — [ADR 0011](../../docs/adr/0011-default-office-suite.md), розділ «Як Tinta Office потрапляє в образ»). Пакет `vilna-flatpak-defaults` також робить Tinta Office типовою програмою для документів, PDF, пошти, календарних файлів і контактів. Список — пропозиція для обговорення. LibreOffice, Thunderbird, Papers та інші програми людина може поставити сама з Flathub (через «Програмне забезпечення» або попросивши Gloxi).

**Менеджер програм** — GNOME Software («Програмне забезпечення») з Flathub, як в Aeon. Vilna додає в нього добірку **«Рекомендовано Vilna»** (пакет `vilna-software-picks`) і дає змогу ставити програми через Gloxi: Gloxi пропонує програму, Sandro показує діалог підтвердження (дія R3), `vilna-mcp-apps` її встановлює. Критерії добірки й рівні дозволів — у [ADR 0012](../../docs/adr/0012-recommended-apps-and-install-via-gloxi.md); у дорожній карті це окремий крок наприкінці етапу 2.

| Призначення | Програма | Чому важливо для Gloxi |
| --- | --- | --- |
| Браузер | Firefox. За замовчуванням без спонсорованого вмісту, досліджень, рекомендацій і ШІ-панелі; переклад сторінок лишається (політики, issue #834) | — |
| Офіс | **Tinta Office** (рішення 2.11.2026, [ADR 0011](../../docs/adr/0011-default-office-suite.md)): Tinta Texto, Tinta Calculo, Tinta Presenta, Tinta PDF. Замість LibreOffice і Papers | Файли DOCX/XLSX/PPTX/ODT, з якими працює інструмент «файли»; Tinta має вбудований MCP-сервер, яким Gloxi може керувати через Sandro |
| Пошта, календар, контакти | **Tinta Correo** (частина Tinta Office). Замість Thunderbird, GNOME Calendar і GNOME Contacts | Та сама скринька IMAP і ті самі календарі CalDAV, що й у MCP-серверів «пошта» і «календар»: події, які створює Gloxi, видно в Tinta Correo |
| Базові | Text Editor, Loupe (зображення), Showtime (відео), Decibels (аудіо), Calculator, Clocks, Weather, Maps | — |
| Менеджер паролів | **KeePassXC** (рішення 2.11.2026): офлайн, відкритий формат KDBX, інтеграція з браузером. Синхронізація — пізніше через зашифровану хмару компанії (файл бази в її папці). Розглянути після бети: підтримка браузера в GNOME Secrets для рідного вигляду GNOME | Sandro забороняє читати паролі; має бути зрозуміле місце для них |

## 7. Репозиторії й збірка

- **OBS-проєкт Vilna** — `home:<обліковий запис>:vilna` для початку: наші пакети + брендування, збираються проти Tumbleweed. Опис проєкту, spec-файли і вивантаження з GitHub Actions — у [`../../obs/`](../../obs/README.md).
- **Опис образу:** [`../../obs/images/Vilna/`](../../obs/images/Vilna/) — опис KIWI: патерн `vilna_base` (`obs/packages/patterns-vilna`), поки що диск для віртуальної машини (qcow2). (Старий KIWI-опис `openSUSE-Aeon` з `devel:microos:aeon:images` уже не годиться як основа: його вивели з ужитку у вересні 2025.)
- **Встановлювач:** на етапі 2 — tik (Transactional Installation Kit), як у Aeon, з образом `tik-osimage-Vilna`. Далі — діалогове встановлення з Gloxi ([`installer.md`](installer.md)).
- **Ризик rolling-бази:** Aeon оновлюється разом із Tumbleweed. Потрібна автоматична перевірка образу після кожного оновлення бази (завантаження у VM, запуск Sandro і Gloxi, відкат). Наприклад, власний невеликий тест у CI або openQA пізніше.

## 8. Відкриті питання

1. Яку локальну модель брати за замовчуванням і як перевіряти її ліцензію?
2. ~~Tinta Office поряд із LibreOffice чи замість?~~ Вирішено 2.11.2026: замість ([ADR 0011](../../docs/adr/0011-default-office-suite.md)), в альфі Blavet — остаточно, без умови стабільності (рішення Denys 23.11.2026; [склад альфи](../../docs/alpha-freeze.md)).

## Перевірка у VM: `/dev/uinput` закрито для людини

Після кожного збирання образу, у сеансі звичайної людини (не root), має бути так:

```sh
ls -l /dev/uinput                 # crw------- root root
getfacl -p /dev/uinput | grep -c '^user:[^:]'   # 0: жодного ACL людини
python3 -c 'import os; os.open("/dev/uinput", os.O_WRONLY)'   # PermissionError
```

Якщо відкриття вдається, знайдіть правило udev з `uaccess` для `uinput` (`grep -rl uinput /usr/lib/udev/rules.d /etc/udev/rules.d`) і приберіть пакет, що його приніс. Статична частина перевірки — `tools/test_image_uinput.py`.
