"""Привязка Telegram к пользователю 1С. Хранится в 1С, бот только спрашивает и передаёт код."""
from __future__ import annotations

import re

from incode_mcp.onec_client import OnecClient, OnecError

# Знаки кода те же, что в модуле расширения imcp_Telegram.
_CODE = re.compile(r"[2-9A-HJKMNP-Z]{8}")
_WITH_DASH = re.compile(r"\s*\w{4}-\w{4}\s*")
# Русские буквы, похожие на латинские: код часто набирают руками.
_LOOKALIKES = str.maketrans("АВСЕНКМРТХУ", "ABCEHKMPTXY")


def read_code(text: str, strict: bool = False) -> str:
    """Код из сообщения или пустая строка. strict: только вид XXXX-XXXX, чтобы не принять за код обычное слово."""
    if strict and not _WITH_DASH.fullmatch(text):
        return ""
    code = re.sub(r"[\s-]", "", text).upper().translate(_LOOKALIKES)
    return code if _CODE.fullmatch(code) else ""


class Links:
    def __init__(self, onec: OnecClient) -> None:
        self._onec = onec

    async def user_of(self, telegram_id: int) -> str:
        """Имя пользователя 1С или пустая строка, если этот Telegram не привязан."""
        return _user(await self._onec.call("bot_user", {"telegram_id": str(telegram_id)}))

    async def link(self, telegram_id: int, code: str) -> str:
        """Имя привязанного пользователя или пустая строка, если код не подошёл."""
        return _user(await self._onec.call("bot_link", {"telegram_id": str(telegram_id), "code": code}))


def _user(answer: dict) -> str:
    user = answer.get("user")
    if answer.get("linked") is True:
        if not isinstance(user, str) or not user:
            raise OnecError("bad_response", "Неожиданный ответ расширения.")
        return user
    return ""
