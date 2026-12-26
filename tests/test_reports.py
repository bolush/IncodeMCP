"""Готовые отчёты профиля: сборка запроса, отбор, разбор итога. Данные вымышленные."""
import json
from datetime import date

import pytest
from fake_onec import REF

from incode_mcp import reports
from incode_mcp.core import Caller, ToolError
from incode_mcp.profiles import ProfileError, Profiles, Report
from incode_mcp.tools import REPORTS

CALLER = Caller(entry="mcp-stdio", client="тестовый-клиент")


def sent(fake, tool):
    return [json.loads(r.content)["arguments"] for r in fake.requests if r.url.path.endswith("/" + tool)]


async def test_get_info_shows_reports_and_hints(make_core):
    profile = (await make_core().call_tool("get_info", {}, CALLER))["profile"]
    assert [item["report"] for item in profile["reports"]] == REPORTS
    assert profile["hints"]


async def test_record_level_access_is_announced(make_core, fake):
    """С ограничениями на уровне записей пустой ответ не должен выглядеть как «долгов нет»."""
    fake.rows = []
    assert "record_level_access" not in (await make_core().call_tool("get_info", {}, CALLER))["access"]
    assert "access_note" not in await make_core().call_tool("report", {"report": "receivables"}, CALLER)
    fake.info["record_level_access"] = True
    assert "ограничения" in (await make_core().call_tool("get_info", {}, CALLER))["access"]["record_level_access"]
    assert "правами" in (await make_core().call_tool("report", {"report": "receivables"}, CALLER))["access_note"]


@pytest.mark.parametrize(
    ("configuration", "version", "expected"),
    [
        ("БухгалтерияДляКыргызстана", "3.6.3.37", "bp_kg_3"),
        ("БухгалтерияДляКыргызстана", "1.7.23.6", "generic"),
        ("УправлениеТорговлей", "11.5.17.190", "ut_11"),
        ("УправлениеТорговлей", "10.3.88.1", "generic"),
        ("СамописнаяКонфигурация", "1.0", "generic"),
    ],
)
def test_profile_is_chosen_by_configuration_and_version(configuration, version, expected):
    assert Profiles.load(None).detect(configuration, version).id == expected


async def test_report_on_date(make_core, fake, read_audit):
    fake.columns, fake.rows = ["Товар", "Сумма", "ВидСтроки"], [[None, 30, "общий итог"], ["А", 20, ""], ["Б", 10, ""]]
    result = await make_core().call_tool("report", {"report": "stock", "date_to": "2026-01-31"}, CALLER)
    assert result["columns"] == ["Товар", "Сумма"] and result["rows"] == [["А", 20], ["Б", 10]]
    assert result["totals"] == {"Сумма": 30} and result["row_count"] == 2 and result["date_to"] == "2026-01-31"
    query = sent(fake, "run_query")[0]
    assert "{" not in query["query"] and query["limit"] == 51
    # Остаток на конец 31 января: момент начала 1 февраля.
    assert json.loads(query["parameters"])["ПослеДаты"] == "2026-02-01"
    assert read_audit()[-1]["tool"] == "report" and read_audit()[-1]["rows"] == 2


async def test_report_search_uses_find(make_core, fake):
    await make_core().call_tool("report", {"report": "receivables", "search": "вымышл"}, CALLER)
    assert sent(fake, "find")[0]["objects"] == ["Справочник.Контрагенты"]
    query = sent(fake, "run_query")[0]
    assert "Субконто1 В (&Найденные)" in query["query"]
    assert json.loads(query["parameters"])["Найденные"] == [REF]


async def test_nothing_found(make_core, fake):
    fake.items = []
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("report", {"report": "stock", "search": "нет такого"}, CALLER)
    assert info.value.code == "nothing_found"
    assert sent(fake, "run_query") == []


@pytest.mark.parametrize(
    "arguments",
    [
        {"report": "cash", "search": "касса"},
        {"report": "stock", "account": "1610"},
        {"report": "stock", "date_to": "31.12.2026"},
        {"report": "cash", "date_from": "2026-02-01", "date_to": "2026-01-01"},
        {"report": "salary"},
        {},
    ],
)
async def test_bad_report_arguments(make_core, fake, arguments):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("report", arguments, CALLER)
    assert info.value.code == "invalid_arguments"
    assert sent(fake, "run_query") == []


async def test_report_without_profile(make_core, fake):
    fake.info["configuration"]["name"] = "СамописнаяКонфигурация"
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("report", {"report": "stock"}, CALLER)
    assert info.value.code == "report_not_available"


async def test_find_looks_in_main_catalogs_first(make_core, fake):
    core = make_core()
    await core.call_tool("find", {"text": "вымышл"}, CALLER)
    assert "Справочник.Контрагенты" in sent(fake, "find")[0]["objects"]
    fake.items = []
    await core.call_tool("find", {"text": "редкое"}, CALLER)
    assert ["objects" in arguments for arguments in sent(fake, "find")[1:]] == [True, False]


def test_period_defaults():
    ranged = Report("r", "т", "q", "range")
    assert reports.period(ranged, {}, date(2026, 3, 15)) == (date(2026, 3, 1), date(2026, 3, 15))
    assert reports.period(Report("r", "т", "q", "date"), {}, date(2026, 3, 15)) == (None, date(2026, 3, 15))


def test_all_profiles_are_valid():
    """Каждый профиль читается, отчёты из общего списка, лишних параметров нет."""
    profiles = Profiles.load(None)._items
    assert profiles
    for profile in profiles:
        for name, report in profile.reports.items():
            assert name in REPORTS
            text, parameters = reports.build_query(report, date(2026, 1, 1), date(2026, 1, 31), None, "")
            assert "{" not in text
            assert set(report.parameters) <= set(json.loads(parameters))


@pytest.mark.parametrize("broken", [{"period": "week"}, {"query": ["ВЫБРАТЬ {search}"]}, {"account": "Счет = &КодСчета"}])
def test_broken_report_is_rejected(broken):
    with pytest.raises(ProfileError):
        Report.from_json("stock", {"title": "т", "period": "date", "query": ["ВЫБРАТЬ 1"], **broken})
