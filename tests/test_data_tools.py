"""find, get_object, balances: параметры доходят до 1С, таймаут задают настройки, число строк попадает в журнал."""
import json

import pytest
from fake_onec import REF

from incode_mcp.core import Caller, ToolError

CALLER = Caller(entry="mcp-stdio", client="тестовый-клиент")


async def test_find_then_get_object(make_core, read_audit):
    core = make_core()
    found = await core.call_tool("find", {"text": "вымышл"}, CALLER)
    assert read_audit()[-1]["rows"] == 1
    card = await core.call_tool("get_object", {"ref": found["items"][0]["ref"]}, CALLER)
    assert card["ref"] == REF


async def test_get_object_unknown_ref(make_core):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool("get_object", {"ref": "Справочник.Контрагенты:1"}, CALLER)
    assert info.value.code == "object_not_found"


async def test_balances(make_core, read_audit):
    arguments = {"register": "РегистрНакопления.Тест", "mode": "balance", "group_by": ["Склад"], "filters": "{}"}
    result = await make_core().call_tool("balances", arguments, CALLER)
    assert result["rows"] == [[42]]
    assert read_audit()[-1]["rows"] == 1


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("find", {"text": "а1"}), ("get_object", {"ref": REF}), ("balances", {"register": "РегистрНакопления.Тест"})],
)
async def test_query_timeout_comes_from_settings(make_core, fake, tool, arguments):
    await make_core(query_timeout=9).call_tool(tool, arguments, CALLER)
    sent = json.loads(fake.requests[-1].content)["arguments"]
    assert sent["timeout"] == 9 and sent.items() >= arguments.items()


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("find", {}),
        ("find", {"text": "а1", "objects": "Справочник.Контрагенты"}),
        ("get_object", {}),
        ("balances", {"register": "Р", "mode": "остатки"}),
        ("balances", {"register": "Р", "group_by": [1]}),
    ],
)
async def test_bad_arguments_do_not_reach_1c(make_core, fake, tool, arguments):
    with pytest.raises(ToolError) as info:
        await make_core().call_tool(tool, arguments, CALLER)
    assert info.value.code == "invalid_arguments"
    assert fake.requests == []
