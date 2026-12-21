"""Mail Sentinel VM entry point: `python -m main` from /app (CONTRACT §5).

Env: MAIL_SOURCE (gmail|fixtures), RUN_ID, OLLAMA_URL, TZ. Mounts per the kata-nerdctl skill:
/config, /state and the OAuth token read-only, /out rw (the only writable path), /fixtures ro in fixture mode.
Every run ends with run_info + DONE, also on error, so the app can show it.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from runout.writer import create_db, write_done

OUT = Path(os.environ.get("OUT_DIR", "/out"))


def now_local() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def run() -> int:
    run_id = os.environ.get("RUN_ID") or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    source = "fixtures" if os.environ.get("MAIL_SOURCE") == "fixtures" else "gmail"
    started = now_local()
    conn = create_db(OUT)
    try:
        # Skeleton: the pipeline (fetch -> forensics -> extract -> analyze -> runout) lands in PRs 1b-1e/2a-2b.
        conn.execute(
            "INSERT INTO run_info (run_id, source, started_at, finished_at, result, error_code, error_message)"
            " VALUES (?, ?, ?, ?, 'error', 'INTERNAL', 'pipeline not implemented yet')",
            (run_id, source, started, now_local()),
        )
        conn.commit()
    finally:
        conn.close()
    write_done(OUT)
    return 0


if __name__ == "__main__":
    sys.exit(run())
