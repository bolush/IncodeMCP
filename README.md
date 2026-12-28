# Incode MCP для 1С

MCP-сервер, через который разные ИИ (Claude, ChatGPT, Gemini, DeepSeek, локальные модели) безопасно работают с базами 1С:Предприятие 8.3, и Telegram-бот для сотрудников клиента. Версия 1: только чтение.

## Состояние

| Срез | Что | Статус |
|---|---|---|
| 0 | Исследование и архитектура | сделан 25.12.2026, отчёт: [docs/slice0.md](docs/slice0.md) |
| 1 | Каркас: расширение, HTTP-сервис, прокси, `get_info`, подключение Claude Code | сделан 26.12.2026: установлен на стенде (БП КР ред. 3, 3.6.3.37), Claude Code подключён |
| 2 | `list_objects`, `describe_object` | сделан 26.12.2026, проверен на TEST_NUR |
| 3 | `run_query`: права, РАЗРЕШЕННЫЕ, лимиты строк и времени, лимит вызовов | сделан 26.12.2026, проверен на TEST_NUR |
| 4 | `find`, `get_object`, `balances` | сделан 26.12.2026, обороты сверены с проводками TEST_NUR |
| 5 | Закрытые данные, обезличивание, журнал | сделан 26.12.2026, 32 способа обхода проверены на TEST_NUR |
| 6 | Профиль БП КР ред. 3: пять готовых отчётов | сделан 26.12.2026, отчёты сверены с регистром; профиль УТ ред. 11 добавлен в срезе 10; Розница: [нет базы](docs/profiles.md) |
| 7 | Второй вход: function calling и OpenAPI, модели Claude, DeepSeek, локальные, список разрешённых провайдеров | сделан 26.12.2026 на имитации моделей, [описание](docs/clients/function-calling.md); живая проверка ждёт ключей |
| 8 | Telegram-бот, вход с правами сотрудника | сделан 26.12.2026: 1С живая, Telegram на имитации, [инструкция](docs/clients/telegram.md); живой запуск ждёт токен |
| 9 | Шлюз для клиентов с публичным адресом: OAuth 2.1, коды подключения, список адресов | сделан 26.12.2026 и проверен локально, [описание](docs/gateway.md); для Claude и ChatGPT нужен домен |
| 10 | Установка у клиента, совместимость, 20 вопросов, выпуск 1.0.0 | сделан 26.12.2026: [установка](docs/install.md), [совместимость](docs/compatibility.md), [вопросы](docs/questions.md): верно 40 из 40 на двух моделях |

После 1.0.0:

| Что | Статус |
|---|---|
| Telegram-бот владельца: Claude Code по подписке вместо API, несколько баз | сделан 28.12.2026 на TEST_NUR, [инструкция](docs/telegram-owner.md); живой запуск ждёт токен |

## Схема

ИИ-клиент или Telegram-бот -> прокси (Python, протокол MCP) -> HTTPS -> HTTP-сервис расширения 1С -> сервер 1С -> СУБД.
В СУБД напрямую не ходим. Наглядная схема: [docs/schema.html](docs/schema.html).

## Папки

- `ext` - расширение 1С `IncodeMCP`: `ext/src` (выгрузка в файлы XML), `ext/build.ps1` (сборка и установка пакетным режимом конфигуратора), `ext/install.ps1` (установка готового `.cfe` и тестовых пользователей прямо на сервере клиента, откат `-Undo`), `ext/publish` (примеры `default.vrd` и Apache, скрипт для IIS), `ext/IncodeMCP.cfe` (готовое расширение).
- `proxy` - прокси на Python: протокол MCP (официальный SDK), ядро инструментов, клиент HTTP-сервиса 1С.
- `profiles` - профили конфигураций, описание: [docs/profiles.md](docs/profiles.md).
- `tests` - автотесты прокси; тесты на живой базе включаются переменными `IMCP_IT_*`.
- `docs` - [установка у клиента](docs/install.md), [совместимость](docs/compatibility.md), [приёмочные вопросы](docs/questions.md), отчёты, [безопасность](docs/security.md), [ограничения](docs/limits.md), [лицензии](docs/licenses.md), подключение клиентов; `docs/research` - исследование со ссылками.
- `tools` - проверка базы после установки (`base_check.py`), приёмочные вопросы (`questions.py`), сборка архива для клиента (`make_release.py`), скрипты стенда.
- `bot` - два Telegram-бота на общем ядре из `proxy`: для сотрудников клиента и для владельца (команды `owner*`, запуск через `tools/telegram.cmd`).

## Разработка

```
cd proxy
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
cd ..
proxy\.venv\Scripts\python.exe -m pytest
```

Проверка исходников расширения на пустой файловой базе (сервер 1С не участвует, папка `stand` в git не попадает):

```
powershell -NoProfile -ExecutionPolicy Bypass -File ext\build.ps1 -Action create -File D:\IncodeMCP\stand\empty
powershell -NoProfile -ExecutionPolicy Bypass -File ext\build.ps1 -Action load   -File D:\IncodeMCP\stand\empty
powershell -NoProfile -ExecutionPolicy Bypass -File ext\build.ps1 -Action check  -File D:\IncodeMCP\stand\empty
powershell -NoProfile -ExecutionPolicy Bypass -File ext\build.ps1 -Action dump   -File D:\IncodeMCP\stand\empty
```

Запуск прокси: `python -m incode_mcp stdio | http | check | ask "вопрос"`, настройки в переменных окружения, см. [.env.example](.env.example).
Шлюз: `python -m incode_mcp.gateway run | code | list | revoke | check`, см. [docs/gateway.md](docs/gateway.md).
Подключение Claude Code: [docs/clients/claude-code.md](docs/clients/claude-code.md).

## Стенд: HTTPS в IIS этого ПК

`tools/stand_iis.cmd` создаёт отдельный сайт `https://127.0.0.1:8443/imcp` со своим пулом и сертификатом (нужны права администратора), `tools/stand_iis_undo.cmd` всё убирает. Настройки и пароли стенда лежат в `.env.stand` (в git не попадает).

```
proxy\.venv\Scripts\python.exe -m incode_mcp check --env-file .env.stand
```

## Служебные скрипты

Эти два только читают, ничего не меняют. `tools/stand_users.py` и `ext/build.ps1` (действия load, update, delete) меняют базу: только с разрешения владельца.

```
python tools/env_check.py <сервер> <база> <пользователь> [файл.json]
```
Конфигурация, версия, режим совместимости, роли и права пользователя, расширения. Пароль берётся из переменной окружения `ONEC_PWD`.

```
powershell -NoProfile -ExecutionPolicy Bypass -File tools\check-webserver.ps1 -Base <база>
```
Запускается на сервере 1С: IIS или Apache, порты, модули веб-расширения 1С, число публикаций. Содержимое `default.vrd` не выводится.

## Правила

- Пароли, ключи и токены: только переменные окружения и файл-пример, не в коде и не в git.
- Реальные персональные данные из баз не сохраняются в репозиторий. В тестах и примерах только вымышленные данные.
- Заимствования открытого кода записываются в [docs/licenses.md](docs/licenses.md).
