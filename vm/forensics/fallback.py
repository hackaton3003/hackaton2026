"""Best-effort text of a mail that broke the normal parser, for the poison-mail row (main.write_minimal, D28/D58).

No `email` package: the mail already broke it. Regexes and slices only, every step bounded, never raises. Text
parts are decoded (base64 / quoted-printable, their charset), HTML goes through html_texts(), non-text parts are
skipped, nested multiparts are flattened by splitting on every boundary-like line. So the keyword, area and INJ
rules see the words a reader would, not base64 (PR #12 item 8, IMP-3).
"""

from __future__ import annotations

import binascii
import codecs
import quopri
import re
from email.header import decode_header, make_header
from typing import NamedTuple

from forensics.htmltext import html_texts

MAX_IN = 1_000_000  # bytes of the raw mail looked at
MAX_OUT = 200_000  # chars of decoded text kept
MAX_CHUNKS = 200
_BLANK = re.compile(rb"\r?\n\r?\n")
_DELIM = re.compile(rb"(?m)^--[^\r\n]{1,200}\r?$")
_CTE = re.compile(rb"(?im)^content-transfer-encoding:[ \t]*([\w-]{1,40})")
_CTYPE = re.compile(rb"(?im)^content-type:[ \t]*([\w.+-]{1,60}/[\w.+-]{1,60})")
_CHARSET = re.compile(rb"""(?i)charset[ \t]*=[ \t]*["']?([A-Za-z0-9._:-]{1,40})""")
_DISPOSITION_ATT = re.compile(rb"(?im)^content-disposition:[ \t]*attachment|^content-[\w-]{1,30}:[^\r\n]{0,500}name=")
_SUBJECT = re.compile(rb"(?im)^subject:[ \t]*([^\r\n]{0,300})")
_B64_JUNK = re.compile(rb"[^A-Za-z0-9+/]")


class FallbackTexts(NamedTuple):
    subject: str
    visible: str  # decoded text parts, HTML converted
    raw: str  # decoded text parts, HTML as source (INJ-1 raw_body)
    hidden: str  # hidden HTML text (INJ-1)


def _decode(data: bytes, cte: bytes, charset: bytes | None) -> str:
    cte = cte.lower()
    try:
        if cte == b"base64":
            clean = _B64_JUNK.sub(b"", data)
            data = binascii.a2b_base64(clean[: len(clean) // 4 * 4])
        elif cte == b"quoted-printable":
            data = quopri.decodestring(data)
    except (binascii.Error, ValueError):
        pass  # keep the encoded bytes: still better than nothing for the rules
    name = (charset or b"utf-8").decode("ascii", "replace")
    try:
        codecs.lookup(name)
    except LookupError:
        name = "utf-8"
    return data.decode(name, errors="replace")


def _subject(head: bytes) -> str:
    m = _SUBJECT.search(head)
    if not m:
        return ""
    value = m.group(1).decode("utf-8", "replace")
    try:
        return " ".join(str(make_header(decode_header(value))).split())[:300]
    except Exception:  # noqa: BLE001 - a broken encoded-word: keep it as written
        return " ".join(value.split())[:300]


def fallback_texts(raw: bytes) -> FallbackTexts:
    raw = raw[:MAX_IN]
    m = _BLANK.search(raw)
    head, body = (raw[: m.start()], raw[m.end():]) if m else (raw, b"")
    subject = _subject(head)
    visible: list[str] = []
    source: list[str] = []
    hidden: list[str] = []
    n = 0
    try:
        top_type = _CTYPE.search(head)
        if top_type and top_type.group(1).lower().startswith(b"multipart/"):
            chunks = _DELIM.split(body, maxsplit=MAX_CHUNKS)
            parts = []
            for chunk in chunks[1:]:  # chunks[0] is the preamble
                pm = _BLANK.search(chunk)
                parts.append((chunk[: pm.start()], chunk[pm.end():]) if pm else (chunk, b""))
        else:
            parts = [(head, body)]
        for phead, pbody in parts:
            if n >= MAX_OUT:
                break
            ctype = _CTYPE.search(phead)
            mime = ctype.group(1).lower() if ctype else b"text/plain"
            if not mime.startswith(b"text/") or _DISPOSITION_ATT.search(phead):
                continue  # multipart containers, files, pictures
            cte = _CTE.search(phead)
            cs = _CHARSET.search(phead)
            text = _decode(pbody, cte.group(1) if cte else b"7bit", cs.group(1) if cs else None)[: MAX_OUT - n]
            n += len(text)
            source.append(text)
            if mime == b"text/html":
                text, h = html_texts(text)
                if h:
                    hidden.append(h)
            visible.append(text.strip())
    except Exception:  # noqa: BLE001,S110 - hostile input: keep what was decoded so far
        pass
    if not visible and not source:  # nothing recognizable: the raw body as text, like before
        text = body[:MAX_OUT].decode("utf-8", errors="replace")
        visible, source = [text], [text]
    return FallbackTexts(subject, "\n\n".join(t for t in visible if t), "\n".join(source), " ".join(hidden))
