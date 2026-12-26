"""Шлюз с публичным адресом: вход по OAuth, код от администратора, отказы и отзыв."""
import base64
import hashlib
import html
import ipaddress
import json
import re
import secrets
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata

from fake_onec import EMPLOYEE, GOOD_PASSWORD, GOOD_USER
from incode_mcp.audit import AuditLog
from incode_mcp.config import ConfigError
from incode_mcp.core import Core
from incode_mcp.gateway.__main__ import main as gateway_main
from incode_mcp.gateway.app import build_gateway_app
from incode_mcp.gateway.settings import KNOWN_REDIRECTS, GatewaySettings, RedirectRule
from incode_mcp.gateway.store import ACCESS_TTL, CODE_TTL, MAX_CLIENTS, ROTATION_GRACE, Store
from incode_mcp.onec_client import OnecClient
from incode_mcp.profiles import Profiles

URL = "https://mcp.example.test"
MCP = URL + "/mcp"
CLAUDE = "https://claude.ai/api/mcp/auth_callback"
CHATGPT = "https://chatgpt.com/connector/oauth/abc_123-x"
AI_ADDRESS = "160.79.104.10"
PERSON = "203.0.113.7"
JSON_HEADERS = {"Accept": "application/json, text/event-stream"}


class Clock:
    def __init__(self) -> None:
        self.shift = 0.0

    def __call__(self) -> float:
        return time.time() + self.shift


class Stand:
    """Шлюз целиком в памяти: ai это сервер ИИ-сервиса, person это браузер человека."""

    def __init__(self, app, store, clock, settings) -> None:
        self.app, self.store, self.clock, self.settings = app, store, clock, settings
        self.ai = self.http(AI_ADDRESS)
        self.person = self.http(PERSON)

    def http(self, address: str, **headers) -> httpx2.AsyncClient:
        transport = httpx2.ASGITransport(app=self.app, client=(address, 5000))
        return httpx2.AsyncClient(transport=transport, base_url=URL, headers=headers)

    async def register(self, redirect_uris=(CLAUDE,), **extra) -> httpx2.Response:
        body = {"redirect_uris": list(redirect_uris), "client_name": "Claude", "token_endpoint_auth_method": "none", **extra}
        return await self.ai.post("/register", json=body)

    async def open_page(self, client_id: str, redirect_uri: str = CLAUDE, **changes) -> tuple[httpx2.Response, str]:
        """Человек открывает ссылку входа. Возвращает ответ и секрет PKCE."""
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        params = {
            "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "state": "состояние+&1",
            "code_challenge": challenge, "code_challenge_method": "S256", "resource": MCP, "scope": "1c.read", **changes,
        }
        response = await self.person.get("/authorize", params={k: v for k, v in params.items() if v is not None})
        return response, verifier

    async def send_code(self, page_url: str, code: str, action: str = "connect", **headers) -> httpx2.Response:
        key = parse_qs(urlsplit(page_url).query)["r"][0]
        return await self.person.post("/connect", data={"r": key, "code": code, "action": action}, headers=headers)

    async def exchange(self, client_id: str, code: str, verifier: str, redirect_uri: str = CLAUDE) -> httpx2.Response:
        return await self.ai.post("/token", data={
            "grant_type": "authorization_code", "client_id": client_id, "code": code, "code_verifier": verifier,
            "redirect_uri": redirect_uri, "resource": MCP,
        })

    async def refresh(self, client_id: str, token: str) -> httpx2.Response:
        return await self.ai.post("/token", data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": token})

    async def connect(self, account: str = "Бухгалтер", onec_user: str = "") -> tuple[str, dict]:
        client_id = (await self.register()).json()["client_id"]
        response, verifier = await self.open_page(client_id)
        done = await self.send_code(response.headers["location"], self.store.issue_code(account, onec_user))
        tokens = await self.exchange(client_id, returned(done)["code"], verifier)
        assert tokens.status_code == 200, tokens.text
        return client_id, tokens.json()

    async def call(self, token: str, tool: str = "get_info", http=None, **headers) -> httpx2.Response:
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {}}}
        headers = {**JSON_HEADERS, "Authorization": "Bearer " + token, **headers}
        return await (http or self.ai).post("/mcp", json=body, headers=headers)


