"""Хранилище шлюза: клиенты, коды подключения, подключения и токены. Один файл SQLite.

Коды и токены лежат только в виде SHA-256: по файлу базы войти нельзя. Секрет клиента (его проверяет SDK)
хранится как есть, но без кода от администратора или токена он ничего не открывает.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # 32 знака без похожих: нет 0, 1, I, O
CODE_LENGTH = 12  # 60 бит
CODE_TTL = 15 * 60
REQUEST_TTL = 10 * 60
REQUEST_ATTEMPTS = 5
AUTH_CODE_TTL = 120
ACCESS_TTL = 60 * 60
REFRESH_TTL = 30 * 24 * 60 * 60
ROTATION_GRACE = 30  # клиент не получил ответ и повторил обновление с тем же токеном
MAX_CLIENTS = 1000
UNUSED_CLIENT_TTL = 24 * 60 * 60

SCHEMA = """
CREATE TABLE IF NOT EXISTS clients (
    client_id TEXT PRIMARY KEY, data TEXT NOT NULL, provider TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS connect_codes (
    hash TEXT PRIMARY KEY, account TEXT NOT NULL, onec_user TEXT NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS requests (
    hash TEXT PRIMARY KEY, client_id TEXT NOT NULL, params TEXT NOT NULL, attempts INTEGER NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS grants (
    id TEXT PRIMARY KEY, account TEXT NOT NULL, onec_user TEXT NOT NULL, client_id TEXT NOT NULL, provider TEXT NOT NULL,
    resource TEXT NOT NULL, scopes TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL, last_used REAL,
    revoked TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS auth_codes (
    hash TEXT PRIMARY KEY, grant_id TEXT NOT NULL, params TEXT NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS tokens (
    hash TEXT PRIMARY KEY, grant_id TEXT NOT NULL, kind TEXT NOT NULL, expires REAL NOT NULL, rotated REAL);
CREATE INDEX IF NOT EXISTS tokens_grant ON tokens (grant_id);
"""


def digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_code(value: str) -> str:
    return "".join(char for char in value.upper() if char.isalnum())


class Store:
    def __init__(self, path: str, clock: Callable[[], float] = time.time) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, timeout=5, isolation_level=None, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        # Команды code и revoke пишут в тот же файл из другого процесса.
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """Запись одной транзакцией: проверка и изменение неразделимы и для другого процесса."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _one(self, sql: str, *values: Any) -> sqlite3.Row | None:
        with self._lock:
            return self._db.execute(sql, values).fetchone()

    # Клиенты

    def add_client(self, client_id: str, data: str, provider: str) -> bool:
        """False: зарегистрировано слишком много клиентов."""
        now = self.clock()
        with self._write() as db:
            db.execute(
                "DELETE FROM clients WHERE created < ? AND client_id NOT IN (SELECT client_id FROM grants) "
                "AND client_id NOT IN (SELECT client_id FROM requests WHERE expires > ?)",
                (now - UNUSED_CLIENT_TTL, now),
            )
            if db.execute("SELECT COUNT(*) FROM clients").fetchone()[0] >= MAX_CLIENTS:
                return False
            db.execute("INSERT INTO clients VALUES (?, ?, ?, ?)", (client_id, data, provider, now))
        return True

    def client(self, client_id: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM clients WHERE client_id = ?", client_id)

    # Код подключения от администратора

    def issue_code(self, account: str, onec_user: str = "") -> str:
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        now = self.clock()
        with self._write() as db:
            db.execute("DELETE FROM connect_codes WHERE expires < ? OR account = ?", (now, account))
            db.execute("INSERT INTO connect_codes VALUES (?, ?, ?, ?)", (digest(code), account, onec_user, now + CODE_TTL))
        return "-".join(code[start : start + 4] for start in range(0, CODE_LENGTH, 4))

    # Запрос на подключение, который ждёт ввода кода

    def add_request(self, client_id: str, params: dict[str, Any]) -> str:
        key = secrets.token_urlsafe(32)
        now = self.clock()
        with self._write() as db:
            db.execute("DELETE FROM requests WHERE expires < ?", (now,))
            db.execute("INSERT INTO requests VALUES (?, ?, ?, 0, ?)", (digest(key), client_id, json.dumps(params), now + REQUEST_TTL))
        return key

    def request(self, key: str) -> sqlite3.Row | None:
        return self._one("SELECT * FROM requests WHERE hash = ? AND expires > ?", digest(key), self.clock())

    def drop_request(self, key: str) -> None:
        with self._write() as db:
            db.execute("DELETE FROM requests WHERE hash = ?", (digest(key),))

    def approve(self, key: str, code: str, provider: str, resource: str, grant_days: int) -> tuple[str, sqlite3.Row] | None:
        """Меняет код подключения на код входа OAuth. None: код не подошёл, попытка засчитана."""
        now = self.clock()
        with self._write() as db:
            request = db.execute("SELECT * FROM requests WHERE hash = ? AND expires > ?", (digest(key), now)).fetchone()
            if request is None:
                return None
            found = db.execute(
                "SELECT * FROM connect_codes WHERE hash = ? AND expires > ?", (digest(normalize_code(code)), now)
            ).fetchone()
            if found is None:
                if request["attempts"] + 1 >= REQUEST_ATTEMPTS:
                    db.execute("DELETE FROM requests WHERE hash = ?", (digest(key),))
                else:
                    db.execute("UPDATE requests SET attempts = attempts + 1 WHERE hash = ?", (digest(key),))
                return None
            db.execute("DELETE FROM connect_codes WHERE hash = ?", (found["hash"],))
            db.execute("DELETE FROM requests WHERE hash = ?", (digest(key),))
            grant_id, auth_code = secrets.token_hex(16), secrets.token_urlsafe(32)
            params = json.loads(request["params"])
            db.execute(
                "INSERT INTO grants (id, account, onec_user, client_id, provider, resource, scopes, created, expires) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (grant_id, found["account"], found["onec_user"], request["client_id"], provider, resource,
                 " ".join(params["scopes"]), now, now + grant_days * 86400),
            )
            db.execute(
                "INSERT INTO auth_codes (hash, grant_id, params, expires) VALUES (?, ?, ?, ?)",
                (digest(auth_code), grant_id, request["params"], now + AUTH_CODE_TTL),
            )
            grant = db.execute("SELECT * FROM grants WHERE id = ?", (grant_id,)).fetchone()
        return auth_code, grant

    # Коды входа и токены

    def auth_code(self, code: str) -> sqlite3.Row | None:
        return self._one(
            "SELECT c.*, g.client_id, g.account, g.resource, g.scopes FROM auth_codes c JOIN grants g ON g.id = c.grant_id "
            "WHERE c.hash = ? AND g.revoked = ''",
            digest(code),
        )

    def use_auth_code(self, code: str) -> tuple[str, str] | None:
        """Пара токенов. None: код уже использован, тогда всё подключение закрывается (RFC 6749, раздел 4.1.2)."""
        with self._write() as db:
            row = db.execute("SELECT * FROM auth_codes WHERE hash = ?", (digest(code),)).fetchone()
            if row is None or row["expires"] < self.clock():
                return None
            if row["used"]:
                self._close(db, row["grant_id"], "повторный код входа")
                return None
            db.execute("UPDATE auth_codes SET used = 1 WHERE hash = ?", (row["hash"],))
            return self._new_pair(db, row["grant_id"])

    def token(self, token: str, kind: str) -> sqlite3.Row | None:
        """Действующий токен вместе с подключением. Замещённый refresh-токен тоже возвращается: его проверит rotate."""
        now = self.clock()
        row = self._one(
            "SELECT t.hash, t.grant_id, t.expires AS token_expires, t.rotated, g.*, c.data AS client_data FROM tokens t "
            "JOIN grants g ON g.id = t.grant_id JOIN clients c ON c.client_id = g.client_id "
            "WHERE t.hash = ? AND t.kind = ? AND t.expires > ? AND g.revoked = '' AND g.expires > ?",
            digest(token), kind, now, now,
        )
        if row is not None and kind == "access" and now - (row["last_used"] or 0) > 60:
            with self._write() as db:
                db.execute("UPDATE grants SET last_used = ? WHERE id = ?", (now, row["grant_id"]))
        return row

    def rotate(self, refresh: str) -> tuple[str, str] | None:
        """Новая пара вместо старой. None: токен уже заменён раньше, значит его украли; подключение закрыто."""
        now = self.clock()
        with self._write() as db:
            row = db.execute("SELECT * FROM tokens WHERE hash = ? AND kind = 'refresh'", (digest(refresh),)).fetchone()
            if row is None:
                return None
            if row["rotated"] is not None and now - row["rotated"] > ROTATION_GRACE:
                self._close(db, row["grant_id"], "повторный refresh-токен")
                return None
            if row["rotated"] is None:
                db.execute("UPDATE tokens SET rotated = ? WHERE hash = ?", (now, row["hash"]))
            db.execute("DELETE FROM tokens WHERE grant_id = ? AND expires < ?", (row["grant_id"], now))
            return self._new_pair(db, row["grant_id"])

    def _new_pair(self, db: sqlite3.Connection, grant_id: str) -> tuple[str, str]:
        now = self.clock()
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        db.executemany(
            "INSERT INTO tokens (hash, grant_id, kind, expires) VALUES (?, ?, ?, ?)",
            [(digest(access), grant_id, "access", now + ACCESS_TTL), (digest(refresh), grant_id, "refresh", now + REFRESH_TTL)],
        )
        return access, refresh

    @staticmethod
    def _close(db: sqlite3.Connection, grant_id: str, reason: str) -> None:
        db.execute("UPDATE grants SET revoked = ? WHERE id = ? AND revoked = ''", (reason, grant_id))
        db.execute("DELETE FROM tokens WHERE grant_id = ?", (grant_id,))

    # Управление

    def revoke_grant(self, grant_id: str, reason: str) -> None:
        with self._write() as db:
            self._close(db, grant_id, reason)

    def revoke_account(self, account: str | None) -> int:
        """Закрывает все подключения учётной записи, None: вообще все. Невведённые коды тоже гасятся."""
        with self._write() as db:
            rows = db.execute("SELECT id FROM grants WHERE revoked = '' AND (? IS NULL OR account = ?)", (account, account)).fetchall()
            for row in rows:
                self._close(db, row["id"], "закрыл администратор")
            db.execute("DELETE FROM connect_codes WHERE ? IS NULL OR account = ?", (account, account))
        return len(rows)

    def grants(self) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(
                "SELECT g.*, c.data AS client_data FROM grants g LEFT JOIN clients c ON c.client_id = g.client_id ORDER BY g.created"
            ).fetchall()
