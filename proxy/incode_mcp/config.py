"""Настройки прокси. Берутся только из переменных окружения: в коде и в git секретов нет."""
from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from .providers import PROVIDERS

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MIN_HTTP_TOKEN_LENGTH = 32
DEFAULT_MODELS = {"anthropic": "claude-opus-5-6", "deepseek": "deepseek-flash"}
DEFAULT_BASE_URLS = {"openai": "https://api.openai.com/v1", "deepseek": "https://api.deepseek.com"}
OWN_MODELS = ("anthropic", "openai", "deepseek", "local")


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
    allowed_providers: frozenset[str] = frozenset()
    client_providers: tuple[tuple[str, str], ...] = ()
    ai_provider: str = ""
    ai_model: str = ""
    ai_base_url: str = ""
    ai_api_key: str = field(default="", repr=False)
    ai_timeout: float = 120.0
    token_key_file: str = ""
    token_issuer: str = "incode-mcp"
    token_audience: str = "imcp"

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

        allowed = _providers(env)
        ai = _ai_settings(env, allowed)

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
            allowed_providers=allowed,
            client_providers=_client_providers(env),
            token_key_file=env.get("IMCP_ONEC_TOKEN_KEY_FILE", "").strip(),
            token_issuer=_latin(env, "IMCP_ONEC_TOKEN_ISSUER", "incode-mcp"),
            token_audience=_latin(env, "IMCP_ONEC_TOKEN_AUDIENCE", "imcp"),
            **ai,
        )


def _providers(env: Mapping[str, str]) -> frozenset[str]:
    names = {name.strip().lower() for name in env.get("IMCP_ALLOWED_PROVIDERS", "").split(",") if name.strip()}
    if names - set(PROVIDERS):
        raise ConfigError("IMCP_ALLOWED_PROVIDERS: допустимы через запятую " + ", ".join(PROVIDERS))
    return frozenset(names)


def _client_providers(env: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    pairs = []
    for item in env.get("IMCP_CLIENT_PROVIDERS", "").split(","):
        if not item.strip():
            continue
        client, _, provider = item.rpartition("=")
        if not client.strip() or provider.strip().lower() not in PROVIDERS:
            raise ConfigError("IMCP_CLIENT_PROVIDERS: нужен вид имя клиента=провайдер, через запятую")
        pairs.append((client.strip().lower(), provider.strip().lower()))
    return tuple(pairs)


def _ai_settings(env: Mapping[str, str], allowed: frozenset[str]) -> dict[str, Any]:
    """Модель для бота и команды ask. Не задана: бот отвечает только на готовые команды."""
    provider = env.get("IMCP_AI_PROVIDER", "").strip().lower()
    if not provider:
        return {}
    if provider not in OWN_MODELS:
        raise ConfigError("IMCP_AI_PROVIDER: допустимы " + ", ".join(OWN_MODELS))
    if allowed and provider not in allowed:
        raise ConfigError("IMCP_AI_PROVIDER не входит в IMCP_ALLOWED_PROVIDERS")
    model = env.get("IMCP_AI_MODEL", "").strip() or DEFAULT_MODELS.get(provider, "")
    if not model:
        raise ConfigError("Не задан IMCP_AI_MODEL: имя модели")
    base_url = env.get("IMCP_AI_BASE_URL", "").strip() or DEFAULT_BASE_URLS.get(provider, "")
    if provider == "local" and not base_url:
        raise ConfigError("Для локальной модели задайте IMCP_AI_BASE_URL, например http://127.0.0.1:1234/v1")
    if base_url and provider != "local" and urlsplit(base_url).scheme != "https":
        raise ConfigError("IMCP_AI_BASE_URL должен начинаться с https://")
    key = env.get("IMCP_AI_API_KEY", "").strip()
    if not key and provider != "local":
        raise ConfigError("Не задан IMCP_AI_API_KEY: ключ API модели")
    return {
        "ai_provider": provider,
        "ai_model": model,
        "ai_base_url": base_url,
        "ai_api_key": key,
        "ai_timeout": _number(env, "IMCP_AI_TIMEOUT", 120.0, 5.0, 900.0),
    }


def _latin(env: Mapping[str, str], name: str, default: str) -> str:
    value = env.get(name, "").strip() or default
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", value):
        raise ConfigError(f"{name}: допустимы латинские буквы, цифры, точка, дефис и подчёркивание")
    return value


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