def returned(response: httpx2.Response) -> dict[str, str]:
    """Параметры, с которыми страница возвращает человека в приложение ИИ."""
    assert response.status_code == 200, response.text
    url = html.unescape(re.search(r'content="0;url=([^"]+)"', response.text).group(1))
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()} | {"_url": url.partition("?")[0]}


@pytest.fixture
def gateway_settings(tmp_path) -> GatewaySettings:
    return GatewaySettings(
        public_url=URL,
        database=str(tmp_path / "gateway.db"),
        allowed_networks=(ipaddress.ip_network("160.79.104.0/21"),),
        login_networks=None,
        trusted_proxies=(ipaddress.ip_network("127.0.0.1"),),
        redirects=tuple(RedirectRule(*item) for name in KNOWN_REDIRECTS for item in KNOWN_REDIRECTS[name]),
    )


@pytest.fixture
def open_stand(make_core, settings, gateway_settings):
    @asynccontextmanager
    async def _open(core: dict | None = None, **changes):
        current = replace(gateway_settings, **changes)
        clock = Clock()
        store = Store(current.database, clock)
        core = {"allowed_providers": frozenset({"anthropic", "openai"}), **(core or {})}
        app = build_gateway_app(make_core(**core), current, store, AuditLog(settings.audit_file))
        async with app._app.router.lifespan_context(app._app):
            yield Stand(app, store, clock, current)
        store.close()

    return _open


# Обычный путь


async def test_official_client_connects_and_calls_tool(open_stand, read_audit, fake):
    """OAuth-клиент из SDK проходит весь путь сам: метаданные, регистрация, PKCE, токен."""

    class Storage:
        tokens = client = None

        async def get_tokens(self):
            return self.tokens

        async def set_tokens(self, tokens):
            self.tokens = tokens

        async def get_client_info(self):
            return self.client

        async def set_client_info(self, client_info):
            self.client = client_info

    async with open_stand() as stand:
        came_back: dict = {}

        async def person_opens(url: str) -> None:
            page = await stand.person.get(url)
            done = await stand.send_code(page.headers["location"], stand.store.issue_code("Бухгалтер"))
            came_back.update(returned(done))

        async def callback() -> AuthorizationCodeResult:
            return AuthorizationCodeResult(code=came_back["code"], state=came_back["state"], iss=came_back["iss"])

        metadata = OAuthClientMetadata(redirect_uris=[CLAUDE], client_name="Claude", token_endpoint_auth_method="none")
        auth = OAuthClientProvider(MCP, metadata, Storage(), person_opens, callback)
        http = httpx2.AsyncClient(transport=httpx2.ASGITransport(app=stand.app, client=(AI_ADDRESS, 1)), auth=auth)
        async with Client(streamable_http_client(MCP, http_client=http)) as client:
            assert (await client.list_tools()).tools
            result = await client.call_tool("get_info", {})
        assert result.is_error is not True

    record = [item for item in read_audit() if item.get("tool") == "get_info"][-1]
    assert (record["entry"], record["user"], record["provider"]) == ("gateway", "Бухгалтер", "anthropic")
    connected = [item for item in read_audit() if item.get("event") == "connected"]
    assert connected[0]["address"] == PERSON


async def test_no_secrets_in_database_and_journal(open_stand, settings):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        response, verifier = await stand.open_page(client_id)
        code = stand.store.issue_code("Бухгалтер")
        oauth_code = returned(await stand.send_code(response.headers["location"], code))["code"]
        tokens = (await stand.exchange(client_id, oauth_code, verifier)).json()
        await stand.call(tokens["access_token"])
        stored = "\n".join(stand.store._db.iterdump())
    with open(settings.audit_file, encoding="utf-8") as file:
        journal = file.read()
    for secret in (code, code.replace("-", ""), oauth_code, tokens["access_token"], tokens["refresh_token"]):
        assert secret not in stored and secret not in journal


async def test_page_shows_who_gets_data_and_escapes_name(open_stand):
    async with open_stand() as stand:
        client_id = (await stand.register(client_name="<script>alert(1)</script>")).json()["client_id"]
        response, _ = await stand.open_page(client_id)
        page = await stand.person.get(response.headers["location"])
    assert "<script" not in page.text and "&lt;script&gt;" in page.text
    assert "claude.ai" in page.text and "США" in page.text
    policy = page.headers["content-security-policy"]
    assert "default-src 'none'" in policy and "frame-ancestors 'none'" in policy
    assert page.headers["x-frame-options"] == "DENY" and page.headers["cache-control"] == "no-store"


