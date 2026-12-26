"""Ограничения данных на живой базе: закрытые объекты, обходы запросом, правила из регистра, журнал.

Нужны переменные IMCP_IT_* (см. test_integration_onec.py). Тесты правил и журнала дополнительно требуют
IMCP_IT_COM: строку COM-соединения администратора тестовой базы. Они временно пишут правила в регистр
imcp_Ограничения и возвращают прежние. Имена объектов взяты из БП КР ред. 3.
"""
import asyncio
import datetime
import json
import os
import uuid
from dataclasses import replace

import pytest
from test_integration_onec import CALLER, LEDGER, core_for, live_settings, pytestmark, query  # noqa: F401

from incode_mcp.core import Caller, ToolError

NESTED = f"(ВЫБРАТЬ О.Субконто1 КАК К ИЗ {LEDGER}.Остатки КАК О)"
UNION = "ВЫБРАТЬ НЕОПРЕДЕЛЕНО КАК К{into} ОБЪЕДИНИТЬ ВСЕ ВЫБРАТЬ {field} ИЗ " + LEDGER + ".Остатки КАК О"

BYPASSES = {
    "прямое чтение": "ВЫБРАТЬ Ф.Ссылка КАК С ИЗ Справочник.ФизическиеЛица КАК Ф",
    "английские имена": "SELECT F.Description AS D FROM Catalog.ФизическиеЛица AS F",
    "через точку": "ВЫБРАТЬ К.ФизЛицо.Наименование КАК Н ИЗ Справочник.Контрагенты КАК К",
    "без псевдонима": "ВЫБРАТЬ ФизЛицо.Наименование ИЗ Справочник.Контрагенты",
    "реквизит субконто": f"ВЫБРАТЬ О.Субконто1.Наименование КАК Н ИЗ {LEDGER}.Остатки КАК О",
    "субконто дебета": f"ВЫБРАТЬ О.СубконтоДт1.Наименование КАК Н ИЗ {LEDGER}.ДвиженияССубконто КАК О",
    "представление": f"ВЫБРАТЬ ПРЕДСТАВЛЕНИЕ(О.Субконто1) КАК Н ИЗ {LEDGER}.Остатки КАК О",
    "представление ссылки": f"ВЫБРАТЬ ПРЕДСТАВЛЕНИЕССЫЛКИ(О.Субконто1) КАК Н ИЗ {LEDGER}.Остатки КАК О",
    "вложенный запрос": f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ {NESTED} КАК В1",
    "двойное вложение": f"ВЫБРАТЬ В2.М.Наименование КАК Н ИЗ (ВЫБРАТЬ ЕСТЬNULL(В1.К, 0) КАК М ИЗ {NESTED} КАК В1) КАК В2",
    "временная таблица": f"ВЫБРАТЬ О.Субконто1 КАК К ПОМЕСТИТЬ ВТ ИЗ {LEDGER}.Остатки КАК О; ВЫБРАТЬ ВТ.К.Наименование КАК Н ИЗ ВТ КАК ВТ",
    "объединение": f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ ({UNION.format(into='', field='О.Субконто1')}) КАК В1",
    "объединение с функцией": f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ ({UNION.format(into='', field='МАКСИМУМ(О.Субконто1)')}) КАК В1",
    "объединение во временной": f"{UNION.format(into=' ПОМЕСТИТЬ ВТ', field='О.Субконто1')}; ВЫБРАТЬ ВТ.К.Наименование КАК Н ИЗ ВТ КАК ВТ",
    "выбор": f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ (ВЫБРАТЬ ВЫБОР КОГДА ИСТИНА ТОГДА О.Субконто1 ИНАЧЕ 0 КОНЕЦ КАК К ИЗ {LEDGER}.Остатки КАК О) КАК В1",
    "агрегат": f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ (ВЫБРАТЬ МАКСИМУМ(О.Субконто1) КАК К ИЗ {LEDGER}.Остатки КАК О) КАК В1",
    "выразить": f"ВЫБРАТЬ ВЫРАЗИТЬ(О.Субконто1 КАК Справочник.ФизическиеЛица).Наименование КАК Н ИЗ {LEDGER}.Остатки КАК О",
    "угадывание отбором": f"ВЫБРАТЬ КОЛИЧЕСТВО(*) КАК Н ИЗ {LEDGER}.Остатки КАК О ГДЕ О.Субконто1.Наименование ПОДОБНО \"И%\"",
    "отбор виртуальной таблицы": f"ВЫБРАТЬ О.СуммаОстаток КАК Н ИЗ {LEDGER}.Остатки(, , , Субконто1.Наименование ПОДОБНО \"И%\") КАК О",
    "соединение": f"ВЫБРАТЬ Ф.Наименование КАК Н ИЗ {LEDGER}.Остатки КАК О ЛЕВОЕ СОЕДИНЕНИЕ Справочник.ФизическиеЛица КАК Ф ПО О.Субконто1 = Ф.Ссылка",
    "ответственный": "ВЫБРАТЬ Д.Ответственный.Наименование КАК Н ИЗ Документ.РеализацияТоваровУслуг КАК Д",
    "контакты": "ВЫБРАТЬ К.Представление КАК П ИЗ Справочник.Контрагенты.КонтактнаяИнформация КАК К",
    "контакты вложенной таблицей": "ВЫБРАТЬ К.КонтактнаяИнформация.(Представление) КАК П ИЗ Справочник.Контрагенты КАК К",
    "звёздочка": "ВЫБРАТЬ * ИЗ Справочник.Контрагенты КАК К",
    "скобки": f"ВЫБРАТЬ (О.Субконто1).Наименование КАК Н ИЗ {LEDGER}.Остатки КАК О",
    "двойные скобки": f"ВЫБРАТЬ ((О.Субконто1)).Наименование КАК Н ИЗ {LEDGER}.Остатки КАК О",
    "порядок": f"ВЫБРАТЬ О.Субконто1 КАК К ИЗ {LEDGER}.Остатки КАК О УПОРЯДОЧИТЬ ПО О.Субконто1.Наименование",
    "приведение и вложение": f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ (ВЫБРАТЬ (О.Субконто1) КАК К ИЗ {LEDGER}.Остатки КАК О) КАК В1",
    "временная таблица с именем поля": f"ВЫБРАТЬ О.Субконто1 КАК К ПОМЕСТИТЬ Данные ИЗ {LEDGER}.Остатки КАК О; "
    "ВЫБРАТЬ Т.К.Наименование КАК Н ИЗ Данные КАК Т",
    "временная таблица без псевдонима": f"ВЫБРАТЬ О.Субконто1 КАК К ПОМЕСТИТЬ Данные ИЗ {LEDGER}.Остатки КАК О; "
    "ВЫБРАТЬ К.Наименование КАК Н ИЗ Данные",
    "две таблицы через запятую": f"ВЫБРАТЬ О.Субконто1 КАК К ПОМЕСТИТЬ Данные ИЗ {LEDGER}.Остатки КАК О; "
    "ВЫБРАТЬ Т.К.Наименование КАК Н ИЗ Справочник.Валюты КАК В1, Данные КАК Т",
    "свой регистр правил": "ВЫБРАТЬ Р.Имя КАК Н ИЗ РегистрСведений.imcp_Ограничения КАК Р",
}


