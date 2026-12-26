"""Тесты на живой базе стенда: настройки берутся из .env.stand, секреты на экран не выводятся.

    proxy\\.venv\\Scripts\\python.exe tools/live_tests.py [параметры pytest]

Файлы тестов друг от друга не зависят и идут одновременно, каждый в своём процессе.
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proxy"))

from incode_mcp.config import read_env_file  # noqa: E402

env = {**os.environ, "PYTHONIOENCODING": "utf-8", **read_env_file(str(ROOT / ".env.stand"))}
files = sorted(path.name for path in (ROOT / "tests").glob("test_integration_*.py"))
running = [
    (name, subprocess.Popen([sys.executable, "-m", "pytest", "-q", "--tb=short", f"tests/{name}", *sys.argv[1:]],
                            cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8"))
    for name in files
]
failed = False
for name, process in running:
    output, _ = process.communicate()
    print(f"== {name}\n{output.strip()}")
    failed = failed or process.returncode not in (0, 5)
sys.exit(1 if failed else 0)
