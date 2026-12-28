"""Клиент Telegram Bot API: только нужные методы. Описание: https://core.telegram.org/bots/api

Токен входит в адрес запроса, поэтому адреса и исходные исключения библиотеки наружу и в журнал не попадают.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx2

POLL_SECONDS = 50
MAX_TEXT = 3500  # предел Telegram 4096 знаков, запас на разметку и разницу в подсчёте
MAX_RETRY_AFTER = 60
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


class TelegramError(Exception):
    """status 0: нет связи. Текст безопасен для журнала."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"Telegram [{status}]: {message}")
        self.status = status
        self.message = message


class TelegramApi:
    def __init__(self, token: str, api_url: str, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._token = token
        self._client = httpx2.AsyncClient(
            base_url=f"{api_url}/bot{token}/",
            timeout=httpx2.Timeout(30.0, read=POLL_SECONDS + 20),
            follow_redirects=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get_me(self) -> dict[str, Any]:
        return await self._call("getMe", {})

    async def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"timeout": POLL_SECONDS, "allowed_updates": ["message"]}
        if offset is not None:
            body["offset"] = offset
        return await self._call("getUpdates", body)

    async def set_commands(self, commands: list[tuple[str, str]], chat_id: int | None = None) -> None:
        """chat_id: показать команды только в этом чате."""
        items = [{"command": name, "description": text} for name, text in commands]
        scope = {"type": "all_private_chats"} if chat_id is None else {"type": "chat", "chat_id": chat_id}
        await self._call("setMyCommands", {"commands": items, "scope": scope})

    async def typing(self, chat_id: int, action: str = "typing") -> None:
        await self._call("sendChatAction", {"chat_id": chat_id, "action": action})

    async def send_text(self, chat_id: int, text: str, keyboard: list[list[str]] | None = None) -> None:
        """Обычный текст без разметки: данные из базы не могут стать ссылкой или командой оформления.

        Предпросмотр ссылок выключен: иначе Telegram сам открыл бы адрес, подсунутый в текст из базы.
        """
        parts = split_text(text)
        for number, part in enumerate(parts):
            body: dict[str, Any] = {"chat_id": chat_id, "text": part, "link_preview_options": {"is_disabled": True}}
            if keyboard and number == len(parts) - 1:
                body["reply_markup"] = {
                    "keyboard": [[{"text": label} for label in row] for row in keyboard],
                    "resize_keyboard": True,
                    "is_persistent": True,
                }
            await self._call("sendMessage", body)

    async def send_file(self, chat_id: int, name: str, content: bytes, caption: str) -> None:
        data = {"chat_id": str(chat_id), "caption": caption[:1000]}
        await self._call("sendDocument", data, files={"document": (name, content, XLSX)})

    async def _call(self, method: str, body: dict[str, Any], files: Any = None) -> Any:
        for attempt in range(3):
            try:
                if files is None:
                    response = await self._client.post(method, json=body)
                else:
                    response = await self._client.post(method, data=body, files=files)
            except httpx2.HTTPError as exc:
                raise TelegramError(0, f"нет связи ({type(exc).__name__})") from None
            try:
                answer = response.json()
            except (json.JSONDecodeError, UnicodeDecodeError):
                raise TelegramError(response.status_code, "непонятный ответ") from None
            if isinstance(answer, dict) and answer.get("ok"):
                return answer.get("result")
            wait = ((answer.get("parameters") or {}) if isinstance(answer, dict) else {}).get("retry_after")
            if response.status_code == 429 and isinstance(wait, int) and wait <= MAX_RETRY_AFTER and attempt < 2:
                await asyncio.sleep(wait)
                continue
            text = str(answer.get("description", "") if isinstance(answer, dict) else "")[:200]
            raise TelegramError(response.status_code, text.replace(self._token, "***"))
        raise TelegramError(429, "слишком много сообщений")


def split_text(text: str, limit: int = MAX_TEXT) -> list[str]:
    """Делит длинный текст по строкам, а слишком длинную строку по длине."""
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current.strip():
        parts.append(current)
    return parts or ["(пусто)"]
