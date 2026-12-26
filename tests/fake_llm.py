"""Имитация API моделей: отвечает по сценарию в формате OpenAI Chat Completions или Claude Messages.

Шаг сценария: строка (готовый ответ), список вызовов [(имя, аргументы)] или число (код ошибки HTTP).
"""
from __future__ import annotations

import json
from typing import Any

import httpx2


class FakeLLM:
    def __init__(self, *script: Any) -> None:
        self.script = list(script)
        self.requests: list[httpx2.Request] = []

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(request.content) for request in self.requests]

    def transport(self) -> httpx2.MockTransport:
        return httpx2.MockTransport(self.handle)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        step = self.script.pop(0)
        if isinstance(step, int):
            return httpx2.Response(step, json={"type": "error", "error": {"type": "x", "message": "секретный текст поставщика"}})
        if request.url.path.endswith("/chat/completions"):
            return httpx2.Response(200, json=_openai(step))
        if request.url.path.endswith("/v1/messages"):
            return httpx2.Response(200, json=_claude(step))
        return httpx2.Response(404)


def _openai(step: Any) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": step if isinstance(step, str) else None, "reasoning_content": "думаю"}
    if not isinstance(step, str):
        message["tool_calls"] = [
            {"id": f"call_{n}", "type": "function", "function": {"name": name, "arguments": args if isinstance(args, str) else json.dumps(args)}}
            for n, (name, args) in enumerate(step)
        ]
    return {"choices": [{"index": 0, "message": message, "finish_reason": "stop" if isinstance(step, str) else "tool_calls"}]}


def _claude(step: Any) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "thinking", "thinking": "", "signature": "подпись"}]
    reason = "end_turn"
    if isinstance(step, dict):
        content, reason = [], step["stop_reason"]
    elif isinstance(step, str):
        content.append({"type": "text", "text": step})
    else:
        reason = "tool_use"
        content += [{"type": "tool_use", "id": f"toolu_{n}", "name": name, "input": args} for n, (name, args) in enumerate(step)]
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-opus-5-6",
        "content": content,
        "stop_reason": reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }
