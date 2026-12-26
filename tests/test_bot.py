"""Telegram-бот на имитации Telegram, 1С и модели. Все люди и данные вымышленные."""
from __future__ import annotations

import io
from dataclasses import replace

import httpx2
import pytest
from fake_llm import FakeLLM
from fake_onec import EMPLOYEE, GOOD_USER, OTHER_EMPLOYEE
from fake_telegram import TOKEN, FakeTelegram, update
from incode_bot import tables
from incode_bot.bot import Bot
from incode_bot.links import Links, read_code
from incode_bot.settings import BotSettings
from incode_bot.telegram_api import TelegramApi, TelegramError, split_text
from openpyxl import load_workbook

from incode_mcp.audit import AuditLog
from incode_mcp.config import ConfigError
from incode_mcp.core import Core
from incode_mcp.llm import build_model
from incode_mcp.onec_client import OnecClient
from incode_mcp.passthrough import TokenSigner, create_keys
from incode_mcp.profiles import Profiles

ME, OTHER = 501, 502


@pytest.fixture(scope="session")
def keys(tmp_path_factory):
    return create_keys(tmp_path_factory.mktemp("keys"))


@pytest.fixture
def telegram() -> FakeTelegram:
    return FakeTelegram()


@pytest.fixture
def make_bot(fake, settings, telegram, keys):
    fake.info["configuration"]["version"] = "3.6.3.37"
    fake.public_key = keys[1].read_text()
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization

    certificate = x509.load_pem_x509_certificate(keys[1].read_bytes())
    fake.public_key = certificate.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()

    def _make(llm: FakeLLM | None = None, clock=None, per_minute: int = 100, per_day: int = 1000, **overrides) -> Bot:
        common = replace(settings, **overrides)
        model = None
        if llm is not None:
            common = replace(common, ai_provider="deepseek", ai_model="deepseek-flash", ai_base_url="https://llm.test", ai_api_key="k")
            model = build_model(common, transport=llm.transport())
        onec = OnecClient(common, transport=fake.transport(), signer=TokenSigner.from_file(str(keys[0]), "incode-mcp", "imcp"))
        audit = AuditLog(common.audit_file)
        core = Core(common, onec, Profiles.load(None), audit)
        own = BotSettings(token=TOKEN, per_minute=per_minute, per_day=per_day)
        api = TelegramApi(TOKEN, "https://telegram.test", transport=telegram.transport())
        extra = {"clock": clock} if clock else {}
        return Bot(own, api, core, Links(onec), audit, model, **extra)

    return _make


# --- привязка


@pytest.mark.parametrize("text", ["привет", "/start", "/stock", "Остатки", "/start ABCD2345", "ABCD-2345", "abcd2345", None, ""])
async def test_stranger_gets_nothing(make_bot, telegram, fake, text):
    await make_bot().handle(update(text))
    assert telegram.sent == [] and telegram.methods == []
    assert all(user == GOOD_USER and tool.startswith("bot_") for user, tool in fake.calls)


@pytest.mark.parametrize("text", ["/start ABCD2345", "ABCD-2345", "abcd2345", " АBСD-2345 "])
async def test_code_links_employee(make_bot, telegram, fake, read_audit, text):
    fake.codes["ABCD2345"] = EMPLOYEE
    await make_bot().handle(update(text))
    assert EMPLOYEE in telegram.texts[0]
    labels = [button["text"] for row in telegram.sent[-1]["reply_markup"]["keyboard"] for button in row]
    assert labels == ["Остатки", "Нам должны", "Мы должны", "Касса и банк", "ОСВ", "Помощь"]
    assert fake.links == {str(ME): EMPLOYEE}
    record = read_audit()[0]
    assert (record["tool"], record["user"], record["params"]) == ("bot_link", EMPLOYEE, "{}")


async def test_code_works_once(make_bot, telegram, fake):
    fake.codes["ABCD2345"] = EMPLOYEE
    bot = make_bot()
    await bot.handle(update("ABCD-2345"))
    count = len(telegram.sent)
    await bot.handle(update("ABCD-2345", sender=OTHER))
    assert len(telegram.sent) == count and str(OTHER) not in fake.links


