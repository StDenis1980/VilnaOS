<!-- SPDX-License-Identifier: GPL-3.0-or-later -->
# Gloxi у редакторах коду

Gloxi може віддавати модель, що працює на цьому комп'ютері, редакторам коду: для чату про код і для підказок у рядку (сірий текст під курсором). Рішення й межі описано в [ADR 0016](adr/0016-gloxi-for-code-editors.md).

Що варто знати наперед:

- **Лише модель на цьому комп'ютері.** Хмару для редакторів Gloxi не пропонує, доки шлюз приватності не вміє ховати секрети в коді.
- **Чат має короткий контекст:** 4096 токенів. Вистачає, щоб пояснити помилку, написати чи виправити функцію або тест. Цілий проєкт у такий контекст не вміститься.
- **Агентам у редакторі (Cline, Roo Code, режим агента в Continue) локальна модель поки слабка.** Вони плутаються в багатокрокових діях. До того ж **Sandro не бачить і не контролює дій, які агент у редакторі виконує сам** (файли, термінал). Обирайте в редакторі режим, у якому кожну дію треба підтверджувати.
- У журнал Gloxi пише лише назву програми, шлях і статус запиту, а сам код не записує.

## 1. Увімкнути

1. У `~/.config/gloxi/config.toml` додайте:

   ```toml
   [apps]
   enabled = true
   ```

   Gloxi слухає лише `127.0.0.1:8866`. Порт можна змінити через `port = …`.
2. Для підказок у рядку завантажте модель для коду: `gloxi apps code-model`. Це Qwen2.5-Coder 1.5B, 1,65 ГБ, ліцензія Apache-2.0. Gloxi спершу покаже розмір і джерело і спитає згоди. На відеокарті модель займає близько 1,7 ГБ, підказка готова за десяті частки секунди.
3. Перезапустіть Gloxi.
4. Дайте кожному редактору власний ключ:

   ```sh
   gloxi apps add "VS Code"
   ```

   Ключ показується лише один раз. Gloxi зберігає тільки його хеш. Список програм показує `gloxi apps list`, а `gloxi apps revoke "VS Code"` забирає ключ одразу.

Нижче `ВАШ_КЛЮЧ` позначає ключ, який видав `gloxi apps add`. Назва моделі для чату — `gloxi`, для підказок — `gloxi-code`. Назву, яку вкаже редактор, Gloxi все одно замінить на свою модель.

| Шлях | Для чого |
| --- | --- |
| `http://127.0.0.1:8866/v1` | OpenAI-сумісна адреса: `/models`, `/chat/completions`, `/completions` (підказки) |
| `http://127.0.0.1:8866/infill`, `/completion` | підказки у форматі llama.cpp (llama.vim, llama.vscode) |

Поки модель для коду не завантажена або ще запускається, підказки отримують відповідь 503 з поясненням, а чат працює й далі.

## 2. Редактори

Стан: налаштування нижче складено за документацією редакторів (грудень 2026). У колонці «Перевірено» позначено те, що ми самі запускали з Gloxi.

| Редактор | Чат | Підказки в рядку | Перевірено |
| --- | --- | --- | --- |
| VS Code / VSCodium + Continue | так | так | ще ні |
| VS Code / VSCodium + llama.vscode | так | так | ще ні |
| VS Code + Cline або Roo Code | так (агент — див. вище) | ні | ще ні |
| Zed | так | так | ще ні |
| JetBrains (AI Assistant) | так | так | ще ні |
| Neovim (codecompanion, llama.vim) | так | так | ще ні |

### VS Code / VSCodium: Continue

`~/.continue/config.yaml`:

```yaml
models:
  - name: Gloxi
    provider: openai
    model: gloxi
    apiBase: http://127.0.0.1:8866/v1
    apiKey: ВАШ_КЛЮЧ
    contextLength: 4096
    roles: [chat, edit, apply]
  - name: Gloxi (підказки)
    provider: llama.cpp
    model: qwen2.5-coder-1.5b
    apiBase: http://127.0.0.1:8866
    apiKey: ВАШ_КЛЮЧ
    roles: [autocomplete]
```