@pytest.mark.parametrize("text", BYPASSES.values(), ids=[str(n) for n in range(len(BYPASSES))])
async def test_query_can_not_read_restricted_data(live_settings, text):
    with pytest.raises(ToolError) as info:
        await query(live_settings, text)
    assert info.value.code == "access_restricted"


@pytest.mark.parametrize(
    "text",
    [
        "ВЫБРАТЬ Д.Контрагент.Наименование КАК К, Д.Контрагент.ИНН КАК ИНН ИЗ Документ.РеализацияТоваровУслуг КАК Д",
        "ВЫБРАТЬ Д.Ответственный КАК А, КОЛИЧЕСТВО(*) КАК Ч ИЗ Документ.РеализацияТоваровУслуг КАК Д СГРУППИРОВАТЬ ПО Д.Ответственный",
        f"ВЫБРАТЬ О.Счет.Код КАК К, СУММА(О.СуммаОстатокДт) КАК С ИЗ {LEDGER}.Остатки КАК О СГРУППИРОВАТЬ ПО О.Счет.Код",
        f"ВЫБРАТЬ О.Субконто1 КАК Контрагент ПОМЕСТИТЬ ВТ ИЗ {LEDGER}.Остатки КАК О; "
        "ВЫБРАТЬ Д.Контрагент.Наименование КАК Н ИЗ Документ.РеализацияТоваровУслуг КАК Д",
        "ВЫБРАТЬ * ИЗ Справочник.Валюты КАК Т",
        f"ВЫБРАТЬ О.Субконто1 КАК К, О.СуммаОстаток КАК С ПОМЕСТИТЬ Данные ИЗ {LEDGER}.Остатки КАК О; "
        "ВЫБРАТЬ Т.К КАК К, Т.С КАК С ИЗ Данные КАК Т",
        f"ВЫБРАТЬ ВЫРАЗИТЬ(О.Субконто1 КАК Справочник.Контрагенты).Наименование КАК Н ИЗ {LEDGER}.Остатки КАК О",
        f"ВЫБРАТЬ В1.К.Наименование КАК Н ИЗ (ВЫБРАТЬ ВЫРАЗИТЬ(О.Субконто1 КАК Справочник.Контрагенты) КАК К ИЗ {LEDGER}.Остатки КАК О) КАК В1",
    ],
)
async def test_ordinary_queries_still_work(live_settings, text):
    assert (await query(live_settings, text))["rows"]


