"""Shared test fixtures. The demo mailbox is git-ignored: use fixtures/demo if present, else generate one."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
GENERATOR = REPO / "plugins" / "team-skills" / "skills" / "demo-mail-fixtures" / "generate.py"


@pytest.fixture(scope="session")
def demo_dir(tmp_path_factory) -> Path:
    d = REPO / "fixtures" / "demo"
    if (d / "expected.json").exists() and any((d / "eml").glob("*.eml")):
        return d
    out = tmp_path_factory.mktemp("demo")
    subprocess.run([sys.executable, str(GENERATOR), str(out)], check=True, capture_output=True)  # noqa: S603
    return out


@pytest.fixture(scope="session")
def expected(demo_dir) -> dict[str, dict]:
    return {e["id"]: e for e in json.loads((demo_dir / "expected.json").read_text(encoding="utf-8"))}
