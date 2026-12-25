Примечание: страницы modelcontextprotocol.io и claude.com/docs содержат служебный блок для автоматических агентов (совет ходить через их поисковый адрес). Это текст сайтов, я его не выполнял и читал страницы напрямую.

Все сведения сняты с официальных страниц 25.12.2026. Главное для проекта: актуальная спецификация MCP уже 2026-07-28 (без сессий и без рукопожатия `initialize`), поэтому серверу нужны обе эпохи протокола на одном адресе.

## Сводная таблица

| Клиент | MCP | Транспорты | Авторизация | Тариф | Публичный HTTPS |
|---|---|---|---|---|---|
| Claude Code | да | stdio, http, sse (устарел), ws | OAuth (CIMD, DCR, свой client id), заголовки, headersHelper | не указан | требование не указано |
| Claude: claude.ai, Desktop, мобильные, Cowork (custom connector) | да | Streamable HTTP; HTTP+SSE пока поддержан | OAuth, статический заголовок, без авторизации | Free (1 коннектор), Pro, Max, Ultra, Team, Enterprise | да, порт 443; иначе MCP tunnel (Enterprise) |
| Claude Desktop, локально | да | stdio (`claude_desktop_config.json`, расширения .mcpb) | переменные окружения | не указан | нет |
| Claude API (MCP connector, beta) | частично: только tools | Streamable HTTP, SSE | `authorization_token` | API | да |
| ChatGPT (custom MCP server) | да | "SSE and streaming HTTP" | OAuth, без авторизации, смешанный; API-ключи не поддержаны | Business, Enterprise/Edu, только веб | да, либо Secure MCP Tunnel |
| OpenAI Responses API | да | Streamable HTTP, HTTP/SSE | поле `authorization` | API | да, либо `tunnel_id` |
| Gemini CLI | да | stdio, SSE, Streamable HTTP | заголовки, OAuth (обнаружение + DCR), Google-учётки | не указан | нет |
| Gemini, приложение (custom apps) | да, с ограничениями | не указано | DCR или ручной ввод учётных данных | не указан; 18+, США, личный аккаунт | не указано |
| Gemini Enterprise | да (Pre-GA) | только StreamableHTTP | OAuth 2.0 или без авторизации | Business edition; MCP apps по allowlist | да |
| Gemini API (Interactions) | да | только Streamable HTTP | `headers` | API | не указано |
| DeepSeek API | нет | - | - | - | - |
| LM Studio | да | локальные (command) и удалённые (url) | заголовки | - | нет |
| Open WebUI | да | только Streamable HTTP; stdio и SSE через mcpo | None, Bearer, Session, OAuth, OAuth 2.1 | - | нет |
| Ollama | своего клиента в документации нет | - | - | - | - |

## 1. Спецификация MCP

