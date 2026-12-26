# Лицензии

Состояние на 26.12.2026.

## Сторонний код

Сейчас стороннего кода в репозитории нет. Решения по источникам:

| Источник | Лицензия | Решение |
|---|---|---|
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) | MIT | используем как зависимость прокси |
| [feenlace/mcp-1c](https://github.com/feenlace/mcp-1c) | MIT, Copyright (c) 2026 ИП Манкевич Анастасия Александровна | можно брать фрагменты; при заимствовании сохранять текст лицензии и уведомление об авторстве, записать сюда файл и место |
| [vladimir-kharin/1c_mcp](https://github.com/vladimir-kharin/1c_mcp) | файла LICENSE нет (в README только строка «MIT License») | код не берём до появления файла лицензии или письменного разрешения автора; только идеи |
| [prepod2003/mcp-rsv-data](https://github.com/prepod2003/mcp-rsv-data) и форк IvanVokhmintsev/mcp-vid-data | MIT на мост; расширение закрыто | только идеи |

Правило: код закрытых и платных продуктов не копируем. Каждое заимствование открытого кода записывается в эту таблицу.

Срез 1: код из открытых проектов не копировался. По образцам (mcp-1c и собственный проект заказчика INTRADE KZ)
сверялся только формат файлов XML-выгрузки расширения: состав тегов и порядок свойств.

## Зависимости прокси (Python)

Устанавливаются из PyPI, в репозиторий не копируются. Версии на 26.12.2026, все лицензии разрешают коммерческое использование.

| Пакет | Версия | Лицензия |
|---|---|---|
| mcp, mcp-types (официальный MCP SDK) | 2.4.1 | MIT |
| jsonschema, jsonschema-specifications, referencing, rpds-py, attrs | 4.26.0 и др. | MIT |
| httpx2, httpcore2 | 2.18.2 | BSD-3-Clause |
| pydantic, pydantic_core, annotated-types, typing-inspection | 2.14.4 и др. | MIT |
| starlette, uvicorn, sse-starlette, click, idna, pycparser | 1.11.2, 0.58.0 и др. | BSD-3-Clause |
| anyio, h11, PyJWT, truststore | 4.16.0 и др. | MIT |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause |
| opentelemetry-api, python-multipart | 1.46.2, 0.0.37 | Apache-2.0 |
| cffi | 2.1.1 | MIT-0 |
| anthropic (официальный SDK Claude, нужен боту и команде ask) | 2.25.0 | Apache-2.0 |
| openpyxl, et-xmlfile (файлы Excel) | 3.1.5, 2.0.0 | MIT |
| jiter, docstring-parser, sniffio | 0.21.0, 0.18.0, 1.3.1 | MIT |
| pywin32 | 312 | PSF |
| typing_extensions | 4.16.0 | PSF-2.0 |

Только для тестов: pytest, pytest-asyncio.

## Лицензирование 1С

- Технически вызов HTTP-сервиса клиентскую лицензию не занимает; в клиент-серверном варианте нужна серверная лицензия.
- Юридически: [ответы фирмы «1С» по лицензированию](https://v8.1c.ru/predpriyatie/questions_licence.htm), вопрос IX.3-59: каждое рабочее место, с которого идёт доступ к данным базы, должно быть обеспечено клиентской лицензией. Вопрос IX.1-57: средства, уменьшающие число прямых подключений, числа требуемых лицензий не уменьшают.
- Открыто: письменный ответ дистрибьютора о лицензиях для пользователей Telegram-бота и ИИ-клиентов.
- Базовые версии: расширения и интернет-сервисы не поддерживаются.
