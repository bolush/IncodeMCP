"""Имитация HTTP-сервиса расширения 1С для тестов прокси.

Повторяет протокол расширения (ext/src) и его правила безопасности.
Все имена, пароли и данные здесь вымышленные.
"""
from __future__ import annotations

import base64
import json
from typing import Any

import httpx2

GOOD_USER = "ИИ_Чтение"
GOOD_PASSWORD = "Пр0верочный-пароль-только-для-тестов"
NO_PASSWORD_USER = "БезПароля"
NO_ROLE_USER = "БезРоли"
NO_ROLE_PASSWORD = "Другой-пар0ль-только-для-тестов"

INFO: dict[str, Any] = {
    "api_version": "1",
    "extension_version": "0.1.0",
    "extension_safe_mode": "Да",
    "configuration": {
        "name": "БухгалтерияДляКыргызстана",
        "synonym": "Бухгалтерия для Кыргызстана, редакция 3",
        "version": "3.5.3.10",
        "vendor": 'Фирма "1С"',
        "compatibility_mode": "Версия8_3_26",
        "run_mode": "Управляемое приложение",
    },
    "platform_version": "8.3.27.1688",
}


class FakeOnec:
    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {
            GOOD_USER: {"password": GOOD_PASSWORD, "role": True, "admin": False},
            NO_PASSWORD_USER: {"password": "", "role": True, "admin": True},
            NO_ROLE_USER: {"password": NO_ROLE_PASSWORD, "role": False, "admin": False},
        }
        self.requests: list[httpx2.Request] = []
        self.mode = "normal"  # normal | html | huge | redirect | timeout | down
        self.info: dict[str, Any] = json.loads(json.dumps(INFO))

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)

        if self.mode == "timeout":
            raise httpx2.ReadTimeout("timeout", request=request)
        if self.mode == "down":
            raise httpx2.ConnectError("down", request=request)
        if self.mode == "redirect":
            return httpx2.Response(302, headers={"Location": "https://evil.example/steal"})
        if self.mode == "html":
            return httpx2.Response(200, text="<html>Страница веб-сервера</html>")
        if self.mode == "huge":
            return httpx2.Response(200, content=b"x" * 5_000_000)

        user = self._authenticate(request)
        if user is None:
            return httpx2.Response(401, headers={"WWW-Authenticate": "Basic"})
        account = self.users[user]
        if not account["role"]:
            return httpx2.Response(403)
        if account["password"] == "":
            return _error(403, "password_required", "Пользователю 1С без пароля доступ через сервис запрещён.")

        path = request.url.path
        if request.method == "GET" and path.endswith("/v1/ping"):
            return _ok({"pong": True, "api_version": "1"})
        if request.method == "POST" and "/v1/tool/" in path:
            tool = path.rsplit("/", 1)[-1]
            if tool == "get_info":
                result = dict(self.info)
                result["user"] = {"name": user, "is_admin": account["admin"]}
                return _ok(result)
            return _error(404, "unknown_tool", "Неизвестный инструмент: " + tool)
        return httpx2.Response(404)

    def _authenticate(self, request: httpx2.Request) -> str | None:
        header = request.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return None
        try:
            user, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
        except (ValueError, UnicodeDecodeError):
            return None
        account = self.users.get(user)
        if account is None or account["password"] != password:
            return None
        return user


def _ok(result: dict[str, Any]) -> httpx2.Response:
    return httpx2.Response(200, json={"ok": True, "result": result})


def _error(status: int, code: str, message: str) -> httpx2.Response:
    return httpx2.Response(status, json={"ok": False, "error": {"code": code, "message": message}})
