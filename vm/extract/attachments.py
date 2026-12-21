"""Attachment bytes, metadata and text extraction inside the VM (PRD AN-6, §8.1; mail-forensics skill).

Every attachment's bytes are kept (they are burned). Text is extracted in a subprocess (extract/worker.py) with
rlimits; per attachment 25 MB, 50 pages and 20 s, and 200k characters per mail. Over a limit -> not_read_too_large.
Pictures and videos are only counted and named. message/rfc822 parts are forwarded mails, not files: their own
attachments are collected, their body is the mail text (forensics).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import mimetypes
import os
import re
import resource
import selectors
import signal
import subprocess
import sys
import time
import unicodedata
from email.message import Message
from pathlib import Path

from forensics.attribution import is_attachment, iter_parts, parse_message, part_filename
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


SNIFF_HEAD = 65536  # bytes of each attachment libmagic looks at
SNIFF_TIMEOUT_S = 5.0
# Only looked up, never imported here: a machine without python-magic (a dev PC) skips the sniff worker run.
HAVE_MAGIC = importlib.util.find_spec("magic") is not None


def sniff_all(datas: list[bytes], deadline: float | None = None) -> list[str | None]:
    """libmagic MIME types, one sandboxed worker run for all of a mail's attachments (libmagic parses hostile
    bytes, so it runs only in the worker, never here). Falls back to sniff()'s signature table per attachment
    when the worker or libmagic gives nothing. Never raises."""
    if not datas:
        return []
    timeout = SNIFF_TIMEOUT_S if deadline is None else min(SNIFF_TIMEOUT_S, deadline - time.monotonic())
    mimes: list[str | None] = [None] * len(datas)
    if HAVE_MAGIC and timeout >= MIN_WORKER_S:
        frames = b"".join(len(d[:SNIFF_HEAD]).to_bytes(4, "big") + d[:SNIFF_HEAD] for d in datas)
        try:
            rc, out, _ = _spawn(_worker_cmd("sniff", None), frames, timeout)
            got = json.loads(out.decode("utf-8")).get("mimes") if rc == 0 else None
            if isinstance(got, list) and len(got) == len(datas):
                mimes = [m[:200] if isinstance(m, str) and m else None for m in got]
        except (subprocess.TimeoutExpired, OSError, ValueError, UnicodeDecodeError, AttributeError):
            pass
    return [m or sniff(d) for m, d in zip(mimes, datas, strict=True)]


def sniff(data: bytes) -> str | None:
    """A small signature table, pure Python: the fallback when libmagic (sniff_all) gives nothing."""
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


_is_attachment = is_attachment
_filename = part_filename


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
    found: list[tuple[Message, bytes, str | None]] = []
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
        found.append((part, data, declared))
        try:
            cs = part.get_content_charset()
        except Exception:  # noqa: BLE001
            cs = None
        charsets.append(cs if cs and _CHARSET.match(cs) else None)
    sniffed_all = sniff_all([data for _, data, _ in found], deadline=deadline)
    out: list[AttachmentInfo] = []
    for idx, ((part, data, declared), sniffed) in enumerate(zip(found, sniffed_all, strict=True)):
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
    resource.setrlimit(resource.RLIMIT_NPROC, (0, 0))  # no child processes or threads (seccomp denies them too)


_ENV = {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8", "PYTHONIOENCODING": "utf-8"}


def _worker_cmd(kind: str, charset: str | None) -> list[str]:
    return [sys.executable, "-E", "-P", str(WORKER), kind, charset or ""]


MAX_WORKER_OUT = 4 * 1024 * 1024  # bytes of worker stdout (200k chars as JSON fit) and of stderr kept


def _kill(p: subprocess.Popen) -> None:
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        p.kill()


def _spawn(cmd: list[str], data: bytes, timeout: float) -> tuple[int, bytes, bytes]:
    """Run the worker in its own session under rlimits, feed it data, read at most MAX_WORKER_OUT bytes of each
    output (a compromised worker can't flood the VM's memory). On timeout kill its whole process group and raise
    subprocess.TimeoutExpired; past the output cap kill it and return -9. Raises OSError/ValueError if it can't
    start."""
    p = subprocess.Popen(  # noqa: S603 - fixed argv, no shell; data goes through stdin
        cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=_ENV,
        preexec_fn=_limits, start_new_session=True,  # noqa: PLW1509
    )
    end = time.monotonic() + timeout
    out_fd, err_fd = p.stdout.fileno(), p.stderr.fileno()
    bufs: dict[int, bytearray] = {out_fd: bytearray(), err_fd: bytearray()}
    view, sent = memoryview(data), 0
    sel = selectors.DefaultSelector()
    try:
        if data:
            os.set_blocking(p.stdin.fileno(), False)
            sel.register(p.stdin, selectors.EVENT_WRITE)
        else:
            p.stdin.close()
        sel.register(p.stdout, selectors.EVENT_READ)
        sel.register(p.stderr, selectors.EVENT_READ)
        while sel.get_map():
            left = end - time.monotonic()
            if left <= 0:
                _kill(p)
                p.wait()
                raise subprocess.TimeoutExpired(cmd, timeout)
            for key, _ in sel.select(left):
                if key.fileobj is p.stdin:
                    try:
                        sent += os.write(p.stdin.fileno(), view[sent : sent + 65536])
                    except BrokenPipeError:
                        sent = len(data)
                    if sent >= len(data):
                        sel.unregister(p.stdin)
                        p.stdin.close()
                    continue
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    sel.unregister(key.fileobj)
                    continue
                buf = bufs[key.fd]
                buf += chunk
                if len(buf) > MAX_WORKER_OUT:
                    _kill(p)
                    p.wait()
                    return -9, b"", b""
    finally:
        sel.close()
        for f in (p.stdin, p.stdout, p.stderr):
            if f and not f.closed:
                f.close()
    try:
        rc = p.wait(max(0.1, end - time.monotonic()))
    except subprocess.TimeoutExpired:
        _kill(p)
        p.wait()
        raise
    return rc, bytes(bufs[out_fd]), bytes(bufs[err_fd])


def run_worker(kind: str, data: bytes, charset: str | None = None,
               timeout: float = TIMEOUT_S) -> tuple[TextStatus, str]:
    """Run extract/worker.py under rlimits with a wall-clock timeout (at most TIMEOUT_S). Never raises."""
    if charset and not _CHARSET.match(charset):
        charset = None
    try:
        rc, stdout, stderr = _spawn(_worker_cmd(kind, charset), data, min(TIMEOUT_S, timeout))
    except subprocess.TimeoutExpired:
        return "not_read_too_large", ""
    except (OSError, ValueError):
        return "error", ""
    if rc != 0:
        # Killed by the CPU limit (SIGXCPU/SIGKILL) or out of memory counts as over the limit.
        if rc in (-9, -24) or b"MemoryError" in stderr[-2000:]:
            return "not_read_too_large", ""
        return "error", ""
    try:
        res = json.loads(stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return "error", ""
    if not isinstance(res, dict):  # a compromised worker may print any JSON (D116)
        return "error", ""
    if res.get("status") == "too_large":
        return "not_read_too_large", ""
    if res.get("status") == "truncated" and isinstance(res.get("text"), str):
        return "not_read_too_large", res["text"]  # partial text still goes to the analysis
    if res.get("status") != "read" or not isinstance(res.get("text"), str):
        return "error", ""
    return "read", res["text"]
