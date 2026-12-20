# Sandro

Sandro (гомерівська огорожа двору; внутрішня назва компонента) — шар безпеки Vilna. Через нього проходить кожна дія асистента Gloxi.

Складові:

- **Шлюз дозволів** («Монемвасія» — один вхід): єдина точка, де вирішується, чи можна виконати дію.
- **Keros** — фільтр prompt injection.
- **Mitos** — журнал дій і відкат через знімки btrfs.
- **Шлюз приватності** — псевдонімізація чутливих даних на пристрої перед відправкою в хмару.

Документи:

- Модель дозволів: [`docs/permissions.md`](docs/permissions.md) (чернетка v0.1).
- Від чого Sandro захищає і від чого ні (для людей): [`docs/threat-model.md`](docs/threat-model.md).
- Пристрої людини: підключення, перелік і блокування: [`docs/devices.md`](docs/devices.md) (чернетка v0.1).
- Протокол Gloxi ↔ Sandro, журнал і формат маніфестів: [`docs/protocol.md`](docs/protocol.md) (v0.1).

## Sandro-lite (Gloxi 0.1 preview)

Python-реалізація шлюзу дозволів для сеансу користувача (ADR 0003, 0005). Залежностей під час роботи немає, лише стандартна бібліотека.

Стан: шлюз дозволів (рівні R0–R2, маніфести, модифікатори ризику), дозволи на клас дій, журнал Mitos з ланцюжком хешів, сокет JSON-RPC, MCP-клієнт і інструмент «файли» ([`../mcp/files/`](../mcp/files/)) зі скасуванням змін (`sandro undo`). Є також вікно підтвердження GTK (`sandro.dialog`) і клієнт для Gloxi (`sandro.client`). Gloxi вже викликає інструмент «файли» через цей клієнт (`gloxi/src/gloxi/tools.py`). Якщо встановлено [`../mcp/backup/`](../mcp/backup/), Sandro запускає й інструмент «копії» (ADR 0007). Якщо встановлено [`../mcp/settings/`](../mcp/settings/), — ще й «налаштування» GNOME (тема, акцент, нічне світло, розмір тексту, «Не турбувати»; ADR 0023); їхні зміни Mitos скасовує через `undo_arguments`, які повертає сам інструмент. З [`../mcp/calendar/`](../mcp/calendar/) — «календар» (події з EDS): читання R1, нова чи змінена подія R2, видалення R3; кожну зміну Mitos скасовує через `undo_arguments`. «Пошту» ([`../mcp/mail/`](../mcp/mail/), ADR 0030) Sandro-lite не запускає: надсилання — R4, тож лише системний `sandrod`. Keros-lite перевіряє вміст файлів на ознаки prompt injection: спершу правила, потім, якщо вони нічого не знайшли, локальна модель Gloxi ([ADR 0010](../docs/adr/0010-keros-local-model.md)). Sandro-lite працює під тим самим користувачем, що й Gloxi, і **не дає гарантій ізоляції** системного Sandro.

```sh
cd sandro
uv sync
uv run pytest
uv run sandro serve --confirm terminal   # питає дозволу в цьому терміналі
uv run sandro journal verify
uv run sandro permissions list
uv run sandro undo <action_id>           # скасувати зміну (id — з журналу)
```

Мова вікна й терміналу береться з системи (`LANG`); переклади — файли gettext `.po` у [`src/sandro/locale/`](src/sandro/locale/) (зараз українська). Повідомлення для моделі й журналу лишаються англійською.

Налаштування: `~/.config/sandro/config.toml` (див. [`src/sandro/config.py`](src/sandro/config.py)): `allowed_roots` (типово `~/Documents`), `read_files` (окремі файли поза теками, які інструмент «файли» може лише прочитати; їх пише Gloxi, коли людина перетягує файл на його вікно, і очищає з новою розмовою), `bulk_threshold`, `confirm_timeout`, `keros_model` (типово `http://127.0.0.1:8080/v1`, або `"off"`), `keros_budget`. Замір Keros: `sandro keros-bench` ([`docs/keros-bench.md`](docs/keros-bench.md)).

## Вікно «Дозволи»

`sandro-permissions` (GTK 4 і libadwaita, макет 10.9 «Vilna Design v0.1»): журнал дій Gloxi простими словами («Gloxi змінив файл: Нотатки.txt») по днях, з відбором «Файли / Копії / Програми / Інші агенти» (у тому ж списку дії спарених сторонніх агентів із їхніх журналів, без «Скасувати»: агент лише дивиться) і кнопкою «Скасувати» для змін, яким ще не минуло 30 днів; і дозволи, які дала людина, з кнопкою «Відкликати». Із системним `sandrod` вікно говорить через власне з'єднання людини (`sandro.permissions`, `sandro.revoke`, `sandro.journal`, `sandro.undo`, [`docs/protocol.md`](docs/protocol.md), розд. 8), якого Gloxi не має. З Sandro-lite читає його файли саме (`--state-dir` — інша тека). Скасування — нова дія через Sandro, тож Sandro питає у своєму вікні. Логіка без GTK і її тести — `permissions_view.py`, `tests/test_permissions_view.py`.

## Тести відповідності

[`conformance/`](conformance/) говорить з Sandro лише через сокет, як Gloxi, тому ті самі тести перевіряють і Sandro-lite, і `sandrod`. Програму задає змінна `SANDRO_SERVE` (типово Sandro-lite):

```sh
cd sandro
uv run pytest conformance                                                  # Sandro-lite
SANDRO_SERVE="rs/target/debug/sandrod serve --confirm deny" SANDROD=$PWD/rs/target/debug/sandrod \
    uv run pytest conformance                                              # sandrod
```

