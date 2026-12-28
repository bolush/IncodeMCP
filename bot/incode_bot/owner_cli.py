"""Команды режима владельца: настройка, проверка, запуск, состояние. Обычно их вызывает tools/telegram.cmd."""
from __future__ import annotations

import asyncio
import getpass
import json
import logging
import os
import secrets
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from incode_mcp import __version__
from incode_mcp.audit import AuditLog
from incode_mcp.config import ConfigError, read_env_file
from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.onec_client import OnecClient
from incode_mcp.profiles import Profiles

from .bases import Bases, load_bases
from .chat import REPORTS
from .claude_code import ClaudeCode, ClaudeError
from .owner import COMMANDS, ENTRY, OwnerBot
from .settings import OwnerSettings, _api_url, _token
from .state import InstanceLock, State
from .telegram_api import TelegramApi, TelegramError

log = logging.getLogger("incode_bot")

OWNER_MODES = ("owner", "owner-setup", "owner-check", "owner-status")
SETUP_MINUTES = 10
ALREADY_RUNNING = 3


@dataclass
class Parts:
    """Собранный бот и всё, что нужно закрыть после работы."""

    settings: OwnerSettings
    bases: Bases
    api: TelegramApi
    claude: ClaudeCode
    audit: AuditLog
    cores: dict[str, Core]
    clients: list[OnecClient]

    async def aclose(self) -> None:
        await self.api.aclose()
        for client in self.clients:
            await client.aclose()


def build(settings: OwnerSettings) -> Parts:
    bases = load_bases(settings.bases_file)
    audit = AuditLog(str(settings.folder / "journal.jsonl"))
    cores, clients = {}, []
    for base in bases:
        # У каждой базы своё ядро: свои настройки связи, свой профиль конфигурации, свой ключ обезличивания.
        client = OnecClient(base.settings)
        clients.append(client)
        cores[base.name] = Core(base.settings, client, Profiles.load(base.settings.profiles_dir), audit)
    claude = ClaudeCode(settings.work_dir, settings.model, settings.timeout, settings.claude_exe, settings.claude_config_dir)
    return Parts(settings, bases, TelegramApi(settings.token, settings.api_url), claude, audit, cores, clients)


async def run(settings: OwnerSettings) -> int:
    stop_file = settings.folder / "stop"
    if stop_file.exists():
        print("Бот остановлен владельцем. Запустить: tools\\telegram.cmd, пункт 2")
        return 0
    lock = InstanceLock(settings.folder / "bot.lock")
    if not lock.acquire():
        print("Бот уже запущен на этом компьютере")
        return ALREADY_RUNNING
    _log_to_file(settings.folder)
    parts = build(settings)
    try:
        await _wait_for_telegram(parts, stop_file)
        for owner in settings.owner_ids:
            await _show_commands(parts.api, owner)
        parts.audit.event(ENTRY, "started", version=__version__, bases=[base.name for base in parts.bases])
        log.info("Бот работает. Баз: %d", len(parts.bases))
        bot = OwnerBot(
            settings.owner_ids, parts.api, parts.bases, parts.cores, parts.claude, parts.audit,
            State(settings.folder / "state.json"), settings.model,
        )
        work, stop = asyncio.create_task(bot.run()), asyncio.create_task(_stop_requested(stop_file))
        done, left = await asyncio.wait({work, stop}, return_when=asyncio.FIRST_COMPLETED)
        for task in left:
            task.cancel()
        await asyncio.gather(*left, return_exceptions=True)
        if work in done:
            await work  # покажет причину
        parts.audit.event(ENTRY, "stopped")
        log.info("Бот остановлен")
        return 0
    except TelegramError as exc:
        log.error("%s.%s", exc, " Проверьте токен: tools\\telegram.cmd, пункт 1." if exc.status in (401, 404) else "")
        return 1
    except _Stopped:
        return 0
    except Exception as exc:  # noqa: BLE001
        log.error("Бот остановился из-за сбоя: %s", type(exc).__name__)
        return 1
    finally:
        await parts.aclose()
        lock.release()


class _Stopped(Exception):
    pass


