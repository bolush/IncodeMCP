"""Вход MCP: стандартный сервер на официальном SDK, без расширений под конкретного клиента.

Используется низкоуровневый Server: схемы параметров задаём сами (tools.py), чтобы они
оставались простыми и одинаковыми для MCP и для function calling.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from mcp import types
from mcp.server.lowlevel import Server

from . import __version__
from .core import Caller, Core, ToolError
from .tools import SERVER_INSTRUCTIONS

SERVER_NAME = "incode-mcp-1c"
CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"


def build_server(core: Core, entry: str, identify: Callable[[Any, str], Caller] | None = None) -> Server[Any]:
    """identify: кто звонит. По умолчанию клиент называет себя сам, шлюз берёт это из токена."""
    identify = identify or caller_from_context

    async def on_list_tools(ctx: Any, params: Any) -> types.ListToolsResult:
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=spec.name,
                    title=spec.title,
                    description=spec.description,
                    input_schema=spec.input_schema,
                    annotations=types.ToolAnnotations(
                        title=spec.title,
                        read_only_hint=spec.read_only,
                        destructive_hint=False,
                        idempotent_hint=spec.read_only,
                        open_world_hint=False,
                    ),
                )
                for spec in core.list_tools()
            ]
        )

    async def on_call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            result = await core.call_tool(params.name, params.arguments or {}, identify(ctx, entry))
        except ToolError as exc:
            return types.CallToolResult(
                content=[types.TextContent(type="text", text=f"Ошибка [{exc.code}]: {exc.message}")],
                is_error=True,
            )
        text = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
        return types.CallToolResult(content=[types.TextContent(type="text", text=text)])

    return Server(
        SERVER_NAME,
        version=__version__,
        title="Incode MCP для 1С",
        instructions=SERVER_INSTRUCTIONS,
        on_list_tools=on_list_tools,
        on_call_tool=on_call_tool,
    )


def caller_from_context(ctx: Any, entry: str) -> Caller:
    """Название и версия клиента: из рукопожатия (ревизии до 2025-11-25) или из _meta запроса (2026-07-28)."""
    name, version = "", ""

    meta = getattr(ctx, "meta", None)
    info = meta.get(CLIENT_INFO_META_KEY) if isinstance(meta, dict) else None
    if isinstance(info, dict):
        name, version = str(info.get("name", "")), str(info.get("version", ""))

    if not name:
        params = getattr(getattr(ctx, "session", None), "client_params", None)
        client_info = getattr(params, "client_info", None)
        if client_info is not None:
            name, version = str(client_info.name or ""), str(client_info.version or "")

    return Caller(entry=entry, client=name[:100] or "unknown", client_version=version[:50])
