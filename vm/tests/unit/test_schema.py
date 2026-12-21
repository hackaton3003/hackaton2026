"""run.sqlite must match docs/CONTRACT.md §4 exactly (Gate 1, track A)."""

import re
import sqlite3
from pathlib import Path

from runout.schema import DDL

CONTRACT = Path(__file__).resolve().parents[3] / "docs" / "CONTRACT.md"


def contract_ddl() -> str:
    text = CONTRACT.read_text(encoding="utf-8")
    m = re.search(r"```sql\n(-- contract: run\.sqlite v1\n.*?)```", text, re.S)
    assert m, "run.sqlite DDL block not found in CONTRACT.md"
    return m.group(1)


def describe(ddl: str) -> dict:
    conn = sqlite3.connect(":memory:")
    conn.executescript(ddl)
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
    out = {}
    for t in tables:
        out[t] = {
            "columns": conn.execute(f"PRAGMA table_info({t})").fetchall(),  # noqa: S608 - names from sqlite_master
            "fks": conn.execute(f"PRAGMA foreign_key_list({t})").fetchall(),  # noqa: S608
            "sql": " ".join(
                conn.execute("SELECT sql FROM sqlite_master WHERE name=?", (t,)).fetchone()[0].split()
            ),
        }
    conn.close()
    return out


def test_schema_matches_contract():
    assert describe(DDL) == describe(contract_ddl())


def test_contract_tables_present():
    assert set(describe(DDL)) == {
        "run_info", "person", "mail", "attachment", "analysis", "keyword_hit", "area_hit", "mail_trigger",
    }
