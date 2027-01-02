<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Як долучитися до Vilna

[English](CONTRIBUTING.md) · **Українська**

## Перш ніж почати

Проєкт поки не приймає код від сторонніх учасників: спочатку має з'явитися угода автора внеску (CLA) ([LICENSING.md](LICENSING.md)). Повідомлення про помилки та ідеї можна залишати в [issues](https://github.com/StDenis1980/VilnaOS/issues). Цей посібник пояснює, як зібрати власну копію, запустити тести й підготувати зміну до рев'ю, коли код від сторонніх учасників почнуть приймати.

Про вразливості повідомляйте приватно, як описано в [SECURITY.md](SECURITY.md), а не в публічному issue.

## Отримання коду та перевірка середовища

Клонуйте репозиторій. Для цієї команди потрібен доступ до мережі.

```sh
git clone https://github.com/StDenis1980/VilnaOS.git
cd VilnaOS
```

Кожен наступний блок команд виконується з кореня репозиторію. Потрібні Linux, Git, Python 3.11 або новіший та uv. Перевірте, які програми встановлено:

```sh
python3 tools/contributor_check.py --enable
```

Типово перевірка вимкнена; `--enable` або `VILNA_CONTRIBUTOR_CHECK=1` її вмикає. Вона лише шукає програми й запитує їхні версії та нічого не встановлює. Типово обов'язкові Git, Python та uv, а про відсутні програми для інших компонентів виводиться попередження. Щоб зробити обов'язковими програми певного компонента, виберіть профіль:

```sh
python3 tools/contributor_check.py --enable --profile rust
python3 tools/contributor_check.py --enable --profile shell
python3 tools/contributor_check.py --enable --profile flatpak
```

Код виходу 0 означає, що все обов'язкове працює, 1 — що програми немає або її не можна використати, 2 — неправильний виклик або вимкнена перевірка. Наприклад, профіль Flatpak повертає 1, якщо `flatpak-builder` не встановлено; він потрібен лише для самостійного збирання Flatpak.

На Aeon Desktop система незмінна; працюйте в контейнері Distrobox, як описано в [посібнику початку роботи](docs/getting-started.uk.md). Той самий посібник пояснює, як налаштувати необов'язкове вікно GTK, якому потрібні PyGObject, GTK 4 і libadwaita.

## Збирання

Vilna — монорепозиторій; кожен компонент має власну теку ([README.uk.md](README.uk.md)). Для Gloxi uv збирає пакет і встановлює його разом із залежностями та інструментами розробки в `gloxi/.venv`. Під час першого запуску пакети завантажуються з мережі. З `--locked` команда завершується помилкою, а не змінює файл блокування залежностей.

```sh
(
  cd gloxi
  uv sync --locked
  uv run gloxi --help
)
```

Інші компоненти Python (`sandro/`, `privacy-gateway/`, `mcp/files/` та інші, що мають `pyproject.toml`) готуються так само у власних теках. Щоб запустити Gloxi з локальною моделлю, скористайтеся [посібником початку роботи](docs/getting-started.uk.md); для наведених нижче тестів модель не потрібна.

Для частини Sandro, написаної на Rust, CI використовує поточний стабільний Rust із rustfmt і Clippy:

```sh
(
  cd sandro/rs
  cargo build --locked
)
```

Flatpak Gloxi збирає [workflow Flatpak](.github/workflows/flatpak.yml), пакети RPM описано в [obs/README.md](obs/README.md), а образ системи — в [image/README.md](image/README.md). Для більшості змін збирати їх не потрібно.

## Запуск тестів

Тести не потребують справжньої моделі. Почніть із файлу тестів, пов'язаного з вашою зміною:

```sh
(
  cd gloxi
  uv run pytest tests/test_i18n.py
)
```

Потім запустіть усі тести компонента, який ви змінили. Без аргументу файлу `uv run pytest` запускає всі тести компонента в поточній теці. Наприклад, шлюз приватності:

```sh
(
  cd privacy-gateway
  uv sync --locked
  uv run pytest
)
```

Повний набір тестів Gloxi виконується довго; CI запускає його паралельно (див. [workflow CI](.github/workflows/ci.yml)).

Rust, розширення GNOME Shell та інструменти репозиторію:

```sh
(
  cd sandro/rs
  cargo test --locked
)
(
  cd shell-extension
  node --test tests/*.test.js
)
python3 tools/test_contributor_check.py
```

