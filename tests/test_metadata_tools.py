"""list_objects и describe_object: прокси передаёт параметры в 1С, проверяет их и пишет журнал."""
import json

import pytest

from incode_mcp.core import Caller, ToolError

CALLER = Caller(entry="mcp-stdio", client="тестовый-клиент")


async def test_list_objects_without_filter_returns_only_counts(make_core):
    result = await make_core().call_tool("list_objects", {}, CALLER)
    assert result["total"] == 3
    assert result["objects"] == []
    assert {"kind": "catalog", "title": "catalog", "count": 2} in result["kinds"]


async def test_list_objects_with_filter(make_core, fake, read_audit):
    result = await make_core().call_tool("list_objects", {"filter": "контрагент", "kind": "catalog", "limit": 1}, CALLER)
    assert [item["object"] for item in result["objects"]] == ["Справочник.Контрагенты"]
    assert result["has_more"] is True
    assert json.loads(fake.requests[0].content)["arguments"] == {"filter": "контрагент", "kind": "catalog", "limit": 1}
    assert read_audit()[-1]["rows"] == 1


@pytest.mark.parametrize("arguments", [{"kind": "таблица"}, {"limit": "много"}, {"filter": 5}, {"sql": "SELECT 1"}])
async def test_list_objects_bad_arguments_do_not_reach_1c(make_core, fake, arguments):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("list_objects", arguments, CALLER)
    assert info.value.code == "invalid_arguments"
    assert fake.requests == []


async def test_describe_object(make_core):
    result = await make_core().call_tool("describe_object", {"object": "справочник.контрагенты"}, CALLER)
    assert result["object"] == "Справочник.Контрагенты"
    assert result["query_tables"] == ["Справочник.Контрагенты"]


async def test_describe_unknown_object(make_core, read_audit):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("describe_object", {"object": "Справочник.НетТакого"}, CALLER)
    assert info.value.code == "object_not_found"
    assert read_audit()[-1]["error"] == "object_not_found"


async def test_describe_object_requires_name(make_core, fake):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("describe_object", {}, CALLER)
    assert info.value.code == "invalid_arguments"
    assert fake.requests == []
