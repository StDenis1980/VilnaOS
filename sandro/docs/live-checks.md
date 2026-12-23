# Sandro: перевірка наживо (KLX і SUSE Factory)

Статус: чернетка, 2026-12-16 (#598). Скрипт `sandro/tests/live-check.sh` лише читає: нічого не змінює, пароля не просить. Запускати від імені людини в графічному сеансі, вивід скласти в issue.

```
sh sandro/tests/live-check.sh
```

## Що він перевіряє

| Блок | Має бути |
|---|---|
| система | версія polkit і режим SELinux записані |
| сесійний агент | `sandro-agent.service` активний, юніт пакетний (`FragmentPath` у `/usr/lib/systemd/user/`), командний рядок `/usr/bin/sandro-agent`, sandrod відповідає на сокеті |
| ізоляція агента | команда `python3 -I /usr/bin/sandro-agent`; де модуль `sandro` завантажено, мітка процесу `…:sandro_agent_t:…` (sandrod почне вимагати її після увімкнення) |
| сокет мосту агентів | `/run/sandro-agents/agents.sock` приймає з'єднання сеансу; після нього `sudo ausearch -m avc -ts recent` без рядків про sandro |
| polkit | дії `org.vilna.sandro.*` відомі, три файли правил на місці, у журналі polkit немає синтаксичних помилок правил |

## SELinux: мітка агента й сокета (#598)

**Поки що мітка не є умовою реєстрації** (`REQUIRE_AGENT_LABEL = false` у `sandrod`): спершу переконуємось, що домен з'являється на пакеті з OBS, і лише тоді вмикаємо. Модуль `sandro-selinux` дає домен `sandro_agent_t` (файл `/usr/bin/sandro-agent` має мітку `sandro_agent_exec_t`) (мітки для `/run/sandro-agents` поки нема: перша версія не давала systemd створити теку, див. коментар у `sandro.cil`). Домен поки лише **називає** агента (він «unconfined», як сеанс людини), а не обмежує його. Після оновлення пакета на KLX:

1. `ls -Z /usr/bin/sandro-agent` — тип `sandro_agent_exec_t` (інакше `sudo restorecon -v /usr/bin/sandro-agent`).
2. Перезапустити агента: `systemctl --user restart sandro-agent`; `ps -eZ | grep sandro-agent` — домен `sandro_agent_t`.
3. Відкрити «Дозволи» й спровокувати питання: вікно має з'явитися (агент зареєструвався). Якщо домен лишається `unconfined_t`, перехід не спрацював з вашого сеансу (`sudo ausearch -m avc -ts recent`).
4. `systemctl status sandrod` — активний.
5. Зібрані AVC скласти в issue: за ними пишемо правила й лише тоді знімаємо атрибут `unconfined_domain_type`.

Запасний вихід, якщо перехід не спрацював і агент не реєструється: `sudo semodule -X 200 -r sandro` (разом зникає й правило для інструментів — їх вертає наступне оновлення пакета; краще скласти AVC).

## Чого скрипт не робить

- Не перевіряє рішення polkit для `sandro` про чужий процес (`pkcheck`): це робить `sudo`-тест з PR про polkit 124; на Factory його треба повторити вручну, версію polkit скрипт запише.
- Не торкається вікон Sandro. Wayland і Orca наживо — за сценарієм `docs/accessibility-orca.md`, розділ 5, у сеансі GNOME на Wayland; вікна й ребут — за Denys.

## Порядок на KLX

1. Оновити пакет sandro (`transactional-update`), перезапустити sandrod (дозволено без пароля).
2. Запустити скрипт, записати вивід.
3. Wayland+Orca: розділ 5 `docs/accessibility-orca.md`.
4. На Factory — те саме у VM, окремо вказати версію polkit.
