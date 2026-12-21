"""Fixture mode (PRD IN-8): the demo backup. Reads <dir>/eml/*.eml, never builds a Gmail client, never marks read.

Fixture ids are the file stems. Ids already in seen_ids are skipped, so a second fixture run adds only new files.
The Gmail part of the state (history_id, last_internal_date) is passed through unchanged.
"""

from __future__ import annotations

from pathlib import Path

from fetch.source import FetchedMail, merged_state


class FixtureSource:
    name = "fixtures"

    def __init__(self, root: Path, state: dict | None) -> None:
        self.root = root
        self.state = state or {}
        self.first_run = False

    def fetch(self) -> list[FetchedMail]:
        seen = set(self.state.get("seen_ids", []))
        files = sorted((self.root / "eml").glob("*.eml"), reverse=True)
        new = [f for f in files if f.is_file() and not f.is_symlink() and f.stem not in seen]
        return [FetchedMail(gmail_id=f.stem, raw=f.read_bytes(), internal_date=None) for f in new]

    def mark_read(self, gmail_id: str) -> None:  # IN-8: never marks anything read
        return None

    def next_state(self, analyzed_ids: list[str], pending_ids: list[str]) -> dict:
        return merged_state(self.state, self.state.get("history_id"), int(self.state.get("last_internal_date", 0)),
                            analyzed_ids, pending_ids)
