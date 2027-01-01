# Перевірка встановлення із Secure Boot

Стан: **v0.1** (31 грудня 2026), issue #1204. Запускається в CI ([`install-gate.yml`](../../.github/workflows/install-gate.yml)) з нічного прогону ([`nightly-qemu.yml`](../../.github/workflows/nightly-qemu.yml), з неділі по четвер) і на PR, які змінюють саму перевірку.

**Навіщо.** 30.12.2026 Vilna-Live Build17.26 встановлювався, але встановлена система з увімкненим Secure Boot не завантажувалась («Access Denied»). Перевірка ISO зупиняється на установнику, а ворота оновлень беруть готовий диск і прошивку без Secure Boot.

## Який образ

Типово береться Vilna-Live з тестового каналу (`home:StDenis1980:vilna:test`), щоб зіпсований образ було видно ще до promote. Стабільний канал вибирається вручну: Actions › «Install check with Secure Boot» › Run workflow › `channel: stable`. `promote` чекає на цю перевірку: без зеленого `install-result.json` у стабільний канал нічого не переноситься. Щоб результат стосувався саме тих джерел, які переносяться, прогін спершу чекає (до 60 хв), поки тестовий канал опублікує і пакети, і образи, записує джерела (`promote_channel.py sources --images`) і лише тоді бере ISO.

## Що перевіряє прогін

VM із прошивкою OVMF, яка вимагає Secure Boot (ключі Microsoft), програмний TPM, порожній диск 64 ГБ.

| Етап | Що відбувається | Успіх |
| --- | --- | --- |
| `installed` | завантаження з Vilna-Live; гість складає план «Стерти весь диск» із TPM2 і запускає встановлений `vilna-installer-engine` | рушій вийшов з 0 |
| `firstboot` | та сама VM **без ISO**: той самий диск, змінні прошивки й TPM | система дійшла до `multi-user.target`, Secure Boot увімкнено |
| `rebooted` | ще одне перезавантаження, вже після запису ключа в TPM | те саме |

Якщо встановлена система не стартує, гість мовчить, і прогін червоний. Збійні юніти лише виводяться в журнал.

Гість: `image/tests/install-guest.sh` і `install_plan.py` на диску з міткою `VILNAGATE`; запускає їх юніт, переданий як systemd credential через SMBIOS. ISO і продукт не змінюються. Підтвердження плану в цій одноразовій VM ставить сам тест: на комп'ютері людини його, як і досі, дає лише екран Sandro.

## Запуск

```
python3 image/tools/install_gate.py --iso Vilna-Live.x86_64.iso --out install-out
```

Потрібні `qemu-system-x86_64`, `qemu-img`, `swtpm`, `dosfstools`, `mtools`, OVMF з ключами Microsoft, бажано `/dev/kvm`. Результат: `install-result.json` і два журнали послідовного порту. Тести без VM: `python3 image/tools/test_install_gate.py` і `installer/tests/test_install_gate_plan.py`.

## Чого не перевіряє

- Екрани установника: рушій запускається без них (їх перевіряють тести вікон і ручна VM).
- Прошивки з іншими наборами ключів (лише 2011 чи лише 2023) і реальне залізо.
- Ручну розмітку, пароль замість TPM, PIN.

Якщо прошивка відмовляється запускати все («No bootable option or device was found»), прогін зупиняється одразу, а в причині названо відмову Secure Boot.
