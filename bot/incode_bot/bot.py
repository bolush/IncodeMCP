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
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from incode_mcp.assistant import Dialog
from incode_mcp.audit import AuditLog
from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.limits import RateLimiter
from incode_mcp.llm import Model, ModelError
from incode_mcp.onec_client import OnecError
from incode_mcp.tools import ToolSpec

from . import tables
from .links import Links, read_code
from .settings import BotSettings
from .telegram_api import TelegramApi, TelegramError

log = logging.getLogger("incode_bot")

HOUR, DAY = 3600.0, 86400.0
WRONG_CODES_PER_HOUR = 5
STRANGER_PAUSE = 60.0  # секунд: столько не спрашиваем 1С о незнакомце повторно
DIALOG_IDLE = 1800.0  # после получаса тишины разговор с моделью начинается заново
DIALOG_QUESTIONS = 30
MAX_QUESTION = 2000
MAX_WAITING = 3  # сообщений одного человека в очереди
MAX_PARALLEL = 8
REPORT_LIMIT = 999

# Отчёт профиля: (команда, кнопка, описание команды)
REPORTS = {
    "stock": ("stock", "Остатки", "Остатки товаров на сегодня"),
    "receivables": ("receivables", "Нам должны", "Долги покупателей"),
    "payables": ("payables", "Мы должны", "Долги поставщикам"),
    "cash": ("cash", "Касса и банк", "Деньги в кассе и на счетах"),
    "trial_balance": ("osv", "ОСВ", "Оборотно-сальдовая ведомость за месяц"),
}
HELP_BUTTON = "Помощь"

EXTRA_RULES = f"""Ты отвечаешь сотруднику в Telegram, он читает с телефона.
- Ответ до 900 знаков. Без таблиц, звёздочек и решёток.
- Если нужно показать больше трёх строк данных, не переписывай их: вызови send_table с номером таблицы
  (поле table в ответе инструмента), человек получит её целиком. До {tables.MAX_TEXT_ROWS} строк уйдёт текстом, больше файлом Excel.
- Не вставляй ссылки и адреса сайтов, даже если они встретились в данных."""

SEND_TABLE = ToolSpec(
    name="send_table",
    title="Отправить таблицу сотруднику",
    description="Отправляет сотруднику в чат таблицу из ответа другого инструмента. Номер бери из поля table этого ответа.",
    input_schema={
        "type": "object",
        "properties": {
            "table": {"type": "integer", "description": "Номер таблицы из поля table"},
            "title": {"type": "string", "description": "Заголовок для сотрудника, например: Остатки на 26.12.2026"},
        },
        "required": ["table", "title"],
        "additionalProperties": False,
    },
)


