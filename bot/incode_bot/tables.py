"""Таблица для Telegram: до 10 строк текстом, больше файлом Excel."""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any

MAX_TEXT_ROWS = 10
MAX_CELL = 80
_DATE = re.compile(r"^\d{4}-\d\d-\d\d(T\d\d:\d\d:\d\d)?$")


def number(value: int | float) -> str:
    """1234567.5 -> «1 234 567.50», целые без копеек."""
    text = f"{value:,.2f}" if isinstance(value, float) and not value.is_integer() else f"{int(value):,}"
    return text.replace(",", " ")


def caption(name: str) -> str:
    """СуммаОстаток -> «Сумма остаток»: имена колонок в запросах пишутся слитно."""
    words = re.sub(r"(?<=[а-яёa-z0-9])(?=[А-ЯЁA-Z])|(?<=[А-ЯЁA-Z])(?=[А-ЯЁA-Z][а-яёa-z])", " ", name)
    return words[:1] + words[1:].lower() if not words.isupper() else words


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def plain(value: Any) -> str:
    """Значение ячейки для человека. Ссылка 1С приходит объектом с представлением."""
    if isinstance(value, dict):
        value = value.get("presentation") or value.get("name") or ""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "да" if value else "нет"
    if is_number(value):
        return number(value)
    text = str(value)
    if _DATE.match(text):
        moment = datetime.fromisoformat(text)
        return moment.strftime("%d.%m.%Y" if (moment.hour, moment.minute) == (0, 0) else "%d.%m.%Y %H:%M")
    text = " ".join(text.split())
    return text if len(text) <= MAX_CELL else text[: MAX_CELL - 1] + "…"


def as_text(columns: list[str], rows: list[list[Any]]) -> str:
    """Каждая строка таблицы в две строки текста: так она читается и на узком экране телефона."""
    lines = []
    for index, row in enumerate(rows, 1):
        names = [plain(cell) for cell in row if not is_number(cell) and plain(cell)]
        numbers = [f"{caption(column)}: {number(cell)}" for column, cell in zip(columns, row) if is_number(cell) and cell]
        lines.append(f"{index}. " + (", ".join(names) or "без названия"))
        if numbers:
            lines.append("    " + "; ".join(numbers))
    return "\n".join(lines)


def as_excel(title: str, columns: list[str], rows: list[list[Any]], totals: dict[str, Any] | None = None) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "Данные"
    sheet["A1"] = title
    sheet["A1"].font = Font(bold=True, size=13)
    sheet.append([])
    sheet.append([caption(column) for column in columns])
    widths = [len(caption(column)) for column in columns]
    for cell in sheet[3]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    for row in rows:
        values = [_excel_value(cell) for cell in row]
        sheet.append(values)
        widths = [max(width, min(60, len(plain(value)))) for width, value in zip(widths, row)]
        _finish_row(sheet, sheet.max_row)
    if totals:
        sheet.append([totals.get(column, "Итого" if index == 0 else None) for index, column in enumerate(columns)])
        _finish_row(sheet, sheet.max_row)
        for cell in sheet[sheet.max_row]:
            cell.font = Font(bold=True)
    for index, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(index)].width = width + 3
    sheet.freeze_panes = "A4"
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def _finish_row(sheet: Any, index: int) -> None:
    for cell in sheet[index]:
        if isinstance(cell.value, str):
            # Текст из базы вида «=1+1» остаётся текстом, а не формулой.
            cell.data_type = "s"
        elif isinstance(cell.value, float):
            cell.number_format = "#,##0.00"
        elif isinstance(cell.value, (date, datetime)):
            cell.number_format = "DD.MM.YYYY"


def _excel_value(value: Any) -> Any:
    if value is None or is_number(value):
        return value
    if isinstance(value, str) and _DATE.match(value):
        return datetime.fromisoformat(value)
    if isinstance(value, str):
        # Управляющие знаки Excel не принимает.
        return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)[:32_000]
    return plain(value)
