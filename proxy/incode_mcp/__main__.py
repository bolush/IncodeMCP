"""Запуск прокси.

    python -m incode_mcp stdio   локальный клиент (Claude Code, Gemini CLI), по умолчанию
    python -m incode_mcp http    streamable HTTP (адрес /mcp) и REST для function calling (/v1/tools, /openapi.json)
    python -m incode_mcp ask "вопрос"   вопрос модели из настроек IMCP_AI_*: проверка модели и инструментов
    python -m incode_mcp check   проверка связи с 1С и настроек

Настройки берутся из переменных окружения, см. .env.example. Ключ --env-file ПУТЬ добавляет настройки
из файла; если имя задано и в файле, и в окружении, действует окружение.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from typing import Any

from .audit import AuditLog
from .config import ConfigError, Settings, read_env_file
from .core import Caller, Core, ToolError
from .onec_client import OnecClient, OnecError
from .passthrough import TokenSigner
from .profiles import Profiles


def build_core(settings: Settings, signer: TokenSigner | None = None) -> tuple[Core, OnecClient]:
    onec = OnecClient(settings, signer=signer)
    core = Core(settings, onec, Profiles.load(settings.profiles_dir), AuditLog(settings.audit_file))
    return core, onec


async def run_stdio(settings: Settings) -> int:
    from mcp import stdio_server

    from .mcp_server import build_server

    core, onec = build_core(settings)
    server = build_server(core, "mcp-stdio")
    try:
        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream, server.create_initialization_options())
    finally:
        await onec.aclose()
    return 0


def build_http_app(core: Core, settings: Settings) -> Any:
    """Одно приложение на оба входа: MCP и function calling."""
    from .functions_api import functions_routes
    from .mcp_server import build_server

    app = build_server(core, "mcp-http").streamable_http_app(host=settings.http_host)
    app.router.routes.extend(functions_routes(core))
    return app


async def run_ask(settings: Settings, question: str) -> int:
    from .assistant import Dialog
    from .llm import ModelError, build_model

    core, onec = build_core(settings)
    try:
        model = build_model(settings)
        caller = Caller(entry="ask", client="incode-mcp ask", model=model.name, provider=model.provider)
        try:
            answer = await Dialog(core, model, caller).ask(question)
        finally:
            await model.aclose()
    except (ModelError, ToolError) as exc:
        print(f"Не получилось [{exc.code}]: {exc.message}")
        return 1
    finally:
        await onec.aclose()
    print(answer.text)
    print(f"\n(инструменты: {', '.join(answer.tools) or 'не вызывались'}; ошибок: {answer.errors})")
    return 0


def run_http(settings: Settings) -> int:
    import uvicorn

    from .http_auth import BearerTokenMiddleware

    if not settings.http_token:
        print("Ошибка настроек: для режима http нужен IMCP_HTTP_TOKEN (не короче 32 символов)", file=sys.stderr)
        return 2
    core, _onec = build_core(settings)
    app = BearerTokenMiddleware(build_http_app(core, settings), settings.http_token)
    uvicorn.run(app, host=settings.http_host, port=settings.http_port, log_level="warning")
    return 0


async def run_check(settings: Settings) -> int:
    core, onec = build_core(settings)
    try:
        await onec.ping()
        info = await core.call_tool("get_info", {}, Caller(entry="check", client="incode-mcp check"))
    except (OnecError, ToolError) as exc:
        print(f"Проверка не прошла [{exc.code}]: {exc.message}")
        return 1
    finally:
        await onec.aclose()
    configuration = info["configuration"]
    print("Связь с 1С есть.")
    print(f"Конфигурация: {configuration['synonym']} ({configuration['name']}), версия {configuration['version']}")
    print(f"Платформа: {info['platform_version']}, режим совместимости: {info['compatibility_mode']}")
    print(f"Профиль: {info['profile']['id']}")
    print(f"Расширение: {info['product']['extension_version']}, прокси: {info['product']['proxy_version']}")
    print("Обезличивание: " + ("включено" if settings.anonymize else "ВЫКЛЮЧЕНО"))
    allowed = ", ".join(sorted(settings.allowed_providers))
    print("Разрешённые ИИ-провайдеры: " + (allowed or "ограничения нет, задайте IMCP_ALLOWED_PROVIDERS"))
    if info["access"]["user_is_admin"]:
        print("Внимание: у пользователя 1С есть право «Администрирование». Для ИИ нужен пользователь только с чтением.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="incode-mcp", description="Incode MCP для 1С: прокси для ИИ-клиентов")
    parser.add_argument("mode", nargs="?", default="stdio", choices=["stdio", "http", "check", "ask"])
    parser.add_argument("question", nargs="?", default="", help="вопрос для режима ask")
    parser.add_argument("--env-file", help="файл настроек вида ИМЯ=значение, не должен попадать в git")
    args = parser.parse_args(argv)

    # В режиме stdio стандартный вывод занят протоколом: журнал работы идёт только в stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    for stream in (sys.stdout, sys.stderr):
        if args.mode != "stdio" or stream is sys.stderr:
            try:
                stream.reconfigure(encoding="utf-8")
            except (AttributeError, ValueError):
                pass

    try:
        file_values = read_env_file(args.env_file) if args.env_file else {}
        return start(args.mode, args.question, Settings.from_env({**file_values, **os.environ}))
    except ConfigError as exc:
        print(f"Ошибка настроек: {exc}", file=sys.stderr)
        return 2


def start(mode: str, question: str, settings: Settings) -> int:
    if mode == "http":
        return run_http(settings)
    if mode == "check":
        return asyncio.run(run_check(settings))
    if mode == "ask":
        if not question.strip():
            print('Напишите вопрос: python -m incode_mcp ask "Сколько денег в кассе?"', file=sys.stderr)
            return 2
        return asyncio.run(run_ask(settings, question))
    return asyncio.run(run_stdio(settings))


if __name__ == "__main__":
    sys.exit(main())
