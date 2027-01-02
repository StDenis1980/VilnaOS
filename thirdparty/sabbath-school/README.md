<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Sabbath School: вікно вебверсії

Уроки суботньої школи від Adventech. Цю програму зробив не Adventech. Це [вікно для вебсайту](../web-window/README.md), яке відкриває <https://sabbath-school.adventech.io>; коду чи графіки власника сайту в пакунку немає. Потрібен інтернет.

```sh
flatpak-builder --user --install --install-deps-from=flathub --force-clean \
  build thirdparty/sabbath-school/io.github.stdenis1980.SabbathSchool.yml
flatpak run io.github.stdenis1980.SabbathSchool
```

У сховище Вільна не додано: чекає рішення Denys.
