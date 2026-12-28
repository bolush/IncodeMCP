"""Запуск локального Claude Code по подписке владельца: один процесс на вопрос, команда claude -p.

Правила:
- платного API здесь нет и запасным вариантом он не бывает: ключи в процесс не передаются, вход проверяется до вопроса,
  источник входа ещё раз сверяется по первому же событию процесса, при любом расхождении процесс останавливается;
- у Claude нет файлов, команд и интернета, только перечисленные инструменты одной базы;
- вопрос идёт через стандартный ввод, ключ моста через переменную окружения: в списке процессов их не видно.
Описание режима: https://code.claude.com/docs/en/headless
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("incode_bot")

# Что процессу Claude нужно от Windows. Остальное, в том числе любые ключи API, до него не доходит.
KEPT_VARIABLES = frozenset(
    "SYSTEMROOT SYSTEMDRIVE WINDIR PATH PATHEXT COMSPEC USERPROFILE HOMEDRIVE HOMEPATH HOME APPDATA LOCALAPPDATA PROGRAMDATA "
    "TEMP TMP USERNAME USERDOMAIN COMPUTERNAME NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE OS LANG "
    "HTTPS_PROXY HTTP_PROXY NO_PROXY NODE_EXTRA_CA_CERTS".split()
)
SUBSCRIPTION_LOGINS = ("claude.ai", "oauth_token")
BRIDGE_TOKEN = "IMCP_BRIDGE_TOKEN"
MAX_TURNS = 16
MAX_LINE = 16 * 1024 * 1024
_HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

NOT_AUTHORIZED = (
    "Claude Code на компьютере не авторизован, ответить не могу. Откройте VS Code на этом компьютере и войдите: команда /login, "
    "вариант с подпиской Claude. На платный API бот не переключается. Кнопки отчётов работают."
)


class ClaudeError(Exception):
    """Claude не ответил. message можно показывать владельцу."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Login:
    ok: bool
    plan: str = ""
    until: str = ""  # когда вход закончится, ISO 8601
    problem: str = ""


@dataclass(frozen=True)
class Bridge:
    """Куда Claude ходит за данными на время одного вопроса."""

    server: str
    url: str
    token: str = field(repr=False)
    tools: tuple[str, ...]


@dataclass
class Reply:
    text: str = ""
    session: str = ""
    key_source: str = ""
    turns: int = 0
    login_until: str = ""
    limits: dict[str, Any] = field(default_factory=dict)


def find_claude(configured: str = "", home: Path | None = None) -> Path | None:
    """Где лежит claude. Путь внутри расширения VS Code меняется при каждом обновлении, поэтому ищем заново."""
    if configured:
        return Path(configured) if Path(configured).is_file() else None
    home = home or Path.home()
    name = "claude.exe" if os.name == "nt" else "claude"
    installed = home / ".local" / "bin" / name
    if installed.is_file():
        return installed
    found = [
        (tuple(int(part) for part in match.group(1).split(".")), path)
        for path in home.glob(f".vscode*/extensions/anthropic.claude-code-*/resources/native-binary/{name}")
        if (match := re.search(r"anthropic\.claude-code-(\d+(?:\.\d+)+)", str(path)))
    ]
    if found:
        return max(found)[1]
    on_path = shutil.which("claude")
    return Path(on_path) if on_path else None


