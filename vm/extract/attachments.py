"""Attachment bytes, metadata and text extraction inside the VM (PRD AN-6, §8.1; mail-forensics skill).

Every attachment's bytes are kept (they are burned). Text is extracted in a subprocess (extract/worker.py) with
rlimits; per attachment 25 MB, 50 pages and 20 s, and 200k characters per mail. Over a limit -> not_read_too_large.
Pictures and videos are only counted and named. message/rfc822 parts are forwarded mails, not files: their own
attachments are collected, their body is the mail text (forensics).
"""

from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import re
import resource
import subprocess
import sys
import unicodedata
from email import message_from_bytes, policy
from email.message import Message
from pathlib import Path

from forensics.model import AttachmentInfo, TextStatus, TypeGroup

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 50
TIMEOUT_S = 20
MAX_TEXT_PER_MAIL = 200_000
MEM_LIMIT = 768 * 1024 * 1024  # the VM has 2 GB
WORKER = Path(__file__).with_name("worker.py")

_BAD_NAME_CHARS = re.compile(r'[/\\:*?"<>|]')
_EXT_KIND = {
    ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".txt": "text", ".csv": "text", ".log": "text",
    ".md": "text", ".html": "html", ".htm": "html", ".eml": "eml",
}
_MIME_KIND = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/plain": "text", "text/csv": "text", "text/html": "html", "message/rfc822": "eml",
}


# ---------------------------------------------------------------- metadata


def sanitize_name(name: str | None, mime: str | None, idx: int) -> str:
    """Base name only; no control/format chars (incl. bidi overrides) or / \\ : * ? \" < > |; at most 200 chars."""
    name = (name or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn"))
    name = _BAD_NAME_CHARS.sub("_", name).strip(" .")
    if not name:
        ext = (mimetypes.guess_extension(mime or "") or "") if mime else ""
        name = f"attachment{idx}{ext}"
    if len(name) > 200:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: 200 - len(ext) - 1] + "." + ext) if dot and len(ext) <= 10 else name[:200]
    return name


def sniff(data: bytes) -> str | None:
    """libmagic if present (it is in the image), else a small signature table."""
    try:
        import magic  # type: ignore[import-not-found]

        found = magic.from_buffer(data[:65536], mime=True)
    except Exception:  # noqa: BLE001 - no libmagic on this machine: fall back
        found = None
    if found:
        return found
    head = data[:16]
    sigs = (
        (b"%PDF-", "application/pdf"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
        (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"), (b"PK\x03\x04", "application/zip"),
        (b"\xd0\xcf\x11\xe0", "application/x-ole-storage"), (b"\x1aE\xdf\xa3", "video/webm"),
    )
    for sig, mime in sigs:
        if head.startswith(sig):
            return mime
    if data[4:8] == b"ftyp":
        return "video/mp4"
    if head.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if not data:
        return "application/x-empty"
    return None


def type_group(declared: str | None, sniffed: str | None) -> TypeGroup:
    """By declared MIME, falling back to the sniffed one when declared is missing or generic (PRD §8.1)."""
    mime = declared if declared and declared != "application/octet-stream" else (sniffed or declared or "")
    mime = mime.lower()
    if mime.startswith("image/"):
        return "Image"
    if mime.startswith("video/"):
        return "Video"
    if mime == "application/pdf":
        return "PDF"
    return "File"


def _is_attachment(part: Message) -> bool:
    ctype = part.get_content_type()
    if part.is_multipart() or ctype == "message/rfc822":
        return False
    try:
        filename = part.get_filename()
    except Exception:  # noqa: BLE001
        filename = None
    disposition = (part.get_content_disposition() or "").lower()
    if filename or disposition == "attachment":
        return True
    return part.get_content_maintype() not in ("text", "multipart", "message")


def _filename(part: Message) -> str | None:
    try:
        return part.get_filename()
    except Exception:  # noqa: BLE001
        params = part.get_params(header="content-disposition") or part.get_params() or []
        return next((str(v) for k, v in params if k in ("filename", "name")), None)


# ---------------------------------------------------------------- collection


def collect(raw: bytes, extract_text: bool = True) -> list[AttachmentInfo]:
    """All attachments in MIME order (forwarded originals' attachments included), bytes kept, text extracted."""
    msg = message_from_bytes(raw, policy=policy.default)
    out: list[AttachmentInfo] = []
    charsets: list[str | None] = []
    for part in msg.walk():
        if not _is_attachment(part):
            continue
        try:
            data = part.get_payload(decode=True)
        except Exception:  # noqa: BLE001
            data = None
        if not isinstance(data, bytes):
            data = b""
        declared = part.get_content_type().lower() if part.get("Content-Type") else None
        sniffed = sniff(data)
        idx = len(out)
        out.append(
            AttachmentInfo(
                idx=idx,
                original_name=sanitize_name(_filename(part), declared or sniffed, idx),
                mime_declared=declared,
                mime_sniffed=sniffed,
                type_group=type_group(declared, sniffed),
                size=len(data),
                sha256=hashlib.sha256(data).hexdigest(),
                data=data,
                text_status="not_read_type",
            )
        )
        charsets.append(part.get_content_charset())
    if extract_text:
        extract_all(out, charsets)
    return out


def extract_all(atts: list[AttachmentInfo], charsets: list[str | None] | None = None) -> None:
    """Fill text_status/text in place, sharing the 200k-character budget across the mail."""
    budget = MAX_TEXT_PER_MAIL
    for i, a in enumerate(atts):
        kind = text_kind(a)
        if kind is None:
            a.text_status = "not_read_type"
            continue
        if a.size > MAX_BYTES or budget <= 0:
            a.text_status = "not_read_too_large"
            continue
        status, text = run_worker(kind, a.data, charsets[i] if charsets else None)
        a.text_status = status
        a.text = text[:budget] if status == "read" else ""
        budget -= len(a.text)


def text_kind(a: AttachmentInfo) -> str | None:
    if a.type_group in ("Image", "Video"):
        return None
    for mime in (a.mime_declared, a.mime_sniffed):
        if mime and mime in _MIME_KIND:
            return _MIME_KIND[mime]
    return _EXT_KIND.get(os.path.splitext(a.original_name)[1].lower())


def _limits() -> None:  # pragma: no cover - runs in the child
    resource.setrlimit(resource.RLIMIT_AS, (MEM_LIMIT, MEM_LIMIT))
    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT_S, TIMEOUT_S + 1))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))


def run_worker(kind: str, data: bytes, charset: str | None = None) -> tuple[TextStatus, str]:
    """Run extract/worker.py under rlimits with a wall-clock timeout. Never raises."""
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
    cmd = [sys.executable, "-E", "-P", str(WORKER), kind, charset or ""]
    try:
        p = subprocess.run(  # noqa: S603 - fixed argv, no shell; data goes through stdin
            cmd, input=data, capture_output=True, timeout=TIMEOUT_S, env=env, preexec_fn=_limits, check=False,  # noqa: PLW1509
        )
    except subprocess.TimeoutExpired:
        return "not_read_too_large", ""
    except OSError:
        return "error", ""
    if p.returncode != 0:
        # Killed by the CPU limit (SIGXCPU/SIGKILL) or out of memory counts as over the limit.
        if p.returncode in (-9, -24) or b"MemoryError" in p.stderr[-2000:]:
            return "not_read_too_large", ""
        return "error", ""
    try:
        res = json.loads(p.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "error", ""
    if res.get("status") == "too_large":
        return "not_read_too_large", ""
    if res.get("status") != "read" or not isinstance(res.get("text"), str):
        return "error", ""
    return "read", res["text"]