async def test_chatgpt_gets_its_own_provider(open_stand, read_audit):
    async with open_stand() as stand:
        client = (await stand.register([CHATGPT], client_name="ChatGPT", token_endpoint_auth_method="client_secret_post")).json()
        response, verifier = await stand.open_page(client["client_id"], CHATGPT)
        done = returned(await stand.send_code(response.headers["location"], stand.store.issue_code("Директор")))
        assert done["_url"] == CHATGPT and done["state"] == "состояние+&1"
        form = {
            "grant_type": "authorization_code", "client_id": client["client_id"], "code": done["code"],
            "code_verifier": verifier, "redirect_uri": CHATGPT,
        }
        assert (await stand.ai.post("/token", data=form)).status_code == 401  # без секрета клиента
        tokens = (await stand.ai.post("/token", data={**form, "client_secret": client["client_secret"]})).json()
        assert "error" not in (await stand.call(tokens["access_token"])).json()
    assert read_audit()[-1]["provider"] == "openai"


async def test_claude_name_does_not_hide_other_provider(open_stand):
    """Провайдер берётся из адреса возврата, а не из имени, которым клиент назвался."""
    async with open_stand(core={"allowed_providers": frozenset({"anthropic"})}) as stand:
        client = (await stand.register([CHATGPT], client_name="Claude")).json()
        response, verifier = await stand.open_page(client["client_id"], CHATGPT)
        done = returned(await stand.send_code(response.headers["location"], stand.store.issue_code("Директор")))
        tokens = (await stand.exchange(client["client_id"], done["code"], verifier, CHATGPT)).json()
        answer = (await stand.call(tokens["access_token"])).json()["result"]
    assert answer["isError"] and "provider_not_allowed" in answer["content"][0]["text"]


async def test_employee_rights_reach_onec(open_stand, signer, fake):
    async with open_stand(core={"signer": signer}) as stand:
        _, tokens = await stand.connect("Иван", EMPLOYEE)
        answer = (await stand.call(tokens["access_token"])).json()["result"]
    assert not answer.get("isError"), answer
    assert fake.calls[-1] == (EMPLOYEE, "get_info")


# Код подключения


async def test_code_works_once_and_expires(open_stand):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        code = stand.store.issue_code("Бухгалтер")
        first, _ = await stand.open_page(client_id)
        second, _ = await stand.open_page(client_id)
        assert "code" in returned(await stand.send_code(first.headers["location"], code.lower().replace("-", " ")))
        assert (await stand.send_code(second.headers["location"], code)).status_code == 400
        late = stand.store.issue_code("Бухгалтер")
        stand.clock.shift = CODE_TTL + 1
        third, _ = await stand.open_page(client_id)
        assert (await stand.send_code(third.headers["location"], late)).status_code == 400


async def test_new_code_replaces_previous(open_stand):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        old = stand.store.issue_code("Бухгалтер")
        stand.store.issue_code("Бухгалтер")
        response, _ = await stand.open_page(client_id)
        assert (await stand.send_code(response.headers["location"], old)).status_code == 400


async def test_guessing_is_limited(open_stand, read_audit):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        statuses = []
        for _ in range(3):
            response, _ = await stand.open_page(client_id)
            for _ in range(5):
                statuses.append((await stand.send_code(response.headers["location"], "AAAA-AAAA-AAAA")).status_code)
        assert statuses == [400] * 4 + [403] + [400] * 4 + [403] + [429] * 5
        # Верный код с того же адреса до конца паузы тоже не принимается.
        good = await stand.send_code(response.headers["location"], stand.store.issue_code("Бухгалтер"))
        assert good.status_code == 429
    assert any(item.get("event") == "code_attempts_limited" for item in read_audit())


async def test_refusal_returns_access_denied(open_stand):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        response, _ = await stand.open_page(client_id)
        page = response.headers["location"]
        back = returned(await stand.send_code(page, "", action="deny"))
        assert back["error"] == "access_denied" and "code" not in back
        assert (await stand.person.get(page)).status_code == 404


