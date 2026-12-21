"""Mail sources (PRD IN-1..9; gmail-api skill).

MAIL_SOURCE=gmail (default): incremental Gmail sync, the only modifying call is removing UNREAD (IN-2).
MAIL_SOURCE=fixtures: reads /fixtures/eml/*.eml and never builds a Gmail client (IN-8).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

STATE_FILE = Path("/state/state.json")
TOKEN_FILE = Path("/secrets/gmail-token.json")
FIXTURES_DIR = Path("/fixtures")
MAX_SEEN_IDS = 5000


@dataclass
class FetchedMail:
    gmail_id: str
    raw: bytes
    internal_date: int | None  # ms; None in fixture mode


class GmailReauthError(Exception):
    """invalid_grant or 401 after refresh: the run fails with GMAIL_REAUTH (IN-9)."""


class GmailUnreachable(Exception):
    """Gmail or OAuth didn't answer (DNS, connect, timeout) after the short retries: the run ends quickly with
    GMAIL_UNREACHABLE instead of hanging until the host's 9-minute limit (SCHED-8)."""


class StateError(Exception):
    """/state/state.json exists but can't be used: fail the run instead of silently skipping mail."""


class MailSource(Protocol):
    name: str  # 'gmail' | 'fixtures'
    first_run: bool  # IN-4: this run only recorded the history id

    def fetch(self) -> list[FetchedMail]:
        """New mails newest first, then carried-over pending ones (IN-7)."""
        ...

    def mark_read(self, gmail_id: str) -> None:
        """Remove UNREAD, only after the analysis is stored. No-op in fixture mode."""
        ...

    def next_state(self, analyzed_ids: list[str], pending_ids: list[str]) -> dict:
        """state.json for /out: history_id, last_internal_date, seen_ids, pending_ids."""
        ...


def load_state(path: Path = STATE_FILE) -> dict | None:
    """None when there is no state yet (first run). A corrupt state file is an error, never a first run."""
    if not path.exists():
        return None
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise StateError(f"unreadable state file: {type(e).__name__}") from e
    if not isinstance(state, dict):
        raise StateError("state file is not an object")
    if state.get("history_id") is not None and not isinstance(state["history_id"], str | int):
        raise StateError("history_id has a bad type")
    for key in ("seen_ids", "pending_ids"):
        v = state.get(key, [])
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            raise StateError(f"{key} is not a list of strings")
    if not isinstance(state.get("last_internal_date", 0), int):
        raise StateError("last_internal_date is not an integer")
    return state


def merged_state(prev: dict | None, history_id: str | None, last_internal_date: int, analyzed_ids: list[str],
                 pending_ids: list[str]) -> dict:
    """Seen ids = earlier ones + analyzed in this run (newest kept, capped); pending = left for the next run."""
    prev = prev or {}
    pending = list(dict.fromkeys(pending_ids))
    seen = [i for i in prev.get("seen_ids", []) if i not in set(analyzed_ids)] + list(dict.fromkeys(analyzed_ids))
    seen = [i for i in seen if i not in set(pending)][-MAX_SEEN_IDS:]
    return {
        "history_id": None if history_id is None else str(history_id),
        "last_internal_date": int(last_internal_date),
        "seen_ids": seen,
        "pending_ids": pending,
    }


class SourceError(ValueError):
    """MAIL_SOURCE has a value other than gmail or fixtures."""


def source_name(env: Mapping[str, str]) -> str:
    """IN-8: unset means gmail; otherwise exactly `gmail` or `fixtures`. Anything else (a typo, an empty value)
    fails the run instead of silently picking a mailbox."""
    value = env.get("MAIL_SOURCE")
    if value is None:
        return "gmail"
    if value not in ("gmail", "fixtures"):
        raise SourceError("MAIL_SOURCE must be gmail or fixtures")
    return value


def make_source(env: Mapping[str, str], state: dict | None) -> MailSource:
    """fixtures -> FixtureSource (no Gmail import at all); gmail or unset -> GmailSource; else SourceError."""
    if source_name(env) == "fixtures":
        from fetch.fixtures import FixtureSource

        return FixtureSource(Path(env.get("FIXTURES_DIR", str(FIXTURES_DIR))), state)
    from fetch.gmail import GmailSource, build_gmail

    return GmailSource(build_gmail(Path(env.get("GMAIL_TOKEN", str(TOKEN_FILE)))), state)
