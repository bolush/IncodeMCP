# Подключение Claude Code

Claude Code запускает прокси сам как локальный процесс (транспорт stdio). Публичный адрес не нужен.

## 1. Файл настроек

Создайте личный файл, который не попадает в git и доступен только вам, например `C:\IncodeMCP\my.env`:

```
IMCP_ONEC_URL=https://<веб-сервер>/<публикация>/hs/imcp
IMCP_ONEC_USER=<пользователь 1С для ИИ>
IMCP_ONEC_PASSWORD=<пароль>
IMCP_AUDIT_FILE=C:\IncodeMCP\logs\audit.jsonl
```

Полный список: [.env.example](../../.env.example). Вместо файла можно задать переменные окружения:
если имя есть и там, и там, действует окружение.

## 2. Файл `.mcp.json` в папке, где работает Claude Code

```json
{
  "mcpServers": {
    "incode-1c": {
      "command": "C:\\IncodeMCP\\proxy\\.venv\\Scripts\\python.exe",
      "args": ["-m", "incode_mcp", "stdio", "--env-file", "C:\\IncodeMCP\\my.env"]
    }
  }
}
```

Пароля в этом файле нет, только путь к файлу настроек. При первом открытии папки Claude Code
спросит, доверять ли серверу `incode-1c`: разрешите. Проверено с Claude Code 2.1.358.

## 3. Проверка

```
C:\IncodeMCP\proxy\.venv\Scripts\python.exe -m incode_mcp check --env-file C:\IncodeMCP\my.env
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
закрыть HTTPS (nginx или IIS). Для доступа из интернета этот режим не годится, для него есть [шлюз](../gateway.md).
