# Ворота безпечних оновлень

Стан: **v0.1** (16 грудня 2026), issue #611. Щоночі запускається в CI ([`nightly-qemu.yml`](../../.github/workflows/nightly-qemu.yml), без перенесення в стабільний канал).

**Навіщо.** 11.12.2026 помилка в `%pre` пакета `vilna-reportd` зупинила оновлення на ноутбуці на три дні: `transactional-update dup` відкидав усю транзакцію. Такий пакет не має дійти до людей. Ворота ловлять його вночі у VM, і лише після зеленого прогону пакети йдуть у стабільний канал.

## Що перевіряє прогін

Один прогін = одна VM з образу Vilna (OEM qcow2 з OBS), UEFI, програмний TPM, 6 ГБ. Гість сам проходить етапи, по одному на завантаження, і пише в послідовний порт рядки `VILNA-GATE <етап> PASS|FAIL|INFO …`.

| Етап | Що робить гість | Успіх |
| --- | --- | --- |
| `initial` | перше завантаження: запам'ятовує знімок і список пакетів | жодного збійного юніта, SELinux `Enforcing` |
| `update` | `transactional-update dup` (з тестовим каналом, якщо задано) | `dup` вийшов з 0 і зробив новий знімок; **збій `%pre` падає тут** |
| `updated` | завантаження в новий знімок | знімок інший, жодного збійного юніта, пакети змінилися (порожнє оновлення = «нічого не перевірено» = FAIL, якщо не `--allow-empty`), `health-checker` ОК |
| `rolledback` | `transactional-update rollback <перший знімок>`, перезапуск | працює перший знімок, список пакетів **такий самий**, як до оновлення |
| `autorollback` (за `--auto-rollback`) | S6: знімок із завжди хибною перевіркою | `health-checker` сам повертає перший знімок, у `/var/lib/misc/vilna-auto-rollback` є запис для сповіщення |

Вердикт — на боці хоста (`image/tools/update_gate.py`): PASS лише коли всі етапи пройшли по порядку і гість написав `VILNA-GATE-END PASS`. Тиша, вихід QEMU, таймаут — FAIL, ніколи не PASS. Хост пише `gate-result.json` (вердикт, етапи, образ, тестовий канал, `srcmd5` пакетів тестового проєкту).

Гість: `image/tests/gate-guest.sh` (лежить на диску з міткою `VILNAGATE`, зібраному `mkfs.vfat` + `mcopy`; запускає його `vilna-gate.service`, переданий у VM як systemd credential через SMBIOS, тож образ не змінюється. `combustion` не годиться: без `combustion.firstboot` чи відсутнього `/etc/machine-id` він не запускається), хост: `image/tools/update_gate.py`, S6 бере готовий `image/tests/update-rollback.sh break-next`.

## Запуск

```
python3 image/tools/promote_channel.py sources --project home:StDenis1980:vilna:test > sources.json
python3 image/tools/update_gate.py --image Vilna.x86_64-<версія>.qcow2 --out gate-out \
    --repo https://download.opensuse.org/repositories/home:/StDenis1980:/vilna:/test/openSUSE_Tumbleweed/ \
    --sources sources.json --auto-rollback
```

Потрібні `qemu-system-x86_64`, `qemu-img`, `dosfstools`, `mtools`, OVMF, бажано `swtpm` і `/dev/kvm`. Образ не змінюється (працюємо в overlay). Лише логіку вердикту без VM: `update_gate.py --check < serial.log`. Тести: `python3 image/tools/test_update_gate.py`.

Важка задача: на iapc одна за раз, образи й overlay лише на `D:`; на KLX з `MemoryMax` і без дискового swap. Прогін ≈ 5 перезавантажень, орієнтовно до години.

## Канал «тест → стабільний»

Два проєкти OBS: **стабільний** `home:StDenis1980:vilna` (звідти читає `vilna.repo` з `Vilna-release`) і **тестовий** `home:StDenis1980:vilna:test`. Усе з `main` завантажується в тестовий; у стабільний потрапляє лише перевірене.

`promote_channel.py promote --result gate-out/gate-result.json --test … --stable …` відмовляє, якщо: вердикт не PASS; результат старший за 36 год; будь-який пакет тестового проєкту змінився або з'явився після прогону (`srcmd5` не збігаються); у результаті немає `sources`. Без `--yes` лише пише, що скопіює. З `--yes` робить `osc copypac --expand` кожного пакета.

## Що лишилось (окремі кроки, не в цьому PR)

1. **Denys:** створити тестовий проєкт OBS (мета як `obs/project/_meta` з іншою назвою, репозиторії `openSUSE_Tumbleweed` і `images`). Публікація — крок, який не відкотити, тож лише за згодою Denys.
2. **Окремий PR у `.github/workflows/`** (правила репо: CI — своїм PR): `obs.yml` вантажить `main` у тестовий проєкт; нічний workflow (за зразком `nightly-qemu`, PR #527) на виконавці з KVM або на iapc/KLX запускає ворота й, лише за PASS і після дозволу Denys, `promote --yes`.
3. Установлення з Live ISO (S1) тут не автоматизоване: ворота беруть готовий OEM-образ, тож установник (розмова з Gloxi, LUKS, TPM) перевіряє S7 на залізі. Автоматизувати можна після ADR про безлюдний режим установника.
4. Перший справжній прогін, щоб підібрати: шлях до OVMF, чи гість пише в `/dev/ttyS0`, час етапів. Заміри — після VM-матриці агентів (#604).

## Не перевірено

Нічого з VM: у середовищі розробки немає QEMU, swtpm, mtools та доступу до OBS. Перевірено лише логіку вердикту й промоції (`test_update_gate.py`), синтаксис `bash -n` гостьового скрипту. Відомі припущення: systemd гостя бере `systemd.extra-unit.*` з SMBIOS; `snapper list --columns number` і `findmnt` дають очікуваний вигляд у Vilna; `transactional-update rollback N` працює з `sdbootutil` (так було в S4/S5, розд. 5 `update-rollback.md`).
