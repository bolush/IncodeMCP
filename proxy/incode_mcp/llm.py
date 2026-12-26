"""Модели для бота и команды ask: Claude через официальный SDK, остальные через протокол OpenAI Chat Completions.

Диалог ведётся только дозаписью: ответ модели возвращается ей без изменений. Это требуют и Claude
(блоки размышлений), и DeepSeek (reasoning_content при вызове инструментов, иначе ошибка 400:
https://api-docs.deepseek.com/guides/thinking_mode).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx2

from .config import Settings
from .tools import ToolSpec

MAX_TOKENS = 16000
# Модели Claude, у которых запрос может отклонить фильтр безопасности: повтор на запасной модели делает сам API.
_WITH_FALLBACK = ("claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6", "claude-fable-5")


class ModelError(Exception):
    """Сбой модели. Текст безопасно показывать пользователю: ключей и адресов в нём нет."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None: модель прислала не JSON-объект


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass
class Step:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)


class Conversation(Protocol):
    async def ask(self, text: str) -> Step: ...

    async def results(self, results: list[ToolResult]) -> Step: ...


class Model(Protocol):
    name: str
    provider: str

    def conversation(self, system: str, tools: list[ToolSpec]) -> Conversation: ...

    async def aclose(self) -> None: ...


def build_model(settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> Model:
    if not settings.ai_provider:
        raise ModelError("model_not_configured", "Модель не настроена: задайте IMCP_AI_PROVIDER.")
    if settings.ai_provider == "anthropic":
        return ClaudeModel(settings, transport)
    return OpenAIModel(settings, transport)


# --- Claude ---


class ClaudeModel:
    provider = "anthropic"

    def __init__(self, settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        try:
            import anthropic
        except ImportError:
            raise ModelError("model_not_configured", "Для Claude установите пакет: pip install incode-mcp[bot]") from None
        self.name = settings.ai_model
        self._sdk = anthropic
        options: dict[str, Any] = {"timeout": settings.ai_timeout}
        if settings.ai_api_key:
            options["api_key"] = settings.ai_api_key
        if settings.ai_base_url:
            options["base_url"] = settings.ai_base_url
        if transport is not None:
            options["http_client"] = anthropic.DefaultAsyncHttpxClient(transport=transport)
        self.client = anthropic.AsyncAnthropic(**options)

    def conversation(self, system: str, tools: list[ToolSpec]) -> Conversation:
        return _ClaudeConversation(self, system, tools)

    async def aclose(self) -> None:
        await self.client.close()

    async def send(self, request: dict[str, Any]) -> Any:
        sdk = self._sdk
        try:
            return await self.client.beta.messages.create(**request)
        except (sdk.AuthenticationError, sdk.PermissionDeniedError):
            raise ModelError("model_auth", "Модель отклонила ключ API.") from None
        except sdk.NotFoundError:
            raise ModelError("model_not_found", f"Модель «{self.name}» недоступна.") from None
        except sdk.RateLimitError:
            raise ModelError("model_busy", "Превышен лимит запросов к модели. Повторите позже.") from None
        except sdk.APIStatusError as exc:
            raise ModelError("model_error", f"Модель вернула ошибку {exc.status_code}.") from None
        except sdk.APIConnectionError:
            raise ModelError("model_unavailable", "Нет связи с моделью.") from None


class _ClaudeConversation:
    def __init__(self, model: ClaudeModel, system: str, tools: list[ToolSpec]) -> None:
        self._model = model
        self._messages: list[dict[str, Any]] = []
        self._request: dict[str, Any] = {
            "model": model.name,
            "max_tokens": MAX_TOKENS,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "tools": [{"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools],
        }
        if not model.name.startswith("claude-haiku-4"):
            self._request["output_config"] = {"effort": "medium"}
        if model.name.startswith(_WITH_FALLBACK):
            self._request["betas"] = ["server-side-fallback-2026-07-01"]
            self._request["fallbacks"] = "default"

    async def ask(self, text: str) -> Step:
        self._messages.append({"role": "user", "content": text})
        return await self._next()

    async def results(self, results: list[ToolResult]) -> Step:
        blocks = [
            {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error} for r in results
        ]
        self._messages.append({"role": "user", "content": blocks})
        return await self._next()

    async def _next(self) -> Step:
        response = await self._model.send({**self._request, "messages": self._messages})
        reason = response.stop_reason
        if reason == "refusal":
            raise ModelError("model_refusal", "Модель отказалась отвечать на этот вопрос.")
        if reason == "max_tokens":
            raise ModelError("model_cut", "Ответ модели слишком длинный. Уточните вопрос.")
        if reason not in ("end_turn", "tool_use"):
            raise ModelError("model_error", "Модель остановилась, не закончив ответ.")
        self._messages.append({"role": "assistant", "content": response.content})
        step = Step(text="\n".join(block.text for block in response.content if block.type == "text").strip())
        if reason == "tool_use":
            step.calls = [
                ToolCall(block.id, block.name, block.input if isinstance(block.input, dict) else None)
                for block in response.content
                if block.type == "tool_use"
            ]
        return step


# --- OpenAI Chat Completions: DeepSeek, OpenAI, локальные серверы (LM Studio, Ollama, vLLM) ---


def function_tools(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    """Инструменты в формате OpenAI function calling."""
    return [
        {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.input_schema}}
        for t in tools
    ]


class OpenAIModel:
    def __init__(self, settings: Settings, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self.name = settings.ai_model
        self.provider = settings.ai_provider
        headers = {"Authorization": f"Bearer {settings.ai_api_key}"} if settings.ai_api_key else {}
        self._client = httpx2.AsyncClient(
            base_url=settings.ai_base_url.rstrip("/") + "/",
            headers=headers,
            timeout=settings.ai_timeout,
            follow_redirects=False,
            trust_env=False,
            transport=transport,
        )

    def conversation(self, system: str, tools: list[ToolSpec]) -> Conversation:
        return _OpenAIConversation(self, system, tools)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send(self, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self._client.post("chat/completions", json=body)
        except httpx2.TimeoutException:
            raise ModelError("model_unavailable", "Модель не ответила за отведённое время.") from None
        except httpx2.HTTPError:
            raise ModelError("model_unavailable", "Нет связи с моделью.") from None
        status = response.status_code
        if status in (401, 403):
            raise ModelError("model_auth", "Модель отклонила ключ API.")
        if status == 402:
            raise ModelError("model_balance", "На счёте у поставщика модели закончились деньги.")
        if status == 404:
            raise ModelError("model_not_found", f"Модель «{self.name}» недоступна.")
        if status == 429:
            raise ModelError("model_busy", "Превышен лимит запросов к модели. Повторите позже.")
        if status != 200:
            raise ModelError("model_error", f"Модель вернула ошибку {status}.")
        try:
            choice = response.json()["choices"][0]
            if not isinstance(choice["message"], dict):
                raise TypeError
            return choice
        except (ValueError, KeyError, IndexError, TypeError):
            raise ModelError("model_error", "Непонятный ответ модели.") from None


class _OpenAIConversation:
    def __init__(self, model: OpenAIModel, system: str, tools: list[ToolSpec]) -> None:
        self._model = model
        self._messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        self._tools = function_tools(tools)

    async def ask(self, text: str) -> Step:
        self._messages.append({"role": "user", "content": text})
        return await self._next()

    async def results(self, results: list[ToolResult]) -> Step:
        for result in results:
            self._messages.append({"role": "tool", "tool_call_id": result.call_id, "content": result.content})
        return await self._next()

    async def _next(self) -> Step:
        choice = await self._model.send({"model": self._model.name, "messages": self._messages, "tools": self._tools})
        message = choice["message"]
        if choice.get("finish_reason") == "length":
            raise ModelError("model_cut", "Ответ модели слишком длинный. Уточните вопрос.")
        if choice.get("finish_reason") == "content_filter":
            raise ModelError("model_refusal", "Модель отказалась отвечать на этот вопрос.")
        self._messages.append(message)
        step = Step(text=str(message.get("content") or "").strip())
        for number, call in enumerate(message.get("tool_calls") or []):
            function = call.get("function") or {}
            step.calls.append(
                ToolCall(str(call.get("id") or f"call_{number}"), str(function.get("name", "")), parse_arguments(function.get("arguments")))
            )
        return step


def parse_arguments(raw: Any) -> dict[str, Any] | None:
    """Аргументы вызова: строка JSON, у некоторых локальных серверов сразу объект."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None
