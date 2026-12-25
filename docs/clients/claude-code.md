# Подключение Claude Code

Claude Code запускает прокси сам как локальный процесс (транспорт stdio). Публичный адрес не нужен.

## 1. Настройки

Пароль пользователя 1С в файлы проекта не пишется. Задайте переменные окружения в системе
или в личном файле, который не попадает в git:

```
IMCP_ONEC_URL=https://<веб-сервер>/<публикация>/hs/imcp
IMCP_ONEC_USER=<пользователь 1С для ИИ>
IMCP_ONEC_PASSWORD=<пароль>
```

Полный список: [.env.example](../../.env.example).

## 2. Файл `.mcp.json` в папке, где работает Claude Code

```json
{
  "mcpServers": {
    "incode-1c": {
      "command": "D:\\IncodeMCP\\proxy\\.venv\\Scripts\\python.exe",
      "args": ["-m", "incode_mcp", "stdio"],
      "env": {
        "PYTHONPATH": "D:\\IncodeMCP\\proxy",
        "IMCP_ONEC_URL": "${IMCP_ONEC_URL}",
        "IMCP_ONEC_USER": "${IMCP_ONEC_USER}",
        "IMCP_ONEC_PASSWORD": "${IMCP_ONEC_PASSWORD}",
        "IMCP_AUDIT_FILE": "D:\\IncodeMCP\\logs\\imcp-audit.jsonl"
      }
    }
  }
}
```

Значения `${...}` Claude Code подставляет из переменных окружения, поэтому секретов в файле нет.

То же одной командой:

```
claude mcp add incode-1c -- D:\IncodeMCP\proxy\.venv\Scripts\python.exe -m incode_mcp stdio
```

## 3. Проверка

```
D:\IncodeMCP\proxy\.venv\Scripts\python.exe -m incode_mcp check
```

Команда проверяет связь с 1С и выводит конфигурацию, версию и профиль. Затем в Claude Code:
команда `/mcp` показывает сервер `incode-1c`, вопрос «какая конфигурация 1С подключена?»
должен привести к вызову инструмента `get_info`.

## Вариант по сети (streamable HTTP)

Если прокси работает на отдельной машине во внутренней сети:

```
python -m incode_mcp http
claude mcp add --transport http incode-1c http://<адрес прокси>:8765/mcp --header "Authorization: Bearer <токен>"
```

Токен задаётся в `IMCP_HTTP_TOKEN` (не короче 32 символов). Вне одной машины прокси нужно
закрыть HTTPS: шлюз с HTTPS и OAuth описан в плане (срез 9).