Розширення GNOME Shell має також тести в GNOME Shell без екрана; див. [shell-extension/README.md](shell-extension/README.md). CI запускає тести компонентів Python на Python 3.11 і 3.13 у завданнях із матрицею версій. Повний перелік перевірок — у [.github/workflows/ci.yml](.github/workflows/ci.yml).

Додавайте або оновлюйте тести для кожної зміни поведінки. Використовуйте вигадані тестові дані, наприклад адреси на `example.com`, і ніколи не використовуйте персональні дані, паролі чи ключі.

## Стиль

Код Python перевіряє й форматує Ruff. Основні налаштування: довжина рядка 100 символів і цільова версія Python 3.11 (`[tool.ruff]` у `pyproject.toml` кожного компонента).

```sh
(
  cd gloxi
  uv run ruff check .
  uv run ruff format --check .
)
(
  cd sandro/rs
  cargo fmt --check
  cargo clippy --locked --all-targets -- -D warnings
)
```

Рядки інтерфейсу Gloxi пишіть англійською всередині `_("...")` або `N_("...")` і перекладайте через gettext ([ADR 0009](docs/adr/0009-languages.md)). У перекладах залишайте незмінними заповнювачі на кшталт `{host}`. Змінивши рядки інтерфейсу, оновіть і скомпілюйте каталоги, як описано в [gloxi/README.md](gloxi/README.md), додайте скомпільовані файли до коміту й перевірте результат:

```sh
(
  cd gloxi
  python3 tools/i18n.py check
)
```

У всіх текстах називайте шар безпеки Sandro. Більшість документів проєкту зараз українською; якщо ви змінюєте документ, що існує кількома мовами, оновіть також інші мови.

## Перевірки репозиторію

Перед поданням запустіть перевірки репозиторію. Деякі з них читають лише файли, відстежувані Git, тому спочатку додайте нові файли командою `git add`:

```sh
git diff --check
python3 tools/check_spdx.py
python3 tools/check_reuse.py
python3 tools/check_licence_mix.py
python3 tools/check_secrets.py
python3 tools/check_personal_data.py
python3 tools/check_md_links.py
python3 tools/check_readmes.py
python3 tools/check_old_name.py
python3 tools/check_po_format.py
python3 tools/check_ci_coverage.py
python3 tools/check_deps.py
```

Кожен новий тест і кожен новий скрипт `tools/check_*.py` має запускатися в CI; `tools/check_ci_coverage.py` повідомляє про відсутні записи.

## Рев'ю

1. Знайдіть або створіть у цьому репозиторії issue для зміни ([docs/tracker.md](docs/tracker.md)).
2. Відкрийте pull request до `main` і заповніть [шаблон pull request](.github/pull_request_template.md): що змінилося, що ви перевірили і чого не перевіряли.
3. Додайте до опису окремий рядок із номером issue, наприклад `Task: #123` або `Задача: #123`. Також працюють `Closes`, `Fixes`, `Resolves` і `Refs`. Без такого рядка перевірка `pr-task` не проходить.
4. Дочекайтеся CI та виправте помилки.
5. Кожен новий pull request перед злиттям проходить код-рев'ю. Дайте відповіді на зауваження рев'ю та оновіть pull request.

## Ліцензії

Основний опис — у [LICENSING.md](LICENSING.md).

- **GPL-3.0-or-later** типово: операційна система та її образ, Gloxi, Sandro і документація.
- **Apache-2.0** для спільних компонентів: `privacy-gateway/`, `mcp/` і `sdk/`. Діє файл `LICENSE` у відповідній теці.
- Частина графіки та звукові теми поширюються під **CC-BY-SA-4.0**; дані назв міст із GeoNames — під **CC-BY-4.0**. Дані під некомерційними (NC) ліцензіями не використовуються.

Кожен файл із кодом починайте з ідентифікатора SPDX, що відповідає його теці, наприклад:

```text
SPDX-License-Identifier: GPL-3.0-or-later
```

Розміщуйте його в коментарі, який відповідає формату файлу. У спільних компонентах використовуйте `Apache-2.0`. Файлам, які не можуть містити коментар, наприклад зображенням і JSON, потрібен сусідній файл `.license` або інший запис, описаний у `tools/check_reuse.py`.

Перед прийомом зовнішніх внесків буде запроваджено CLA, щоб зберегти можливість змінювати ліцензію окремих компонентів. Текст CLA ще готується.

## Код, написаний за допомогою ШІ

Правила щодо коду та інших внесків, створених за допомогою ШІ, — це **рішення супровідника, яке ще не прийняте**. Цей посібник не дозволяє і не забороняє такі внески та не встановлює вимог щодо повідомлення про них.
