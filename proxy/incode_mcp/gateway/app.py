"""Приложение шлюза: MCP, OAuth и страница подключения за общей проверкой адресов и лимитов."""
from __future__ import annotations

import ipaddress
import json
import logging
from dataclasses import replace
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import ProviderTokenVerifier
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from starlette.routing import Route

from ..audit import AuditLog
from ..core import Caller, Core, ToolError
from ..limits import RateLimiter
from ..mcp_server import build_server, caller_from_context
from .oauth import CONNECT_PATH, SCOPE, GatewayProvider
from .pages import ConnectPage
from .settings import GatewaySettings, Network
from .store import Store

logger = logging.getLogger(__name__)

# К этим адресам обращается сервер ИИ-сервиса.
SERVICE_PATHS = frozenset(
    {
        "/mcp",
        "/token",
        "/register",
        "/revoke",
        "/.well-known/oauth-authorization-server",
        "/.well-known/oauth-protected-resource/mcp",
    }
)
# Эти адреса открывает человек в браузере.
LOGIN_PATHS = frozenset({"/authorize", CONNECT_PATH})


def gateway_caller(ctx: Any, entry: str) -> Caller:
    """Кто звонит, решает токен, а не то, как клиент назвал себя."""
    token = get_access_token()
    if token is None or token.claims is None or not token.subject:
        raise ToolError("unauthorized", "Подключение не найдено.")
    caller = caller_from_context(ctx, entry)
    name = caller.client if caller.client != "unknown" else token.claims["client_name"] or "unknown"
    return replace(
        caller, client=name, user=token.subject, provider=token.claims["provider"], onec_user=token.claims["onec_user"]
    )


def build_gateway_app(core: Core, settings: GatewaySettings, store: Store, audit: AuditLog) -> Any:
    provider = GatewayProvider(settings, store, audit)
    page = ConnectPage(settings, store, audit)
    app = build_server(core, "gateway", gateway_caller).streamable_http_app(
        stateless_http=True,
        json_response=True,
        max_request_body_size=256 * 1024,
        transport_security=TransportSecuritySettings(
            allowed_hosts=[settings.public_host, settings.public_host + ":443"],
            allowed_origins=[settings.public_url, "https://claude.ai", "https://chatgpt.com"],
        ),
        # Адреса передаём строками: готовый AnyHttpUrl дописал бы к домену «/», а клиенты сверяют издателя буквально.
        auth=AuthSettings.model_validate(
            {
                "issuer_url": settings.public_url,
                "resource_server_url": settings.resource_url,
                "client_registration_options": ClientRegistrationOptions(enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
                "revocation_options": RevocationOptions(enabled=True),
                "required_scopes": [SCOPE],
                "validate_token_resource": True,
            }
        ),
        token_verifier=ProviderTokenVerifier(provider),
        auth_server_provider=provider,
        custom_starlette_routes=[
            Route(CONNECT_PATH, page.show, methods=["GET"]),
            Route(CONNECT_PATH, page.submit, methods=["POST"]),
        ],
    )
    return Guard(app, settings)


class Guard:
    """Первая проверка каждого запроса: путь, имя сервера, адрес отправителя, частота."""

    def __init__(self, app: Any, settings: GatewaySettings) -> None:
        self._app = app
        self._settings = settings
        self._hosts = {settings.public_host.encode(), settings.public_host.encode() + b":443"}
        self._limiter = RateLimiter(settings.per_minute)
        self._reported = RateLimiter(1, window=3600)  # об отказе одному адресу пишем раз в час

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self._app(scope, receive, send)
            return
        if scope["type"] != "http":
            return
        path = scope["path"]
        if path not in SERVICE_PATHS and path not in LOGIN_PATHS:
            await _refuse(send, 404, "not_found")
            return
        headers = scope.get("headers") or []
        hosts = [value.lower() for name, value in headers if name.lower() == b"host"]
        if len(hosts) != 1 or hosts[0] not in self._hosts:
            await _refuse(send, 421, "wrong_host")
            return
        address = self._client_address(scope, headers)
        networks = self._settings.allowed_networks if path in SERVICE_PATHS else self._settings.login_networks
        if networks is not None and (address is None or not _inside(address, networks)):
            if not self._reported.acquire(str(address)):
                logger.warning("Шлюз: адрес %s не входит в список разрешённых, путь %s", address, path)
            await _refuse(send, 403, "address_not_allowed")
            return
        wait = self._limiter.acquire(str(address))
        if wait:
            await _refuse(send, 429, "too_many_requests", [(b"retry-after", str(wait).encode())])
            return

        async def send_with_headers(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), (b"x-content-type-options", b"nosniff")]}
            await send(message)

        await self._app({**scope, "client": (str(address), 0)}, receive, send_with_headers)

    def _client_address(self, scope: dict[str, Any], headers: list[tuple[bytes, bytes]]) -> Any:
        """Адрес отправителя. X-Forwarded-For учитывается, только если соединение пришло от своего обратного прокси."""
        peer = _address((scope.get("client") or ("",))[0])
        if peer is None or not _inside(peer, self._settings.trusted_proxies):
            return peer
        chain = ",".join(value.decode("latin-1") for name, value in headers if name.lower() == b"x-forwarded-for")
        # Справа налево: левую часть мог написать сам отправитель.
        for item in reversed([part.strip() for part in chain.split(",")] if chain else []):
            address = _address(item)
            if address is None:
                return peer
            if not _inside(address, self._settings.trusted_proxies):
                return address
        return peer


def _address(value: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    if value.startswith("["):  # [2001:db8::1]:1234
        value = value[1:].partition("]")[0]
    elif value.count(":") == 1:  # IIS ARR пишет адрес вместе с портом
        value = value.partition(":")[0]
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def _inside(address: Any, networks: tuple[Network, ...]) -> bool:
    return any(address.version == network.version and address in network for network in networks)


async def _refuse(send: Any, status: int, error: str, headers: list[tuple[bytes, bytes]] | None = None) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [(b"content-type", b"application/json"), (b"cache-control", b"no-store"), *(headers or [])],
        }
    )
    await send({"type": "http.response.body", "body": json.dumps({"error": error}).encode()})
