# Пакети Vilna в Open Build Service

Тут живе все, що потрібно для проєкту Vilna на [build.opensuse.org](https://build.opensuse.org) (OBS): опис проєкту і RPM-пакети. Склад пакетів і причини — [`../image/docs/composition.md`](../image/docs/composition.md).

## Що тут є

| Шлях | Що це |
| --- | --- |
| `project/_meta` | Опис OBS-проєкту: репозиторій `openSUSE_Tumbleweed` (RPM, збірка проти `openSUSE:Factory/snapshot`) і `images` (образи KIWI з цих RPM), x86_64, публікація ввімкнена. `@PROJECT@` і `@USER@` підставляє інструмент |
| `project/_prjconf` | Конфігурація проєкту: для репозиторію `images` — тип KIWI і перевага пакетів брендування Vilna; решта береться з Factory |
| `packages/<назва>/` | Один пакет OBS: spec, `.changes` і джерела. Файли вивантажуються в OBS як є |
| `packages/<назва>/changes.d/<номер PR>.changes` | Запис журналу змін від одного PR, у тому самому форматі, що й у `<назва>.changes` (роздільник, рядок з датою й автором, пункти). Окремий файл, щоб PR не конфліктували в журналі; `obs_sync.py assemble` вставляє ці записи в `<назва>.changes` перед вивантаженням |
| `images/<назва>/` | Один образ KIWI: `<назва>.kiwi`, `config.sh`, `_constraints`. OBS збирає його лише в репозиторії `images`: диск `Vilna` (див. [«Образ»](#образ)) і ISO `Vilna-Live` ([«Живий образ»](#живий-образ-з-установником)) |
| `tools/obs_sync.py` | Збирає пакети й образи з репозиторію (`assemble`) і вивантажує їх в OBS (`upload`) |
| `tools/check_images.py` | Перевіряє описи образів: KIWI читає й перевіряє схему, `config.sh` без синтаксичних помилок, кожен наш пакет з образу справді збирається з `packages/` |
| [`../.github/workflows/obs.yml`](../.github/workflows/obs.yml) | CI: збирає всі RPM і перевіряє описи образів у контейнері Tumbleweed на кожному PR, а на `main` вивантажує все в тестовий проєкт OBS (`OBS_TEST_PROJECT`); у стабільний пакети переносить `nightly-qemu.yml` лише після зелених воріт ([`update-gate.md`](../image/docs/update-gate.md)) |

### Перші пакети

| Пакет | Що містить | Замінює в Aeon |
| --- | --- | --- |
| `Vilna-release` | `/usr/lib/os-release` (`NAME="Vilna"`, `ID=vilna`, `ID_LIKE="opensuse-tumbleweed opensuse suse"`, `LOGO=vilna-logo`) | `Aeon-release` (через `Provides: distribution-release`) |
| `distribution-logos-Vilna` | Іконки `vilna-logo` (світла, `-dark`, symbolic), широкі `vilna-logo-text` і `vilna-logo-text-dark` для «Налаштування → Про систему» (логотип, слово Vilna, знак і назва випуску; малює `docs/design/logo/make_text_logo.py`), `/usr/share/pixmaps/distribution-logos/` з `vilna-logo-login.svg` для екрана входу | `distribution-logos-openSUSE-Aeon` |
| `vilna-presets` | `50-vilna.preset`: samba, openssh вимкнені за замовчуванням; увімкнені `avahi-daemon`, `sandrod.socket` і `vilna-flatpak-defaults.service`; пресет користувача вмикає `sandro-agent.service` | Поки що **доповнює** пресети Aeon, а не замінює їх; згодом стане `systemd-presets-branding-Vilna` (див. нижче) |
| `gloxi` | Gloxi 0.1 preview: команда `gloxi` (чат у терміналі з локальною моделлю). Тарбол робиться з папки [`../gloxi/`](../gloxi/), версія береться з `gloxi/pyproject.toml` | — |
| `python-vilna-sherpa-onnx` | Рушій мовлення Gloxi (ADR 0015): sherpa-onnx з ONNX Runtime, перепаковані двійкові колеса з PyPI (ті самі, що у Flatpak Gloxi; OBS і CI звіряють SHA-256 з `_service`), лише x86_64. Моделей усередині немає: Gloxi завантажує їх за згодою людини | — (в образі не було голосу й диктування) |
| `vilna-flatpak-defaults` | Одноразова служба: коли комп'ютер уперше в мережі, ставить з Flathub Firefox, базові програми GNOME і KeePassXC (`flatpaks.list`), а зі сховища Flatpak Vilna — Tinta Office (`flatpaks-vilna.list`, ADR 0011). Кожне джерело має свою позначку; не тримає завантаження, сама чекає мережу, а що не вийшло (офлайн, джерело недоступне), пробує знову: спершу через 30 с, далі рідше, до 15 хв. Сховище Vilna додається з `vilna.flatpakrepo` (відкритий ключ «Vilna Flatpak», копія з flatpak.vilnaos.com). Також `/etc/xdg/gnome-mimeapps.list`: Tinta Office — типова для документів, PDF і пошти. Політики Firefox (#834): без реклами, досліджень, рекомендацій і ШІ-панелі за замовчуванням, людина може все повернути, крім досліджень (`firefox-policies.json`; `tmpfiles.d` щозавантаження кладе його у Flatpak-розширення `org.mozilla.firefox.systemconfig`, живий образ копіює в `/etc/firefox/policies`) | — |
| `gnome-shell-extension-vilna` | Розширення GNOME Shell Vilna з папки [`../shell-extension/`](../shell-extension/): латинська розкладка в полях паролів, Gloxi поверх усіх вікон, бічна панель Gloxi, екран входу в кольорах Vilna. Версія — `version-name` з `metadata.json`. Увімкнене для всіх і на екрані входу (`gnome-branding-Vilna`) | — |
| `gnome-shell-extension-dash-to-dock` | Док стільниці: Dash to Dock з тегу випуску без змін (GPL-2.0-or-later). OBS і CI завантажують архів з GitHub і звіряють SHA-256 з `_service`. Налаштування — у `vilna-branding`, кольори — з `gnome-shell-extension-vilna` ([`../docs/design/desktop/`](../docs/design/desktop/README.md)) | — |
| `python-vilna-privacy-gateway` | Шлюз приватності (`python3-vilna-privacy-gateway`), потрібен Gloxi. Тарбол — з папки [`../privacy-gateway/`](../privacy-gateway/), версія — з її `pyproject.toml` | — |
| `gnome-branding-Vilna` (у `vilna-branding`), побутові слова пошуку | Команда `/usr/libexec/vilna/settings-words` і словник `settings-words.toml` (uk, es, ca, pl, en): «вайфай», «мишка», «тачпад» знаходять панель у Параметрах і в пошуку огляду GNOME. Слова дописуються в `Keywords` файлів `gnome-*-panel.desktop` файловим тригером RPM, тож оновлення GNOME їх не стирає (`rpm -V gnome-control-center` показує ці файли зміненими). Кожне слово додається окремо, бо Параметри шукають з початку ключового слова. Тести: `tools/test_settings_words.py` | — (пошук знаходив панель лише за термінами GNOME) |
| `vilna-software-picks` | Добірка «Рекомендовано Vilna» для GNOME Software (ADR 0012): метадані AppStream і заголовок блоку основними мовами, генеруються під час збірки з [`picks.toml`](packages/vilna-software-picks/picks.toml). Як додати програму — [`README`](packages/vilna-software-picks/README.md) пакета | — |
| `vilna-store-content` | Вітрина «Крамниці» (ADR 0037): розділи за темами основними мовами і банери головної та розділів, `showcase.json` генерується під час збірки з [`sections.toml`](packages/vilna-store-content/sections.toml) і [`showcase.toml`](packages/vilna-store-content/showcase.toml); список прихованих програм [`hidden.toml`](packages/vilna-store-content/hidden.toml) стає `vilna-store-hidden.xml`. Як змінити банер — [`README`](packages/vilna-store-content/README.md) пакета | — |
| `plymouth-branding-Vilna` | Екран завантаження Vilna (тема Plymouth `vilna`): мазок замикається в коло, ластівка вилітає, у кутах виростають мотиви в манері петриківки; поле пароля диска в тому самому стилі. Картинки малюються під час збірки з логотипа ([`../image/plymouth/`](../image/plymouth/)), версія — з `image/plymouth/VERSION` | Тему `bgrt` (логотип виробника) |
| `vilna-backup` | Зашифровані копії ([`../backup/`](../backup/)): команда `vilna-backup`, таймери й вікно «Копії» (`vilna-backup-gui`, значок `vilna-backup`). Тарбол — з папки `backup/`, версія — з її `pyproject.toml` | — |
| `vilna-cloudfolders` | Хмарні теки ([`../cloudfolders/`](../cloudfolders/), ADR 0036): команда `vilna-cloud-folders`, вікно «Хмарні теки» (`vilna-cloud-folders-gui`, значок `vilna-cloud-folders`) і служби користувача `vilna-cloud-sync@`, `vilna-cloud-mount@`; тягне `onedrive` і `rclone`. Тарбол — з папки `cloudfolders/`, версія — з її `pyproject.toml` | — |
| `vilna-icon-theme` | Тема значків `Vilna` поверх Adwaita: теки, кошик, диски і symbolic-значки Gloxi та Sandro ([`../docs/design/icons/system/`](../docs/design/icons/system/README.md)). Значки малює `make_icons.py`, `%check` звіряє їх із генератором. Увімкнена в `gnome-branding-Vilna` (`icon-theme='Vilna'`) | — |
| `fprintd` | fprintd з тегу випуску (GPL-2.0-or-later) з латкою Vilna: `pam_fprintd` бере кількість спроб з `/etc/vilna/fingerprint.conf` (за замовчуванням 5; аргументи PAM мають перевагу) і на екранах входу й блокування (`gdm-fingerprint`) чекає на палець без ліміту часу, бо після тайм-ауту GNOME вважав відбиток недоступним; sudo, polkit та інші чекають 30 с. Помічник `/usr/libexec/vilna/fingerprint-settings` (через `pkexec`, дія polkit `org.vilna.fingerprint.settings`) записує файл зі сторінки «Відбиток» у налаштуваннях розширення Vilna. OBS і CI завантажують архів і звіряють SHA-256 з `_service`; `%check` перевіряє читання файла | `fprintd` з Factory (3 спроби, 30 с, без налаштувань) |
| `vilna-keyring-tpm` | Команда `vilna-keyring-tpm` і служба користувача `vilna-keyring-tpm.service` (вмикає `vilna-presets`): сховище паролів «Вхід» перешифровується випадковим ключем, який `systemd-creds --user` запечатує в TPM разом із ключем комп'ютера, і відкривається ним після кожного входу, відбитком теж. Пароль ніде не зберігається; запасна копія ключа зашифрована паролем входу (scrypt). Вимкнено, доки людина не ввімкне на сторінці «Відбиток»; PAM не змінюється. Тести: `tools/test_keyring_tpm.py` | — (після входу відбитком сховище лишалося замкненим) |
| `vilna-hw-report` | Команда `vilna-hw-report` для тестерів альфи: модель комп'ютера, процесор, пам'ять, графіка, NPU, Wi-Fi, Bluetooth, звук, камера, сенсор відбитка (підтримку бере з бази libfprint), TPM, прошивка й Secure Boot, драйвер кожного пристрою і пристрої без драйвера. Серійних номерів, MAC-адрес, імені комп'ютера й користувача не читає й не показує, нічого не надсилає ([`../docs/hardware.md`](../docs/hardware.md), розд. 5). Тести: `tools/test_hw_report.py` | — (тестери не мали простого способу розповісти про своє залізо) |
| `vilna-reportd` | Збирач звітів про збої ([`../reports/client/`](../reports/client/), ADR 0018): служба `vilna-reportd.service` читає записи systemd-coredump з журналу, зберігає малі звіти на пристрої й надсилає їх на reports.vilnaos.com лише за відповіддю людини в установнику (`/etc/vilna/reports.conf`). Дампу пам'яті, командного рядка й імені людини не читає. Тарбол — з папки `reports/` (разом із crate `protocol`), крейти — у `vendor.tar.xz` з `reports/Cargo.lock` | — (без пакета відповідь установника про звіти нічого не вмикала) |
| `vilna-feedback` | Вікно «Відгук про Vilna» і сповіщення про звіти ([`../reports/feedback/`](../reports/feedback/)): відгук команді, перегляд, надсилання й видалення звітів, зміна відповіді через `pkexec vilna-reportd consent`. Тарбол — з папки `reports/feedback/` | — |
| `vilna-doctor` | Команда `vilna-doctor` для тестерів альфи: один звіт «що не так з комп'ютером» — версія системи й ядра, збійні служби, кількість помилок журналу за службами (без самих повідомлень), вільне місце, пам'ять і підкачка, час роботи й звіт `vilna-hw-report`. Імені комп'ютера й користувача не показує, нічого не надсилає й не пише. Тести: `tools/test_doctor.py` | — (тестери мали збирати це вручну з кількох команд) |

Пакет `gloxi` збирається з поточного коду `gloxi/`. Коли в Gloxi з'являться нові залежності, системний сервіс чи користувач `gloxi`, треба оновити `packages/gloxi/gloxi.spec`; CI на PR покаже, якщо spec відстав від коду.

## Як це працює

```
GitHub (StDenis1980/VilnaOS)                   build.opensuse.org
┌──────────────────────────────┐   osc commit  ┌──────────────────────────────┐
│ obs/packages/*  + gloxi/     │ ────────────▶ │ home:<логін>:vilna           │
│ GitHub Actions: obs_sync.py  │               │  збирає RPM проти Tumbleweed │
└──────────────────────────────┘               │  публікує репозиторій zypper │
                                               └──────────────────────────────┘
```

Джерела в OBS вивантажує GitHub Actions через `osc`: так один і той самий скрипт збирає пакети і в CI, і для OBS, а spec-файли з вкладеними джерелами (брендування) не потребують окремого git-сервісу. Тепер, коли репозиторій публічний, можна перейти на інтеграцію OBS з GitHub (`_service` з `obs_scm` і `.obs/workflows.yml`): тоді OBS сам забирає код і збирає кожен PR, а пароль у секретах GitHub не потрібен, зате потрібні токени OBS і GitHub. Це окремий крок на потім.

Усе на build.opensuse.org публічне, як і сам репозиторій.

## Що зробити Denys (одноразово)

Цього не можна зробити з репозиторію: потрібен обліковий запис і пароль.

1. **Обліковий запис openSUSE.** На [build.opensuse.org](https://build.opensuse.org) натисніть **Sign Up** і створіть обліковий запис (він спільний для всіх сервісів openSUSE). Запишіть логін — далі він `<логін>`. Особисті дані в профілі можна не заповнювати.
2. **Перший вхід.** Увійдіть на build.opensuse.org. OBS сам створить домашній проєкт `home:<логін>`. Саму підпапку `home:<логін>:vilna` створить інструмент на кроці 4, вручну нічого не потрібно.
3. **Налаштування GitHub.** У репозиторії: **Settings → Secrets and variables → Actions**.
   - вкладка **Variables** → *New repository variable*: `OBS_USER` = `<логін>`, `OBS_PROJECT` = `home:<логін>:vilna` (стабільний), `OBS_TEST_PROJECT` = `home:<логін>:vilna:test`;
   - вкладка **Secrets** → *New repository secret*: `OBS_PASSWORD` = пароль облікового запису openSUSE.
4. **Перше вивантаження.** **Actions → OBS packages → Run workflow** (гілка `main`). Завдання `rpm` збере пакети в CI, завдання `upload` створить тестовий проєкт і закомітить пакети (з галочкою `direct_to_stable` — ще й стабільний, так його наповнюють уперше). Далі це відбувається саме після кожного злиття в `main`, яке змінює `obs/` або `gloxi/`.
5. **Перевірка.** Відкрийте `https://build.opensuse.org/project/show/home:<логін>:vilna`. Через кілька хвилин усі пакети мають бути зелені (*succeeded*). Якщо щось червоне — клік на статус покаже журнал збірки; надішліть його в тред.

Без змінних із кроку 3 завдання `upload` просто пропускається, тож PR і злиття працюють і без облікового запису.

Пароль у секретах GitHub дає CI повний доступ до облікового запису openSUSE. Для початку цього досить; пізніше можна завести окремий обліковий запис для CI з правами лише на `home:<логін>:vilna`.

### Вручну, без GitHub Actions

Потрібен `osc` (на Windows — через WSL з openSUSE Tumbleweed: `sudo zypper in osc`). З кореня репозиторію:

```sh
osc -A https://api.opensuse.org ls home:<логін>      # osc запитає логін і пароль
python3 obs/tools/obs_sync.py upload --project home:<логін>:vilna --user <логін> --dry-run
python3 obs/tools/obs_sync.py upload --project home:<логін>:vilna --user <логін>
```

## Як поставити пакети

Після успішної збірки OBS публікує репозиторій:

```sh
# Tumbleweed
sudo zypper ar -f https://download.opensuse.org/repositories/home:/<логін>:/vilna/openSUSE_Tumbleweed/ vilna
sudo zypper in gloxi

# Aeon (незмінна система)
sudo transactional-update pkg install gloxi   # потім перезавантаження
```

На своєму робочому Aeon чи Tumbleweed ставте лише `gloxi`. `Vilna-release` і `distribution-logos-Vilna` конфліктують з `Aeon-release` / `openSUSE-release` і логотипами openSUSE за задумом: вони для образу Vilna, а не для наявної системи.

## Локальна перевірка

```sh
python3 obs/tools/obs_sync.py assemble build/obs   # усі пакети в build/obs/<назва>/
```

На pull request `rpm` збирає лише пакети, яких торкнулася зміна, і пов'язані з ними через `BuildRequires` (`obs/tools/changed_packages.py`). Зміна в `tools/`, `images/`, `project/`, `ci-rpmlintrc`, `.github/scripts/`, `LICENSES/`, будь-якого `.spec` чи самого `obs.yml` збирає все і перевіряє описи образів. Main і ручний запуск збирають усе.

Які пакети збере гілка:

```sh
git -c core.quotepath=off diff --name-only --no-renames origin/main... | python3 obs/tools/changed_packages.py
```

Повна збірка RPM — у CI (`.github/workflows/obs.yml`, завдання `rpm`), бо потрібні макроси openSUSE. Там же працює rpmlint з фільтрами `ci-rpmlintrc` (лише перевірки, які в OBS поводяться інакше). Те саме можна повторити в контейнері `opensuse/tumbleweed`.

## Образ

`images/Vilna/` — перший каркас образу Vilna OS: опис KIWI на базі нашого патерна `vilna_base` (`packages/patterns-vilna`): основа Aeon Desktop (GNOME, `transactional-update`, snapper, SELinux, Flatpak), пакети брендування Vilna замість пакетів Aeon і пакети Vilna з цього проєкту (Sandro, Gloxi, MCP «файли» й «копії», пресети служб, програми з Flathub, розширення GNOME Shell).

- **Що виходить:** диск для віртуальної машини (`Vilna.x86_64-<версія>.qcow2`), UEFI, systemd-boot, btrfs зі знімками і коренем лише для читання, як в Aeon. Його можна відкрити в GNOME Boxes або virt-manager. Користувача створює `gnome-initial-setup` при першому запуску.
- **Встановлення на диск:** ISO `Vilna-Live` з власним установником (нижче) несе цю саму систему як образ `tik-osimage-Vilna`, який рушій установника копіює на диск.
- **Чому свій патерн, а не `aeon_base`:** `patterns-aeon-base` вимагає `Aeon-release` і `distribution-logos-openSUSE-Aeon` (вони конфліктують з `Vilna-release` і `distribution-logos-Vilna`) і `malcontent-control`, якого в Tumbleweed уже немає, тож OBS не міг зібрати образ (unresolvable). `vilna_base` — це вимоги `aeon_base` без цих трьох плюс пакети Vilna. Коли Aeon змінює свій патерн, список треба звірити (`zypper info --requires patterns-aeon-base`).
- **Перевірка до OBS:** `tools/check_images.py --rpms DIR --resolve` у CI дає zypper розв'язати весь список пакетів образу (Tumbleweed + щойно зібрані RPM) у порожній корінь, нічого не встановлюючи. Конфлікт чи відсутній пакет видно в PR, а не лише як unresolvable на OBS.
- **Перевірка у VM (5.11.2026, Build3.5):** образ стартує в QEMU з UEFI, але перший запуск падав в аварійний режим: `systemd-repart` з `systemd-repart-branding-Aeon` (налаштований під установник tik) намагався переділити диск, а `/etc` був лише для читання. Тепер `/etc` — окремий записуваний підтом у знімку кореня (як у MicroOS; його робить `disk.sh`, бо том KIWI з `parent` у знімку монтується не туди й ламає збірку), `systemd-repart` замасковано, пакет прибрано з `vilna_base`, а NetworkManager увімкнено пресетом. Build5.1 усе ще падав: вкладений підтом не є окремим монтуванням, тож у корені з `ro` `/etc` лишався лише для читання. Тепер `disk.sh` додає в `fstab` рядок для `/etc` (`subvol=/@/.snapshots/1/snapshot/etc,x-initrd.mount`), а розділ EFI монтується з `umask=0077` (теж у `disk.sh`: атрибута `efimountoptions` у схемі KIWI на Tumbleweed немає), щоб `bootctl` не скаржився на `random-seed`. Build6.2 (5.11.2026) стартує до GNOME Initial Setup: мережа, Flatpak за замовчуванням, SELinux Enforcing, служби як треба. Після `transactional-update` знайшлося ще два: `subvol=` у рядку `/etc` прив'язував `/etc` до знімка 1 (тепер `/etc /etc none bind,x-initrd.mount`, як у `setup-etc-subvol` з `read-only-root-fs`), а `sdbootutil` губив параметри ядра, бо KIWI пише `/etc/kernel/cmdline` без переносу рядка в кінці (тепер його додає `vilna-kernel-cmdline.service` на першому запуску). Обидва виправлення перевірено вручну у VM повним циклом `transactional-update` → перезапуск. Build7.2 пройшов увесь цикл, але в ньому не було жодного репозиторію zypper, тож оновлення не приходили: тепер `Vilna-release` 0.2 вимагає `openSUSE-repos-Tumbleweed` (сервіс zypp з oss, non-oss і update, як в Aeon) і додає `vilna.repo` для `home:StDenis1980:vilna` з ключем підпису проєкту (відбиток `0DC0 DF20 38AD A1C1 ABFD 2A67 D5CA DF01 0638 6694`, діє до 2029-01-10; після цього ключ на OBS продовжують і оновлюють пакет). Пункт меню KIWI «Vilna [ OEM ]» з ядром у `/boot/efi/os` лишався поруч із пунктами `sdbootutil`: тепер `vilna-boot-entries.service` на першому запуску пише пункти знімків (`sdbootutil add-all-kernels`, `set-default-snapshot`), а потім прибирає пункт і файли KIWI (послідовність перевірено вручну у VM разом із `transactional-update`). Далі (6–7.11.2026) образ не збирався ще з трьох причин: перевірка filelist на OBS (каталоги без власника в `Vilna-release` і `gnome-branding-Vilna`), заборона `gio-branding-upstream` в образах у конфігурації openSUSE:Factory (тепер `gio-branding-openSUSE`, його налаштування перекриває `30_Vilna.gschema.override`) і сервіс `openSUSE-repos-Tumbleweed`: `Vilna-release` стоїть у bootstrap KIWI, тож сервіс опинявся в корені образу, і zypper у chroot намагався оновити його без мережі. Тепер сервіс вимагає `patterns-vilna-base`, тобто він з'являється лише на етапі встановлення образу. Build9.2 (8.11.2026) зібрався й пройшов перший запуск: логотип Vilna, темна тема, док, sudo і polkit для wheel, без пункту «Vilna [ OEM ]», SELinux Enforcing. Знайшлося ще два: ключ openSUSE не був імпортований у базу rpm, тож `transactional-update dup` падав (тепер `config.sh` імпортує всі ключі з `/usr/lib/rpm/gnupg/keys`), а шпалери з `gio-branding-openSUSE` не встановлені (тепер `30_Vilna.gschema.override` ставить Adwaita з `gnome-backgrounds`).
- **Завантаження:** меню systemd-boot сховане (`timeout="0"`): типовий знімок стартує одразу, а меню зі старішими знімками з'являється, якщо тримати пробіл (або будь-яку клавішу), поки комп'ютер вмикається. Далі — тема Plymouth `vilna` ([`../image/plymouth/`](../image/plymouth/)), без повідомлень ядра (`quiet loglevel=3 rd.udev.log_level=3`, Esc показує журнал), і GDM сам забирає екран у Plymouth. Завантажувач лишається systemd-boot з `sdbootutil` (знімки, Secure Boot). `sdbootutil set-timeout 0` для цього не годиться: він пише `menu-disabled`, і тоді меню не відкривається жодною клавішею.
- **Брендування:** `config.sh` наприкінці збірки зупиняється з помилкою, якщо в образі лишився пакет openSUSE чи Aeon (`Aeon-release`, `*-branding-openSUSE`…); те саме перевіряє `check_images.py --resolve` у CI.
- **Де взяти:** після злиття в `main` CI вивантажує опис в OBS, і він збирається в репозиторії `images`: `https://build.opensuse.org/package/show/<проєкт>/Vilna`. Готовий файл — у `https://download.opensuse.org/repositories/<проєкт з /:>/images/`.

Опис написано заново, а не скопійовано: старий опис `openSUSE-Aeon` з `devel:microos:aeon:images`, на який посилався `composition.md`, виведений з ужитку у вересні 2025. Aeon тепер ставиться самим образом-встановлювачем, і цей спосіб варто взяти, коли дійде до ISO.

## Образ для установника

`images/tik-osimage-Vilna/` — та сама система, що й `Vilna` (`config.sh`, `disk.sh` і `_constraints` — посилання на файли `images/Vilna/`), але як сирий диск найменшого розміру, без переділу KIWI на першому запуску і без ваг моделі (`config.sh` прибирає їх лише для цього образу). Як і для `tik-osimage-Aeon` в openSUSE, перевірка після збірки `containment-tik-img-to-rpm` (`Support:` у [`project/_prjconf`](project/_prjconf)) загортає образ у RPM `tik-osimage-Vilna` з файлом `/usr/lib/tik/img/tik-osimage-Vilna.<версія>.raw`. `Vilna-Live`, що збирається в тому ж репозиторії `images`, бере цей RPM, а рушій установника копіює розділ системи з нього блок за блоком (`systemd-repart CopyBlocks=`) і ваги моделі з живої системи, тож в ISO вони лише один раз. Перша збірка 16.11.2026 це підтвердила. RPM вимагає `tik`, а той вимагає `tik-config`, тож `_prjconf` віддає перевагу `tik-config-generic`; сам `tik.service` у живій системі замаскований, щоб майстер tik не запускався поруч з установником Vilna.

## Живий образ з установником

`images/Vilna-Live/` — ISO для флешки (етап альфи, пункт 11 переліку робіт). Та сама система, що й у диску `Vilna` (патерн `vilna_base`), плюс установник `vilna-installer` (`packages/vilna-installer`, код у [`../installer/`](../installer/)).

- **Що виходить:** `Vilna-Live.x86_64-<версія>.iso`, лише UEFI, grub2 із shim (як у живих образах openSUSE; KIWI будує з нього завантажувач ISO, Secure Boot працює з підписаним shim). Текстове меню видно 5 с: стрілки обирають пункт (зокрема безпечний режим KIWI), E змінює параметри ядра, Enter завантажує. Корінь — squashfs, стиснутий zstd (розпаковується в кілька разів швидше за типовий xz), із накладкою в пам'яті (`flags="overlay"`, модуль dracut `kiwi-live`): на диски комп'ютера нічого не пишеться, після перезапуску змін немає. Встановлена система й далі на systemd-boot.
- **Сеанс:** GDM одразу входить користувачем `live` без пароля, без GNOME Initial Setup, і запускає установник на весь екран. Мале розширення `vilna-live` (лише в цьому образі) не відкриває огляд «Діяльності» при вході, щоб установник був попереду. Установник першим у доку, щоб відкрити його знову; там само Firefox (RPM лише в цьому образі: читається з флешки, а Flatpak ліг би в RAM, +1,7 ГБ; встановлена система бере Firefox із Flathub); екран не блокується. Сеанс має лише розкладку us; щойно на першому екрані обрано мову, установник ставить її розкладку першою (українська: ua, потім us), щоб писати нею вже в розмові. Образ стартує в UTC, а щойно в плані з'являється часовий пояс (крок часу в розмові чи майстрі), установник ставить його й живому сеансу (`timedatectl set-timezone`), тож годинник угорі показує місцевий час. `live` може діяти як адміністратор без пароля (sudo і правило polkit, лише в цьому образі): рушію встановлення знадобляться права root, а своїх даних живий сеанс не має.
- **Модель Gloxi** (`vilna-llm.service`) у живому образі не стартує під час завантаження, а лише тоді, коли вікно установника вже на екрані: його запускає сам установник (`systemctl start --no-block`), а розмова показує «Gloxi прокидається…», поки модель вантажиться. Установник чекає, поки GNOME Shell справді покаже його вікно (вікно отримує клавіатуру; без клавіатури — не довше 30 с), бо інакше модель відтягувала його появу ще на ~11 с (Build6.4). Зі squashfs у zstd модель готова через ~41 с після старту, а з xz було 4–5 хв (Build7.2 проти Build6.4, 2026-11-12). Пріоритет читання — найнижчий (`IOSchedulingClass=idle`), хоча на loop-пристроях під squashfs він майже не діє. Інакше ~2,5 ГБ ваг читаються з флешки разом із сеансом, GNOME Shell чекає на диск, і GDM замість автовходу показує екран входу (перевірка Build2.2, 2026-11-10). Plymouth іде ще до старту GDM, лишаючи свою картинку на екрані (`vilna-live-plymouth-quit.service`, `plymouth quit --retain-splash`): інакше GDM закривав його лише в кінці завантаження (50–54 с), коли живий сеанс уже працював на tty1, і журнал завантаження іноді вкривав установник (Build2.2, Build4.5). `systemd.show_status=false` ховає повідомлення systemd.
- **SELinux** у живому сеансі в режимі permissive (`enforcing=0`): squashfs із накладкою ще не перевіряли в режимі enforcing. Встановлена система лишається enforcing.
- **Вимкнено** те, що не має сенсу без btrfs-знімка: `transactional-update`, snapper, обслуговування btrfs, `health-checker`, kdump, `systemd-repart`, а також `vilna-flatpak-defaults` (інакше програми з Flathub завантажувалися б у пам'ять при кожному старті).
- **Розмір:** ISO був близько 4,5 ГБ, бо `patterns-vilna` вимагає `vilna-model-default` (ваги моделі Gloxi, ~2,5 ГБ, ADR 0025): установник і Gloxi працюють без мережі. Образ системи для встановлення (`tik-osimage-Vilna`, без ваг) додає ще ~2–3 ГБ (оцінка до першої збірки). Для флешки потрібно щонайменше 8 ГБ.
- **Поки що** установник має лише перший екран: мова, читач екрана, «Без асистента» / «Далі з Gloxi». Він записує початок плану в `$XDG_RUNTIME_DIR/vilna-installer/plan.json` і закривається, а живий стіл лишається, щоб спробувати Vilna. Розмова з Gloxi, перевірка плану, підтвердження Sandro і рушій — пункти 15–17.
- **Перевірка у VM:** `qemu-system-x86_64 -enable-kvm -m 8G -machine q35 -bios /usr/share/qemu/ovmf-x86_64.bin -cdrom Vilna-Live*.iso` (або GNOME Boxes). Перевірити: тихе завантаження з Plymouth, автовхід, установник на шпалерах Blavet, `plan.json`, «Інші мови», `systemctl --failed`, `/sys/fs/selinux/enforce` = 0 (permissive; `getenforce` в образі немає).

## Що далі

- `vilna-presets` → `systemd-presets-branding-Vilna`: скопіювати пресети з `systemd-presets-branding-Aeon`, додати `Provides: systemd-presets-branding` і конфлікт із пакетом Aeon, щоб повністю його замінити (rpmlint вимагає цього від пакетів з `branding` у назві).
- `Vilna-release`: звірити з `Aeon-release.spec` (продукт для zypper у `/etc/products.d`, `/etc/issue`), додати `HOME_URL`, коли буде домен.
- Справжній логотип замість заглушки; решта пакетів `*-branding-Vilna` з [`composition.md`](../image/docs/composition.md), розд. 4.5.
- Замінити пакети брендування Aeon, які ще лишаються в `vilna_base` (`gnome-branding-Aeon`, `gdm-branding-Aeon`, `systemd-presets-branding-Aeon`, `systemd-repart-branding-Aeon`, `x86_64_v3-branding-Aeon`, `aeon-check`), на пакети Vilna.
- Репозиторій для `aarch64` і оптимізованої збірки x86-64-v3 — разом з образом на етапі 2.
- Образ: рушій встановлення для `Vilna-Live` (tik чи свій, `image/docs/installer.md`), перевірка завантаження образу у VM в CI (Sandro і Gloxi стартують, відкат знімка), брендування як помилка, а не попередження.
