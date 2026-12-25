"""Тесты на живой базе 1С с установленным расширением IncodeMCP.

Запускаются, только если заданы переменные окружения (секреты в репозиторий не пишутся):
    IMCP_IT_URL            адрес HTTP-сервиса, https://.../hs/imcp
    IMCP_IT_USER           пользователь с паролем и ролью сервиса
    IMCP_IT_PASSWORD
    IMCP_IT_CA_FILE        необязательно: корневой сертификат стенда
    IMCP_IT_NOROLE_USER    необязательно: пользователь с паролем, но без роли сервиса
    IMCP_IT_NOROLE_PASSWORD
    IMCP_IT_NOPASS_USER    необязательно: пользователь без пароля
    IMCP_IT_EXPECT_CONFIG  необязательно: ожидаемое имя конфигурации
"""
import os
from dataclasses import replace

import pytest

from incode_mcp.audit import AuditLog
from incode_mcp.config import Settings
from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.onec_client import OnecClient, OnecError
from incode_mcp.profiles import Profiles

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get("IMCP_IT_URL"), reason="не задан IMCP_IT_URL: живая база не подключена"),
]

CALLER = Caller(entry="test", client="pytest-integration")


@pytest.fixture
def live_settings(tmp_path) -> Settings:
    url = os.environ["IMCP_IT_URL"]
    return Settings(
        onec_url=url.rstrip("/"),
        onec_user=os.environ["IMCP_IT_USER"],
        onec_password=os.environ["IMCP_IT_PASSWORD"],
        onec_ca_file=os.environ.get("IMCP_IT_CA_FILE") or None,
        audit_file=str(tmp_path / "audit.jsonl"),
    )


def core_for(settings: Settings) -> Core:
    return Core(settings, OnecClient(settings), Profiles.load(None), AuditLog(settings.audit_file))


async def test_ping(live_settings):
    assert (await OnecClient(live_settings).ping())["pong"] is True


async def test_get_info(live_settings):
    info = await core_for(live_settings).call_tool("get_info", {}, CALLER)
    assert info["configuration"]["name"]
    assert info["configuration"]["version"]
    assert info["platform_version"].startswith("8.3.")
    assert info["product"]["api_version"] == "1"
    expected = os.environ.get("IMCP_IT_EXPECT_CONFIG")
    if expected:
        assert info["configuration"]["name"] == expected


async def test_wrong_password_gives_no_data(live_settings):
    with pytest.raises(OnecError) as info:
        await OnecClient(replace(live_settings, onec_password="заведомо-неверный-пароль")).call("get_info", {})
    assert info.value.code == "auth_failed"


async def test_unknown_tool(live_settings):
    with pytest.raises(OnecError) as info:
        await OnecClient(live_settings).call("no_such_tool", {})
    assert info.value.code == "unknown_tool"


async def test_bad_tool_name(live_settings):
    with pytest.raises(OnecError) as info:
        await OnecClient(live_settings).call("Bad-Name", {})
    assert info.value.code == "invalid_tool_name"


@pytest.mark.skipif(not os.environ.get("IMCP_IT_NOROLE_USER"), reason="не задан пользователь без роли")
async def test_user_without_role_gives_no_data(live_settings):
    settings = replace(
        live_settings,
        onec_user=os.environ["IMCP_IT_NOROLE_USER"],
        onec_password=os.environ.get("IMCP_IT_NOROLE_PASSWORD", ""),
    )
    with pytest.raises(ToolError) as info:
        await core_for(settings).call_tool("get_info", {}, CALLER)
    assert info.value.code in ("forbidden", "auth_failed")


@pytest.mark.skipif(not os.environ.get("IMCP_IT_NOPASS_USER"), reason="не задан пользователь без пароля")
async def test_user_without_password_gives_no_data(live_settings):
    settings = replace(live_settings, onec_user=os.environ["IMCP_IT_NOPASS_USER"], onec_password="")
    with pytest.raises(OnecError) as info:
        await OnecClient(settings).call("get_info", {})
    assert info.value.code in ("password_required", "forbidden", "auth_failed")
