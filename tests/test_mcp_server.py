"""Вход MCP: проверка через официальный клиент SDK, сервер подключается в памяти."""
import json

import pytest
from mcp import Client, types

from incode_mcp.mcp_server import build_server
from incode_mcp.tools import SERVER_INSTRUCTIONS, TOOLS

CLIENT_INFO = types.Implementation(name="pytest-client", version="9.9")


def text_of(result) -> str:
    return "".join(block.text for block in result.content if block.type == "text")


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_list_tools(make_core, mode):
    async with Client(build_server(make_core(), "mcp-stdio"), client_info=CLIENT_INFO, mode=mode) as client:
        tools = (await client.list_tools()).tools
        assert [tool.name for tool in tools] == list(TOOLS)
        info = tools[0]
        assert info.input_schema == TOOLS["get_info"].input_schema
        assert info.description == TOOLS["get_info"].description
        assert info.annotations.read_only_hint is True
        assert info.annotations.destructive_hint is False


async def test_both_protocol_eras_are_served(make_core):
    server = build_server(make_core(), "mcp-stdio")
    async with Client(server, client_info=CLIENT_INFO, mode="auto") as modern:
        modern_version = modern.protocol_version
    async with Client(server, client_info=CLIENT_INFO, mode="legacy") as legacy:
        legacy_version = legacy.protocol_version
    assert modern_version >= "2026-07-28"
    assert legacy_version <= "2025-11-25"


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_call_get_info(make_core, read_audit, mode):
    async with Client(build_server(make_core(), "mcp-stdio"), client_info=CLIENT_INFO, mode=mode) as client:
        result = await client.call_tool("get_info", {})
    assert result.is_error is not True
    info = json.loads(text_of(result))
    assert info["configuration"]["name"] == "БухгалтерияДляКыргызстана"
    assert info["profile"]["id"] == "bp_kg_3"

    record = read_audit()[-1]
    assert record["entry"] == "mcp-stdio"
    assert record["client"] == "pytest-client"
    assert record["client_version"] == "9.9"
    assert record["tool"] == "get_info"


async def test_error_is_returned_as_tool_error(make_core):
    async with Client(build_server(make_core(), "mcp-stdio"), client_info=CLIENT_INFO) as client:
        result = await client.call_tool("run_code", {"code": "Сообщить(1)"})
    assert result.is_error is True
    assert "unknown_tool" in text_of(result)


async def test_server_sends_instructions(make_core):
    async with Client(build_server(make_core(), "mcp-stdio"), client_info=CLIENT_INFO, mode="legacy") as client:
        assert client.instructions == SERVER_INSTRUCTIONS
