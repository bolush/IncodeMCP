import json
from pathlib import Path

import pytest
from fake_onec import GOOD_PASSWORD, GOOD_USER, NO_PASSWORD_USER, NO_ROLE_PASSWORD, NO_ROLE_USER

from incode_mcp.core import Caller, ToolError, normalize_compatibility
from incode_mcp.tools import ToolSpec

CALLER = Caller(entry="mcp-stdio", client="тестовый-клиент", client_version="1.2.3", model="тестовая-модель")


async def test_get_info(make_core):
    info = await make_core().call_tool("get_info", {}, CALLER)
    assert info["configuration"] == {
        "name": "БухгалтерияДляКыргызстана",
        "synonym": "Бухгалтерия для Кыргызстана, редакция 3",
        "version": "3.5.3.10",
        "vendor": 'Фирма "1С"',
    }
    assert info["platform_version"] == "8.3.27.1688"
    assert info["compatibility_mode"] == "8.3.26"
    assert info["profile"]["id"] == "bp_kg_3"
    assert info["access"] == {"read_only": True, "user_is_admin": False}
    assert info["product"]["extension_version"] == "0.1.0"


async def test_get_info_does_not_return_user_name(make_core):
    info = await make_core().call_tool("get_info", {}, CALLER)
    assert GOOD_USER not in json.dumps(info, ensure_ascii=False)


async def test_unknown_configuration_gets_generic_profile(make_core, fake):
    fake.info["configuration"]["name"] = "СамописнаяКонфигурация"
    info = await make_core().call_tool("get_info", {}, CALLER)
    assert info["profile"]["id"] == "generic"


async def test_unknown_tool(make_core, fake):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("run_code", {}, CALLER)
    assert info.value.code == "unknown_tool"
    assert fake.requests == []


async def test_extra_argument_is_rejected_before_1c(make_core, fake):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("get_info", {"лишний": 1}, CALLER)
    assert info.value.code == "invalid_arguments"
    assert fake.requests == []


async def test_write_tool_is_rejected_in_read_only_mode(make_core, fake):
    core = make_core(read_only=True)
    core._tools["fake_write"] = ToolSpec(name="fake_write", title="Запись", description="Тестовый инструмент записи", read_only=False)
    with pytest.raises(ToolError) as info:
        await core.call_tool("fake_write", {}, CALLER)
    assert info.value.code == "read_only_mode"
    assert fake.requests == []


async def test_no_rights_no_data(make_core):
    with pytest.raises(ToolError) as info:
        await make_core(onec_user=NO_ROLE_USER, onec_password=NO_ROLE_PASSWORD).call_tool("get_info", {}, CALLER)
    assert info.value.code == "forbidden"


async def test_user_without_password_gets_nothing(make_core):
    with pytest.raises(ToolError) as info:
        await make_core(onec_user=NO_PASSWORD_USER, onec_password="").call_tool("get_info", {}, CALLER)
    assert info.value.code == "password_required"


async def test_audit_records_who_and_what(make_core, read_audit, settings):
    core = make_core()
    await core.call_tool("get_info", {}, CALLER)
    with pytest.raises(ToolError):
        await core.call_tool("run_code", {"code": "x"}, CALLER)

    records = read_audit()
    assert len(records) == 2
    first, second = records
    assert first["entry"] == "mcp-stdio"
    assert first["client"] == "тестовый-клиент"
    assert first["client_version"] == "1.2.3"
    assert first["model"] == "тестовая-модель"
    assert first["tool"] == "get_info"
    assert first["error"] is None
    assert isinstance(first["duration_ms"], int)
    assert first["ts"]
    assert second["tool"] == "run_code"
    assert second["error"] == "unknown_tool"
    assert json.loads(second["params"]) == {"code": "x"}
    assert GOOD_PASSWORD not in Path(settings.audit_file).read_text(encoding="utf-8")


async def test_audit_truncates_long_params(make_core, read_audit):
    with pytest.raises(ToolError):
        await make_core().call_tool("run_code", {"code": "я" * 10_000}, CALLER)
    assert len(read_audit()[0]["params"]) < 2100


async def test_1c_gets_caller_meta(make_core, fake):
    await make_core().call_tool("get_info", {}, CALLER)
    body = json.loads(fake.requests[0].content)
    assert body["meta"] == {
        "entry": "mcp-stdio",
        "client": "тестовый-клиент",
        "client_version": "1.2.3",
        "model": "тестовая-модель",
    }


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Версия8_3_26", "8.3.26"),
        ("Version8_3_14", "8.3.14"),
        ("НеИспользовать", "не используется"),
        ("что-то новое", "что-то новое"),
    ],
)
def test_normalize_compatibility(raw, expected):
    assert normalize_compatibility(raw) == expected


@pytest.mark.parametrize(
    ("client", "allowed", "passes"),
    [
        ("claude-code", {"anthropic"}, True),
        ("claude-code", {"local"}, False),
        ("gemini-cli-mcp-client", {"google"}, True),
        ("lm-studio", {"local"}, True),
        ("неизвестный", {"anthropic", "local"}, False),
        ("неизвестный", set(), True),
    ],
)
async def test_allowed_providers_for_mcp_clients(make_core, fake, client, allowed, passes):
    core = make_core(allowed_providers=frozenset(allowed), client_providers=(("lm-studio", "local"),))
    if passes:
        await core.call_tool("get_info", {}, Caller(entry="mcp-stdio", client=client))
        return
    with pytest.raises(ToolError) as info:
        await core.call_tool("get_info", {}, Caller(entry="mcp-stdio", client=client))
    assert info.value.code == "provider_not_allowed" and fake.requests == []
