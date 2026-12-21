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
import time
import unicodedata
from email.message import Message
from pathlib import Path

from forensics.attribution import iter_parts, parse_message
from forensics.model import AttachmentInfo, TextStatus, TypeGroup

MAX_BYTES = 25 * 1024 * 1024
MAX_PAGES = 50
TIMEOUT_S = 20
MAX_TEXT_PER_MAIL = 200_000
MEM_LIMIT = 768 * 1024 * 1024  # the VM has 2 GB
MAIL_BUDGET_S = 60.0  # extraction wall time per mail; the rest -> not_read_too_large (bytes still kept)
MAX_EXTRACT_PER_MAIL = 20  # worker runs per mail
MIN_WORKER_S = 1.0  # don't start a worker with less time than this left
CUT_SLACK_S = 5.0  # the run deadline counts as the cause only if it took at least this much from a worker
_CHARSET = re.compile(r"^[A-Za-z0-9._:-]{1,40}$")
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
    """Base name only: no control/format/line-separator chars (incl. bidi overrides), no / \\ : * ? \" < > |,
    other whitespace as a plain space, no leading '-' or '.', at most 200 chars and 240 UTF-8 bytes."""
    name = (name or "")[:1000].replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(
        " " if unicodedata.category(c) == "Zs" else c
        for c in name
        if unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
    )
    name = _BAD_NAME_CHARS.sub("_", name).strip(" .-")
    if not name:
        ext = (mimetypes.guess_extension(mime or "") or "") if mime else ""
        name = f"attachment{idx}{ext}"
    stem, dot, ext = name.rpartition(".")
    if not dot or len(ext) > 10:
        stem, ext = name, ""
    while len(name) > 200 or len(name.encode("utf-8")) > 240:
        stem = stem[:-1]
        name = f"{stem}.{ext}" if ext else stem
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
        disposition = (part.get_content_disposition() or "").lower()
    except Exception:  # noqa: BLE001
        disposition = ""
    if _filename(part) or disposition == "attachment":
        return True
    # Body text is text/plain or text/html; any other part (text/calendar, vcard, images...) is a file to keep.
    return ctype not in ("text/plain", "text/html")


def _filename(part: Message) -> str | None:
    try:
        return part.get_filename()
    except Exception:  # noqa: BLE001 - malformed parameter: try the raw params, else no name
        try:
            params = part.get_params(header="content-disposition") or part.get_params() or []
            return next((str(v) for k, v in params if k in ("filename", "name")), None)
        except Exception:  # noqa: BLE001
            return None


class ExtractDeadline(Exception):  # noqa: N818 - a signal to the caller, not an error in the mail
    """The run's extraction deadline cut this mail's extraction short: the caller carries the mail over
    (no rows) instead of storing attachments as not read for good (IN-7)."""


# ---------------------------------------------------------------- collection


def collect(raw: bytes, extract_text: bool = True, deadline: float | None = None,
            defer: bool = True) -> list[AttachmentInfo]:
    """All attachments in MIME order (forwarded originals' attachments included), bytes kept, text extracted.
    deadline: a time.monotonic() value for the whole run. If it cuts extraction, raises ExtractDeadline when
    defer is True, else marks the rest not_read_too_large (a mail is deferred at most once)."""
    msg, full = parse_message(raw)
    out: list[AttachmentInfo] = []
    charsets: list[str | None] = []
    for part in (iter_parts(msg) if full else []):
        if not _is_attachment(part):
            continue
        try:
            data = part.get_payload(decode=True)
        except Exception:  # noqa: BLE001
            data = None
        if not isinstance(data, bytes):
            data = b""
        try:
            declared = part.get_content_type().lower()[:200] if part.get("Content-Type") else None
        except Exception:  # noqa: BLE001
            declared = None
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
        try:
            cs = part.get_content_charset()
        except Exception:  # noqa: BLE001
            cs = None
        charsets.append(cs if cs and _CHARSET.match(cs) else None)
    if extract_text:
        extract_all(out, charsets, deadline=deadline, defer=defer)
    return out


def extract_all(atts: list[AttachmentInfo], charsets: list[str | None] | None = None,
                clock=time.monotonic, deadline: float | None = None, defer: bool = True) -> None:
    """Fill text_status/text in place. Per mail: 200k characters, MAIL_BUDGET_S seconds (a hard cap: each worker
    gets only the time left), MAX_EXTRACT_PER_MAIL worker runs. Text cut at a limit is kept for the analysis but
    marked not_read_too_large (not fully read). If the run deadline, not the mail's own limits, takes at least
    CUT_SLACK_S from a worker that then can't start or runs out of time, raises ExtractDeadline (defer=True)."""
    budget = MAX_TEXT_PER_MAIL
    start, runs = clock(), 0
    mail_end = start + MAIL_BUDGET_S
    for i, a in enumerate(atts):
        kind = text_kind(a)
        if kind is None:
            a.text_status = "not_read_type"
            continue
        if a.size > MAX_BYTES or budget <= 0 or runs >= MAX_EXTRACT_PER_MAIL:
            a.text_status = "not_read_too_large"
            continue
        now = clock()
        own = min(TIMEOUT_S, mail_end - now)  # what the mail's own limits allow this worker
        given = own if deadline is None else min(own, deadline - now)
        run_cut = defer and own - given >= CUT_SLACK_S  # the run deadline, not the mail, is what's short
        if given < MIN_WORKER_S:
            if run_cut:
                raise ExtractDeadline()
            a.text_status = "not_read_too_large"
            continue
        runs += 1
        status, text = run_worker(kind, a.data, charsets[i] if charsets else None, timeout=given)
        if run_cut and status == "not_read_too_large" and not text and clock() >= now + given - MIN_WORKER_S:
            raise ExtractDeadline()  # the worker used all the time the run deadline left it
        a.text_status = status
        if status in ("read", "not_read_too_large") and text:
            if len(text) > budget:
                text, a.text_status = text[:budget], "not_read_too_large"
            a.text = text
            budget -= len(text)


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


def run_worker(kind: str, data: bytes, charset: str | None = None,
               timeout: float = TIMEOUT_S) -> tuple[TextStatus, str]:
    """Run extract/worker.py under rlimits with a wall-clock timeout (at most TIMEOUT_S). Never raises."""
    env = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}
    if charset and not _CHARSET.match(charset):
        charset = None
    cmd = [sys.executable, "-E", "-P", str(WORKER), kind, charset or ""]
    try:
        p = subprocess.run(  # noqa: S603 - fixed argv, no shell; data goes through stdin
            cmd, input=data, capture_output=True, timeout=min(TIMEOUT_S, timeout), env=env,
            preexec_fn=_limits, check=False,  # noqa: PLW1509
        )
    except subprocess.TimeoutExpired:
        return "not_read_too_large", ""
    except (OSError, ValueError):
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
    if res.get("status") == "truncated" and isinstance(res.get("text"), str):
        return "not_read_too_large", res["text"]  # partial text still goes to the analysis
    if res.get("status") != "read" or not isinstance(res.get("text"), str):
        return "error", ""
    return "read", res["text"]
