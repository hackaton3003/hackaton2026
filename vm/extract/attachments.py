"""Attachment bytes, metadata and text extraction inside the VM (PRD AN-6). Implemented in PR 1c.

Limits per attachment: 25 MB, 50 pages, 20 s, in a subprocess with rlimits. Every attachment's bytes are kept.
"""

from __future__ import annotations

from forensics.model import AttachmentInfo

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 50
TIMEOUT_S = 20
MAX_TEXT_PER_MAIL = 200_000


def collect(raw: bytes) -> list[AttachmentInfo]:
    raise NotImplementedError
