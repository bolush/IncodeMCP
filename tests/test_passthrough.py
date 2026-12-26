"""Вход от имени сотрудника: токен, ключ, фрагмент default.vrd."""
from __future__ import annotations

import xml.etree.ElementTree as ET

import jwt
import pytest

from incode_mcp.onec_client import OnecClient, OnecError
from incode_mcp.passthrough import SigningKeyError, TokenSigner, create_keys, vrd_block


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    return create_keys(tmp_path_factory.mktemp("keys"))


def test_token(keys):
    header = TokenSigner(keys[0].read_text(), "incode-mcp", "imcp", clock=lambda: 1_000_000.0).authorization("Вымышлев Иван")
    # Ровно это начало проверяет расширение (imcp_Ядро.ОтказПоТокену): менять только вместе.
    assert header.startswith("Bearer eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.")
    claims = jwt.decode(header[7:], options={"verify_signature": False})
    assert claims == {"iss": "incode-mcp", "aud": "imcp", "sub": "Вымышлев Иван", "iat": 999_970, "nbf": 999_970, "exp": 1_000_060}


def test_bad_keys(tmp_path):
    with pytest.raises(SigningKeyError):
        TokenSigner("не ключ", "a", "b")
    with pytest.raises(SigningKeyError):
        TokenSigner.from_file(str(tmp_path / "нет.pem"), "a", "b")


def test_keys_are_not_overwritten(keys):
    before = keys[0].read_bytes()
    with pytest.raises(FileExistsError):
        create_keys(keys[0].parent)
    assert keys[0].read_bytes() == before


def test_vrd_block_has_only_public_part(keys):
    certificate = keys[1].read_text()
    text = vrd_block(certificate, "incode-mcp", "imcp")
    issuer = ET.fromstring(text).find("issuers/issuer")
    assert issuer.get("keyInformation") == certificate.strip()
    assert "PRIVATE" not in text


async def test_without_key_there_is_no_fallback_to_service_user(fake, settings):
    client = OnecClient(settings, transport=fake.transport())
    with pytest.raises(OnecError) as error:
        await client.call("get_info", {}, as_user="Вымышлев Иван")
    assert error.value.code == "passthrough_off" and fake.requests == []
