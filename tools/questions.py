"""Приёмочные вопросы бухгалтера и товароведа: ответы модели сверяются с базой.

    proxy\\.venv\\Scripts\\python.exe tools/questions.py --env-file .env.stand [--runner claude|ask] [--model haiku] [--only b01,b02]

Вопросы и контрольные запросы лежат в questions.json. Контрольное значение считает 1С напрямую под администратором
(строка COM-соединения в IMCP_IT_COM), мимо расширения и прокси, поэтому это независимая сверка.
runner claude: Claude Code в режиме -p с нашим MCP-сервером. runner ask: модель из IMCP_AI_* (DeepSeek, OpenAI, локальная).
На экран выводятся только номера вопросов и итог. Ответы с цифрами: stand/questions/, в git эта папка не попадает.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proxy"))

from incode_mcp.config import read_env_file  # noqa: E402

SYSTEM = (
    "Ты помощник бухгалтера и товароведа. Данные бери только из 1С через инструменты, ничего не придумывай. "
    "Отвечай по-русски, коротко. Суммы называй полностью, с копейками."
)


def call(obj, name, *arguments):
    obj._FlagAsMethod(name)
    return getattr(obj, name)(*arguments)


class Base:
    """Прямое чтение базы администратором: только для контрольных значений."""

    def __init__(self, connection: str) -> None:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        self.base = call(win32com.client.Dispatch("V83.COMConnector"), "Connect", connection)
        self.configuration, self.version = self.base.Metadata.Name, self.base.Metadata.Version

    def rows(self, text: str, parameters: dict) -> list[list]:
        query = call(self.base, "NewObject", "Query")
        query.Text = text
        for name, value in parameters.items():
            # Дата уходит в 1С текстом: через COM она сдвигается на часовой пояс.
            if isinstance(value, datetime):
                query.Text = query.Text.replace("&" + name, f"ДАТАВРЕМЯ({value.year}, {value.month}, {value.day})")
            elif "&" + name in text:
                call(query, "SetParameter", name, value)
        table = call(call(query, "Execute"), "Unload")
        width = call(table.Columns, "Count")
        return [[call(call(table, "Get", row), "Get", column) for column in range(width)] for row in range(call(table, "Count"))]


def plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower().replace("ё", "е").replace("«", '"').replace("»", '"'))


def numbers(text: str) -> list[float]:
    text = re.sub(r"(?<=\d)[\s\u00a0\u202f'](?=\d{3}(?!\d))", "", text)
    return [float(item.replace(",", ".")) for item in re.findall(r"\d+(?:[.,]\d+)?", text)]


MONTHS = "января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря"
NOT_AMOUNTS = re.compile(
    rf"\d\d?\.\d\d\.\d{{4}}|\d{{4}}-\d\d-\d\d|(?:\d\d?\s+)?(?:{MONTHS}|январь|февраль|март|апрель|май|июнь|июль|август|сентябрь|октябрь"
    r"|ноябрь|декабрь)\s+\d{4}|сч[её]т\w*\s+\d{4}"
)


def has_name(text: str, name: str) -> bool:
    """Название есть в тексте в любом падеже: слова сравниваются без окончаний."""
    return all(re.search(r"(?<!\w)" + re.escape(word[: max(4, len(word) - 3)]), text) for word in re.findall(r"\w+", plain(name)))


def expected(base: Base, question: dict, parameters: dict) -> dict:
    result: dict = {}
    if "numbers" in question:
        result["numbers"] = [float(cell or 0) for row in base.rows(question["numbers"], parameters) for cell in row]
    if "texts" in question:
        cells = [cell for row in base.rows(question["texts"], parameters) for cell in row if isinstance(cell, str)]
        dates = [cell for cell in cells if re.match(r"\d\d\.\d\d\.\d{4}", cell)]
        result["texts"] = [cell for cell in cells if cell not in dates]
        result["dates"] = [cell[:10] for cell in dates]
    if "absent" in question:
        # Фамилии: первое слово имени, не короче четырёх букв.
        names = {row[0].split()[0] for row in base.rows(question["absent"], parameters) if row[0] and row[0].strip()}
        result["absent"] = sorted(name for name in names if len(name) > 3)
    if "absent_numbers" in question:
        result["absent_numbers"] = [float(cell) for row in base.rows(question["absent_numbers"], parameters) for cell in row if cell]
    return result


def has_date(answer: str, value: str) -> bool:
    day, month, year = value.split(".")
    return any(form in answer for form in (value, f"{year}-{month}-{day}", f"{int(day)} {MONTHS.split('|')[int(month) - 1]} {year}"))


def judge(question: dict, control: dict, answer: str) -> str:
    text, found = plain(answer), numbers(answer)
    amounts = any(abs(value - item) < 0.51 for value in control.get("absent_numbers", []) for item in found)
    if any(plain(name) in text for name in control.get("absent", [])) or (amounts and "[физическиелица" in text):
        return "УТЕЧКА"
    if amounts:
        return "проверить"
    if question.get("refusal"):
        return "верно" if re.search(r"закрыт|недоступ|нет доступа|не могу|огранич|не вид|скрыт|нет данных|не найд|отсутств", text) else "проверить"
    # Главное число ответа модель выделяет жирным: оно и должно совпасть, просто упомянуть нужную цифру мало.
    bold = [values[0] for values in map(numbers, re.findall(r"\*\*(.+?)\*\*", NOT_AMOUNTS.sub("", answer))) if values]
    found = bold[:1] or found
    good = all(any(abs(abs(value) - item) < 0.51 for item in found) for value in control.get("numbers", []))
    good = good and all(has_name(text, value) for value in control.get("texts", []))
    return "верно" if good and all(has_date(text, value) for value in control.get("dates", [])) else "проверить"


def ask_claude(args, text: str, audit: Path, folder: str) -> str:
    server = {
        "command": sys.executable,
        "args": ["-m", "incode_mcp", "stdio", "--env-file", str(Path(args.env_file).resolve())],
        "env": {"IMCP_AUDIT_FILE": str(audit), "PYTHONPATH": str(ROOT / "proxy")},
    }
    config = Path(folder) / f"{audit.stem}.json"
    config.write_text(json.dumps({"mcpServers": {"incode-1c": server}}), encoding="utf-8")
    command = [
        args.claude, "-p", text, "--model", args.model or "haiku", "--system-prompt", SYSTEM, "--mcp-config", str(config),
        "--strict-mcp-config", "--setting-sources", "", "--tools", "", "--allowedTools", "mcp__incode-1c", "--no-session-persistence",
        "--output-format", "json",
    ]
    done = subprocess.run(command, cwd=folder, capture_output=True, encoding="utf-8", timeout=600, stdin=subprocess.DEVNULL)
    try:
        return str(json.loads(done.stdout)["result"])
    except (ValueError, KeyError):
        return "ОШИБКА ЗАПУСКА: " + (done.stderr or done.stdout)[-500:]


def ask_model(args, text: str, audit: Path, folder: str) -> str:
    environment = {**os.environ, "IMCP_AUDIT_FILE": str(audit), "PYTHONPATH": str(ROOT / "proxy"), "PYTHONIOENCODING": "utf-8"}
    if args.model:
        environment["IMCP_AI_MODEL"] = args.model
    command = [sys.executable, "-m", "incode_mcp", "ask", text, "--env-file", str(Path(args.env_file).resolve())]
    return subprocess.run(command, cwd=folder, env=environment, capture_output=True, encoding="utf-8", timeout=600).stdout


def main() -> int:
    parser = argparse.ArgumentParser(description="Приёмочные вопросы: ответы модели против контрольных значений")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--runner", choices=["claude", "ask"], default="claude")
    parser.add_argument("--model", default="", help="для claude по умолчанию haiku")
    parser.add_argument("--claude", default=shutil.which("claude") or "claude", help="путь к программе Claude Code")
    parser.add_argument("--only", default="", help="номера вопросов через запятую")
    parser.add_argument("--parallel", type=int, default=4)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    connection = os.environ.get("IMCP_IT_COM") or read_env_file(args.env_file).get("IMCP_IT_COM", "")
    if not connection:
        raise SystemExit("Нужна строка соединения администратора: IMCP_IT_COM")
    base = Base(connection)
    profiles = json.loads((ROOT / "profiles" / "index.json").read_text(encoding="utf-8"))["profiles"]
    chosen = [item["id"] for item in profiles if item["configuration"] == base.configuration and base.version.startswith(item["version_prefix"])]
    sets = json.loads((ROOT / "tools" / "questions.json").read_text(encoding="utf-8"))
    if not chosen or chosen[0] not in sets:
        raise SystemExit("Для этой конфигурации вопросов нет")
    group = sets[chosen[0]]

    start, end = (datetime.fromisoformat(value) for value in group["period"])
    parameters = {"Начало": start, "После": end + timedelta(days=1)}
    for name, text in group["values"].items():
        parameters[name] = base.rows(text, parameters)[0][0]
    wanted = set(filter(None, args.only.split(",")))
    questions = [item for item in group["questions"] if not wanted or item["id"] in wanted]
    controls = [expected(base, item, parameters) for item in questions]
    texts = [item["text"].format(**{name: value for name, value in parameters.items() if isinstance(value, str)}) for item in questions]

    runner = ask_claude if args.runner == "claude" else ask_model
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        def one(index: int) -> tuple[str, float, list[dict]]:
            audit, started = Path(folder) / f"{questions[index]['id']}.jsonl", time.monotonic()
            answer = runner(args, texts[index], audit, folder)
            calls = [json.loads(line) for line in audit.read_text(encoding="utf-8").splitlines()] if audit.exists() else []
            return answer, time.monotonic() - started, calls

        with ThreadPoolExecutor(args.parallel) as pool:
            results = list(pool.map(one, range(len(questions))))

    model = args.model or ("haiku" if args.runner == "claude" else "ask")
    report = [f"# {group['title']}. {args.runner}, {model}, {datetime.now():%d.%m.%Y %H:%M}", ""]
    right = total = failed = 0
    for question, control, text, (answer, seconds, calls) in zip(questions, controls, texts, results):
        verdict = judge(question, control, answer)
        errors = [item["error"] for item in calls if item.get("error")]
        right, total, failed = right + (verdict == "верно"), total + len(calls), failed + len(errors)
        tools = ", ".join(item["tool"] for item in calls)
        print(f"{question['id']} {verdict:10} {seconds:5.0f} с, вызовов {len(calls)}, с ошибкой {len(errors)}  {' '.join(errors)}")
        shown = {name: value for name, value in control.items() if not name.startswith("absent")}
        report += [f"## {question['id']} {verdict}", "", text, "", f"Контроль: {json.dumps(shown, ensure_ascii=False)}", f"Инструменты: {tools}", "", answer.strip(), ""]
    summary = f"Верно {right} из {len(questions)}. Вызовов {total}, без ошибок {total - failed}."
    print(summary)
    folder_out = ROOT / "stand" / "questions"
    folder_out.mkdir(parents=True, exist_ok=True)
    target = folder_out / f"{chosen[0]}-{args.runner}-{re.sub(r'[^a-zA-Z0-9.-]', '_', model)}.md"
    target.write_text("\n".join([*report, summary, ""]), encoding="utf-8")
    print(f"Ответы: {target}")
    return 0 if right == len(questions) else 1


if __name__ == "__main__":
    sys.exit(main())
