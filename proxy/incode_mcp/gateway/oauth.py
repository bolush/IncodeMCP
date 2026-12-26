"""Сервер авторизации шлюза: выдаёт токены по коду подключения от администратора.

Протокол (PKCE, проверка адреса возврата, метаданные, регистрация клиента) ведёт официальный SDK MCP (MIT).
Здесь только решения: кого регистрировать, кому выдать токен и когда закрыть подключение.
"""
from __future__ import annotations

from typing import Any

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from ..audit import AuditLog
from .settings import GatewaySettings
from .store import ACCESS_TTL, Store

SCOPE = "1c.read"
CONNECT_PATH = "/connect"


class GatewayProvider:
    def __init__(self, settings: GatewaySettings, store: Store, audit: AuditLog) -> None:
        self._settings = settings
        self._store = store
        self._audit = audit

    # Клиенты

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        row = self._store.client(client_id)
        if row is None:
            return None
        client = OAuthClientInformationFull.model_validate_json(row["data"])
        # Список адресов возврата могли сузить после регистрации.
        return client if self._allowed_redirects(client) else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        allowed = self._allowed_redirects(client_info)
        providers = {provider for _, provider in allowed}
        if len(providers) != 1:
            offered = [str(uri)[:200] for uri in (client_info.redirect_uris or [])[:5]]
            self._audit.event("gateway", "client_refused", client=(client_info.client_name or "")[:100], redirect_uris=offered)
            raise RegistrationError("invalid_redirect_uri", "This redirect_uri is not allowed by the gateway settings")
        # RFC 7591, раздел 3.2.1: сервер вправе заменить заявленные значения, в ответе уйдут уже новые.
        client_info.redirect_uris = [uri for uri, _ in allowed]
        client_info.client_name = (client_info.client_name or "").strip()[:100] or None
        client_info.scope = SCOPE
        client_info.jwks = None
        provider = providers.pop()
        assert client_info.client_id is not None
        if not self._store.add_client(client_info.client_id, client_info.model_dump_json(exclude_none=True), provider):
            raise RegistrationError("invalid_client_metadata", "Too many registered clients, try again later")
        self._audit.event("gateway", "client_registered", client=client_info.client_name or "", provider=provider)

    def _allowed_redirects(self, client: OAuthClientInformationFull) -> list[tuple[Any, str]]:
        found = [(uri, self._settings.provider_for(str(uri))) for uri in client.redirect_uris or []]
        return [(uri, provider) for uri, provider in found if provider]

    # Вход

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        resource = params.resource or self._settings.resource_url
        if resource.rstrip("/").lower() != self._settings.resource_url:
            raise AuthorizeError("invalid_target", "Unknown resource")
        if not self._settings.provider_for(str(params.redirect_uri)):
            raise AuthorizeError("unauthorized_client", "This redirect_uri is not allowed by the gateway settings")
        assert client.client_id is not None
        key = self._store.add_request(
            client.client_id,
            {
                "state": params.state,
                "scopes": [SCOPE],
                "code_challenge": params.code_challenge,
                "redirect_uri": str(params.redirect_uri),
                "redirect_uri_provided_explicitly": params.redirect_uri_provided_explicitly,
            },
        )
        return f"{self._settings.public_url}{CONNECT_PATH}?r={key}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str) -> AuthorizationCode | None:
        row = self._store.auth_code(authorization_code)
        if row is None or row["client_id"] != client.client_id:
            return None
        params = AuthorizationParams.model_validate_json(row["params"])
        return AuthorizationCode(
            code=authorization_code,
            scopes=row["scopes"].split(),
            expires_at=row["expires"],
            client_id=row["client_id"],
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=row["resource"],
            subject=row["account"],
        )

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode) -> OAuthToken:
        pair = self._store.use_auth_code(authorization_code.code)
        if pair is None:
            self._audit.event("gateway", "code_reused", user=authorization_code.subject or "")
            raise TokenError("invalid_grant", "authorization code does not exist")
        return _token(pair)

    # Токены

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        row = self._store.token(refresh_token, "refresh")
        if row is None or row["client_id"] != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=row["client_id"],
            scopes=row["scopes"].split(),
            expires_at=int(row["token_expires"]),
            resource=row["resource"],
            subject=row["account"],
        )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        pair = self._store.rotate(refresh_token.token)
        if pair is None:
            self._audit.event("gateway", "refresh_reused", user=refresh_token.subject or "")
            raise TokenError("invalid_grant", "refresh token does not exist")
        return _token(pair)

    async def load_access_token(self, token: str) -> AccessToken | None:
        row = self._store.token(token, "access")
        if row is None:
            return None
        client = OAuthClientInformationFull.model_validate_json(row["client_data"])
        return AccessToken(
            token=token,
            client_id=row["client_id"],
            scopes=row["scopes"].split(),
            expires_at=int(row["token_expires"]),
            resource=row["resource"],
            subject=row["account"],
            claims={
                "iss": self._settings.public_url,
                "onec_user": row["onec_user"],
                "provider": row["provider"],
                "client_name": client.client_name or "",
            },
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        kind = "access" if isinstance(token, AccessToken) else "refresh"
        row = self._store.token(token.token, kind)
        if row is not None:
            self._store.revoke_grant(row["grant_id"], "закрыл клиент")
            self._audit.event("gateway", "disconnected", user=row["account"], provider=row["provider"])


def _token(pair: tuple[str, str]) -> OAuthToken:
    access, refresh = pair
    return OAuthToken(access_token=access, refresh_token=refresh, expires_in=ACCESS_TTL, scope=SCOPE)
