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
| ізоляція агента | команда `python3 -I /usr/bin/sandro-agent`; агент не перезапускається раз за разом і не в домені `sandro_agent_t` (#818) |
| сокет мосту агентів | `/run/sandro-agents/agents.sock` приймає з'єднання сеансу; після нього `sudo ausearch -m avc -ts recent` без рядків про sandro |
| polkit | дії `org.vilna.sandro.*` відомі, три файли правил на місці, у журналі polkit немає синтаксичних помилок правил |

## SELinux: агент без власного домену (#598, #818)

`/usr/bin/sandro-agent` має звичайну мітку `bin_t`, агент працює в домені сеансу людини (`unconfined_t`). `sandrod` мітку не вимагає (`REQUIRE_AGENT_LABEL = false`) і впізнає агента за групою керування й командним рядком.

Перший домен `sandro_agent_t` не міг виконати навіть python3: атрибут `unconfined_domain_type` у політиці openSUSE майже нічого не дає. Агент падав кожні 3 с, вікно підтвердження не з'являлось, дії R1+ відхилялись (Build21.5, #818). Юніт із `Restart=always` при цьому не стає `failed`.

Після оновлення пакета:

1. `ls -Z /usr/bin/sandro-agent` — тип `bin_t` (інакше `sudo restorecon -Fv /usr/bin/sandro-agent`).
2. `systemctl --user restart sandro-agent`, за хвилину `systemctl --user show -p NRestarts sandro-agent` — `NRestarts=0`.

Власний домен повертається лише разом із правилами, написаними за AVC справжнього сеансу, і після перевірки на зібраному образі: шлюз оновлень (`image/tests/gate-guest.sh`) запускає агента так, як це робить сеанс.

## Чого скрипт не робить

- Не перевіряє рішення polkit для `sandro` про чужий процес (`pkcheck`): це робить `sudo`-тест з PR про polkit 124; на Factory його треба повторити вручну, версію polkit скрипт запише.
- Не торкається вікон Sandro. Wayland і Orca наживо — за сценарієм `docs/accessibility-orca.md`, розділ 5, у сеансі GNOME на Wayland; вікна й ребут — за Denys.

## Порядок на KLX

1. Оновити пакет sandro (`transactional-update`), перезапустити sandrod (дозволено без пароля).
2. Запустити скрипт, записати вивід.
3. Wayland+Orca: розділ 5 `docs/accessibility-orca.md`.
4. На Factory — те саме у VM, окремо вказати версію polkit.
