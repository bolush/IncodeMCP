# Локальные модели

Данные 1С не уходят из вашей сети. Можно разрешить только этот вариант: `IMCP_ALLOWED_PROVIDERS=local`.

Для модели нужен вызов функций (tool calling). Маленькие модели часто ошибаются в запросах: начните с готовых отчётов и `find`.

## LM Studio

Нужна версия 0.3.17 или новее. Вкладка «Program» справа, «Install», «Edit mcp.json»
([источник](https://lmstudio.ai/docs/app/mcp)). LM Studio сама запускает прокси:

```json
{
  "mcpServers": {
    "incode-1c": {
      "command": "C:\\IncodeMCP\\.venv\\Scripts\\python.exe",
      "args": ["-m", "incode_mcp", "stdio", "--env-file", "C:\\IncodeMCP\\my.env"]
    }
  }
}
```

Если вызовы отклоняются с `provider_not_allowed`, прокси не узнал клиента. Посмотрите его имя в журнале вызовов (поле `client`)
и добавьте в `my.env`, например `IMCP_CLIENT_PROVIDERS=lm-studio=local`. Делайте это, только если модель в программе действительно локальная:
LM Studio умеет подключать и облачные.

## Open WebUI

Нужен прокси в режиме `http` (`IMCP_HTTP_TOKEN`, см. [function-calling.md](function-calling.md)).

1. «Settings», «Integrations», раздел «Tools», «плюс», «MCP», тип «MCP (Streamable HTTP)».
2. Адрес `http://<компьютер прокси>:8765/mcp`. Если Open WebUI в Docker на этом же компьютере: `http://host.docker.internal:8765/mcp`.
3. Авторизация «Bearer», ключ: значение `IMCP_HTTP_TOKEN`. «Verify Connection», «Save».

[Источник](https://docs.openwebui.com/features/tools/mcp/). Второй путь: тип «OpenAPI» и адрес `http://<компьютер прокси>:8765/openapi.json`.
Токен один на всех, поэтому все пользователи Open WebUI видят одно и то же, с правами `imcp_ai`.

Прокси по умолчанию слушает только свой компьютер. Для Docker и других машин задайте `IMCP_HTTP_HOST` и закройте порт брандмауэром
от всех, кроме Open WebUI. По сети без HTTPS токен виден, поэтому лучше держать обе программы на одной машине.

## Ollama

Своего MCP-клиента у Ollama нет. Варианты: Open WebUI поверх Ollama или наша команда:

```
IMCP_AI_PROVIDER=local
IMCP_AI_BASE_URL=http://127.0.0.1:11434/v1
IMCP_AI_MODEL=<имя модели>
```

`python -m incode_mcp ask "Сколько денег в кассе?" --env-file my.env`. С этими же настройками работает Telegram-бот.

## Состояние

По документации. На настоящих LM Studio, Open WebUI и Ollama не проверено: на этом ПК их нет. Транспорты stdio и http проверены
клиентом из официального SDK, цикл `ask` на имитации API.
