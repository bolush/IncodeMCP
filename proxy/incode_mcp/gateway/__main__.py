"""Команды шлюза.

    python -m incode_mcp.gateway run                      запуск шлюза
    python -m incode_mcp.gateway code --account "Имя"     код подключения для человека, действует 15 минут
    python -m incode_mcp.gateway list                     кто подключён
    python -m incode_mcp.gateway revoke --account "Имя"   закрыть подключения (--all: все)
    python -m incode_mcp.gateway check                    проверка настроек и связи с 1С

Ключ --env-file ПУТЬ добавляет настройки из файла. Описание: docs/gateway.md.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from datetime import datetime

from ..__main__ import build_core
from ..audit import AuditLog
from ..config import ConfigError, Settings, read_env_file
from ..core import Caller, ToolError
from ..passthrough import SigningKeyError, TokenSigner
from .settings import GatewaySettings
from .store import CODE_TTL, Store


def run(main: Settings, settings: GatewaySettings, store: Store, signer: TokenSigner | None) -> int:
    import uvicorn

    from .app import build_gateway_app

    core, _onec = build_core(main, signer)
    app = build_gateway_app(core, settings, store, AuditLog(main.audit_file))
    print(f"Шлюз слушает {settings.host}:{settings.port}, адрес для клиентов: {settings.resource_url}")
    # Адрес отправителя определяет Guard, поэтому разбор заголовков в uvicorn выключен.
    uvicorn.run(
        app, host=settings.host, port=settings.port, log_level="warning", proxy_headers=False, server_header=False,
        limit_concurrency=200,
    )
    return 0


async def check_onec(main: Settings, signer: TokenSigner | None, onec_user: str = "") -> str:
    """Пустая строка, если 1С отвечает (для сотрудника: с его правами). Иначе текст ошибки."""
    core, onec = build_core(main, signer)
    try:
        await core.call_tool("get_info", {}, Caller(entry="check", client="incode-mcp gateway", onec_user=onec_user))
    except ToolError as exc:
        return f"[{exc.code}] {exc.message}"
    finally:
        await onec.aclose()
    return ""


def issue_code(main: Settings, store: Store, signer: TokenSigner | None, account: str, onec_user: str) -> int:
    problem = asyncio.run(check_onec(main, signer, onec_user))
    if problem:
        print(f"Код не выдан, 1С не ответила: {problem}", file=sys.stderr)
        return 1
    code = store.issue_code(account, onec_user)
    AuditLog(main.audit_file).event("gateway", "code_issued", user=account, onec_user=onec_user)
    print(f"Код подключения: {code}")
    print(f"Действует {CODE_TTL // 60} минут, один раз. Права: " + (f"сотрудник «{onec_user}»" if onec_user else "служебный пользователь"))
    print("Передайте код только тому, кто сам начал подключение.")
    return 0


def show_grants(store: Store) -> int:
    grants = store.grants()
    if not grants:
        print("Подключений нет.")
    for row in grants:
        client = json.loads(row["client_data"] or "{}").get("client_name", "") or "без названия"
        used = _date(row["last_used"]) if row["last_used"] else "ещё не было"
        if row["revoked"]:
            state = "закрыто: " + row["revoked"]
        elif row["expires"] < store.clock():
            state = "истекло"
        else:
            state = "действует до " + _date(row["expires"])
        rights = row["onec_user"] or "служебный пользователь"
        print(f"{row['account']} | {client} ({row['provider']}) | права: {rights} | последний вызов: {used} | {state}")
    return 0


def _date(value: float) -> str:
    return datetime.fromtimestamp(value).strftime("%d.%m.%Y %H:%M")


def main(argv: list[str] | None = None) -> int:
    try:
        return execute(argv)
    except SigningKeyError as exc:
        print(f"Ошибка настроек: IMCP_ONEC_TOKEN_KEY_FILE: {exc}", file=sys.stderr)
    except ConfigError as exc:
        print(f"Ошибка настроек: {exc}", file=sys.stderr)
    return 2


def execute(argv: list[str] | None) -> int:
    parser = argparse.ArgumentParser(prog="python -m incode_mcp.gateway", description="Шлюз Incode MCP для клиентов с публичным адресом")
    parser.add_argument("--env-file", help="файл настроек вида ИМЯ=значение, не должен попадать в git")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="запуск шлюза")
    code = commands.add_parser("code", help="код подключения для человека")
    code.add_argument("--account", required=True, help="как назвать подключение: имя или должность")
    code.add_argument("--onec-user", default="", help="работать с правами этого пользователя 1С (режим проброса)")
    commands.add_parser("list", help="кто подключён")
    revoke = commands.add_parser("revoke", help="закрыть подключения")
    target = revoke.add_mutually_exclusive_group(required=True)
    target.add_argument("--account")
    target.add_argument("--all", action="store_true")
    commands.add_parser("check", help="проверка настроек и связи с 1С")
    args = parser.parse_args(argv)

    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    env = {**(read_env_file(args.env_file) if args.env_file else {}), **os.environ}
    settings = Settings.from_env(env)
    gateway = GatewaySettings.from_env(env, settings)
    signer = None
    if settings.token_key_file:
        signer = TokenSigner.from_file(settings.token_key_file, settings.token_issuer, settings.token_audience)

    if args.command == "check":
        problem = asyncio.run(check_onec(settings, signer))
        print(f"Адрес для клиентов: {gateway.resource_url}")
        print("Кому разрешены данные: " + ", ".join(sorted({rule.provider for rule in gateway.redirects})))
        print("Адреса ИИ-сервисов: " + (f"{len(gateway.allowed_networks)} сетей" if gateway.allowed_networks else "ПРОВЕРКА ВЫКЛЮЧЕНА"))
        print("Связь с 1С: " + (problem or "есть"))
        return 1 if problem else 0

    store = Store(gateway.database)
    try:
        if args.command == "run":
            return run(settings, gateway, store, signer)
        if args.command == "code":
            account = args.account.strip()[:100]
            if not account:
                print("Укажите --account: имя или должность человека", file=sys.stderr)
                return 2
            return issue_code(settings, store, signer, account, args.onec_user.strip())
        if args.command == "list":
            return show_grants(store)
        closed = store.revoke_account(None if args.all else args.account.strip())
        AuditLog(settings.audit_file).event("gateway", "revoked", user="все" if args.all else args.account.strip(), count=closed)
        print(f"Закрыто подключений: {closed}")
        return 0
    finally:
        store.close()


if __name__ == "__main__":
    sys.exit(main())