- **Версия.** Текущая: 2026-07-28. Предыдущие: 2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05. https://modelcontextprotocol.io/specification/versioning
- **Даты релизов.** Стабильный 2026-07-28 вышел 28.07.2026, RC был 29.05.2026. https://github.com/modelcontextprotocol/modelcontextprotocol/releases
- **Изменения 2026-07-28** (https://modelcontextprotocol.io/specification/2026-07-28/changelog):
  - Убраны сессии и заголовок `Mcp-Session-Id`, убрано рукопожатие `initialize`; версия и возможности клиента идут в `_meta` каждого запроса.
  - Обязателен метод `server/discover`.
  - GET-поток и `resources/subscribe` заменены на `subscriptions/listen`; убраны `ping`, `logging/setLevel` и возобновление SSE.
  - Запросы от сервера к клиенту заменены схемой MRTR (`resultType: "input_required"`); поле `resultType` обязательно.
  - Обязательны заголовки `MCP-Protocol-Version`, `Mcp-Method`, `Mcp-Name`.
  - `inputSchema` допускает любые ключевые слова JSON Schema 2020-12.
  - Tasks вынесены в расширение.
  - Устаревшими объявлены Roots, Sampling, Logging и DCR.
- **Изменения 2025-11-25** (https://modelcontextprotocol.io/specification/2025-11-25/changelog):
  - Обнаружение через OpenID Connect Discovery.
  - CIMD как рекомендуемая регистрация клиента.
  - Дозапрос scope через `WWW-Authenticate`.
  - URL-режим elicitation, вызов инструментов в sampling, экспериментальные tasks, иконки.
  - JSON Schema 2020-12 как диалект по умолчанию; 403 при неверном `Origin`.
- **Транспорты.** Стандартных два: stdio и Streamable HTTP; свои транспорты допустимы. https://modelcontextprotocol.io/specification/2026-07-28/basic/transports
- **Streamable HTTP.** Одна точка, только POST; ответ JSON или SSE-поток запроса; сервер MUST проверять `Origin`. Сервер только новой версии на GET и DELETE отвечает 405. https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http
- **Старый HTTP+SSE.** Устарел с 2025-03-26, статус Deprecated. Самое раннее удаление: "Three months after SEP-2596 reaches Final". https://modelcontextprotocol.io/specification/2026-07-28/deprecated
- **Совместимость.** Старый клиент с сервером только новой эпохи не работает. Сервер MAY поддерживать обе эпохи на одной точке. https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning
- **Авторизация** (https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization):
  - "Authorization is OPTIONAL". Для HTTP реализации SHOULD следовать спецификации; для stdio SHOULD NOT, учётные данные берутся из окружения.
  - Основа: OAuth 2.1 (draft-13).
  - Сервер MUST реализовать Protected Resource Metadata (RFC 9728).
  - Сервер авторизации MUST давать RFC 8414 или OIDC Discovery.
  - Клиент MUST слать `resource` (RFC 8707).
  - Токен только в `Authorization: Bearer`, не в строке запроса.
  - Сервер MUST проверять, что токен выпущен для него, и MUST NOT принимать другие токены.
- **Регистрация клиента.** Порядок: предрегистрация, затем CIMD (SHOULD), затем DCR (MAY, устарел с 2026-07-28), затем ручной ввод. https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration
- **Статический токен.** Спецификация его не описывает и прямо не запрещает: авторизация необязательна, а для HTTP стоит SHOULD. Явной фразы о допустимости API-ключей нет; это мой вывод из текста.

## 2. Официальные SDK

- **Языки.** Tier 1: TypeScript, Python, C#, Go, Rust, Ruby, Swift. Tier 2: Java. Tier 3: PHP, Kotlin. https://modelcontextprotocol.io/docs/sdk
- **Python SDK.**
  - Лицензия MIT, Python 3.11+, "v2 supports the 2026-07-28 protocol version". https://github.com/modelcontextprotocol/python-sdk
  - Последний релиз v2.4.1 (21 декабря, год на странице не показан); ветка 1.x только сопровождается (v1.30.0). https://github.com/modelcontextprotocol/python-sdk/releases
  - Обе эпохи на одной точке Streamable HTTP: "Both eras are always on"; старая до 2025-11-25. https://py.sdk.modelcontextprotocol.io/run/legacy-clients/
  - OAuth на сервере: только роль resource server (`TokenVerifier` + `AuthSettings`), метаданные RFC 9728 отдаются автоматически, встроенный сервер авторизации не рекомендован. В примере верификатор сверяет токен со словарём известных токенов. https://py.sdk.modelcontextprotocol.io/run/authorization/
- **TypeScript SDK.**
  - Лицензия: "Apache License 2.0 for new contributions, with existing code under MIT". v2 реализует 2026-07-28; пакеты `@modelcontextprotocol/server` и `/client`. https://github.com/modelcontextprotocol/typescript-sdk
  - Последний релиз v2.6.0 (17 декабря); ветка v1 (`@modelcontextprotocol/sdk`): 1.32.3. https://github.com/modelcontextprotocol/typescript-sdk/releases
  - v1: "implements the MCP spec up to 2025-11-25", "Support for the 2026-07-28 spec is not planned for v1.x". https://ts.sdk.modelcontextprotocol.io/
  - v2 по умолчанию обслуживает старые ревизии (2024-10-07 до 2025-11-25) на той же точке. https://ts.sdk.modelcontextprotocol.io/v2/protocol-versions.html
  - OAuth на сервере: `requireBearerAuth`, своя функция `verifyAccessToken`, `mcpAuthMetadataRouter`; сервер авторизации из v1 заморожен в `server-legacy/auth`. https://ts.sdk.modelcontextprotocol.io/v2/serving/authorization.html

## 3. Claude

- **Claude Code** (https://code.claude.com/docs/en/mcp):
  - Транспорты: stdio, `http` (рекомендован для удалённых), `sse` ("deprecated"), ws только через конфиг.
  - Команда: `claude mcp add --transport http <имя> <url> --header "Authorization: Bearer ..."`.
  - `.mcp.json` поддерживает `${VAR}` в `url` и `headers`.
  - OAuth: через `/mcp` или `claude mcp login`; флаги `--client-id`, `--client-secret`, `--callback-port`; CIMD определяется автоматически.
  - `headersHelper` генерирует заголовки при подключении.
  - Если заголовок `Authorization` отвергнут, отката на OAuth нет.
  - Клиент поддерживает ревизию 2026-07-28 и более ранние.
- **Custom connector: где и кому.** Free (один коннектор), Pro, Max, Ultra, Team, Enterprise; в Team и Enterprise добавляет Owner. https://claude.com/docs/connectors/custom/remote-mcp
- **Сеть.** Claude подключается из инфраструктуры Anthropic; сервер должен быть доступен из интернета на порту 443. Частная сеть: MCP tunnel (Enterprise; на Claude Platform research preview). https://platform.claude.com/docs/en/agents-and-tools/mcp-tunnels/overview
- **Адреса запросов.** Исходящие диапазоны 160.79.104.0/21 и 153.61.208.0/20; коннекторы идут с 160.79.104.0/21 или 153.61.216.0/21. https://platform.claude.com/docs/en/api/ip-addresses
- **Транспорт и возможности** (https://claude.com/docs/connectors/building):
  - Streamable HTTP; HTTP+SSE поддержан, но выводится.
  - Поддержаны tools, prompts, resources; нет sampling и подписок на ресурсы.
  - Лимиты: около 150 000 символов результата и 240 секунд на вызов.
- **Авторизация** (https://claude.com/docs/connectors/building/authentication):
  - OAuth с CIMD или DCR, либо свой client id.
  - Статический заголовок (`authorization`, `x-api-key`, `x-auth-token`) на всех тарифах.
  - Без авторизации.
  - Callback: `https://claude.ai/api/mcp/auth_callback`.
  - Вход запускает только ответ 401.
  - `client_credentials` не поддержан.
- **Версия протокола.** Claude спрашивает `server/discover`, иначе идёт через `initialize`; рекомендация: "keep serving older versions from the same endpoint". https://claude.com/docs/connectors/building/elicitation
- **Desktop локально.** `claude_desktop_config.json` с `command` и `args`. https://modelcontextprotocol.io/docs/develop/connect-local-servers
- **Claude API.** Beta-заголовок `mcp-client-2026-11-21`; только вызовы инструментов; сервер "must be publicly exposed through HTTP"; токен в `authorization_token`. https://platform.claude.com/docs/en/agents-and-tools/mcp-connector

## 4. ChatGPT и OpenAI API

- **Как добавить.** chatgpt.com/plugins, плюс, "Add custom MCP server", "Create as a plugin". Developer Mode включать не нужно.
- **Тарифы.** "ChatGPT Business and Enterprise/Edu customers on ChatGPT web", с мобильного нельзя. В Business создают только админы и владельцы; в Enterprise/Edu ещё участники по RBAC. Оба пункта: https://help.openai.com/en/articles/12584461-connecting-custom-mcp-servers-in-chatgpt
- **Протоколы, запись, инструменты** (https://developers.openai.com/api/docs/guides/developer-mode):
  - "Supported MCP protocols: SSE and streaming HTTP".
  - Авторизация: OAuth, без авторизации, смешанная.
  - "Write actions by default require confirmation"; инструмент без `readOnlyHint` считается записью.
  - "Custom MCP servers do not require search/fetch tools".
- **search и fetch.** Их следует реализовать для deep research и company knowledge. https://developers.openai.com/api/docs/mcp
- **Адрес.** Публичный HTTPS, обычно `/mcp`, либо Secure MCP Tunnel. https://developers.openai.com/apps-sdk/deploy/connect-chatgpt
- **Туннель.** Исходящее соединение, программа `tunnel-client`; лимиты 600 запросов в минуту, 10 MiB, 120 секунд. https://developers.openai.com/api/docs/guides/secure-mcp-tunnels
- **OAuth.** OAuth 2.1 по спецификации MCP, PKCE S256, CIMD предпочтителен, DCR поддержан. Статические API-ключи и `client_credentials` не поддержаны. https://developers.openai.com/apps-sdk/build/auth
- **Responses API.** Инструмент `type: "mcp"`: `server_url`, `server_label`, `allowed_tools`, `require_approval` (по умолчанию с подтверждением), `authorization` (не хранится), `tunnel_id`. Транспорты: Streamable HTTP или HTTP/SSE. В Chat Completions его нет. https://developers.openai.com/api/docs/guides/tools-connectors-mcp

## 5. Gemini

- **Gemini CLI** (https://raw.githubusercontent.com/google-gemini/gemini-cli/main/docs/tools/mcp-server.md):
  - `mcpServers` в `settings.json`: `command` (stdio), `url` (SSE), `httpUrl` (Streamable HTTP), `headers`, `env`.
  - Команда: `gemini mcp add --transport stdio|sse|http`.
  - OAuth: обнаружение по 401 и DCR, команда `/mcp auth`.
  - Из схем удаляются `$schema` и `additionalProperties`; имена длиннее 63 символов обрезаются.
- **Приложение Gemini.** Custom apps по URL MCP-сервера: 18+, США, личный аккаунт, включённая история. Добавлять можно только в вебе, после этого работает и в мобильном. Запись требует ручного подтверждения. https://support.google.com/gemini/answer/17209137
- **Gemini Enterprise.** Свой MCP-сервер: только StreamableHTTP, публичный HTTPS, OAuth 2.0 или без авторизации, статус Pre-GA. https://support.google.com/g/answer/17106276
- **Gemini API.** Документация переехала на aistudio.google.com/docs.
  - Interactions API: инструмент `mcp_server` с полями `name`, `url`, `headers`, `allowed_tools`. "Remote MCP only works with Streamable HTTP servers", SSE не поддержан.
  - SDK: "The Gemini SDKs have built-in support for the MCP".
  - Источник: https://aistudio.google.com/docs/function-calling

## 6. DeepSeek

- **MCP в API нет.** В Responses API тип `mcp` игнорируется. https://api-docs.deepseek.com/guides/responses_api
- **Формат Anthropic.** `mcp_servers` игнорируется, блоки `mcp_tool_use` не поддержаны. https://api-docs.deepseek.com/guides/anthropic_api
- **Модели.** `deepseek-flash` (V4.1-Flash-1214) и `deepseek-v4-pro`, обе с Tool Calls. https://api-docs.deepseek.com/quick_start/pricing
- **Старые имена.** `deepseek-chat` и `deepseek-reasoner` отключены с 24.07.2026. https://api-docs.deepseek.com/updates
- **Вызов функций.** Формат совместим с OpenAI: `tools` с `type: "function"`. Имя: a-z, A-Z, 0-9, `_`, `-`, до 128 символов. `tool_choice` `required` в режиме thinking даёт 400. https://api-docs.deepseek.com/api/create-chat-completion
- **Strict (Beta).** Включается через `base_url` `https://api.deepseek.com/beta` и `strict: true`; все свойства в `required`, `additionalProperties: false`. https://api-docs.deepseek.com/guides/tool_calls

## 7. Локальные модели

- **LM Studio.** MCP Host с версии 0.3.17, файл `mcp.json` в нотации Cursor, удалённые серверы по `url` с заголовками. https://lmstudio.ai/docs/app/mcp
- **LM Studio API.** MCP через `/api/v1/chat` с версии 0.4.0. https://lmstudio.ai/docs/developer/core/mcp
- **Open WebUI.** Нативно только Streamable HTTP; stdio и SSE через прокси mcpo (MCP в OpenAPI). https://docs.openwebui.com/features/tools/mcp/
- **Ollama.** В оглавлении документации страницы про MCP нет; инструменты исполняет приложение. https://docs.ollama.com/capabilities/tool-calling
- **Jan.** "Jan is an MCP host"; нужна модель с поддержкой tools. https://docs.jan.ai/desktop/mcp

## 8. Ограничения JSON Schema

- **MCP.** `inputSchema` MUST быть валидным объектом JSON Schema. https://modelcontextprotocol.io/specification/2026-07-28/server/tools
- **OpenAI strict** (https://developers.openai.com/api/docs/guides/structured-outputs):
  - Корень: объект, не `anyOf`.
  - Все поля в `required`, `additionalProperties: false`.
  - Нет `allOf`, `not`, `if/then/else`, `dependentRequired`.
  - До 10 уровней вложенности.
- **OpenAI по умолчанию.** Responses пытается привести схему к strict, Chat Completions не strict. https://developers.openai.com/api/docs/guides/function-calling
- **Claude strict** (https://platform.claude.com/docs/en/build-with-claude/structured-outputs/schema-rules):
  - Нет рекурсии, `oneOf`, `not`, числовых ограничений.
  - `minItems` только 0 или 1.
  - `nullable` и `x-*` дают ошибку 400.
  - `minLength` и `maxLength` принимаются, но не проверяются.
- **Gemini.** `parameters` описывается объектом `Schema` (формат OpenAPI 3.0): `type`, `enum`, `items`, `properties`, `required`, `nullable`, `anyOf`, min/max; `$ref`, `oneOf`, `allOf`, `not` в списке полей нет. Есть альтернатива `parametersJsonSchema`. https://aistudio.google.com/api-reference/caching
- **Gemini, верхний уровень.** Только объект; соседние ветки `anyOf` и `oneOf` игнорируются; рекомендовано 10-20 активных инструментов. https://aistudio.google.com/docs/function-calling
- **DeepSeek strict.** Типы: object, string, number, integer, boolean, array, enum, anyOf, `$ref`. Нет `minLength`, `maxLength`, `minItems`, `maxItems`. https://api-docs.deepseek.com/guides/tool_calls

Вывод (мой, из сопоставления, не из одного источника):
- Корень `type: object` с `properties`, все поля в `required`, `additionalProperties: false`.
- Типы: string, integer, number, boolean, enum из строк, массивы примитивов или плоских объектов.
- Не использовать `oneOf`, `allOf`, `not`, `if/then/else`, `$ref` и рекурсию, `nullable`, `x-*`; ограничения длины и диапазона проверять на сервере.
- Имена инструментов: a-z, A-Z, 0-9, `_`, `-`, до 63 символов.

## Не подтверждено

- ChatGPT: доступность своих MCP-серверов на Free, Go, Plus, Pro; поддерживаемая версия протокола; лимиты на число инструментов и размер ответа.
- OpenAI Responses API: поле `headers` (в руководстве описано только `authorization`).
- Приложение Gemini: тариф, транспорты, требование HTTPS, доступность вне США.
- Gemini CLI: поддержка ревизии 2026-07-28.
- Gemini SDK: статус experimental и ограничение "только tools" для MCP.
- DeepSeek: MCP-клиент в приложении; максимальное число инструментов.
- Open WebUI: версия с нативным MCP (v0.6.31 видна только в поисковой выдаче).
- LM Studio: точные транспорты и OAuth для удалённых серверов.
- Claude Code: что прямые подключения идут с машины пользователя, прямо не написано.
- Дата перехода SEP-2596 в Final, то есть срок удаления HTTP+SSE.
- Лицензии SDK, кроме Python и TypeScript; год в датах релизов SDK.
- Даты обновления страниц поддержки: видно только "Updated this week" и "8 days ago".