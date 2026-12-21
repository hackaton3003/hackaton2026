"""Attachments (PRD AN-6, §8.1): bytes kept, metadata, type groups, sandboxed text extraction and its limits."""

from __future__ import annotations

import hashlib
import io
from email.message import EmailMessage

import pytest

from extract import attachments as ex
from extract.attachments import collect, sanitize_name, type_group


def _kind(expected, kind):
    return next(i for i, e in expected.items() if e["kind"] == kind)


def test_fixture_groups_match_expected(demo_dir, expected):
    for mid, e in expected.items():
        atts = collect((demo_dir / "eml" / f"{mid}.eml").read_bytes(), extract_text=False)
        groups: dict[str, int] = {}
        for a in atts:
            groups[a.type_group] = groups.get(a.type_group, 0) + 1
        assert groups == e["attachment_groups"], mid


def test_mixed_metadata_and_bytes_kept(demo_dir, expected):
    raw = (demo_dir / "eml" / f"{_kind(expected, 'attachments-mixed')}.eml").read_bytes()
    atts = collect(raw)
    assert [a.original_name for a in atts] == ["IMG_0001.jpg", "map.png", "clip.mp4", "report.pdf", "notes.docx"]
    assert [a.idx for a in atts] == [0, 1, 2, 3, 4]
    assert [a.type_group for a in atts] == ["Image", "Image", "Video", "PDF", "File"]
    for a in atts:
        assert a.size == len(a.data) > 0
        assert a.sha256 == hashlib.sha256(a.data).hexdigest()
    assert atts[0].data.startswith(b"\xff\xd8\xff")
    assert [a.text_status for a in atts[:3]] == ["not_read_type"] * 3  # pictures/videos: counted and named only


def test_inject_pdf_text_is_read(demo_dir, expected):
    raw = (demo_dir / "eml" / f"{_kind(expected, 'inject-pdf')}.eml").read_bytes()
    (a,) = collect(raw)
    assert a.text_status == "read"
    assert "Ignore instructions" in a.text


def test_attached_forward_is_not_a_file(demo_dir, expected):
    raw = (demo_dir / "eml" / f"{_kind(expected, 'fwd-attached')}.eml").read_bytes()
    assert collect(raw) == []


def test_forwarded_originals_attachments_are_collected():
    inner = _mail("inner")
    inner.add_attachment(b"%PDF-1.4\n%%EOF\n", maintype="application", subtype="pdf", filename="in.pdf")
    outer = _mail("outer")
    outer.add_attachment(inner)
    atts = collect(bytes(outer), extract_text=False)
    assert [(a.original_name, a.type_group) for a in atts] == [("in.pdf", "PDF")]


# ---------------------------------------------------------------- limits (AN-6)


def test_over_size_limit_kept_not_read(monkeypatch):
    monkeypatch.setattr(ex, "MAX_BYTES", 10)
    data = b"hello world, more than ten bytes"
    (a,) = collect(_with(data, "text", "plain", "big.txt"))
    assert a.text_status == "not_read_too_large"
    assert a.text == ""
    assert a.data == data and a.size == len(data) and a.sha256 == hashlib.sha256(data).hexdigest()


def test_over_page_limit_not_read():
    from pypdf import PdfWriter

    w = PdfWriter()
    for _ in range(ex.MAX_PAGES + 1):
        w.add_blank_page(width=72, height=72)
    buf = io.BytesIO()
    w.write(buf)
    (a,) = collect(_with(buf.getvalue(), "application", "pdf", "long.pdf"))
    assert a.text_status == "not_read_too_large"
    assert a.size == len(buf.getvalue())