`conformance/test_system.py` перевіряє системний `sandrod` зі справжніми користувачами: створює тимчасових, тож потребує root або `sudo` без пароля (у CI так і є), інакше пропускається.

## sandrod (Rust, етап 2)

Системний Sandro ([ADR 0013](../docs/adr/0013-sandro-rust.md)) у [`rs/`](rs/): `sandro-core` (запит дії, маніфести, оцінка ризику, правила Keros, без вводу-виводу) і `sandrod` (сокет, протокол, шлюз рішень, дозволи, журнал Mitos, клієнт MCP, перевірка Keros моделлю). Кроки 1–5 готові: `sandrod` ухвалює ті самі рішення, що й Sandro-lite, з тими самими маніфестами, `config.toml`, `permissions.json` і журналом (`sandro journal verify` перевіряє журнал `sandrod`, і навпаки: `sandrod journal verify`), сам запускає інструменти «файли» й «копії» (`vilna-mcp-files`, `vilna-mcp-backup` з `PATH`), а Keros знаходить те саме, що й у Python (`conformance/test_keros_rules.py` порівнює їх на всьому наборі текстів). Модель Keros `sandrod` питає лише через `http://` на петльовій адресі. Питає людину так само, як Sandro-lite: у вікні `sandro-dialog` (з `PATH`), якщо є робочий стіл, інакше у своєму терміналі (`--confirm auto|gui|terminal|deny`, `--confirm-command ШЛЯХ`; протокол вікна — [`docs/protocol.md`](docs/protocol.md), розд. 3). Текст у терміналі `sandrod` поки лише англійською. Системна служба (крок 6): `sandrod system` під користувачем `sandro`, сокет `/run/sandro/sandro.sock` від systemd, окремі дозволи й журнал для кожної людини, агент сеансу `sandro-agent`, який показує вікна підтвердження ([`docs/protocol.md`](docs/protocol.md), розд. 8). Юніти systemd — у [`systemd/`](systemd/), пакет RPM — [`../obs/packages/sandro/`](../obs/packages/sandro/). Інструменти працюють від імені людини в шаблонних юнітах systemd (`vilna-mcp-files@`, `vilna-mcp-backup@`, `vilna-mcp-settings@`, `vilna-mcp-calendar@`, `vilna-mcp-mail@`, `vilna-mcp-desktop@`, `vilna-mcp-portals@`, `vilna-mcp-atspi@`), які `sandrod` може лише запускати (правило polkit). Останні три ([ADR 0031](../docs/adr/0031-sandro-portals-dbus-atspi.md), [`../mcp/desktop/`](../mcp/desktop/)) не бачать шин людини: їхні виклики D-Bus пропускає лише `xdg-dbus-proxy` з правилами з маніфесту (`sandrod dbus-proxy`, юніти `vilna-dbus-proxy-*@`), тож метод, якого маніфест не називає, відкидає сама шина. Крок 7: системний `sandrod` виконує й R3–R4 (R3 — щоразу або на сеанс, R4 — щоразу, з показом точних аргументів дії); знімки btrfs — [ADR 0026](../docs/adr/0026-mitos-btrfs-snapshots.md): пара знімків snapper домашньої теки до й після дії, яку інструмент не скасує сам (збереження в Tinta), скасування через `restore_snapshot` інструмента «файли», а відкат системи — інструмент «система» (`sandrod system-tool`, `transactional-update rollback`, R4).

```sh
cd sandro/rs
cargo test
cargo run -p sandrod -- serve --confirm deny
```

### Kill switch VPN (`vilna-netguard`)

[ADR 0027](../docs/adr/0027-vpn-proton-mullvad.md), розд. 3: [`rs/crates/vilna-netguard/`](rs/crates/vilna-netguard/) тримає таблицю nftables `inet vilna_killswitch`. Коли kill switch увімкнено, назовні йде лише трафік через тунелі (`wg*`, `proton*`, `pvpn*`, `tun*`), пакети тунелів до їхніх серверів (з `wg show all endpoints`), DHCP і служба провайдера (`mullvad-daemon.service`); DNS повз тунель не йде навіть до роутера. Локальну мережу можна пропустити лише з приватних діапазонів, вікно для captive portal — до 5 хвилин: на цей час мережеві лінки беруть DNS мережі, щоб відкрилася сторінка входу, а з вимкненим kill switch служба відкриває таке вікно сама, коли NetworkManager бачить сторінку входу. Команда `dns quad9|mullvad` обирає зашифрований резолвер (Quad9 за замовчуванням). Служба [`systemd/vilna-netguard.service`](systemd/vilna-netguard.service) стартує до мережі. Змінює рішення лише Sandro після підтвердження людини: інструмент «VPN» (`sandrod vpn-tool`, юніт `vilna-mcp-vpn@`, маніфест `org.vilna.mcp.vpn`) з діями `status`, `list_tunnels` (R0), `connect` (R2: профіль VPN у NetworkManager або Mullvad; з увімкненим kill switch новий тунель NetworkManager не підніметься — спершу вимкнути), `killswitch_on`, `forget_lan`, `set_dns`, `start_provider` (R2: служба Mullvad, коли людина обрала Mullvad) і `killswitch_off`, `allow_lan`, `open_portal`, `disconnect` (R3).

```sh
cd sandro/rs
cargo test -p vilna-netguard   # перевіряє скрипт справжнім nft -c, якщо є права
sudo unshare -n target/debug/vilna-netguard --state /tmp/s.json on
```
