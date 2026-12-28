"""Запуск бота.

    python -m incode_bot run     работа бота, по умолчанию
    python -m incode_bot check   проверка настроек: Telegram, 1С, вход от имени сотрудника, модель
    python -m incode_bot keys --out ПАПКА   создать ключ для входа сотрудников и показать фрагмент default.vrd

Режим владельца: отвечает локальный Claude Code по подписке, баз может быть несколько. Описание: docs/telegram-owner.md

    python -m incode_bot owner-setup    настройка: токен, номер владельца
    python -m incode_bot owner-check    проверка: Claude Code, вход по подписке, Telegram, базы
    python -m incode_bot owner          работа
    python -m incode_bot owner-status   работает ли бот сейчас

Настройки из переменных окружения или из файла: --env-file ПУТЬ. Описание: docs/clients/telegram.md
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from incode_mcp.audit import AuditLog
from incode_mcp.config import ConfigError, Settings, read_env_file
from incode_mcp.core import Core
from incode_mcp.llm import ModelError, build_model
from incode_mcp.onec_client import OnecClient, OnecError
from incode_mcp.passthrough import SigningKeyError, TokenSigner, create_keys, vrd_block
from incode_mcp.profiles import Profiles

from .bot import REPORTS, Bot
from .links import Links
from .owner_cli import OWNER_MODES, owner_main
from .settings import BotSettings
from .telegram_api import TelegramApi, TelegramError


async def run(common: Settings, own: BotSettings, signer: TokenSigner, check_only: bool, employee: str) -> int:
    onec = OnecClient(common, signer=signer)
    api = TelegramApi(own.token, own.api_url)
    audit = AuditLog(common.audit_file)
    core = Core(common, onec, Profiles.load(common.profiles_dir), audit)
    model = build_model(common) if common.ai_provider else None
    links = Links(onec)
    try:
        me = await api.get_me()
        print(f"Telegram: бот @{me.get('username')}")
        await links.user_of(1)
        print("1С: связь есть, служебный пользователь бота подходит")
        if employee:
            info = await onec.call("get_info", {}, {"entry": "check"}, employee)
            print(f"Вход с правами сотрудника работает: {info['user']['name']}")
        print(f"Модель: {model.name}" if model else "Модель не задана: работают кнопки и команды, без вопросов своими словами")
        if check_only:
            return 0
        commands = [(command, text) for command, _, text in REPORTS.values()]
        await api.set_commands([*commands, ("new", "Начать разговор заново"), ("help", "Что умеет бот")])
        print("Бот работает. Остановить: Ctrl+C", flush=True)
        await Bot(own, api, core, links, audit, model).run()
    except TelegramError as exc:
        hint = " Проверьте IMCP_TELEGRAM_TOKEN." if exc.status in (401, 404) else ""
        print(f"Ошибка: {exc}.{hint}", file=sys.stderr)
        return 1
    except OnecError as exc:
        print(f"Ошибка 1С [{exc.code}]: {exc.message}", file=sys.stderr)
        return 1
    finally:
        await api.aclose()
        await onec.aclose()
        if model is not None:
            await model.aclose()
    return 0


def make_keys(folder: str, issuer: str, audience: str) -> int:
    try:
        key_file, cert_file = create_keys(Path(folder))
    except OSError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    print(f"Закрытый ключ (секрет, хранить рядом с ботом): {key_file}")
    print(f"Сертификат (открытая часть): {cert_file}")
    print('\nВставьте в default.vrd внутрь элемента <service name="imcp_API" ...>:\n')
    print(vrd_block(cert_file.read_text(encoding="ascii"), issuer, audience))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="incode-mcp-bot", description="Telegram-бот Incode MCP для 1С")
    parser.add_argument("mode", nargs="?", default="run", choices=["run", "check", "keys", *OWNER_MODES])
    parser.add_argument("--env-file", help="файл настроек вида ИМЯ=значение, не должен попадать в git")
    parser.add_argument("--employee", default="", help="для check: имя пользователя 1С, с чьими правами попробовать войти")
    parser.add_argument("--out", default="keys", help="для keys: папка для ключа")
    args = parser.parse_args(argv)

    logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    # Журнал HTTP-библиотеки пишет адреса запросов, а в адресе Telegram есть токен бота.
    for name in ("httpx2", "httpcore2", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.CRITICAL)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    try:
        if args.mode in OWNER_MODES:
            return owner_main(args.mode, args.env_file or ".env.owner")
        env = {**(read_env_file(args.env_file) if args.env_file else {}), **os.environ}
        if args.mode == "keys":
            return make_keys(args.out, env.get("IMCP_ONEC_TOKEN_ISSUER") or "incode-mcp", env.get("IMCP_ONEC_TOKEN_AUDIENCE") or "imcp")
        common = Settings.from_env(env)
        own = BotSettings.from_env(env, common)
        signer = TokenSigner.from_file(common.token_key_file, common.token_issuer, common.token_audience)
        return asyncio.run(run(common, own, signer, args.mode == "check", args.employee))
    except SigningKeyError as exc:
        print(f"Ошибка настроек: IMCP_ONEC_TOKEN_KEY_FILE: {exc}", file=sys.stderr)
        return 2
    except (ConfigError, ModelError) as exc:
        print(f"Ошибка настроек: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("Бот остановлен")
        return 0


if __name__ == "__main__":
    sys.exit(main())