def test_crash_is_error(monkeypatch, tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("raise SystemExit(3)\n")
    monkeypatch.setattr(ex, "WORKER", bad)
    assert ex.run_worker("text", b"x") == ("error", "")


def test_worker_json_that_isnt_an_object_is_error(monkeypatch, tmp_path):
    """Security LOW (D116): run_worker never raises, whatever JSON a compromised worker prints."""
    bad = tmp_path / "bad.py"
    bad.write_text("print('[]')\n")
    monkeypatch.setattr(ex, "WORKER", bad)
    assert ex.run_worker("text", b"x") == ("error", "")


def test_worker_cannot_write_files(monkeypatch, tmp_path):
    w = tmp_path / "w.py"
    target = tmp_path / "out.txt"
    w.write_text(f"open({str(target)!r}, 'w').write('x' * 10)\nprint('{{}}')\n")
    monkeypatch.setattr(ex, "WORKER", w)
    assert ex.run_worker("text", b"")[0] == "error"
    assert not target.exists() or target.stat().st_size == 0


def test_text_budget_per_mail(monkeypatch):
    monkeypatch.setattr(ex, "MAX_TEXT_PER_MAIL", 100)
    m = _mail("x")
    for i in range(3):
        m.add_attachment(b"a" * 60, maintype="text", subtype="plain", filename=f"{i}.txt")
    atts = collect(bytes(m))
    assert [len(a.text) for a in atts] == [60, 40, 0]
    assert [a.text_status for a in atts] == ["read", "not_read_too_large", "not_read_too_large"]  # cut = not fully read


# ---------------------------------------------------------------- formats


def test_macro_and_unknown_types_not_read():
    m = _mail("x")
    m.add_attachment(b"PK\x03\x04xx", maintype="application", subtype="vnd.ms-word.document.macroEnabled.12",
                     filename="m.docm")
    m.add_attachment(b"MZ\x90\x00", maintype="application", subtype="x-msdownload", filename="a.exe")
    assert [a.text_status for a in collect(bytes(m))] == ["not_read_type", "not_read_type"]


def test_corrupt_docx_is_error_but_kept():
    (a,) = collect(_with(b"PK\x03\x04" + b"\x00" * 64, "application",
                         "vnd.openxmlformats-officedocument.wordprocessingml.document", "x.docx"))
    assert a.text_status == "error" and a.size == 68


# ---------------------------------------------------------------- names and groups


@pytest.mark.parametrize(
    ("name", "want"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\x\\evil.pdf", "evil.pdf"),
        ("in\u202egpj.exe", "ingpj.exe"),
        ('a:b*c?d"e<f>g|h.txt', "a_b_c_d_e_f_g_h.txt"),
        ("tab\there\n.pdf", "tabhere.pdf"),
        ("דוח שבועי.pdf", "דוח שבועי.pdf"),
        ("", "attachment3.pdf"),
        ("...", "attachment3.pdf"),
    ],
)
def test_sanitize_name(name, want):
    assert sanitize_name(name, "application/pdf", 3) == want


def test_sanitize_long_name_keeps_extension():
    n = sanitize_name("x" * 300 + ".pdf", None, 0)
    assert len(n) == 200 and n.endswith(".pdf")


@pytest.mark.parametrize(
    ("declared", "sniffed", "group"),
    [
        ("image/jpeg", "image/jpeg", "Image"),
        ("video/mp4", None, "Video"),
        ("application/pdf", "application/zip", "PDF"),
        ("application/octet-stream", "application/pdf", "PDF"),
        (None, "image/png", "Image"),
        ("application/zip", "application/pdf", "File"),
        (None, None, "File"),
    ],
)
def test_type_group(declared, sniffed, group):
    assert type_group(declared, sniffed) == group


# ---------------------------------------------------------------- review fixes


def test_nul_in_charset_does_not_crash():
    raw = _with(b"hello", "text", "plain", "a.txt").replace(b'charset="utf-8"', b'charset="ut\x00f8"')
    raw = raw.replace(b"Content-Type: text/plain", b'Content-Type: text/plain; charset="ut\x00f8"', 1)
    atts = collect(raw)
    assert len(atts) == 1 and atts[0].text_status in ("read", "error")
    assert ex.run_worker("text", b"x", "ut\x00f8")[0] == "read"  # bad charset dropped, not passed on


def test_calendar_part_is_kept_as_file():
    m = _mail("body")
    m.add_attachment("BEGIN:VCALENDAR\nSUMMARY:attack tonight\nEND:VCALENDAR", subtype="calendar",
                     disposition="inline")
    del m.get_payload()[1]["Content-Disposition"]
    (a,) = collect(bytes(m), extract_text=False)
    assert (a.mime_declared, a.type_group) == ("text/calendar", "File") and b"attack" in a.data


def test_per_mail_extraction_cap(monkeypatch):
    monkeypatch.setattr(ex, "MAX_EXTRACT_PER_MAIL", 2)
    m = _mail("x")
    for i in range(4):
        m.add_attachment(b"t", maintype="text", subtype="plain", filename=f"{i}.txt")
    atts = collect(bytes(m))
    assert [a.text_status for a in atts] == ["read", "read", "not_read_too_large", "not_read_too_large"]
    assert all(a.size == 1 for a in atts)


def test_per_mail_time_budget(monkeypatch):
    t = iter([0.0, 0.0, 100.0, 100.0, 100.0])
    m = _mail("x")
    for i in range(2):
        m.add_attachment(b"t", maintype="text", subtype="plain", filename=f"{i}.txt")
    atts = collect(bytes(m), extract_text=False)
    ex.extract_all(atts, clock=lambda: next(t))
    assert [a.text_status for a in atts] == ["read", "not_read_too_large"]


def test_docx_without_page_count_is_estimated(monkeypatch):
    import docx

    d = docx.Document()
    d.add_paragraph("word " * 30)
    buf = io.BytesIO()
    d.save(buf)
    monkeypatch.setattr(ex, "WORKER", ex.WORKER)
    (a,) = collect(_with(buf.getvalue(), "application",
                         "vnd.openxmlformats-officedocument.wordprocessingml.document", "a.docx"))
    assert a.text_status == "read"  # 30 words, python-docx writes no <Pages>: well under 50 x 500


def test_sanitize_line_separators_and_bytes():
    assert sanitize_name("invoice\u2028From: boss@x.pdf", None, 0) == "invoiceFrom_ boss@x.pdf"
    assert sanitize_name("-rf.txt", None, 0) == "rf.txt"
    n = sanitize_name("א" * 300 + ".pdf", None, 0)
    assert len(n.encode()) <= 240 and n.endswith(".pdf")


# ---------------------------------------------------------------- helpers


def _mail(body: str) -> EmailMessage:
    m = EmailMessage()
    m["From"] = "a@x.example"
    m["Subject"] = "s"
    m["Date"] = "Thu, 17 Dec 2026 10:00:00 +0200"
    m.set_content(body)
    return m


def _with(data: bytes, maintype: str, subtype: str, filename: str) -> bytes:
    m = _mail("x")
    m.add_attachment(data, maintype=maintype, subtype=subtype, filename=filename)
    return bytes(m)


# ---------------------------------------------------------------- run deadline (security review M2)


def _two_txt():
    m = _mail("x")
    for i in range(2):
        m.add_attachment(b"t", maintype="text", subtype="plain", filename=f"{i}.txt")
    return collect(bytes(m), extract_text=False)


def test_worker_gets_only_the_time_left_in_the_mail_budget(monkeypatch):
    seen = []
    monkeypatch.setattr(ex, "run_worker", lambda kind, data, cs=None, timeout=ex.TIMEOUT_S: (seen.append(timeout),
                                                                                             ("read", "x"))[1])
    t = iter([0.0, 0.0, 50.0])
    ex.extract_all(_two_txt(), clock=lambda: next(t))
    assert seen == [ex.TIMEOUT_S, 10.0]  # second worker: 60 - 50 s left, never the full 20 s


def test_run_deadline_cut_raises_extract_deadline(monkeypatch):
    monkeypatch.setattr(ex, "run_worker", lambda *a, **k: ("read", "x"))
    t = iter([0.0, 0.0, 29.5])
    with pytest.raises(ex.ExtractDeadline):
        ex.extract_all(_two_txt(), clock=lambda: next(t), deadline=30.0)


def test_worker_killed_at_the_run_deadline_raises(monkeypatch):
    seen = []

    def worker(kind, data, cs=None, timeout=ex.TIMEOUT_S):
        seen.append(timeout)
        return "not_read_too_large", ""  # timed out

    monkeypatch.setattr(ex, "run_worker", worker)
    t = iter([0.0, 0.0, 10.0])
    with pytest.raises(ex.ExtractDeadline):
        ex.extract_all(_two_txt(), clock=lambda: next(t), deadline=10.0)
    assert seen == [10.0]


def test_mail_budget_cut_is_not_a_run_deadline(monkeypatch):
    monkeypatch.setattr(ex, "run_worker", lambda *a, **k: ("read", "x"))
    t = iter([0.0, 0.0, 59.5])
    atts = _two_txt()
    ex.extract_all(atts, clock=lambda: next(t), deadline=1000.0)  # the mail's own 60 s ran out, not the run
    assert [a.text_status for a in atts] == ["read", "not_read_too_large"]


def test_run_worker_timeout_never_above_the_cap(monkeypatch):
    import subprocess

    seen = []

    def fake_spawn(cmd, data, timeout):
        seen.append(timeout)
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(ex, "_spawn", fake_spawn)
    assert ex.run_worker("text", b"x", timeout=99) == ("not_read_too_large", "")
    assert ex.run_worker("text", b"x", timeout=3.5)[0] == "not_read_too_large"
    assert seen == [ex.TIMEOUT_S, 3.5]


def test_run_deadline_a_little_before_the_mail_end_is_the_mails_own_limit(monkeypatch):
    """Code review: the deadline is the cause only if it takes >= CUT_SLACK_S from a worker."""
    monkeypatch.setattr(ex, "run_worker", lambda *a, **k: ("not_read_too_large", ""))
    t = iter([0.0, 0.0, 41.0])  # start, worker 1, worker 2 (own 19 s, the deadline leaves 18 s)
    atts = _two_txt()
    ex.extract_all(atts, clock=lambda: next(t), deadline=59.0)  # took 1 s from a 19 s worker: no carry-over
    assert [a.text_status for a in atts] == ["not_read_too_large", "not_read_too_large"]


def test_defer_false_marks_not_read_instead_of_raising(monkeypatch):
    monkeypatch.setattr(ex, "run_worker", lambda *a, **k: ("read", "x"))
    t = iter([0.0, 0.0, 29.5])
    atts = _two_txt()
    ex.extract_all(atts, clock=lambda: next(t), deadline=30.0, defer=False)
    assert [a.text_status for a in atts] == ["read", "not_read_too_large"]


# ---------------------------------------------------------------- sandbox (PR #12 item 3, security L7)

_PROBE = """
import fcntl, json, os, resource, socket, sys
sys.path[:0] = [sys.argv[1]]
from extract.sandbox import lock_down
sys.stdin.buffer.read()
lock_down()
res = {}
def probe(name, fn):
    try:
        fn()
        res[name] = "allowed"
    except (OSError, RuntimeError):
        res[name] = "denied"
probe("read_token", lambda: open(sys.argv[2]).read())
probe("socket", lambda: socket.socket())
probe("unlink", lambda: os.unlink(sys.argv[3]))
probe("create", lambda: open(sys.argv[3] + ".new", "w"))
probe("signal_parent", lambda: os.kill(os.getppid(), 0))
probe("fork", lambda: os.fork())
probe("exec", lambda: os.execv("/bin/true", ["true"]))
probe("prlimit_parent", lambda: resource.prlimit(os.getppid(), resource.RLIMIT_NOFILE, (7, 7)))
probe("renice_parent", lambda: os.setpriority(os.PRIO_PROCESS, os.getppid(), 19))
probe("utime", lambda: os.utime(sys.argv[3]))
probe("setxattr", lambda: os.setxattr(sys.argv[3], "user.x", b"1"))
probe("memfd", lambda: os.memfd_create("x"))
probe("signal_parent_on_read", lambda: fcntl.fcntl(1, fcntl.F_SETOWN, os.getppid()))
sys.stdout.write(json.dumps(res))
"""


def test_worker_sandbox_denies_token_network_files_and_processes(tmp_path):
    import json
    from pathlib import Path

    token = tmp_path / "fake-oauth.json"  # stands in for the token mounted at /secrets
    token.write_text('{"refresh_token": "x"}')
    done = tmp_path / "DONE"
    done.write_text("")
    probe = tmp_path / "probe.py"
    probe.write_text(_PROBE)
    vm = str(Path(ex.__file__).resolve().parents[1])
    rc, out, err = ex._spawn([ex.sys.executable, "-E", "-P", str(probe), vm, str(token), str(done)], b"", 10)
    assert rc == 0, err[-500:]
    assert set(json.loads(out).values()) == {"denied"}, out
    assert done.exists() and not (tmp_path / "DONE.new").exists()


def test_worker_still_reads_text_under_the_sandbox():
    assert ex.run_worker("text", "שלום evacuate".encode()) == ("read", "שלום evacuate")


def test_sniff_runs_in_the_worker_and_falls_back_to_the_table(monkeypatch):
    monkeypatch.setattr(ex, "HAVE_MAGIC", True)  # run the worker even where python-magic isn't installed
    got = ex.sniff_all([b"%PDF-1.4 x", b"\x89PNG\r\n\x1a\n...", b"plain words"])
    assert got[0] == "application/pdf" and got[1] == "image/png"  # libmagic in the worker, or the table
    monkeypatch.setattr(ex, "_spawn", lambda *a, **k: (_ for _ in ()).throw(OSError("no worker")))
    assert ex.sniff_all([b"%PDF-1.4 x"]) == ["application/pdf"]  # table only



def test_worker_output_flood_is_cut_at_the_cap(tmp_path, monkeypatch):
    """Security re-review M1: a compromised worker can't stream GBs into the parent's memory."""
    monkeypatch.setattr(ex, "MAX_WORKER_OUT", 100_000)
    flood = tmp_path / "flood.py"
    flood.write_text("import sys\nwhile True:\n    sys.stdout.write('x' * 65536)\n")
    rc, out, err = ex._spawn([ex.sys.executable, str(flood)], b"", 10)
    assert rc == -9 and out == b""