async def test_form_from_other_site_is_refused(open_stand):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        response, _ = await stand.open_page(client_id)
        code = stand.store.issue_code("Бухгалтер")
        assert (await stand.send_code(response.headers["location"], code, Origin="https://evil.test")).status_code == 403
        assert (await stand.person.post("/connect", content=b"x" * 5000, headers={
            "content-type": "application/x-www-form-urlencoded"})).status_code == 400
        assert "code" in returned(await stand.send_code(response.headers["location"], code, Origin=URL))


# Подмена на шагах OAuth


@pytest.mark.parametrize("uri", [
    "https://evil.test/callback",
    "https://claude.ai.evil.test/api/mcp/auth_callback",
    "https://claude.ai/api/mcp/auth_callback/../../evil",
    "https://claude.ai/api/mcp/auth_callback?next=https://evil.test",
    "https://user@claude.ai/api/mcp/auth_callback",
    "http://claude.ai/api/mcp/auth_callback",
    "https://chatgpt.com/connector/oauth/",
    "https://chatgpt.com/connector/oauth/a/b",
    "https://chatgpt.com/connector/oauth/a?x=1",
    "https://chatgpt.com/connector/oauth/%2e%2e",
    "http://localhost:3118/callback",
])
async def test_foreign_return_address_is_not_registered(open_stand, uri):
    async with open_stand() as stand:
        response = await stand.register([uri])
        assert response.status_code == 400
        assert response.json()["error"] == "invalid_redirect_uri"


async def test_only_allowed_addresses_stay_registered(open_stand):
    async with open_stand() as stand:
        client = (await stand.register([CLAUDE, "https://evil.test/callback"])).json()
        assert client["redirect_uris"] == [CLAUDE]
        response, _ = await stand.open_page(client["client_id"], "https://evil.test/callback")
        assert response.status_code == 400 and "location" not in response.headers
        assert (await stand.register([CLAUDE, CHATGPT])).status_code == 400  # два провайдера сразу


async def test_authorize_needs_pkce_and_known_resource(open_stand):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        for changes, error in [
            ({"code_challenge": None}, "invalid_request"),
            ({"code_challenge_method": "plain"}, "invalid_request"),
            ({"resource": "https://other.test/mcp"}, "invalid_target"),
            ({"scope": "1c.write"}, "invalid_scope"),
        ]:
            response, _ = await stand.open_page(client_id, **changes)
            assert parse_qs(urlsplit(response.headers["location"]).query)["error"] == [error], changes
        response, _ = await stand.open_page("нет-такого")
        assert response.status_code == 400


async def test_code_is_bound_to_client_verifier_and_address(open_stand):
    async with open_stand() as stand:
        mine = (await stand.register()).json()["client_id"]
        other = (await stand.register()).json()["client_id"]
        response, verifier = await stand.open_page(mine)
        code = returned(await stand.send_code(response.headers["location"], stand.store.issue_code("Бухгалтер")))["code"]
        assert (await stand.exchange(other, code, verifier)).json()["error"] == "invalid_grant"
        assert (await stand.exchange(mine, code, "x" * 50)).json()["error"] == "invalid_grant"
        assert (await stand.exchange(mine, code, verifier, CHATGPT)).status_code == 400
        assert (await stand.exchange(mine, code, verifier)).status_code == 200


async def test_reused_code_closes_connection(open_stand, read_audit):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
        response, verifier = await stand.open_page(client_id)
        code = returned(await stand.send_code(response.headers["location"], stand.store.issue_code("Бухгалтер")))["code"]
        tokens = (await stand.exchange(client_id, code, verifier)).json()
        assert (await stand.exchange(client_id, code, verifier)).json()["error"] == "invalid_grant"
        assert (await stand.call(tokens["access_token"])).status_code == 401
    assert any(item.get("event") == "code_reused" for item in read_audit())


# Токены


async def test_unauthorized_call_points_to_metadata(open_stand, fake):
    async with open_stand() as stand:
        response = await stand.ai.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=JSON_HEADERS)
        assert response.status_code == 401
        where = re.search(r'resource_metadata="([^"]+)"', response.headers["www-authenticate"]).group(1)
        resource = (await stand.ai.get(where)).json()
        assert resource["resource"] == MCP and resource["authorization_servers"] == [URL]
        server = (await stand.ai.get("/.well-known/oauth-authorization-server")).json()
        assert server["issuer"] == URL and server["code_challenge_methods_supported"] == ["S256"]
        assert server["registration_endpoint"] == URL + "/register"
        for token in ("", "x", "Bearer", "null"):
            assert (await stand.call(token)).status_code == 401
    assert fake.requests == []