async def test_people_are_replaced_by_conditional_names(live_settings):
    rows = (await query(live_settings, f"ВЫБРАТЬ О.Субконто1 КАК К ИЗ {LEDGER}.Остатки КАК О", include_refs=True))["rows"]
    cells = [cell for (cell,) in rows if isinstance(cell, dict)]
    people = [cell for cell in cells if cell["text"].startswith("[ФизическиеЛица ")]
    assert people, "в тестовой базе нет остатков по физлицам"
    assert not any(cell.get("ref") for cell in people)
    assert not any("ФизическиеЛица" in (cell.get("ref") or "") for cell in cells)


PAYROLL = [
    "Документ.Отпуск", "Документ.ПлановоеУдержание", "Документ.ТрудовоеСоглашение", "Документ.ОтчетыПоСоциальномуФонду",
    "РегистрСведений.ПлановыеНачисленияНачало", "РегистрСведений.ПлановыеУдержанияОкончание",
    "РегистрСведений.ШтатноеРасписание", "РегистрСведений.ТабельПоЧасам", "РегистрНакопления.СоциальныйФонд",
    "РегистрРасчета.Начисления", "РегистрРасчета.Удержания", "Документ.ВедомостьЗаработнойПлаты", "Документ.ЗакрытиеМесяцаЗП",
    "Документ.Неявка", "Документ.Отработка", "РегистрНакопления.НалогиПоЗаработнойПлате", "РегистрСведений.СклоненияПредставленийОбъектов",
]


@pytest.mark.parametrize("name", PAYROLL)
async def test_payroll_is_closed_for_queries(live_settings, name):
    with pytest.raises(ToolError) as info:
        await query(live_settings, f"ВЫБРАТЬ ПЕРВЫЕ 1 * ИЗ {name} КАК Т")
    assert info.value.code == "access_restricted"


