"""Цикл модели с инструментами на имитации API: одинаково для Claude, DeepSeek и локальной модели."""
import json
from dataclasses import replace

import pytest
from fake_llm import FakeLLM

from incode_mcp.assistant import MAX_STEPS, Dialog
from incode_mcp.core import Caller
from incode_mcp.llm import ModelError, build_model

KEY = "вымышленный-ключ-модели"
MODELS = {
    "anthropic": {"ai_provider": "anthropic", "ai_model": "claude-opus-5-6", "ai_api_key": "test-key-not-real"},
    "deepseek": {"ai_provider": "deepseek", "ai_model": "deepseek-flash", "ai_base_url": "https://api.deepseek.com", "ai_api_key": "test-key-not-real"},
    "local": {"ai_provider": "local", "ai_model": "модель", "ai_base_url": "http://127.0.0.1:1234/v1"},
}


@pytest.fixture(params=MODELS)
def dialog_for(request, make_core, settings):
    def _make(llm: FakeLLM, **kwargs) -> Dialog:
        current = replace(settings, **MODELS[request.param])
        model = build_model(current, llm.transport())
        return Dialog(make_core(**MODELS[request.param]), model, Caller(entry="ask", client="тест", model=model.name, provider=model.provider), **kwargs)

    _make.provider = request.param
    return _make


async def test_question_tool_answer(dialog_for, read_audit):
    llm = FakeLLM([("report", {"report": "cash"})], "В кассе 100 сом на 26.12.2026.")
    answer = await dialog_for(llm).ask("Сколько денег в кассе?")
    assert answer.text == "В кассе 100 сом на 26.12.2026." and answer.tools == ["report"] and answer.errors == 0
    first, second = llm.bodies
    assert [t.get("name") or t["function"]["name"] for t in first["tools"]][:2] == ["get_info", "report"]
    # Ответ модели возвращается ей без изменений: размышления и вызовы на месте.
    returned = [m for m in second["messages"] if m["role"] == "assistant"][0]
    assert "думаю" in json.dumps(returned, ensure_ascii=False) or "подпись" in json.dumps(returned, ensure_ascii=False)
    assert "row_count" in json.dumps(second["messages"][-1])
    record = read_audit()[-1]
    assert record["model"] and record["entry"] == "ask" and record["provider"] == dialog_for.provider


async def test_dialog_remembers_previous_question(dialog_for):
    llm = FakeLLM("Первый ответ.", "Второй ответ.")
    dialog = dialog_for(llm)
    await dialog.ask("Первый вопрос")
    await dialog.ask("А за прошлый месяц?")
    text = json.dumps(llm.bodies[1]["messages"], ensure_ascii=False)
    assert "Первый вопрос" in text and "Первый ответ" in text and "А за прошлый месяц?" in text
    # Начало запроса не меняется: дозапись, а не правка истории.
    assert llm.bodies[1]["messages"][: len(llm.bodies[0]["messages"])] == llm.bodies[0]["messages"]


async def test_tool_error_goes_back_to_model(dialog_for):
    llm = FakeLLM([("report", {"report": "зарплата"})], [("no_such_tool", {})], "Такого отчёта нет.")
    answer = await dialog_for(llm).ask("Зарплата?")
    assert answer.errors == 2 and answer.text == "Такого отчёта нет."
    assert "invalid_arguments" in json.dumps(llm.bodies[1]["messages"][-1], ensure_ascii=False)
    assert "unknown_tool" in json.dumps(llm.bodies[2]["messages"][-1], ensure_ascii=False)


async def test_endless_loop_is_stopped(dialog_for):
    llm = FakeLLM(*[[("report", {"report": "cash"})]] * (MAX_STEPS + 5))
    with pytest.raises(ModelError) as info:
        await dialog_for(llm).ask("Вопрос")
    assert info.value.code == "too_many_steps" and len(llm.requests) == MAX_STEPS + 1


@pytest.mark.parametrize(("status", "code"), [(401, "model_auth"), (404, "model_not_found"), (400, "model_error")])
async def test_model_errors_are_safe(dialog_for, status, code):
    with pytest.raises(ModelError) as info:
        await dialog_for(FakeLLM(status)).ask("Вопрос")
    assert info.value.code == code
    assert "секретный" not in str(info.value) and "test-key" not in str(info.value)


async def test_personal_data_does_not_reach_model(dialog_for, fake):
    fake.rows = [["ИП Тестов Пробник, 0555123456", 5]]
    llm = FakeLLM([("run_query", {"query": "ВЫБРАТЬ 1"})], "Готово.")
    await dialog_for(llm).ask("Вопрос")
    sent = json.dumps(llm.bodies, ensure_ascii=False)
    assert "Тестов" not in sent and "0555123456" not in sent and "[ФИО " in sent


async def test_claude_request_shape(make_core, settings):
    llm = FakeLLM("Ответ.")
    model = build_model(replace(settings, **MODELS["anthropic"]), llm.transport())
    await Dialog(make_core(), model, Caller(entry="ask", provider="anthropic")).ask("Вопрос")
    body = llm.bodies[0]
    assert body["model"] == "claude-opus-5-6" and body["output_config"] == {"effort": "medium"} and body["fallbacks"] == "default"
    assert "tool_choice" not in body and "temperature" not in body
    assert llm.requests[0].headers["anthropic-beta"] == "server-side-fallback-2026-07-01"


@pytest.mark.parametrize(("reason", "code"), [("refusal", "model_refusal"), ("max_tokens", "model_cut"), ("schema_enforcement_failed", "model_error")])
async def test_claude_stop_reasons(make_core, settings, reason, code):
    model = build_model(replace(settings, **MODELS["anthropic"]), FakeLLM({"stop_reason": reason}).transport())
    with pytest.raises(ModelError) as info:
        await Dialog(make_core(), model, Caller(entry="ask", provider="anthropic")).ask("Вопрос")
    assert info.value.code == code


async def test_bad_json_arguments_from_local_model(make_core, settings):
    llm = FakeLLM([("report", "{не json")], "Ответ.")
    model = build_model(replace(settings, **MODELS["local"]), llm.transport())
    answer = await Dialog(make_core(), model, Caller(entry="ask", provider="local")).ask("Вопрос")
    assert answer.errors == 1 and "authorization" not in llm.requests[0].headers


def test_model_is_optional(settings):
    with pytest.raises(ModelError) as info:
        build_model(settings)
    assert info.value.code == "model_not_configured"