async def test_access_token_expires_and_refresh_renews(open_stand):
    async with open_stand() as stand:
        client_id, tokens = await stand.connect()
        assert (await stand.call(tokens["refresh_token"])).status_code == 401  # refresh вместо access
        stand.clock.shift = ACCESS_TTL + 1
        assert (await stand.call(tokens["access_token"])).status_code == 401
        fresh = (await stand.refresh(client_id, tokens["refresh_token"])).json()
        assert (await stand.call(fresh["access_token"])).status_code == 200


async def test_stolen_refresh_token_closes_connection(open_stand, read_audit):
    async with open_stand() as stand:
        client_id, tokens = await stand.connect()
        fresh = (await stand.refresh(client_id, tokens["refresh_token"])).json()
        # Ответ потерялся в сети: повтор сразу после обмена разрешён.
        again = await stand.refresh(client_id, tokens["refresh_token"])
        assert again.status_code == 200
        stand.clock.shift = ROTATION_GRACE + 1
        assert (await stand.refresh(client_id, tokens["refresh_token"])).json()["error"] == "invalid_grant"
        for token in (fresh, again.json()):
            assert (await stand.call(token["access_token"])).status_code == 401
            assert (await stand.refresh(client_id, token["refresh_token"])).json()["error"] == "invalid_grant"
    assert any(item.get("event") == "refresh_reused" for item in read_audit())


async def test_refresh_token_of_other_client_is_refused(open_stand):
    async with open_stand() as stand:
        _, tokens = await stand.connect()
        other = (await stand.register()).json()["client_id"]
        assert (await stand.refresh(other, tokens["refresh_token"])).json()["error"] == "invalid_grant"
        assert (await stand.call(tokens["access_token"])).status_code == 200


async def test_admin_and_client_can_close_connection(open_stand):
    async with open_stand() as stand:
        first, one = await stand.connect("Бухгалтер")
        _, two = await stand.connect("Директор")
        assert stand.store.revoke_account("Бухгалтер") == 1
        assert (await stand.call(one["access_token"])).status_code == 401
        assert (await stand.refresh(first, one["refresh_token"])).json()["error"] == "invalid_grant"
        assert (await stand.call(two["access_token"])).status_code == 200
        client_id, three = await stand.connect("Касса")
        await stand.ai.post("/revoke", data={"client_id": client_id, "token": three["refresh_token"], "client_secret": ""})
        assert (await stand.call(three["access_token"])).status_code == 401
        assert {row["revoked"] for row in stand.store.grants()} == {"закрыл администратор", "", "закрыл клиент"}


async def test_connection_has_final_date(open_stand):
    async with open_stand(grant_days=1) as stand:
        client_id, tokens = await stand.connect()
        stand.clock.shift = 86400 + 1
        assert (await stand.refresh(client_id, tokens["refresh_token"])).json()["error"] == "invalid_grant"


async def test_narrowed_settings_apply_to_old_clients(open_stand, gateway_settings):
    async with open_stand() as stand:
        client_id = (await stand.register()).json()["client_id"]
    only_chatgpt = tuple(RedirectRule(*item) for item in KNOWN_REDIRECTS["chatgpt"])
    async with open_stand(redirects=only_chatgpt) as stand:
        response, _ = await stand.open_page(client_id)
        assert response.status_code == 400 and "location" not in response.headers


async def test_client_table_does_not_grow_forever(open_stand):
    async with open_stand() as stand:
        for number in range(MAX_CLIENTS):
            assert stand.store.add_client(f"c{number}", "{}", "anthropic")
        assert (await stand.register()).status_code == 400
        stand.clock.shift = 25 * 3600
        assert (await stand.register()).status_code == 201


# Кто может обращаться


async def test_service_paths_only_from_allowed_addresses(open_stand):
    async with open_stand() as stand:
        _, tokens = await stand.connect()
        assert (await stand.call(tokens["access_token"], http=stand.person)).status_code == 403
        for path in ("/register", "/token", "/revoke"):
            assert (await stand.person.post(path, json={})).status_code == 403
        # Подделанный заголовок от чужого адреса не помогает.
        fake = await stand.call(tokens["access_token"], http=stand.person, **{"X-Forwarded-For": AI_ADDRESS})
        assert fake.status_code == 403


