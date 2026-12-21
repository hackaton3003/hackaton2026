"""Original sender, send time, week and innermost body (PRD PER-1/2, BRN-2, §8.1; mail-forensics skill).

Order, first match wins: attached forward (message/rfc822, depth <= 3) > inline forward (deepest separator)
> auto-forward (X-Forwarded-For/-To) > direct. All input is hostile: this never raises on bad mail.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta, tzinfo
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.utils import parseaddr, parsedate_to_datetime

from forensics.htmltext import html_to_text
from forensics.model import Attribution, AttributionMethod, DateSource

UNKNOWN = "unknown@invalid"
MAX_DEPTH = 3

# Forward separators (Gmail, Outlook, Apple Mail; English, Hebrew, Arabic). One line each.
_SEP = re.compile(
    r"^[ \t>]*(?:"
    r"-{3,}\s*(?:Forwarded message|Original Message|הודעה שהועברה|ההודעה המקורית|הודעה מקורית|הודעה מועברת"
    r"|الرسالة المعاد توجيهها|رسالة معاد توجيهها|الرسالة الأصلية|رسالة مُعاد توجيهها)\s*-{3,}"
    r"|Begin forwarded message:|תחילת הודעה שהועברה:"
    r"|_{10,}"
    r")[ \t]*$",
    re.M | re.I,
)
_FIELD = re.compile(
    r"^[ \t>]*\*?(From|Date|Sent|To|Cc|Subject|מאת|תאריך|נשלח|אל|עותק|נושא|من|التاريخ|تاريخ|أرسلت|إلى|نسخة|الموضوع)"
    r"\s*:\*?[ \t]*(.*)$",
    re.I,
)
_FROM_KEYS = {"from", "מאת", "من"}
_DATE_KEYS = {"date", "sent", "תאריך", "נשלח", "التاريخ", "تاريخ", "أرسلت"}
_ADDR = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_OUTLOOK_DATES = (
    "%A, %B %d, %Y %I:%M %p",
    "%A, %B %d, %Y %H:%M",
    "%A, %d %B %Y %H:%M",
    "%A, %d %B, %Y %H:%M",
    "%d %B %Y %H:%M",
    "%B %d, %Y at %I:%M:%S %p",
    "%B %d, %Y at %I:%M %p",
    "%a, %b %d, %Y at %I:%M %p",
    "%a, %b %d, %Y, %I:%M %p",
    "%d/%m/%Y %H:%M",
)


# ---------------------------------------------------------------- header helpers


def _header(msg: Message, name: str) -> str:
    try:
        v = msg.get(name)
        return "" if v is None else str(v)
    except Exception:  # noqa: BLE001 - malformed header: fall back to the raw value
        for k, v in msg.raw_items() if hasattr(msg, "raw_items") else msg.items():
            if k.lower() == name.lower():
                return str(v)
        return ""


def _header_all(msg: Message, name: str) -> list[str]:
    try:
        return [str(v) for v in (msg.get_all(name) or [])]
    except Exception:  # noqa: BLE001
        return []


def parse_address(value: str) -> tuple[str, str | None]:
    """(lower-cased addr-spec or 'unknown@invalid', display name or None)."""
    try:
        name, addr = parseaddr(value or "")
    except Exception:  # noqa: BLE001
        name, addr = "", ""
    addr = (addr or "").strip().lower()
    if not _valid_addr(addr):
        m = _ADDR.search(value or "")
        addr = m.group(0).lower() if m else ""
        if m and not name:
            name = (value[: m.start()]).strip(" \t<>[]\"'(),:")
            name = re.sub(r"\[?mailto:?$", "", name, flags=re.I).strip(" \t<>[]\"'")
    if not _valid_addr(addr):
        return UNKNOWN, (name.strip() or None)
    return addr, (name.strip() or None)


def _valid_addr(addr: str) -> bool:
    if addr.count("@") != 1 or any(c.isspace() for c in addr):
        return False
    local, domain = addr.split("@")
    return bool(local) and "." in domain and not domain.startswith(".") and not domain.endswith(".")


def parse_date(value: str) -> datetime | None:
    """tz-aware datetime or None. Naive or -0000 dates are taken as UTC."""
    value = (value or "").strip()
    if not value:
        return None
    dt: datetime | None = None
    try:
        dt = parsedate_to_datetime(value)
    except Exception:  # noqa: BLE001
        dt = None
    if dt is None:
        cleaned = re.sub(r"\s+", " ", value.replace("\u202f", " ")).strip()
        cleaned = re.sub(r"\s*(GMT|UTC)?[+-]\d{1,2}(:?\d{2})?$", "", cleaned)
        for fmt in _OUTLOOK_DATES:
            try:
                dt = datetime.strptime(cleaned, fmt)  # noqa: DTZ007 - no zone in the text; taken as UTC below
                break
            except ValueError:
                continue
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    try:
        dt.astimezone(UTC)
    except (OverflowError, ValueError):
        return None
    return dt


def week_start_of(local_dt: datetime) -> date:
    """The Sunday on or before the local date (BRN-2). Python weekday(): Mon=0 ... Sun=6."""
    d = local_dt.date()
    return d - timedelta(days=(d.weekday() + 1) % 7)


def headers_text(raw: bytes) -> str:
    """Top-level header block exactly as received (folding kept), lines CRLF-joined, no trailing CRLF."""
    m = re.search(rb"\r?\n\r?\n", raw)
    block = raw[: m.start()] if m else raw
    lines = re.split(rb"\r\n|\n|\r", block)
    return "\r\n".join(line.decode("utf-8", errors="replace") for line in lines)


# ---------------------------------------------------------------- body helpers


def body_of(msg: Message) -> str:
    """Plain-text body of one message (not its attachments); HTML converted to text if there is no plain part."""
    part = None
    if isinstance(msg, EmailMessage):
        try:
            part = msg.get_body(preferencelist=("plain", "html"))
        except Exception:  # noqa: BLE001
            part = None
    if part is None:
        if msg.is_multipart():
            for p in msg.walk():
                if p.get_content_maintype() == "text" and not p.get_filename():
                    part = p
                    break
        elif msg.get_content_maintype() == "text":
            part = msg
    if part is None:
        return ""
    text = _part_text(part)
    if part.get_content_subtype() == "html":
        text = html_to_text(text)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


def _part_text(part: Message) -> str:
    try:
        content = part.get_content()  # type: ignore[attr-defined]
        if isinstance(content, str):
            return content
    except Exception:  # noqa: BLE001,S110 - unknown charset or bad encoding: decode the bytes ourselves
        pass
    payload = part.get_payload(decode=True)
    if not isinstance(payload, bytes):
        return ""
    charset = part.get_content_charset() or "utf-8"
    try:
        return payload.decode(charset, errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _inline_forward(body: str) -> tuple[str, str | None, str, str] | None:
    """Deepest inline forward with a parseable sender: (email, display name, date text, inner body)."""
    seps = list(_SEP.finditer(body))
    for sep in reversed(seps):
        rest = body[sep.end():].lstrip("\r\n").split("\n")
        fields: dict[str, str] = {}
        i = 0
        while i < len(rest) and not rest[i].strip():
            i += 1
        while i < len(rest):
            m = _FIELD.match(rest[i])
            if not m:
                break
            fields.setdefault(m.group(1).lower(), m.group(2).strip())
            i += 1
        from_value = next((v for k, v in fields.items() if k in _FROM_KEYS), "")
        email_addr, name = parse_address(from_value)
        if email_addr == UNKNOWN:
            continue
        date_text = next((v for k, v in fields.items() if k in _DATE_KEYS), "")
        inner = "\n".join(line[2:] if line.startswith("> ") else line for line in rest[i:])
        return email_addr, name, date_text, inner.strip()
    return None


def _attached_original(msg: Message, depth: int = 0) -> Message | None:
    """The innermost message/rfc822 part (depth limit MAX_DEPTH)."""
    if depth >= MAX_DEPTH or not msg.is_multipart():
        return None
    for part in msg.walk():
        if part is msg or part.get_content_type() != "message/rfc822":
            continue
        payload = part.get_payload()
        inner = payload[0] if isinstance(payload, list) and payload else None
        if not isinstance(inner, Message):
            continue
        return _attached_original(inner, depth + 1) or inner
    return None


def original_message(msg: Message) -> Message | None:
    """The attached original (for attached forwards), so extraction can skip that part as a mail, not a file."""
    return _attached_original(msg)


# ---------------------------------------------------------------- main entry


def attribute(raw: bytes, internal_date_ms: int | None = None, tz: tzinfo | None = None) -> Attribution:
    """PER-1 attribution. tz = operator zone; None = the process local zone (TZ from the host)."""
    msg = message_from_bytes(raw, policy=policy.default)
    top_email, top_name = parse_address(_header(msg, "From"))
    subject = " ".join(_header(msg, "Subject").split())

    method: AttributionMethod
    via: str | None = None
    date_text = ""
    inner = _attached_original(msg)
    if inner is not None:
        method = "attached"
        via = None if top_email == UNKNOWN else top_email
        person, name = parse_address(_header(inner, "From"))
        date_text = _header(inner, "Date")
        body = body_of(inner)
        deeper = _inline_forward(body)
        if deeper:
            person, name, date_text, body = deeper
    else:
        body = body_of(msg)
        fwd = _inline_forward(body)
        if fwd:
            method = "inline"
            via = None if top_email == UNKNOWN else top_email
            person, name, date_text, body = fwd
        else:
            person, name = top_email, top_name
            date_text = _header(msg, "Date")
            xff = _header(msg, "X-Forwarded-For").strip()
            if xff or _header(msg, "X-Forwarded-To").strip():
                method = "autoforward"
                tok = xff.split()[0] if xff else ""
                addr, _ = parse_address(tok)
                via = None if addr == UNKNOWN else addr
            else:
                method = "direct"

    sent, source = _send_time(date_text, msg, internal_date_ms)
    local = sent.astimezone(tz) if tz is not None else sent.astimezone()
    return Attribution(
        person_email=person,
        display_name_hint=name,
        via_account=via,
        method=method,
        original_sent_at=local,
        date_source=source,
        week_start=week_start_of(local),
        subject=subject,
        headers_text=headers_text(raw),
        body_text=body,
    )


def _send_time(date_text: str, msg: Message, internal_date_ms: int | None) -> tuple[datetime, DateSource]:
    """Original Date -> Gmail internalDate -> top Received time (fixture stand-in) -> top Date -> now."""
    dt = parse_date(date_text)
    if dt is not None:
        return dt, "header"
    if internal_date_ms is not None:
        try:
            return datetime.fromtimestamp(internal_date_ms / 1000, UTC), "gmail_internal"
        except (OverflowError, OSError, ValueError):
            pass
    for received in _header_all(msg, "Received"):
        dt = parse_date(received.rpartition(";")[2])
        if dt is not None:
            return dt, "gmail_internal"
    dt = parse_date(_header(msg, "Date"))
    if dt is not None:
        return dt, "header"
    return datetime.now(UTC), "gmail_internal"
