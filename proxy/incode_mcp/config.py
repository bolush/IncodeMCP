"""Настройки прокси. Берутся только из переменных окружения: в коде и в git секретов нет."""
from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MIN_HTTP_TOKEN_LENGTH = 32


class ConfigError(ValueError):
    """Ошибка настроек. Текст безопасно показывать: значений секретов в нём нет."""


def read_env_file(path: str) -> dict[str, str]:
    """Читает файл настроек вида ИМЯ=значение. Пустые строки и строки с # пропускаются."""
    try:
        with open(path, encoding="utf-8-sig") as file:
            lines = file.read().splitlines()
    except OSError as exc:
        raise ConfigError(f"Не удалось прочитать файл настроек {path}: {exc.strerror}") from None
    values: dict[str, str] = {}
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, sep, value = line.partition("=")
        if not sep or not name.strip():
            # Содержимое строки не показываем: в ней может быть пароль.
            raise ConfigError(f"Файл настроек {path}, строка {number}: нужен вид ИМЯ=значение")
        values[name.strip()] = value.strip()
    return values


@dataclass(frozen=True)
class Settings:
    onec_url: str
    onec_user: str
    onec_password: str = field(repr=False)
    onec_ca_file: str | None = None
    onec_timeout: float = 30.0
    query_timeout: int = 20
    calls_per_minute: int = 60
    max_response_bytes: int = 2_000_000
    read_only: bool = True
    anonymize: bool = True
    audit_file: str | None = None
    profiles_dir: str | None = None
    http_token: str | None = field(default=None, repr=False)
    http_host: str = "127.0.0.1"
    http_port: int = 8765

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env

        url = env.get("IMCP_ONEC_URL", "").strip()
        if not url:
            raise ConfigError("Не задан IMCP_ONEC_URL: адрес HTTP-сервиса 1С, например https://сервер/база/hs/imcp")
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if parts.scheme == "http":
            if not (host in LOCAL_HOSTS and _flag(env, "IMCP_ALLOW_HTTP_LOCALHOST", False)):
                raise ConfigError(
                    "IMCP_ONEC_URL должен начинаться с https://. Адрес http:// допускается только для localhost "
                    "при IMCP_ALLOW_HTTP_LOCALHOST=1 (стенд разработки)."
                )
        elif parts.scheme != "https":
            raise ConfigError("IMCP_ONEC_URL должен начинаться с https://")
        if not host:
            raise ConfigError("В IMCP_ONEC_URL не указан сервер")
        if parts.username or parts.password:
            raise ConfigError("Имя и пароль в IMCP_ONEC_URL не указываются: для них есть IMCP_ONEC_USER и IMCP_ONEC_PASSWORD")

        user = env.get("IMCP_ONEC_USER", "").strip()
        password = env.get("IMCP_ONEC_PASSWORD", "")
        if not user:
            raise ConfigError("Не задан IMCP_ONEC_USER: пользователь 1С для ИИ")
        if not password:
            raise ConfigError("Не задан IMCP_ONEC_PASSWORD. Пользователь 1С без пароля не допускается.")

        token = env.get("IMCP_HTTP_TOKEN") or None
        if token is not None and len(token) < MIN_HTTP_TOKEN_LENGTH:
            raise ConfigError(f"IMCP_HTTP_TOKEN короче {MIN_HTTP_TOKEN_LENGTH} символов")

        onec_timeout = _number(env, "IMCP_ONEC_TIMEOUT", 30.0, 1.0, 300.0)
        query_timeout = int(_number(env, "IMCP_QUERY_TIMEOUT", min(20, max(1, onec_timeout - 5)), 1, 120))
        if query_timeout >= onec_timeout:
            raise ConfigError("IMCP_QUERY_TIMEOUT должен быть меньше IMCP_ONEC_TIMEOUT: иначе запрос в 1С не успеет остановиться")

        return cls(
            onec_url=url.rstrip("/"),
            onec_user=user,
            onec_password=password,
            onec_ca_file=env.get("IMCP_ONEC_CA_FILE") or None,
            onec_timeout=onec_timeout,
            query_timeout=query_timeout,
            calls_per_minute=int(_number(env, "IMCP_CALLS_PER_MINUTE", 60, 0, 10_000)),
            max_response_bytes=int(_number(env, "IMCP_MAX_RESPONSE_BYTES", 2_000_000, 1_000, 50_000_000)),
            read_only=_flag(env, "IMCP_READ_ONLY", True),
            anonymize=_flag(env, "IMCP_ANONYMIZE", True),
            audit_file=env.get("IMCP_AUDIT_FILE") or None,
            profiles_dir=env.get("IMCP_PROFILES_DIR") or None,
            http_token=token,
            http_host=env.get("IMCP_HTTP_HOST", "127.0.0.1").strip() or "127.0.0.1",
            http_port=int(_number(env, "IMCP_HTTP_PORT", 8765, 1, 65535)),
        )


def _flag(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in ("1", "true", "yes", "да"):
        return True
    if value in ("0", "false", "no", "нет"):
        return False
    raise ConfigError(f"{name}: ожидается 1 или 0")


def _number(env: Mapping[str, str], name: str, default: float, low: float, high: float) -> float:
    raw = env.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name}: ожидается число") from None
    if not low <= value <= high:
        raise ConfigError(f"{name}: допустимо от {low:g} до {high:g}")
    return value
