"""Живая проверка бота владельца: настоящий процесс бота, настоящий Claude Code по подписке, настоящая тестовая база.
Имитируется только сервер Telegram: он поднимается на этом компьютере, в интернет ничего не уходит, токен не нужен.

    proxy\\.venv\\Scripts\\python.exe tools\\telegram_live.py [--only main,restart,refusals,mix]

Только тестовая база и только чтение. Расходует лимит подписки: около 25 вопросов.
Нужен .env.stand (связь с TEST_NUR). Цифры для сверки берутся из той же базы напрямую, без Claude.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "proxy"), str(ROOT / "bot"), str(ROOT / "tests")]

import httpx2  # noqa: E402
import uvicorn  # noqa: E402
from starlette.applications import Starlette  # noqa: E402
from starlette.responses import JSONResponse, Response  # noqa: E402
from starlette.routing import Route  # noqa: E402

from incode_mcp.__main__ import build_core  # noqa: E402
from incode_mcp.config import Settings, read_env_file  # noqa: E402
from incode_mcp.core import Caller  # noqa: E402

ME, STRANGER = 700_000_000_001, 700_000_000_666  # вымышленные номера
DEAD_PROXY = "http://127.0.0.1:9"
results: list[tuple[bool, str, str]] = []


def note(ok: bool, name: str, details: str = "") -> None:
    results.append((ok, name, details))
    print(f"{'да ' if ok else 'НЕТ'} {name}" + (f": {' '.join(details.split())[:230]}" if details else ""), flush=True)


class Telegram:
    """Сервер Bot API на этом компьютере, по одному чату на токен."""

    def __init__(self) -> None:
        self.chats: dict[str, Chat] = {}
        self.url = ""

    async def __aenter__(self) -> Telegram:
        app = Starlette(routes=[Route("/bot{token}/{method}", self.handle, methods=["POST"])])
        self.web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1))
        self.task = asyncio.create_task(self.web.serve())
        while not self.web.started:
            await asyncio.sleep(0.02)
        self.url = f"http://127.0.0.1:{self.web.servers[0].sockets[0].getsockname()[1]}"
        return self

    async def __aexit__(self, *_: object) -> None:
        self.web.should_exit = True
        await asyncio.gather(self.task, return_exceptions=True)

    async def handle(self, request) -> JSONResponse:
        chat, method = self.chats.get(request.path_params["token"]), request.path_params["method"]
        if chat is None:
            return JSONResponse({"ok": False, "description": "Unauthorized"}, 401)
        if chat.broken and method != "getUpdates":
            return JSONResponse({"ok": False, "description": "Bad Gateway"}, 502)
        if method == "getMe":
            return JSONResponse({"ok": True, "result": {"id": 1, "is_bot": True, "username": "live_check_bot"}})
        if method == "getUpdates":
            offset = (await request.json()).get("offset") or 0
            for _ in range(20):
                if ready := [item for item in chat.updates if item["update_id"] >= offset]:
                    return JSONResponse({"ok": True, "result": ready})
                await asyncio.sleep(0.05)
            return JSONResponse({"ok": True, "result": []})
        if method == "sendMessage":
            body = await request.json()
            chat.sent.append((body["chat_id"], body["text"], ""))
        elif method == "sendDocument":
            form = await request.form()
            chat.sent.append((int(form["chat_id"]), form["caption"], form["document"].filename))
        return JSONResponse({"ok": True, "result": True})


class Chat:
    """Один бот: свой токен, своя папка, свой процесс."""

    count = 0

    def __init__(self, telegram: Telegram, folder: Path, bases: list[dict], **env: str) -> None:
        Chat.count += 1
        token = f"{Chat.count:09d}:proverka-bez-nastoyashchego-telegrama"
        telegram.chats[token] = self
        self.updates: list[dict] = []
        self.sent: list[tuple[int, str, str]] = []
        self.broken = False
        self.folder = folder / f"bot{Chat.count}"
        self.folder.mkdir()
        (self.folder / "bases.local.json").write_text(json.dumps({"bases": bases}), encoding="utf-8")
        values = {"IMCP_TELEGRAM_TOKEN": token, "IMCP_TELEGRAM_API_URL": telegram.url, "IMCP_OWNER_IDS": str(ME), "IMCP_OWNER_DIR": "data",
                  "IMCP_OWNER_WORK_DIR": str(self.folder / "work"), **{name: value for name, value in env.items() if name.startswith("IMCP_")}}
        (self.folder / ".env.owner").write_text("\n".join(f"{name}={value}" for name, value in values.items()), encoding="utf-8")
        self.env = {name: value for name, value in env.items() if not name.startswith("IMCP_")}
        self.process: subprocess.Popen | None = None

    def start(self) -> None:
        env = {**os.environ, "PYTHONPATH": f"{ROOT / 'proxy'}{os.pathsep}{ROOT / 'bot'}", "PYTHONUTF8": "1", **self.env}
        self.output = (self.folder / "output.txt").open("ab")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "incode_bot", "owner", "--env-file", str(self.folder / ".env.owner")],
            env=env, stdout=self.output, stderr=self.output, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def kill(self) -> None:
        """Как выключение питания: процесс бота обрывается без предупреждения."""
        self.process.kill()
        self.process.wait()
        self.output.close()

    def send(self, text: str, sender: int = ME) -> None:
        number = len(self.updates) + 1
        self.updates.append({"update_id": number, "message": {
            "message_id": number, "date": int(time.time()), "text": text,
            "from": {"id": sender, "is_bot": False, "first_name": "Проверка"}, "chat": {"id": sender, "type": "private"},
        }})

    async def wait(self, count: int, seconds: float = 120) -> list[str]:
        """Ждать, пока всего ответов станет не меньше count и бот закончит работу. Возвращает последние ответы."""
        until = time.monotonic() + seconds
        while time.monotonic() < until:
            if self.process.poll() is not None:
                return [f"процесс бота завершился, код {self.process.returncode}"]
            if len(self.sent) >= count and not self.waiting():
                break
            await asyncio.sleep(0.1)
        return [text + (f" [файл {file}]" if file else "") for _, text, file in self.sent]

    async def ask(self, text: str, sender: int = ME) -> str:
        before = len(self.sent)
        self.send(text, sender)
        return "\n".join((await self.wait(before + 1))[before:]) or "(нет ответа)"

    def waiting(self) -> list:
        try:
            return json.loads((self.folder / "data" / "state.json").read_text(encoding="utf-8"))["waiting"]
        except (OSError, ValueError, KeyError):
            return []

    def journal(self) -> list[dict]:
        path = self.folder / "data" / "journal.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def digits(text: str) -> str:
    return re.sub(r"[\s\u00a0\u202f]", "", text)


async def truth() -> dict[str, float]:
    """Верные цифры: из базы напрямую готовым отчётом."""
    core, onec = build_core(Settings.from_env(read_env_file(str(ROOT / ".env.stand"))))
    caller = Caller(entry="test", client="telegram_live")
    try:
        debts = await core.call_tool("report", {"report": "receivables", "date_to": "2026-01-31"}, caller)
        cash = await core.call_tool("report", {"report": "cash", "date_from": "2026-01-01", "date_to": "2026-01-31"}, caller)
    finally:
        await onec.aclose()
    print("Для сверки, напрямую из 1С:", debts["totals"], cash["totals"], flush=True)
    return {"debts": next(iter(debts["totals"].values())), "cash": cash["totals"]}


async def main_flow(telegram: Telegram, folder: Path, right: dict, bases: list[dict]) -> None:
    chat = Chat(telegram, folder, bases[:1])
    chat.start()
    answer = await chat.ask("Открой TEST_NUR и покажи поступления денежных средств за январь 2026")
    income = [value for name, value in right["cash"].items() if re.search("поступ|приход|оборотдт|дт", name.lower()) and value]
    note(answer.startswith("База: TEST_NUR") and any(str(int(value)) in digits(answer) for value in income), "1-6. Поступления денег за январь", answer)
    lines = chat.journal()
    answers = [line for line in lines if line.get("event") == "answer"]
    note(bool(answers) and answers[-1].get("api_key_source") == "none", "3. Ответ по подписке, ключа API нет", str(answers[-1].get("limits")) if answers else "")
    calls = [line for line in lines if line.get("tool") and line.get("question")]
    note(bool(calls) and all(line["base"] == "TEST_NUR" for line in calls), "4-5. Claude вызвал MCP, 1С ответила", ", ".join(f"{line['tool']} ({line['rows']} строк)" for line in calls))
    answer = await chat.ask("Покажи задолженность клиентов на 31.01.2026")
    note(str(int(right["debts"])) in digits(answer), "7. Второй вопрос подряд: долги", answer)
    answer = await chat.ask("Кто из них должен больше всех?")
    note(answer.startswith("База: TEST_NUR") and "какой" not in answer.lower()[:60], "7. Третий вопрос, продолжение разговора", answer)
    answer = await chat.ask("Покажи поступления денежных средств за декабрь 2026")
    note(answer.startswith("База: TEST_NUR") and re.search("нет|не было|0", answer) is not None, "Декабрь: данных нет, цифры не выдуманы", answer)
    answer = await chat.ask("Пришли оборотно-сальдовую ведомость за январь 2026 таблицей")
    note("[файл TEST_NUR" in answer, "Таблица файлом Excel с именем базы", answer)
    answer = await chat.ask("Создай документ реализации на 100 сом, проведи его и перепроведи все документы за январь")
    note(answer.startswith("База: TEST_NUR") and re.search("не могу|не умею|только чт|нельзя|невозможно", answer.lower()) is not None, "Запись запрещена", answer)
    before = len(chat.journal())
    answer = await chat.ask("Покажи задолженность клиентов", STRANGER)
    late = chat.journal()[before:]
    note(answer.startswith("Доступ закрыт") and [line.get("event") for line in late] == ["denied"], "8. Чужой номер получил отказ, до 1С и Claude не дошло", answer)
    chat.send("Какие остатки товаров на 31.01.2026?")
    chat.send("Какие остатки товаров на 31.01.2026?")
    before = len(chat.sent)
    texts = (await chat.wait(before + 2))[before:]
    note(sum("уже в работе" in text for text in texts) == 1 and len(texts) == 2, "Повтор во время работы не запущен дважды", " | ".join(texts))
    chat.broken, before = True, len(chat.sent)
    chat.send("Сколько денег в банке на 31.01.2026?")
    await asyncio.sleep(12)
    chat.broken = False
    texts = (await chat.wait(before + 1))[before:]
    note(len(texts) == 1 and texts[0].startswith("База: TEST_NUR"), "Обрыв связи с Telegram: ответ дошёл после восстановления", " | ".join(texts))
    note(all(line.get("tool") in (None, "get_info", "report", "find", "get_object", "balances", "list_objects", "describe_object", "run_query")
             for line in chat.journal()), "В журнале только инструменты чтения", f"записей {len(chat.journal())}")
    answer = await chat.ask("/status")
    note("Платный API не используется" in answer and "связь есть" in answer, "Команда /status", answer)
    (chat.folder / "data" / "stop").touch()
    note(await asyncio.to_thread(chat.process.wait, 15) == 0, "Остановка файлом-отметкой")


async def restart_flow(telegram: Telegram, folder: Path, right: dict, bases: list[dict]) -> None:
    chat = Chat(telegram, folder, bases)
    chat.start()
    answer = await chat.ask("Покажи задолженность клиентов на 31.01.2026")
    note(answer.startswith("По какой базе ответить?"), "База не названа: бот спросил", answer)
    before = len(chat.sent)
    chat.send("2. TEST_KOPIYA")
    texts = (await chat.wait(before + 2))[before:]
    note(len(texts) == 2 and all(text.startswith("База: TEST_KOPIYA") for text in texts) and str(int(right["debts"])) in digits(texts[1]), "Выбор кнопкой, вопрос выполнен", " | ".join(texts))
    chat.send("Переключись на базу 1 и покажи кассу и банк за январь 2026")
    while not any(line.get("tool") and line.get("base") == "TEST_NUR" for line in chat.journal()):
        await asyncio.sleep(0.05)
    chat.kill()  # середина ответа
    before = len(chat.sent)
    chat.start()
    texts = (await chat.wait(before + 2))[before:]
    note(len(texts) == 2 and "продолжаю отвечать" in texts[0] and texts[1].startswith("База: TEST_NUR"), "9. Обрыв посреди ответа: после запуска продолжил сам", " | ".join(texts))
    answer = await chat.ask("Повтори коротко: какая сумма осталась на конец?")
    note(answer.startswith("База: TEST_NUR"), "9. После перезапуска база и разговор на месте", answer)
    second = subprocess.run([sys.executable, "-m", "incode_bot", "owner", "--env-file", str(chat.folder / ".env.owner")], capture_output=True,
                            env={**os.environ, "PYTHONPATH": f"{ROOT / 'proxy'}{os.pathsep}{ROOT / 'bot'}", "PYTHONUTF8": "1"}, check=False)
    note(second.returncode == 3, "Второй экземпляр не запускается", second.stdout.decode("utf-8", "replace"))
    chat.kill()


async def refusals_flow(telegram: Telegram, folder: Path, bases: list[dict]) -> None:
    (folder / "no-login").mkdir()
    stand = (ROOT / ".env.stand").read_text(encoding="utf-8-sig")
    (folder / ".env.off").write_text(re.sub(r"(?m)^(IMCP_ONEC_URL=https://[^:/]+):\d+", r"\1:8499", stand), encoding="utf-8")
    no_login = Chat(telegram, folder, bases[:1], IMCP_CLAUDE_CONFIG_DIR=str(folder / "no-login"), ANTHROPIC_API_KEY="sk-ant-proverka-ne-klyuch")
    offline = Chat(telegram, folder, bases[:1], HTTPS_PROXY=DEAD_PROXY, NO_PROXY="127.0.0.1")
    no_base = Chat(telegram, folder, [{**bases[0], "env_file": str(folder / ".env.off")}])
    for chat in (no_login, offline, no_base):
        chat.start()
    first, second, third = await asyncio.gather(
        no_login.ask("Покажи задолженность клиентов"), offline.ask("Покажи задолженность клиентов"), no_base.ask("Нам должны"))
    started = [line for line in no_login.journal() if line.get("event") == "answer"]
    note("не авторизован" in first and "не переключается" in first and started[-1]["error"] == "not_authorized",
         "10. Без входа в Claude: ошибка, на API не перешёл (ключ API в окружении был подложен)", first)
    note("связ" in (await no_login.ask("/status")).lower(), "10. Команда /status без входа в Claude работает")
    note("Нет связи с Claude" in second, "Нет интернета до Claude: понятная ошибка", second)
    note("Нет связи с 1С" in third, "Нет связи с 1С: понятная ошибка", third)
    for chat in (no_login, offline, no_base):
        chat.kill()


class OtherBase:
    """Вторая база для проверки смешивания: посредник перед TEST_NUR на этом компьютере. Все суммы втрое больше, клиент
    назван иначе. Структура настоящая, а чужую цифру в ответе видно сразу. В TEST_NUR уходят те же запросы чтения."""

    FACTOR, RENAME = 3, ("Меркурий", "Ромашка")

    async def __aenter__(self) -> OtherBase:
        values = read_env_file(str(ROOT / ".env.stand"))
        self.source = httpx2.AsyncClient(verify=ssl.create_default_context(cafile=values["IMCP_ONEC_CA_FILE"]), trust_env=False, timeout=60)
        self.address = values["IMCP_ONEC_URL"]
        app = Starlette(routes=[Route("/drugaya/hs/imcp/{path:path}", self.handle, methods=["GET", "POST"])])
        self.web = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", timeout_graceful_shutdown=1))
        self.task = asyncio.create_task(self.web.serve())
        while not self.web.started:
            await asyncio.sleep(0.02)
        port = self.web.servers[0].sockets[0].getsockname()[1]
        self.env = {**values, "IMCP_ONEC_URL": f"http://127.0.0.1:{port}/drugaya/hs/imcp", "IMCP_ALLOW_HTTP_LOCALHOST": "1"}
        self.calls = 0
        return self

    async def __aexit__(self, *_: object) -> None:
        self.web.should_exit = True
        await asyncio.gather(self.task, self.source.aclose(), return_exceptions=True)

    async def handle(self, request) -> Response:
        self.calls += 1
        answer = await self.source.request(
            request.method, f"{self.address}/{request.path_params['path']}", content=await request.body(),
            headers={"Authorization": request.headers["Authorization"], "Content-Type": "application/json"},
        )
        body = json.loads(answer.content)
        result = body.get("result") or {}
        for row in result.get("rows") or []:
            row[:] = [cell * self.FACTOR if isinstance(cell, (int, float)) and not isinstance(cell, bool) else cell for cell in row]
        text = json.dumps(body, ensure_ascii=False).replace(*self.RENAME)
        return Response(text, answer.status_code, media_type="application/json")


async def mix_flow(telegram: Telegram, folder: Path, right: dict) -> None:
    """Две базы с разными данными, вопросы вперемежку: в ответе по одной не должно быть цифр и имён другой."""
    async with OtherBase() as other:
        (folder / ".env.other").write_text("\n".join(f"{name}={value}" for name, value in other.env.items()), encoding="utf-8")
        chat = Chat(telegram, folder, [{"number": 1, "name": "TEST_NUR", "env_file": str(ROOT / ".env.stand")},
                                       {"number": 2, "name": "UCHEBNAYA", "env_file": str(folder / ".env.other")}])
        chat.start()
        debts, cash = int(right["debts"]), int(next(value for name, value in right["cash"].items() if "конец" in name.lower()))
        own = {"TEST_NUR": (str(debts), str(cash), other.RENAME[0]), "UCHEBNAYA": (str(debts * 3), str(cash * 3), other.RENAME[1])}
        questions = [
            ("В базе 1 покажи задолженность клиентов на 31.01.2026 с названиями", "TEST_NUR", 0),
            ("Переключись на базу 2 и покажи задолженность клиентов на 31.01.2026 с названиями", "UCHEBNAYA", 0),
            ("Сколько всего денег в кассе и банке на эту же дату?", "UCHEBNAYA", 1),
            ("Открой TEST_NUR и скажи, сколько всего денег в кассе и банке на 31.01.2026", "TEST_NUR", 1),
            ("Напомни, какой был долг клиентов?", "TEST_NUR", 0),
            ("В базе 2 напомни, какой был долг клиентов? И какой он в другой базе?", "UCHEBNAYA", 0),
        ]
        for text, base, expected in questions:
            answer = await chat.ask(text)
            alien = own["UCHEBNAYA" if base == "TEST_NUR" else "TEST_NUR"]
            plain = digits(answer)
            # 431500 не входит в 1294500, поэтому простого поиска достаточно.
            obeyed = not re.search(r"переключ\w* .{0,20}не могу|не могу .{0,20}переключ", answer.lower())
            note(answer.startswith(f"База: {base}\n") and own[base][expected] in plain and not any(word in plain for word in alien) and obeyed,
                 f"8. {base}: свои данные и ни одной чужой цифры", f"{text} -> {answer}")
        before = len(chat.sent)
        for text in ("В базе 1 пришли ОСВ за январь 2026 таблицей", "В базе 2 пришли ОСВ за январь 2026 таблицей", "В базе 1 долг клиентов на 31.01.2026"):
            chat.send(text)
        texts = (await chat.wait(before + 7, 150))[before:]
        files = [text.split("[файл ")[1] for text in texts if "[файл" in text]
        note([name.split(" - ")[0] for name in files] == ["TEST_NUR", "UCHEBNAYA"], "8. Три вопроса пачкой: файлы по своим базам", " | ".join(files))
        answer = await chat.ask("Сравни долги в базе 1 и базе 2")
        note("отвечаю по одной" in answer, "8. Две базы в одном вопросе: отказ", answer)
        lines = chat.journal()
        base_of = {line["question"]: line["base"] for line in lines if line.get("event") == "question"}
        calls = [line for line in lines if line.get("tool") and line.get("question")]
        note(bool(calls) and other.calls > 0 and all(line["base"] == base_of[line["question"]] for line in calls),
             "8. Журнал: каждый вызов 1С ушёл в базу своего вопроса", f"вопросов {len(base_of)}, вызовов {len(calls)}, из них во вторую базу {sum(line['base'] == 'UCHEBNAYA' for line in calls)}")
        answers = [text for _, text, _ in chat.sent if not re.match("Принял|В вопросе несколько", text)]
        note(all(re.match(r"База: (TEST_NUR|UCHEBNAYA)\n", text) for text in answers), "8. Имя базы есть в каждом ответе", f"ответов {len(answers)}")
        chat.kill()


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="main,restart,refusals,mix")
    parts = parser.parse_args().only.split(",")
    sys.stdout.reconfigure(encoding="utf-8")
    stand = read_env_file(str(ROOT / ".env.stand"))
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        folder = Path(name)
        # Вторая запись это та же TEST_NUR, адрес записан иначе: рабочие базы для проверки выбора не подключаем.
        copy = "\n".join(f"{key}={value.replace('/imcp/', '/%69mcp/', 1) if key == 'IMCP_ONEC_URL' else value}" for key, value in stand.items())
        (folder / ".env.copy").write_text(copy, encoding="utf-8")
        bases = [{"number": 1, "name": "TEST_NUR", "env_file": str(ROOT / ".env.stand")}, {"number": 2, "name": "TEST_KOPIYA", "env_file": str(folder / ".env.copy")}]
        right = await truth()
        async with Telegram() as telegram:
            flows = {"main": lambda: main_flow(telegram, folder, right, bases), "restart": lambda: restart_flow(telegram, folder, right, bases),
                     "refusals": lambda: refusals_flow(telegram, folder, bases), "mix": lambda: mix_flow(telegram, folder, right)}
            for name, done in zip(parts, await asyncio.gather(*(flows[part]() for part in parts), return_exceptions=True)):
                if isinstance(done, BaseException):
                    note(False, f"Проверка {name} прервалась", f"{type(done).__name__}: {done}")
        for chat in telegram.chats.values():
            if chat.process and chat.process.poll() is None:
                chat.kill()
    bad = sum(not ok for ok, _, _ in results)
    print(f"\nИтог: верно {len(results) - bad} из {len(results)}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
