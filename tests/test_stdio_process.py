"""Транспорт stdio: прокси запускается отдельным процессом, как это делает Claude Code или Gemini CLI."""
import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters, types

from incode_mcp.tools import TOOLS

PROXY_DIR = Path(__file__).resolve().parents[1] / "proxy"


def server_parameters(**env: str) -> StdioServerParameters:
    base = {
        "PYTHONPATH": str(PROXY_DIR),
        "PYTHONIOENCODING": "utf-8",
        # Адрес, по которому никто не отвечает: проверяем запуск и протокол, а не 1С.
        "IMCP_ONEC_URL": "https://127.0.0.1:9/stand/hs/imcp",
        "IMCP_ONEC_USER": "вымышленный-пользователь",
        "IMCP_ONEC_PASSWORD": "вымышленный-пароль-только-для-тестов",
        "IMCP_ONEC_TIMEOUT": "3",
    }
    for key in ("SYSTEMROOT", "PATH", "TEMP", "TMP"):
        if key in os.environ:
            base[key] = os.environ[key]
    base.update(env)
    return StdioServerParameters(command=sys.executable, args=["-m", "incode_mcp", "stdio"], env=base, cwd=str(PROXY_DIR))


async def test_stdio_server_starts_and_lists_tools():
    info = types.Implementation(name="pytest-stdio-client", version="1.0")
    async with Client(server_parameters(), client_info=info) as client:
        tools = (await client.list_tools()).tools
        assert [tool.name for tool in tools] == list(TOOLS)
        result = await client.call_tool("get_info", {})
    assert result.is_error is True
    text = "".join(block.text for block in result.content)
    assert "unavailable" in text or "timeout" in text
    assert "вымышленный-пароль" not in text
