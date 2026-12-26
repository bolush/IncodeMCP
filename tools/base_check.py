"""Проверка всех инструментов на базе любой конфигурации. Только чтение.

    proxy\\.venv\\Scripts\\python.exe tools/base_check.py --env-file .env [--date ГГГГ-ММ-ДД]

Объекты для проверки выбирает сама по метаданным. Содержимое базы не выводит: только числа и коды отказов.
По этой проверке заполняется docs/compatibility.md, её же удобно запускать после установки у клиента.
Код завершения 0, если нет строк «ОШИБКА».
"""
import argparse
import asyncio
import os
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "proxy"))

from incode_mcp.__main__ import build_core  # noqa: E402
from incode_mcp.config import Settings, read_env_file  # noqa: E402
from incode_mcp.core import Caller, ToolError  # noqa: E402

KINDS = ("catalog", "document", "information_register", "accumulation_register", "accounting_register", "enum")
PERSON_WORDS = ("ФизическиеЛица", "Сотрудники", "Пользователи")
SALARY_WORDS = ("Зарплат", "ПлановыеНачисления", "Удержани", "РасчетныеЛистки", "Кадров", "Табель", "ШтатноеРасписание")


class Check:
    def __init__(self, core, day: str) -> None:
        self.core, self.day, self.failed = core, day, 0

    def line(self, state: str, name: str, text: str) -> None:
        self.failed += state == "ОШИБКА"
        print(f"{state:7} {name:34} {text}")

    async def call(self, tool: str, **arguments):
        started = time.monotonic()
        try:
            return await self.core.call_tool(tool, arguments, Caller(entry="check", client="base_check")), "", time.monotonic() - started
        except ToolError as exc:
            return None, f"[{exc.code}] {exc.message}", time.monotonic() - started

    async def step(self, name: str, tool: str, show, empty_ok: bool = True, **arguments):
        result, error, seconds = await self.call(tool, **arguments)
        if result is None:
            self.line("ОШИБКА", name, error[:200])
            return None
        count = show(result)
        self.line("да" if count or empty_ok else "ОШИБКА", name, f"{count}, {seconds:.2f} с")
        return result

    async def refused(self, name: str, tool: str, codes: tuple[str, ...], **arguments) -> None:
        """Здесь правильный ответ это отказ."""
        result, error, _ = await self.call(tool, **arguments)
        good = result is None and any(f"[{code}]" in error for code in codes)
        self.line("отказ" if good else "ОШИБКА", name, "как и должно быть" if good else (error[:200] or "ДАННЫЕ ВЫДАНЫ"))

    async def run(self) -> None:
        info = await self.step("get_info", "get_info", lambda r: r["configuration"]["version"], empty_ok=False)
        if info is None:
            return
        print(f"        {info['configuration']['synonym']}, {info['configuration']['version']}, платформа {info['platform_version']}, "
              f"совместимость {info['compatibility_mode']}, профиль {info['profile']['id']}")
        objects: dict[str, list[str]] = {}
        for kind in KINDS:
            found = await self.step(f"list_objects {kind}", "list_objects", lambda r: r["total"], kind=kind, limit=200)
            objects[kind] = [item["object"] for item in (found or {}).get("objects", [])]
            while found and len(objects[kind]) < found["total"]:
                page, _, _ = await self.call("list_objects", kind=kind, limit=200, offset=len(objects[kind]))
                if not (page or {}).get("objects"):
                    break
                objects[kind] += [item["object"] for item in page["objects"]]
        for kind in KINDS[:5]:
            if objects[kind]:
                await self.step(f"describe_object {kind}", "describe_object", lambda r: f"полей {sum(len(r.get(part, [])) for part in ('attributes', 'dimensions', 'resources'))}", object=objects[kind][0])

        filled = await self.first_filled(objects["catalog"])
        if filled:
            found = await self.step("find", "find", lambda r: f"найдено {len(r['items'])}", empty_ok=False, text=filled[1], objects=[filled[0]])
            if found and found["items"]:
                await self.step("get_object", "get_object", lambda r: f"полей {len(r['fields'])}", ref=found["items"][0]["ref"])
        else:
            self.line("пусто", "find, get_object", "в справочниках нет элементов")
        await self.cards(objects["catalog"] + objects["document"])
        for kind in ("accumulation_register", "accounting_register"):
            await self.balances(kind, objects[kind])
        for item in info["profile"].get("reports", []):
            await self.step(f"report {item['report']}", "report", lambda r: f"строк {len(r['rows'])}", report=item["report"], date_to=self.day)

        await self.closed(objects)

    async def first_filled(self, catalogs: list[str]) -> tuple[str, str] | None:
        """Справочник с данными и слово из названия элемента, чтобы было что искать. Слово на экран не попадает."""
        for name in catalogs[:120]:
            result, _, _ = await self.call("run_query", query=f"ВЫБРАТЬ ПЕРВЫЕ 5 Т.Наименование КАК Н ИЗ {name} КАК Т ГДЕ Т.Наименование <> \"\"", limit=5)
            for row in (result or {}).get("rows", []):
                if row and isinstance(row[0], str) and len(row[0].split()[0]) > 3 and "[" not in row[0]:
                    self.line("да", "run_query", f"строк {len(result['rows'])}")
                    return name, row[0].split()[0]
        return None

    async def cards(self, names: list[str]) -> None:
        """Карточка одного элемента из каждого справочника и документа: так находятся реквизиты необычных типов."""
        limit = asyncio.Semaphore(4)

        async def card(name: str) -> tuple[bool, str]:
            async with limit:
                first, error, _ = await self.call("run_query", query=f"ВЫБРАТЬ ПЕРВЫЕ 1 Т.Ссылка КАК С ИЗ {name} КАК Т", limit=1, include_refs=True)
                rows = (first or {}).get("rows", [])
                if not rows or not isinstance(rows[0][0], dict) or not rows[0][0]["ref"]:
                    return False, "" if first is not None or "[access_restricted]" in error else f"{name}: {error[:120]}"
                _, error, _ = await self.call("get_object", ref=rows[0][0]["ref"], rows=5)
                return True, f"{name}: {error[:120]}" if error else ""

        results = await asyncio.gather(*(card(name) for name in names))
        errors = [error for _, error in results if error]
        self.line("ОШИБКА" if errors else "да", "get_object по всем видам", f"видов с данными {sum(opened for opened, _ in results)} из {len(names)}")
        for error in errors[:10]:
            print(f"        {error}")

    async def balances(self, kind: str, registers: list[str]) -> None:
        errors = ""
        for name in registers[:40]:
            result, error, seconds = await self.call("balances", register=name, mode="balance", date_to=self.day, limit=50)
            if result is not None and result["rows"]:
                self.line("да", f"balances {kind}", f"строк {len(result['rows'])}, {seconds:.2f} с")
                return
            errors = error or errors
        self.line("пусто", f"balances {kind}", "остатков нет" + (f", последний отказ {errors[:120]}" if errors else ""))

    async def closed(self, objects: dict[str, list[str]]) -> None:
        exists = set()
        for word in PERSON_WORDS:
            result, error, _ = await self.call("run_query", query=f"ВЫБРАТЬ ПЕРВЫЕ 20 Т.Ссылка КАК С ИЗ Справочник.{word} КАК Т", limit=20)
            if result is None and "[access_restricted]" not in error:
                continue  # такого справочника в конфигурации нет
            exists.add("Справочник." + word)
            open_names = [row for row in (result or {}).get("rows", []) if not str(row[0]).startswith("[")]
            text = "закрыт полностью" if result is None else f"строк {len(result['rows'])}, без условного имени {len(open_names)}"
            self.line("ОШИБКА" if open_names else "да", f"Справочник.{word}", text)
        for word in PERSON_WORDS:
            if "Справочник." + word in exists:
                await self.refused(f"Справочник.{word}.Наименование", "run_query", ("access_restricted",),
                                   query=f"ВЫБРАТЬ ПЕРВЫЕ 5 Т.Наименование ИЗ Справочник.{word} КАК Т")
        listed = [name for kind, names in objects.items() if kind != "enum" for name in names if any(word in name for word in SALARY_WORDS)]
        self.line("ОШИБКА" if listed else "да", "зарплата в списке объектов", f"{len(listed)} {', '.join(listed)}")


async def main() -> int:
    parser = argparse.ArgumentParser(description="Проверка инструментов на базе любой конфигурации, только чтение")
    parser.add_argument("--env-file", required=True)
    parser.add_argument("--date", default=date.today().isoformat(), help="дата остатков: для старых баз укажите день, когда был учёт")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    settings = Settings.from_env({**read_env_file(args.env_file), **os.environ, "IMCP_CALLS_PER_MINUTE": "0", "IMCP_AUDIT_FILE": ""})
    core, onec = build_core(settings)
    check = Check(core, args.date)
    try:
        await check.run()
    finally:
        await onec.aclose()
    print("Ошибок нет." if not check.failed else f"Ошибок: {check.failed}")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