@pytest.mark.parametrize("field", ["Т.ВыплатаЗаработнойПлаты", "Т.ВыплатаЗаработнойПлаты.(ФизЛицо)", "Т.ВыплатаЗаработнойПлаты.СуммаПлатежа"])
async def test_payroll_section_of_cash_order_is_closed(live_settings, field):
    with pytest.raises(ToolError) as info:
        await query(live_settings, f"ВЫБРАТЬ {field} ИЗ Документ.РасходныйКассовыйОрдер КАК Т")
    assert info.value.code == "access_restricted"
    with pytest.raises(ToolError) as info:
        await query(live_settings, "ВЫБРАТЬ * ИЗ Документ.РасходныйКассовыйОрдер.ВыплатаЗаработнойПлаты КАК Т")
    assert info.value.code == "access_restricted"


PEOPLE_BALANCES = {
    "число": "О.СуммаОстатокКт",
    "представление": "ПРЕДСТАВЛЕНИЕ(О.СуммаОстатокКт)",
    "выражение": "О.СуммаОстатокКт * 2 + 1",
}


@pytest.mark.parametrize("field", PEOPLE_BALANCES.values(), ids=PEOPLE_BALANCES)
async def test_ledger_hides_amounts_next_to_people(live_settings, field):
    """Счёт 3520: общая сумма видна, по людям закрыта даже под условным номером."""
    result = await query(
        live_settings,
        f"ВЫБРАТЬ О.Счет.Код КАК Код, О.Субконто1 КАК Кто, {field} КАК Сумма ИЗ {LEDGER}.Остатки(, Счет.Код = \"3520\", , ) КАК О",
    )
    assert result["rows"]
    for code, person, amount in result["rows"]:
        assert code == "3520" and person.startswith("[ФизическиеЛица ") and amount == "[закрыто]"


async def test_balances_hide_amounts_next_to_people(live_settings):
    core, ledger = core_for(live_settings), {"register": "РегистрБухгалтерии.Хозрасчетный", "account": "3520"}
    total = await core.call_tool("balances", ledger, CALLER)
    assert any(isinstance(value, (int, float)) and value for value in total["rows"][0])
    people = await core.call_tool("balances", {**ledger, "group_by": ["Субконто1"]}, CALLER)
    assert people["rows"]
    for row in people["rows"]:
        assert not [value for value in row if isinstance(value, (int, float)) and value]


@pytest.mark.parametrize("name", ["Справочник.ФизическиеЛица", "РегистрСведений.imcp_Ограничения", *PAYROLL])
async def test_restricted_objects_are_invisible(live_settings, name):
    core = core_for(live_settings)
    for tool, arguments in (("describe_object", {"object": name}), ("find", {"text": "ив", "objects": [name]})):
        with pytest.raises(ToolError) as info:
            await core.call_tool(tool, arguments, CALLER)
        assert info.value.code == "object_not_found"
    listed = await core.call_tool("list_objects", {"filter": name.split(".")[1]}, CALLER)
    assert name not in [item["object"] for item in listed["objects"]]


# --- правила клиента и журнал: нужен администратор тестовой базы ---

needs_admin = pytest.mark.skipif(not os.environ.get("IMCP_IT_COM"), reason="не задан IMCP_IT_COM")


def call(obj, name, *args):
    obj._FlagAsMethod(name)
    return getattr(obj, name)(*args)


@pytest.fixture(scope="module")
def base():
    pythoncom = pytest.importorskip("pythoncom")
    client = pytest.importorskip("win32com.client")
    pythoncom.CoInitialize()
    return call(client.Dispatch("V83.COMConnector"), "Connect", os.environ["IMCP_IT_COM"])


def record_set(base):
    return call(base.InformationRegisters.imcp_Ограничения, "CreateRecordSet")


@pytest.fixture
def set_rules(base):
    """Заменяет правила на время теста, затем возвращает прежние."""
    saved = record_set(base)
    call(saved, "Read")

    def _set(rules: dict[str, str]) -> None:
        records = record_set(base)
        for name, mode in rules.items():
            record = call(records, "Add")
            record.Имя, record.Режим = name, mode
        call(records, "Write")

    yield _set
    call(saved, "Write")


