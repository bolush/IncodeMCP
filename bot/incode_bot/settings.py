"""Настройки бота. Связь с 1С, модель и обезличивание берутся из общих настроек прокси (incode_mcp.config)."""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from incode_mcp.config import LOCAL_HOSTS, ConfigError, Settings, _number

API_URL = "https://api.telegram.org"


@dataclass(frozen=True)
class BotSettings:
    token: str = field(repr=False)
    api_url: str = API_URL
    per_minute: int = 10
    per_day: int = 200

    @classmethod
    def from_env(cls, env: Mapping[str, str], common: Settings) -> BotSettings:
        token = env.get("IMCP_TELEGRAM_TOKEN", "").strip()
        if not token:
            raise ConfigError("Не задан IMCP_TELEGRAM_TOKEN: токен бота от @BotFather")
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{20,}", token):
            raise ConfigError("IMCP_TELEGRAM_TOKEN не похож на токен бота")
        if not common.token_key_file:
            raise ConfigError("Не задан IMCP_ONEC_TOKEN_KEY_FILE: ключ для входа с правами сотрудника, см. docs/clients/telegram.md")
        api_url = (env.get("IMCP_TELEGRAM_API_URL", "").strip() or API_URL).rstrip("/")
        parts = urlsplit(api_url)
        if parts.scheme != "https" and parts.hostname not in LOCAL_HOSTS:
            raise ConfigError("IMCP_TELEGRAM_API_URL должен начинаться с https://")
        return cls(
            token=token,
            api_url=api_url,
            per_minute=int(_number(env, "IMCP_BOT_PER_MINUTE", 10, 1, 1000)),
            per_day=int(_number(env, "IMCP_BOT_PER_DAY", 200, 1, 100_000)),
        )
