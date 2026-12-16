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
| сокет мосту агентів | `/run/sandro-agents/agents.sock` приймає з'єднання сеансу; після нього `sudo ausearch -m avc -ts recent` без рядків про sandro |
| polkit | дії `org.vilna.sandro.*` відомі, три файли правил на місці, у журналі polkit немає синтаксичних помилок правил |

## Чого скрипт не робить

- Не перевіряє рішення polkit для `sandro` про чужий процес (`pkcheck`): це робить `sudo`-тест з PR про polkit 124; на Factory його треба повторити вручну, версію polkit скрипт запише.
- Не торкається вікон Sandro. Wayland і Orca наживо — за сценарієм `docs/accessibility-orca.md`, розділ 5, у сеансі GNOME на Wayland; вікна й ребут — за Denys.

## Порядок на KLX

1. Оновити пакет sandro (`transactional-update`), перезапустити sandrod (дозволено без пароля).
2. Запустити скрипт, записати вивід.
3. Wayland+Orca: розділ 5 `docs/accessibility-orca.md`.
4. На Factory — те саме у VM, окремо вказати версію polkit.
