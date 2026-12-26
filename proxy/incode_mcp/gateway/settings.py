"""Настройки шлюза: переменные IMCP_GATEWAY_*. Небезопасное сочетание настроек не даёт шлюзу запуститься."""
from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from ..config import LOCAL_HOSTS, ConfigError, Settings, _number
from ..providers import PROVIDERS

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# Исходящие адреса Anthropic: https://platform.claude.com/docs/en/api/ip-addresses (проверено 26.12.2026).
ANTHROPIC_NETWORKS = ("160.79.104.0/21", "153.61.216.0/21")

# Адреса возврата из официальной документации (проверено 26.12.2026):
#   https://claude.com/docs/connectors/building/authentication
#   https://developers.openai.com/apps-sdk/build/auth
KNOWN_REDIRECTS: dict[str, tuple[tuple[str, str], ...]] = {
    "claude": (("https://claude.ai/api/mcp/auth_callback", "anthropic"),),
    "chatgpt": (
        ("https://chatgpt.com/connector_platform_oauth_redirect", "openai"),
        ("https://chatgpt.com/connector/oauth/*", "openai"),
    ),
}


@dataclass(frozen=True)
class RedirectRule:
    """Куда разрешено возвращать код входа и какому ИИ-провайдеру принадлежит этот адрес."""

    uri: str  # точный адрес; * в конце заменяет один последний отрезок пути
    provider: str

    def matches(self, uri: str) -> bool:
        if self.uri.endswith("/*"):
            tail = uri[len(self.uri) - 1 :]
            return uri.startswith(self.uri[:-1]) and re.fullmatch(r"[A-Za-z0-9_-]{1,200}", tail) is not None
        if uri == self.uri:
            return True
        # Программа на компьютере пользователя: порт каждый раз новый (RFC 8252, раздел 7.3).
        rule, given = urlsplit(self.uri), urlsplit(uri)
        try:
            given.port
        except ValueError:
            return False
        return (
            rule.scheme == given.scheme == "http"
            and rule.hostname in LOCAL_HOSTS
            and given.hostname == rule.hostname
            and given.path == rule.path
            and not (given.query or given.fragment or given.username or given.password)
        )


@dataclass(frozen=True)
class GatewaySettings:
    public_url: str
    database: str
    allowed_networks: tuple[Network, ...] | None  # None: проверка адресов выключена явно
    login_networks: tuple[Network, ...] | None
    trusted_proxies: tuple[Network, ...]
    redirects: tuple[RedirectRule, ...]
    host: str = "127.0.0.1"
    port: int = 8770
    per_minute: int = 300
    grant_days: int = 90

    @property
    def resource_url(self) -> str:
        return self.public_url + "/mcp"

    @property
    def public_host(self) -> str:
        return urlsplit(self.public_url).netloc.lower()

    def provider_for(self, redirect_uri: str) -> str:
        """Код провайдера по адресу возврата. Пустая строка: адрес не разрешён."""
        return next((rule.provider for rule in self.redirects if rule.matches(redirect_uri)), "")

    @classmethod
    def from_env(cls, env: Mapping[str, str], main: Settings) -> GatewaySettings:
        if not main.anonymize:
            raise ConfigError("Шлюз отдаёт данные внешним ИИ-сервисам, поэтому IMCP_ANONYMIZE=0 для него недопустим")
        if not main.read_only:
            raise ConfigError("Шлюз работает только на чтение: IMCP_READ_ONLY=0 для него недопустим")
        if not main.allowed_providers:
            raise ConfigError("Для шлюза обязателен IMCP_ALLOWED_PROVIDERS, например anthropic или anthropic,openai")
        if main.calls_per_minute == 0:
            raise ConfigError("Для шлюза обязателен лимит вызовов: IMCP_CALLS_PER_MINUTE больше 0")
        if not main.audit_file:
            raise ConfigError("Для шлюза обязателен журнал: IMCP_AUDIT_FILE")

        database = env.get("IMCP_GATEWAY_DB", "").strip()
        if not database:
            raise ConfigError("Не задан IMCP_GATEWAY_DB: файл, где шлюз хранит подключения")

        return cls(
            public_url=_public_url(env),
            database=database,
            allowed_networks=_networks(env, "IMCP_GATEWAY_ALLOWED_IPS", required=True),
            login_networks=_networks(env, "IMCP_GATEWAY_LOGIN_IPS", required=False),
            trusted_proxies=_networks(env, "IMCP_GATEWAY_TRUSTED_PROXIES", required=False, wildcard=False)
            or tuple(ipaddress.ip_network(item) for item in ("127.0.0.1", "::1")),
            redirects=_redirects(env, main.allowed_providers),
            host=env.get("IMCP_GATEWAY_HOST", "").strip() or "127.0.0.1",
            port=int(_number(env, "IMCP_GATEWAY_PORT", 8770, 1, 65535)),
            per_minute=int(_number(env, "IMCP_GATEWAY_PER_MINUTE", 300, 10, 100_000)),
            grant_days=int(_number(env, "IMCP_GATEWAY_GRANT_DAYS", 90, 1, 365)),
        )


