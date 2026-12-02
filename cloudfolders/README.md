<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Хмарні теки

Одне вікно для хмарних тек Вільна: акаунт, і для кожної теки — **«Тримати на пристрої»**, **«На вимогу»** чи **«Не синхронізувати»**, ліміт місця для файлів на вимогу, стан і помилки. Рішення — [ADR 0036](../docs/adr/0036-cloud-folders.md).

## Стан: прототип

Під капотом дві вільні програми, кожна зі своєю роботою:

- **«Тримати на пристрої»** — клієнт [`onedrive`](https://github.com/abraunegg/onedrive) (abraunegg): тека в `sync_list`, повна копія в `~/OneDrive`, працює без мережі;
- **«На вимогу»** — [`rclone mount`](https://rclone.org/commands/rclone_mount/) з VFS-кешем: уся інша хмара видна в `~/Хмара/OneDrive`, файли завантажуються, коли їх відкривають, кеш не більший за ліміт (за замовчуванням 30 ГБ);
- **«Не синхронізувати»** — теки немає ні там, ні там.

Кожна тека живе лише в одному місці: що тримається на пристрої чи не синхронізується, приховано з `rclone mount`, тож дві програми ніколи не пишуть в одну теку. Теки збірки (`node_modules`, `target`, `.venv`, `__pycache__`, `.gradle`) за замовчуванням не синхронізуються.

Панель має **власну** конфігурацію (`~/.config/vilna-cloud-folders/`): `settings.json` з вибором людини, а з нього — `config` і `sync_list` клієнта `onedrive` (`--confdir` на акаунт) і `rclone.conf`. Конфігурацію OneDriveGUI чи `~/.config/onedrive` вона не чіпає. Якщо інший клієнт `onedrive` (наприклад, через OneDriveGUI) уже синхронізує ту саму теку, панель відмовляється її вмикати: два клієнти в одній теці зіпсували б файли. Тоді треба зупинити той клієнт або додати акаунт з іншою текою (`account add … --on-device ~/Хмара-пристрій`). Служби systemd користувача: `vilna-cloud-sync@<акаунт>` і `vilna-cloud-mount@<акаунт>` ([`data/systemd/`](data/systemd/)).

Прибрати копію з пристрою (з «на пристрої» в «на вимогу») чи вимкнути теку можна лише після згоди людини. Спершу всі зміни в теці надсилаються в хмару (`onedrive --upload-only`); якщо це не вдалося, нічого не змінюється. Сама копія йде в Кошик, а не стирається.

**Gloxi** керує теками через MCP-сервер [`mcp/cloudfolders`](../mcp/cloudfolders/) і Sandro: стан і перелік тек — R1, «тримати на пристрої», ліміт кешу, пауза — R2, прибрати копію з пристрою, вимкнути теку чи синхронізувати теки збірки — R3 з підтвердженням людини. Вхід в акаунт і очищення кешу робить лише людина.

**Вхід** — кнопка «Увійти…» у вікні (або `vilna-cloud-folders sign-in`). Через застосунок Tinta Drive у каталозі Microsoft Entra пакета Tinta Office (`VILNA_APP_ID` у `oauth.py`; змінна `VILNA_CLOUD_APP_ID` підставляє інший для перевірки) людина входить один раз: вікно відкриває сторінку Microsoft, саме приймає відповідь на `http://localhost` (PKCE, без секрету) і дає `rclone` і `onedrive` кожному свій токен; `onedrive` отримує той самий `application_id`. Якщо ID порожній, кожна програма входить окремо: `rclone config create`, потім `onedrive --auth-files`, де адресу порожньої сторінки людина вставляє у вікно. Токени пишуться у файли з правами лише для людини і нікуди не передаються.

Пакети: `vilna-cloudfolders` і `vilna-mcp-cloudfolders` ([`../obs/packages/`](../obs/packages/)), обидва в складі образу.

Ще немає: сповіщень, перекладів, крім української, і акаунта «Vilna хмара» (з'явиться разом із нашим сервером).

## Як спробувати

Потрібні `onedrive` ≥ 2.5 і `rclone` ≥ 1.66, FUSE 3.

```sh
cd cloudfolders
uv venv --system-site-packages   # вікну потрібен системний PyGObject (python3-gobject)
uv sync
uv run vilna-cloud-folders account add onedrive --name "OneDrive"
uv run vilna-cloud-folders sign-in            # браузер: вхід для обох програм
uv run vilna-cloud-folders folders            # теки в хмарі та їхні режими
uv run vilna-cloud-folders mode Documents local
uv run vilna-cloud-folders mode Archive off   # спитає підтвердження
uv run vilna-cloud-folders cache-limit 40
uv run vilna-cloud-folders status
uv run pytest
vilna-cloud-folders-gui                       # вікно (python3-gobject, GTK 4, libadwaita)
```

Для перевірки без пакета скопіюйте `data/systemd/*.service` у `~/.config/systemd/user/` і виконайте `systemctl --user daemon-reload`.

Ліцензія: GPL-3.0-or-later (як увесь репозиторій, див. [`LICENSING.md`](../LICENSING.md)).
