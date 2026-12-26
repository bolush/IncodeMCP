"""Страница подключения: человек видит, кто просит доступ, и вводит код от администратора."""
from __future__ import annotations

import json
import secrets
from html import escape
from typing import Any
from urllib.parse import parse_qs, urlsplit

from mcp.server.auth.provider import construct_redirect_uri
from starlette.requests import Request
from starlette.responses import HTMLResponse, Response

from ..audit import AuditLog
from ..config import LOCAL_HOSTS
from ..limits import RateLimiter
from ..providers import PROVIDERS
from .settings import GatewaySettings
from .store import REQUEST_ATTEMPTS, Store

MAX_FORM_BYTES = 4096
WINDOW = 15 * 60
ATTEMPTS_PER_ADDRESS = 10
ATTEMPTS_TOTAL = 100

STYLE = """
body{font:16px/1.5 system-ui,sans-serif;margin:0;background:#f3f4f6;color:#1f2937}
main{max-width:30rem;margin:8vh auto;padding:2rem;background:#fff;border-radius:12px}
h1{font-size:1.35rem;margin:0 0 1rem}
dl{margin:1rem 0}dt{color:#4b5563;font-size:.875rem}dd{margin:0 0 .75rem;overflow-wrap:anywhere}
label{display:block;font-weight:600;margin-bottom:.25rem}
input{font:inherit;width:100%;box-sizing:border-box;padding:.6rem;border:1px solid #6b7280;border-radius:8px;letter-spacing:.08em}
button{font:inherit;padding:.6rem 1.2rem;margin:1rem .5rem 0 0;border-radius:8px;border:1px solid #6b7280;background:#fff;color:#1f2937;cursor:pointer}
button.main{background:#1d4ed8;border-color:#1d4ed8;color:#fff}
.warn{background:#fef3c7;padding:.75rem;border-radius:8px}.error{color:#b91c1c;font-weight:600}
@media (max-width:34rem){main{margin:0;border-radius:0;min-height:100vh;box-sizing:border-box;padding:1.25rem}}
"""

EXPIRED = "Ссылка устарела или уже использована. Начните подключение заново в приложении ИИ."