async def _wait_for_telegram(parts: Parts, stop_file: Path) -> None:
    """После включения компьютера сеть появляется не сразу: ждём, а не выходим."""
    pause = 2.0
    while True:
        try:
            me = await parts.api.get_me()
            log.info("Telegram: бот @%s", me.get("username"))
            return
        except TelegramError as exc:
            if exc.status in (401, 404):
                raise
            log.warning("%s. Повтор через %.0f с", exc, pause)
        await asyncio.sleep(pause)
        pause = min(pause * 2, 60.0)
        if stop_file.exists():
            raise _Stopped


async def _stop_requested(stop_file: Path) -> None:
    while not stop_file.exists():
        await asyncio.sleep(1)


async def _show_commands(api: TelegramApi, owner: int) -> None:
    """Список команд виден только владельцу: чужому незачем знать, что бот умеет."""
    try:
        await api.set_commands([*((command, text) for command, _, text in REPORTS.values()), *COMMANDS], owner)
    except TelegramError as exc:
        log.warning("Список команд не показан: %s", exc)


async def check(settings: OwnerSettings) -> int:
    parts, problems = build(settings), 0
    try:
        try:
            version, login = await asyncio.gather(parts.claude.version(), parts.claude.login())
            problems += not login.ok
            print(f"Claude Code: {version}, " + (f"вход по подписке {login.plan}, действует до {login.until[:10]}" if login.ok else login.problem))
        except ClaudeError as exc:
            problems += 1
            print(f"Claude Code: {exc.message}")
        try:
            me = await parts.api.get_me()
            print(f"Telegram: бот @{me.get('username')}, разрешено номеров: {len(settings.owner_ids)}")
        except TelegramError as exc:
            problems += 1
            print(f"Telegram: {exc}")
        for base in parts.bases:
            try:
                info = await parts.cores[base.name].call_tool("get_info", {}, Caller(entry="check", client="owner-check", base=base.name))
                configuration = info["configuration"]
                print(f"База {base.label}: связь есть, {configuration['synonym']}, {configuration['version']}")
            except ToolError as exc:
                problems += 1
                print(f"База {base.label}: {exc.message}")
    finally:
        await parts.aclose()
    print("Всё готово." if not problems else f"Нужно исправить: {problems}")
    return 1 if problems else 0


def status(folder: Path) -> int:
    lock = InstanceLock(folder / "bot.lock")
    running = not lock.acquire()
    lock.release()
    print("Бот работает." if running else "Бот не работает.")
    if (folder / "stop").exists():
        print("Остановлен владельцем: сам не запустится, пока не нажмёте «Запустить».")
    journal = folder / "journal.jsonl"
    if journal.exists():
        lines = [line for line in _tail(journal) if '"event": "answer"' in line]
        if lines:
            last = json.loads(lines[-1])
            moment = datetime.fromisoformat(last["ts"]).astimezone()
            print(f"Последний ответ: {moment:%d.%m.%Y %H:%M}, " + (f"ошибка {last['error']}" if last.get("error") else "успешно"))
    return 0 if running else 1


def _tail(path: Path, size: int = 200_000) -> list[str]:
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size - size))
        return stream.read().decode("utf-8", "ignore").splitlines()[-500:]


# --- настройка


async def setup(env_file: Path) -> int:
    values = read_env_file(str(env_file)) if env_file.exists() else {}
    folder = env_file.parent / (values.get("IMCP_OWNER_DIR") or "logs/owner")
    lock = InstanceLock(folder / "bot.lock")
    if not lock.acquire():
        print("Бот сейчас работает. Сначала остановите его: пункт 3.")
        return ALREADY_RUNNING
    try:
        token = values.get("IMCP_TELEGRAM_TOKEN", "")
        if token and input("Токен уже сохранён. Оставить его? [Enter - да, н - заменить]: ").strip().lower() in ("н", "нет", "n", "no"):
            token = ""
        if not token:
            print("\nВставьте токен от @BotFather и нажмите Enter. Символы на экране не появятся, так и должно быть.")
            token = getpass.getpass("Токен: ").strip()
        token = _token({"IMCP_TELEGRAM_TOKEN": token})
        api = TelegramApi(token, _api_url({**values, **os.environ}))
        try:
            return await _link_owner(api, env_file, values, token, folder)
        finally:
            await api.aclose()
    except TelegramError as exc:
        print("Telegram не принял токен. Скопируйте его из @BotFather ещё раз." if exc.status in (401, 404) else f"Не получилось: {exc}")
        return 1
    finally:
        lock.release()


