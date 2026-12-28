"""Журнал вызовов на стороне прокси: кто, когда, какой клиент и модель, инструмент, параметры, итог.

Формат: по одной строке JSON на вызов. Секреты в журнал не попадают: пишутся только
аргументы инструмента (обрезанные) и сведения о вызывающем.
Тот же вызов записан в журнале регистрации 1С, событие IncodeMCP.Вызов.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_PARAMS_CHARS = 2000


class AuditLog:
    def __init__(self, path: str | None) -> None:
        self._path = Path(path) if path else None
        self._lock = threading.Lock()
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def write(
        self,
        *,
        entry: str,
        client: str,
        client_version: str,
        model: str,
        provider: str = "",
        user: str,
        tool: str,
        arguments: dict[str, Any],
        rows: int | None,
        duration_ms: int,
        error: str | None,
        base: str = "",
        question: str = "",
    ) -> dict[str, Any]:
        params = json.dumps(arguments, ensure_ascii=False, default=str)
        if len(params) > MAX_PARAMS_CHARS:
            params = params[:MAX_PARAMS_CHARS] + "...(обрезано)"
        record = {
            "ts": _now(),
            "entry": entry,
            "client": client,
            "client_version": client_version,
            "model": model,
            "provider": provider,
            "user": user,
            "tool": tool,
            "params": params,
            "rows": rows,
            "duration_ms": duration_ms,
            "error": error,
        }
        # Вход с одной базой этих полей не знает, его строки остаются прежними.
        record.update({name: value for name, value in (("base", base), ("question", question)) if value})
        self._append(record)
        return record

    def event(self, entry: str, event: str, **details: Any) -> None:
        """Событие входа, а не вызов инструмента: подключение, отказ, отзыв. Кодов и токенов здесь быть не должно."""
        self._append({"ts": _now(), "entry": entry, "event": event, **details})

    def _append(self, record: dict[str, Any]) -> None:
        if self._path is not None:
            line = json.dumps(record, ensure_ascii=False)
            with self._lock, self._path.open("a", encoding="utf-8") as stream:
                stream.write(line + "\n")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")
