<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# YouVersion: вікно вебверсії

Біблія й плани читання YouVersion (Life.Church). Цю програму зробили не вони. Це [вікно для вебсайту](../web-window/README.md), яке відкриває <https://www.bible.com>; коду чи графіки власника сайту в пакунку немає. Потрібен інтернет.

```sh
flatpak-builder --user --install --install-deps-from=flathub --force-clean \
  build thirdparty/youversion/io.github.stdenis1980.YouVersion.yml
flatpak run io.github.stdenis1980.YouVersion
```

У сховище Вільна не додано: чекає рішення Denys.
