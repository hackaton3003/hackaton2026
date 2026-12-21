"""Slow extraction tests: worker timeout (1 s), DOCX/XLSX/HTML/eml formats (IN-7, AN-3)."""

from __future__ import annotations

import io

from test_extract import _mail

from extract import attachments as ex
from extract.attachments import collect


def test_timeout_counts_as_too_large(monkeypatch, tmp_path):
    slow = tmp_path / "slow.py"
    slow.write_text("import time\ntime.sleep(5)\n")
    monkeypatch.setattr(ex, "WORKER", slow)
    monkeypatch.setattr(ex, "TIMEOUT_S", 1)
    assert ex.run_worker("text", b"x") == ("not_read_too_large", "")


def test_docx_xlsx_html_eml_text():
    import docx
    import openpyxl

    d = docx.Document()
    d.add_paragraph("שלום מהמסמך")
    dbuf = io.BytesIO()
    d.save(dbuf)
    wb = openpyxl.Workbook()
    wb.active.append(["cell", 42])
    xbuf = io.BytesIO()
    wb.save(xbuf)
    m = _mail("x")
    m.add_attachment(dbuf.getvalue(), maintype="application",
                     subtype="vnd.openxmlformats-officedocument.wordprocessingml.document", filename="a.docx")
    m.add_attachment(xbuf.getvalue(), maintype="application",
                     subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="b.xlsx")
    m.add_attachment(b"<p>seen</p><p style='display:none'>unseen</p>", maintype="text", subtype="html",
                     filename="c.html")
    m.add_attachment(bytes(_mail("nested body")), maintype="application", subtype="octet-stream", filename="d.eml")
    a, b, c, e = collect(bytes(m))
    assert (a.text_status, b.text_status, c.text_status, e.text_status) == ("read",) * 4
    assert "שלום מהמסמך" in a.text
    assert "cell\t42" in b.text
    assert "seen" in c.text and "unseen" not in c.text
    assert "nested body" in e.text


def test_worker_timeout_kills_the_whole_process_group(tmp_path, monkeypatch):
    import signal
    import subprocess
    import time

    import pytest

    slow = tmp_path / "slow.py"
    slow.write_text("import time\ntime.sleep(30)\n")
    killed = []
    real = ex.os.killpg

    def killpg(pgid, sig):
        killed.append((pgid, sig))
        real(pgid, sig)

    monkeypatch.setattr(ex.os, "killpg", killpg)
    t = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        ex._spawn([ex.sys.executable, str(slow)], b"", 1.0)
    assert time.monotonic() - t < 5
    assert len(killed) == 1 and killed[0][1] == signal.SIGKILL
    with pytest.raises(ProcessLookupError):
        real(killed[0][0], 0)  # its own session's group, and it is gone
