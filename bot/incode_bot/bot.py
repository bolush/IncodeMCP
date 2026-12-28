"""Логика бота: кто пишет, что спросили, что ответить.

Правила:
- только личный чат, в группах бот молчит;
- непривязанному человеку бот не отвечает ничего, даже на неверный код;
- каждый запрос к 1С идёт с правами сотрудника, сервисный пользователь бота данных учёта не видит;
- привязка проверяется на каждом сообщении, поэтому «Отвязать» в 1С действует сразу;
- кнопки работают без модели, вопрос своими словами только если модель настроена.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from incode_mcp.assistant import Dialog
from incode_mcp.audit import AuditLog
from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.limits import RateLimiter
from incode_mcp.llm import Model, ModelError
from incode_mcp.onec_client import OnecError

from .chat import (
    EXTRA_RULES, HELP_BUTTON, MAX_QUESTION, REPORT_LIMIT, REPORTS, SEND_TABLE, TableShelf, Typing,
    explain, period_title, poll_updates, report_keyboard, send_result,
)
from .links import Links, read_code
from .settings import BotSettings
from .telegram_api import TelegramApi, TelegramError

log = logging.getLogger("incode_bot")

HOUR, DAY = 3600.0, 86400.0
WRONG_CODES_PER_HOUR = 5
STRANGER_PAUSE = 60.0  # секунд: столько не спрашиваем 1С о незнакомце повторно
DIALOG_IDLE = 1800.0  # после получаса тишины разговор с моделью начинается заново
DIALOG_QUESTIONS = 30
MAX_WAITING = 3  # сообщений одного человека в очереди
MAX_PARALLEL = 8


@dataclass
class Person:
    """Состояние одного чата в памяти бота. После перезапуска начинается заново, привязка хранится в 1С."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    waiting: int = 0
    dialog: Dialog | None = None
    dialog_user: str = ""
    questions: int = 0
    last_seen: float = 0.0
    shelf: TableShelf = field(default_factory=TableShelf)


