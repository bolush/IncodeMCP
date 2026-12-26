"""Бот и вход от имени сотрудника на живой базе стенда. Telegram здесь имитация, 1С настоящая.

Нужны переменные IMCP_IT_BOT_*, IMCP_IT_STAFF_*, IMCP_IT_TOKEN_KEY_FILE и IMCP_IT_COM (администратор тестовой базы).
Тест сам выдаёт код, привязывает вымышленный номер и отвязывает его.
"""
from __future__ import annotations

import base64
import datetime
import json
import os
import time
from dataclasses import replace

import jwt
import pytest
from fake_telegram import TOKEN, FakeTelegram, update
from incode_bot.bot import Bot
from incode_bot.links import Links
from incode_bot.settings import BotSettings
from incode_bot.telegram_api import TelegramApi

from incode_mcp.audit import AuditLog
from incode_mcp.config import Settings
from incode_mcp.core import Core
from incode_mcp.onec_client import OnecClient, OnecError
from incode_mcp.passthrough import TokenSigner
from incode_mcp.profiles import Profiles

NEEDED = ("IMCP_IT_URL", "IMCP_IT_BOT_USER", "IMCP_IT_STAFF_USER", "IMCP_IT_TOKEN_KEY_FILE", "IMCP_IT_COM")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(any(not os.environ.get(name) for name in NEEDED), reason="не заданы переменные стенда для бота"),
]
SENDER = 700_000_000_001  # вымышленный номер Telegram


@pytest.fixture
def common(tmp_path) -> Settings:
    return Settings(
        onec_url=os.environ["IMCP_IT_URL"],
        onec_user=os.environ["IMCP_IT_BOT_USER"],
        onec_password=os.environ["IMCP_IT_BOT_PASSWORD"],
        onec_ca_file=os.environ.get("IMCP_IT_CA_FILE"),
        audit_file=str(tmp_path / "audit.jsonl"),
    )


@pytest.fixture
def signer() -> TokenSigner:
    return TokenSigner.from_file(os.environ["IMCP_IT_TOKEN_KEY_FILE"], "incode-mcp", "imcp")


def call(obj, name, *args):
    obj._FlagAsMethod(name)
    return getattr(obj, name)(*args)


@pytest.fixture(scope="module")
def base():
    pythoncom = pytest.importorskip("pythoncom")
    client = pytest.importorskip("win32com.client")
    pythoncom.CoInitialize()
    return call(client.Dispatch("V83.COMConnector"), "Connect", os.environ["IMCP_IT_COM"])


@pytest.fixture
def staff(base):
    """Идентификатор вымышленного сотрудника. После теста он отвязан, но вход по токену снова разрешён для других тестов."""
    user = call(base.InfoBaseUsers, "FindByName", os.environ["IMCP_IT_STAFF_USER"])
    key = call(base, "String", user.UUID)
    yield key
    call(base.imcp_Telegram, "Отвязать", key)
    call(base.imcp_Telegram, "ВыдатьКод", key)


@pytest.mark.admin
async def test_link_ask_unlink(common, signer, base, staff):
    telegram = FakeTelegram()
    onec = OnecClient(common, signer=signer)
    audit = AuditLog(common.audit_file)
    bot = Bot(
        BotSettings(token=TOKEN), TelegramApi(TOKEN, "https://telegram.test", transport=telegram.transport()),
        Core(common, onec, Profiles.load(None), audit), Links(onec), audit,
    )
    name = os.environ["IMCP_IT_STAFF_USER"]
    answer = call(base.imcp_Telegram, "ВыдатьКод", staff)
    code = answer.Код
    assert len(code) == 9 and name in answer.Сообщение

    await bot.handle(update("Остатки", sender=SENDER))
    assert telegram.sent == []  # пока не привязан: тишина
    await bot.handle(update(code, sender=SENDER))
    assert telegram.texts[0].endswith(f"{name}.")

    await bot.handle(update("Касса и банк", sender=SENDER))
    assert "Итого" in telegram.texts[-1] or "Данных нет" in telegram.texts[-1]

    count = len(telegram.sent)
    await bot.handle(update(code, sender=SENDER + 1))  # второй раз тот же код
    assert len(telegram.sent) == count

    # «Отвязать» закрывает доступ сразу.
    call(base.imcp_Telegram, "Отвязать", staff)
    await bot.handle(update("Касса и банк", sender=SENDER))
    assert len(telegram.sent) == count
    with pytest.raises(OnecError) as error:
        await onec.call("get_info", {}, as_user=name)
    # Первый код: сеанс ещё открыт, отказало расширение. Второй: сеанс закрылся, вход отклонила платформа.
    assert error.value.code in ("token_sign_in_closed", "employee_sign_in_failed")
    await onec.aclose()


