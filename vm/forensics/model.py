"""Data passed from forensics/extraction to analysis and run output."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal

AttributionMethod = Literal["attached", "inline", "autoforward", "direct"]
DateSource = Literal["header", "gmail_internal"]
TypeGroup = Literal["Image", "Video", "PDF", "File"]
TextStatus = Literal["read", "not_read_too_large", "not_read_type", "error"]


@dataclass
class Attribution:
    """Result of PER-1 attribution (mail-forensics skill)."""

    person_email: str  # lower-cased addr-spec, 'unknown@invalid' if unparseable
    display_name_hint: str | None  # untrusted, hint only (PER-3)
    via_account: str | None
    method: AttributionMethod
    original_sent_at: datetime  # tz-aware, operator local time
    date_source: DateSource
    week_start: date  # the Sunday on or before original_sent_at (BRN-2)
    subject: str
    headers_text: str  # all top-level headers as received, CRLF-joined
    body_text: str  # innermost original text ("THE MAIL ITSELF")


@dataclass
class AttachmentInfo:
    idx: int  # 0-based, MIME order
    original_name: str  # sanitized
    mime_declared: str | None
    mime_sniffed: str | None
    type_group: TypeGroup
    size: int
    sha256: str
    data: bytes = field(repr=False)
    text_status: TextStatus = "not_read_type"
    text: str = field(default="", repr=False)


@dataclass
class MailForAnalysis:
    gmail_id: str
    attribution: Attribution
    attachments: list[AttachmentInfo] = field(default_factory=list)
    internal_date: int | None = None  # Gmail internalDate ms; None in fixture mode
    # AN-8: the whole visible text (every text part, both alternatives, the forwarder's note), what the model
    # and the rules see; "" means use attribution.body_text. The disc and PER-1 use attribution.body_text.
    visible_text: str = ""
