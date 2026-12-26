"""Тесты на живой базе 1С с установленным расширением IncodeMCP.

Запускаются, только если заданы переменные окружения (секреты в репозиторий не пишутся):
    IMCP_IT_URL            адрес HTTP-сервиса, https://.../hs/imcp
    IMCP_IT_USER           пользователь с паролем и ролью сервиса
    IMCP_IT_PASSWORD
    IMCP_IT_CA_FILE        необязательно: корневой сертификат стенда
    IMCP_IT_NOROLE_USER    необязательно: пользователь с паролем, но без роли сервиса
    IMCP_IT_NOROLE_PASSWORD
    IMCP_IT_NOPASS_USER    необязательно: пользователь без пароля
    IMCP_IT_EXPECT_CONFIG  необязательно: ожидаемое имя конфигурации
"""
import os
from dataclasses import replace

import pytest

from incode_mcp.audit import AuditLog
from incode_mcp.config import Settings
from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.onec_client import OnecClient, OnecError
from incode_mcp.profiles import Profiles

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("IMCP_IT_URL"), reason="не задан IMCP_IT_URL: живая база не подключена"),
]

CALLER = Caller(entry="test", client="pytest-integration")


@pytest.fixture
def live_settings(tmp_path) -> Settings:
    url = os.environ["IMCP_IT_URL"]
    return Settings(
        onec_url=url.rstrip("/"),
        onec_user=os.environ["IMCP_IT_USER"],
        onec_password=os.environ["IMCP_IT_PASSWORD"],
        onec_ca_file=os.environ.get("IMCP_IT_CA_FILE") or None,
        audit_file=str(tmp_path / "audit.jsonl"),
    )


def core_for(settings: Settings) -> Core:
    return Core(settings, OnecClient(settings), Profiles.load(None), AuditLog(settings.audit_file))


async def test_ping(live_settings):
    assert (await OnecClient(live_settings).ping())["pong"] is True


async def test_get_info(live_settings):
    info = await core_for(live_settings).call_tool("get_info", {}, CALLER)
    assert info["configuration"]["name"]
    assert info["configuration"]["version"]
    assert info["platform_version"].startswith("8.3.")
    assert info["product"]["api_version"] == "1"
    expected = os.environ.get("IMCP_IT_EXPECT_CONFIG")
    if expected:
        assert info["configuration"]["name"] == expected


async def test_wrong_password_gives_no_data(live_settings):
    with pytest.raises(OnecError) as info:
        await OnecClient(replace(live_settings, onec_password="заведомо-неверный-пароль")).call("get_info", {})
    assert info.value.code == "auth_failed"


async def test_unknown_tool(live_settings):
    with pytest.raises(OnecError) as info:
        await OnecClient(live_settings).call("no_such_tool", {})
    assert info.value.code == "unknown_tool"


async def test_bad_tool_name(live_settings):
    with pytest.raises(OnecError) as info:
        await OnecClient(live_settings).call("Bad-Name", {})
    assert info.value.code == "invalid_tool_name"


@pytest.mark.skipif(not os.environ.get("IMCP_IT_NOROLE_USER"), reason="не задан пользователь без роли")
async def test_user_without_role_gives_no_data(live_settings):
    settings = replace(
        live_settings,
        onec_user=os.environ["IMCP_IT_NOROLE_USER"],
        onec_password=os.environ.get("IMCP_IT_NOROLE_PASSWORD", ""),
    )
    with pytest.raises(ToolError) as info:
        await core_for(settings).call_tool("get_info", {}, CALLER)
    assert info.value.code in ("forbidden", "auth_failed")


@pytest.mark.skipif(not os.environ.get("IMCP_IT_NOPASS_USER"), reason="не задан пользователь без пароля")
async def test_user_without_password_gives_no_data(live_settings):
    settings = replace(live_settings, onec_user=os.environ["IMCP_IT_NOPASS_USER"], onec_password="")
    with pytest.raises(OnecError) as info:
        await OnecClient(settings).call("get_info", {})
    assert info.value.code in ("password_required", "forbidden", "auth_failed")


async def test_list_objects(live_settings):
    core = core_for(live_settings)
    summary = await core.call_tool("list_objects", {}, CALLER)
    assert summary["objects"] == [] and summary["total"] > 0
    assert summary["total"] == sum(kind["count"] for kind in summary["kinds"])

    page = await core.call_tool("list_objects", {"kind": "catalog", "limit": 2}, CALLER)
    assert len(page["objects"]) == 2 and page["has_more"] is True
    following = await core.call_tool("list_objects", {"kind": "catalog", "limit": 2, "offset": 2}, CALLER)
    assert not {item["object"] for item in page["objects"]} & {item["object"] for item in following["objects"]}