async def _link_owner(api: TelegramApi, env_file: Path, values: dict[str, str], token: str, folder: Path) -> int:
    me = await api.get_me()
    code = f"{secrets.randbelow(900_000) + 100_000}"
    print(f"\nТокен верный, бот @{me.get('username')}.")
    print(f"Откройте этого бота в своём Telegram, нажмите «Запустить» и отправьте ему код: {code}")
    print(f"Жду код {SETUP_MINUTES} минут...", flush=True)
    state = State(folder / "state.json")
    until = time.monotonic() + SETUP_MINUTES * 60
    offset = None
    while time.monotonic() < until:
        try:
            updates = await api.get_updates(offset)
        except TelegramError as exc:
            if exc.status == 409:
                print("Этим ботом уже пользуется другая программа. Создайте для этой задачи отдельного бота.")
                return 1
            if exc.status:
                raise
            await asyncio.sleep(3)
            continue
        for update in updates:
            offset = int(update["update_id"]) + 1
            message = update.get("message") or {}
            sender, chat = message.get("from") or {}, message.get("chat") or {}
            if chat.get("type") != "private" or chat.get("id") != sender.get("id") or str(message.get("text") or "").strip() != code:
                continue
            name = " ".join(filter(None, (sender.get("first_name"), sender.get("last_name"), f"@{sender['username']}" if sender.get("username") else "")))
            print(f"\nКод пришёл от: {name}, номер {sender['id']}")
            if input("Это вы? [Enter - да, н - нет]: ").strip().lower() in ("н", "нет", "n", "no"):
                print("Не сохраняю. Запустите настройку ещё раз.")
                return 1
            _write_env(env_file, {**values, "IMCP_TELEGRAM_TOKEN": token, "IMCP_OWNER_IDS": str(sender["id"])})
            state.offset = offset  # код не должен прийти боту как вопрос
            state.save()
            await api.send_text(sender["id"], "Готово. Бот будет отвечать только вам.")
            print(f"Сохранено в {env_file}. Теперь проверка и запуск.")
            return 0
    print("Код не пришёл. Запустите настройку ещё раз.")
    return 1


def _write_env(path: Path, values: dict[str, str]) -> None:
    """Файл с токеном: читать его могут только этот пользователь Windows, администраторы и система."""
    path.touch(exist_ok=True)
    if os.name == "nt":
        rights = [f"{os.environ.get('USERDOMAIN', '.')}\\{os.environ.get('USERNAME', '')}:F", "*S-1-5-18:F", "*S-1-5-32-544:F"]
        done = subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", *rights], capture_output=True, check=False)
        if done.returncode:
            print(f"Внимание: не удалось ограничить доступ к файлу {path}.")
    else:
        path.chmod(0o600)
    lines = ["# Бот владельца. Создан настройкой, в git не попадает. Описание: docs/telegram-owner.md"]
    path.write_text("\n".join([*lines, *(f"{name}={value}" for name, value in values.items())]) + "\n", encoding="utf-8")


def _log_to_file(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(folder / "bot.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.getLogger().addHandler(handler)


def owner_main(mode: str, env_file: str) -> int:
    path = Path(env_file).resolve()
    if mode == "owner-setup":
        return asyncio.run(setup(path))
    values = read_env_file(str(path))
    if mode == "owner-status":
        return status(path.parent / (values.get("IMCP_OWNER_DIR") or "logs/owner"))
    settings = OwnerSettings.from_env({**values, **os.environ}, path.parent)
    try:
        return asyncio.run(check(settings) if mode == "owner-check" else run(settings))
    except ConfigError as exc:
        if mode == "owner":
            _log_to_file(settings.folder)
            log.error("Ошибка настроек: %s", exc)
            return 2
        print(f"Ошибка настроек: {exc}", file=sys.stderr)
        return 2
