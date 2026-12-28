"""Запуск локального Claude Code: подписка вместо API, ничего лишнего, понятные отказы. Процесс настоящий, модель имитация."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import httpx2
import pytest
from fake_claude import INIT, call_tool

from incode_bot.bridge import QuestionTools, open_bridge
from incode_bot.chat import TableShelf
from incode_bot.claude_code import Bridge, ClaudeCode, ClaudeError, find_claude

from incode_mcp.core import Caller

BRIDGE = Bridge("baza_1", "http://127.0.0.1:9/mcp", "sekret-mosta", ("get_info", "report"))
READY = {**INIT, "tools": ["mcp__baza_1__report"], "mcp_servers": [{"name": "baza_1", "status": "connected"}]}


@pytest.fixture
def claude(tmp_path):
    def _make(timeout: float = 30.0, environ: dict | None = None, **scenario) -> ClaudeCode:
        path = tmp_path / "scenario.json"
        path.write_text(json.dumps(scenario), encoding="utf-8")
        command = [sys.executable, str(Path(__file__).with_name("fake_claude.py")), str(path)]
        made = ClaudeCode(tmp_path / "work", timeout=timeout, environ={**os.environ, **(environ or {})}, command=command)
        made.seen = lambda: json.loads(path.with_suffix(".seen").read_text(encoding="utf-8"))
        made.started = lambda: path.with_suffix(".seen").exists()
        return made

    return _make


async def test_question_goes_through_subscription(claude):
    keys = {"ANTHROPIC_API_KEY": "k", "ANTHROPIC_AUTH_TOKEN": "k", "ANTHROPIC_BASE_URL": "https://x", "CLAUDE_CODE_USE_BEDROCK": "1",
            "OPENAI_API_KEY": "k", "IMCP_ONEC_PASSWORD": "k", "IMCP_TELEGRAM_TOKEN": "k"}
    runner = claude(environ=keys, text="Ответ")
    reply = await runner.ask("Сколько денег в кассе?", "Правила", BRIDGE)
    seen = runner.seen()
    assert (reply.text, reply.session, reply.key_source) == ("Ответ", "s-1", "none")
    assert seen["question"] == "Сколько денег в кассе?"
    assert not set(keys) & set(seen["env"]), "ключи и пароли не должны доходить до процесса"
    line = " ".join(seen["argv"])
    assert "касс" not in line and "sekret-mosta" not in line, "вопрос и ключ моста не видны в списке процессов"
    options = dict(zip(seen["argv"], seen["argv"][1:]))
    assert (options["--tools"], options["--setting-sources"], options["--permission-mode"]) == ("", "", "dontAsk")
    assert options["--allowedTools"] == "mcp__baza_1__get_info,mcp__baza_1__report"
    assert "--strict-mcp-config" in seen["argv"] and "--bare" not in seen["argv"] and "--resume" not in seen["argv"]


async def test_conversation_continues(claude):
    runner = claude()
    await runner.ask("А за январь?", "Правила", BRIDGE, session="s-1")
    argv = runner.seen()["argv"]
    assert argv[argv.index("--resume") + 1] == "s-1"


@pytest.mark.parametrize("auth", [
    {"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"},
    {"loggedIn": True, "authMethod": "api_key", "apiProvider": "firstParty"},
    {"loggedIn": True, "authMethod": "console", "apiProvider": "firstParty"},
    {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "bedrock"},
])
async def test_without_subscription_question_is_not_sent(claude, auth):
    runner = claude(auth=auth)
    with pytest.raises(ClaudeError) as caught:
        await runner.ask("Вопрос", "Правила", BRIDGE)
    assert caught.value.code == "not_authorized" and "/login" in caught.value.message
    assert not runner.started(), "процесс с вопросом не запускался"


@pytest.mark.parametrize("scenario, code, words", [
    ({"events": [{**READY, "apiKeySource": "ANTHROPIC_API_KEY"}], "sleep": 20}, "api_key", "не по подписке"),
    ({"events": [{**READY, "apiKeySource": "/login managed key"}], "sleep": 20}, "api_key", "не по подписке"),
    ({"events": [READY, {"type": "rate_limit_event", "rate_limit_info": {"isUsingOverage": True}}], "sleep": 20}, "extra_usage", "платные кредиты"),
    ({"events": [{**READY, "mcp_servers": [{"name": "baza_1", "status": "failed"}]}], "sleep": 20}, "no_tools", "инструментам 1С"),
    ({"events": [{**READY, "mcp_servers": []}], "sleep": 20}, "no_tools", "инструментам 1С"),
    ({"events": [{**READY, "tools": ["Bash"]}], "sleep": 20}, "extra_tools", "лишние инструменты"),
    ({"events": [READY, {"type": "assistant", "error": "authentication_failed"}], "code": 1,
      "result": {"is_error": True, "result": "Not logged in · Please run /login"}}, "not_authorized", "не переключается"),
    ({"events": [READY, {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 1798448400}}], "code": 1,
      "result": {"is_error": True, "result": "limit"}}, "limit", "Обновится"),
    ({"events": [READY, {"type": "assistant", "error": "server_error"}], "code": 1,
      "result": {"is_error": True, "result": "API Error: Connection refused (ECONNREFUSED)"}}, "no_internet", "интернет"),
    ({"result": {"subtype": "error_max_turns", "is_error": True}}, "too_many_steps", "Уточните"),
    ({"result": {"is_error": True, "result": "Overloaded", "api_error_status": 529}, "code": 1}, "claude_failed", "через минуту"),
    ({"stderr": "No conversation found with session ID: s-1", "code": 1, "events": [{}],
      "result": {"subtype": "error_during_execution", "is_error": True, "result": None}}, "session_lost", ""),
    ({"result": False, "code": 3}, "claude_broken", "код 3"),
    ({"text": " "}, "empty", "пустой"),
])
async def test_refusals_are_explained(claude, scenario, code, words):
    with pytest.raises(ClaudeError) as caught:
        await claude(**scenario).ask("Вопрос", "Правила", BRIDGE)
    assert caught.value.code == code and words in caught.value.message


async def test_slow_answer_is_stopped(claude):
    runner = claude(timeout=2.5, sleep=60)
    with pytest.raises(ClaudeError) as caught:
        await runner.ask("Вопрос", "Правила", BRIDGE)
    assert caught.value.code == "timeout"
    if os.name == "nt":
        import subprocess

        out = subprocess.run(["tasklist", "/FI", f"PID eq {runner.seen()['pid']}", "/NH"], capture_output=True, text=True, errors="replace").stdout
        assert str(runner.seen()["pid"]) not in out, "процесс должен быть остановлен"


async def test_no_claude_on_computer(tmp_path):
    with pytest.raises(ClaudeError) as caught:
        await ClaudeCode(tmp_path, exe=str(tmp_path / "нет.exe")).login()
    assert caught.value.code == "no_claude"


def test_newest_extension_is_found(tmp_path):
    name = "claude.exe" if os.name == "nt" else "claude"
    for version in ("2.1.99", "2.1.358", "2.1.36"):
        folder = tmp_path / ".vscode" / "extensions" / f"anthropic.claude-code-{version}-win32-x64" / "resources" / "native-binary"
        folder.mkdir(parents=True)
        (folder / name).write_bytes(b"")
    (tmp_path / ".vscode" / "extensions" / "anthropic.claude-code-3.0.0-win32-x64").mkdir()  # обновление не докачано
    assert "2.1.358" in str(find_claude(home=tmp_path))
    own = tmp_path / "own.exe"
    own.write_bytes(b"")
    assert find_claude(str(own), tmp_path) == own


# --- мост


@pytest.fixture
def tools(make_core):
    async def send(arguments):
        return {"sent": True}

    return QuestionTools(make_core(), Caller(entry="telegram-owner", base="TEST", question="q-1"), TableShelf(), send)


async def test_bridge_is_local_and_needs_token(tools):
    async with open_bridge(tools, "baza_1") as bridge, httpx2.AsyncClient(trust_env=False) as client:
        assert bridge.url.startswith("http://127.0.0.1:")
        for headers in ({}, {"Authorization": "Bearer drugoy"}):
            assert (await client.post(bridge.url, json={}, headers=headers)).status_code == 401
    async with httpx2.AsyncClient(trust_env=False) as client:
        with pytest.raises(httpx2.HTTPError):
            await client.post(bridge.url, json={})


async def test_claude_reaches_1c_through_bridge(claude, tools, read_audit):
    async with open_bridge(tools, "baza_1") as bridge:
        reply = await claude(calls=[["find", {"text": "вымышленный"}]], text="{result}").ask("Найди", "Правила", bridge)
    assert "Вымышленный контрагент" in reply.text and tools.called == ["find"]
    record = read_audit()[-1]
    assert (record["tool"], record["base"], record["question"]) == ("find", "TEST", "q-1")


async def test_unknown_tool_is_refused(tools):
    import asyncio

    async with open_bridge(tools, "baza_1") as bridge:
        text = await asyncio.to_thread(call_tool, bridge.url, bridge.token, "delete_all", {})
    assert "unknown_tool" in text
