"""Original sender, send time, week and innermost body (PRD PER-1/2, BRN-2, §8.1; mail-forensics skill).

Order, first match wins: attached forward (message/rfc822, depth <= 3) > inline forward (deepest separator)
> auto-forward (X-Forwarded-For/-To) > direct. All input is hostile: this never raises on bad mail.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, date, datetime, timedelta, timezone, tzinfo
from email import message_from_bytes, policy
from email.message import EmailMessage, Message
from email.parser import BytesHeaderParser
from email.utils import parseaddr, parsedate_to_datetime
from typing import NamedTuple

from forensics.htmltext import MAX_HIDDEN, html_texts, html_to_text
from forensics.model import Attribution, AttributionMethod, DateSource

UNKNOWN = "unknown@invalid"
MAX_DEPTH = 3  # attached-forward recursion (skill)
MAX_BODY = 1_000_000  # chars of one body parsed for forwards / HTML (hostile-input bound)
MAX_HEADER = 4096  # chars of one header value parsed
MAX_PART_DEPTH = 20
MAX_PARTS = 1000
FWD_HEADER_LINES = 40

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
        return "" if v is None else str(v)[:MAX_HEADER]
    except Exception:  # noqa: BLE001 - malformed header: fall back to the raw value
        for k, v in msg.raw_items() if hasattr(msg, "raw_items") else msg.items():
            if k.lower() == name.lower():
                return str(v)[:MAX_HEADER]
        return ""


def _header_all(msg: Message, name: str) -> list[str]:
    try:
        return [str(v)[:MAX_HEADER] for v in (msg.get_all(name) or [])[:50]]
    except Exception:  # noqa: BLE001
        return []


def parse_address(value: str) -> tuple[str, str | None]:
    """(lower-cased addr-spec or 'unknown@invalid', display name or None)."""
    value = (value or "")[:MAX_HEADER]
    try:
        name, addr = parseaddr(value)
    except Exception:  # noqa: BLE001
        name, addr = "", ""
    raw = (addr or "").strip()
    addr = raw.lower()
    if not any(c.isspace() for c in raw) and (any(_bad_char(c) for c in raw) or _folds_to_ascii(raw)):
        # parseaddr isolated an address and it holds an invisible/control char, or lower() would turn a non-ASCII
        # char into ASCII (KELVIN SIGN -> k): never look for a shorter or look-alike address in it (`bo\u200bb@x`
        # must not become b@x, another person). UNKNOWN; the operator names it (D124, D125).
        return UNKNOWN, (name.strip() or None)
    if not _valid_addr(addr):
        at = value.find("@")
        lo = max(0, at - 128)
        m = _ADDR.search(value, lo, at + 256) if at >= 0 else None
        if m and not (_starts_clean(value[m.start() - 1:m.start()]) and _ends_clean(value[m.end():m.end() + 1])):
            m = None  # not delimited on both sides: cut out of a longer address, so not a person (D125)
        addr = m.group(0).lower() if m else ""
        if m and not name:
            name = (value[: m.start()]).strip(" \t<>[]\"'(),:")
            name = re.sub(r"\[?mailto:?$", "", name, flags=re.I).strip(" \t<>[]\"'")
    if not _valid_addr(addr):
        return UNKNOWN, (name.strip() or None)
    return addr, (name.strip() or None)


# The app's ingest rule for person_email (desktop/src-tauri/src/ingest.rs `ok_email`, `people::is_format_char`):
# at most 320 UTF-8 bytes, no control character, none of these invisible ones. A sender the app would refuse
# made it drop the whole mail at ingest, after the VM had already removed UNREAD, so the mail was lost (issue #20,
# D124). The VM refuses at least what the app refuses: also every Cf (format) and Cs (surrogate) character.
MAX_ADDR_BYTES = 320
_APP_FORMAT_CHARS = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x180E, 0x180E), (0x200B, 0x200F), (0x202A, 0x202E),
    (0x2060, 0x2069), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF), (0xE0000, 0xE007F),
)


def _bad_char(c: str) -> bool:
    o = ord(c)
    return unicodedata.category(c) in ("Cc", "Cf", "Cs") or any(lo <= o <= hi for lo, hi in _APP_FORMAT_CHARS)


# A fallback match counts only between these delimiters (or the value's start/end), so it is never a piece of a
# longer address cut at a char the regex doesn't take (NBSP, U+2028, é, ZWSP, the search window; D125).
_LEFT_DELIMS = frozenset(" \t\r\n<>[]\"'(),:;")
_RIGHT_DELIMS = _LEFT_DELIMS | {".", "!", "?"}  # `dana@x.com.` ends a sentence; _ADDR already took any `.label`


def _starts_clean(left: str) -> bool:
    return not left or left in _LEFT_DELIMS


def _ends_clean(right: str) -> bool:
    return not right or right in _RIGHT_DELIMS


def _folds_to_ascii(addr: str) -> bool:
    """True if lower() maps a non-ASCII char of addr to ASCII (U+212A KELVIN SIGN -> 'k'): a look-alike (D125)."""
    return not addr.isascii() and any(not c.isascii() and c.lower().isascii() for c in addr)


def _valid_addr(addr: str) -> bool:
    if addr.count("@") != 1 or any(c.isspace() or _bad_char(c) for c in addr):
        return False
    if len(addr.encode("utf-8")) > MAX_ADDR_BYTES:  # no surrogates left (checked above), so this can't raise
        return False
    local, domain = addr.split("@")
    return bool(local) and "." in domain and not domain.startswith(".") and not domain.endswith(".")


def parse_date(value: str, local_tz: tzinfo | None = None) -> datetime | None:
    """tz-aware datetime or None.

    RFC 5322 dates: their own offset (-0000 = UTC). Free-form forward dates ("Sent:", Apple, Gmail "at"): a
    trailing GMT+2 / UTC-05:00 / +0200 is the offset; with no zone at all they are the forwarder's local time,
    taken as the operator zone (local_tz; None = process local zone), not UTC.
    """
    value = (value or "").strip()
    if not value:
        return None
    dt: datetime | None = None
    try:
        dt = parsedate_to_datetime(value)
        if dt is not None and dt.tzinfo is None:
            # naive = RFC "-0000" (UTC); otherwise the zone text wasn't understood: parse it below instead
            dt = dt.replace(tzinfo=UTC) if re.search(r"-0000\s*(\(.*\))?$", value) else None
    except Exception:  # noqa: BLE001
        dt = None
    if dt is None:
        cleaned = re.sub(r"\s+", " ", value.replace("\u202f", " ")).strip()
        offset = None
        m = re.search(r"\s*(?:GMT|UTC)?\s*([+-])(\d{1,2})(?::?(\d{2}))?$", cleaned)
        if m and (m.group(3) or len(m.group(2)) <= 2):
            hours, minutes = int(m.group(2)), int(m.group(3) or 0)
            if hours <= 14 and minutes < 60:
                sign = -1 if m.group(1) == "-" else 1
                offset = timezone(sign * timedelta(hours=hours, minutes=minutes))
                cleaned = cleaned[: m.start()].strip()
        cleaned = re.sub(r"\s*(?:GMT|UTC)$", "", cleaned)
        if re.search(r"(?:GMT|UTC)$", value.strip()):
            offset = offset or UTC
        for fmt in _OUTLOOK_DATES:
            try:
                dt = datetime.strptime(cleaned, fmt)  # noqa: DTZ007 - zone handled just below
                break
            except ValueError:
                continue
        if dt is not None:
            if offset is not None:
                dt = dt.replace(tzinfo=offset)
            elif local_tz is not None:
                dt = dt.replace(tzinfo=local_tz)
            else:
                dt = dt.astimezone()  # naive -> process local zone (TZ from the host)
    if dt is None:
        return None
    try:
        dt.astimezone(UTC)
    except (OverflowError, ValueError):
        return None
    return dt


def week_start_of(local_dt: datetime) -> date:
    """The Sunday on or before the local date (BRN-2). Python weekday(): Mon=0 ... Sun=6."""
    d = local_dt.date()
    return d - timedelta(days=(d.weekday() + 1) % 7)


MAX_HEADER_BLOCK = 256_000  # bytes of the top header block kept in headers_text (D7)


def headers_text(raw: bytes) -> str:
    """Top-level header block exactly as received (folding kept), lines CRLF-joined, no trailing CRLF."""
    head = raw[:MAX_HEADER_BLOCK]  # a mail with no blank line must not turn its whole body into "headers"
    m = re.search(rb"\r?\n\r?\n", head)
    block = head[: m.start()] if m else head
    lines = re.split(rb"\r\n|\n|\r", block)
    return "\r\n".join(line.decode("utf-8", errors="replace") for line in lines)


# ---------------------------------------------------------------- body helpers


_SLOW_ENCODED_WORD = re.compile(rb"=\?(?:x-)?(?:punycode|idna)\?", re.I)


def parse_message(raw: bytes) -> tuple[Message, bool]:
    """(message, fully parsed). A MIME structure too deep for the stdlib parser (RecursionError) falls back to
    headers only, with the raw body as one text payload, so the mail is still stored and matched. Encoded-words
    in punycode/idna (quadratic to decode) are read as utf-8 instead. The stored raw eml is not changed."""
    if _SLOW_ENCODED_WORD.search(raw):
        raw = _SLOW_ENCODED_WORD.sub(b"=?utf-8?", raw)
    try:
        return message_from_bytes(raw, policy=policy.default), True
    except RecursionError:
        msg = BytesHeaderParser(policy=policy.default).parsebytes(raw)
        m = re.search(rb"\r?\n\r?\n", raw)
        body = raw[m.end():] if m else b""
        flat = EmailMessage(policy=policy.default)
        for k, v in msg.raw_items():
            if k.lower() not in ("content-type", "content-transfer-encoding", "mime-version"):
                try:
                    flat[k] = v
                except Exception:  # noqa: BLE001,S112 - unusable header: skip it
                    continue
        flat.set_content(body[:MAX_BODY].decode("utf-8", errors="replace"))
        return flat, False


def iter_parts(msg: Message) -> list[Message]:
    """msg.walk() without recursion: depth <= MAX_PART_DEPTH, at most MAX_PARTS parts (nested-MIME bombs)."""
    out: list[Message] = []
    todo: list[tuple[Message, int]] = [(msg, 0)]
    while todo and len(out) < MAX_PARTS:
        part, depth = todo.pop()
        out.append(part)
        if depth >= MAX_PART_DEPTH or not part.is_multipart():
            continue
        payload = part.get_payload()
        if isinstance(payload, list):
            todo.extend((p, depth + 1) for p in reversed(payload[:MAX_PARTS]) if isinstance(p, Message))
    return out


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
            for p in iter_parts(msg):
                if p.get_content_maintype() == "text" and not p.get_filename():
                    part = p
                    break
        elif msg.get_content_maintype() == "text":
            part = msg
    if part is None:
        return ""
    text = _part_text(part)[:MAX_BODY]
    if part.get_content_subtype() == "html":
        text = html_to_text(text)
    return text.replace("\r\n", "\n").replace("\r", "\n").strip()


MAX_SCAN = 200_000  # chars of raw text-part content kept for the INJ-1 scan (rules/injection.MAX_FIELD)
MAX_VISIBLE = 4 * MAX_BODY  # chars of text-part input read in full, over all parts (AN-8)
PART_HEAD = 4_000  # chars every later part still contributes once MAX_VISIBLE is spent: none is skipped
MAX_ALT_DEDUPE = 10  # alternatives compared pairwise; a larger group is kept whole
_ANGLE_URL = re.compile(r"<(?:https?://|mailto:)[^<>\s]{0,2000}>", re.I)  # Gmail's plain copy of a link
_WS = re.compile(r"\s+")


class BodyTexts(NamedTuple):
    rules: str  # AN-8, for keywords, areas and INJ: every text part's visible text, every alternative, no dedupe
    visible: str  # AN-8, for the model: the same with alternatives that only repeat another dropped (budget)
    raw: str  # INJ-1: every text part decoded but not converted (HTML source included), at most MAX_SCAN chars
    hidden: str  # INJ-1: the text the HTML parts hide from a reader, at most MAX_HIDDEN chars
    from_name: str  # INJ-1: the top-level From display name (attribution's name is the inner sender's)


def part_filename(part: Message) -> str | None:
    """The part's file name; on a malformed parameter, the raw filename/name param, else None."""
    try:
        return part.get_filename()
    except Exception:  # noqa: BLE001 - malformed parameter: try the raw params, else no name
        try:
            params = part.get_params(header="content-disposition") or part.get_params() or []
            return next((str(v) for k, v in params if k in ("filename", "name")), None)
        except Exception:  # noqa: BLE001
            return None


