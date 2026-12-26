"""Тесты на живой базе стенда: настройки берутся из .env.stand, секреты на экран не выводятся.

    proxy\\.venv\\Scripts\\python.exe tools/live_tests.py [параметры pytest]

Группы тестов друг от друга не зависят и идут одновременно, каждая в своём процессе.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proxy"))

from incode_mcp.config import read_env_file  # noqa: E402

env = {**os.environ, "PYTHONIOENCODING": "utf-8", **read_env_file(str(ROOT / ".env.stand"))}
# Проверки с пометкой admin ждут COM-соединение администратора (около 25 секунд), поэтому идут отдельно от быстрых.
jobs = []
for path in sorted((ROOT / "tests").glob("test_integration_*.py")):
    if "mark.admin" in path.read_text(encoding="utf-8"):
        jobs += [(path.name, "not admin"), (path.name, "admin")]
    else:
        jobs.append((path.name, "not admin"))
running = [
    (f"{name} [{marks}]",
     subprocess.Popen([sys.executable, "-m", "pytest", "-q", "--tb=short", "-m", marks, f"tests/{name}", *sys.argv[1:]],
                      cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8"))
    for name, marks in jobs
]
failed = False
for name, process in running:
    output, _ = process.communicate()
    print(f"== {name}\n{output.strip()}")
    failed = failed or process.returncode not in (0, 5)
sys.exit(1 if failed else 0)
