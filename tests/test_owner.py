"""Бот владельца на имитации Telegram, 1С и Claude. Все люди, базы и данные вымышленные."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path

import httpx2
import pytest
from fake_claude import call_tool
from fake_onec import GOOD_PASSWORD, GOOD_USER, FakeOnec
from fake_telegram import TOKEN, FakeTelegram, update
from openpyxl import load_workbook

from incode_bot import owner, owner_cli
from incode_bot.bases import Base, Bases, load_bases
from incode_bot.claude_code import NOT_AUTHORIZED, ClaudeError, Login, Reply
from incode_bot.owner import OwnerBot, _plain_text
from incode_bot.settings import OwnerSettings
from incode_bot.state import InstanceLock, State
from incode_bot.telegram_api import TelegramApi

from incode_mcp.audit import AuditLog
from incode_mcp.config import ConfigError, Settings
from incode_mcp.core import Core
from incode_mcp.onec_client import OnecClient
from incode_mcp.profiles import Profiles

ME, STRANGER = 501, 666
NOW = 1_800_000_000.0


class Clock:
    now = NOW

    def __call__(self) -> float:
        return self.now


class FakeClaude:
    """Отвечает по сценарию. Шаг: текст, ошибка или функция, которая сама ходит в мост."""

    def __init__(self) -> None:
        self.steps: list = []
        self.asked: list[dict] = []
        self.running = self.most_running = 0
        self.gate: asyncio.Event | None = None
        self.until = "2099-01-01T00:00:00.000Z"
        self.signed_in = True

    async def version(self) -> str:
        return "9.9.9"

    async def login(self) -> Login:
        return Login(True, "max", self.until) if self.signed_in else Login(False, problem=NOT_AUTHORIZED)

    async def ask(self, question, rules, bridge, session="", on_step=None) -> Reply:
        self.asked.append({"question": question, "rules": rules, "server": bridge.server, "session": session})
        self.running += 1
        self.most_running = max(self.most_running, self.running)
        try:
            if self.gate is not None:
                await self.gate.wait()
            step = self.steps.pop(0) if self.steps else "Готово"
            if isinstance(step, Exception):
                raise step
            text = await step(lambda name, arguments: asyncio.to_thread(call_tool, bridge.url, bridge.token, name, arguments)) if callable(step) else step
            limits = {"status": "allowed", "five_hour": 0.09, "seven_day": 0.07}
            return Reply(text, session or f"s-{len(self.asked)}", "none", 2, self.until, limits)
        finally:
            self.running -= 1


class Stand:
    """Бот с одной или несколькими базами. У каждой базы своя имитация 1С."""

    def __init__(self, folder: Path, names: list[str]) -> None:
        self.folder, self.clock, self.claude, self.telegram = folder, Clock(), FakeClaude(), FakeTelegram()
        self.onec: dict[str, FakeOnec] = {}
        items = []
        for number, name in enumerate(names, 1):
            fake = self.onec[name] = FakeOnec()
            fake.info["configuration"]["version"] = "3.6.3.37"
            fake.rows = [[f"Клиент базы {name}", number * 100]]
            settings = Settings(onec_url=f"https://1c.test/{number}/hs/imcp", onec_user=GOOD_USER, onec_password=GOOD_PASSWORD)
            items.append(Base(number, name, "", (), settings))
        self.bases = Bases(items)
        self.bot: OwnerBot | None = None
        self._worker: asyncio.Task | None = None
        self._number = 0

    def start(self) -> None:
        audit = AuditLog(str(self.folder / "journal.jsonl"))
        cores = {base.name: Core(base.settings, OnecClient(base.settings, transport=self.onec[base.name].transport()), Profiles.load(None), audit)
                 for base in self.bases}
        api = TelegramApi(TOKEN, "https://telegram.test", transport=self.telegram.transport())
        self.state = State(self.folder / "state.json")
        self.bot = OwnerBot(frozenset({ME}), api, self.bases, cores, self.claude, audit, self.state, clock=self.clock)  # type: ignore[arg-type]
        self._worker = asyncio.create_task(self.bot._work())

    async def crash(self) -> None:
        """Как выключение питания: ничего не дописываем, остаётся только файл состояния."""
        assert self._worker is not None
        self._worker.cancel()
        await asyncio.gather(self._worker, return_exceptions=True)

    def send(self, text: str | None, sender: int = ME, **more) -> None:
        self._number += 1
        self.bot.accept(update(text, sender, self._number, **more))

    async def idle(self) -> None:
        for _ in range(2000):
            await asyncio.sleep(0.005)
            if self._worker.done():
                self._worker.result()
            if not self.state.waiting and not self.bot._tasks:
                return
        raise AssertionError("бот не закончил работу")

    async def say(self, *texts: str | None, **more) -> list[str]:
        """Отправить сообщения и вернуть новые ответы."""
        before = len(self.telegram.texts)
        for text in texts:
            self.send(text, **more)
        await self.idle()
        return self.telegram.texts[before:]

    def journal(self, event: str = "") -> list[dict]:
        path = self.folder / "journal.jsonl"
        lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
        return [line for line in lines if line.get("event") == event] if event else lines

    def buttons(self) -> list[str]:
        return [button["text"] for row in self.telegram.sent[-1]["reply_markup"]["keyboard"] for button in row]


@pytest.fixture
async def stand(tmp_path):
    made = Stand(tmp_path, ["TEST_NUR"])
    made.start()
    yield made
    await made.crash()


@pytest.fixture
async def three(tmp_path):
    made = Stand(tmp_path, ["TEST_NUR", "OKTAN", "M_OIL"])
    made.start()
    yield made
    await made.crash()


# --- доступ


async def test_stranger_is_refused(stand):
    assert await stand.say("Покажи долги", "/status", "/start", sender=STRANGER) == ["Доступ закрыт. Бот отвечает только своему владельцу."]
    assert stand.claude.asked == [] and stand.onec["TEST_NUR"].requests == []
    assert [record["telegram_id"] for record in stand.journal("denied")] == [STRANGER]
    assert "Покажи долги" not in (stand.folder / "journal.jsonl").read_text(encoding="utf-8")


async def test_flood_of_strangers_is_not_answered(stand):
    for person in range(1000, 1060):
        stand.send("привет", sender=person)
    await stand.idle()
    assert len(stand.telegram.sent) == owner.REFUSALS_PER_HOUR


async def test_silent_in_groups_and_for_forged_chat(stand):
    assert await stand.say("Остатки", chat=-100500, chat_type="group") == []
    assert await stand.say("Остатки", chat=777) == []
    assert stand.onec["TEST_NUR"].requests == []


# --- вопрос и ответ


async def test_question_goes_to_claude_and_1c(stand):
    async def step(tool):
        return "Нашёл: " + json.loads(await tool("find", {"text": "вымышленный"}))["items"][0]["title"]

    stand.claude.steps = [step]
    assert await stand.say("Найди контрагента") == ["База: TEST_NUR\n\nНашёл: Вымышленный контрагент"]
    asked = stand.claude.asked[0]
    assert asked["question"].endswith("\n\nНайди контрагента") and "2027-01-15" in asked["question"]
    assert "№ 1 «TEST_NUR»" in asked["rules"] and "уже выполнил" in asked["rules"] and asked["server"] == "baza_1"

    question, call, answer = stand.journal()[-3:]
    assert question["event"] == "question" and question["text"] == "Найди контрагента"
    assert call["tool"] == "find" and (call["provider"], call["client"]) == ("anthropic", "claude-code")
    assert answer["event"] == "answer" and answer["error"] is None and "Вымышленный" in answer["text"]
    assert answer["api_key_source"] == "none" and answer["tools"] == ["find"]
    assert len({question["question"], call["question"], answer["question"]}) == 1
    assert {question["base"], call["base"], answer["base"]} == {"TEST_NUR"}


async def test_report_button_works_without_claude(stand):
    stand.claude.signed_in = False
    stand.onec["TEST_NUR"].columns = ["Контрагент", "Сумма"]
    text, = await stand.say("Нам должны")
    assert text.startswith("База: TEST_NUR\n\n") and stand.claude.asked == []
    assert stand.journal("answer")[-1]["by"] == "report"


async def test_big_table_is_a_file_with_base_name(stand):
    stand.onec["TEST_NUR"].rows = [[f"Клиент {number}", number] for number in range(1, 121)]
    seen = {}

    async def step(tool):
        seen.update(json.loads(await tool("run_query", {"query": "ВЫБРАТЬ 1"})))
        return "Отправил" if "sent" in await tool("send_table", {"table": seen["table"], "title": "Долги 01.01.2026–31.01.2026"}) else "Нет"

    stand.claude.steps = [step]
    await stand.say("Покажи все долги")
    assert len(seen["rows"]) == 50 and seen["truncated"] is True and seen["table_rows"] == 120
    file = stand.telegram.sent[-2]
    assert file["file_name"] == "TEST_NUR - Долги 01.01.2026-31.01.2026.xlsx" and file["caption"].startswith("База: TEST_NUR")
    sheet = load_workbook(io.BytesIO(file["file"])).active
    assert sheet["A1"].value == "TEST_NUR. Долги 01.01.2026–31.01.2026" and sheet.max_row >= 123
    assert stand.journal("answer")[-1]["files"] == [file["file_name"]]


async def test_conversation_is_continued_and_restarted(stand):
    await stand.say("Раз")
    await stand.say("Два")
    stand.clock.now += owner.SESSION_IDLE + 1
    await stand.say("Три")
    await stand.say("/new")
    await stand.say("Четыре")
    assert [item["session"] for item in stand.claude.asked] == ["", "s-1", "", ""]


async def test_lost_conversation_starts_again(stand):
    await stand.say("Раз")
    stand.claude.steps = [ClaudeError("session_lost", ""), "Ответ"]
    assert await stand.say("Два") == ["База: TEST_NUR\n\nОтвет"]
    assert [item["session"] for item in stand.claude.asked] == ["", "s-1", ""]


@pytest.mark.parametrize("code", ["not_authorized", "limit", "no_internet", "timeout", "claude_broken"])
async def test_claude_refusal_reaches_owner(stand, code):
    await stand.say("Раз")
    stand.claude.steps = [ClaudeError(code, "Понятная причина")]
    assert await stand.say("Два") == ["База: TEST_NUR\n\nПонятная причина"]
    assert stand.journal("answer")[-1]["error"] == code
    await stand.say("Три")
    assert stand.claude.asked[-1]["session"] == ("s-1" if code in owner.KEEPS_SESSION else "")


async def test_no_connection_to_1c_is_explained(stand):
    stand.onec["TEST_NUR"].mode = "down"
    assert await stand.say("Нам должны") == ["База: TEST_NUR\n\nНет связи с 1С. Попробуйте позже."]


async def test_internal_failure_does_not_stop_bot(stand):
    stand.claude.steps = [RuntimeError("секретные данные"), "Ответ"]
    text, = await stand.say("Раз")
    assert "Внутренняя ошибка" in text and "секрет" not in text
    assert await stand.say("Два") == ["База: TEST_NUR\n\nОтвет"]


async def test_login_end_is_announced_once_a_day(stand):
    stand.claude.until = "2027-01-18T10:00:00.000Z"  # через три дня после NOW
    first = await stand.say("Раз")
    second = await stand.say("Два")
    assert "действует до 18.01.2027" in first[0] and "действует до" not in second[0]


def test_markup_is_removed():
    assert _plain_text("## Итог\n**Касса**: 5 * 3, a**b") == "Итог\nКасса: 5 * 3, a**b"


# --- выбор базы


async def test_base_is_asked_when_not_named(three):
    text, = await three.say("Покажи задолженность клиентов")
    assert text.startswith("По какой базе ответить?") and three.buttons() == ["1. TEST_NUR", "2. OKTAN", "3. M_OIL"]
    assert three.claude.asked == [] and all(not fake.requests for fake in three.onec.values())
    chosen, answer = await three.say("2. OKTAN")
    assert chosen == "База: OKTAN\n\nБаза выбрана." and answer == "База: OKTAN\n\nГотово"
    assert three.claude.asked[0]["question"].endswith("Покажи задолженность клиентов")


async def test_data_comes_only_from_chosen_base(three):
    async def step(tool):
        return json.loads(await tool("run_query", {"query": "ВЫБРАТЬ 1"}))["rows"][0][0]

    three.claude.steps = [step, step]
    assert await three.say("Переключись на базу 3 и покажи продажи за ноябрь") == ["База: M_OIL\n\nКлиент базы M_OIL"]
    assert not three.onec["TEST_NUR"].requests and not three.onec["OKTAN"].requests
    assert await three.say("Открой TEST_NUR и покажи поступления денежных средств за декабрь") == ["База: TEST_NUR\n\nКлиент базы TEST_NUR"]
    assert not three.onec["OKTAN"].requests
    assert [(item["server"], item["session"]) for item in three.claude.asked] == [("baza_3", ""), ("baza_1", "")]


async def test_each_base_has_its_own_conversation(three):
    await three.say("в базе 1 раз", "в базе 2 раз", "в базе 1 два", "три")
    assert [(item["server"], item["session"]) for item in three.claude.asked] == [("baza_1", ""), ("baza_2", ""), ("baza_1", "s-1"), ("baza_1", "s-1")]


async def test_choice_is_forgotten_after_silence(three):
    await three.say("в базе 2 покажи кассу")
    assert (await three.say("а долги?"))[0].startswith("База: OKTAN")
    three.clock.now += owner.BASE_IDLE + 1
    assert (await three.say("а остатки?"))[0].startswith("По какой базе ответить?")


@pytest.mark.parametrize("text, words", [
    ("сравни базу 1 и базу 2", "несколько баз: TEST_NUR, OKTAN"),
    ("открой базу 9 и покажи кассу", "Базы «9» нет в списке"),
    ("/base Ромашка", "Базы «Ромашка» нет в списке"),
])
async def test_unclear_base_is_not_guessed(three, text, words):
    assert words in (await three.say(text))[0]
    assert three.claude.asked == [] and all(not fake.requests for fake in three.onec.values())


async def test_switch_only(three):
    assert await three.say("Открой test nur") == ["База: TEST_NUR\n\nБаза выбрана. О чём рассказать?"]
    assert "Сменить базу" in three.buttons() and "Касса и банк" in three.buttons()
    assert (await three.say("Сменить базу"))[0].startswith("Какую базу открыть?")
    assert await three.say("3. M_OIL") == ["База: M_OIL\n\nБаза выбрана. О чём рассказать?"]


def phrases() -> Bases:
    def base(number: int, name: str, *aliases: str) -> Base:
        return Base(number, name, "", aliases, Settings(onec_url=f"https://t/{number}", onec_user="u", onec_password="p"))

    return Bases([base(1, "TEST_NUR", "тестовая"), base(2, "OKTAN", "Октан"), base(3, "M_OIL", "М-Оил")])


@pytest.mark.parametrize("text, names, unknown, only", [
    ("Открой TEST_NUR и покажи поступления", ["TEST_NUR"], "", False),
    ("открой тестовую базу", ["TEST_NUR"], "", True),
    ("переключись на 3-ю базу", ["M_OIL"], "", True),
    ("Переключись на базу М-Оил", ["M_OIL"], "", True),
    ("во второй базе остатки", ["OKTAN"], "", False),
    ("в базе №2 долги", ["OKTAN"], "", False),
    ("открой Октан", ["OKTAN"], "", True),
    ("открой базу Ромашка и покажи долги", [], "ромашка", False),
    ("открой базу 9", [], "9", True),
    ("долг Октана", [], "", False),
    ("какая налоговая база за 3 квартал", [], "", False),
    ("база 3 квартала", [], "", False),
    ("покажи 5 крупных долгов в базе", [], "", False),
    ("открой документ 15", [], "", False),
    ("Покажи задолженность клиентов", [], "", False),
])
def test_base_in_phrase(text, names, unknown, only):
    said = phrases().mention(text)
    assert ([base.name for base in said.bases], said.unknown, said.only_switch) == (names, unknown, only)


# --- порядок, повторы, остановка


async def test_questions_run_one_by_one(stand):
    stand.claude.gate = asyncio.Event()
    for text in ("Раз", "Два", "Два!", "Три", "Четыре", "Пять"):
        stand.send(text)
    await asyncio.sleep(0.2)
    stand.claude.gate.set()
    await stand.idle()
    assert stand.claude.most_running == 1
    assert [item["question"].split("\n\n")[1] for item in stand.claude.asked] == ["Раз", "Два", "Три", "Четыре"]
    texts = stand.telegram.texts
    assert sum("уже в работе" in text for text in texts) == 1 and sum("не принят" in text for text in texts) == 1


async def test_same_update_twice_is_answered_once(stand):
    message = update("Раз", ME, 10)
    stand.bot.accept(message)
    await stand.idle()
    stand.bot.accept(message)
    await stand.idle()
    assert len(stand.claude.asked) == 1 and len(stand.telegram.sent) == 1


async def test_stop(stand):
    stand.claude.gate = asyncio.Event()
    stand.send("Раз")
    stand.send("Два")
    await asyncio.sleep(0.2)
    assert (await stand.say("/stop"))[-1] == "Остановлено."
    stand.claude.gate.set()
    assert await stand.say("Три") == ["База: TEST_NUR\n\nГотово"]
    assert [item["question"].split("\n\n")[1] for item in stand.claude.asked] == ["Раз", "Три"]
    assert [record["error"] for record in stand.journal("answer")] == ["interrupted", None]


async def test_answer_waits_for_connection(stand, monkeypatch):
    monkeypatch.setattr(owner, "SEND_PAUSES", (0, 0, 0))
    down = httpx2.Response(502, json={"ok": False, "description": "Bad Gateway"})
    stand.telegram.failures = [down, down]
    assert await stand.say("Раз") == ["База: TEST_NUR\n\nГотово"]
    assert len(stand.claude.asked) == 1, "второй раз Claude не спрашиваем"


# --- перезапуск компьютера


async def test_fresh_question_continues_after_restart(stand):
    await stand.say("Раз")
    stand.claude.gate = asyncio.Event()
    stand.send("Сколько в кассе?")
    await asyncio.sleep(0.2)
    await stand.crash()
    stand.claude.gate = None
    stand.clock.now += 120
    stand.start()
    await stand.idle()
    assert "продолжаю отвечать на вопрос: «Сколько в кассе?»" in stand.telegram.texts[-2]
    assert stand.telegram.texts[-1] == "База: TEST_NUR\n\nГотово"
    assert stand.journal("recovered")[-1]["continued"] == 1


@pytest.mark.parametrize("later, crashes", [(owner.STALE + 60, 1), (10, 2)])
async def test_old_or_dangerous_question_is_only_reported(stand, later, crashes):
    stand.claude.gate = asyncio.Event()
    stand.send("Сколько в кассе?")
    await asyncio.sleep(0.2)
    for _ in range(crashes):
        await stand.crash()
        stand.clock.now += later
        stand.start()
        await asyncio.sleep(0.2)
    stand.claude.gate = None
    await stand.idle()
    asked = len(stand.claude.asked)
    assert asked == crashes and "остался без ответа" in stand.telegram.texts[-1]
    assert (await stand.say("/repeat"))[-1] == "База: TEST_NUR\n\nГотово"


async def test_conversation_and_base_survive_restart(three):
    await three.say("в базе 2 раз")
    await three.crash()
    three.start()
    assert await three.say("а за январь?") == ["База: OKTAN\n\nГотово"]
    assert three.claude.asked[-1]["session"] == "s-1"


async def test_messages_from_switched_off_time(stand):
    old = int(NOW - 3600)
    text, = await stand.say("Раз", "Сколько в кассе?", "/stop", sent=old)
    assert "Сообщений за это время: 3" in text and "«Сколько в кассе?»" in text and stand.claude.asked == []
    assert await stand.say("/repeat", sent=int(NOW)) == ["База: TEST_NUR\n\nГотово"]


def test_broken_state_file_does_not_stop_bot(tmp_path):
    (tmp_path / "state.json").write_text("{обрыв", encoding="utf-8")
    state = State(tmp_path / "state.json")
    assert state.offset is None and (tmp_path / "state.bad").exists()
    state.offset = 5
    state.save()
    assert State(tmp_path / "state.json").offset == 5


def test_busy_state_file_does_not_stop_bot(tmp_path, monkeypatch, caplog):
    state, real, failures = State(tmp_path / "state.json"), os.replace, [PermissionError(), PermissionError()]

    def replace(source, target):
        if failures:
            raise failures.pop()
        real(source, target)

    monkeypatch.setattr("incode_bot.state.os.replace", replace)
    state.offset = 7
    state.save()
    assert State(tmp_path / "state.json").offset == 7
    failures.extend(PermissionError() for _ in range(100))
    state.offset = 8
    state.save()
    assert "Состояние не записано" in caplog.text


async def test_bot_does_not_live_without_worker(stand, monkeypatch):
    """Если разбор вопросов сломался, бот завершается, а не молчит: Планировщик запустит его снова."""
    await stand.crash()

    async def broken():
        raise RuntimeError("сбой")

    monkeypatch.setattr(stand.bot, "_work", broken)
    monkeypatch.setattr(stand.bot, "_receive", lambda: asyncio.sleep(60))
    with pytest.raises(RuntimeError):
        await asyncio.wait_for(stand.bot.run(), 5)


def test_second_copy_does_not_start(tmp_path):
    first, second = InstanceLock(tmp_path / "bot.lock"), InstanceLock(tmp_path / "bot.lock")
    assert first.acquire() and not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


# --- команды


async def test_status(three):
    three.onec["OKTAN"].mode = "down"
    await three.say("в базе 1 раз")
    text, = await three.say("/status")
    assert "вход по подписке max" in text and "Платный API не используется" in text and "за 5 часов 9%" in text
    assert "1. TEST_NUR: связь есть" in text and "2. OKTAN: Нет связи с 1С" in text
    three.claude.signed_in = False
    assert "не авторизован" in (await three.say("/status"))[0]


async def test_help_and_unknown_command(stand):
    text, = await stand.say("/start")
    assert "Только чтение" in text and "1. TEST_NUR" in text and "/repeat" in text and "Помощь" in stand.buttons()
    assert "Такой команды нет" in (await stand.say("/delete"))[0]
    assert "только текст" in (await stand.say(None))[0]
    assert "Слишком длинный" in (await stand.say("я" * 2001))[0]


# --- настройки


def write_bases(folder: Path, *bases: dict, **env: str) -> Path:
    for name, text in env.items():
        (folder / f".env.{name}").write_text(text, encoding="utf-8")
    path = folder / "bases.local.json"
    path.write_text(json.dumps({"bases": list(bases)}), encoding="utf-8")
    return path


ENV = "IMCP_ONEC_URL=https://1c.test/{0}/hs/imcp\nIMCP_ONEC_USER=u\nIMCP_ONEC_PASSWORD=p\n"


def test_bases_do_not_share_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("IMCP_ONEC_URL", "https://1c.test/obshaya/hs/imcp")
    path = write_bases(tmp_path, {"number": 1, "name": "ODIN", "env_file": ".env.a"}, {"number": 2, "name": "DVA", "env_file": ".env.b"},
                       a=ENV.format("a"), b=ENV.format("b"))
    assert [base.settings.onec_url for base in load_bases(path)] == ["https://1c.test/a/hs/imcp", "https://1c.test/b/hs/imcp"]


@pytest.mark.parametrize("second, env, words", [
    ({"number": 1, "name": "DVA", "env_file": ".env.b"}, ENV.format("b"), "повторяется номер"),
    ({"number": 2, "name": "odin", "env_file": ".env.b"}, ENV.format("b"), "повторяется название"),
    ({"number": 2, "name": "DVA", "env_file": ".env.b"}, ENV.format("a"), "повторяется адрес базы"),
    ({"number": 2, "name": "DVA", "env_file": ".env.b"}, ENV.format("b") + "IMCP_READ_ONLY=0\n", "только на чтение"),
    ({"number": 2, "name": "DVA", "env_file": ".env.net"}, "", "Не удалось прочитать"),
    ({"number": 0, "name": "DVA", "env_file": ".env.b"}, ENV.format("b"), "number"),
])
def test_wrong_base_list_is_explained(tmp_path, second, env, words):
    path = write_bases(tmp_path, {"number": 1, "name": "ODIN", "env_file": ".env.a"}, second, a=ENV.format("a"), b=env)
    with pytest.raises(ConfigError, match=words):
        load_bases(path)


@pytest.mark.parametrize("values, words", [
    ({"IMCP_OWNER_IDS": "501"}, "IMCP_TELEGRAM_TOKEN"),
    ({"IMCP_TELEGRAM_TOKEN": TOKEN}, "IMCP_OWNER_IDS"),
    ({"IMCP_TELEGRAM_TOKEN": TOKEN, "IMCP_OWNER_IDS": "@name"}, "числа"),
])
def test_owner_settings_are_required(tmp_path, values, words):
    with pytest.raises(ConfigError, match=words):
        OwnerSettings.from_env(values, tmp_path)


def test_token_is_not_in_repr(tmp_path):
    settings = OwnerSettings.from_env({"IMCP_TELEGRAM_TOKEN": TOKEN, "IMCP_OWNER_IDS": "501, 502"}, tmp_path)
    assert TOKEN not in repr(settings) and settings.owner_ids == {501, 502}


# --- настройка и запуск


@pytest.fixture
def console(tmp_path, monkeypatch):
    """Настройка с экрана: ответы человека и имитация Telegram."""
    telegram = FakeTelegram()
    monkeypatch.setattr(owner_cli, "TelegramApi", lambda token, url: TelegramApi(token, "https://telegram.test", transport=telegram.transport()))
    monkeypatch.setattr(owner_cli.secrets, "randbelow", lambda limit: 0)  # код 100000
    monkeypatch.setattr(owner_cli.getpass, "getpass", lambda prompt: TOKEN)
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    telegram.env_file = tmp_path / ".env.owner"
    return telegram


def test_setup_links_only_sender_of_code(console, tmp_path):
    console.queue = [[update("привет", STRANGER, 1), update("100000", ME, 2, chat_type="group", chat=-5)], [update("100000", ME, 3)]]
    assert owner_cli.owner_main("owner-setup", str(console.env_file)) == 0
    text = console.env_file.read_text(encoding="utf-8")
    assert f"IMCP_OWNER_IDS={ME}\n" in text and TOKEN in text
    assert State(tmp_path / "logs/owner/state.json").offset == 4, "код не придёт боту как вопрос"
    assert console.texts == ["Готово. Бот будет отвечать только вам."]


def test_setup_keeps_nothing_on_wrong_token(console, monkeypatch, capsys):
    monkeypatch.setattr(owner_cli.getpass, "getpass", lambda prompt: TOKEN[:-4] + "9999")
    assert owner_cli.owner_main("owner-setup", str(console.env_file)) == 1
    assert "не принял токен" in capsys.readouterr().out and not console.env_file.exists()


async def test_stop_file_stops_bot(tmp_path, monkeypatch):
    path = write_bases(tmp_path, {"number": 1, "name": "ODIN", "env_file": ".env.a"}, a=ENV.format("a"))
    telegram = FakeTelegram()
    monkeypatch.setattr(owner_cli, "TelegramApi", lambda token, url: TelegramApi(token, "https://telegram.test", transport=telegram.transport()))

    async def quiet(self, offset):
        await asyncio.sleep(60)

    monkeypatch.setattr(TelegramApi, "get_updates", quiet)
    settings = OwnerSettings.from_env({"IMCP_TELEGRAM_TOKEN": TOKEN, "IMCP_OWNER_IDS": "501"}, path.parent)
    running = asyncio.create_task(owner_cli.run(settings))
    await asyncio.sleep(0.3)
    assert await owner_cli.run(settings) == owner_cli.ALREADY_RUNNING
    (settings.folder / "stop").touch()
    assert await asyncio.wait_for(running, 5) == 0
    assert await owner_cli.run(settings) == 0, "пока стоит отметка, бот сам не запускается"
