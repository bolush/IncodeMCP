"""run_query и лимит вызовов в минуту."""
import json

import pytest

from incode_mcp.config import ConfigError, Settings
from incode_mcp.core import Caller, ToolError
from incode_mcp.limits import RateLimiter

CALLER = Caller(entry="mcp-stdio", client="тестовый-клиент")
QUERY = {"query": "ВЫБРАТЬ Т.Контрагент КАК Контрагент ИЗ Документ.Тест КАК Т"}


async def test_run_query_returns_rows_and_logs_count(make_core, read_audit):
    result = await make_core().call_tool("run_query", QUERY, CALLER)
    assert result["columns"] == ["Контрагент", "Сумма"]
    assert result["row_count"] == 2
    assert read_audit()[-1]["rows"] == 2


async def test_timeout_is_set_by_settings_not_by_model(make_core, fake):
    await make_core(query_timeout=7).call_tool("run_query", QUERY, CALLER)
    assert json.loads(fake.requests[0].content)["arguments"]["timeout"] == 7
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("run_query", {**QUERY, "timeout": 600}, CALLER)
    assert info.value.code == "invalid_arguments"


async def test_query_error_text_reaches_model(make_core):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("run_query", {"query": "ОШИБКА"}, CALLER)
    assert info.value.code == "query_error"
    assert "поле не найдено" in info.value.message


async def test_rate_limit(make_core, fake, read_audit):
    core = make_core(calls_per_minute=2)
    for _ in range(2):
        await core.call_tool("get_info", {}, CALLER)
    with pytest.raises(ToolError) as info:
        await core.call_tool("get_info", {}, CALLER)
    assert info.value.code == "rate_limited"
    assert len(fake.requests) == 2
    assert read_audit()[-1]["error"] == "rate_limited"
    # Лимит считается отдельно на каждого пользователя.
    await core.call_tool("get_info", {}, Caller(entry="telegram", user="другой"))


def test_rate_limiter_window():
    now = [0.0]
    limiter = RateLimiter(2, clock=lambda: now[0])
    assert limiter.acquire("a") == 0
    now[0] = 30
    assert limiter.acquire("a") == 0
    now[0] = 40
    assert limiter.acquire("a") == 20
    now[0] = 60
    assert limiter.acquire("a") == 0


def test_query_timeout_must_be_less_than_http_timeout():
    env = {"IMCP_ONEC_URL": "https://1c.test/b/hs/imcp", "IMCP_ONEC_USER": "u", "IMCP_ONEC_PASSWORD": "вымышленный"}
    assert Settings.from_env(env).query_timeout == 20
    assert Settings.from_env({**env, "IMCP_ONEC_TIMEOUT": "10"}).query_timeout == 5
    with pytest.raises(ConfigError):
        Settings.from_env({**env, "IMCP_ONEC_TIMEOUT": "10", "IMCP_QUERY_TIMEOUT": "10"})
