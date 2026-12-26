"""Имитация HTTP-сервиса расширения 1С для тестов прокси.

Повторяет протокол расширения (ext/src) и его правила безопасности.
Все имена, пароли и данные здесь вымышленные.
"""
from __future__ import annotations

import base64
import json
from typing import Any

import httpx2
import jwt

GOOD_USER = "ИИ_Чтение"
GOOD_PASSWORD = "Пр0верочный-пароль-только-для-тестов"
NO_PASSWORD_USER = "БезПароля"
NO_ROLE_USER = "БезРоли"
NO_ROLE_PASSWORD = "Другой-пар0ль-только-для-тестов"
EMPLOYEE = "Вымышлев Иван"
OTHER_EMPLOYEE = "Примерова Анна"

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


REF = "Справочник.Контрагенты:11111111-2222-3333-4444-555555555555"

OBJECTS: list[dict[str, str]] = [
    {"object": "Справочник.Контрагенты", "title": "Контрагенты", "kind": "catalog"},
    {"object": "Справочник.ДоговорыКонтрагентов", "title": "Договоры", "kind": "catalog"},
    {"object": "Документ.РеализацияТоваровУслуг", "title": "Реализация (акт, накладная)", "kind": "document"},
]


class FakeOnec:
    def __init__(self) -> None:
        self.users: dict[str, dict[str, Any]] = {
            GOOD_USER: {"password": GOOD_PASSWORD, "role": True, "admin": False},
            NO_PASSWORD_USER: {"password": "", "role": True, "admin": True},
            NO_ROLE_USER: {"password": NO_ROLE_PASSWORD, "role": False, "admin": False},
            EMPLOYEE: {"password": "x", "role": True, "admin": False, "token": True},
            OTHER_EMPLOYEE: {"password": "x", "role": True, "admin": False, "token": True},
        }
        self.public_key: str | None = None  # сертификат из файла публикации
        self.codes: dict[str, str] = {}  # одноразовый код: пользователь
        self.links: dict[str, str] = {}  # номер в Telegram: пользователь
        self.calls: list[tuple[str, str]] = []  # (пользователь 1С, инструмент)
        self.requests: list[httpx2.Request] = []
        self.mode = "normal"  # normal | html | huge | redirect | timeout | down
        self.columns: list[str] = ["Контрагент", "Сумма"]
        self.items: list[dict[str, str]] = [{"object": "Справочник.Контрагенты", "ref": REF, "title": "Вымышленный контрагент"}]
        self.rows: list[list[Any]] = [["Вымышленный контрагент", 100.5], ["Другой вымышленный", 7]]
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

        if request.headers.get("Authorization", "").startswith("Bearer "):
            user = self._by_token(request.headers["Authorization"][7:])
            if user is None:
                return httpx2.Response(402, text="<exception>Цифровая подпись токена доступа недействительна</exception>")
        else:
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
            self.calls.append((user, tool))
            if tool == "get_info":
                result = dict(self.info)
                result["user"] = {"name": user, "is_admin": account["admin"]}
                return _ok(result)
            arguments = json.loads(request.content)["arguments"]
            if tool in ("bot_link", "bot_user"):
                if user != GOOD_USER:
                    return _error(400, "forbidden", "Нужна роль службы бота.")
                number = arguments["telegram_id"]
                if tool == "bot_link" and arguments["code"] in self.codes:
                    self.links[number] = self.codes.pop(arguments["code"])
                    return _ok({"linked": True, "user": self.links[number]})
                known = self.links.get(number, "") if tool == "bot_user" else ""
                return _ok({"linked": bool(known), "user": known})
            if tool == "list_objects":
                return _ok(_list_objects(arguments))
            if tool == "describe_object":
                for item in OBJECTS:
                    if item["object"].lower() == arguments["object"].strip().lower():
                        return _ok({**item, "attributes": [], "query_tables": [item["object"]]})
                return _error(400, "object_not_found", "Объект не найден или нет права на чтение.")
            if tool == "run_query":
                if "ОШИБКА" in arguments["query"]:
                    return _error(400, "query_error", "Ошибка в запросе: поле не найдено")
                rows = self.rows[: arguments.get("limit", 200)]
                result = {"columns": self.columns, "rows": rows, "row_count": len(rows), "truncated": len(rows) < len(self.rows)}
                if not rows and self.info.get("record_level_access"):
                    result["access_note"] = "Пусто: данных нет или они скрыты правами."
                return _ok(result)
            if tool == "find":
                return _ok({"items": self.items, "truncated": False})
            if tool == "get_object":
                if arguments["ref"] != REF:
                    return _error(400, "object_not_found", "Ссылка не распознана или нет права на чтение.")
                return _ok({"object": "Справочник.Контрагенты", "ref": REF, "title": "Вымышленный контрагент", "fields": {}, "tabular_sections": []})
            if tool == "balances":
                return _ok({"register": arguments["register"], "columns": ["Остаток"], "rows": [[42]], "row_count": 1, "truncated": False})
            return _error(404, "unknown_tool", "Неизвестный инструмент: " + tool)
        return httpx2.Response(404)

    def _by_token(self, token: str) -> str | None:
        try:
            claims = jwt.decode(token, self.public_key or "", algorithms=["RS256"], audience="imcp", issuer="incode-mcp")
        except Exception:
            return None
        return claims["sub"] if self.users.get(claims["sub"], {}).get("token") else None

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


def _list_objects(arguments: dict[str, Any]) -> dict[str, Any]:
    kind = arguments.get("kind", "any")
    words = arguments.get("filter", "").lower().split()
    found = [
        item
        for item in OBJECTS
        if kind in ("any", item["kind"]) and all(word in (item["object"] + " " + item["title"]).lower() for word in words)
    ]
    only_count = kind == "any" and not words
    offset, limit = arguments.get("offset", 0), arguments.get("limit", 50)
    page = [] if only_count else found[offset : offset + limit]
    kinds = [{"kind": k, "title": k, "count": sum(i["kind"] == k for i in found)} for k in sorted({i["kind"] for i in found})]
    return {"total": len(found), "kinds": kinds, "objects": page, "has_more": not only_count and len(found) > offset + len(page)}


def _ok(result: dict[str, Any]) -> httpx2.Response:
    return httpx2.Response(200, json={"ok": True, "result": result})


def _error(status: int, code: str, message: str) -> httpx2.Response:
    return httpx2.Response(status, json={"ok": False, "error": {"code": code, "message": message}})