def is_attachment(part: Message) -> bool:
    """A file to keep and burn (extract.collect) as opposed to mail text (body_texts). One predicate for both,
    so no part is read twice or missed: text/plain or text/html with no file name and no `attachment`
    disposition is mail text; any other leaf (calendar, vcard, images...) is a file."""
    ctype = part.get_content_type()
    if part.is_multipart() or ctype == "message/rfc822":
        return False
    try:
        disposition = (part.get_content_disposition() or "").lower()
    except Exception:  # noqa: BLE001
        disposition = ""
    if part_filename(part) or disposition == "attachment":
        return True
    return ctype not in ("text/plain", "text/html")


def _text_parts(msg: Message) -> list[tuple[Message, int | None]]:
    """Body text parts in MIME order with their alternative group: the index of the nearest multipart/alternative
    ancestor inside the same message (None if there is none). Bounded like iter_parts()."""
    out: list[tuple[Message, int | None]] = []
    todo: list[tuple[Message, int, int | None]] = [(msg, 0, None)]
    seen = 0
    while todo and seen < MAX_PARTS:
        part, depth, group = todo.pop()
        seen += 1
        if not part.is_multipart():
            try:
                if not is_attachment(part):
                    out.append((part, group))
            except Exception:  # noqa: BLE001,S112 - unreadable part: extract keeps its bytes
                continue
            continue
        if depth >= MAX_PART_DEPTH:
            continue
        ctype = part.get_content_type()
        if ctype == "multipart/alternative":
            group = seen
        elif ctype == "message/rfc822":
            group = None  # a forwarded message is never an alternative of the text around it
        payload = part.get_payload()
        if isinstance(payload, list):
            todo.extend((p, depth + 1, group) for p in reversed(payload[:MAX_PARTS]) if isinstance(p, Message))
    return out


