<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Перевірка vilna-windisk на справжній Вільній

Скрипти [`windisk-vm-check.sh`](windisk-vm-check.sh) (VM) і [`windisk-laptop-check.sh`](windisk-laptop-check.sh) (ноутбук, лише читання) перевіряють [ADR 0035](../../../docs/adr/0035-windows-disk.md) там, де CI не може: ядро, udev, udisks, сповіщення.

## У VM (без Windows)

Справжній OneDrive не потрібен: `make-disk` робить образ диска з розділом NTFS, як у Windows. У ньому `Users/Tester/OneDrive` з міткою Cloud Files `0x9000701a` (її ставить ntfs-3g), один файл на диску і два «лише в хмарі» (атрибут `RECALL_ON_DATA_ACCESS`, даних немає; жоден драйвер не дає його поставити, тому `vmcheck.py cloud-only` записує його прямо в записи MFT образу), а також `Dropbox` з міткою `0x9000301a`, де всі файли на диску. Образ лежить у `/var/tmp` і займає 128 МБ. Пише скрипт лише в нього.

```sh
git clone -b claude/project-thread-pyen2x https://github.com/StDenis1980/VilnaOS ~/vilna-windisk
cd ~/vilna-windisk/windisk/tests/vm
sudo ./windisk-vm-check.sh setup       # без RPM vilna-windisk: файли з data/ у /etc
sudo ./windisk-vm-check.sh make-disk
./windisk-vm-check.sh check            # у терміналі сеансу GNOME, не від root і не через ssh
sudo ./windisk-vm-check.sh contrast    # той самий образ через ntfs-3g, для порівняння
sudo ./windisk-vm-check.sh cleanup
```

`check` під'єднує образ через udisks, як диск (`udisksctl loop-setup`), чекає, поки GNOME сам його змонтує (або монтує сам), і перевіряє:

- властивості udev `UDISKS_MOUNT_OPTIONS_NTFS_DRIVERS=ntfs3,ntfs` і `…_DEFAULTS=ro`;
- що диск змонтовано через `ntfs3` і лише для читання, а запис не проходить;
- що `OneDrive` — це тека, а не посилання, і що файл на диску читається;
- `vilna-windisk check --json`: у OneDrive 2 файли лише в хмарі, у Dropbox усе на диску;
- сповіщення про OneDrive на шині сеансу (`dbus-monitor`) і що про Dropbox сповіщення немає;
`contrast` монтує той самий образ через ntfs-3g лише для читання: OneDrive знову стає битим посиланням, і звіт каже `unreadable`. Результат дописується в той самий звіт.

Якщо служби `vilna-windisk.service` немає (RPM не встановлено), `check` сам запускає спостерігача з цієї копії. Результат PASS/FAIL і звіт `windisk-report.txt` з'являються в поточній теці. Пам'яті VM потрібно не більше, ніж для звичайного сеансу.

## На ноутбуці з Windows (лише читання)

```sh
./windisk-laptop-check.sh /run/media/$USER/<диск Windows>
```

Ця команда нічого не монтує і на диск не пише. Вона показує, чи є модуль `ntfs3` і чи він заборонений, яким драйвером і з якими параметрами змонтовано диск, мітку й атрибути тек OneDrive і Dropbox, а також звіт `vilna-windisk check`.

Щоб побачити той самий диск так, як його відкриє Вільна з ntfs3, спершу вийміть диск Windows у «Файлах», потім:

```sh
sudo ./windisk-laptop-check.sh --ntfs3 /dev/<розділ Windows>
```

Скрипт спершу робить розділ лише для читання для всього ядра (`blockdev --setro`, до перезапуску), потім монтує його через ntfs3 з `ro` у тимчасову теку, показує теки OneDrive і Dropbox, підсумок `vilna-windisk check` і чи читається файл «лише в хмарі» як нулі, і розмонтовує. Це безпечно й тоді, коли Windows у глибокому сні.
