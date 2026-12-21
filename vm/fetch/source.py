"""Mail sources (PRD IN-1..9). Implemented in PR 1d.

MAIL_SOURCE=gmail (default): incremental Gmail sync, the only modifying call is removing UNREAD (IN-2).
MAIL_SOURCE=fixtures: reads /fixtures/eml/*.eml and never builds a Gmail client (IN-8).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass
class FetchedMail:
    gmail_id: str
    raw: bytes
    internal_date: int | None  # ms; None in fixture mode


class GmailReauthError(Exception):
    """invalid_grant or 401 after refresh: the run fails with GMAIL_REAUTH (IN-9)."""


class MailSource(Protocol):
    name: str  # 'gmail' | 'fixtures'

    def fetch(self) -> list[FetchedMail]:
        """New mails, newest first, plus carried-over pending ones."""
        ...

    def mark_read(self, gmail_id: str) -> None:
        """Remove UNREAD, only after the analysis is stored. No-op in fixture mode."""
        ...

    def next_state(self) -> dict:
        """state.json for /out: history_id, last_internal_date, seen_ids, pending_ids."""
        ...