class ConnectPage:
    def __init__(self, settings: GatewaySettings, store: Store, audit: AuditLog) -> None:
        self._settings = settings
        self._store = store
        self._audit = audit
        self._per_address = RateLimiter(ATTEMPTS_PER_ADDRESS, window=WINDOW)
        self._total = RateLimiter(ATTEMPTS_TOTAL, window=WINDOW)

    async def show(self, request: Request) -> Response:
        key = request.query_params.get("r", "")
        pending = self._store.request(key)
        if pending is None:
            return _message(EXPIRED, 404)
        return self._form(key, pending)

    async def submit(self, request: Request) -> Response:
        if request.headers.get("origin", self._settings.public_url).lower() != self._settings.public_url:
            return _message("Форма отправлена с чужого сайта.", 403)
        form = await _read_form(request)
        if form is None:
            return _message("Неверный запрос.", 400)
        key = form.get("r", "")
        pending = self._store.request(key)
        if pending is None:
            return _message(EXPIRED, 404)
        params = json.loads(pending["params"])
        provider = self._settings.provider_for(params["redirect_uri"])
        if not provider:
            return _message(EXPIRED, 404)

        if form.get("action") != "connect":
            self._store.drop_request(key)
            return _return_to(params, error="access_denied", iss=self._settings.public_url)

        address = request.client.host if request.client else ""
        if self._per_address.acquire(address) or self._total.acquire(""):
            self._audit.event("gateway", "code_attempts_limited", address=address)
            return _message("Слишком много попыток. Подождите 15 минут.", 429)

        approved = self._store.approve(
            key, form.get("code", ""), provider, self._settings.resource_url, self._settings.grant_days
        )
        if approved is None:
            self._audit.event("gateway", "wrong_code", address=address, provider=provider)
            pending = self._store.request(key)
            if pending is None:
                return _message("Код не подошёл, попытки закончились. Начните подключение заново.", 403)
            left = REQUEST_ATTEMPTS - pending["attempts"]
            return self._form(key, pending, f"Код не подошёл или устарел. Осталось попыток: {left}.", 400)
        code, grant = approved
        self._audit.event(
            "gateway", "connected", user=grant["account"], onec_user=grant["onec_user"], provider=provider, address=address
        )
        return _return_to(params, code=code, iss=self._settings.public_url)

    def _form(self, key: str, pending: Any, error: str = "", status: int = 200) -> Response:
        redirect_uri = json.loads(pending["params"])["redirect_uri"]
        host = urlsplit(redirect_uri).hostname or ""
        title, country = PROVIDERS.get(self._settings.provider_for(redirect_uri), ("неизвестный сервис", "страна неизвестна"))
        client = self._store.client(pending["client_id"])
        name = json.loads(client["data"]).get("client_name", "") if client else ""
        warning = "Вводите код, только если подключение начали вы сами. Если ссылку вам прислали, закройте страницу."
        if host in LOCAL_HOSTS:
            warning += " Доступ получит программа на этом компьютере: убедитесь, что вы её знаете."
        return _page(
            f"""<h1>Подключение ИИ к базе 1С</h1>
<dl>
<dt>Кто просит доступ</dt><dd>{escape(name or "программа без названия")} (имя программа сообщила сама)</dd>
<dt>Кому уйдут данные</dt><dd>{escape(title)}, {escape(country)}. Адрес возврата: <strong>{escape(host)}</strong></dd>
<dt>Что будет доступно</dt><dd>Только чтение. Изменить что-либо в базе нельзя. ФИО, телефоны и номера паспортов заменяются условными.</dd>
</dl>
<p class="warn">{escape(warning)}</p>
{f'<p class="error" role="alert">{escape(error)}</p>' if error else ""}
<form method="post" action="/connect">
<input type="hidden" name="r" value="{escape(key)}">
<label for="code">Код подключения от администратора</label>
<input id="code" name="code" maxlength="40" autocomplete="off" autocapitalize="characters" spellcheck="false" autofocus placeholder="XXXX-XXXX-XXXX">
<button class="main" name="action" value="connect">Подключить</button>
<button name="action" value="deny">Отказаться</button>
</form>""",
            status,
        )


async def _read_form(request: Request) -> dict[str, str] | None:
    if not request.headers.get("content-type", "").lower().startswith("application/x-www-form-urlencoded"):
        return None
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_FORM_BYTES:
            return None
    try:
        return {name: values[0] for name, values in parse_qs(body.decode("ascii"), max_num_fields=10).items()}
    except ValueError:
        return None


def _return_to(params: dict[str, Any], **values: str) -> Response:
    """Возврат в приложение ИИ отдельной страницей, а не ответом 302: CSP form-action действует и на переадресацию формы."""
    url = escape(construct_redirect_uri(params["redirect_uri"], **values, state=params["state"]))
    return _page(
        f"""<h1>Возвращаемся в приложение ИИ</h1>
<p>Если страница не сменилась сама, <a href="{url}">нажмите сюда</a>.</p>""",
        head=f'<meta http-equiv="refresh" content="0;url={url}">',
    )


def _message(text: str, status: int) -> Response:
    return _page(f"<h1>Подключение ИИ к базе 1С</h1><p>{escape(text)}</p>", status)


def _page(body: str, status: int = 200, head: str = "") -> Response:
    nonce = secrets.token_urlsafe(16)
    return HTMLResponse(
        f"""<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>Подключение ИИ к базе 1С</title>{head}<style nonce="{nonce}">{STYLE}</style></head>
<body><main>{body}</main></body></html>""",
        status_code=status,
        headers={
            "Content-Security-Policy": f"default-src 'none'; style-src 'nonce-{nonce}'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'none'",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "same-origin",
            "Cache-Control": "no-store",
        },
    )