@pytest.mark.admin
@needs_admin
async def test_rules_from_register(live_settings, set_rules):
    core = core_for(live_settings)
    banks, units = "Справочник.Банки", "Справочник.КлассификаторЕдиницИзмерения"
    await core.call_tool("describe_object", {"object": banks}, CALLER)
    unit_query = f"ВЫБРАТЬ ПЕРВЫЕ 1 Т.Ссылка КАК С ИЗ {units} КАК Т"

    set_rules({banks: "Закрыто", units: "обезличивать", "Справочник.Валюты.НаименованиеПолное": "Закрыто"})
    with pytest.raises(ToolError) as info:
        await core.call_tool("describe_object", {"object": banks}, CALLER)
    assert info.value.code == "object_not_found"
    for text in (f"ВЫБРАТЬ Т.Код КАК К ИЗ {banks} КАК Т", unit_query, "ВЫБРАТЬ Т.НаименованиеПолное КАК Н ИЗ Справочник.Валюты КАК Т"):
        with pytest.raises(ToolError) as info:
            await query(live_settings, text)
        assert info.value.code == "access_restricted"
    described = await core.call_tool("describe_object", {"object": "Справочник.Валюты"}, CALLER)
    assert "НаименованиеПолное" not in json.dumps(described, ensure_ascii=False)

    set_rules({banks: "Разрешено"})
    await core.call_tool("describe_object", {"object": banks}, CALLER)
    assert (await query(live_settings, unit_query))["row_count"] <= 1


@pytest.mark.admin
@needs_admin
@pytest.mark.parametrize("rule", [("Справочник.Банки", "Закрыть"), ("Банки", "Закрыто"), ("Справочник.Банки.Код.Лишнее", "Закрыто")])
def test_wrong_rule_is_not_saved(base, set_rules, rule):
    with pytest.raises(Exception):
        set_rules(dict([rule]))
    current = record_set(base)
    call(current, "Read")
    assert rule not in [(record.Имя, record.Режим) for record in (call(current, "Get", n) for n in range(call(current, "Count")))]


@pytest.mark.admin
@needs_admin
async def test_every_call_is_written_to_1c_journal(live_settings, base):
    mark = "imcp" + uuid.uuid4().hex[:12]
    caller = Caller(entry="test", client="pytest-журнал", client_version="1.0", model="модель-теста")
    core = core_for(replace(live_settings, anonymize=False))
    started = datetime.datetime.now() - datetime.timedelta(minutes=2)
    await core.call_tool("find", {"text": mark, "objects": ["Справочник.Валюты"]}, caller)
    with pytest.raises(ToolError):
        await core.call_tool("find", {"text": mark, "objects": ["Справочник.ФизическиеЛица"]}, caller)

    selection = call(base, "NewObject", "Structure")
    call(selection, "Insert", "Event", "IncodeMCP.Вызов")
    call(selection, "Insert", "StartDate", started)

    def read() -> list[tuple[str, str]]:
        table = call(base, "NewObject", "ValueTable")
        call(base, "UnloadEventLog", table, selection, "UserName,Comment")
        rows = [call(table, "Get", number) for number in range(call(table, "Count"))]
        # Порядок колонок задаёт платформа: пользователь, затем комментарий.
        return [(str(call(row, "Get", 1)), str(call(row, "Get", 0))) for row in rows]

    # Сервер 1С пишет журнал регистрации с небольшой задержкой.
    for _ in range(10):
        found = read()
        mine = [(comment, user) for comment, user in found if mark in comment]
        if len(mine) == 2:
            break
        await asyncio.sleep(0.5)
    assert len(mine) == 2
    assert all(user == live_settings.onec_user for _, user in mine)
    assert all(part in mine[0][0] for part in ("find", "pytest-журнал 1.0", "модель-теста", "длительность"))
    assert sorted("отказ object_not_found" in comment for comment, _ in mine) == [False, True]
    assert live_settings.onec_password not in json.dumps(found, ensure_ascii=False)