@pytest.mark.admin
async def test_code_is_stored_only_as_hash_and_expires(common, base, staff):
    code = call(base.imcp_Telegram, "ВыдатьКод", staff).Код.replace("-", "")
    storage, bot = base.CommonSettingsStorage, os.environ["IMCP_IT_BOT_USER"]
    saved = call(storage, "Load", "IncodeMCP.Telegram", staff, None, bot)
    assert len(saved.ХешКода) == 64 and code not in saved.ХешКода
    saved.КодДействуетДо = datetime.datetime(2020, 1, 1)
    call(storage, "Save", "IncodeMCP.Telegram", staff, saved, None, bot)
    links = Links(OnecClient(common))
    assert await links.link(SENDER, code) == ""


async def test_bot_user_sees_no_data(common):
    onec = OnecClient(common)
    found = await onec.call("list_objects", {"kind": "catalog"})
    assert found["objects"] == []
    with pytest.raises(OnecError):
        await onec.call("run_query", {"query": "ВЫБРАТЬ К.Наименование КАК Имя ИЗ Справочник.Контрагенты КАК К"})
    await onec.aclose()


async def test_only_bot_role_may_ask_links(common, signer):
    onec = OnecClient(common, signer=signer)
    for tool, arguments in (("bot_user", {"telegram_id": "1"}), ("bot_link", {"telegram_id": "1", "code": "ABCD2345"})):
        with pytest.raises(OnecError) as error:
            await onec.call(tool, arguments, as_user=os.environ["IMCP_IT_USER"])
        assert error.value.code == "forbidden"
    with pytest.raises(OnecError) as error:
        await onec.call("bot_user", {"telegram_id": "1 ИЛИ 1=1"})
    assert error.value.code == "invalid_arguments"
    await onec.aclose()


def _part(value: dict) -> str:
    return base64.urlsafe_b64encode(json.dumps(value).encode()).rstrip(b"=").decode()


def _claims(**changes) -> dict:
    now = int(time.time())
    return {"iss": "incode-mcp", "aud": "imcp", "sub": os.environ["IMCP_IT_USER"], "iat": now - 10, "nbf": now - 10, "exp": now + 60, **changes}


@pytest.mark.parametrize(
    "case", ["верный", "none", "NONE", "пустой алгоритм", "HS256 сертификатом", "чужой ключ", "чужой получатель", "просрочен", "подмена имени", "другой заголовок"]
)
async def test_forged_tokens(common, case):
    from cryptography.hazmat.primitives.asymmetric import rsa

    with open(os.environ["IMCP_IT_TOKEN_KEY_FILE"], encoding="ascii") as stream:
        key = stream.read()
    good = jwt.encode(_claims(), key, algorithm="RS256")
    head, _, signature = good.split(".")
    tokens = {
        "верный": good,
        "none": _part({"alg": "none", "typ": "JWT"}) + "." + _part(_claims()) + ".",
        "NONE": _part({"alg": "NONE", "typ": "JWT"}) + "." + _part(_claims()) + "." + signature,
        "пустой алгоритм": _part({"alg": "", "typ": "JWT"}) + "." + _part(_claims()) + ".",
        "HS256 сертификатом": jwt.encode(_claims(), "x" * 32, algorithm="HS256"),
        "чужой ключ": jwt.encode(_claims(), rsa.generate_private_key(public_exponent=65537, key_size=2048), algorithm="RS256"),
        "чужой получатель": jwt.encode(_claims(aud="other"), key, algorithm="RS256"),
        "просрочен": jwt.encode(_claims(exp=int(time.time()) - 5), key, algorithm="RS256"),
        "подмена имени": head + "." + _part(_claims(sub=os.environ["IMCP_IT_STAFF_USER"])) + "." + signature,
        "другой заголовок": jwt.encode(_claims(), key, algorithm="RS256", headers={"kid": "1"}),
    }

    class Fixed:
        def authorization(self, _user: str) -> str:
            return "Bearer " + tokens[case]

    onec = OnecClient(replace(common), signer=Fixed())  # type: ignore[arg-type]
    if case == "верный":
        assert (await onec.call("get_info", {}, as_user="x"))["user"]["name"] == os.environ["IMCP_IT_USER"]
    else:
        with pytest.raises(OnecError) as error:
            await onec.call("get_info", {}, as_user="x")
        assert error.value.code in ("employee_sign_in_failed", "bad_token")
    await onec.aclose()
