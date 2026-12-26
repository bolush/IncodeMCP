"""Ядро прокси: единственное место, где выполняются инструменты.

Все входы (MCP, function calling, Telegram-бот) вызывают Core.call_tool, поэтому
проверка аргументов, режим «только чтение», лимиты и журнал у них общие.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

from jsonschema import Draft202012Validator

from . import __version__
from .audit import AuditLog
from .config import Settings
from .onec_client import OnecClient, OnecError
from .limits import RateLimiter
from .privacy import Anonymizer
from .profiles import Profiles
from .tools import TOOLS, ToolSpec


@dataclass(frozen=True)
class Caller:
    """Кто делает вызов. MCP-клиенты называют себя, но модель не сообщают: поле model у них пустое."""

    entry: str  # mcp-stdio | mcp-http | function | telegram
    client: str = "unknown"
    client_version: str = ""
    model: str = ""
    user: str = ""


class ToolError(Exception):
    """Отказ инструмента. Текст безопасно показывать модели и пользователю."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class Core:
    def __init__(self, settings: Settings, onec: OnecClient, profiles: Profiles, audit: AuditLog) -> None:
        self._settings = settings
        self._onec = onec
        self._profiles = profiles
        self._audit = audit
        self._tools: dict[str, ToolSpec] = dict(TOOLS)
        self._limiter = RateLimiter(settings.calls_per_minute)
        self._anonymizer = Anonymizer() if settings.anonymize else None

    def list_tools(self) -> list[ToolSpec]:
        return list(self._tools.values())

    async def call_tool(self, name: str, arguments: dict[str, Any] | None, caller: Caller) -> dict[str, Any]:
        arguments = arguments or {}
        started = time.monotonic()
        error: str | None = None
        rows: int | None = None
        try:
            spec = self._tools.get(name)
            if spec is None:
                raise ToolError("unknown_tool", "Такого инструмента нет.")
            if self._settings.read_only and not spec.read_only:
                raise ToolError("read_only_mode", "Включён режим «только чтение»: инструменты записи отключены.")
            problems = sorted(Draft202012Validator(spec.input_schema).iter_errors(arguments), key=lambda e: list(e.path))
            if problems:
                raise ToolError("invalid_arguments", "Неверные параметры: " + problems[0].message[:200])
            wait = self._limiter.acquire(caller.user or f"{caller.entry}/{caller.client}")
            if wait:
                raise ToolError("rate_limited", f"Слишком много вызовов подряд. Повтори через {wait} с.")
            handler = getattr(self, "_tool_" + name)
            try:
                result = await handler(arguments, caller)
                rows = count_rows(result)
                return result
            except OnecError as exc:
                raise ToolError(exc.code, exc.message) from None
        except ToolError as exc:
            error = exc.code
            raise
        except Exception:
            error = "internal_error"
            raise ToolError("internal_error", "Внутренняя ошибка прокси.") from None
        finally:
            self._audit.write(
                entry=caller.entry,
                client=caller.client,
                client_version=caller.client_version,
                model=caller.model,
                user=caller.user,
                tool=name[:64],
                arguments=arguments,
                rows=rows,
                duration_ms=int((time.monotonic() - started) * 1000),
                error=error,
            )

    async def _tool_get_info(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        raw = await self._onec.call("get_info", {}, _meta(caller))
        configuration = raw.get("configuration") or {}
        name = str(configuration.get("name", ""))
        version = str(configuration.get("version", ""))
        user = raw.get("user") or {}
        return {
            "configuration": {
                "name": name,
                "synonym": str(configuration.get("synonym", "")),
                "version": version,
                "vendor": str(configuration.get("vendor", "")),
            },
            "platform_version": str(raw.get("platform_version", "")),
            "compatibility_mode": normalize_compatibility(str(configuration.get("compatibility_mode", ""))),
            "run_mode": str(configuration.get("run_mode", "")),
            "profile": self._profiles.detect(name, version),
            "access": {
                "read_only": True,
                "user_is_admin": bool(user.get("is_admin", False)),
            },
            "product": {
                "proxy_version": __version__,
                "extension_version": str(raw.get("extension_version", "")),
                "api_version": str(raw.get("api_version", "")),
            },
        }

    async def _tool_list_objects(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._onec.call("list_objects", arguments, _meta(caller))

    async def _tool_describe_object(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._onec.call("describe_object", arguments, _meta(caller))

    async def _tool_run_query(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("run_query", arguments, caller)

    async def _tool_find(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("find", arguments, caller)

    async def _tool_get_object(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("get_object", arguments, caller)

    async def _tool_balances(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("balances", arguments, caller)

    async def _data_call(self, tool: str, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        """Инструменты, которые читают данные: таймаут запроса задают настройки, а не модель."""
        result = await self._onec.call(tool, {**arguments, "timeout": self._settings.query_timeout}, _meta(caller))
        if self._anonymizer is not None:
            result, hidden = self._anonymizer.clean_result(result)
            if hidden:
                result["anonymized"] = hidden
        return result


def count_rows(result: dict[str, Any]) -> int | None:
    """Число строк данных в ответе: для журнала."""
    for key in ("rows", "objects", "items"):
        if isinstance(result.get(key), list):
            return len(result[key])
    return None


def _meta(caller: Caller) -> dict[str, str]:
    return {
        "entry": caller.entry,
        "client": caller.client[:100],
        "client_version": caller.client_version[:50],
        "model": caller.model[:100],
    }


_COMPATIBILITY = re.compile(r"^(?:Версия|Version)(\d+)_(\d+)_(\d+)$")


def normalize_compatibility(value: str) -> str:
    """«Версия8_3_26» -> «8.3.26». Режим «не использовать» означает версию самой платформы."""
    match = _COMPATIBILITY.match(value.strip())
    if match:
        return ".".join(match.groups())
    if value.strip() in ("НеИспользовать", "Не использовать", "DontUse"):
        return "не используется"
    return value
