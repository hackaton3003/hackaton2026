"""Tests for host/burn/stage.py: the disc text (PRD §8.1) and plan checks (BRN-*). Standard library only:
`python3 -m unittest discover -s host/burn/tests` or pytest."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
STAGE = HERE.parent / "stage.py"
spec = importlib.util.spec_from_file_location("stage", STAGE)
stage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stage)

NAME = "נועה"
EXPECTED = HERE / "expected" / f"MailsFrom{NAME}.txt"


def att(t, n, ext, src="", size=None):
    a = {"type_group": t, "name": f"{t}{n}From{NAME}.{ext}", "src": src}
    if size is not None:
        a["size"] = size
    return a


# The same three mails the expected file was written from by hand. Line endings are deliberately mixed
# (lone \n, lone \r, \r\n) to prove the output is CRLF only.
MAILS = [
    {"gmail_id": "a1", "original_sent_at": "2026-12-13T09:41:00+02:00",
     "headers_text": "Delivered-To: hackaton1001@example.com\nReceived: by 2002:a05:6a10:1 with SMTP id x; "
                     "Sun, 13 Dec 2026\r\n 09:41:07 +0200\r\nFrom: =?utf-8?b?16DXldei15Q=?= <hackaton2002@example.com>\r"
                     "Subject: =?utf-8?b?16rXnteV16DXlA==?=\r\n",
     "body_text": "שלום רב,\n\nתמונה מצורפת.\n\nבברכה, נועה\n\n",
     "attachments": [att("Image", 1, "jpg")]},
    {"gmail_id": "b2", "original_sent_at": "2026-12-15T18:05:00+02:00",
     "headers_text": "From: =?utf-8?b?16DXldei15Q=?= <hackaton2002@example.com>\r\nSubject: no attachments",
     "body_text": "short text\rsecond line", "attachments": []},
    {"gmail_id": "c3", "original_sent_at": "2026-12-19T23:59:00+02:00",
     "headers_text": "Delivered-To: hackaton1001@example.com\r\nFrom: Forwarder <hackaton4004@example.com>\r\n"
                     "Subject: Fwd: report",
     # the VM already reduced a forward to the innermost original text (CONTRACT §4 body_text)
     "body_text": "the innermost original text",
     "attachments": [att("Image", 2, "png"), att("Image", 3, "jpg"), att("Video", 1, "mp4"),
                     att("PDF", 1, "pdf"), att("File", 1, "docx")]},
]


class DiscTextTest(unittest.TestCase):
    def test_byte_exact_against_hand_written_expected_file(self):
        self.assertEqual(stage.render_text(NAME, MAILS), EXPECTED.read_bytes())

    def test_bom_and_crlf_only(self):
        out = stage.render_text(NAME, MAILS)
        self.assertTrue(out.startswith(b"\xef\xbb\xbf"))
        body = out[3:]
        self.assertEqual(body.count(b"\n"), body.count(b"\r\n"))
        self.assertEqual(body.count(b"\r"), body.count(b"\r\n"))
        out.decode("utf-8")

    def test_count_line_wording(self):
        self.assertEqual(stage.count_line({}), "+ 0 files")
        self.assertEqual(stage.count_line({"Image": 0, "PDF": 0}), "+ 0 files")
        self.assertEqual(stage.count_line({"PDF": 1}), "+ 1 PDFs")
        self.assertEqual(stage.count_line({"File": 2, "Image": 1}), "+ 1 pictures + 2 other files")
        self.assertEqual(stage.count_line({"Image": 2, "Video": 1, "PDF": 1, "File": 1}),
                         "+ 2 pictures + 1 videos + 1 PDFs + 1 other files")

    def test_no_file_name_line_without_attachments(self):
        block = stage.mail_block(NAME, MAILS[1])
        self.assertEqual(block[:4], [f"mail FROM: {NAME}", "date and time: 15/12/2026 18:05", "+ 0 files", ""])

    def test_date_is_local_wall_clock_24h(self):
        m = dict(MAILS[1], original_sent_at="2026-01-02T07:03:00-05:00")
        self.assertEqual(stage.mail_block(NAME, m)[1], "date and time: 02/01/2026 07:03")
        m = dict(MAILS[1], original_sent_at="2026-12-31T23:30:00+00:00")
        self.assertEqual(stage.mail_block(NAME, m)[1], "date and time: 31/12/2026 23:30")


class SanitizeTest(unittest.TestCase):
    def test_forbidden_and_control_characters(self):
        self.assertEqual(stage.sanitize('a/b\\c:d*e?f"g<h>i|j'), "abcdefghij")
        self.assertEqual(stage.sanitize("x\x00y\x1fz\x7f"), "xyz")
        self.assertEqual(stage.sanitize("\u202eevil\u200f"), "evil")  # bidi overrides are format chars
        self.assertEqual(stage.sanitize("  .נועה כהן.. "), "נועה כהן")
        self.assertEqual(stage.sanitize("..."), "")

    def test_utf16_length(self):
        self.assertEqual(stage.utf16_len("נועה"), 4)
        self.assertEqual(stage.utf16_len("😀"), 2)


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.files = self.data / "runs" / "20261221T100000Z" / "attachments"
        self.files.mkdir(parents=True)
        self.work = Path(self.tmp.name) / "work"

    def tearDown(self):
        self.tmp.cleanup()

    def src(self, name, data=b"x" * 10):
        p = self.files / name
        p.write_bytes(data)
        return str(p)

    def plan(self, mails=None, **kw):
        if mails is None:
            mails = json.loads(json.dumps(MAILS))
            for i, m in enumerate(mails):
                for j, a in enumerate(m["attachments"]):
                    a["src"] = self.src(f"{i}-{j}")
        for m in mails:
            for a in m.get("attachments") or []:
                if "size" not in a and Path(a.get("src") or "").is_file():
                    a["size"] = Path(a["src"]).stat().st_size
        p = {"version": 1, "plan_id": "p1", "label": "NOA_W51", "device": "/dev/sr0", "person_name": NAME,
             "mails": mails}
        p.update(kw)
        return p

    def bad(self, plan, fragment):
        with self.assertRaises(stage.PlanError) as cm:
            stage.validate(plan, self.data)
        self.assertIn(fragment, str(cm.exception))

    def test_valid_plan_stages_text_and_graft_list(self):
        total = stage.stage(self.plan(), self.work, self.data)
        txt = self.work / "root" / f"MailsFrom{NAME}.txt"
        self.assertEqual(txt.read_bytes(), EXPECTED.read_bytes())
        self.assertEqual(total, txt.stat().st_size + 6 * 10)
        lines = (self.work / "graft.list").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], f"/MailsFrom{NAME}.txt={txt}")
        self.assertEqual(lines[1], f"/Image1From{NAME}.jpg={self.files / '0-0'}")
        self.assertEqual(len(lines), 7)
        self.assertEqual((self.work / "label").read_text().strip(), "NOA_W51")
        self.assertFalse(list(self.work.rglob("*.eml")))

    def test_graft_escaping(self):
        self.assertEqual(stage.graft_escape("a=b\\c"), "a\\=b\\\\c")

    def test_label_rule(self):
        for label in ("", "a" * 33, "NOA W51", "נועה", "x-y", "x.y", "x\n"):
            self.bad(self.plan(label=label), "label")
        stage.validate(self.plan(label="a" * 32), self.data)
        stage.validate(self.plan(label="Abc_123"), self.data)

    def test_unnamed_or_unsanitized_person_blocked(self):
        self.bad(self.plan(person_name=""), "PER-3")
        self.bad(self.plan(person_name="a/b"), "sanitized")

    def test_numbering_across_the_disc(self):
        p = self.plan()
        p["mails"][2]["attachments"][0]["name"] = f"Image1From{NAME}.png"  # restarted per mail: wrong
        self.bad(p, "numbered across the disc")

    def test_mails_must_be_in_date_order(self):
        p = self.plan()
        p["mails"].reverse()
        self.bad(p, "ascending")

    def test_attachment_without_extension(self):
        mails = [dict(MAILS[1], attachments=[{"type_group": "File", "name": f"File1From{NAME}",
                                              "src": self.src("noext")}])]
        stage.validate(self.plan(mails=mails), self.data)

    def test_same_type_counts_up(self):
        p = self.plan(person_name="Dan", mails=[dict(MAILS[1], attachments=[
            {"type_group": "File", "name": "File1FromDan.txt", "src": self.src("a")}])])
        stage.validate(p, self.data)
        p["mails"][0]["attachments"].append({"type_group": "File", "name": "File2FromDan.txt", "src": self.src("b"),
                                            "size": 10})
        stage.validate(p, self.data)

    def test_joliet_length_limit(self):
        long_name = "א" * 91  # MailsFrom + 91 + .txt = 104 UTF-16 units
        self.bad(self.plan(person_name=long_name, mails=[MAILS[1]]), "Joliet")
        stage.validate(self.plan(person_name="א" * 90, mails=[MAILS[1]]), self.data)

    def test_sources_must_be_files_under_runs(self):
        outside = Path(self.tmp.name) / "secret.json"
        outside.write_text("{}")
        for src in (str(outside), str(self.files / ".." / ".." / ".." / "secret.json"), str(self.files)):
            mails = [dict(MAILS[1], attachments=[{"type_group": "File", "name": f"File1From{NAME}.json", "src": src}])]
            self.bad(self.plan(mails=mails), "under")

    def test_payload_limit(self):
        big = self.files / "big"
        with open(big, "wb") as f:
            f.truncate(stage.PAYLOAD_LIMIT + 1)  # sparse
        mails = [dict(MAILS[1], attachments=[{"type_group": "Video", "name": f"Video1From{NAME}.mp4", "src": str(big)}])]
        self.bad(self.plan(mails=mails), "4.5 GB")

    def test_payload_limit_counts_the_text_file(self):
        p = self.plan()
        text_len = len(stage.render_text(NAME, p["mails"]))
        att_total = sum(a["size"] for m in p["mails"] for a in m["attachments"])
        stage.validate(p, self.data)
        with mock.patch.object(stage, "PAYLOAD_LIMIT", att_total + text_len - 1):
            self.bad(p, "4.5 GB")
        with mock.patch.object(stage, "PAYLOAD_LIMIT", att_total + text_len):
            stage.validate(p, self.data)

    def test_attachment_size_is_required(self):
        for size in (None, "10", True, -1):
            p = self.plan()
            a = p["mails"][0]["attachments"][0]
            if size is None:
                del a["size"]
            else:
                a["size"] = size
            self.bad(p, "integer size")

    def test_attachment_size_changed(self):
        p = self.plan()
        p["mails"][0]["attachments"][0]["size"] = 11
        self.bad(p, "size changed")

    def test_device(self):
        self.bad(self.plan(device="/tmp/x"), "device")
        self.bad(self.plan(device="/dev/sr0; rm -rf /"), "device")

    def test_cli_exit_codes(self):
        plan_path = Path(self.tmp.name) / "plan.json"
        env = dict(os.environ, MAIL_SENTINEL_DATA=str(self.data))
        plan_path.write_text(json.dumps(self.plan(label="bad label")), encoding="utf-8")
        r = subprocess.run([sys.executable, str(STAGE), str(plan_path), str(self.work)], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid plan", r.stderr)
        plan_path.write_text(json.dumps(self.plan()), encoding="utf-8")
        r = subprocess.run([sys.executable, str(STAGE), str(plan_path), str(self.work)], env=env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().isdigit())


if __name__ == "__main__":
    unittest.main()
