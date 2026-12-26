"""Транспорт streamable HTTP: токен в заголовке обязателен."""
import json
import socket
import threading
import time

import httpx2
import pytest
import uvicorn
from mcp import Client, types

from incode_mcp.http_auth import BearerTokenMiddleware
from incode_mcp.mcp_server import build_server
from incode_mcp.tools import TOOLS

TOKEN = "вымышленный-токен-только-для-тестов-0123456789"


class Recorder:
    def __init__(self) -> None:
        self.scopes: list[str] = []

    async def __call__(self, scope, receive, send) -> None:
        self.scopes.append(scope["type"])
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})


async def call(app, headers: list[tuple[bytes, bytes]]) -> tuple[int, bytes]:
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    await app({"type": "http", "method": "POST", "path": "/mcp", "headers": headers}, receive, send)
    return sent[0]["status"], sent[1]["body"]


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [(b"authorization", b"Bearer wrong")],
        [(b"authorization", TOKEN.encode("utf-8"))],
        [(b"authorization", ("Basic " + TOKEN).encode("utf-8"))],
        [(b"authorization", ("Bearer " + TOKEN + "x").encode("utf-8"))],
    ],
)
async def test_request_without_valid_token_is_stopped(headers):
    inner = Recorder()
    status, body = await call(BearerTokenMiddleware(inner, TOKEN), headers)
    assert status == 401
    assert inner.scopes == []
    assert TOKEN not in body.decode("utf-8")
    assert json.loads(body)["error"] == "unauthorized"


async def test_request_with_token_passes():
    inner = Recorder()
    status, _ = await call(BearerTokenMiddleware(inner, TOKEN), [(b"Authorization", ("Bearer " + TOKEN).encode("utf-8"))])
    assert status == 200
    assert inner.scopes == ["http"]


async def test_lifespan_passes_through():
    inner = Recorder()
    await BearerTokenMiddleware(inner, TOKEN)({"type": "lifespan"}, None, None)
    assert inner.scopes == ["lifespan"]


def test_empty_token_is_not_allowed():
    with pytest.raises(ValueError):
        BearerTokenMiddleware(Recorder(), "")


class BearerAuth(httpx2.Auth):
    def __init__(self, token: str) -> None:
        self._token = token

    def auth_flow(self, request):
        request.headers["Authorization"] = "Bearer " + self._token
        yield request


@pytest.fixture
def http_server(make_core):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    app = BearerTokenMiddleware(build_server(make_core(), "mcp-http").streamable_http_app(host="127.0.0.1"), TOKEN)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "сервер не запустился"
    yield f"http://127.0.0.1:{port}/mcp"
    server.should_exit = True
    thread.join(timeout=10)


async def test_real_http_call_with_token(http_server, read_audit):
    info = types.Implementation(name="pytest-http-client", version="1.0")
    async with Client(http_server, client_info=info, auth=BearerAuth(TOKEN)) as client:
        tools = (await client.list_tools()).tools
        assert [tool.name for tool in tools] == list(TOOLS)
        result = await client.call_tool("get_info", {})
    assert result.is_error is not True
    payload = json.loads("".join(block.text for block in result.content))
    assert payload["configuration"]["version"] == "3.5.3.10"
    record = read_audit()[-1]
    assert record["entry"] == "mcp-http"
    assert record["client"] == "pytest-http-client"


async def test_real_http_call_without_token_fails(http_server, fake):
    async with httpx2.AsyncClient(trust_env=False) as plain:
        response = await plain.post(
            http_server,
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
            headers={"Accept": "application/json, text/event-stream"},
        )
    assert response.status_code == 401
    assert fake.requests == []
