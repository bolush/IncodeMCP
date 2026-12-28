"""Память бота владельца между перезапусками: один файл JSON, запись целиком и сразу.

Здесь номер последнего принятого сообщения, выбранная база, разговоры с Claude и вопросы без ответа.
Данных учёта в файле нет.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("incode_bot")

SAVE_ATTEMPTS = 10


class State:
    def __init__(self, path: Path) -> None:
        self._path = path
        self.offset: int | None = None  # с какого номера просить сообщения у Telegram
        self.base = ""
        self.base_at = 0.0
        self.sessions: dict[str, dict[str, Any]] = {}  # имя базы: {id, at, questions}
        self.waiting: list[dict[str, Any]] = []  # принятые вопросы без ответа, первый в работе
        self.pending = ""  # вопрос ждёт выбора базы
        self.last_question = ""  # для команды «повторить»
        self.login_warned = ""  # день, когда предупреждали об окончании входа
        self.limits: dict[str, Any] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            # Повреждённый файл не должен останавливать бота: он начнёт с чистой памяти, старый файл останется рядом.
            log.error("Файл состояния не читается, начинаю с чистого. Старый сохранён с окончанием .bad")
            try:
                os.replace(self._path, self._path.with_suffix(".bad"))
            except OSError:
                pass
            return
        for name, kind in _FIELDS.items():
            if isinstance(raw.get(name), kind):
                setattr(self, name, raw[name])

    def save(self) -> None:
        """Сбой записи бота не останавливает: память в процессе верная, следующая запись её сохранит."""
        for attempt in range(SAVE_ATTEMPTS):
            try:
                self._write()
                return
            except OSError as exc:
                # Антивирус или резервное копирование могут на миг занять файл.
                if attempt == SAVE_ATTEMPTS - 1:
                    log.error("Состояние не записано: %s", type(exc).__name__)
                else:
                    time.sleep(0.05)

    def _write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        draft = self._path.with_suffix(".tmp")
        with draft.open("w", encoding="utf-8") as stream:
            json.dump({name: getattr(self, name) for name in _FIELDS}, stream, ensure_ascii=False, indent=1)
            stream.flush()
            os.fsync(stream.fileno())  # компьютер могут выключить в любой момент
        os.replace(draft, self._path)


_FIELDS: dict[str, Any] = {
    "offset": int, "base": str, "base_at": (int, float), "sessions": dict, "waiting": list,
    "pending": str, "last_question": str, "login_warned": str, "limits": dict,
}


class InstanceLock:
    """Второй экземпляр бота на этом компьютере не запустится. Замок снимает сама система, даже после сбоя."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: Any = None

    def acquire(self) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        file = self._path.open("a+")
        try:
            file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return False
        self._file = file
        return True

    def release(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None