@dataclass
class Person:
    """Состояние одного чата в памяти бота. После перезапуска начинается заново, привязка хранится в 1С."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    waiting: int = 0
    dialog: Dialog | None = None
    dialog_user: str = ""
    questions: int = 0
    last_seen: float = 0.0
    results: dict[int, dict[str, Any]] = field(default_factory=dict)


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
        offset: int | None = None
        pause = 1.0
        while True:
            try:
                updates = await self._api.get_updates(offset)
                pause = 1.0
            except TelegramError as exc:
                if exc.status in (401, 404):
                    raise
                if exc.status == 409:
                    log.error("Запущен второй экземпляр бота с этим же токеном или включён webhook. Оставьте один.")
                else:
                    log.warning("%s. Повтор через %.0f с", exc, pause)
                await asyncio.sleep(pause)
                pause = min(pause * 2, 60.0)
                continue
            for update in updates:
                offset = int(update["update_id"]) + 1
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
                    await self._api.send_text(chat, _explain(exc))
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
        await self._api.send_text(chat, "\n".join(lines), _keyboard(available))

    async def _welcome(self, chat: int, user: str) -> None:
        await self._api.send_text(chat, f"Готово. Этот чат привязан к пользователю 1С: {user}.")
        try:
            await self._help(chat, user)
        except ToolError as exc:
            await self._api.send_text(chat, _explain(exc))

    async def _available(self, user: str) -> list[tuple[str, str, str]]:
        profile = await self._core.profile(self._caller(user, None))
        return [REPORTS[name] for name in REPORTS if name in profile.reports]

    async def _report(self, chat: int, user: str, name: str) -> None:
        async with _Typing(self._api, chat):
            result = await self._core.call_tool("report", {"report": name, "limit": REPORT_LIMIT}, self._caller(user, None))
            await self._send_result(chat, _period_title(result), result)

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
            person.dialog = self._new_dialog(chat, user, person)
            person.dialog_user, person.questions, person.results = user, 0, {}
        person.last_seen = now
        person.questions += 1
        try:
            async with _Typing(self._api, chat):
                answer = await person.dialog.ask(text)
        except BaseException:
            # История могла оборваться на середине: следующий вопрос начнёт новый разговор.
            person.dialog = None
            raise
        await self._api.send_text(chat, answer.text)

    def _new_dialog(self, chat: int, user: str, person: Person) -> Dialog:
        assert self._model is not None

        def remember(_tool: str, result: dict[str, Any]) -> dict[str, Any]:
            if not (isinstance(result.get("rows"), list) and isinstance(result.get("columns"), list) and result["rows"]):
                return result
            table = max(person.results, default=0) + 1
            person.results[table] = result
            for old in sorted(person.results)[:-20]:
                del person.results[old]
            return {"table": table, **result}

        async def send(arguments: dict[str, Any]) -> dict[str, Any]:
            table, title = arguments.get("table"), arguments.get("title")
            if not isinstance(table, int) or table not in person.results or not isinstance(title, str):
                raise ToolError("invalid_arguments", "Нужны номер таблицы из поля table и заголовок.")
            try:
                await self._send_result(chat, title.strip()[:200] or "Таблица", person.results[table])
            except TelegramError as exc:
                raise ToolError("telegram_error", f"Таблица не отправлена, код {exc.status}.") from None
            return {"sent": True, "rows": len(person.results[table]["rows"])}

        return Dialog(
            self._core, self._model, self._caller(user, self._model),
            extra_rules=EXTRA_RULES, extra_tools=[(SEND_TABLE, send)], on_result=remember,
        )

    async def _send_result(self, chat: int, title: str, result: dict[str, Any]) -> None:
        columns, rows = [_column_name(column) for column in result["columns"]], result["rows"]
        totals = result.get("totals") or {}
        ending = []
        if totals and rows:
            ending.append("Итого: " + "; ".join(f"{tables.caption(name)} {tables.number(value)}" for name, value in totals.items()))
        if result.get("truncated"):
            ending.append(f"Показаны первые {len(rows)} строк, в базе есть ещё.")
        if not rows:
            nothing = "Данных нет или они закрыты вашими правами в 1С." if result.get("access_note") else "Данных нет."
            await self._api.send_text(chat, f"{title}\n\n{nothing}")
        elif len(rows) <= tables.MAX_TEXT_ROWS:
            await self._api.send_text(chat, "\n\n".join([title, tables.as_text(columns, rows), *ending]))
        else:
            await self._api.typing(chat, "upload_document")
            content = await asyncio.to_thread(tables.as_excel, title, columns, rows, totals)
            name = re.sub(r"[^\w .-]", "", title).strip()[:60] or "Таблица"
            await self._api.send_file(chat, f"{name}.xlsx", content, "\n".join([title, f"Строк: {len(rows)}", *ending]))

    def _caller(self, user: str, model: Model | None) -> Caller:
        if model is None:
            return Caller(entry="telegram", client="telegram-bot", user=user, onec_user=user, no_model=True)
        return Caller(entry="telegram", client="telegram-bot", user=user, onec_user=user, model=model.name, provider=model.provider)

    def _write_audit(self, tool: str, user: str, error: str | None) -> None:
        self._audit.write(
            entry="telegram", client="telegram-bot", client_version="", model="", user=user,
            tool=tool, arguments={}, rows=None, duration_ms=0, error=error,
        )


class _Typing:
    """Пока идёт работа, в чате видно «печатает». Telegram гасит надпись через 5 секунд, поэтому повторяем."""

    def __init__(self, api: TelegramApi, chat: int) -> None:
        self._api, self._chat = api, chat
        self._task: asyncio.Task[None] | None = None

    async def __aenter__(self) -> None:
        self._task = asyncio.create_task(self._loop())
        await asyncio.sleep(0)  # надпись уходит до начала работы, а не при первой паузе в ней

    async def __aexit__(self, *_: object) -> None:
        assert self._task is not None
        self._task.cancel()
        await asyncio.gather(self._task, return_exceptions=True)

    async def _loop(self) -> None:
        while True:
            try:
                await self._api.typing(self._chat)
            except TelegramError:
                pass
            await asyncio.sleep(4)


def _keyboard(available: list[tuple[str, str, str]]) -> list[list[str]]:
    labels = [label for _, label, _ in available] + [HELP_BUTTON]
    return [labels[start : start + 2] for start in range(0, len(labels), 2)]


def _column_name(column: Any) -> str:
    return str(column.get("name", "")) if isinstance(column, dict) else str(column)


def _period_title(result: dict[str, Any]) -> str:
    end = date.fromisoformat(result["date_to"]).strftime("%d.%m.%Y")
    if "date_from" in result:
        return f"{result['title']} за {date.fromisoformat(result['date_from']).strftime('%d.%m.%Y')} - {end}"
    return f"{result['title']} на {end}"


def _explain(exc: ToolError | ModelError) -> str:
    """Причина простыми словами. Внутренние подробности остаются в журнале."""
    known = {
        "employee_sign_in_failed": "1С не приняла вход. Обратитесь к администратору 1С: возможно, доступ закрыт.",
        "token_sign_in_closed": "Доступ через Telegram вам закрыт. Обратитесь к администратору 1С.",
        "timeout": "1С не успела ответить. Попробуйте ещё раз или спросите за меньший период.",
        "unavailable": "Нет связи с 1С. Попробуйте позже.",
        "report_not_available": "Для вашей базы такого готового отчёта нет.",
        "rate_limited": "Слишком много запросов подряд. Подождите минуту.",
        "provider_not_allowed": "Эта модель ИИ запрещена настройками компании. Кнопки работают.",
    }
    if exc.code in known:
        return known[exc.code]
    if isinstance(exc, ModelError):
        return "Не получилось ответить: " + exc.message
    return "Не получилось: " + exc.message
