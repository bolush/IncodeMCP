"""Имитация Claude Code: тот же ввод, вывод и коды, что у claude -p, без модели и без интернета.

Запуск: python fake_claude.py СЦЕНАРИЙ.json <аргументы claude>. Сценарий задаёт тест, туда же пишется, как процесс вызвали.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path

INIT = {"type": "system", "subtype": "init", "session_id": "s-1", "apiKeySource": "none", "model": "claude-sonnet-5-6"}


def call_tool(url: str, token: str, name: str, arguments: dict) -> str:
    """Один вызов инструмента по streamable HTTP, как это делает клиент MCP."""
    import httpx2

    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}
    with httpx2.Client(timeout=30, trust_env=False) as client:
        def post(method: str, params: dict, number: int | None) -> dict:
            body = {"jsonrpc": "2.0", "method": method, "params": params, **({} if number is None else {"id": number})}
            response = client.post(url, json=body, headers=headers)
            if response.status_code >= 400:
                raise PermissionError(response.status_code)
            headers.setdefault("Mcp-Session-Id", response.headers.get("mcp-session-id", ""))
            data = [line[5:] for line in response.text.splitlines() if line.startswith("data:") and line[5:].strip()]
            return json.loads(data[-1] if data else response.text or "{}")

        hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "claude-code", "version": "0"}}
        post("initialize", hello, 1)
        headers["Mcp-Protocol-Version"] = "2025-06-18"
        post("notifications/initialized", {}, None)
        return post("tools/call", {"name": name, "arguments": arguments}, 2)["result"]["content"][0]["text"]


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    path, arguments = Path(sys.argv[1]), sys.argv[2:]
    scenario = json.loads(path.read_text(encoding="utf-8"))
    if arguments == ["--version"]:
        print("9.9.9 (Claude Code)")
        return 0
    if arguments == ["auth", "status"]:
        print(json.dumps(scenario.get("auth") or {
            "loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty", "subscriptionType": "max",
            "loginExpiresAt": "2030-01-01T00:00:00.000Z",
        }))
        return 0
    question = sys.stdin.buffer.read().decode("utf-8")
    config = json.loads(arguments[arguments.index("--mcp-config") + 1])
    (name, server), = config["mcpServers"].items()
    allowed = arguments[arguments.index("--allowedTools") + 1].split(",")
    seen = {"argv": arguments, "question": question, "env": dict(os.environ), "cwd": os.getcwd(), "pid": os.getpid()}
    path.with_suffix(".seen").write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    if text := scenario.get("stderr"):
        print(text, file=sys.stderr)
    for event in scenario.get("events") or [{**INIT, "tools": allowed, "mcp_servers": [{"name": name, "status": "connected"}]}]:
        print(json.dumps(event), flush=True)
    time.sleep(scenario.get("sleep", 0))
    text = scenario.get("text", "Готово")
    for tool, parameters in scenario.get("calls", []):
        token = os.environ[re.search(r"\$\{(\w+)\}", server["headers"]["Authorization"]).group(1)]
        text = text.replace("{result}", call_tool(server["url"], token, tool, parameters))
    result = {"type": "result", "subtype": "success", "is_error": False, "result": text, "num_turns": 2, "session_id": "s-1",
              "credential_expires_at": "2030-01-01T00:00:00.000Z", **(scenario.get("result") or {})}
    if scenario.get("result") is not False:
        print(json.dumps(result, ensure_ascii=False), flush=True)
    return int(scenario.get("code", 0))


if __name__ == "__main__":
    sys.exit(main())
