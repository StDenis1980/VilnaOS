<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Трекер задач

Задачі живуть в issue цього репозиторію, статус видно на дошці GitHub Projects «Vilna OS».
Workflow `project-board-sync` сам переставляє картку за станом і мітками issue:

| Умова | Колонка |
|---|---|
| issue закрито | Готово |
| мітка «перевірити на ноутбуці» | Перевірити на ноутбуці |
| мітка «в роботі» | В роботі |
| інакше | Задумано |

Вищий рядок таблиці має пріоритет. Повна синхронізація: Actions → project-board-sync → Run workflow.

## Задача в кожному PR

Опис PR має містити окремий рядок `Задача: #N` (або `Closes`, `Fixes`, `Refs`),
де N — issue цього репозиторію. Якщо задачі ще немає, спершу заведіть її.
Перевірка `pr-task` падає без такого рядка; виправте опис, і вона запуститься знову.
Перед злиттям кожен новий PR проходить код-рев'ю.

## Секрет PROJECTS_TOKEN (одноразово)

Секрет потрібен, бо стандартний токен Actions не має доступу до користувацьких дошок.

1. GitHub → Settings → Developer settings → Personal access tokens → Tokens (classic) → Generate new token (classic).
2. Назва «vilna-board-sync», термін 1 рік, галочка лише `project` (повний доступ до Projects).
3. Скопіюйте токен. У чат його не вставляйте.
4. Репозиторій VilnaOS → Settings → Secrets and variables → Actions → New repository secret: ім'я `PROJECTS_TOKEN`, значення — токен.
5. Actions → project-board-sync → Run workflow, щоб синхронізувати наявні issue.
