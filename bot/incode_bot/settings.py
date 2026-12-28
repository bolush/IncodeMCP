"""Настройки бота. Связь с 1С, модель и обезличивание берутся из общих настроек прокси (incode_mcp.config)."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from incode_mcp.config import LOCAL_HOSTS, ConfigError, Settings, _number

API_URL = "https://api.telegram.org"


def _token(env: Mapping[str, str]) -> str:
    token = env.get("IMCP_TELEGRAM_TOKEN", "").strip()
    if not token:
        raise ConfigError("Не задан IMCP_TELEGRAM_TOKEN: токен бота от @BotFather")
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
        raise ConfigError("IMCP_TELEGRAM_TOKEN не похож на токен бота")
    return token


def _api_url(env: Mapping[str, str]) -> str:
    api_url = (env.get("IMCP_TELEGRAM_API_URL", "").strip() or API_URL).rstrip("/")
    parts = urlsplit(api_url)
    if parts.scheme != "https" and parts.hostname not in LOCAL_HOSTS:
        raise ConfigError("IMCP_TELEGRAM_API_URL должен начинаться с https://")
    return api_url


@dataclass(frozen=True)
class BotSettings:
    token: str = field(repr=False)
    api_url: str = API_URL
    per_minute: int = 10
    per_day: int = 200

    @classmethod
    def from_env(cls, env: Mapping[str, str], common: Settings) -> BotSettings:
        token = _token(env)
        if not common.token_key_file:
            raise ConfigError("Не задан IMCP_ONEC_TOKEN_KEY_FILE: ключ для входа с правами сотрудника, см. docs/clients/telegram.md")
        return cls(
            token=token,
            api_url=_api_url(env),
            per_minute=int(_number(env, "IMCP_BOT_PER_MINUTE", 10, 1, 1000)),
            per_day=int(_number(env, "IMCP_BOT_PER_DAY", 200, 1, 100_000)),
        )


@dataclass(frozen=True)
class OwnerSettings:
    """Режим владельца: один человек, несколько баз, ответы даёт локальный Claude Code. См. docs/telegram-owner.md"""

    token: str = field(repr=False)
    owner_ids: frozenset[int]
    bases_file: Path
    folder: Path  # журнал, состояние, файл остановки
    work_dir: Path  # пустая папка, в которой запускается Claude Code
    api_url: str = API_URL
    model: str = "sonnet"
    timeout: float = 240.0
    claude_exe: str = ""
    claude_config_dir: str = ""

    @classmethod
    def from_env(cls, env: Mapping[str, str], root: Path) -> OwnerSettings:
        """root: папка файла настроек, от неё считаются относительные пути."""
        raw_ids = [part.strip() for part in env.get("IMCP_OWNER_IDS", "").split(",") if part.strip()]
        if not raw_ids:
            raise ConfigError("Не задан IMCP_OWNER_IDS: номер владельца в Telegram. Его записывает настройка: tools\\telegram.cmd, пункт 1")
        if not all(part.isdigit() and int(part) > 0 for part in raw_ids):
            raise ConfigError("IMCP_OWNER_IDS: нужны числа через запятую. Имя вида @name не подходит, его можно сменить")
        model = env.get("IMCP_OWNER_MODEL", "").strip() or "sonnet"
        if not re.fullmatch(r"[a-z0-9.-]{3,60}", model):
            raise ConfigError("IMCP_OWNER_MODEL: sonnet, opus, haiku или полное имя модели")
        local = Path(env.get("LOCALAPPDATA") or Path.home() / ".local" / "share")
        return cls(
            token=_token(env),
            owner_ids=frozenset(int(part) for part in raw_ids),
            bases_file=root / (env.get("IMCP_OWNER_BASES", "").strip() or "bases.local.json"),
            folder=root / (env.get("IMCP_OWNER_DIR", "").strip() or "logs/owner"),
            work_dir=Path(env.get("IMCP_OWNER_WORK_DIR", "").strip() or local / "IncodeMCP" / "claude"),
            api_url=_api_url(env),
            model=model,
            timeout=_number(env, "IMCP_OWNER_TIMEOUT", 240, 30, 1800),
            claude_exe=env.get("IMCP_CLAUDE_EXE", "").strip(),
            claude_config_dir=env.get("IMCP_CLAUDE_CONFIG_DIR", "").strip(),
        )
