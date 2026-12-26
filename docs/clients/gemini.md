# Подключение Gemini

## Gemini CLI

Работает как Claude Code: программа сама запускает прокси, публичный адрес не нужен.
Прокси должен быть установлен по [install.md](../install.md), шаги 1-3.

Файл `%USERPROFILE%\.gemini\settings.json` (для всех папок) или `.gemini\settings.json` в папке проекта:

```json
{
  "mcpServers": {
    "incode-1c": {
      "command": "C:\\IncodeMCP\\.venv\\Scripts\\python.exe",
      "args": ["-m", "incode_mcp", "stdio", "--env-file", "C:\\IncodeMCP\\my.env"],
      "timeout": 60000
    }
  }
}
```

- В `my.env` должно быть `IMCP_ALLOWED_PROVIDERS=google` (или список, где есть `google`).
- Пароль 1С держите в `my.env`, а не в `env` этого файла. Gemini CLI не передаёт серверам переменные окружения, в имени которых есть
  `PASSWORD`, `TOKEN` или `KEY`, поэтому и через переменные Windows он не дойдёт.
- Имя сервера пишите через дефис: подчёркивание в имени мешает правилам доступа Gemini CLI.
- `trust` не включайте: тогда программа будет спрашивать подтверждение вызовов.

Проверка: в Gemini CLI команда `/mcp` показывает состояние сервера, затем вопрос «Какая конфигурация 1С подключена?».

По сети, если прокси запущен в режиме `http` на другом компьютере:

```json
{ "mcpServers": { "incode-1c": { "httpUrl": "https://proxy.firma.local/mcp", "headers": { "Authorization": "Bearer <токен>" } } } }
```

[Источник](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md), проверен 26.12.2026.

## Приложение Gemini

Свои MCP-серверы Google разрешает только личным аккаунтам из США ([источник](https://support.google.com/gemini/answer/17209137)),
поэтому для клиентов в Кыргызстане это не вариант. Адрес возврата Gemini в [шлюз](../gateway.md) не добавлен.

## Состояние

Проверено 26.12.2026: Gemini CLI 0.74.1 подключается к прокси с такими настройками (`gemini mcp list` отвечает «Connected»).
Вопросы модели не проверялись: нужен вход в аккаунт Google.
