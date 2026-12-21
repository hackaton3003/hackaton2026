#!/usr/bin/env python3
"""Writes a sample finished run dir for the desktop app (Gate 1 screenshots and manual tests).

The run.sqlite schema is taken from docs/CONTRACT.md §4, so it is exactly what the VM writes.
This is test data only, not a product mode.

  scripts/make-sample-run.py <DATA>                 # a good run with HE/EN/AR mails and triggers
  scripts/make-sample-run.py <DATA> --analyze-pending   # a later run that analyzes the pending mail
  scripts/make-sample-run.py <DATA> --error GMAIL_REAUTH  # a failed run
"""
import argparse
import datetime as dt
import pathlib
import re
import sqlite3
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]


def contract_ddl() -> str:
    text = (ROOT / "docs" / "CONTRACT.md").read_text(encoding="utf-8")
    sec = text[text.index("## 4."):]
    return re.search(r"```sql\n(.*?)```", sec, re.S).group(1)


def run_id_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


MAILS = [
    # id, email, hint, subject, body, sent, (threat, urgency, distress), keywords, attachments, state
    ("s-threat-he", "worker1@example.com", "Dana", "אזהרה: חשד לפריצה באתר הצפוני",
     "שלום,\nבלילה ראינו אנשים זרים ליד הגדר באתר הצפוני. אחד מהם אמר שמחר תהיה תקיפה.\nתיזהרו, ואל תשלחו אף אחד לבד.\nדנה",
     "2026-12-21T07:42:00+02:00", (8, 6, 5), [], [("map.jpg", "image/jpeg", "Image", 182_344)], "analyzed",
     "המייל מדווח על אנשים זרים ליד הגדר באתר הצפוני ועל איום בתקיפה מחר.\nהכותבת מבקשת לא לשלוח אנשים לבד.",
     ("איום תקיפה מפורש באתר הצפוני", "בקשה לפעולה מיידית אך ללא מועד", "הכותבת מודאגת אך עניינית")),
    ("s-urgent-en", "worker2@example.com", "Avi", "Need the signed form TODAY",
     "Hi,\nThe customs office closes at 16:00 today. Please send the signed form now, otherwise the shipment waits a week.\nThanks, Avi",
     "2026-12-21T08:15:00+02:00", (0, 8, 2), ["דחוף"], [("form.pdf", "application/pdf", "PDF", 88_120), ("notes.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "File", 12_004)], "analyzed",
     "אבי מבקש לשלוח היום את הטופס החתום לפני סגירת המכס בשעה 16:00.",
     ("אין תיאור של סכנה", "מועד אחרון היום בשעה 16:00", "טון רגיל")),
    ("s-distress-ar", "worker3@example.com", "Sami", "عاجل - أرجوكم",
     "لا أستطيع الكلام الآن. هم هنا. أرجوكم اتصلوا بي بسرعة!!!",
     "2026-12-21T08:31:00+02:00", (4, 7, 9), ["عاجل"], [], "analyzed",
     "הכותב כותב בערבית שאינו יכול לדבר, ש\"הם כאן\", ומבקש שיתקשרו אליו מהר.",
     ("רמז לסכנה אך ללא תיאור ברור", "בקשה לפעולה מיידית", "פחד ולחץ ברורים, ניסוח קצר ומבוהל")),
    ("s-normal-he", "worker4@example.com", None, "סיכום שבועי",
     "היי,\nמצרף סיכום של השבוע: סיימנו את ההתקנה בבניין B, ונשארו בדיקות קבלה ביום שלישי.\nשבוע טוב!",
     "2026-12-20T16:05:00+02:00", (0, 1, 0), [], [], "analyzed",
     "סיכום שבועי: ההתקנה בבניין B הסתיימה, בדיקות קבלה ביום שלישי.",
     ("אין", "אין לחץ זמן", "רגוע")),
    ("s-pending", "worker5@example.com", "Noa", "Re: shift change",
     "Can we swap shifts on Thursday? Let me know.",
     "2026-12-21T08:50:00+02:00", None, [], [], "pending_analysis", None, None),
]


def week_start(sent: str) -> str:
    d = dt.date.fromisoformat(sent[:10])
    return (d - dt.timedelta(days=(d.weekday() + 1) % 7)).isoformat()


def build(data: pathlib.Path, analyze_pending: bool, error: str | None) -> pathlib.Path:
    rid = run_id_now()
    run = data / "runs" / rid
    run.mkdir(parents=True)
    (run / "eml").mkdir()
    db = sqlite3.connect(run / "run.sqlite")
    db.executescript(contract_ddl())
    now = dt.datetime.now().astimezone().isoformat(timespec="seconds")
    if error:
        db.execute("INSERT INTO run_info(run_id, source, started_at, finished_at, result, error_code, error_message) "
                   "VALUES (?, 'gmail', ?, ?, 'error', ?, ?)", (rid, now, now, error, "token expired or revoked"))
    else:
        mails = MAILS
        if analyze_pending:
            m = list(MAILS[-1])
            m[6], m[7], m[9], m[10], m[11] = (6, 3, 2), [], "analyzed", "נועה מבקשת להחליף משמרות ביום חמישי.", (
                "מזכירה מקרה אלימות במשמרת הקודמת", "אין לחץ זמן", "רגוע")
            mails = [tuple(m)]
        pending = sum(1 for m in mails if m[9] == "pending_analysis")
        db.execute("INSERT INTO run_info(run_id, source, started_at, finished_at, result, model, pending_count) "
                   "VALUES (?, 'fixtures', ?, ?, 'ok', 'aya-expanse:8b', ?)", (rid, now, now, pending))
        for (gid, email, hint, subj, body, sent, scores, kws, atts, state, summary, reasons) in mails:
            db.execute("INSERT OR IGNORE INTO person VALUES (?, ?)", (email, hint))
            (run / "eml" / f"{gid}.eml").write_bytes(f"Subject: {subj}\r\n\r\n{body}".encode())
            db.execute(
                "INSERT INTO mail VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid, email, "forwarder@example.com", "inline" if gid.endswith("he") else "direct", sent, "header",
                 week_start(sent), None, subj, f"eml/{gid}.eml",
                 f"From: {email}\r\nTo: central@example.com\r\nSubject: {subj}", body, state, None))
            for i, (name, mime, group, size) in enumerate(atts):
                p = run / "attachments" / gid
                p.mkdir(parents=True, exist_ok=True)
                (p / str(i)).write_bytes(b"x")
                db.execute("INSERT INTO attachment VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (gid, i, name, mime, mime, group, size, "0" * 64, f"attachments/{gid}/{i}",
                            "read" if group != "Image" else "not_read_type"))
            if state != "analyzed":
                continue
            t, u, d = scores
            db.execute("INSERT INTO analysis VALUES (?,?,?,?,?,?,?,?,?,?)",
                       (gid, summary, u, reasons[1], t, reasons[0], d, reasons[2], "aya-expanse:8b", now))
            if t >= 5:
                db.execute("INSERT INTO mail_trigger VALUES (?, 'threat', ?, NULL, ?)", (gid, t, reasons[0]))
            if u >= 7:
                db.execute("INSERT INTO mail_trigger VALUES (?, 'urgency', ?, NULL, ?)", (gid, u, reasons[1]))
            if d >= 6:
                db.execute("INSERT INTO mail_trigger VALUES (?, 'distress', ?, NULL, ?)", (gid, d, reasons[2]))
            for k in kws:
                db.execute("INSERT INTO keyword_hit VALUES (?, ?)", (gid, k))
                db.execute("INSERT INTO mail_trigger VALUES (?, 'keyword', NULL, ?, NULL)", (gid, k))
    db.commit()
    db.close()
    (run / "DONE").write_bytes(b"")  # last (CONTRACT §2)
    return run


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data", type=pathlib.Path)
    ap.add_argument("--analyze-pending", action="store_true")
    ap.add_argument("--error")
    a = ap.parse_args()
    print(build(a.data, a.analyze_pending, a.error))
    time.sleep(1.1)  # keep run ids unique when called back to back
