<!-- SPDX-License-Identifier: Apache-2.0 -->
# vilna-mcp-cloudfolders

MCP-сервер «хмарні теки» для Gloxi ([ADR 0036](../../docs/adr/0036-cloud-folders.md)). Дає асистентові те саме, що вікно «Хмарні теки» ([`cloudfolders/`](../../cloudfolders/)), з рівнями Sandro:

| Інструмент | Що робить | Рівень |
|---|---|---|
| `status`, `list_folders` | стан акаунтів, теки та їхні режими, кеш, помилки | R1 |
| `keep_on_device` | тримати теку на пристрої (лише завантаження) | R2 |
| `show_on_demand` | показати теку, яка не синхронізувалась, «на вимогу» | R2 |
| `set_cache_limit`, `pause`, `resume`, `skip_build_folders` | ліміт кешу, пауза, пропуск тек збірки | R2 |
| `remove_local_copy` | прибрати копію з пристрою (зміни спершу в хмару, копія — у Кошик) | R3 |
| `stop_syncing` | не синхронізувати теку | R3 |
| `sync_build_folders` | синхронізувати й теки збірки | R3 |

Чого тут немає: вхід в акаунт і вихід з нього, очищення кешу. Це робить людина сама (вікно або `vilna-cloud-folders` у терміналі).

Сервер нічого не робить сам: він запускає `vilna-cloud-folders --json` окремим процесом. Інструменти R3 передають `--yes`, бо Sandro уже спитав людину; інструменти R2 його не передають ніколи, тож програма сама відмовить, якщо R2-виклик насправді прибрав би копію. Токенів входу сервер не бачить. У Vilna сервер запускає лише Sandro (маніфест `herkos/src/herkos/manifests/org.vilna.mcp.cloudfolders.toml`).

```sh
uv run vilna-mcp-cloudfolders               # знайде vilna-cloud-folders сам
uv run vilna-mcp-cloudfolders --command "uv run --project ../../cloudfolders vilna-cloud-folders"
```

Транспорт — MCP через stdio (JSON-RPC 2.0, одне повідомлення на рядок). Ліцензія Apache-2.0 (див. [`../LICENSE`](../LICENSE)).