def _public_url(env: Mapping[str, str]) -> str:
    url = env.get("IMCP_GATEWAY_URL", "").strip().rstrip("/")
    if not url:
        raise ConfigError("Не задан IMCP_GATEWAY_URL: публичный адрес шлюза, например https://mcp.example.com")
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise ConfigError("IMCP_GATEWAY_URL должен начинаться с https://")
    if parts.path or parts.query or parts.fragment or parts.username or parts.password:
        raise ConfigError("IMCP_GATEWAY_URL: нужен только домен, без пути и параметров. Для шлюза заведите отдельный домен.")
    return url.lower()


def _networks(
    env: Mapping[str, str], name: str, *, required: bool, wildcard: bool = True
) -> tuple[Network, ...] | None:
    items = [item.strip() for item in env.get(name, "").split(",") if item.strip()]
    if not items:
        if required:
            raise ConfigError(
                f"Не задан {name}: с каких адресов ИИ-сервисы обращаются к шлюзу. Через запятую: anthropic, сеть вида "
                "192.0.2.0/24, file:путь к списку адресов ChatGPT. Звёздочка отключает проверку."
            )
        return None
    if items == ["*"] and wildcard:
        return None
    networks: list[Network] = []
    for item in items:
        if item == "anthropic":
            networks += [ipaddress.ip_network(value) for value in ANTHROPIC_NETWORKS]
        elif item.startswith("file:"):
            networks += _networks_from_file(name, item.removeprefix("file:").strip())
        else:
            try:
                networks.append(ipaddress.ip_network(item, strict=False))
            except ValueError:
                raise ConfigError(f"{name}: непонятный адрес «{item[:60]}»") from None
    return tuple(networks)


def _networks_from_file(name: str, path: str) -> list[Network]:
    """Список адресов в том виде, в каком его публикует OpenAI: {"prefixes": [{"ipv4Prefix": "..."}]}."""
    try:
        with open(path, encoding="utf-8-sig") as file:
            prefixes = json.load(file)["prefixes"]
        networks: list[Network] = [ipaddress.ip_network(value) for item in prefixes for value in item.values()]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise ConfigError(f"{name}: файл {path} не читается или в нём нет списка prefixes") from None
    if not networks:
        raise ConfigError(f"{name}: в файле {path} пустой список адресов")
    return networks


def _redirects(env: Mapping[str, str], allowed: frozenset[str]) -> tuple[RedirectRule, ...]:
    raw = env.get("IMCP_GATEWAY_REDIRECTS", "").strip() or "claude,chatgpt"
    rules: list[RedirectRule] = []
    for item in (part.strip() for part in raw.split(",")):
        if not item:
            continue
        if item in KNOWN_REDIRECTS:
            rules += [RedirectRule(uri, provider) for uri, provider in KNOWN_REDIRECTS[item]]
            continue
        uri, _, provider = item.rpartition("=")
        parts = urlsplit(uri)
        secure = parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in LOCAL_HOSTS)
        if provider not in PROVIDERS or not secure or "*" in uri.removesuffix("/*") or not parts.path.strip("/*"):
            raise ConfigError(
                "IMCP_GATEWAY_REDIRECTS: через запятую claude, chatgpt или адрес возврата=провайдер, "
                "например https://client.example.com/oauth/callback=google"
            )
        rules.append(RedirectRule(uri, provider))
    # Адреса провайдеров, которым компания не разрешила данные, не принимаются с первого шага.
    rules = [rule for rule in rules if rule.provider in allowed]
    if not rules:
        raise ConfigError("IMCP_GATEWAY_REDIRECTS: ни один адрес не относится к провайдерам из IMCP_ALLOWED_PROVIDERS")
    return tuple(rules)
