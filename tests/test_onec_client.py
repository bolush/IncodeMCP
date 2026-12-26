import base64
import json
from dataclasses import replace

import httpx2
import pytest
from fake_onec import GOOD_PASSWORD, GOOD_USER, NO_PASSWORD_USER, NO_ROLE_PASSWORD, NO_ROLE_USER

from incode_mcp.config import ConfigError
from incode_mcp.onec_client import OnecClient, OnecError, basic_auth_header


def client(settings, fake, **overrides) -> OnecClient:
    return OnecClient(replace(settings, **overrides), transport=fake.transport())


async def test_ping(settings, fake):
    assert (await client(settings, fake).ping())["pong"] is True
    request = fake.requests[0]
    assert request.method == "GET"
    assert request.url.path == "/buh/hs/imcp/v1/ping"


async def test_call_sends_arguments_and_meta(settings, fake):
    result = await client(settings, fake).call("get_info", {}, {"client": "тест"})
    assert result["configuration"]["name"] == "БухгалтерияДляКыргызстана"
    request = fake.requests[0]
    assert request.method == "POST"
    assert request.url.path == "/buh/hs/imcp/v1/tool/get_info"
    assert json.loads(request.content) == {"arguments": {}, "meta": {"client": "тест"}}


def test_basic_auth_is_utf8():
    header = basic_auth_header("ИИ_Чтение", "пароль")
    assert base64.b64decode(header.split(" ", 1)[1]).decode("utf-8") == "ИИ_Чтение:пароль"


async def test_wrong_password_gives_no_data(settings, fake):
    with pytest.raises(OnecError) as info:
        await client(settings, fake, onec_password="неверный").call("get_info", {})
    assert info.value.code == "auth_failed"


async def test_user_without_role_gives_no_data(settings, fake):
    with pytest.raises(OnecError) as info:
        await client(settings, fake, onec_user=NO_ROLE_USER, onec_password=NO_ROLE_PASSWORD).call("get_info", {})
    assert info.value.code == "forbidden"


async def test_user_without_password_is_refused_by_1c(settings, fake):
    with pytest.raises(OnecError) as info:
        await client(settings, fake, onec_user=NO_PASSWORD_USER, onec_password="").call("get_info", {})
    assert info.value.code == "password_required"


async def test_unknown_tool(settings, fake):
    with pytest.raises(OnecError) as info:
        await client(settings, fake).call("no_such_tool", {})
    assert info.value.code == "unknown_tool"


async def test_not_json_answer(settings, fake):
    fake.mode = "html"
    with pytest.raises(OnecError) as info:
        await client(settings, fake).call("get_info", {})
    assert info.value.code == "bad_response"


async def test_response_size_limit(settings, fake):
    fake.mode = "huge"
    with pytest.raises(OnecError) as info:
        await client(settings, fake, max_response_bytes=100_000).call("get_info", {})
    assert info.value.code == "response_too_large"


async def test_redirect_is_not_followed(settings, fake):
    fake.mode = "redirect"
    with pytest.raises(OnecError) as info:
        await client(settings, fake).call("get_info", {})
    assert info.value.code == "bad_response"
    assert len(fake.requests) == 1


async def test_timeout_and_no_connection(settings, fake):
    fake.mode = "timeout"
    with pytest.raises(OnecError) as info:
        await client(settings, fake).call("get_info", {})
    assert info.value.code == "timeout"
    fake.mode = "down"
    with pytest.raises(OnecError) as info:
        await client(settings, fake).call("get_info", {})
    assert info.value.code == "unavailable"


@pytest.mark.parametrize("mode", ["normal", "html", "redirect", "timeout", "down"])
async def test_errors_do_not_leak_credentials(settings, fake, mode):
    fake.mode = mode
    try:
        await client(settings, fake).call("no_such_tool", {})
    except OnecError as exc:
        text = f"{exc} {exc.message}"
        assert GOOD_PASSWORD not in text
        assert GOOD_USER not in text
        assert "1c.test" not in text


def test_bad_certificate_file_is_explained(settings, tmp_path):
    broken = tmp_path / "cert.pem"
    broken.write_text("это не сертификат", encoding="utf-8")
    for path in (tmp_path / "нет.pem", broken):
        with pytest.raises(ConfigError, match="IMCP_ONEC_CA_FILE"):
            OnecClient(replace(settings, onec_ca_file=str(path)))


@pytest.mark.parametrize(
    ("tool", "failures", "requests"),
    [("run_query", 1, 2), ("run_query", 5, 2), ("bot_link", 5, 1)],
    ids=["разовый сбой", "сбой повторился", "привязку не повторяем"],
)
async def test_internal_error_is_retried_once_for_reading(settings, monkeypatch, tool, failures, requests):
    seen = []

    async def no_wait(_seconds):
        return None

    def answer(request):
        seen.append(request)
        if len(seen) <= failures:
            return httpx2.Response(500, json={"ok": False, "error": {"code": "internal_error", "message": "сбой"}})
        return httpx2.Response(200, json={"ok": True, "result": {"rows": []}})

    monkeypatch.setattr("incode_mcp.onec_client.asyncio.sleep", no_wait)
    onec = OnecClient(settings, transport=httpx2.MockTransport(answer))
    if failures == 1:
        assert await onec.call(tool, {}) == {"rows": []}
    else:
        with pytest.raises(OnecError) as info:
            await onec.call(tool, {})
        assert info.value.code == "internal_error"
    assert len(seen) == requests