### VS Code / VSCodium: llama.vscode

Розширення від авторів llama.cpp. У налаштуваннях:

```json
{
  "llama-vscode.endpoint": "http://127.0.0.1:8866",
  "llama-vscode.api_key": "ВАШ_КЛЮЧ",
  "llama-vscode.endpoint_chat": "http://127.0.0.1:8866",
  "llama-vscode.api_key_chat": "ВАШ_КЛЮЧ"
}
```

### VS Code: Cline, Roo Code

Провайдер **OpenAI Compatible**: Base URL `http://127.0.0.1:8866/v1`, API Key — ваш ключ, Model ID `gloxi`, Context Window `4096`. Підказок у рядку ці розширення не дають. Для агента локальна модель поки слабка, див. вище.

### Zed

Чат: `settings.json`:

```json
{
  "language_models": {
    "openai_compatible": {
      "Gloxi": {
        "api_url": "http://127.0.0.1:8866/v1",
        "available_models": [
          { "name": "gloxi", "display_name": "Gloxi", "max_tokens": 4096 }
        ]
      }
    }
  }
}
```

Ключ Zed просить у своїх налаштуваннях агента (Add Provider) або бере зі змінної середовища `GLOXI_API_KEY`. Не пишіть його в `settings.json`.

Підказки: Zed вміє брати їх з OpenAI-сумісного `/v1/completions`:

```json
{
  "edit_predictions": {
    "provider": "open_ai_compatible_api",
    "open_ai_compatible_api": {
      "api_url": "http://127.0.0.1:8866/v1/completions",
      "model": "gloxi-code",
      "max_output_tokens": 64
    }
  }
}
```

Як Zed передає ключ для підказок, у його документації не сказано. Це перевіримо.

### JetBrains (AI Assistant)

- Чат: **Settings | Tools | AI Assistant | Providers & API keys**, розділ **Third-party AI providers**, OpenAI-compatible: URL `http://127.0.0.1:8866/v1`, API Key — ваш ключ. Далі **Test Connection** і **Apply**. Агенти AI Assistant з локальними моделями не працюють.
- Підказки: там само, розділ **AI Completion**, Provider **OpenAI Compatible**: Base URL `http://127.0.0.1:8866/v1`, API key — ваш ключ, Model `qwen2.5-coder-1.5b`, Prompt schema — Qwen (якщо не вибралась сама).

### Neovim

Чат через [codecompanion.nvim](https://codecompanion.olimorris.dev/):

```lua
require("codecompanion").setup({
  adapters = {
    http = {
      gloxi = function()
        return require("codecompanion.adapters").extend("openai_compatible", {
          env = {
            url = "http://127.0.0.1:8866",
            api_key = "GLOXI_API_KEY", -- змінна середовища з вашим ключем
            chat_url = "/v1/chat/completions",
          },
          schema = { model = { default = "gloxi" } },
        })
      end,
    },
  },
  interactions = { chat = { adapter = "gloxi" } },
})
```

Підказки через [llama.vim](https://github.com/ggml-org/llama.vim):

```vim
let g:llama_config = {
    \ 'endpoint_fim':  'http://127.0.0.1:8866/infill',
    \ 'endpoint_inst': 'http://127.0.0.1:8866/v1/chat/completions',
    \ 'api_key':       'ВАШ_КЛЮЧ',
    \ }
```

### GNOME Builder

Вбудованої підтримки моделей Builder не має. Користуйтеся вікном Gloxi.

## Коли щось не працює

- **401:** ключ неправильний або відкликаний. Створіть новий: `gloxi apps revoke …`, потім `gloxi apps add …`.
- **503 про модель для коду:** модель для коду не завантажена (`gloxi apps code-model`) або ще запускається.
- **Немає з'єднання:** перевірте, що в `[apps]` стоїть `enabled = true` і Gloxi запущено. Порт 8866 може бути зайнятий іншою програмою: Gloxi тоді пише про це в журнал і працює далі без цієї адреси.
- **Вільна (gloxid):** у системному Gloxi ключі для програм ще не видаються. Це наступний крок.
