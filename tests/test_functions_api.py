"""Второй вход: REST для function calling и описание OpenAPI. Права, ограничения и журнал те же, что у MCP."""
import json

import httpx2
import pytest

from incode_mcp.__main__ import build_http_app
from incode_mcp.http_auth import BearerTokenMiddleware
from incode_mcp.tools import TOOLS

TOKEN = "vymyshlennyj-token-tolko-dlya-testov-0123456789"
HEADERS = {"Authorization": f"Bearer {TOKEN}", "X-AI-Provider": "deepseek", "X-AI-Model": "deepseek-flash", "X-Client-Name": "test-app"}


@pytest.fixture
def client_for(make_core, settings):
    def _make(headers=HEADERS, **overrides) -> httpx2.AsyncClient:
        app = BearerTokenMiddleware(build_http_app(make_core(**overrides), settings), TOKEN)
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://127.0.0.1:8765", headers=headers)

    return _make


async def test_token_is_required(client_for, fake):
    async with client_for(headers={}) as client:
        for method, path in (("GET", "/v1/tools"), ("GET", "/openapi.json"), ("POST", "/v1/tools/get_info"), ("POST", "/v1/tool-calls")):
            assert (await client.request(method, path)).status_code == 401
    assert fake.requests == []


async def test_tools_in_openai_format(client_for):
    async with client_for() as client:
        tools = (await client.get("/v1/tools")).json()["tools"]
    assert [tool["function"]["name"] for tool in tools] == list(TOOLS)
    for tool in tools:
        assert tool["type"] == "function" and tool["function"]["parameters"]["type"] == "object" and tool["function"]["description"]


async def test_call_tool_and_journal(client_for, read_audit):
    async with client_for() as client:
        response = await client.post("/v1/tools/run_query", json={"query": "ВЫБРАТЬ 1"})
    assert response.status_code == 200 and response.json()["row_count"] == 2
    record = read_audit()[-1]
    assert (record["entry"], record["client"], record["model"], record["provider"]) == ("function", "test-app", "deepseek-flash", "deepseek")


@pytest.mark.parametrize(
    ("path", "body", "status", "code"),
    [
        ("/v1/tools/no_such_tool", {}, 404, "unknown_tool"),
        ("/v1/tools/run_query", {}, 400, "invalid_arguments"),
        ("/v1/tools/run_query", {"query": "ОШИБКА"}, 400, "query_error"),
        ("/v1/tools/run_query", [1], 400, "bad_request"),
        ("/v1/tool-calls", [], 400, "bad_request"),
        ("/v1/tool-calls", ["x"], 400, "bad_request"),
    ],
)
async def test_errors(client_for, path, body, status, code):
    async with client_for() as client:
        response = await client.post(path, json=body)
    assert response.status_code == status and response.json()["error"]["code"] == code


async def test_large_and_broken_body(client_for, fake):
    async with client_for() as client:
        assert (await client.post("/v1/tools/find", content=b"{" + b" " * 70_000)).status_code == 400
        assert (await client.post("/v1/tools/find", content=b"{oops")).status_code == 400
    assert fake.requests == []


async def test_tool_calls_round_trip(client_for):
    """Массив tool_calls из ответа модели превращается в готовые сообщения role=tool."""
    calls = [
        {"id": "a", "type": "function", "function": {"name": "report", "arguments": '{"report": "cash"}'}},
        {"id": "b", "type": "function", "function": {"name": "report", "arguments": "{плохо"}},
        {"id": "c", "type": "function", "function": {"name": "run_code", "arguments": "{}"}},
    ]
    async with client_for() as client:
        messages = (await client.post("/v1/tool-calls", json={"tool_calls": calls})).json()["messages"]
    assert [(m["role"], m["tool_call_id"]) for m in messages] == [("tool", "a"), ("tool", "b"), ("tool", "c")]
    assert json.loads(messages[0]["content"])["report"] == "cash"
    assert "invalid_arguments" in messages[1]["content"] and "unknown_tool" in messages[2]["content"]


async def test_openapi_document(client_for):
    async with client_for() as client:
        document = (await client.get("/openapi.json")).json()
    assert document["openapi"].startswith("3.1") and document["security"] == [{"token": []}]
    assert {path.rsplit("/", 1)[1] for path in document["paths"]} == set(TOOLS)
    for path in document["paths"].values():
        assert path["post"]["operationId"] in TOOLS


async def test_allowed_providers(client_for, fake):
    only_local = {"allowed_providers": frozenset({"local"})}
    async with client_for(**only_local) as client:
        refused = await client.post("/v1/tools/get_info", json={})
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "provider_not_allowed"
        assert (await client.post("/v1/tools/get_info", json={}, headers={"X-AI-Provider": "local"})).status_code == 200
        assert (await client.post("/v1/tools/get_info", json={}, headers={"X-AI-Provider": "неизвестный".encode()})).status_code == 400
    async with client_for(headers={"Authorization": f"Bearer {TOKEN}"}, **only_local) as client:
        assert (await client.post("/v1/tools/get_info", json={})).status_code == 403
