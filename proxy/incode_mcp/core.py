"""Ядро прокси: единственное место, где выполняются инструменты.

Все входы (MCP, function calling, Telegram-бот) вызывают Core.call_tool, поэтому
проверка аргументов, режим «только чтение», лимиты и журнал у них общие.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from datetime import date
from typing import Any

from jsonschema import Draft202012Validator

from . import __version__, reports
from .audit import AuditLog
from .config import Settings
from .onec_client import OnecClient, OnecError
from .limits import RateLimiter
from .privacy import Anonymizer
from .profiles import Profile, Profiles
from .providers import PROVIDERS, provider_of_client
from .tools import TOOLS, ToolSpec


RECORD_LEVEL_NOTE = (
    "Включены ограничения на уровне записей: пользователь видит только разрешённые ему записи, остальные скрываются молча. "
    "Пустой ответ, ноль или итог могут быть неполными, предупреждай об этом."
)
PROFILE_TTL = 600  # секунд: после обновления конфигурации профиль определится заново


@dataclass(frozen=True)
class Caller:
    """Кто делает вызов. MCP-клиенты называют себя, но модель не сообщают: поле model у них пустое."""

    entry: str  # mcp-stdio | mcp-http | function | telegram
    client: str = "unknown"
    client_version: str = ""
    model: str = ""
    user: str = ""
    provider: str = ""  # код из providers.PROVIDERS, если вход знает его точно
    onec_user: str = ""  # проброс: с правами какого пользователя 1С выполнять. Пусто: сервисный пользователь
    no_model: bool = False  # ответ идёт человеку напрямую, ИИ-провайдер не участвует (кнопки бота)
    base: str = ""  # имя базы, если вход работает с несколькими: нужно в журнале
    question: str = ""  # номер вопроса, к которому относится вызов: связывает строки журнала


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
        self._profile: tuple[float, Profile] | None = None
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
            self._check_provider(caller)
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
                provider=caller.provider or provider_of_client(caller.client, dict(self._settings.client_providers)),
                user=caller.user,
                tool=name[:64],
                arguments=arguments,
                rows=rows,
                duration_ms=int((time.monotonic() - started) * 1000),
                error=error,
                base=caller.base,
                question=caller.question,
            )

    def _check_provider(self, caller: Caller) -> None:
        """Список разрешённых ИИ-провайдеров. Служебные входы (check, test) данные модели не отдают."""
        allowed = self._settings.allowed_providers
        if not allowed or caller.no_model or caller.entry in ("check", "test"):
            return
        provider = caller.provider or provider_of_client(caller.client, dict(self._settings.client_providers))
        if provider not in allowed:
            title = PROVIDERS[provider][0] if provider else f"клиент «{caller.client[:60]}», провайдер неизвестен"
            raise ToolError("provider_not_allowed", f"Настройки компании не разрешают отправлять данные: {title}.")

    async def _tool_get_info(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        raw = await self._onec.call("get_info", {}, _meta(caller), caller.onec_user)
        configuration = raw.get("configuration") or {}
        name = str(configuration.get("name", ""))
        version = str(configuration.get("version", ""))
        user = raw.get("user") or {}
        profile = self._remember_profile(raw)
        access: dict[str, Any] = {"read_only": True, "user_is_admin": bool(user.get("is_admin", False))}
        if raw.get("record_level_access"):
            access["record_level_access"] = RECORD_LEVEL_NOTE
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
            "profile": profile.summary(),
            "access": access,
            "product": {
                "proxy_version": __version__,
                "extension_version": str(raw.get("extension_version", "")),
                "api_version": str(raw.get("api_version", "")),
            },
        }

    async def _tool_list_objects(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._onec.call("list_objects", arguments, _meta(caller), caller.onec_user)

    async def _tool_describe_object(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._onec.call("describe_object", arguments, _meta(caller), caller.onec_user)

    async def _tool_run_query(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("run_query", arguments, caller)

    async def _tool_find(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        main = (await self._current_profile(caller)).find_objects
        if main and not arguments.get("objects"):
            # Сначала основные справочники профиля: быстрее и меньше лишнего. Не нашлось: все справочники.
            try:
                result = await self._data_call("find", {**arguments, "objects": list(main)}, caller)
                if result.get("items"):
                    return result
            except OnecError as exc:
                if exc.code != "object_not_found":  # справочник закрыт правилом клиента или правами
                    raise
        return await self._data_call("find", arguments, caller)

    async def _tool_get_object(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("get_object", arguments, caller)

    async def _tool_balances(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        return await self._data_call("balances", arguments, caller)

    async def _tool_report(self, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        profile = await self._current_profile(caller)
        report = profile.reports.get(arguments["report"])
        if report is None:
            available = ", ".join(profile.reports) or "нет"
            raise ToolError(
                "report_not_available",
                f"Для этой конфигурации такого готового отчёта нет. Доступны: {available}. Используй balances или run_query.",
            )
        try:
            start, end = reports.period(report, arguments, date.today())
            found = await self._search_for_report(report, str(arguments.get("search") or "").strip(), caller)
            text, parameters = reports.build_query(report, start, end, found, str(arguments.get("account") or "").strip())
        except reports.ReportError as exc:
            raise ToolError("invalid_arguments", str(exc)) from None
        # Общий итог приходит отдельной строкой, поэтому лимит на одну больше.
        limit = min(max(arguments.get("limit", 50), 1) + 1, 1000)
        query: dict[str, Any] = {"query": text, "parameters": parameters, "limit": limit}
        return reports.shape(report, start, end, await self._data_call("run_query", query, caller))

    async def _search_for_report(self, report: Any, search: str, caller: Caller) -> list[str] | None:
        if not search:
            return None
        if not report.search_objects:
            raise reports.ReportError(f"У отчёта {report.name} нет отбора по названию.")
        query = {"text": search, "objects": list(report.search_objects), "limit": 100}
        found = [item["ref"] for item in (await self._data_call("find", query, caller)).get("items", []) if item.get("ref")]
        if not found:
            raise ToolError("nothing_found", f"По тексту «{search[:100]}» ничего не найдено. Сократи слово до основы.")
        return found

    async def profile(self, caller: Caller) -> Profile:
        """Профиль конфигурации: какие готовые отчёты есть у этой базы."""
        try:
            return await self._current_profile(caller)
        except OnecError as exc:
            raise ToolError(exc.code, exc.message) from None

    async def _current_profile(self, caller: Caller) -> Profile:
        if self._profile is None or time.monotonic() - self._profile[0] > PROFILE_TTL:
            self._remember_profile(await self._onec.call("get_info", {}, _meta(caller), caller.onec_user))
        assert self._profile is not None
        return self._profile[1]

    def _remember_profile(self, info: dict[str, Any]) -> Profile:
        configuration = info.get("configuration") or {}
        profile = self._profiles.detect(str(configuration.get("name", "")), str(configuration.get("version", "")))
        self._profile = (time.monotonic(), profile)
        return profile

    async def _data_call(self, tool: str, arguments: dict[str, Any], caller: Caller) -> dict[str, Any]:
        """Инструменты, которые читают данные: таймаут запроса задают настройки, а не модель."""
        result = await self._onec.call(tool, {**arguments, "timeout": self._settings.query_timeout}, _meta(caller), caller.onec_user)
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