async def test_describe_one_object_of_every_kind(live_settings):
    core = core_for(live_settings)
    summary = await core.call_tool("list_objects", {}, CALLER)
    for kind in summary["kinds"]:
        page = await core.call_tool("list_objects", {"kind": kind["kind"], "limit": 1}, CALLER)
        name = page["objects"][0]["object"]
        described = await core.call_tool("describe_object", {"object": name.upper()}, CALLER)
        assert described["object"] == name
        assert described["kind"] == kind["kind"]


@pytest.mark.parametrize("name", ["Справочник.НетТакогоОбъекта", "Справочник", "ОбщийМодуль.imcp_Ядро", "Справочник.А.Б", ""])
async def test_describe_unknown_object(live_settings, name):
    with pytest.raises(ToolError) as info:
        await core_for(live_settings).call_tool("describe_object", {"object": name}, CALLER)
    assert info.value.code == "object_not_found"


# Запросы ниже не зависят от данных учёта: строки собираются прямо в запросе.
DIGITS = " ОБЪЕДИНИТЬ ВСЕ ".join(f"ВЫБРАТЬ {n}" + (" КАК Ч ПОМЕСТИТЬ Ц" if n == 0 else "") for n in range(10))


def cross(count: int) -> str:
    return ", ".join(f"Ц КАК А{n}" for n in range(1, count + 1))


async def query(settings, text, **arguments):
    return await core_for(settings).call_tool("run_query", {"query": text, **arguments}, CALLER)


async def test_query_default_and_maximum_limit(live_settings):
    text = f"{DIGITS}; ВЫБРАТЬ А1.Ч КАК Ч ИЗ {cross(4)}"
    default = await query(live_settings, text)
    assert default["row_count"] == 200 and default["truncated"] is True
    maximum = await query(live_settings, text, limit=5000)
    assert maximum["row_count"] == 1000 and maximum["truncated"] is True


async def test_query_limit_does_not_break_totals_and_unions(live_settings):
    totals = await query(live_settings, f"{DIGITS}; ВЫБРАТЬ А1.Ч КАК К, 1 КАК Н ИЗ {cross(3)} ИТОГИ СУММА(Н) ПО ОБЩИЕ", limit=2)
    assert totals["rows"][0] == [None, 1000, "общий итог"]
    union = await query(live_settings, f"{DIGITS}; ВЫБРАТЬ А.Ч КАК Ч ИЗ Ц КАК А ОБЪЕДИНИТЬ ВСЕ ВЫБРАТЬ 99 УПОРЯДОЧИТЬ ПО Ч УБЫВ", limit=1)
    assert union["rows"] == [[99]] and union["truncated"] is True


async def test_heavy_query_is_stopped(live_settings):
    text = f"{DIGITS}; ВЫБРАТЬ СУММА(А1.Ч * А2.Ч + А3.Ч * А4.Ч + А5.Ч * А6.Ч + А7.Ч * А8.Ч) КАК Итог ИЗ {cross(8)}"
    with pytest.raises(ToolError) as info:
        await query(replace(live_settings, query_timeout=1), text)
    assert info.value.code == "query_timeout"


async def test_query_parameters(live_settings):
    text = "ВЫБРАТЬ &Число КАК Число, ГОД(&Дата) КАК Год, &Текст КАК Текст, &Признак КАК Признак"
    values = '{"Число": 5, "Дата": "2026-12-26", "Текст": {"string": "2026-01-01"}, "Признак": true}'
    assert (await query(live_settings, text, parameters=values))["rows"] == [[5, 2026, "2026-01-01", True]]


@pytest.mark.parametrize(
    ("text", "arguments", "code"),
    [
        ("ВЫБРАТЬ &Дата КАК Дата", {}, "invalid_parameters"),
        ("ВЫБРАТЬ &Дата КАК Дата", {"parameters": "[1]"}, "invalid_parameters"),
        ("ВЫБРАТЬ &С КАК С", {"parameters": '{"С": "Справочник.НетТакого:00000000-0000-0000-0000-000000000001"}'}, "invalid_parameters"),
        ("ВЫБРАТЬ Т.Ссылка КАК С ИЗ Справочник.НетТакогоСправочника КАК Т", {}, "query_error"),
        ("УДАЛИТЬ ИЗ Справочник.Валюты", {}, "query_error"),
        ("ВЫБРАТЬ 1 КАК Ч ПОМЕСТИТЬ ВТ", {}, "query_error"),
        ("   ", {}, "invalid_arguments"),
    ],
)
async def test_bad_queries_are_rejected(live_settings, text, arguments, code):
    with pytest.raises(ToolError) as info:
        await query(live_settings, text, **arguments)
    assert info.value.code == code
