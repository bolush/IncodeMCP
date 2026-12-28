"""Факты о работе бота владельца для приёмки: перезагрузка, автозапуск, подписка, ответы, отказы, память. Только чтение.

    proxy\\.venv\\Scripts\\python.exe tools\\telegram_report.py [--env-file .env.owner] [--since 2026-12-28T15:00]

Без --since берутся события после последнего включения компьютера. Тексты вопросов и ответов, номера и токен не выводятся.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "proxy"), str(ROOT / "bot")]

from incode_bot.claude_code import ClaudeCode, ClaudeError  # noqa: E402
from incode_bot.settings import OwnerSettings  # noqa: E402
from incode_mcp.config import ConfigError, read_env_file  # noqa: E402

FACTS = r"""
[Console]::OutputEncoding = [Text.Encoding]::UTF8
function When($d) { if ($d) { $d.ToString('yyyy-MM-ddTHH:mm:ss') } }
$os = Get-CimInstance Win32_OperatingSystem
$bot = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match 'incode_bot owner ' } | Sort-Object WorkingSetSize -Descending | Select-Object -First 1
$desk = Get-CimInstance Win32_Process -Filter "Name='explorer.exe'" | Sort-Object CreationDate | Select-Object -First 1
$task = Get-ScheduledTask -TaskName 'Incode MCP Telegram' -ErrorAction SilentlyContinue
$info = if ($task) { $task | Get-ScheduledTaskInfo -ErrorAction SilentlyContinue }
$keys = foreach ($scope in 'User', 'Machine') { foreach ($name in 'ANTHROPIC_API_KEY', 'ANTHROPIC_AUTH_TOKEN', 'CLAUDE_CODE_USE_BEDROCK', 'CLAUDE_CODE_USE_VERTEX') { if ([Environment]::GetEnvironmentVariable($name, $scope)) { "$name ($scope)" } } }
$top = Get-CimInstance Win32_Process | Group-Object Name | ForEach-Object { [pscustomobject]@{ name = $_.Name; mb = [int](($_.Group | Measure-Object PrivatePageCount -Sum).Sum / 1MB) } } | Sort-Object mb -Descending | Select-Object -First 8
[pscustomobject]@{
    boot = When $os.LastBootUpTime; desktop = When $desk.CreationDate; bot = When $bot.CreationDate; session = $bot.SessionId; bot_mb = [int]($bot.WorkingSetSize / 1MB)
    task = "$($task.State)"; logon = "$($task.Principal.LogonType)"; last_run = When $info.LastRunTime
    keys = @($keys); total = [math]::Round($os.TotalVisibleMemorySize / 1MB, 1); free = [math]::Round($os.FreePhysicalMemory / 1MB, 1); top = @($top)
} | ConvertTo-Json -Depth 4 -Compress
"""


def show(ok: bool | None, name: str, details: str = "") -> None:
    print({True: "да ", False: "НЕТ", None: " - "}[ok], name + (f": {details}" if details else ""))


def moment(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", default=str(ROOT / ".env.owner"))
    parser.add_argument("--since", default="")
    arguments = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    done = subprocess.run(["powershell", "-NoProfile", "-Command", FACTS], capture_output=True, encoding="utf-8", errors="replace", check=True)
    facts = json.loads(done.stdout)
    boot, bot, desktop = moment(facts["boot"]), moment(facts["bot"]), moment(facts["desktop"])
    show(None, "Компьютер включён", f"{boot:%d.%m.%Y %H:%M:%S}" + (f", рабочий стол открылся {desktop:%H:%M:%S}" if desktop else ""))
    show(bool(facts["task"]), "Автозапуск", f"задача {facts['task']}, вход {facts['logon']}, последний запуск {facts['last_run']}" if facts["task"] else "задачи нет или она не видна")
    if bot:
        after = int((bot - boot).total_seconds())
        show(True, "Бот работает", f"с {bot:%d.%m %H:%M:%S}, через {after} с после включения, сеанс Windows {facts['session']}"
             + (" (служебный: запущен Планировщиком, не с рабочего стола)" if facts["session"] == 0 else "") + f", {facts['bot_mb']} МБ")
    else:
        show(False, "Бот работает")
    show(not facts["keys"], "Ключей API в настройках Windows нет", ", ".join(facts["keys"]))
    show(None, "Память", f"свободно {facts['free']} из {facts['total']} ГБ; больше всех выделили: " + ", ".join(f"{item['name']} {item['mb']}" for item in facts["top"]))

    path = Path(arguments.env_file).resolve()
    try:
        settings = OwnerSettings.from_env(read_env_file(str(path)), path.parent)
    except ConfigError as exc:
        show(False, "Настройка бота", str(exc))
        return 1
    try:
        login = await ClaudeCode(settings.work_dir, exe=settings.claude_exe, config_dir=settings.claude_config_dir).login()
        show(login.ok, "Claude Code вошёл по подписке", f"{login.plan}, до {login.until[:10]}" if login.ok else login.problem)
    except ClaudeError as exc:
        show(False, "Claude Code вошёл по подписке", exc.message)

    since = (moment(arguments.since) or boot).astimezone()
    journal = settings.folder / "journal.jsonl"
    lines = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()] if journal.exists() else []
    lines = [line for line in lines if datetime.fromisoformat(line["ts"]) >= since]
    answers = [line for line in lines if line.get("event") == "answer"]
    claude = [line for line in answers if line.get("by") == "claude"]
    calls = [line for line in lines if line.get("tool") and line.get("question")]
    base_of = {line["question"]: line["base"] for line in lines if line.get("event") == "question"}
    print(f"\nЖурнал с {since:%d.%m.%Y %H:%M}: сообщений {sum(line.get('event') == 'message' for line in lines)}, ответов {len(answers)}, "
          f"из них Claude {len(claude)}, вызовов 1С {len(calls)}")
    if claude:
        good = [line for line in claude if not line.get("error")]
        sources = Counter(str(line.get("api_key_source")) for line in good)
        show(bool(good) and set(sources) == {"none"}, "Все ответы Claude по подписке, ключа API нет", ", ".join(f"{name}: {count}" for name, count in sources.items()))
        show(not any((line.get("limits") or {}).get("extra_usage") for line in good), "Платные кредиты сверх подписки не использовались")
        seconds = sorted(line["duration_ms"] / 1000 for line in good)
        if seconds:
            show(None, "Время ответа", f"обычно {seconds[len(seconds) // 2]:.0f} с, самое долгое {seconds[-1]:.0f} с")
    if answers:
        errors = Counter(line["error"] for line in answers if line.get("error"))
        show(not errors, "Ошибок нет", ", ".join(f"{name}: {count}" for name, count in errors.items()))
        show(all(line.get("base") for line in answers), "База указана у каждого ответа", ", ".join(sorted({str(line.get("base")) for line in answers})))
    if calls:
        show(all(line.get("base") == base_of.get(line["question"], line.get("base")) for line in calls), "Вызовы 1С ушли в базу своего вопроса")
    show(None, "Отказов чужим номерам", str(sum(line.get("event") == "denied" for line in lines)))
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
