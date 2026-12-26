"""Обезличивание. Все люди, телефоны и номера вымышлены."""
import json

import pytest
from fake_onec import REF

from incode_mcp.core import Caller
from incode_mcp.privacy import Anonymizer

CALLER = Caller(entry="mcp-stdio", client="тестовый-клиент")


@pytest.mark.parametrize(
    ("text", "secret", "kind"),
    [
        ("Выдано под отчёт Тестов Пробник Вымышлевич", "Пробник", "ФИО"),
        ("ТЕСТОВ ПРОБНИК ВЫМЫШЛЕВИЧ", "ПРОБНИК", "ФИО"),
        ("Оплата от Тестовой Пробы Вымышлевны за январь", "Тестовой", "ФИО"),
        ("Тестбек уулу Пробник", "Тестбек", "ФИО"),
        ("Пробова Тест кызы, аванс", "Пробова", "ФИО"),
        ("Подпись: Тестов П.В.", "Тестов", "ФИО"),
        ("П. В. Тестов принял", "Тестов", "ФИО"),
        ("ИП Тестов Пробник", "Тестов", "ФИО"),
        ('ИП "Тестбаева Проба"', "Тестбаева", "ФИО"),
        ("ИП ТЕСТОВ", "ТЕСТОВ", "ФИО"),
        ("Тестов Нурлан", "Тестов", "ФИО"),
        ("нал. Айгуль Тестова", "Тестова", "ФИО"),
        ("Асанов Бакыт", "Асанов", "ФИО"),
        ("тел. +996 555 12-34-56", "12-34-56", "телефон"),
        ("0555 123456 звонить", "123456", "телефон"),
        ("(0312) 12 34 56", "12 34 56", "телефон"),
        ("996700123456", "996700123456", "телефон"),
        ("+7 (701) 123-45-67", "123-45-67", "телефон"),
        ("почта test.person@example.com", "test.person", "e-mail"),
        ("ИНН 20101199012345", "20101199012345", "ПИН"),
        ("ID1234567", "1234567", "паспорт"),
        ("паспорт AN 7654321, выдан", "7654321", "паспорт"),
    ],
)
def test_personal_data_is_hidden(text, secret, kind):
    cleaned = Anonymizer().clean_text(text)
    assert secret not in cleaned
    assert f"[{kind} " in cleaned


@pytest.mark.parametrize(
    "text",
    [
        'ОсОО "Вымышленная Компания"',
        "ОсОО Асанов и Ко",
        "01234567890123",  # ИНН организации начинается с нуля
        "Реализация товаров и услуг 0000-000123 от 12.01.2026 10:15:00",
        "00000001234",
        "1240000012345678",  # банковский счёт
        "Бензин Аи-92",
        "Резина Зимняя 205/55 R16",
        "Магазин Центральный",
        "Основной склад",
        "Банк Бакыт",
        "2026-02-05T10:00:00",
        REF,
        "Кабель ВВГ 3х2.5, 100 м",
        "Счет на оплату № 555 от 01.02.2026",
        "Номенклатура Роза красная",
        "Дебиторская задолженность покупателей",
        "ул. Асанова Нурлана 15",
    ],
)
def test_ordinary_text_is_not_changed(text):
    assert Anonymizer().clean_text(text) == text


def test_same_value_gets_same_name_inside_one_process():
    anonymizer = Anonymizer()
    first, second = anonymizer.clean_text("ИП Тестов Пробник"), anonymizer.clean_text("Договор: ИП Тестов  Пробник")
    assert first[3:] == second[len("Договор: ИП ") :]
    assert Anonymizer().clean_text("ИП Тестов Пробник") != first


def test_repeated_cleaning_changes_nothing():
    anonymizer = Anonymizer()
    once = anonymizer.clean_text("ИП Тестов Пробник, тел. 0555123456, [ФизическиеЛица 1a2b3c4d]")
    assert anonymizer.clean_text(once) == once


async def test_result_of_data_tool_is_cleaned(make_core, fake):
    fake.rows = [["ИП Тестов Пробник", 100.5], [{"text": "Тестов П.В., 0555123456", "ref": REF}, 7]]
    result = await make_core().call_tool("run_query", {"query": "ВЫБРАТЬ 1"}, CALLER)
    text = json.dumps(result, ensure_ascii=False)
    assert "Тестов" not in text and "0555123456" not in text
    assert REF in text and result["rows"][0][1] == 100.5 and result["columns"] == ["Контрагент", "Сумма"]
    assert result["anonymized"] == 3


async def test_anonymization_can_be_switched_off(make_core, fake):
    fake.rows = [["ИП Тестов Пробник", 100.5]]
    result = await make_core(anonymize=False).call_tool("run_query", {"query": "ВЫБРАТЬ 1"}, CALLER)
    assert result["rows"][0][0] == "ИП Тестов Пробник" and "anonymized" not in result
