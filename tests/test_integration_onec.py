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
import json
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


# Ниже имена объектов конкретной конфигурации: эти тесты идут только на стенде с БП КР ред. 3.
CURRENCY = "Справочник.Валюты"
LEDGER = "РегистрБухгалтерии.Хозрасчетный"


async def test_find_and_get_object(live_settings):
    core = core_for(live_settings)
    found = (await core.call_tool("find", {"text": "usd", "objects": [CURRENCY]}, CALLER))["items"]
    assert [item["code"] for item in found] == ["840"]
    by_code = (await core.call_tool("find", {"text": "840", "objects": [CURRENCY]}, CALLER))["items"]
    assert found[0]["ref"] in [item["ref"] for item in by_code]
    everywhere = (await core.call_tool("find", {"text": "usd", "limit": 100}, CALLER))["items"]
    assert found[0]["ref"] in [item["ref"] for item in everywhere]

    card = await core.call_tool("get_object", {"ref": found[0]["ref"]}, CALLER)
    assert card["object"] == CURRENCY and card["fields"]["Код"] == "840"


async def test_find_treats_wildcards_as_text(live_settings):
    core = core_for(live_settings)
    assert (await core.call_tool("find", {"text": "%%", "objects": [CURRENCY]}, CALLER))["items"] == []
    assert (await core.call_tool("find", {"text": "[a-z]", "objects": [CURRENCY]}, CALLER))["items"] == []


async def test_balances_match_ledger_entries(live_settings):
    """Обороты и остатки из balances сверяются с независимым расчётом по проводкам."""
    core = core_for(live_settings)
    period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}
    turnovers = await core.call_tool("balances", {"register": LEDGER, "mode": "turnovers", "group_by": ["Счет"], **period}, CALLER)
    columns = turnovers["columns"]
    debit = {row[0]: row[columns.index("СуммаОборотДт")] or 0 for row in turnovers["rows"]}

    text = (
        "ВЫБРАТЬ Т.СчетДт КАК Счет, СУММА(Т.Сумма) КАК Сумма ИЗ РегистрБухгалтерии.Хозрасчетный КАК Т "
        "ГДЕ Т.Активность И Т.Период МЕЖДУ &Начало И &Конец СГРУППИРОВАТЬ ПО Т.СчетДт"
    )
    entries = await query(live_settings, text, parameters='{"Начало": "2026-01-01", "Конец": "2026-12-31T23:59:59"}')
    expected = {row[0]: row[1] for row in entries["rows"] if row[0] is not None}
    assert expected, "в тестовой базе нет проводок за 2026 год"
    assert {account: total for account, total in debit.items() if total} == {a: s for a, s in expected.items() if s}

    both = await core.call_tool("balances", {"register": LEDGER, "mode": "both", "group_by": ["Счет"], **period}, CALLER)
    names = both["columns"]
    for row in both["rows"]:
        value = {name: (row[names.index(name)] or 0) for name in names[1:]}
        opening = value["СуммаНачальныйОстатокДт"] - value["СуммаНачальныйОстатокКт"]
        closing = value["СуммаКонечныйОстатокДт"] - value["СуммаКонечныйОстатокКт"]
        assert round(opening + value["СуммаОборотДт"] - value["СуммаОборотКт"] - closing, 2) == 0


async def test_balances_filter_and_account(live_settings):
    core = core_for(live_settings)
    base = {"register": LEDGER, "date_to": "2026-12-31"}
    total = await core.call_tool("balances", {**base, "group_by": ["Организация"], "include_refs": True}, CALLER)
    assert total["rows"], "в тестовой базе нет остатков"
    organization = total["rows"][0][0]["ref"]
    filters = json.dumps({"Организация": organization}, ensure_ascii=False)
    filtered = await core.call_tool("balances", {**base, "group_by": ["Организация"], "filters": filters}, CALLER)
    assert filtered["rows"][0][1:] == total["rows"][0][1:] and filtered["row_count"] == 1

    for wrong, code in (({"account": "нет такого"}, "object_not_found"), ({"group_by": ["НетИзмерения"]}, "invalid_arguments")):
        with pytest.raises(ToolError) as info:
            await core.call_tool("balances", {**base, **wrong}, CALLER)
        assert info.value.code == code


async def test_reports_agree_with_balances(live_settings):
    """Готовые отчёты сверяются с остатками регистра и между собой."""
    core = core_for(live_settings)
    period = {"date_from": "2026-01-01", "date_to": "2026-12-31"}

    async def report(name, **arguments):
        dates = period if name in ("trial_balance", "cash") else {"date_to": period["date_to"]}
        return await core.call_tool("report", {"report": name, **dates, **arguments}, CALLER)

    sheet = await report("trial_balance", limit=500)
    assert sheet["rows"] and sheet["truncated"] is False
    for column in sheet["columns"][2:]:
        index = sheet["columns"].index(column)
        assert round(sum(row[index] for row in sheet["rows"]), 2) == sheet["totals"][column]
    for debit, credit in (("НачалоДт", "НачалоКт"), ("ОборотДт", "ОборотКт"), ("КонецДт", "КонецКт")):
        assert sheet["totals"][debit] == sheet["totals"][credit] > 0

    closing = {row[0]: row[6] - row[7] for row in sheet["rows"]}
    accounts = {
        "stock": (("1610", "1620", "1640", "1695", "1710", "1720", "1730", "1740", "1750"), "Сумма", 1),
        "receivables": (("1410", "1570", "1590", "3210", "3220"), "ДолгМинусАванс", 1),
        "payables": (("3110", "3112", "3113", "3190", "1810", "1820", "1830", "1890"), "ДолгМинусАванс", -1),
    }
    for name, (codes, column, sign) in accounts.items():
        totals = (await report(name))["totals"]
        assert totals[column] == pytest.approx(sign * sum(closing.get(code, 0) for code in codes)), name
    cash = (await report("cash"))["totals"]
    assert cash["НаКонец"] == pytest.approx(sum(value for code, value in closing.items() if code[:2] in ("11", "12")))
    assert cash["НаНачало"] + cash["Поступило"] - cash["Израсходовано"] == pytest.approx(cash["НаКонец"])


async def test_report_search_and_account(live_settings):
    core = core_for(live_settings)
    every = await core.call_tool("report", {"report": "stock", "date_to": "2026-12-31"}, CALLER)
    name = every["rows"][0][0]
    one = await core.call_tool("report", {"report": "stock", "date_to": "2026-12-31", "search": name}, CALLER)
    assert name in [row[0] for row in one["rows"]] and one["row_count"] <= every["row_count"]
    group = {"report": "trial_balance", "date_from": "2026-01-01", "date_to": "2026-12-31", "account": "1100"}
    assert {row[0][:2] for row in (await core.call_tool("report", group, CALLER))["rows"]} == {"11"}