def _key(text: str) -> str:
    """Comparison key for alternatives: the rules' normalize() (zero-width, marks, case, spacing), Gmail's
    <link> copies dropped."""
    from rules.match import normalize

    return f" {_WS.sub(' ', normalize(_ANGLE_URL.sub(' ', text))).strip()} "


def _dedupe_alternatives(texts: list[tuple[str, int | None]]) -> list[str]:
    """For the prompt only: drop an alternative whose normalized text is a substring of another alternative's in
    the same group (Gmail's plain and HTML copies of one text). The dropped text is wholly inside a kept one."""
    groups: dict[int, list[int]] = {}
    for i, (_, g) in enumerate(texts):
        if g is not None:
            groups.setdefault(g, []).append(i)
    drop: set[int] = set()
    for members in groups.values():
        if len(members) < 2 or len(members) > MAX_ALT_DEDUPE:
            continue
        keys = {i: _key(texts[i][0]) for i in members}
        for i in members:
            for j in members:
                if i != j and j not in drop and keys[i] in keys[j] and (keys[i] != keys[j] or j < i):
                    drop.add(i)
                    break
    return [t for i, (t, _) in enumerate(texts) if i not in drop and t]


def body_texts(raw: bytes) -> BodyTexts:
    """The mail's whole visible text (AN-8) and the INJ-1 scan inputs, from one walk. Never raises on hostile
    input: whatever was read before an error is kept.

    Every text/plain and text/html part that isn't an attachment (forwarded messages included), HTML converted
    with html_to_text, and the whole part, so a forwarder's note above a (real or fake) forward line is kept.
    Parts are read in full up to MAX_VISIBLE chars in all; after that each part still gives its first PART_HEAD
    chars, so one huge part can't push the others out. `rules` keeps every alternative; `visible` drops an
    alternative that only repeats another. Attribution and the disc text use the innermost body
    (Attribution.body_text); the caller adds it to the rules text too."""
    texts: list[tuple[str, int | None]] = []
    raw_parts: list[str] = []
    hidden: list[str] = []
    n_in = n_raw = n_hidden = 0
    from_name = ""
    try:
        msg, _ = parse_message(raw)
        from_name = parse_address(_header(msg, "From"))[1] or ""
        for part, group in _text_parts(msg):
            limit = MAX_VISIBLE - n_in if n_in < MAX_VISIBLE else PART_HEAD
            text = _part_text(part, max(limit, PART_HEAD))
            n_in += len(text)
            if n_raw < MAX_SCAN:
                raw_parts.append(text[: MAX_SCAN - n_raw])
                n_raw += len(raw_parts[-1])
            if part.get_content_subtype() == "html":
                text, h = html_texts(text)
                if h and n_hidden < MAX_HIDDEN:
                    hidden.append(h[: MAX_HIDDEN - n_hidden])
                    n_hidden += len(hidden[-1])
            texts.append((text.replace("\r\n", "\n").replace("\r", "\n").strip(), group))
    except Exception:  # noqa: BLE001,S110 - hostile MIME: keep what was read so far
        pass
    return BodyTexts("\n\n".join(t for t, _ in texts if t), "\n\n".join(_dedupe_alternatives(texts)),
                     "\n".join(raw_parts), " ".join(hidden), from_name)


