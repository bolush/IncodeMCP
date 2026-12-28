"""Общее для обоих ботов (сотрудники и владелец): приём сообщений, таблицы, «печатает», тексты ошибок."""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator
from datetime import date
from typing import Any

from incode_mcp.core import ToolError
from incode_mcp.llm import ModelError
from incode_mcp.tools import ToolSpec

from . import tables
from .telegram_api import TelegramApi, TelegramError

log = logging.getLogger("incode_bot")

MAX_QUESTION = 2000
REPORT_LIMIT = 999
KEPT_TABLES = 20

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


async def poll_updates(api: TelegramApi, offset: int | None = None) -> AsyncIterator[dict[str, Any]]:
    """Бесконечный long polling: только исходящие соединения. Нет связи: повтор с растущей паузой до минуты."""
    pause = 1.0
    while True:
        try:
            updates = await api.get_updates(offset)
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
            yield update


class TableShelf:
    """Таблицы из ответов инструментов: модель называет номер, человек получает таблицу целиком."""

    def __init__(self, last: int = 0) -> None:
        """last: последний занятый номер, чтобы старый номер из прошлого разговора не указал на новую таблицу."""
        self._results: dict[int, dict[str, Any]] = {}
        self.last = last

    def remember(self, result: dict[str, Any]) -> dict[str, Any]:
        if not (isinstance(result.get("rows"), list) and isinstance(result.get("columns"), list) and result["rows"]):
            return result
        self.last += 1
        self._results[self.last] = result
        for old in sorted(self._results)[:-KEPT_TABLES]:
            del self._results[old]
        return {"table": self.last, **result}

    async def send(self, api: TelegramApi, chat: int, arguments: dict[str, Any], source: str = "") -> dict[str, Any]:
        """Выполняет инструмент send_table."""
        table, title = arguments.get("table"), arguments.get("title")
        if not isinstance(table, int) or table not in self._results or not isinstance(title, str):
            raise ToolError("invalid_arguments", "Нужны номер таблицы из поля table и заголовок.")
        try:
            await send_result(api, chat, title.strip()[:200] or "Таблица", self._results[table], source)
        except TelegramError as exc:
            raise ToolError("telegram_error", f"Таблица не отправлена, код {exc.status}.") from None
        return {"sent": True, "rows": len(self._results[table]["rows"])}


async def send_result(api: TelegramApi, chat: int, title: str, result: dict[str, Any], source: str = "") -> None:
    """source: имя базы для заголовка внутри файла Excel. Файл могут переслать отдельно от сообщения."""
    columns, rows = [_column_name(column) for column in result["columns"]], result["rows"]
    totals = result.get("totals") or {}
    ending = []
    if totals and rows:
        ending.append("Итого: " + "; ".join(f"{tables.caption(name)} {tables.number(value)}" for name, value in totals.items()))
    if result.get("truncated"):
        ending.append(f"Показаны первые {len(rows)} строк, в базе есть ещё.")
    if not rows:
        nothing = "Данных нет или они закрыты вашими правами в 1С." if result.get("access_note") else "Данных нет."
        await api.send_text(chat, f"{title}\n\n{nothing}")
    elif len(rows) <= tables.MAX_TEXT_ROWS:
        await api.send_text(chat, "\n\n".join([title, tables.as_text(columns, rows), *ending]))
    else:
        await api.typing(chat, "upload_document")
        content = await asyncio.to_thread(tables.as_excel, f"{source}. {title}" if source else title, columns, rows, totals)
        name = re.sub(r"[^\w .-]", "", re.sub(r"\s*[–—]\s*", "-", title)).strip()[:60] or "Таблица"
        await api.send_file(chat, f"{name}.xlsx", content, "\n".join([title, f"Строк: {len(rows)}", *ending]))


class Typing:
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


def report_keyboard(available: list[tuple[str, str, str]], *extra: str) -> list[list[str]]:
    labels = [label for _, label, _ in available] + [*extra, HELP_BUTTON]
    return [labels[start : start + 2] for start in range(0, len(labels), 2)]


def _column_name(column: Any) -> str:
    return str(column.get("name", "")) if isinstance(column, dict) else str(column)


def period_title(result: dict[str, Any]) -> str:
    end = date.fromisoformat(result["date_to"]).strftime("%d.%m.%Y")
    if "date_from" in result:
        return f"{result['title']} за {date.fromisoformat(result['date_from']).strftime('%d.%m.%Y')} - {end}"
    return f"{result['title']} на {end}"


def explain(exc: ToolError | ModelError) -> str:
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