@pytest.mark.parametrize("chain, status", [
    (AI_ADDRESS, 200),
    (f"{AI_ADDRESS}:51234", 200),
    (f"203.0.113.9, {AI_ADDRESS}", 200),
    (f"{AI_ADDRESS}, 127.0.0.1", 200),
    (f"{AI_ADDRESS}, {PERSON}", 403),
    ("мусор".encode("utf-8").decode("latin-1"), 403),
    ("", 403),
])
async def test_address_behind_own_proxy(open_stand, chain, status):
    async with open_stand() as stand:
        _, tokens = await stand.connect()
        behind = stand.http("127.0.0.1")
        headers = {**JSON_HEADERS, "Authorization": "Bearer " + tokens["access_token"]}
        body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
        raw = [(k.encode(), v.encode()) for k, v in headers.items()] + [(b"X-Forwarded-For", chain.encode("latin-1"))]
        assert (await behind.post("/mcp", json=body, headers=raw)).status_code == status


async def test_login_page_can_be_limited_to_office(open_stand):
    async with open_stand(login_networks=(ipaddress.ip_network("198.51.100.0/24"),)) as stand:
        client_id = (await stand.register()).json()["client_id"]
        assert (await stand.open_page(client_id))[0].status_code == 403
        stand.person = stand.http("198.51.100.5")
        assert (await stand.open_page(client_id))[0].status_code == 302


async def test_other_paths_and_hosts_are_closed(open_stand):
    async with open_stand() as stand:
        for path in ("/", "/v1/tools", "/openapi.json", "/docs", "/mcp/", "/hs/imcp/v1/ping"):
            assert (await stand.ai.get(path)).status_code == 404, path
        for host in ("evil.test", "127.0.0.1:8770", "mcp.example.test.evil.test"):
            assert (await stand.ai.get("/connect", headers={"Host": host})).status_code == 421


async def test_foreign_origin_cannot_call_mcp(open_stand):
    async with open_stand() as stand:
        _, tokens = await stand.connect()
        assert (await stand.call(tokens["access_token"], Origin="https://evil.test")).status_code == 403
        assert (await stand.call(tokens["access_token"], Origin="https://claude.ai")).status_code == 200


async def test_requests_per_address_are_limited(open_stand):
    async with open_stand(per_minute=5) as stand:
        statuses = [(await stand.person.get("/connect")).status_code for _ in range(7)]
    assert statuses == [404] * 5 + [429] * 2


async def test_calls_per_connection_are_limited(open_stand):
    async with open_stand(core={"calls_per_minute": 2}) as stand:
        _, one = await stand.connect("Бухгалтер")
        _, two = await stand.connect("Директор")
        answers = [(await stand.call(one["access_token"])).json()["result"] for _ in range(3)]
        assert [bool(item.get("isError")) for item in answers] == [False, False, True]
        assert "rate_limited" in answers[2]["content"][0]["text"]
        assert not (await stand.call(two["access_token"])).json()["result"].get("isError")


# Настройки

GOOD = {
    "IMCP_GATEWAY_URL": URL,
    "IMCP_GATEWAY_DB": "gateway.db",
    "IMCP_GATEWAY_ALLOWED_IPS": "anthropic, 192.0.2.0/24",
}


@pytest.fixture
def main_settings(settings):
    return replace(settings, allowed_providers=frozenset({"anthropic"}))


def test_settings_defaults(main_settings):
    result = GatewaySettings.from_env(GOOD, main_settings)
    assert result.resource_url == MCP and result.host == "127.0.0.1"
    assert result.provider_for(CLAUDE) == "anthropic"
    assert result.provider_for(CHATGPT) == ""  # OpenAI компания не разрешила
    assert ipaddress.ip_network("192.0.2.0/24") in result.allowed_networks


@pytest.mark.parametrize("change", [
    {"anonymize": False}, {"read_only": False}, {"allowed_providers": frozenset()}, {"calls_per_minute": 0}, {"audit_file": None},
])
def test_unsafe_main_settings_stop_gateway(main_settings, change):
    with pytest.raises(ConfigError):
        GatewaySettings.from_env(GOOD, replace(main_settings, **change))


