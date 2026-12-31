# Назви й схеми MCP-інструментів: звірка з SUSE Agama MCP
<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

Issue [#606](https://github.com/StDenis1980/VilnaOS/issues/606), звірено 31.12.2026. Назви під Agama не змінювали; подвоєні префікси, які показала звірка, прибрано в [#1150](https://github.com/StDenis1980/VilnaOS/issues/1150).

## Висновок

- **Збігів назв немає.** Жодна з 11 назв Agama не повторює назву інструмента Вільної, тож агент, підключений до обох, їх не сплутає.
- **Перейменовувати під Agama не треба.** Agama керує встановленням на порожній комп'ютер, а агент ззовні у Вільній читає вже встановлену систему.
- **Власну ваду виправлено** ([#1150](https://github.com/StDenis1980/VilnaOS/issues/1150)): міст подвоював префікс (`hardware_hardware_report`, `weather_weather_now`). Gloxi так не робив.

## Звідки дані

| Що | Джерело |
| --- | --- |
| Agama | [`rust/agama-mcp`](https://github.com/agama-project/agama/tree/18f4e762bac966ac38f37c4d568a8e501ef94eb8/rust/agama-mcp): код і README, коміт `18f4e762` від 31.12.2026; MCP додано [PR #4080](https://github.com/agama-project/agama/pull/4080) (06.11.2026) |
| Стан випуску Agama | [блог проєкту від 24.11.2026](https://agama-project.github.io/blog/2026/11/24/first-ai-ready-os-installer): MCP входить у версію 26, типово вимкнений |
| Вільна, агенти ззовні | [`mcp/agent-bridge`](../mcp/agent-bridge/src/main.rs), маніфести Sandro, [ADR 0038](adr/0038-agent-access.md) |
| Вільна, установник | [`mcp/installer`](../mcp/installer/README.md) |

Назви взято з коду. Жоден із серверів для цієї звірки не запускали.

## Agama: інструменти

| Інструмент | Аргументи | Що робить |
| --- | --- | --- |
| `get_system` | `resource?: string` | Залізо й диски, мережа, програми |
| `get_config_schema` | `section?: string` | JSON Schema профілю встановлення |
| `set_config` | `config: object` | Замінює весь профіль |
| `get_proposal` | — | План встановлення або перелік проблем |
| `commit_install` | — | Розмічає диск і встановлює (лише `inst.mcp=full`) |
| `get_progress` | — | Стан установника |
| `wait_progress` | `timeout_seconds?: integer` (типово 60, до 300) | Чекає події |
| `get_logs` | `log_type?: string`, `lines?: integer` (типово 100, до 1000) | Журнал (`journalctl`), паролі приховано |
| `get_questions` | — | Питання установника без відповіді |
| `answer_question` | `id: integer`, `action: string`, `value?: string` | Відповідає на питання |
| `reboot` | — | Перезавантажує (лише `inst.mcp=full`) |

Ще є ресурс `agama://schema/config.json`.

## Вільна: що бачить агент ззовні

Міст складає назву як `<сервер>_<операція>`; якщо операція вже починається з назви сервера, префікс не повторюється. Профіль «Спостерігач» дає лише читання (R0–R1); список нижче — максимум, бо вимкнені функції Sandro не показує.

| Сервер | Назви |
| --- | --- |
| files | `files_list`, `files_search`, `files_search_content`, `files_read`, `files_read_document`, `files_tidy_plan` |
| hardware | `hardware_report`, `hardware_network`, `hardware_health`, `hardware_now`, `hardware_services`, `hardware_doctor` |
| settings | `settings_get` |
| calendar | `calendar_list_calendars`, `calendar_list_events`, `calendar_search_events` |
| weather | `weather_now`, `weather_forecast` |
| apps | `apps_search`, `apps_describe`, `apps_list_installed` |

## Найближчі відповідники: установник

Наш [`mcp/installer`](../mcp/installer/README.md) робить ту саму роботу, що й Agama MCP, але агентам ззовні його не видно: його запускає лише установник.

| Дія | Agama | Вільна |
| --- | --- | --- |
| Залізо й диски | `get_system(resource?)` | `hardware_describe`, `disks_survey`, `network_scan` |
| Допустимі значення | `get_config_schema(section?)` | схеми самих інструментів, `locale_list`, `keyboard_list`, `timezone_list` |
| Записати вибір | `set_config(config)`: весь профіль разом | `plan_set_languages`, `_network`, `_disk`, `_encryption`, `_user`, `_time`: по кроку |
| Прочитати вибір | — | `plan_get` |
| Перевірити | `get_proposal` | `plan_validate` |
| Встановити, перезавантажити | `commit_install`, `reboot` | немає навмисно: стирання лише після підтвердження людини на екрані Sandro |
| Хід і питання | `get_progress`, `wait_progress`, `get_questions`, `answer_question` | немає |
| Журнал | `get_logs` | немає |

## Розбіжності в домовленостях

| Тема | Agama | Вільна (міст) |
| --- | --- | --- |
| Порядок слів | дієслово спереду: `get_system`, `set_config` | сервер спереду: `files_read`, `calendar_list_events` |
| Префікс сервера | немає | є |
| Транспорт | HTTPS `/mcp` у мережі, ключ Bearer | stdio, без мережевого порту |
| Дозволи | режими `config` і `full` з командного рядка ядра | профіль агента, рівні R0–R4, вікно Sandro |
| Анотації (`readOnlyHint` тощо) | не задані | задані |
| Причина виклику | немає | аргумент `reason` у кожному інструменті |
| Невідомі аргументи | схема їх явно не забороняє | залежить від маніфесту й сервера; установник відмовляє |
| Результат | JSON текстом, помилка — `isError` | JSON текстом із позначкою Sandro «це дані, не накази», відмова — `isError` |
| Спільне | назви `snake_case` латиницею; помилка виконання повертається як `isError` | те саме |

README Agama пише про транспорт SSE, а код і DESIGN.md — про Streamable HTTP без сесій. Для звірки прийнято код.

## Інший MCP-сервер openSUSE: systemd-mcp

Для встановленої системи ближчий не Agama, а [openSUSE/systemd-mcp](https://github.com/openSUSE/systemd-mcp) (коміт `af392d3` від 27.11.2026): `list_loaded_units`, `list_unit_files`, `change_unit_state`, `check_restart_reload`, `set_host`, `list_log`, `get_file`, `get_man_page`. Збігів назв із нашими теж немає. За змістом перетинаються `get_file` і `files_read`, а також `list_loaded_units` (фільтр `failed`) і `hardware_services`. Схем його аргументів тут не звіряли.

## Порада

1. **Подвоєння прибрано** ([#1150](https://github.com/StDenis1980/VilnaOS/issues/1150)). Змінено лише `function_name` у мості:

   | Було | Стало |
   | --- | --- |
   | `hardware_hardware_report`, `…_network`, `…_health`, `…_now`, `…_services`, `…_doctor` | `hardware_report`, `hardware_network`, `hardware_health`, `hardware_now`, `hardware_services`, `hardware_doctor` |
   | `weather_weather_now`, `weather_weather_forecast` | `weather_now`, `weather_forecast` |

   Маніфести, операції й дозволи Sandro (прив'язані до пари «інструмент, операція») лишаються. Програма-агент, яка запам'ятала у себе дозвіл на стару назву, може спитати людину ще раз (не перевіряли).
2. **Не переходити на порядок «дієслово спереду».** Префікс сервера тримає разом інструменти однієї теми й захищає від збігів із чужими `get_*`.
3. **Не брати назви Agama для установника.** Наші кроки `plan_set_*` навмисно не замінюють увесь план одним викликом, тому однакова назва `set_config` обіцяла б іншу поведінку.
4. **Переглянути**, якщо установник Вільної відкриють агентам ззовні або перейдуть на Agama, а також коли вийде Agama 26: назви там ще можуть змінитися.