async def test_guessing_codes_is_stopped(make_bot, telegram, fake):
    now = [0.0]
    bot = make_bot(clock=lambda: now[0])
    for number in range(20):
        await bot.handle(update(f"ABCD-23{number % 7 + 2}{number // 7 + 2}"))
    assert [tool for _, tool in fake.calls].count("bot_link") == 5
    fake.codes["ABCD2345"] = EMPLOYEE
    await bot.handle(update("ABCD-2345"))
    assert telegram.sent == []
    now[0] = 3601.0
    await bot.handle(update("ABCD-2345"))
    assert fake.links == {str(ME): EMPLOYEE}


async def test_stranger_does_not_load_onec(make_bot, fake):
    bot = make_bot()
    for _ in range(10):
        await bot.handle(update("привет"))
    assert len(fake.calls) == 1


async def test_unlinked_in_onec_is_cut_off_at_once(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    bot = make_bot()
    await bot.handle(update("Остатки"))
    count = len(telegram.sent)
    assert count == 1
    fake.links.clear()
    await bot.handle(update("Остатки"))
    assert len(telegram.sent) == count


def test_code_reading():
    assert read_code("abcd-2345") == "ABCD2345"
    assert read_code("АВСЕ-НКМР") == "ABCEHKMP"  # русские буквы, похожие на латинские
    assert read_code("ABCD2345", strict=True) == ""
    assert read_code("остатки") == "" and read_code("ABCD-234") == "" and read_code("ABCD-2340") == ""


# --- личный чат


@pytest.mark.parametrize("chat_type", ["group", "supergroup", "channel"])
async def test_silent_in_groups(make_bot, telegram, fake, chat_type):
    fake.links[str(ME)] = EMPLOYEE
    fake.codes["ABCD2345"] = EMPLOYEE
    bot = make_bot()
    for text in ("Остатки", "/help", "/start ABCD2345"):
        await bot.handle(update(text, chat_type=chat_type, chat=-100))
    assert telegram.methods == [] and fake.calls == []


async def test_other_updates_are_ignored(make_bot, telegram, fake):
    bot = make_bot()
    for item in ({"update_id": 1}, {"update_id": 2, "edited_message": {}}, {"update_id": 3, "message": {"text": "x"}}):
        await bot.handle(item)
    assert telegram.methods == [] and fake.calls == []


# --- права сотрудника


async def test_reports_run_as_employee(make_bot, telegram, fake, read_audit):
    fake.links.update({str(ME): EMPLOYEE, str(OTHER): OTHER_EMPLOYEE})
    bot = make_bot()
    await bot.handle(update("Остатки"))
    await bot.handle(update("Остатки", sender=OTHER))
    data = [user for user, tool in fake.calls if not tool.startswith("bot_") and tool != "get_info"]
    assert data == [EMPLOYEE, OTHER_EMPLOYEE]
    assert [item["chat_id"] for item in telegram.sent] == [ME, OTHER]
    assert [(r["entry"], r["user"], r["tool"]) for r in read_audit()] == [
        ("telegram", EMPLOYEE, "report"),
        ("telegram", OTHER_EMPLOYEE, "report"),
    ]


async def test_closed_employee(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.users[EMPLOYEE]["token"] = False
    await make_bot().handle(update("Остатки"))
    assert telegram.texts == ["1С не приняла вход. Обратитесь к администратору 1С: возможно, доступ закрыт."]


async def test_no_answer_when_onec_is_down(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.mode = "down"
    await make_bot().handle(update("Остатки"))
    assert telegram.sent == []


# --- таблицы


async def test_short_table_is_text(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.rows = [["Вымышленный товар", 1234567.5], ["Другой товар", 7]]
    await make_bot().handle(update("/stock"))
    (message,) = telegram.sent
    assert "1. Вымышленный товар\n    Сумма: 1 234 567.50" in message["text"]
    assert "parse_mode" not in message and message["link_preview_options"] == {"is_disabled": True}


async def test_long_table_is_excel(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.rows = [[f"=1+{number}", number + 0.5] for number in range(11)]
    await make_bot().handle(update("Касса и банк"))
    (message,) = telegram.sent
    assert message["file_name"].endswith(".xlsx") and "Строк: 11" in message["caption"]
    sheet = load_workbook(io.BytesIO(message["file"])).active
    assert [cell.value for cell in sheet[3]] == ["Контрагент", "Сумма"]
    assert sheet["A4"].value == "=1+0" and sheet["A4"].data_type == "s"  # текст из базы не становится формулой
    assert sheet["B4"].value == 0.5 and sheet.max_row == 14


async def test_empty_report(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.rows = []
    await make_bot().handle(update("Нам должны"))
    assert telegram.texts[0].endswith("Данных нет.")


async def test_buttons_depend_on_profile(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.info["configuration"]["name"] = "НеизвестнаяКонфигурация"
    bot = make_bot()
    await bot.handle(update("/help"))
    assert telegram.sent[0]["reply_markup"]["keyboard"] == [[{"text": "Помощь"}]]
    await bot.handle(update("/stock"))
    assert telegram.texts[1] == "Для вашей базы такого готового отчёта нет."


@pytest.mark.parametrize(
    ("name", "text"), [("ДолгМинусАванс", "Долг минус аванс"), ("ВВалюте", "В валюте"), ("ОСВ", "ОСВ"), ("Сумма", "Сумма")]
)
def test_column_caption(name, text):
    assert tables.caption(name) == text


# --- вопросы своими словами


async def test_free_question(make_bot, telegram, fake, read_audit):
    fake.links[str(ME)] = EMPLOYEE
    llm = FakeLLM([("report", {"report": "cash"})], "В кассе 107.50 сом.", "Да, это всё.")
    bot = make_bot(llm)
    await bot.handle(update("Сколько денег?"))
    await bot.handle(update("Это всё?"))
    assert telegram.texts == ["В кассе 107.50 сом.", "Да, это всё."]
    assert "sendChatAction" in telegram.methods
    assert {user for user, tool in fake.calls if not tool.startswith("bot_")} == {EMPLOYEE}
    assert read_audit()[-1]["provider"] == "deepseek"
    assert "Сколько денег?" in str(llm.bodies[-1]["messages"])  # второй вопрос видит первый


async def test_model_sends_table(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    fake.rows = [[f"Вымышленный {number}", number] for number in range(12)]
    llm = FakeLLM(
        [("run_query", {"query": "ВЫБРАТЬ 1"})],
        [("send_table", {"table": 99, "title": "x"})],
        [("send_table", {"table": 1, "title": "Список"})],
        "Отправил таблицу.",
    )
    await make_bot(llm).handle(update("Покажи список"))
    assert telegram.sent[0]["file_name"] == "Список.xlsx" and telegram.texts[-1] == "Отправил таблицу."
    assert "invalid_arguments" in str(llm.bodies[2]["messages"][-1])


async def test_dialogs_are_separate_and_expire(make_bot, telegram, fake):
    fake.links.update({str(ME): EMPLOYEE, str(OTHER): OTHER_EMPLOYEE})
    now = [0.0]
    llm = FakeLLM("раз", "два", "три", "четыре")
    bot = make_bot(llm, clock=lambda: now[0])
    await bot.handle(update("Мой первый вопрос"))
    await bot.handle(update("Чужой вопрос", sender=OTHER))
    assert "Мой первый вопрос" not in str(llm.bodies[1])
    now[0] = 1801.0
    await bot.handle(update("После перерыва"))
    assert "Мой первый вопрос" not in str(llm.bodies[2])
    await bot.handle(update("/new"))
    await bot.handle(update("Новый разговор"))
    assert "После перерыва" not in str(llm.bodies[3])


async def test_relinked_employee_gets_new_dialog(make_bot, fake):
    fake.links[str(ME)] = EMPLOYEE
    llm = FakeLLM("раз", "два")
    bot = make_bot(llm)
    await bot.handle(update("Вопрос прежнего сотрудника"))
    fake.links[str(ME)] = OTHER_EMPLOYEE
    await bot.handle(update("Вопрос нового"))
    assert "Вопрос прежнего" not in str(llm.bodies[1])


async def test_model_failure_is_explained(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    llm = FakeLLM(400, "Теперь работает.")
    bot = make_bot(llm)
    await bot.handle(update("Вопрос"))
    await bot.handle(update("Ещё раз"))
    assert telegram.texts[0].startswith("Не получилось ответить") and "секретный" not in telegram.texts[0]
    assert telegram.texts[1] == "Теперь работает."


async def test_without_model(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    await make_bot().handle(update("Сколько денег?"))
    assert "выключены" in telegram.texts[0]


async def test_provider_rule_applies_to_questions_not_buttons(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    llm = FakeLLM()
    bot = make_bot(llm, allowed_providers=frozenset({"local"}))
    await bot.handle(update("Сколько денег?"))
    await bot.handle(update("Остатки"))
    assert "запрещена" in telegram.texts[0] and "Вымышленный контрагент" in telegram.texts[1]
    assert llm.requests == []


# --- ограничения


async def test_limits_per_person(make_bot, telegram, fake):
    fake.links.update({str(ME): EMPLOYEE, str(OTHER): OTHER_EMPLOYEE})
    now = [0.0]
    bot = make_bot(clock=lambda: now[0], per_minute=2, per_day=3)
    for _ in range(3):
        await bot.handle(update("/new"))
    assert "Слишком много вопросов" in telegram.texts[-1]
    await bot.handle(update("/new", sender=OTHER))
    assert "Начнём заново" in telegram.texts[-1]
    now[0] = 61.0
    await bot.handle(update("/new"))
    now[0] = 130.0
    await bot.handle(update("/new"))
    assert "Дневной лимит" in telegram.texts[-1]


async def test_long_question(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    await make_bot(FakeLLM()).handle(update("я" * 2001))
    assert "Слишком длинный" in telegram.texts[0]


# --- связь с Telegram


async def test_polling_confirms_updates(make_bot, telegram, fake):
    fake.links[str(ME)] = EMPLOYEE
    telegram.queue = [[update("/new", number=10), update("/new", number=11)], []]
    bot = make_bot()
    with pytest.raises(TelegramError):  # сценарий кончился ответом 401: с таким ответом бот останавливается
        await bot.run()
    import asyncio

    await asyncio.gather(*bot._tasks)
    assert telegram.offsets == [None, 12, 12] and len(telegram.sent) == 2


async def test_token_is_never_shown(telegram):
    broken = httpx2.MockTransport(lambda request: (_ for _ in ()).throw(httpx2.ConnectError(str(request.url), request=request)))
    for transport in (broken, httpx2.MockTransport(lambda r: httpx2.Response(400, json={"ok": False, "description": f"bad {r.url}"}))):
        with pytest.raises(TelegramError) as error:
            await TelegramApi(TOKEN, "https://telegram.test", transport=transport).get_me()
        assert TOKEN not in str(error.value) and error.value.__cause__ is None
    assert TOKEN not in repr(BotSettings(token=TOKEN))


async def test_waits_when_telegram_asks(telegram, monkeypatch):
    pauses = []

    async def sleep(seconds):
        pauses.append(seconds)

    monkeypatch.setattr("incode_bot.telegram_api.asyncio.sleep", sleep)
    telegram.failures = [httpx2.Response(429, json={"ok": False, "error_code": 429, "parameters": {"retry_after": 3}})]
    await TelegramApi(TOKEN, "https://telegram.test", transport=telegram.transport()).send_text(ME, "привет")
    assert pauses == [3] and telegram.texts == ["привет"]


def test_split_text():
    assert split_text("а\nб", 100) == ["а\nб"]
    parts = split_text("\n".join("строка %d" % n for n in range(1000)), 500)
    assert all(len(part) <= 500 for part in parts) and "\n".join(parts).count("строка") == 1000
    assert split_text("я" * 1200, 500) == ["я" * 500, "я" * 500, "я" * 200]


# --- настройки


@pytest.mark.parametrize(
    ("env", "text"),
    [
        ({}, "IMCP_TELEGRAM_TOKEN"),
        ({"IMCP_TELEGRAM_TOKEN": "мусор"}, "не похож"),
        ({"IMCP_TELEGRAM_TOKEN": TOKEN, "IMCP_TELEGRAM_API_URL": "http://telegram.example"}, "https"),
    ],
)
def test_wrong_settings(settings, env, text):
    with pytest.raises(ConfigError, match=text):
        BotSettings.from_env(env, replace(settings, token_key_file="key.pem"))


def test_key_file_is_required(settings):
    with pytest.raises(ConfigError, match="IMCP_ONEC_TOKEN_KEY_FILE"):
        BotSettings.from_env({"IMCP_TELEGRAM_TOKEN": TOKEN}, settings)
