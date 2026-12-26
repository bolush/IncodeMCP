"""Готовые отчёты профиля: из описания отчёта и параметров модели собирается запрос для run_query.

Модель выбирает только отчёт, даты и отбор. Текст запроса берётся из профиля, поэтому модель не может
в нём ошибиться, а права, ограничения данных и лимиты действуют те же, что и у run_query.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

from .profiles import Report

TOTAL_MARK = "общий итог"
ROW_KIND_COLUMN = "ВидСтроки"


class ReportError(ValueError):
    pass


def period(report: Report, arguments: dict[str, Any], today: date) -> tuple[date | None, date]:
    """Начало и конец периода. По умолчанию: сегодня, для отчётов за период с начала месяца."""
    end = _date(arguments, "date_to") or today
    if report.period == "date":
        return None, end
    start = _date(arguments, "date_from") or end.replace(day=1)
    if start > end:
        raise ReportError("date_from позже, чем date_to.")
    return start, end


def build_query(report: Report, start: date | None, end: date, found: list[str] | None, account: str) -> tuple[str, str]:
    """Текст запроса и параметры строкой JSON."""
    if account and not report.account_condition:
        raise ReportError(f"У отчёта {report.name} нет отбора по счёту.")
    text = report.query.replace("{search}", report.search_condition if found is not None else "ИСТИНА")
    text = text.replace("{account}", report.account_condition if account else "ИСТИНА")
    values: dict[str, Any] = {
        **report.parameters,
        # Остатки виртуальной таблицы берутся на начало переданного момента, поэтому нужен следующий день.
        "ПослеДаты": (end + timedelta(days=1)).isoformat(),
        "Конец": f"{end.isoformat()}T23:59:59",
        "Найденные": found,
        "КодСчета": {"string": account},
    }
    if start is not None:
        values["Начало"] = start.isoformat()
    used = {name: value for name, value in values.items() if f"&{name}" in text}
    return text, json.dumps(used, ensure_ascii=False)


def shape(report: Report, start: date | None, end: date, raw: dict[str, Any]) -> dict[str, Any]:
    """Отделяет строку общего итога от строк отчёта."""
    columns, rows = list(raw["columns"]), list(raw["rows"])
    totals: dict[str, Any] | None = None
    if columns and columns[-1] == ROW_KIND_COLUMN:
        columns.pop()
        body = []
        for row in rows:
            if row[-1] == TOTAL_MARK:
                totals = {name: value for name, value in zip(columns, row) if isinstance(value, (int, float))}
            else:
                body.append(row[:-1])
        rows = body
    result: dict[str, Any] = {"report": report.name, "title": report.title}
    if start is not None:
        result["date_from"] = start.isoformat()
    result.update({"date_to": end.isoformat(), "columns": columns, "rows": rows, "row_count": len(rows)})
    if totals is not None:
        result["totals"] = totals
    result["truncated"] = bool(raw.get("truncated"))
    if report.note:
        result["note"] = report.note
    if raw.get("access_note"):
        result["access_note"] = raw["access_note"]
    return result


def _date(arguments: dict[str, Any], name: str) -> date | None:
    value = str(arguments.get(name) or "").strip()
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        raise ReportError(f"{name}: нужна дата вида ГГГГ-ММ-ДД.") from None
