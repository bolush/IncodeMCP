"""Добавляет общий серверный модуль в исходники расширения.

    python tools/ext_module.py <Имя модуля> "<Синоним>"

Меняет только файлы в ext/src: описание модуля и список объектов в Configuration.xml.
"""
import sys
import uuid
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "ext" / "src"
name, synonym = sys.argv[1:3]
target = SRC / "CommonModules" / f"{name}.xml"
if target.exists():
    raise SystemExit(f"Модуль уже есть: {target.name}")
sample = (SRC / "CommonModules" / "imcp_Ядро.xml").read_text(encoding="utf-8-sig")
sample = sample.replace("bc6ede52-55fd-4553-93dc-60af2f0dff1f", str(uuid.uuid4()))
sample = sample.replace("imcp_Ядро", name).replace("Incode MCP: ядро", synonym)
target.write_text(sample, encoding="utf-8-sig", newline="\n")
(SRC / "CommonModules" / name / "Ext").mkdir(parents=True, exist_ok=True)
config = SRC / "Configuration.xml"
text = config.read_text(encoding="utf-8-sig")
line = "\t\t\t<CommonModule>{}</CommonModule>\n"
last = text.rindex("<CommonModule>")
end = text.index("\n", last) + 1
config.write_text(text[:end] + line.format(name) + text[end:], encoding="utf-8-sig", newline="\n")
print("Добавлен", name)
