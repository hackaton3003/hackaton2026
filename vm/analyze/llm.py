"""Per-mail analysis through Ollama (PRD AN-1..5, AN-2b, PROF-3; CONTRACT §5.3).

One mail per call, no tools, schema-only output, nonce-fenced content (mail-injection-guard skill).
Implemented in PR 2b.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from forensics.model import MailForAnalysis


class Analysis(BaseModel):  # also the Ollama `format` JSON schema
    summary_he: str = Field(max_length=800)
    urgency: int = Field(ge=0, le=10)
    urgency_reason_he: str = Field(max_length=300)
    threat: int = Field(ge=0, le=10)
    threat_reason_he: str = Field(max_length=300)
    distress: int = Field(ge=0, le=10)
    distress_reason_he: str = Field(max_length=300)


class OperatorContext(BaseModel):
    current_area_name: str | None = None
    notes_he: str | None = None  # ≤ 500 chars (PROF-2)


def analyze(mail: MailForAnalysis, operator_context: OperatorContext | None) -> Analysis:
    raise NotImplementedError
