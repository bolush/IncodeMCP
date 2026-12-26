"""Тесты на живой базе стенда: настройки берутся из .env.stand, секреты на экран не выводятся.

    proxy\\.venv\\Scripts\\python.exe tools/live_tests.py [параметры pytest]
"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "proxy"))

from incode_mcp.config import read_env_file  # noqa: E402

env = {**os.environ, **read_env_file(str(ROOT / ".env.stand"))}
command = [sys.executable, "-m", "pytest", "-q", "tests/test_integration_onec.py", *sys.argv[1:]]
sys.exit(subprocess.run(command, cwd=ROOT, env=env).returncode)
