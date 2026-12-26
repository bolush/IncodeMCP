"""Профили конфигураций: особенности конкретных конфигураций вынесены из ядра.

Ядро работает через метаданные и от профиля не зависит. Профиль добавляет готовые отчёты, подсказки для модели
и список справочников, в которых искать сначала. Файлы: profiles/index.json и profiles/<id>.json,
описание формата в docs/profiles.md.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ConfigError

GENERIC_TITLE = "Без профиля: доступны только общие инструменты"


class ProfileError(ConfigError):
    """Ошибка в файле профиля: прокси с таким профилем не запускается."""


@dataclass(frozen=True)
class Report:
    name: str
    title: str
    query: str
    period: str  # date: на дату, range: за период
    parameters: dict[str, Any] = field(default_factory=dict)
    note: str = ""
    account_condition: str = ""
    search_objects: tuple[str, ...] = ()
    search_condition: str = ""

    @classmethod
    def from_json(cls, name: str, data: dict[str, Any]) -> Report:
        search = data.get("search") or {}
        report = cls(
            name=name,
            title=str(data["title"]),
            query="\n".join(data["query"]),
            period=str(data["period"]),
            parameters=dict(data.get("parameters", {})),
            note=str(data.get("note", "")),
            account_condition=str(data.get("account", "")),
            search_objects=tuple(search.get("objects", [])),
            search_condition=str(search.get("condition", "")),
        )
        if report.period not in ("date", "range"):
            raise ProfileError(f"{name}: period должен быть date или range")
        if ("{search}" in report.query) != bool(report.search_condition and report.search_objects):
            raise ProfileError(f"{name}: раздел search и место {{search}} в запросе нужны вместе")
        if ("{account}" in report.query) != bool(report.account_condition):
            raise ProfileError(f"{name}: условие account и место {{account}} в запросе нужны вместе")
        return report


@dataclass(frozen=True)
class Profile:
    id: str
    title: str
    configuration: str = ""
    version_prefix: str = ""
    checked: str = ""
    hints: tuple[str, ...] = ()
    find_objects: tuple[str, ...] = ()
    reports: dict[str, Report] = field(default_factory=dict)

    def summary(self) -> dict[str, Any]:
        """Что показать модели в get_info."""
        result: dict[str, Any] = {"id": self.id, "title": self.title}
        if self.reports:
            result["reports"] = [{"report": report.name, "title": report.title} for report in self.reports.values()]
        if self.hints:
            result["hints"] = list(self.hints)
        return result


GENERIC = Profile(id="generic", title=GENERIC_TITLE)


class Profiles:
    def __init__(self, items: list[Profile]) -> None:
        self._items = items

    @classmethod
    def load(cls, directory: str | Path | None) -> Profiles:
        path = Path(directory) if directory else default_dir()
        index = path / "index.json"
        items = []
        for entry in _read(index).get("profiles", []):
            data = _read(path / f"{entry['id']}.json")
            items.append(
                Profile(
                    id=str(entry["id"]),
                    title=str(data["title"]),
                    configuration=str(entry["configuration"]),
                    version_prefix=str(entry.get("version_prefix", "")),
                    checked=str(data.get("checked", "")),
                    hints=tuple(data.get("hints", [])),
                    find_objects=tuple(data.get("find_objects", [])),
                    reports={name: Report.from_json(name, report) for name, report in data.get("reports", {}).items()},
                )
            )
        return cls(items)

    def detect(self, configuration: str, version: str) -> Profile:
        for item in self._items:
            if item.configuration == configuration and version.startswith(item.version_prefix):
                return item
        return GENERIC


def _read(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ProfileError(f"Не удалось прочитать профиль {path.name}: {exc}") from None


def default_dir() -> Path:
    """В установленном пакете профили лежат внутри него, в репозитории это папка profiles рядом с proxy."""
    packaged = Path(__file__).resolve().parent / "profiles_data"
    return packaged if packaged.is_dir() else Path(__file__).resolve().parents[2] / "profiles"