class Bot:
    def __init__(
        self,
        settings: BotSettings,
        api: TelegramApi,
        core: Core,
        links: Links,
        audit: AuditLog,
        model: Model | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api = api
        self._core = core
        self._links = links
        self._audit = audit
        self._model = model
        self._clock = clock
        self._people: dict[int, Person] = {}
        self._strangers: dict[int, float] = {}
        self._wrong_codes = RateLimiter(WRONG_CODES_PER_HOUR, clock, HOUR)
        self._minute = RateLimiter(settings.per_minute, clock)
        self._day = RateLimiter(settings.per_day, clock, DAY)
        self._parallel = asyncio.Semaphore(MAX_PARALLEL)
        self._tasks: set[asyncio.Task[None]] = set()

    # --- приём сообщений

    async def run(self) -> None:
        """Бесконечный long polling: только исходящие соединения."""
        async for update in poll_updates(self._api):
            task = asyncio.create_task(self.handle(update))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def handle(self, update: dict[str, Any]) -> None:
        """Одно обновление. Исключений наружу нет: сбой на одном сообщении не останавливает бота."""
        try:
            message = update.get("message") or {}
            chat, sender = message.get("chat") or {}, message.get("from") or {}
            text = message.get("text")
            if chat.get("type") != "private" or sender.get("is_bot") or not isinstance(sender.get("id"), int):
                return
            if chat.get("id") != sender["id"]:
                return
            await self._message(sender["id"], text.strip() if isinstance(text, str) else "")
        except TelegramError as exc:
            log.warning("Ответ не доставлен: %s", exc)
        except Exception as exc:  # noqa: BLE001
            # Текст исключения может содержать данные базы, поэтому в журнал идёт только его вид.
            log.error("Сбой при обработке сообщения: %s", type(exc).__name__)

    async def _message(self, telegram_id: int, text: str) -> None:
        command, _, argument = text.partition(" ")
        command = command.split("@")[0].lower() if command.startswith("/") else ""
        code = read_code(argument) if command == "/start" and argument else read_code(text, strict=True)

        if not code and self._strangers.get(telegram_id, 0.0) > self._clock():
            code = read_code(text)
            if not code:
                return
        try:
            user = await self._links.user_of(telegram_id)
            if not user and not code:
                code = read_code(text)
            if code:
                linked = await self._try_code(telegram_id, code)
                if linked:
                    await self._welcome(telegram_id, linked)
                    return
                if user and command != "/start":
                    await self._api.send_text(telegram_id, "Код не подошёл. Возможно, он устарел: попросите новый.")
                    return
        except OnecError as exc:
            # Кто пишет, неизвестно, поэтому ответа нет: только запись для администратора.
            log.error("Не удалось проверить привязку: %s", exc.code)
            return
        if not user:
            self._remember_stranger(telegram_id)
            return
        await self._from_employee(telegram_id, user, command, text)

    async def _try_code(self, telegram_id: int, code: str) -> str:
        if self._wrong_codes.acquire(str(telegram_id)):
            return ""
        user = await self._links.link(telegram_id, code)
        self._write_audit("bot_link", user, None if user else "wrong_code")
        if user:
            self._wrong_codes.forget(str(telegram_id))
            self._strangers.pop(telegram_id, None)
            self._people.pop(telegram_id, None)
        return user

    def _remember_stranger(self, telegram_id: int) -> None:
        if len(self._strangers) > 10_000:
            self._strangers.clear()
        self._strangers[telegram_id] = self._clock() + STRANGER_PAUSE

    # --- ответы сотруднику

    async def _from_employee(self, chat: int, user: str, command: str, text: str) -> None:
        person = self._people.setdefault(chat, Person())
        if person.waiting >= MAX_WAITING:
            await self._api.send_text(chat, "Ещё отвечаю на прошлые вопросы. Подождите немного.")
            return
        person.waiting += 1
        try:
            async with person.lock, self._parallel:
                wait = self._minute.acquire(str(chat))
                if wait:
                    await self._api.send_text(chat, f"Слишком много вопросов подряд. Повторите через {wait} с.")
                    return
                if self._day.acquire(str(chat)):
                    await self._api.send_text(chat, "Дневной лимит вопросов исчерпан. Продолжим завтра.")
                    return
                try:
                    await self._answer(chat, user, person, command, text)
                except (ToolError, ModelError) as exc:
                    await self._api.send_text(chat, explain(exc))
        finally:
            person.waiting -= 1

    async def _answer(self, chat: int, user: str, person: Person, command: str, text: str) -> None:
        if not text:
            await self._api.send_text(chat, "Понимаю только текст. Напишите вопрос или нажмите кнопку.")
            return
        if command in ("/start", "/help") or text.lower() == HELP_BUTTON.lower():
            await self._help(chat, user)
            return
        if command == "/new":
            person.dialog = None
            await self._api.send_text(chat, "Начнём заново. О чём рассказать?")
            return
        for name, (report_command, label, _) in REPORTS.items():
            if command == "/" + report_command or text.lower() == label.lower():
                await self._report(chat, user, name)
                return
        if command:
            await self._api.send_text(chat, "Такой команды нет. Список команд: /help")
            return
        await self._question(chat, user, person, text)

    async def _help(self, chat: int, user: str) -> None:
        available = await self._available(user)
        lines = ["Я отвечаю по данным 1С. Вы видите только то, что разрешено вам в 1С. Изменить данные я не могу.", ""]
        lines += [f"/{command} - {text}" for command, _, text in available]
        if self._model is not None:
            lines += ["/new - начать разговор заново", "", "Или спросите своими словами, например: сколько нам должны покупатели?"]
        else:
            lines += ["", "Вопросы своими словами пока выключены: работают кнопки и команды."]
        await self._api.send_text(chat, "\n".join(lines), report_keyboard(available))

    async def _welcome(self, chat: int, user: str) -> None:
        await self._api.send_text(chat, f"Готово. Этот чат привязан к пользователю 1С: {user}.")
        try:
            await self._help(chat, user)
        except ToolError as exc:
            await self._api.send_text(chat, explain(exc))

    async def _available(self, user: str) -> list[tuple[str, str, str]]:
        profile = await self._core.profile(self._caller(user, None))
        return [REPORTS[name] for name in REPORTS if name in profile.reports]

    async def _report(self, chat: int, user: str, name: str) -> None:
        async with Typing(self._api, chat):
            result = await self._core.call_tool("report", {"report": name, "limit": REPORT_LIMIT}, self._caller(user, None))
            await send_result(self._api, chat, period_title(result), result)

    async def _question(self, chat: int, user: str, person: Person, text: str) -> None:
        if self._model is None:
            await self._api.send_text(chat, "Вопросы своими словами пока выключены. Нажмите кнопку или откройте /help.")
            return
        if len(text) > MAX_QUESTION:
            await self._api.send_text(chat, f"Слишком длинный вопрос: нужно до {MAX_QUESTION} знаков.")
            return
        now = self._clock()
        stale = now - person.last_seen > DIALOG_IDLE or person.questions >= DIALOG_QUESTIONS or person.dialog_user != user
        if person.dialog is None or stale:
            person.shelf = TableShelf()
            person.dialog = self._new_dialog(chat, user, person.shelf)
            person.dialog_user, person.questions = user, 0
        person.last_seen = now
        person.questions += 1
        try:
            async with Typing(self._api, chat):
                answer = await person.dialog.ask(text)
        except BaseException:
            # История могла оборваться на середине: следующий вопрос начнёт новый разговор.
            person.dialog = None
            raise
        await self._api.send_text(chat, answer.text)

    def _new_dialog(self, chat: int, user: str, shelf: TableShelf) -> Dialog:
        assert self._model is not None
        return Dialog(
            self._core, self._model, self._caller(user, self._model), extra_rules=EXTRA_RULES,
            extra_tools=[(SEND_TABLE, lambda arguments: shelf.send(self._api, chat, arguments))],
            on_result=lambda _tool, result: shelf.remember(result),
        )

    def _caller(self, user: str, model: Model | None) -> Caller:
        if model is None:
            return Caller(entry="telegram", client="telegram-bot", user=user, onec_user=user, no_model=True)
        return Caller(entry="telegram", client="telegram-bot", user=user, onec_user=user, model=model.name, provider=model.provider)

    def _write_audit(self, tool: str, user: str, error: str | None) -> None:
        self._audit.write(
            entry="telegram", client="telegram-bot", client_version="", model="", user=user,
            tool=tool, arguments={}, rows=None, duration_ms=0, error=error,
        )
