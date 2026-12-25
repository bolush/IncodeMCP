from __future__ import annotations

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_onec import GOOD_PASSWORD, GOOD_USER, FakeOnec  # noqa: E402

from incode_mcp.audit import AuditLog  # noqa: E402
from incode_mcp.config import Settings  # noqa: E402
from incode_mcp.core import Core  # noqa: E402
from incode_mcp.onec_client import OnecClient  # noqa: E402
from incode_mcp.profiles import Profiles  # noqa: E402


@pytest.fixture
def fake() -> FakeOnec:
    return FakeOnec()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        onec_url="https://1c.test/buh/hs/imcp",
        onec_user=GOOD_USER,
        onec_password=GOOD_PASSWORD,
        audit_file=str(tmp_path / "audit.jsonl"),
    )


@pytest.fixture
def make_core(fake: FakeOnec, settings: Settings):
    def _make(**overrides) -> Core:
        current = replace(settings, **overrides)
        onec = OnecClient(current, transport=fake.transport())
        return Core(current, onec, Profiles.load(None), AuditLog(current.audit_file))

    return _make


@pytest.fixture
def read_audit(settings: Settings):
    def _read() -> list[dict]:
        path = Path(settings.audit_file)
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    return _read
