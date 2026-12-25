"""Проверка токена в заголовке Authorization для транспорта streamable HTTP.

OAuth 2 для шлюза с публичным адресом появится в срезе 9. Здесь статический токен
для клиентов во внутренней сети (Claude Code, Gemini CLI, LM Studio, Open WebUI).
"""
from __future__ import annotations

import hmac
import json
from typing import Any

UNAUTHORIZED_BODY = json.dumps(
    {"error": "unauthorized", "message": "Нужен заголовок Authorization: Bearer <токен>"}, ensure_ascii=False
).encode("utf-8")


class BearerTokenMiddleware:
    """ASGI-обёртка: без верного токена запрос до MCP-сервера не доходит."""

    def __init__(self, app: Any, token: str) -> None:
        if not token:
            raise ValueError("Пустой токен недопустим")
        self._app = app
        self._expected = ("Bearer " + token).encode("utf-8")

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http":
            await self._app(scope, receive, send)
            return

        supplied = b""
        for key, value in scope.get("headers") or []:
            if key.lower() == b"authorization":
                supplied = value
                break

        if hmac.compare_digest(supplied, self._expected):
            await self._app(scope, receive, send)
            return

        await send(
            {
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json; charset=utf-8"),
                    (b"www-authenticate", b"Bearer"),
                    (b"cache-control", b"no-store"),
                ],
            }
        )
        await send({"type": "http.response.body", "body": UNAUTHORIZED_BODY})