# Body charsets are decoded only with real text codecs: bytes->bytes codecs (hex, zlib, rot13...) fail, and
# punycode/idna decode in quadratic time (one mail could stall the run past its 9-minute limit).
_BAD_CHARSETS = {"punycode", "idna"}


def safe_charset(name: str | None) -> str:
    """A text codec name for decoding mail bytes: the declared one if it is safe, else utf-8."""
    import codecs

    try:
        info = codecs.lookup(name or "utf-8")
    except (LookupError, TypeError, ValueError):
        return "utf-8"
    if not getattr(info, "_is_text_encoding", True) or info.name in _BAD_CHARSETS:
        return "utf-8"
    return info.name


def _part_text(part: Message, limit: int = MAX_BODY) -> str:
    """The part's text, at most `limit` chars: transfer-decoded bytes cut to 4 x limit before the charset decode
    (bounded time on a huge part), safe charsets only."""
    try:
        payload = part.get_payload(decode=True)
        if not isinstance(payload, bytes):
            payload = part.get_payload()
            return payload[:limit] if isinstance(payload, str) else ""
    except Exception:  # noqa: BLE001 - hostile part: no text
        return ""
    try:
        charset = part.get_content_charset()
    except Exception:  # noqa: BLE001
        charset = None
    return payload[: 4 * limit].decode(safe_charset(charset), errors="replace")[:limit]


