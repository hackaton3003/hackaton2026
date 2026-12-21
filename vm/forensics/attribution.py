"""Original sender, send time, week and innermost body (PRD PER-1/2, BRN-2). Implemented in PR 1b."""

from __future__ import annotations

from forensics.model import Attribution


def attribute(raw: bytes, internal_date_ms: int | None = None) -> Attribution:
    raise NotImplementedError
