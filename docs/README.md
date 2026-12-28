# Документація

Загальна документація Vilna. Документація окремих компонентів живе в їхніх папках (наприклад, [`../sandro/docs/`](../sandro/docs/)).

Архітектурні рішення записуємо як ADR у [`adr/`](adr/).

## Документи

- [`getting-started.uk.md`](getting-started.uk.md) — як зібрати й запустити Gloxi 0.1 preview з коду ([English](getting-started.md), [Español](getting-started.es.md)).
- [`roadmap.md`](roadmap.md) — дорожня карта: етапи, віхи, залежності, ризики; перший випуск — Gloxi для Linux у січні 2027.
- [`cra/`](cra/README.md) — технічна документація, оцінка ризиків і строк підтримки за Cyber Resilience Act (чернетка).
- [`sbom.md`](sbom.md) — SBOM у кожному випуску (CycloneDX 1.6): що в ньому, де лежить і чого бракує до BSI TR-03183-2.
- [`benchmarks.md`](benchmarks.md) — заміри локальної моделі на 8 і 16 ГБ RAM і вибір моделі за замовчуванням.
- [`gloxi-editors.md`](gloxi-editors.md) — Gloxi у редакторах коду (VS Code, Zed, JetBrains, Neovim): увімкнення, ключі програм, налаштування.
- [`hardware.md`](hardware.md) — сумісність заліза: що перевірено на справжніх машинах і у VM, що ще ні, і прогалини образу.
- [`agents/connect.uk.md`](agents/connect.uk.md) — під'єднати стороннього ШІ-агента (Claude Desktop, Cursor, Goose, Codex) через «Вільна для агентів»: конфігурація, спарювання, вікно дозволу ([English](agents/connect.md), [Español](agents/connect.es.md)).
- [`agents-compat-matrix.md`](agents-compat-matrix.md) — які агенти перевірено з «Вільна для агентів» і чим: автоматично (щоночі, офіційний клієнт MCP і справжній Goose з моделлю за сценарієм) і вручну (справжні агенти), і як їх підключити.
- [`games.uk.md`](games.uk.md) — ігри у Вільній: Steam, Heroic і Lutris із Flatpak, Proton, драйвери Vulkan, контролери, що не працює і як позначено невільні програми ([English](games.md), [Español](games.es.md)).
- [`adr/`](adr/) — архітектурні рішення; повний перелік зі станами — у [`adr/README.md`](adr/README.md).

## Дизайн

- [`design/brief.md`](design/brief.md) — бриф візуального дизайну: настрій, палітра, шрифти, петриківка, анімації.
- [`design/logo/`](design/logo/) — логотип Vilna (SVG: кольоровий, для темного тла, монохромний, значок).
- [`design/icons/`](design/icons/) — значки програм Vilna у стилі GNOME і їхні symbolic-версії.
- Шпалери лежать у пакеті [`../obs/packages/vilna-backgrounds/`](../obs/packages/vilna-backgrounds/).

## Документація компонентів

- Sandro, що він захищає і що ні: [`sandro-threat-model.uk.md`](sandro-threat-model.uk.md), [`sandro-threat-model.md`](sandro-threat-model.md) (English).
- Sandro: [`permissions.md`](../sandro/docs/permissions.md) (модель дозволів), [`protocol.md`](../sandro/docs/protocol.md), [`devices.md`](../sandro/docs/devices.md), [`keros-bench.md`](../sandro/docs/keros-bench.md).
- Gloxi: [`service-protocol.md`](../gloxi/docs/service-protocol.md).
- Образ і установник: [`composition.md`](../image/docs/composition.md), [`installer.md`](../image/docs/installer.md).
- Безпека фонових служб: [`unit-sandbox.md`](unit-sandbox.md).
- Копії: [`design.md`](../backup/docs/design.md).
- Сервер звітів: [`protocol.md`](../reports/docs/protocol.md), [`deploy.md`](../reports/docs/deploy.md), [`operations.md`](../reports/docs/operations.md).
- Тестери альфи: [`alpha-tester-guide.md`](alpha-tester-guide.md) (посібник, #503), набір: [`alpha-testers.md`](alpha-testers.md) (#625).
- SearXNG на VPS (шаблони, хвиля 8): [`../infra/searxng/README.md`](../infra/searxng/README.md).
