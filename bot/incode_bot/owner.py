"""Бот владельца: один человек, несколько баз, на вопросы отвечает локальный Claude Code по подписке.

Правила:
- отвечает только номерам Telegram из настроек, остальные получают отказ, до 1С и Claude их сообщения не доходят;
- базу выбирает код, Claude видит инструменты только выбранной базы, имя базы бот сам пишет в каждом ответе;
- вопросы идут строго по одному, повтор того же вопроса во время работы не запускается второй раз;
- принятый вопрос записан на диск до начала работы: после сбоя или перезагрузки он не теряется;
- в журнале каждый вопрос, вызов 1С и ответ, связаны номером вопроса.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable, Coroutine
from datetime import date, datetime
from typing import Any

from incode_mcp.assistant import RULES
from incode_mcp.audit import AuditLog
from incode_mcp.core import Caller, Core, ToolError
from incode_mcp.limits import RateLimiter

from .bases import Base, Bases
from .bridge import QuestionTools, open_bridge
from .chat import (
    EXTRA_RULES, HELP_BUTTON, MAX_QUESTION, REPORT_LIMIT, REPORTS, TableShelf, Typing,
    explain, period_title, poll_updates, report_keyboard, send_result,
)
from .claude_code import ClaudeCode, ClaudeError, Reply
from .state import State
from .telegram_api import TelegramApi, TelegramError

log = logging.getLogger("incode_bot")

ENTRY = "telegram-owner"
BASE_IDLE = SESSION_IDLE = 1800.0  # после получаса тишины базу называют заново, разговор начинается с начала
SESSION_QUESTIONS = 30
STALE = 600.0  # сообщение старше десяти минут само не выполняется: пока компьютер спал, вопрос мог устареть
MAX_WAITING = 4  # вместе с тем, что в работе
MAX_ATTEMPTS = 2  # вопрос, на котором бот упал дважды, больше сам не повторяется
REFUSAL_PAUSE = 600.0
REFUSALS_PER_HOUR = 20
LOGIN_WARNING = 7  # за сколько дней предупреждать об окончании входа Claude
SEND_PAUSES = (2, 5, 10, 20, 40, 60, 60, 120, 120, 120)
CHANGE_BASE = "Сменить базу"
KEEPS_SESSION = {"not_authorized", "limit", "no_internet", "no_claude", "billing", "api_key", "extra_usage"}

COMMANDS = [
    ("base", "Выбрать базу"), ("new", "Начать разговор заново"), ("stop", "Остановить вопрос"),
    ("repeat", "Повторить последний вопрос"), ("status", "Состояние бота, Claude и баз"), ("help", "Что умеет бот"),
]


class Outbox:
    """Всё, что уходит человеку по одному вопросу: имя базы сверху, повтор при обрыве связи, копия для журнала."""

    def __init__(self, api: TelegramApi, base: str = "", sleep: Callable[[float], Coroutine[Any, Any, None]] = asyncio.sleep) -> None:
        self._api = api
        self._base = base
        self._sleep = sleep
        self.texts: list[str] = []
        self.files: list[str] = []

    async def typing(self, chat: int, action: str = "typing") -> None:
        await self._api.typing(chat, action)

    async def send_text(self, chat: int, text: str, keyboard: list[list[str]] | None = None) -> None:
        self.texts.append(text)
        await self._deliver(lambda: self._api.send_text(chat, self._with_base(text), keyboard))

    async def send_file(self, chat: int, name: str, content: bytes, caption: str) -> None:
        name = f"{self._base} - {name}" if self._base else name
        self.files.append(name)
        self.texts.append(caption)
        await self._deliver(lambda: self._api.send_file(chat, name, content, self._with_base(caption)))

    def _with_base(self, text: str) -> str:
        return f"База: {self._base}\n\n{text}" if self._base else text

    async def _deliver(self, send: Callable[[], Coroutine[Any, Any, None]]) -> None:
        """Нет интернета: ответ уже получен, поэтому ждём связи и отправляем, а не теряем его."""
        for pause in (*SEND_PAUSES, None):
            try:
                return await send()
            except TelegramError as exc:
                if pause is None or (exc.status and exc.status < 500):
                    raise
                log.warning("%s. Ответ отправлю через %s с", exc, pause)
                await self._sleep(pause)


class OwnerBot:
    def __init__(
        self,
        owner_ids: frozenset[int],
        api: TelegramApi,
        bases: Bases,
        cores: dict[str, Core],
        claude: ClaudeCode,
        audit: AuditLog,
        state: State,
        model: str = "sonnet",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._owners = owner_ids
        self._api = api
        self._bases = bases
        self._cores = cores
        self._claude = claude
        self._audit = audit
        self._state = state
        self._model = model
        self._clock = clock
        self._started = clock()
        self._shelves: dict[str, TableShelf] = {}
        self._refused: dict[int, float] = {}
        self._refusals = RateLimiter(REFUSALS_PER_HOUR, clock, 3600.0)
        self._tasks: set[asyncio.Task[None]] = set()
        self._wake = asyncio.Event()
        self._current: asyncio.Task[None] | None = None
        self._stopped_by_user = False
        self._stale: list[str] = []
        self._left = list(state.waiting)  # осталось от прошлого запуска, новые сообщения сюда не попадут

    # --- приём сообщений: быстро, без обращений к 1С и Claude

    async def run(self) -> None:
        both = {asyncio.create_task(self._work()), asyncio.create_task(self._receive())}
        try:
            # Остановилось одно из двух: бот завершается целиком, Планировщик запустит его снова.
            done, _ = await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        finally:
            for task in both:
                task.cancel()
            await asyncio.gather(*both, *self._tasks, return_exceptions=True)

    async def _receive(self) -> None:
        async for update in poll_updates(self._api, self._state.offset):
            self.accept(update)

    def accept(self, update: dict[str, Any]) -> None:
        number = int(update["update_id"])
        if self._state.offset is not None and number < self._state.offset:
            return  # Telegram прислал то же сообщение второй раз
        self._state.offset = number + 1
        try:
            self._accept(update.get("message") or {}, number)
        except Exception as exc:  # noqa: BLE001
            log.error("Сбой при приёме сообщения: %s", type(exc).__name__)
        self._state.save()

    def _accept(self, message: dict[str, Any], number: int) -> None:
        chat, sender, text = message.get("chat") or {}, message.get("from") or {}, message.get("text")
        person = sender.get("id")
        if chat.get("type") != "private" or sender.get("is_bot") or not isinstance(person, int) or chat.get("id") != person:
            return
        if person not in self._owners:
            self._refuse(person)
            return
        if not isinstance(text, str) or not text.strip():
            self._say(person, "Понимаю только текст. Напишите вопрос или нажмите кнопку.")
            return
        text = text.strip()
        self._audit.event(ENTRY, "message", telegram_id=person, number=number, text=text[:MAX_QUESTION])
        command = _command(text)
        sent = message.get("date")
        if isinstance(sent, int) and sent > 0 and self._clock() - sent > STALE:
            self._note_stale(person, text, bool(command))
            return
        if command == "/stop":
            self._stop(person)
        elif command == "/status":
            self._spawn(self._status(person))
        elif command in ("/start", "/help") or text.lower() == HELP_BUTTON.lower():
            self._spawn(self._help(person))
        elif command == "/repeat":
            if self._state.last_question:
                self._enqueue(person, self._state.last_question, number)
            else:
                self._say(person, "Повторять нечего: вопросов ещё не было.")
        elif len(text) > MAX_QUESTION:
            self._say(person, f"Слишком длинный вопрос: нужно до {MAX_QUESTION} знаков.")
        else:
            self._enqueue(person, text, number)

    def _enqueue(self, chat: int, text: str, number: int) -> None:
        waiting = self._state.waiting
        if any(item["chat"] == chat and _same(item["text"], text) for item in waiting):
            self._say(chat, "Этот вопрос уже в работе. Остановить: /stop")
            return
        if len(waiting) >= MAX_WAITING:
            self._say(chat, f"В работе и в очереди уже {len(waiting)}. Этот вопрос не принят: дождитесь ответа или отправьте /stop")
            return
        waiting.append({"number": number, "chat": chat, "text": text, "at": self._clock(), "attempts": 0})
        if len(waiting) > 1:
            self._say(chat, "Принял. Отвечу после предыдущего вопроса.")
        self._wake.set()

    def _refuse(self, person: int) -> None:
        now = self._clock()
        if self._refused.get(person, 0.0) > now:
            return
        if len(self._refused) > 10_000:
            self._refused.clear()
        self._refused[person] = now + REFUSAL_PAUSE
        if self._refusals.acquire("all"):
            return  # много разных чужих номеров подряд: похоже на атаку, не отвечаем
        self._audit.event(ENTRY, "denied", telegram_id=person)
        self._say(person, "Доступ закрыт. Бот отвечает только своему владельцу.")

    def _note_stale(self, chat: int, text: str, is_command: bool) -> None:
        if not is_command:
            self._state.last_question = text
        self._stale.append(text)
        if len(self._stale) == 1:
            self._spawn(self._tell_stale(chat))

    async def _tell_stale(self, chat: int) -> None:
        await asyncio.sleep(1)  # старые сообщения приходят пачкой, ответ на неё один
        count, self._stale = len(self._stale), []
        text = f"Компьютер был выключен или без связи. Сообщений за это время: {count}, сам я их не выполняю."
        if self._state.last_question:
            text += f"\n\nПоследний вопрос: «{_short(self._state.last_question)}». Ответить на него: /repeat"
        await Outbox(self._api).send_text(chat, text)

    def _stop(self, chat: int) -> None:
        count = len(self._state.waiting)
        self._state.waiting.clear()
        self._state.pending = ""
        if self._current is not None and not self._current.done():
            self._stopped_by_user = True
            self._current.cancel()
        self._say(chat, "Остановлено." if count else "Сейчас ничего не выполняется.")

    def _say(self, chat: int, text: str) -> None:
        self._spawn(Outbox(self._api).send_text(chat, text))

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(_quiet(work))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # --- работа с вопросами: строго по одному

    async def _work(self) -> None:
        self._recover()
        while True:
            while self._state.waiting:
                item = self._state.waiting[0]
                item["attempts"] = int(item.get("attempts") or 0) + 1
                self._state.save()
                self._stopped_by_user = False
                self._current = asyncio.create_task(self._process(item))
                try:
                    await self._current
                except asyncio.CancelledError:
                    if not self._stopped_by_user:
                        raise  # останавливают сам бот: вопрос остаётся в файле состояния до следующего запуска
                if item in self._state.waiting:
                    self._state.waiting.remove(item)
                self._state.save()
            self._wake.clear()
            await self._wake.wait()

    def _recover(self) -> None:
        """После сбоя или перезагрузки: свежий вопрос выполняется сам, о старом человек узнаёт."""
        now, left, fresh = self._clock(), self._left, []
        new = [item for item in self._state.waiting if item not in left]
        for item in left:
            if not (isinstance(item, dict) and isinstance(item.get("text"), str) and item.get("chat") in self._owners):
                continue
            if now - float(item.get("at") or 0) <= STALE and int(item.get("attempts") or 0) < MAX_ATTEMPTS:
                fresh.append(item)
                self._say(item["chat"], f"Бот перезапустился, продолжаю отвечать на вопрос: «{_short(item['text'])}».")
            else:
                self._state.last_question = item["text"]
                self._say(item["chat"], f"Бот перезапустился, вопрос остался без ответа: «{_short(item['text'])}». Повторить: /repeat")
        if left:
            self._audit.event(ENTRY, "recovered", continued=len(fresh), dropped=len(left) - len(fresh))
        self._state.waiting, self._left = fresh + new, []
        self._state.save()

    async def _process(self, item: dict[str, Any]) -> None:
        chat, text = item["chat"], item["text"]
        question = f"{datetime.fromtimestamp(self._clock()):%Y%m%d-%H%M%S}-{item['number']}"
        try:
            chosen = await self._choose_base(chat, text)
            if chosen is None:
                return
            base, text = chosen
            await self._answer(chat, base, text, question)
        except TelegramError as exc:
            log.error("Ответ не доставлен: %s", exc)
            self._audit.event(ENTRY, "not_delivered", question=question, error=str(exc.status))
        except Exception as exc:  # noqa: BLE001
            # Текст исключения может содержать данные базы, поэтому в журнал идёт только его вид.
            log.error("Сбой при ответе на вопрос: %s", type(exc).__name__)
            self._audit.event(ENTRY, "answer", question=question, error="internal_error")
            await _quiet(Outbox(self._api).send_text(chat, "Внутренняя ошибка бота, ответа не будет. Повторить: /repeat"))

    # --- выбор базы

    async def _choose_base(self, chat: int, text: str) -> tuple[Base, str] | None:
        """База и вопрос к ней. None: отвечать пока не на что, человеку уже написали."""
        out, state = Outbox(self._api), self._state
        command, _, argument = text.partition(" ")
        if _command(text) == "/base" or text.lower() == CHANGE_BASE.lower():
            picked = self._bases.choice(argument) if _command(text) and argument.strip() else self._bases.only
            if picked is None:
                note = f"Базы «{_short(argument, 40)}» нет в списке.\n\n" if _command(text) and argument.strip() else ""
                await out.send_text(chat, f"{note}Какую базу открыть?\n\n{self._bases.listing()}", self._base_keyboard())
                return None
            return await self._switched(chat, picked)
        picked = self._bases.choice(text)
        if picked is not None and (state.pending or not text.isdigit()):
            return await self._switched(chat, picked)
        said = self._bases.mention(text)
        if said.unknown:
            await out.send_text(chat, f"Базы «{_short(said.unknown, 40)}» нет в списке. Доступны:\n\n{self._bases.listing()}", self._base_keyboard())
            return None
        if len(said.bases) > 1:
            names = ", ".join(base.name for base in said.bases)
            await out.send_text(chat, f"В вопросе несколько баз: {names}. Чтобы данные не смешались, отвечаю по одной. Спросите отдельно по каждой.")
            return None
        if said.bases:
            if said.only_switch:
                return await self._switched(chat, said.bases[0])
            self._select(said.bases[0])
            return said.bases[0], text
        base = self._current_base()
        if base is None:
            if _command(text) == "/new":
                state.sessions.clear()
                await out.send_text(chat, "Начнём заново. О чём рассказать?")
                return None
            state.pending = text
            state.save()
            await out.send_text(chat, f"По какой базе ответить?\n\n{self._bases.listing()}", self._base_keyboard())
            return None
        self._select(base)
        return base, text

    async def _switched(self, chat: int, base: Base) -> tuple[Base, str] | None:
        waiting_text, self._state.pending = self._state.pending, ""
        self._select(base)
        available = await self._reports(base)
        text = "База выбрана." if waiting_text else "База выбрана. О чём рассказать?"
        await Outbox(self._api, base.name).send_text(chat, text, self._keyboard(available))
        return (base, waiting_text) if waiting_text else None

    def _current_base(self) -> Base | None:
        if self._bases.only is not None:
            return self._bases.only
        if self._clock() - self._state.base_at > BASE_IDLE:
            return None
        return self._bases.by_name(self._state.base)

    def _select(self, base: Base) -> None:
        if self._state.base != base.name:
            self._audit.event(ENTRY, "base", base=base.name)
        self._state.base, self._state.base_at, self._state.pending = base.name, self._clock(), ""
        self._state.save()

    def _base_keyboard(self) -> list[list[str]]:
        return [[base.label] for base in self._bases]

    def _keyboard(self, available: list[tuple[str, str, str]]) -> list[list[str]]:
        return report_keyboard(available, *([CHANGE_BASE] if len(self._bases) > 1 else []))

    # --- ответ

    async def _answer(self, chat: int, base: Base, text: str, question: str) -> None:
        out, started = Outbox(self._api, base.name), self._clock()
        if _command(text) == "/new":
            self._state.sessions.pop(base.name, None)
            await out.send_text(chat, "Начнём заново. О чём рассказать?")
            return
        report = next((name for name, (command, label, _) in REPORTS.items()
                       if _command(text) == "/" + command or text.lower() == label.lower()), None)
        if report is None and _command(text):
            await out.send_text(chat, "Такой команды нет. Список команд: /help")
            return
        self._state.last_question = text
        self._audit.event(ENTRY, "question", question=question, base=base.name, telegram_id=chat, text=text)
        details: dict[str, Any] = {"by": "report" if report else "claude"}
        error: str | None = "interrupted"
        try:
            if report:
                await self._report(chat, base, report, question, out)
            else:
                await self._ask_claude(chat, base, text, question, out, details)
            error = None
        except ToolError as exc:
            error = exc.code
            await out.send_text(chat, explain(exc))
        except ClaudeError as exc:
            error = exc.code
            await out.send_text(chat, exc.message)
        finally:
            self._audit.event(
                ENTRY, "answer", question=question, base=base.name, telegram_id=chat, text="\n\n".join(out.texts), files=out.files,
                duration_ms=int((self._clock() - started) * 1000), error=error, **details,
            )

    async def _report(self, chat: int, base: Base, name: str, question: str, out: Outbox) -> None:
        """Кнопка отчёта: Claude не участвует, поэтому работает и без входа, и при исчерпанном лимите."""
        caller = Caller(entry=ENTRY, client="telegram-bot", no_model=True, base=base.name, question=question)
        async with Typing(out, chat):  # type: ignore[arg-type]
            result = await self._cores[base.name].call_tool("report", {"report": name, "limit": REPORT_LIMIT}, caller)
            await send_result(out, chat, period_title(result), result, base.name)  # type: ignore[arg-type]

    async def _ask_claude(self, chat: int, base: Base, text: str, question: str, out: Outbox, details: dict[str, Any]) -> None:
        saved = self._state.sessions.get(base.name) or {}
        now = self._clock()
        alive = bool(saved.get("id")) and now - saved.get("at", 0) <= SESSION_IDLE and saved.get("questions", 0) < SESSION_QUESTIONS
        shelf = self._shelves.get(base.name) if alive else None
        if shelf is None:
            shelf = self._shelves[base.name] = TableShelf(int(saved.get("table") or 0))
        caller = Caller(
            entry=ENTRY, client="claude-code", model=self._model, provider="anthropic", base=base.name, question=question,
        )
        tools = QuestionTools(
            self._cores[base.name], caller, shelf,
            lambda arguments: shelf.send(out, chat, arguments, base.name),  # type: ignore[arg-type]
        )
        prompt = f"Сегодня {date.fromtimestamp(now).isoformat()}. База: {base.name}.\n\n{text}"
        try:
            async with Typing(out, chat), open_bridge(tools, f"baza_{base.number}") as bridge:  # type: ignore[arg-type]
                try:
                    reply = await self._claude.ask(prompt, _rules(base), bridge, str(saved["id"]) if alive else "")
                except ClaudeError as exc:
                    if exc.code != "session_lost":
                        raise
                    alive = False
                    reply = await self._claude.ask(prompt, _rules(base), bridge)
        except BaseException as exc:
            if not (isinstance(exc, ClaudeError) and exc.code in KEEPS_SESSION):
                # Разговор мог оборваться на середине: следующий вопрос начнёт новый.
                self._state.sessions.pop(base.name, None)
            raise
        finally:
            details["tools"] = tools.called
        self._state.sessions[base.name] = {
            "id": reply.session, "at": self._clock(), "questions": (saved.get("questions", 0) if alive else 0) + 1, "table": shelf.last,
        }
        self._state.limits = {**reply.limits, "at": self._clock()} if reply.limits else self._state.limits
        details.update(model=self._model, session=reply.session, turns=reply.turns, api_key_source=reply.key_source, limits=reply.limits)
        await out.send_text(chat, _plain_text(reply.text) + self._login_warning(reply))

    def _login_warning(self, reply: Reply) -> str:
        """Раз в день за неделю до конца входа: продлить его может только сам владелец."""
        end = _moment(reply.login_until)
        today = date.fromtimestamp(self._clock())
        if end is None or (end.date() - today).days > LOGIN_WARNING or self._state.login_warned == today.isoformat():
            return ""
        self._state.login_warned = today.isoformat()
        return f"\n\nВход Claude Code на компьютере действует до {end:%d.%m.%Y}. Продлить: VS Code, команда /login."

    # --- справка и состояние

    async def _reports(self, base: Base) -> list[tuple[str, str, str]]:
        try:
            profile = await self._cores[base.name].profile(Caller(entry=ENTRY, client="telegram-bot", no_model=True, base=base.name))
        except ToolError:
            return []  # нет связи с 1С: кнопок отчётов не будет, остальное работает
        return [REPORTS[name] for name in REPORTS if name in profile.reports]

    async def _help(self, chat: int) -> None:
        base = self._current_base()
        available = await self._reports(base) if base else []
        lines = ["Я отвечаю по данным 1С. Только чтение: изменить что-либо в базе я не могу.", "", "Базы:", self._bases.listing(), ""]
        lines += [f"/{command} - {text}" for command, _, text in available]
        lines += [f"/{command} - {text}" for command, text in COMMANDS]
        lines += ["", "Или спросите своими словами. Базу можно назвать прямо в вопросе: «в базе 1 покажи долги покупателей»."]
        await Outbox(self._api, base.name if base else "").send_text(chat, "\n".join(lines), self._keyboard(available) if base else self._base_keyboard())

    async def _status(self, chat: int) -> None:
        claude, *bases = await asyncio.gather(self._claude_status(), *(self._base_status(base) for base in self._bases))
        waiting = self._state.waiting
        current = self._current_base()
        lines = [
            f"Бот работает с {datetime.fromtimestamp(self._started):%d.%m.%Y %H:%M}.",
            f"В работе: «{_short(waiting[0]['text'])}», в очереди ещё {len(waiting) - 1}." if waiting else "Вопросов в работе нет.",
            f"Выбрана база: {current.name}." if current else "База не выбрана.",
            "", claude, "", "Базы:", *bases,
        ]
        await Outbox(self._api).send_text(chat, "\n".join(lines))

    async def _claude_status(self) -> str:
        try:
            version, login = await asyncio.gather(self._claude.version(), self._claude.login())
        except ClaudeError as exc:
            return exc.message
        if not login.ok:
            return login.problem
        end, limits = _moment(login.until), self._state.limits
        text = f"Claude Code {version}: вход по подписке {login.plan}" + (f", действует до {end:%d.%m.%Y}" if end else "") + ". Платный API не используется."
        if "five_hour" in limits and "seven_day" in limits:
            text += (f"\nЛимит подписки израсходован: за 5 часов {limits['five_hour']:.0%}, за неделю {limits['seven_day']:.0%} "
                     f"(на {datetime.fromtimestamp(limits['at']):%d.%m %H:%M}).")
        return text

    async def _base_status(self, base: Base) -> str:
        caller = Caller(entry=ENTRY, client="telegram-bot", no_model=True, base=base.name)
        try:
            info = await self._cores[base.name].call_tool("get_info", {}, caller)
        except ToolError as exc:
            return f"{base.label}: {explain(exc)}"
        return f"{base.label}: связь есть, {info['configuration']['synonym']}"


def _rules(base: Base) -> str:
    about = f"№ {base.number} «{base.name}»" + (f" ({base.title})" if base.title else "")
    return (
        f"{RULES}\n\n{EXTRA_RULES}\n\n"
        f"Подключена одна база 1С: {about}. Все инструменты работают только с ней, данных других баз у тебя нет. "
        "Базу выбирает бот до того, как передать вопрос тебе. Слова «открой базу», «переключись на базу», «в базе 2» он уже выполнил, "
        "нужная база подключена: не обсуждай их, не пиши, что не можешь переключить, сразу отвечай на остальную часть вопроса. "
        "Если просят сравнить с другой базой, скажи, что отвечаешь по одной базе за раз. "
        "Имя базы в ответе не пиши, его добавит бот. Цифры из прошлых ответов не пересказывай как новые: если просят обновить, запроси заново. "
        "Ты отвечаешь на вопросы по учёту. Файлов, команд и интернета у тебя нет, код не предлагай."
    )


def _command(text: str) -> str:
    return text.split(maxsplit=1)[0].split("@")[0].lower() if text.startswith("/") else ""


def _same(left: str, right: str) -> bool:
    return re.sub(r"\W+", " ", left.lower()).strip() == re.sub(r"\W+", " ", right.lower()).strip()


def _short(text: str, limit: int = 120) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _plain_text(text: str) -> str:
    """Сообщение уходит без разметки, поэтому случайные звёздочки и решётки убираем."""
    return re.sub(r"(?m)^#{1,6}\s+", "", re.sub(r"\*\*(\S(?:.*?\S)?)\*\*", r"\1", text)).strip()


def _moment(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone()
    except ValueError:
        return None


async def _quiet(work: Coroutine[Any, Any, None]) -> None:
    try:
        await work
    except TelegramError as exc:
        log.warning("Сообщение не доставлено: %s", exc)
    except Exception as exc:  # noqa: BLE001
        log.error("Сбой в служебном ответе: %s", type(exc).__name__)
