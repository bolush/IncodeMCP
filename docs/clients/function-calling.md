# Второй вход: вызов функций (DeepSeek, локальные модели, свои программы)

Для моделей, у которых нет своего MCP-клиента. Инструменты, права, ограничения данных, лимиты и журнал
те же, что у MCP: всё выполняет одно ядро.

## Запуск

```
python -m incode_mcp http --env-file .env
```

Нужен `IMCP_HTTP_TOKEN` не короче 32 символов. На одном адресе два входа: MCP `/mcp` и REST ниже.

| Запрос | Что делает |
|---|---|
| `GET /openapi.json` | описание OpenAPI 3.1, подходит для Open WebUI и других клиентов OpenAPI |
| `GET /v1/tools` | массив `tools` в формате OpenAI, вставляется в запрос к модели как есть |
| `POST /v1/tools/{имя}` | вызов одного инструмента, тело: параметры |
| `POST /v1/tool-calls` | массив `tool_calls` из ответа модели превращается в готовые сообщения `role: tool` |

Заголовки: `Authorization: Bearer <токен>` обязателен. `X-AI-Provider` (anthropic, openai, google, deepseek, local),
`X-AI-Model`, `X-Client-Name` пишутся в журнал. Если задан `IMCP_ALLOWED_PROVIDERS`, без верного
`X-AI-Provider` будет отказ `provider_not_allowed`.

## Цикл для DeepSeek или локальной модели

```python
import httpx2 as httpx

ONEC = httpx.Client(base_url="http://127.0.0.1:8765", headers={"Authorization": "Bearer " + TOKEN, "X-AI-Provider": "deepseek"})
AI = httpx.Client(base_url="https://api.deepseek.com", headers={"Authorization": "Bearer " + DEEPSEEK_KEY}, timeout=120)

tools = ONEC.get("/v1/tools").json()["tools"]
messages = [{"role": "user", "content": "Сколько денег в кассе?"}]
while True:
    message = AI.post("/chat/completions", json={"model": "deepseek-flash", "messages": messages, "tools": tools}).json()["choices"][0]["message"]
    messages.append(message)  # целиком: DeepSeek требует вернуть reasoning_content
    if not message.get("tool_calls"):
        break
    messages += ONEC.post("/v1/tool-calls", json=message["tool_calls"]).json()["messages"]
print(message["content"])
```

## Готовая проверка модели

В `.env` задайте `IMCP_AI_PROVIDER`, `IMCP_AI_API_KEY`, при необходимости `IMCP_AI_MODEL` и `IMCP_AI_BASE_URL`:

```
python -m incode_mcp ask "Сколько денег в кассе?" --env-file .env
```

| Провайдер | Модель по умолчанию | Адрес |
|---|---|---|
| `anthropic` | `claude-opus-5-6` | официальный SDK, `pip install -e proxy[bot]` |
| `deepseek` | `deepseek-flash` | https://api.deepseek.com |
| `openai` | задать самим | https://api.openai.com/v1 |
| `local` | задать самим | LM Studio `http://127.0.0.1:1234/v1`, Ollama `http://127.0.0.1:11434/v1` |

- Данные уходят поставщику модели: США или Китай. Перед включением у клиента нужно его письменное согласие, см. [security.md](../security.md).
- Модели Claude Opus 5.6 нужно хранение данных у Anthropic 30 дней. Если у организации клиента режим без хранения, задайте `claude-opus-5-5`.
- При отказе фильтра безопасности Claude запрос автоматически повторяется на запасной модели (`fallbacks: default`).

## Состояние

Проверено на имитации API моделей (`tests/test_assistant.py`, `tests/test_functions_api.py`). На настоящих DeepSeek,
OpenAI и локальной модели не проверялось: ключей пока нет.