class ClaudeCode:
    def __init__(
        self,
        folder: Path,
        model: str = "sonnet",
        timeout: float = 240.0,
        exe: str = "",
        config_dir: str = "",
        environ: Mapping[str, str] | None = None,
        command: list[str] | None = None,
    ) -> None:
        """folder: пустая папка вне проекта, чтобы Claude не подхватил чужие файлы. command: замена claude в тестах."""
        self._folder = folder
        self._model = model
        self._timeout = timeout
        self._exe = exe
        self._config_dir = config_dir
        self._environ = os.environ if environ is None else environ
        self._command = command

    def environment(self, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        env = {name: value for name, value in self._environ.items() if name.upper() in KEPT_VARIABLES}
        env.update(
            CLAUDE_CODE_DISABLE_AUTO_MEMORY="1",
            CLAUDE_CODE_DISABLE_CLAUDE_MDS="1",
            CLAUDE_CODE_MAX_RETRIES="3",
            DISABLE_AUTOUPDATER="1",
            ENABLE_TOOL_SEARCH="false",
        )
        if self._config_dir:
            env["CLAUDE_CONFIG_DIR"] = self._config_dir
        env.update(extra or {})
        return env

    async def version(self) -> str:
        _, out = await self._short("--version")
        return out.strip().split(" ")[0]

    async def login(self) -> Login:
        """Кто вошёл в Claude Code. Запроса к модели здесь нет, лимит подписки не расходуется."""
        _, out = await self._short("auth", "status")
        try:
            status = json.loads(out)
        except ValueError:
            raise ClaudeError("claude_broken", "Claude Code не сообщил, кто вошёл. Обновите его и повторите.") from None
        if not status.get("loggedIn"):
            return Login(False, problem=NOT_AUTHORIZED)
        if status.get("authMethod") not in SUBSCRIPTION_LOGINS or status.get("apiProvider") != "firstParty":
            return Login(False, problem=(
                "Claude Code на компьютере вошёл не по подписке, а через платный API или другого поставщика. Вопрос не отправлен. "
                "Войдите по подписке: VS Code, команда /login."
            ))
        return Login(True, str(status.get("subscriptionType") or ""), str(status.get("loginExpiresAt") or ""))

    async def ask(self, question: str, rules: str, bridge: Bridge, session: str = "", on_step: Callable[[str], None] | None = None) -> Reply:
        """Один вопрос. session: продолжить прошлый разговор."""
        login = await self.login()
        if not login.ok:
            raise ClaudeError("not_authorized", login.problem)
        config = {"mcpServers": {bridge.server: {
            "type": "http", "url": bridge.url, "headers": {"Authorization": "Bearer ${" + BRIDGE_TOKEN + "}"},
        }}}
        arguments = [
            "-p", "--model", self._model,
            "--setting-sources", "",
            "--strict-mcp-config", "--mcp-config", json.dumps(config),
            "--tools", "", "--permission-mode", "dontAsk",
            "--allowedTools", ",".join(f"mcp__{bridge.server}__{tool}" for tool in bridge.tools),
            "--max-turns", str(MAX_TURNS),
            "--output-format", "stream-json", "--verbose",
            "--append-system-prompt", rules,
        ]
        if session:
            arguments += ["--resume", session]
        process = await self._start(arguments, {BRIDGE_TOKEN: bridge.token}, stdin=asyncio.subprocess.PIPE)
        try:
            return await asyncio.wait_for(self._conversation(process, question, bridge, on_step), self._timeout)
        except asyncio.TimeoutError:
            raise ClaudeError("timeout", f"Claude не уложился в {self._timeout:.0f} с. Спросите проще или за меньший период.") from None
        finally:
            await _stop(process)

    async def _conversation(
        self, process: asyncio.subprocess.Process, question: str, bridge: Bridge, on_step: Callable[[str], None] | None
    ) -> Reply:
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        errors = asyncio.create_task(process.stderr.read())
        reply, failure, result = Reply(login_until=""), "", None
        try:
            try:
                process.stdin.write(question.encode("utf-8"))
                await process.stdin.drain()
                process.stdin.close()
            except (BrokenPipeError, ConnectionResetError):
                pass  # процесс закончился раньше: причину скажет его вывод
            async for line in process.stdout:
                event = _event(line)
                kind = event.get("type")
                if kind == "system" and event.get("subtype") == "init":
                    _check_start(event, bridge)
                    reply.key_source, reply.session = str(event.get("apiKeySource")), str(event.get("session_id") or "")
                elif kind == "rate_limit_event":
                    reply.limits = _limits(event.get("rate_limit_info") or {})
                    if reply.limits.get("extra_usage"):
                        raise ClaudeError("extra_usage", "Лимит подписки исчерпан, Claude Code перешёл на платные кредиты. Вопрос остановлен.")
                elif kind == "assistant":
                    failure = str(event.get("error") or "") or failure
                    for block in (event.get("message") or {}).get("content") or []:
                        if on_step and isinstance(block, dict) and block.get("type") == "tool_use":
                            on_step(str(block.get("name")))
                elif kind == "result":
                    result = event
            await process.wait()
            stderr = (await errors).decode("utf-8", "replace")
        finally:
            errors.cancel()
        if result is None:
            log.error("Claude Code завершился без ответа, код %s", process.returncode)
            raise ClaudeError("claude_broken", f"Claude Code завершился без ответа, код {process.returncode}. Повторите вопрос.")
        if "No conversation found" in stderr:
            raise ClaudeError("session_lost", "Прошлый разговор не найден.")
        text = str(result.get("result") or "").strip()
        if result.get("is_error") or result.get("subtype") != "success":
            raise _explain(failure, str(result.get("subtype")), result.get("api_error_status"), text, reply.limits)
        if not text:
            raise ClaudeError("empty", "Claude вернул пустой ответ. Повторите вопрос другими словами.")
        reply.text, reply.turns = text, int(result.get("num_turns") or 0)
        reply.session = str(result.get("session_id") or reply.session)
        reply.login_until = str(result.get("credential_expires_at") or "")
        return reply

    async def _short(self, *arguments: str) -> tuple[int, str]:
        process = await self._start(list(arguments), {}, stdin=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(process.communicate(), 30)
        except asyncio.TimeoutError:
            raise ClaudeError("claude_broken", "Claude Code не отвечает. Проверьте, что он запускается в VS Code.") from None
        finally:
            await _stop(process)
        return process.returncode or 0, out.decode("utf-8", "replace")

    async def _start(self, arguments: list[str], extra: Mapping[str, str], stdin: int) -> asyncio.subprocess.Process:
        command = self._command
        if command is None:
            exe = await asyncio.to_thread(find_claude, self._exe)
            if exe is None:
                raise ClaudeError("no_claude", "На компьютере не найден Claude Code. Установите расширение Claude Code в VS Code и войдите.")
            command = [str(exe)]
        self._folder.mkdir(parents=True, exist_ok=True)
        try:
            return await asyncio.create_subprocess_exec(
                *command, *arguments, cwd=self._folder, env=self.environment(extra), stdin=stdin,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=MAX_LINE, creationflags=_HIDDEN,
            )
        except OSError as exc:
            log.error("Claude Code не запустился: %s", type(exc).__name__)
            raise ClaudeError("no_claude", "Claude Code не запустился. Возможно, он сейчас обновляется: повторите через минуту.") from None


async def _stop(process: asyncio.subprocess.Process) -> None:
    if process.returncode is None:
        try:
            process.kill()
        except ProcessLookupError:
            pass
        await process.wait()


def _event(line: bytes) -> dict[str, Any]:
    try:
        event = json.loads(line)
    except ValueError:
        return {}
    return event if isinstance(event, dict) else {}


def _check_start(event: Mapping[str, Any], bridge: Bridge) -> None:
    if event.get("apiKeySource") != "none":
        raise ClaudeError("api_key", "Claude Code собрался работать через ключ API, а не по подписке. Вопрос остановлен. Войдите: /login.")
    servers = {str(item.get("name")): item.get("status") for item in event.get("mcp_servers") or [] if isinstance(item, dict)}
    if servers != {bridge.server: "connected"}:
        log.error("Подключения MCP у Claude Code: %s", servers)
        raise ClaudeError("no_tools", "Claude не подключился к инструментам 1С. Повторите вопрос.")
    allowed = {f"mcp__{bridge.server}__{tool}" for tool in bridge.tools}
    if extra := set(event.get("tools") or []) - allowed:
        log.error("Лишние инструменты у Claude Code: %s", sorted(extra))
        raise ClaudeError("extra_tools", "У Claude оказались лишние инструменты, вопрос остановлен. Обратитесь к разработчику.")


def _limits(info: Mapping[str, Any]) -> dict[str, Any]:
    windows = info.get("unifiedWindows") or {}
    result: dict[str, Any] = {"status": info.get("status"), "resets_at": info.get("resetsAt"), "extra_usage": bool(info.get("isUsingOverage"))}
    for name in ("five_hour", "seven_day"):
        window = windows.get(name) or {}
        if isinstance(window.get("utilization"), (int, float)):
            result[name] = window["utilization"]
    return result


def _explain(failure: str, subtype: str, status: Any, text: str, limits: Mapping[str, Any]) -> ClaudeError:
    if failure == "authentication_failed" or status in (401, 403) or "/login" in text:
        return ClaudeError("not_authorized", NOT_AUTHORIZED)
    if failure == "rate_limit" or limits.get("status") == "rejected" or status == 429:
        moment = limits.get("resets_at")
        until = f" Обновится {datetime.fromtimestamp(moment):%d.%m в %H:%M}." if isinstance(moment, (int, float)) else ""
        return ClaudeError("limit", f"Лимит подписки Claude исчерпан.{until} Платный API не используется. Кнопки отчётов работают.")
    if failure == "billing_error":
        return ClaudeError("billing", "Claude сообщил о проблеме с оплатой подписки. Проверьте её на claude.ai.")
    if subtype == "error_max_turns":
        return ClaudeError("too_many_steps", "Не удалось найти ответ за разумное число шагов. Уточните вопрос.")
    if status is None and ("Connection" in text or "ECONN" in text or "ENOTFOUND" in text or "network" in text.lower()):
        return ClaudeError("no_internet", "Нет связи с Claude: проверьте интернет на компьютере и повторите вопрос.")
    log.error("Ошибка Claude Code: %s, %s, код %s", failure or "-", subtype, status)
    return ClaudeError("claude_failed", "Сервис Claude сейчас не ответил. Повторите через минуту. Кнопки отчётов работают.")
