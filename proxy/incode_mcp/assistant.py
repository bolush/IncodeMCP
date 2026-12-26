"""Цикл «вопрос, модель, инструмент, ответ». Используют команда ask и Telegram-бот."""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from .core import Caller, Core, ToolError
from .llm import Conversation, Model, ModelError, ToolCall, ToolResult
from .tools import SERVER_INSTRUCTIONS, ToolSpec

MAX_STEPS = 12
MAX_CALLS_PER_STEP = 5

RULES = """Ты помощник сотрудника компании. Отвечаешь на вопросы по данным базы 1С через инструменты.

Правила:
- Отвечай только по данным из инструментов. Чисел, названий и дат не придумывай. Нет данных: так и скажи.
- Отвечай по-русски, коротко, обычным текстом без разметки. Суммы пиши с пробелами между тысячами и валютой.
- Всегда называй дату или период, за который ответ. Не указан период: бери сегодня или текущий месяц и скажи об этом.
- Сначала пробуй report, затем balances, свой запрос run_query пиши в последнюю очередь.
- Если инструмент вернул ошибку, исправь параметры и повтори. Не получилось дважды: объясни простыми словами, что не вышло.
- Если truncated равно true, по показанным строкам общую сумму не считай.
- Изменить данные в 1С ты не можешь."""

LocalTool = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]


@dataclass
class Answer:
    text: str
    tools: list[str] = field(default_factory=list)  # имена вызванных инструментов по порядку
    errors: int = 0


class Dialog:
    """Один разговор с моделью. Помнит предыдущие вопросы, пока объект жив."""

    def __init__(
        self,
        core: Core,
        model: Model,
        caller: Caller,
        extra_rules: str = "",
        extra_tools: list[tuple[ToolSpec, LocalTool]] | None = None,
        on_result: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    ) -> None:
        self._core = core
        self._model = model
        self._caller = caller
        self._extra_rules = extra_rules
        self._local = {spec.name: handler for spec, handler in extra_tools or []}
        self._specs = core.list_tools() + [spec for spec, _ in extra_tools or []]
        self._on_result = on_result
        self._conversation: Conversation | None = None

    async def ask(self, question: str) -> Answer:
        if self._conversation is None:
            self._conversation = self._model.conversation(await self._system(), self._specs)
        answer = Answer(text="")
        # Дата идёт в сообщении, а не в общих правилах: так начало диалога одинаковое и кешируется у поставщика.
        step = await self._conversation.ask(f"Сегодня {date.today().isoformat()}.\n\n{question}")
        for _ in range(MAX_STEPS):
            if not step.calls:
                if not step.text:
                    raise ModelError("model_error", "Модель вернула пустой ответ.")
                answer.text = step.text
                return answer
            results = []
            for number, call in enumerate(step.calls):
                results.append(await self._run(call, answer, number))
            step = await self._conversation.results(results)
        raise ModelError("too_many_steps", "Не удалось найти ответ за разумное число шагов. Уточните вопрос.")

    async def _run(self, call: ToolCall, answer: Answer, number: int) -> ToolResult:
        answer.tools.append(call.name)
        try:
            if number >= MAX_CALLS_PER_STEP:
                raise ToolError("too_many_calls", f"Не больше {MAX_CALLS_PER_STEP} вызовов за один раз. Повтори этот вызов отдельно.")
            if call.arguments is None:
                raise ToolError("invalid_arguments", "Параметры должны быть объектом JSON.")
            if call.name in self._local:
                result = await self._local[call.name](call.arguments)
            else:
                result = await self._core.call_tool(call.name, call.arguments, self._caller)
                if self._on_result is not None:
                    result = self._on_result(call.name, result)
        except ToolError as exc:
            answer.errors += 1
            return ToolResult(call.id, f"Ошибка [{exc.code}]: {exc.message}", is_error=True)
        return ToolResult(call.id, json.dumps(result, ensure_ascii=False, separators=(",", ":")))

    async def _system(self) -> str:
        """Правила и сведения о базе. Сведения сразу в начале: модели не нужно тратить шаг на get_info."""
        info = await self._core.call_tool("get_info", {}, self._caller)
        parts = [RULES, self._extra_rules, SERVER_INSTRUCTIONS, "Сведения о базе (ответ get_info):", json.dumps(info, ensure_ascii=False)]
        return "\n\n".join(part for part in parts if part)
