"""Мост между Claude Code и одной базой 1С на время одного вопроса.

Сервер MCP тот же, что и у остальных клиентов (incode_mcp.mcp_server). Он слушает только этот компьютер, на случайном порту,
с одноразовым ключом, и закрывается вместе с вопросом. Поэтому данные другой базы Claude взять неоткуда.
"""
from __future__ import annotations

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from typing import Any

import uvicorn

from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.http_auth import BearerTokenMiddleware
from incode_mcp.mcp_server import build_server
from incode_mcp.tools import ToolSpec

from .chat import SEND_TABLE, TableShelf
from .claude_code import Bridge

ROWS_FOR_MODEL = 50  # остальное модель отправляет таблицей, не переписывая


class QuestionTools:
    """Инструменты одного вопроса: ядро прокси плюс отправка таблицы. Для сервера MCP выглядит как Core."""

    def __init__(self, core: Core, caller: Caller, shelf: TableShelf, send: Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]) -> None:
        self._core = core
        self._caller = caller
        self._shelf = shelf
        self._send = send
        self.called: list[str] = []

    def list_tools(self) -> list[ToolSpec]:
        return [spec for spec in self._core.list_tools() if spec.read_only] + [SEND_TABLE]

    async def call_tool(self, name: str, arguments: dict[str, Any] | None, _caller: Caller) -> dict[str, Any]:
        """Кто спрашивает, известно по вопросу, поэтому сведения клиента о себе не используются."""
        self.called.append(name[:64])
        if name == SEND_TABLE.name:
            return await self._send(arguments or {})
        if all(spec.name != name for spec in self.list_tools()):
            raise ToolError("unknown_tool", "Такого инструмента нет.")
        return shorten(self._shelf.remember(await self._core.call_tool(name, arguments, self._caller)))


def shorten(result: dict[str, Any]) -> dict[str, Any]:
    rows = result.get("rows")
    if not isinstance(rows, list) or len(rows) <= ROWS_FOR_MODEL or "table" not in result:
        return result
    return {
        **result, "rows": rows[:ROWS_FOR_MODEL], "truncated": True,
        "table_rows": len(rows),
        "table_note": f"Здесь первые {ROWS_FOR_MODEL} строк из {len(rows)}. Целиком их отправит send_table.",
    }


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self) -> Iterator[None]:
        """Ctrl+C обрабатывает сам бот, а не временный сервер."""
        yield


@contextlib.asynccontextmanager
async def open_bridge(tools: QuestionTools, name: str) -> AsyncIterator[Bridge]:
    token = secrets.token_urlsafe(32)
    server = build_server(tools, "telegram-owner")  # type: ignore[arg-type]
    app = BearerTokenMiddleware(server.streamable_http_app(host="127.0.0.1"), token)
    web = _Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=2))
    task = asyncio.create_task(web.serve())
    try:
        while not web.started:
            if task.done():
                raise ToolError("bridge_failed", "Не удалось открыть локальный мост к 1С. Повторите вопрос.")
            await asyncio.sleep(0.01)
        port = web.servers[0].sockets[0].getsockname()[1]
        yield Bridge(name, f"http://127.0.0.1:{port}/mcp", token, tuple(spec.name for spec in tools.list_tools()))
    finally:
        web.should_exit = True
        await asyncio.gather(task, return_exceptions=True)
