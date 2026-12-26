"""Клиент внутреннего REST расширения 1С (HTTP-сервис imcp_API).

Правила:
- перенаправления не выполняются, системные прокси не используются;
- размер ответа ограничен;
- в текстах ошибок нет имён, паролей и адресов.
"""
from __future__ import annotations

import asyncio
import base64
import json
import ssl
from typing import Any

import httpx2

from .config import ConfigError, Settings
from .passthrough import TokenSigner


class OnecError(Exception):
    """Отказ или сбой на стороне 1С. Текст безопасно показывать модели и пользователю."""

    def __init__(self, code: str, message: str, status: int | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.status = status


def basic_auth_header(user: str, password: str) -> str:
    """Заголовок Basic в UTF-8: так его ждёт 1С, в том числе для имён на кириллице."""
    raw = f"{user}:{password}".encode("utf-8")
    return "Basic " + base64.b64encode(raw).decode("ascii")


def _trusted(ca_file: str) -> ssl.SSLContext:
    try:
        return ssl.create_default_context(cafile=ca_file)
    except (OSError, ssl.SSLError):
        raise ConfigError(f"IMCP_ONEC_CA_FILE: не удалось прочитать сертификат {ca_file}. Нужен файл PEM.") from None


class OnecClient:
    def __init__(
        self,
        settings: Settings,
        transport: httpx2.AsyncBaseTransport | None = None,
        signer: TokenSigner | None = None,
    ) -> None:
        self._signer = signer
        self._max_bytes = settings.max_response_bytes
        self._client = httpx2.AsyncClient(
            base_url=settings.onec_url + "/",
            headers={
                "Authorization": basic_auth_header(settings.onec_user, settings.onec_password),
                "Accept": "application/json",
            },
            verify=_trusted(settings.onec_ca_file) if settings.onec_ca_file else True,
            timeout=settings.onec_timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def ping(self) -> dict[str, Any]:
        return await self._request("GET", "v1/ping", None)

    async def call(
        self, tool: str, arguments: dict[str, Any], meta: dict[str, Any] | None = None, as_user: str = ""
    ) -> dict[str, Any]:
        """as_user: имя пользователя 1С, с чьими правами выполнить вызов. Пусто: сервисный пользователь."""
        headers = None
        if as_user:
            if self._signer is None:
                raise OnecError("passthrough_off", "Вход от имени сотрудника не настроен.")
            headers = {"Authorization": self._signer.authorization(as_user)}
        body = {"arguments": arguments, "meta": meta or {}}
        try:
            return await self._request("POST", f"v1/tool/{tool}", body, headers)
        except OnecError as error:
            # Файловая база изредка на миг теряет таблицы расширения. Чтение безопасно повторить один раз.
            if error.code != "internal_error" or tool.startswith("bot_"):
                raise
        await asyncio.sleep(0.3)
        return await self._request("POST", f"v1/tool/{tool}", body, headers)

    async def _request(
        self, method: str, path: str, body: dict[str, Any] | None, headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        try:
            async with self._client.stream(method, path, json=body, headers=headers) as response:
                chunks: list[bytes] = []
                size = 0
                async for chunk in response.aiter_bytes():
                    size += len(chunk)
                    if size > self._max_bytes:
                        raise OnecError("response_too_large", "Ответ 1С превышает допустимый размер.", response.status_code)
                    chunks.append(chunk)
                status = response.status_code
        except httpx2.TimeoutException:
            raise OnecError("timeout", "1С не ответила за отведённое время.") from None
        except httpx2.HTTPError:
            raise OnecError("unavailable", "Нет связи с HTTP-сервисом 1С.") from None
        return _parse(status, b"".join(chunks), as_employee=headers is not None)


def _parse(status: int, raw: bytes, as_employee: bool = False) -> dict[str, Any]:
    if 300 <= status < 400:
        raise OnecError("bad_response", "Сервер 1С ответил перенаправлением. Перенаправления не выполняются.", status)

    payload: Any = None
    try:
        payload = json.loads(raw.decode("utf-8-sig")) if raw else None
    except (UnicodeDecodeError, ValueError):
        payload = None

    if isinstance(payload, dict) and payload.get("ok") is True and isinstance(payload.get("result"), dict):
        if status != 200:
            raise OnecError("bad_response", "Неожиданный ответ HTTP-сервиса 1С.", status)
        return payload["result"]

    if isinstance(payload, dict) and payload.get("ok") is False and isinstance(payload.get("error"), dict):
        error = payload["error"]
        code = str(error.get("code") or "onec_error")[:64]
        message = str(error.get("message") or "1С вернула ошибку.")[:500]
        raise OnecError(code, message, status)

    if as_employee and status in (401, 402, 500):
        # Токен отклоняет сама платформа, до расширения запрос не доходит. Её текст наружу не отдаём.
        raise OnecError("employee_sign_in_failed", "1С не приняла вход сотрудника: доступ закрыт или вход по токену не настроен.", status)
    if status == 401:
        raise OnecError("auth_failed", "1С отклонила имя или пароль сервисного пользователя.", status)
    if status == 403:
        raise OnecError("forbidden", "У пользователя 1С нет права на сервис Incode MCP.", status)
    if status == 404:
        raise OnecError("not_found", "HTTP-сервис Incode MCP не найден: проверьте публикацию и расширение.", status)
    raise OnecError("bad_response", "Неожиданный ответ HTTP-сервиса 1С.", status)