def _inline_forward(body: str) -> tuple[str, str | None, str, str] | None:
    """Deepest inline forward with a parseable sender: (email, display name, date text, inner body).

    Linear: only the FWD_HEADER_LINES lines after each separator are inspected; the rest is sliced once.
    """
    seps = list(_SEP.finditer(body))[-200:]
    for sep in reversed(seps):
        pos = sep.end()
        fields: dict[str, str] = {}
        seen_field = False
        for _ in range(FWD_HEADER_LINES):
            if pos > len(body):
                break
            nl = body.find("\n", pos)
            end = len(body) if nl < 0 else nl
            line = body[pos:end]
            nxt = end + 1
            if not line.strip():
                if seen_field:
                    pos = nxt
                    break
                pos = nxt
                continue
            m = _FIELD.match(line[:MAX_HEADER])
            if not m:
                break
            seen_field = True
            fields.setdefault(m.group(1).lower(), m.group(2).strip())
            pos = nxt
        from_value = next((v for k, v in fields.items() if k in _FROM_KEYS), "")
        email_addr, name = parse_address(from_value)
        if email_addr == UNKNOWN and "@" not in from_value:
            continue  # no sender address here: a shallower block (or the forwarder) is the sender
        # An address the app would refuse (D124) or can't parse still marks a forward: its sender is UNKNOWN, never
        # the forwarder, so forwarded text isn't filed (and burned) under them (code review of D124; D125).
        date_text = next((v for k, v in fields.items() if k in _DATE_KEYS), "")
        rest = body[pos:].split("\n")
        inner = "\n".join(line[2:] if line.startswith("> ") else line for line in rest)
        return email_addr, name, date_text, inner.strip()
    return None


def _attached_original(msg: Message, depth: int = 0) -> Message | None:
    """The innermost message/rfc822 part (depth limit MAX_DEPTH)."""
    if depth >= MAX_DEPTH or not msg.is_multipart():
        return None
    for part in iter_parts(msg):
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
    msg, _ = parse_message(raw)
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
            inner_date = date_text
            person, name, date_text, body = deeper
            if parse_date(date_text, tz) is None:
                date_text = inner_date  # the attached original's own Date beats the forward time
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

    sent, source = _send_time(date_text, msg, internal_date_ms, tz)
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


def _send_time(date_text: str, msg: Message, internal_date_ms: int | None,
               tz: tzinfo | None = None) -> tuple[datetime, DateSource]:
    """Original Date -> Gmail internalDate -> top Received time (fixture stand-in) -> top Date -> now."""
    dt = parse_date(date_text, tz)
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
