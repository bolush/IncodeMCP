"""Режим проброса: запрос к 1С от имени конкретного сотрудника, с его правами и RLS.

Вход идёт по токену доступа платформы (JWT, 8.3.21 и новее): прокси подписывает короткоживущий токен закрытым
ключом, веб-сервер 1С проверяет подпись по сертификату из файла публикации (default.vrd). Пароли сотрудников
нигде не хранятся, в default.vrd лежит только открытая часть ключа.

Подпись только RS256. Токен без подписи (alg=none) платформа 8.3.27.1688 принимает, поэтому расширение
отдельно проверяет, что первая часть токена ровно такая, как создаёт этот модуль.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import quoteattr

import jwt

ALGORITHM = "RS256"
LIFETIME = 60  # секунд: токен создаётся на каждый запрос
CLOCK_SKEW = 30  # допустимое отставание часов сервера 1С


class SigningKeyError(ValueError):
    """Файл ключа не читается или не подходит. В тексте нет содержимого ключа."""


class TokenSigner:
    def __init__(self, private_key: str, issuer: str, audience: str, clock: Callable[[], float] = time.time) -> None:
        try:
            jwt.encode({}, private_key, algorithm=ALGORITHM)
        except Exception:
            raise SigningKeyError("нужен закрытый ключ RSA в формате PEM без пароля") from None
        self._key = private_key
        self._issuer = issuer
        self._audience = audience
        self._clock = clock

    @classmethod
    def from_file(cls, path: str, issuer: str, audience: str) -> TokenSigner:
        try:
            key = Path(path).read_text(encoding="ascii")
        except (OSError, UnicodeDecodeError):
            raise SigningKeyError("файл ключа не найден или не читается") from None
        return cls(key, issuer, audience)

    def authorization(self, onec_user: str) -> str:
        now = int(self._clock())
        claims = {
            "iss": self._issuer,
            "aud": self._audience,
            "sub": onec_user,
            "iat": now - CLOCK_SKEW,
            "nbf": now - CLOCK_SKEW,
            "exp": now + LIFETIME,
        }
        return "Bearer " + jwt.encode(claims, self._key, algorithm=ALGORITHM)


def create_keys(folder: Path, years: int = 5) -> tuple[Path, Path]:
    """Создаёт пару: imcp-key.pem (секрет, остаётся рядом с ботом) и imcp-cert.pem (открытая часть, в default.vrd)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    folder.mkdir(parents=True, exist_ok=True)
    key_file, cert_file = folder / "imcp-key.pem", folder / "imcp-cert.pem"
    if key_file.exists() or cert_file.exists():
        raise FileExistsError(f"В папке {folder} уже есть ключ. Чтобы заменить его, сначала уберите старые файлы сами.")
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "incode-mcp")])
    now = datetime.now(timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=365 * years))
        .sign(key, hashes.SHA256())
    )
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    cert_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return key_file, cert_file


def vrd_block(certificate_pem: str, issuer: str, audience: str) -> str:
    """Фрагмент default.vrd: вставляется внутрь элемента <service name="imcp_API" ...>."""
    key = quoteattr(certificate_pem.strip().replace("\r\n", "\n")).replace("\n", "&#10;")
    return (
        "<accessTokenAuthentication>\n"
        "\t<issuers>\n"
        f"\t\t<issuer name={quoteattr(issuer)} authenticationClaimName=\"sub\" "
        f"authenticationUserPropertyName=\"name\" keyInformation={key}/>\n"
        "\t</issuers>\n"
        f"\t<accessTokenRecepientName>{audience}</accessTokenRecepientName>\n"
        "</accessTokenAuthentication>"
    )
