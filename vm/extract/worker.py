"""Text extraction worker, run ONLY as a subprocess under rlimits by extract.attachments (PRD AN-6).

    python -E -P worker.py <kind> [charset] < bytes  ->  stdout: {"status": "read"|"too_large", "text": "..."}

Text only: no macros, no viewers, no network, no files written. Any exception exits non-zero (status 'error').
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


def main(argv: list[str]) -> int:
    sys.path[:0] = [str(Path(__file__).resolve().parents[1])]  # vm/ root, for forensics.*
    kind = argv[1]
    charset = argv[2] if len(argv) > 2 and argv[2] else None
    data = sys.stdin.buffer.read()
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
