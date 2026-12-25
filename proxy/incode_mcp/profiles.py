"""Профили конфигураций: особенности конкретных конфигураций вынесены из ядра.

Ядро работает через метаданные и от профиля не зависит. Профиль добавляет готовые
запросы и подсказки. В срезе 1 профиль только определяется по имени и версии конфигурации.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

GENERIC = {"id": "generic", "title": "Без профиля: доступны только общие инструменты"}


@dataclass(frozen=True)
class Profile:
    id: str
    title: str
    configuration: str
    version_prefix: str = ""


class Profiles:
    def __init__(self, items: list[Profile]) -> None:
        self._items = items

    @classmethod
    def load(cls, directory: str | Path | None) -> Profiles:
        path = Path(directory) if directory else default_dir()
        index = path / "index.json"
        if not index.is_file():
            return cls([])
        data = json.loads(index.read_text(encoding="utf-8"))
        return cls(
            [
                Profile(
                    id=str(item["id"]),
                    title=str(item["title"]),
                    configuration=str(item["configuration"]),
                    version_prefix=str(item.get("version_prefix", "")),
                )
                for item in data.get("profiles", [])
            ]
        )

    def detect(self, configuration: str, version: str) -> dict[str, str]:
        for item in self._items:
            if item.configuration == configuration and version.startswith(item.version_prefix):
                return {"id": item.id, "title": item.title}
        return dict(GENERIC)


def default_dir() -> Path:
    """Папка profiles в корне репозитория (рядом с proxy)."""
    return Path(__file__).resolve().parents[2] / "profiles"
