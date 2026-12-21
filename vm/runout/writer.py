"""Run directory writer (CONTRACT §2, §4). Full mail rows land in PR 1e.

Order: run.sqlite (closed) -> eml/ + attachments/ -> state.json -> DONE last.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

from runout.schema import DDL


def create_db(out: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(out / "run.sqlite")
    conn.executescript(DDL)
    return conn


def write_state(out: Path, state: dict) -> None:
    tmp = out / "state.json.tmp"
    tmp.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, out / "state.json")


def write_done(out: Path) -> None:
    """Empty DONE file, always the very last write of a run."""
    (out / "DONE").touch()