@pytest.mark.parametrize("name, value", [
    ("IMCP_GATEWAY_URL", ""), ("IMCP_GATEWAY_URL", "http://mcp.example.test"), ("IMCP_GATEWAY_URL", URL + "/imcp"),
    ("IMCP_GATEWAY_DB", ""), ("IMCP_GATEWAY_ALLOWED_IPS", ""), ("IMCP_GATEWAY_ALLOWED_IPS", "claude"),
    ("IMCP_GATEWAY_ALLOWED_IPS", "file:нет-такого.json"), ("IMCP_GATEWAY_TRUSTED_PROXIES", "*"),
    ("IMCP_GATEWAY_REDIRECTS", "chatgpt"), ("IMCP_GATEWAY_REDIRECTS", "https://x.test/cb"),
    ("IMCP_GATEWAY_REDIRECTS", "http://x.test/cb=anthropic"), ("IMCP_GATEWAY_REDIRECTS", "https://*.test/cb=anthropic"),
    ("IMCP_GATEWAY_REDIRECTS", "https://x.test/*=anthropic"),
])
def test_bad_gateway_settings(main_settings, name, value):
    with pytest.raises(ConfigError):
        GatewaySettings.from_env({**GOOD, name: value}, main_settings)


def test_chatgpt_address_file(main_settings, tmp_path):
    file = tmp_path / "chatgpt.json"
    file.write_text(json.dumps({"prefixes": [{"ipv4Prefix": "192.0.2.8/29"}, {"ipv6Prefix": "2001:db8::/32"}]}), encoding="utf-8")
    result = GatewaySettings.from_env({**GOOD, "IMCP_GATEWAY_ALLOWED_IPS": f"file:{file}"}, main_settings)
    assert [str(item) for item in result.allowed_networks] == ["192.0.2.8/29", "2001:db8::/32"]


def test_program_on_users_computer_has_any_port():
    rule = RedirectRule("http://localhost/callback", "google")
    assert rule.matches("http://localhost:3118/callback") and rule.matches("http://localhost/callback")
    for uri in ("http://localhost:3118/other", "http://127.0.0.1:3118/callback", "http://localhost.evil.test/callback",
                "http://localhost:3118/callback?x=1", "http://localhost@evil.test/callback", "http://localhost:99999/callback"):
        assert not rule.matches(uri), uri


# Команды администратора


def test_admin_commands(tmp_path, monkeypatch, capsys, fake):
    from incode_mcp.gateway import __main__ as commands

    def with_fake_onec(settings, signer):
        onec = OnecClient(settings, transport=fake.transport(), signer=signer)
        return Core(settings, onec, Profiles.load(None), AuditLog(None)), onec

    monkeypatch.setattr(commands, "build_core", with_fake_onec)
    for name, value in {
        **GOOD, "IMCP_GATEWAY_DB": str(tmp_path / "g.db"), "IMCP_ONEC_URL": "https://1c.test/buh/hs/imcp",
        "IMCP_ONEC_USER": GOOD_USER, "IMCP_ONEC_PASSWORD": GOOD_PASSWORD, "IMCP_ALLOWED_PROVIDERS": "anthropic",
        "IMCP_AUDIT_FILE": str(tmp_path / "a.jsonl"),
    }.items():
        monkeypatch.setenv(name, value)

    assert gateway_main(["list"]) == 0
    assert "Подключений нет" in capsys.readouterr().out
    assert gateway_main(["code", "--account", "Бухгалтер"]) == 0
    code = re.search(r"[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}", capsys.readouterr().out).group(0)
    # Без ключа проброса код с правами сотрудника не выдаётся.
    assert gateway_main(["code", "--account", "Иван", "--onec-user", EMPLOYEE]) == 1
    assert "passthrough_off" in capsys.readouterr().err
    assert gateway_main(["revoke", "--account", "Бухгалтер"]) == 0
    assert "Закрыто подключений: 0" in capsys.readouterr().out
    journal = (tmp_path / "a.jsonl").read_text(encoding="utf-8")
    assert "code_issued" in journal and code not in journal
    assert Store(str(tmp_path / "g.db"))._one("SELECT COUNT(*) AS n FROM connect_codes")["n"] == 0
