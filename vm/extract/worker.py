"""Text extraction worker, run ONLY as a subprocess under rlimits by extract.attachments (PRD AN-6).

    python -E -P worker.py <kind> [charset] < bytes  ->  stdout: {"status": "read"|"too_large", "text": "..."}
    python -E -P worker.py sniff < frames           ->  stdout: {"status": "read", "mimes": [str|null, ...]}
    (frames: 4-byte big-endian length + bytes, repeated: the head of each attachment, for libmagic)

Text only: no macros, no viewers, no network, no files written. Any exception exits non-zero (status 'error').
It imports what the kind needs and reads stdin, then installs the seccomp filter (extract/sandbox.py) before it
parses a single byte: from then on it can't open a file, a socket or a process (PR #12 item 3).
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

MAX_PAGES = 50
MAX_CHARS = 200_000
WORDS_PER_PAGE = 500  # DOCX without a page count
MAX_XLSX_ROWS = MAX_PAGES * 50  # XLSX has no pages: about 50 rows per printed page


def _pdf_raw(data: bytes) -> tuple[str, str]:
    """Broken PDF (no xref): literal strings shown with Tj/TJ in plain or Flate content streams, bounded."""
    import re
    import zlib

    if len(re.findall(rb"/Type\s*/Page\b", data)) > MAX_PAGES:
        return "too_large", ""
    streams = [data]
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.S):
        try:
            d = zlib.decompressobj()
            streams.append(d.decompress(m.group(1), 4 * MAX_CHARS))
        except zlib.error:
            continue
    out: list[str] = []
    for s in streams:
        for m in re.finditer(rb"\[((?:[^\]\\]|\\.)*)\]\s*TJ|\(((?:[^)\\]|\\.)*)\)\s*Tj", s, re.S):
            if m.group(1) is not None:
                parts = re.findall(rb"\(((?:[^)\\]|\\.)*)\)", m.group(1), re.S)
                out.append("".join(_pdf_literal(p) for p in parts))
            else:
                out.append(_pdf_literal(m.group(2)))
            if sum(map(len, out)) >= MAX_CHARS:
                break
    return "read", "\n".join(out)


def _pdf_literal(b: bytes) -> str:
    import re

    b = re.sub(rb"\\([nrtbf()\\])", lambda m: {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"", b"f": b""}.get(
        m.group(1), m.group(1)), b)
    return b.decode("latin-1")


def _pdf(data: bytes) -> tuple[str, str]:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        n_pages = len(reader.pages)
    except (PdfReadError, Exception):  # noqa: BLE001 - any broken PDF: raw fallback (still in the sandbox)
        return _pdf_raw(data)
    if n_pages > MAX_PAGES:
        return "too_large", ""
    out: list[str] = []
    size = 0
    try:
        for page in reader.pages:
            t = page.extract_text() or ""
            out.append(t)
            size += len(t)
            if size >= MAX_CHARS:
                break
    except Exception:  # noqa: BLE001
        raw_status, raw_text = _pdf_raw(data)
        return raw_status, ("\n".join(out) + "\n" + raw_text).strip()
    return "read", "\n".join(out)


def _docx(data: bytes) -> tuple[str, str]:
    import re
    import zipfile

    m = None
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if "docProps/app.xml" in z.namelist():
            m = re.search(rb"<Pages>(\d+)</Pages>", z.read("docProps/app.xml")[:65536])
            if m and int(m.group(1)) > MAX_PAGES:
                return "too_large", ""
    from docx import Document

    has_pages = bool(m)
    doc = Document(io.BytesIO(data))
    out = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            out.append("\t".join(cell.text for cell in row.cells))
    text = "\n".join(out)
    if not has_pages and len(text.split()) > MAX_PAGES * WORDS_PER_PAGE:
        return "too_large", ""  # no <Pages> in app.xml: estimate pages from the word count
    return "read", text


def _xlsx(data: bytes) -> tuple[str, str]:
    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    out: list[str] = []
    size = rows = 0
    try:
        for ws in wb.worksheets:
            out.append(f"# {ws.title}")
            for row in ws.iter_rows(values_only=True):
                rows += 1
                if rows > MAX_XLSX_ROWS:
                    return "too_large", ""
                line = "\t".join("" if v is None else str(v) for v in row).rstrip("\t")
                if line:
                    out.append(line)
                    size += len(line)
                if size >= MAX_CHARS:
                    return "read", "\n".join(out)
    finally:
        wb.close()
    return "read", "\n".join(out)


def _decode(data: bytes, charset: str | None) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for cs in (charset, "utf-8-sig"):
        if not cs:
            continue
        try:
            return data.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def _html(data: bytes, charset: str | None) -> tuple[str, str]:
    from forensics.htmltext import html_to_text

    return "read", html_to_text(_decode(data, charset))


def _eml(data: bytes) -> tuple[str, str]:
    from email import message_from_bytes, policy

    from forensics.attribution import body_of

    msg = message_from_bytes(data, policy=policy.default)
    head = []
    for name in ("From", "Date", "Subject"):
        try:
            v = msg.get(name)
        except Exception:  # noqa: BLE001
            v = None
        if v:
            head.append(f"{name}: {v}")
    return "read", "\n".join(head) + "\n\n" + body_of(msg)


# Codecs a mail attachment commonly declares, looked up before the filter (codec modules are lazy imports).
_CODECS = ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "latin-1", "ascii", "cp1252", "cp1255",
           "cp1256", "iso8859-8", "iso8859-6", "iso8859-15", "koi8-r", "cp1251", "mac-roman", "cp437")
_WARM_EML = (b"From: a@b.example\r\nSubject: =?utf-8?q?x?=\r\nMIME-Version: 1.0\r\n"
             b'Content-Type: multipart/alternative; boundary="b"\r\n\r\n'
             b"--b\r\nContent-Type: text/plain; charset=utf-8\r\n"
             b"Content-Transfer-Encoding: base64\r\n\r\neA==\r\n--b\r\nContent-Type: text/html; charset=iso-8859-8\r\n"
             b"Content-Transfer-Encoding: quoted-printable\r\n\r\n<p>x=3D</p>\r\n--b--\r\n")


def _prepare(kind: str, charset: str | None) -> None:
    """Every import the kind needs, before lock_down(): after it no module file can be opened."""
    import codecs
    import re  # noqa: F401
    import zlib  # noqa: F401

    for cs in (*_CODECS, charset):
        try:
            if cs:
                codecs.lookup(cs)
        except LookupError:
            pass
    if kind == "pdf":
        import pypdf  # noqa: F401
        from pypdf import filters, generic  # noqa: F401
        from pypdf.errors import PdfReadError  # noqa: F401
    elif kind == "docx":
        import zipfile  # noqa: F401

        import docx  # noqa: F401
    elif kind == "xlsx":
        import openpyxl  # noqa: F401
    elif kind == "html":
        import forensics.htmltext  # noqa: F401
    elif kind == "eml":
        from forensics.attribution import body_of, parse_message

        body_of(parse_message(_WARM_EML)[0])  # loads the email package's lazy header/content modules
    elif kind == "sniff":
        try:
            import magic  # type: ignore[import-not-found]

            magic.from_buffer(b"%PDF-1.4", mime=True)  # opens the magic database now
        except Exception:  # noqa: BLE001,S110 - no libmagic: sniff answers None, the caller's table decides
            pass


def _sniff(data: bytes) -> tuple[str, list[str | None]]:
    try:
        import magic  # type: ignore[import-not-found]  (already imported by _prepare)
    except Exception:  # noqa: BLE001
        magic = None
    mimes: list[str | None] = []
    pos = 0
    while pos + 4 <= len(data) and len(mimes) < 1000:
        n = int.from_bytes(data[pos : pos + 4], "big")
        chunk, pos = data[pos + 4 : pos + 4 + n], pos + 4 + n
        found = None
        if magic is not None:
            try:
                found = magic.from_buffer(chunk[:65536], mime=True) or None
            except Exception:  # noqa: BLE001
                found = None
        mimes.append(found[:200] if isinstance(found, str) else None)
    return "read", mimes


def main(argv: list[str]) -> int:
    sys.path[:0] = [str(Path(__file__).resolve().parents[1])]  # vm/ root, for forensics.*
    kind = argv[1]
    charset = argv[2] if len(argv) > 2 and argv[2] else None
    _prepare(kind, charset)
    data = sys.stdin.buffer.read()
    from extract.sandbox import lock_down

    lock_down()  # no file, socket or process from here on; raises (exit != 0) if it can't be installed
    if kind == "sniff":
        status, mimes = _sniff(data)
        sys.stdout.write(json.dumps({"status": status, "mimes": mimes}))
        return 0
    if kind == "pdf":
        status, text = _pdf(data)
    elif kind == "docx":
        status, text = _docx(data)
    elif kind == "xlsx":
        status, text = _xlsx(data)
    elif kind == "text":
        status, text = "read", _decode(data, charset)
    elif kind == "html":
        status, text = _html(data, charset)
    elif kind == "eml":
        status, text = _eml(data)
    else:
        return 2
    if status == "read" and len(text) > MAX_CHARS:
        status = "truncated"
    sys.stdout.write(json.dumps({"status": status, "text": text[:MAX_CHARS]}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
