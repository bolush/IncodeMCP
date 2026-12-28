"""Имитация Telegram Bot API: выдаёт обновления и запоминает всё, что отправил бот."""
from __future__ import annotations

import json
from email.parser import BytesParser
from email.policy import default
from typing import Any

import httpx2

TOKEN = "123456789:TEST-token-tolko-dlya-testov-0000"


class FakeTelegram:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []  # sendMessage и sendDocument
        self.methods: list[str] = []
        self.queue: list[list[dict[str, Any]]] = []
        self.offsets: list[int | None] = []
        self.failures: list[httpx2.Response] = []

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    @property
    def texts(self) -> list[str]:
        return [item.get("text") or item.get("caption", "") for item in self.sent]

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        prefix, method = request.url.path.rsplit("/", 1)
        if prefix != f"/bot{TOKEN}":
            return httpx2.Response(401, json={"ok": False, "error_code": 401, "description": "Unauthorized"})
        self.methods.append(method)
        if self.failures and method != "sendChatAction":
            return self.failures.pop(0)
        if method == "getUpdates":
            self.offsets.append(json.loads(request.content).get("offset"))
            if not self.queue:
                return httpx2.Response(401, json={"ok": False, "description": "конец сценария"})
            return _ok(self.queue.pop(0))
        if method == "getMe":
            return _ok({"id": 1, "is_bot": True, "username": "imcp_test_bot"})
        if method == "sendMessage":
            self.sent.append(json.loads(request.content))
        if method == "sendDocument":
            self.sent.append(_multipart(request))
        return _ok(True)


def update(text: str | None, sender: int = 501, number: int = 1, chat_type: str = "private", chat: int | None = None, sent: int = 0) -> dict[str, Any]:
    message: dict[str, Any] = {
        "message_id": number,
        "from": {"id": sender, "is_bot": False, "first_name": "Тест"},
        "chat": {"id": chat if chat is not None else sender, "type": chat_type},
        "date": sent,
    }
    if text is not None:
        message["text"] = text
    return {"update_id": number, "message": message}


def _ok(result: Any) -> httpx2.Response:
    return httpx2.Response(200, json={"ok": True, "result": result})


def _multipart(request: httpx2.Request) -> dict[str, Any]:
    raw = b"Content-Type: " + request.headers["Content-Type"].encode() + b"\r\n\r\n" + request.content
    fields: dict[str, Any] = {}
    for part in BytesParser(policy=default).parsebytes(raw).iter_parts():
        name = part.get_param("name", header="content-disposition")
        content = part.get_payload(decode=True)
        if part.get_filename():
            fields["file_name"], fields["file"] = part.get_filename(), content
        else:
            fields[name] = content.decode("utf-8")
    return fields
