"""Tests for host/burn/stage.py: the disc text (PRD §8.1) and plan checks (BRN-*). Standard library only:
`python3 -m unittest discover -s host/burn/tests` or pytest."""
import hashlib
import importlib.util
import json
import re
import os
import stat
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

PLAN_ID = "20261221T101500Z-1"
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


    def test_brn10_lines_that_fake_a_block_get_a_leading_space(self):
        m = {"gmail_id": "x1", "original_sent_at": "2026-12-15T18:05:00+02:00",
             "headers_text": "Subject: hi\n==========\nmail FROM: header",
             "body_text": "line one\r\n==========\nmail FROM: מישהו אחר\n"
                          " ==========\n==========x\nmail from: lower\nxmail FROM: mid\n==========",
             "attachments": []}
        want = ("\ufeffmail FROM: נועה\r\n"
                "date and time: 15/12/2026 18:05\r\n"
                "+ 0 files\r\n"
                "\r\n"
                "Details Gmail Added\r\n"
                "Subject: hi\r\n"
                " ==========\r\n"
                " mail FROM: header\r\n"
                "\r\n"
                "THE MAIL ITSELF\r\n"
                "line one\r\n"
                " ==========\r\n"
                " mail FROM: מישהו אחר\r\n"
                "  ==========\r\n"           # already indented: whitespace is ignored, so it gets one more
                "==========x\r\n"             # not exactly the separator: unchanged
                "mail from: lower\r\n"        # case-sensitive, as BRN-10 is written
                "xmail FROM: mid\r\n"
                " ==========\r\n"
                "==========\r\n").encode("utf-8")
        self.assertEqual(stage.render_text(NAME, [m]), want)
        # exactly one real separator per mail: the content can't add a block
        self.assertEqual(stage.render_text(NAME, [m]).split(b"\r\n").count(b"=========="), 1)

    def test_brn10_lookalikes_get_the_same_leading_space(self):
        sep = "=========="
        lines = [
            f"\u200b{sep}", f"{sep}\u200f", f"\ufeff{sep}", f"{sep} ", f"\t{sep}\t", f"\u00a0{sep}",
            "=\u200b=========",              # an invisible character inside
            f"\u3000{sep}\u2003",             # ideographic and em space at the edges
            "mail FROM :", "mail FROM   : x", "  mail FROM: x", "mail\u200b FROM: x", "mail FROM:x",
            "mail  FROM: x",                   # two spaces
            "mail\u00a0FROM: x", "mail\tFROM: x", "mail\u3000FROM: x", "mail\u2003FROM: x",
            "mail FROM\uff1a x",               # fullwidth colon
            "mail FROM\u3000\uff1a x",
            "\u3164mail FROM: x", "\u115fmail FROM: x", "\uffa0mail FROM: x", "\u2800mail FROM: x",
            "\u034fmail FROM: x", "\ufe0fmail FROM: x", "\u180bmail FROM: x", "\u180fmail FROM: x",
            "m\u2060ail FROM: x",              # invisible inside a word: "mail" is still "mail"
        ]
        self.assertEqual(stage.escape_content(lines), [" " + ln for ln in lines])
        # not lookalikes: unchanged (case counts; homoglyphs are out of scope; mail and FROM need whitespace)
        same = ["=========", "===========", f"{sep}x", f"x{sep}", "= =========", "mail from: x", "MAIL FROM: x",
                "mail FROM", "mailFROM:", "mail\u200bFROM: x", "emails FROM: x", "", "plain text", "mail FROM x:",
                "mail FR\u041eM: x"]            # a Cyrillic O in FROM
        self.assertEqual(stage.escape_content(same), same)

    def test_brn10_every_other_cf_and_cc_character_is_ignored_too(self):
        sep = "=========="
        lines = [
            f"\ufff9{sep}", f"{sep}\ufffa", f"\ufffb{sep}", f"\x1c{sep}", f"\x00{sep}", f"{sep}\x1f", f"\x7f{sep}",
            "=\x00=\x1c=\ufff9=======",           # sprinkled inside
            "mail FROM\x00:", "m\x1cail FROM: x", "\ufff9mail FROM: x", "mail\tFROM: x", "mail\x0bFROM: x",
            "mail \x00 FROM: x",                    # control between the spaces
        ]
        self.assertEqual(stage.escape_content(lines), [" " + ln for ln in lines])
        # ignoring them never turns a non-block into a block: a control is not whitespace, so "mail" + NUL +
        # "FROM" is "mailFROM" (no match), and nine = signs plus a NUL are still nine
        same = ["mail\x00FROM: x", "=========\x00", "= =========", "mail FROM x:"]
        self.assertEqual(stage.escape_content(same), same)

    def test_brn10_line_separators_are_line_breaks(self):
        for sepchar in ("\u2028", "\u2029", "\u0085", "\r", "\n", "\r\n"):
            self.assertEqual(stage.crlf(f"a{sepchar}b"), ["a", "b"], repr(sepchar))
        m = {"gmail_id": "x1", "original_sent_at": "2026-12-15T18:05:00+02:00",
             "headers_text": "H1\u2028mail FROM: Boss",
             "body_text": "line\u2029mail  FROM: Boss\u0085==========\u2028\u200b==========",
             "attachments": []}
        out = stage.render_text(NAME, [m]).decode("utf-8")
        self.assertNotIn("\u2028", out)
        self.assertNotIn("\u2029", out)
        self.assertNotIn("\u0085", out)
        self.assertEqual(out.count("\r\n"), out.count("\n"), "CRLF only")
        lines = out.split("\r\n")
        self.assertIn(" mail FROM: Boss", lines)            # after U+2028 in the headers
        self.assertIn(" mail  FROM: Boss", lines)           # after U+2029 in the body
        self.assertIn(" ==========", lines)
        self.assertIn(" \u200b==========", lines)
        self.assertEqual(lines.count("=========="), 1, "only the block's own separator")
        real = [x.removeprefix("\ufeff") for x in lines if x.removeprefix("\ufeff").startswith("mail FROM:")]
        self.assertEqual(real, [f"mail FROM: {NAME}"])

    def test_brn10_ignorable_set_matches_the_unicode_property(self):
        # what the PRD names, one by one; and a few that must NOT be ignored
        named = [0x200B, 0x200F, 0xFEFF, 0x034F, 0x115F, 0x1160, 0x3164, 0xFFA0, 0x2800, *range(0xFE00, 0xFE10),
                 *range(0x180B, 0x1810), 0x00AD, 0x061C, 0x2060, 0x2064, 0x2066, 0x206F, 0x202A, 0x202E, 0xE0001,
                 0xE0100, 0x17B4]
        for cp in named:
            self.assertIsNotNone(stage.IGNORABLE_RE.fullmatch(chr(cp)), hex(cp))
        for cp in (0x20, 0xA0, 0x41, 0x3A, 0xFF1A, 0x0600, 0x2000, 0x2028, 0x3000, 0x1680, 0x180, 0xFE10, 0x2070):
            self.assertIsNone(stage.IGNORABLE_RE.fullmatch(chr(cp)), hex(cp))

    def test_windows_active_lists_of_stage_py_and_plan_rs_match(self):
        rs = (HERE.parents[2] / "desktop" / "src-tauri" / "src" / "burn" / "plan.rs").read_text(encoding="utf-8")
        m = re.search(r"pub const WINDOWS_ACTIVE: \[&str; (\d+)\] = \[(.*?)\];", rs, re.DOTALL)
        self.assertIsNotNone(m, "WINDOWS_ACTIVE not found in plan.rs")
        listed = re.findall(r'"([^"]+)"', m.group(2))
        self.assertEqual(int(m.group(1)), len(listed))
        self.assertEqual(len(listed), len(set(listed)))
        self.assertEqual(sorted(listed), sorted(stage.WINDOWS_ACTIVE))
        self.assertEqual(len(listed), 31)   # PRD BRN-11
        for ext in ("website", "theme", "themepack", "vbe", "jse", "wsh", "msc", "chm", "diagcab", "inf", "xll"):
            self.assertIn(ext, stage.WINDOWS_ACTIVE)

    def test_brn10_leaves_the_format_example_unchanged(self):
        self.assertEqual(stage.render_text(NAME, MAILS), EXPECTED.read_bytes())


class SanitizeTest(unittest.TestCase):
    def test_joliet_forbidden_semicolon(self):
        self.assertEqual(stage.sanitize("a;b;1"), "ab1")

    def test_forbidden_and_control_characters(self):
        self.assertEqual(stage.sanitize('a/b\\c:d*e?f"g<h>i|j'), "abcdefghij")
        self.assertEqual(stage.sanitize("x\x00y\x1fz\x7f"), "xyz")
        self.assertEqual(stage.sanitize("\u202eevil\u200f"), "evil")  # bidi overrides are format chars
        self.assertEqual(stage.sanitize("a\u2028b\u2029c"), "abc")  # Zl and Zp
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

    def src(self, gmail_id, idx=0, data=b"x" * 10):
        """An attachment file at the CONTRACT §2 path runs/<run_id>/attachments/<gmail_id>/<idx>."""
        p = self.files / gmail_id / str(idx)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return str(p)

    def plan(self, mails=None, **kw):
        if mails is None:
            mails = json.loads(json.dumps(MAILS))
            for i, m in enumerate(mails):
                for j, a in enumerate(m["attachments"]):
                    a["src"] = self.src(m["gmail_id"], j)
        for m in mails:
            for a in m.get("attachments") or []:
                is_file = isinstance(a.get("src"), str) and Path(a["src"]).is_file()
                if "size" not in a and is_file:
                    a["size"] = Path(a["src"]).stat().st_size
                if "sha256" not in a and is_file:
                    a["sha256"] = hashlib.sha256(Path(a["src"]).read_bytes()).hexdigest()
        p = {"version": 1, "plan_id": PLAN_ID, "label": "NOA_W51", "device": "/dev/sr0", "week_start": "2026-12-13",
             "person_name": NAME,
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
        # the disc gets the private, sha256-checked copy, not the run-folder file (BRN-8)
        self.assertEqual(lines[1], f"/Image1From{NAME}.jpg={self.work / 'att' / '0'}")
        self.assertEqual((self.work / "att" / "0").read_bytes(), (self.files / "a1" / "0").read_bytes())
        self.assertEqual(len(lines), 7)
        self.assertEqual((self.work / "label").read_text().strip(), "NOA_W51")
        self.assertFalse(list(self.work.rglob("*.eml")))

    def test_graft_escaping(self):
        self.assertEqual(stage.graft_escape("a=b\\c"), "a\\=b\\\\c")

    def test_label_rule(self):
        # BRN-3: at most 16 characters, the most Windows shows for a disc name (PO, 2026-12-21).
        for label in ("", "a" * 17, "a" * 32, "NOA W51", "נועה", "x-y", "x.y", "x\n"):
            self.bad(self.plan(label=label), "label")
        stage.validate(self.plan(label="a" * 16), self.data)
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
                                              "src": self.src("b2")}])]
        stage.validate(self.plan(mails=mails), self.data)

    def test_same_type_counts_up(self):
        p = self.plan(person_name="Dan", mails=[dict(MAILS[1], attachments=[
            {"type_group": "File", "name": "File1FromDan.txt", "src": self.src("b2", 0)}])])
        stage.validate(p, self.data)
        src = self.src("b2", 1)
        p["mails"][0]["attachments"].append({"type_group": "File", "name": "File2FromDan.txt", "src": src, "size": 10,
                                            "sha256": hashlib.sha256(Path(src).read_bytes()).hexdigest()})
        stage.validate(p, self.data)

    def test_joliet_length_limit(self):
        long_name = "א" * 91  # MailsFrom + 91 + .txt = 104 UTF-16 units
        self.bad(self.plan(person_name=long_name, mails=[MAILS[1]]), "Joliet")
        stage.validate(self.plan(person_name="א" * 90, mails=[MAILS[1]]), self.data)

    def one(self, src, gmail_id="b2"):
        """A plan whose only attachment has this src, on mail b2."""
        a = {"type_group": "File", "name": f"File1From{NAME}.json", "src": src, "size": 10}
        return self.plan(mails=[dict(MAILS[1], gmail_id=gmail_id, attachments=[a])])

    def test_sources_must_have_the_contract_shape(self):
        outside = Path(self.tmp.name) / "secret.json"
        outside.write_bytes(b"x" * 10)
        run = self.files.parent
        (run / "eml").mkdir()
        (run / "eml" / "b2.eml").write_bytes(b"x" * 10)
        (run / "run.sqlite").write_bytes(b"x" * 10)
        a1 = self.src("a1")
        for src in (str(outside),
                    str(self.files / "b2" / ".." / ".." / ".." / ".." / ".." / "secret.json"),
                    str(run / "eml" / "b2.eml"),        # no .eml on the disc (§8.1)
                    str(run / "run.sqlite"),
                    a1,                                  # another mail's attachment
                    str(self.files / "b2" / "x"),        # idx must be a number
                    "attachments/b2/0", "", None, 5):
            self.bad(self.one(src), "attachment src")

    def test_newline_in_src_cant_add_a_graft_line(self):
        good = self.src("b2")
        for evil in (good + "\n/home/user/.ssh/id_ed25519", "/etc/passwd\n" + good, good + "\r", good + "\x00"):
            self.bad(self.one(evil), "control characters")

    def test_runs_outside_data_dir_rejected(self):
        other = Path(self.tmp.name) / "other" / "runs" / "20261221T100000Z" / "attachments" / "b2"
        other.mkdir(parents=True)
        (other / "0").write_bytes(b"x" * 10)
        self.bad(self.one(str(other / "0")), "must be under")

    def test_symlinks_rejected(self):
        outside = Path(self.tmp.name) / "token.json"
        outside.write_bytes(b"x" * 10)
        link = self.files / "b2" / "0"
        link.parent.mkdir(parents=True)
        link.symlink_to(outside)
        self.bad(self.one(str(link)), "symlink")
        real = Path(self.tmp.name) / "elsewhere"
        real.mkdir()
        (real / "0").write_bytes(b"x" * 10)
        (self.files / "c3").symlink_to(real, target_is_directory=True)
        self.bad(self.one(str(self.files / "c3" / "0"), gmail_id="c3"), "symlink")

    def test_directory_is_not_a_file(self):
        (self.files / "b2" / "0").mkdir(parents=True)
        self.bad(self.one(str(self.files / "b2" / "0")), "regular file")

    def test_data_dir_through_a_symlink_is_fine(self):
        alias = Path(self.tmp.name) / "data-link"
        alias.symlink_to(self.data, target_is_directory=True)
        src = str(alias / "runs" / "20261221T100000Z" / "attachments" / "b2" / "0")
        self.src("b2")
        stage.validate(self.one(src), self.data)

    def test_bad_gmail_id(self):
        for gid in ("../x", "a b", "", None, "a\nb", ".", "..", "a/b", "x" * 129):
            self.bad(self.plan(mails=[dict(MAILS[1], gmail_id=gid)]), "gmail_id")

    def test_gmail_id_pattern_matches_ingest(self):
        # ingest.rs accepts ^[A-Za-z0-9_.-]{1,128}$; every id it accepts must be burnable
        for gid in ("18c2f.a-b_C", "x" * 128, "a.b"):
            self.src(gid)
            stage.validate(self.one(str(self.files / gid / "0"), gmail_id=gid), self.data)

    def test_fifo_is_refused_without_hanging(self):
        fifo = self.files / "b2" / "0"
        fifo.parent.mkdir(parents=True)
        os.mkfifo(fifo)
        self.bad(self.one(str(fifo)), "regular file")  # returns at once instead of blocking in open()

    def test_fifo_swapped_in_after_lstat_does_not_hang(self):
        fifo = self.files / "b2" / "0"
        fifo.parent.mkdir(parents=True)
        os.mkfifo(fifo)
        reg = os.stat_result((stat.S_IFREG | 0o644, 1, 1, 1, 0, 0, 10, 0, 0, 0))
        with mock.patch.object(stage.os, "lstat", return_value=reg):  # lstat saw a file; now it's a FIFO
            self.bad(self.one(str(fifo)), "changed while it was checked")

    def test_file_swapped_after_validation(self):
        orig = stage.validate

        def validate_then_swap(*a, **k):
            files = orig(*a, **k)
            path = files[0][1]
            new = path.with_name("swap")
            new.write_bytes(b"y" * 10)  # same size; made while the old file exists, so a different inode
            os.replace(new, path)
            return files

        with mock.patch.object(stage, "validate", validate_then_swap), self.assertRaises(stage.PlanError) as cm:
            stage.stage(self.plan(), self.work, self.data)
        self.assertIn("changed after validation", str(cm.exception))
        self.assertFalse((self.work / "graft.list").exists())

    def test_file_replaced_by_symlink_after_validation(self):
        orig = stage.validate
        outside = Path(self.tmp.name) / "token.json"
        outside.write_bytes(b"x" * 10)

        def validate_then_link(*a, **k):
            files = orig(*a, **k)
            files[0][1].unlink()
            files[0][1].symlink_to(outside)
            return files

        with mock.patch.object(stage, "validate", validate_then_link), self.assertRaises(stage.PlanError):
            stage.stage(self.plan(), self.work, self.data)

    def test_payload_limit(self):
        big = self.files / "b2" / "0"
        big.parent.mkdir(parents=True)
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
        for dev in ("/tmp/x", "/dev/sr0; rm -rf /", "/dev/sda", "/dev/nvme0n1", "/dev/null", "/dev/sr", "/dev/sr123",
                    "/dev/sr0\n", None, 0):
            self.bad(self.plan(device=dev), "device")
        for dev in ("/dev/sr0", "/dev/sr1", "/dev/sr10"):
            stage.validate(self.plan(device=dev), self.data)

    def test_plan_id(self):
        for pid in (None, "", "p1", "20261221T101500Z", "20261221T101500Z-", "../20261221T101500Z-1", 7):
            self.bad(self.plan(plan_id=pid), "plan_id")
        stage.validate(self.plan(plan_id="20261221T101500Z-12"), self.data)

    def test_sha256_is_required(self):
        for sha in (None, "", "ab" * 31, "AB" * 32, "zz" * 32):
            p = self.plan()
            p["mails"][0]["attachments"][0]["sha256"] = sha
            self.bad(p, "sha256")

    def test_content_must_match_run_sqlite(self):
        p = self.plan()
        p["mails"][0]["attachments"][0]["sha256"] = "0" * 64
        with self.assertRaises(stage.PlanError) as cm:
            stage.stage(p, self.work, self.data)
        self.assertIn("differs from run.sqlite", str(cm.exception))
        self.assertFalse((self.work / "graft.list").exists())

    def test_content_changed_in_place_after_validation(self):
        orig = stage.validate

        def validate_then_rewrite(*a, **k):
            files = orig(*a, **k)
            files[0][1].write_bytes(b"y" * 10)  # same inode, same size, other bytes
            return files

        with mock.patch.object(stage, "validate", validate_then_rewrite), self.assertRaises(stage.PlanError) as cm:
            stage.stage(self.plan(), self.work, self.data)
        self.assertIn("differs from run.sqlite", str(cm.exception))

    def test_week_start(self):
        for ws in (None, "", "13/12/2026", "2026-12-14"):  # missing, malformed, a Monday
            self.bad(self.plan(week_start=ws), "week_start")
        # every mail must be in the week: Sat 23:59 local is in, Sun 00:00 local is the next week
        self.bad(self.plan(week_start="2026-12-06"), "not in the week")
        late = [dict(MAILS[1], original_sent_at="2026-12-20T00:00:00+02:00")]
        self.bad(self.plan(mails=late), "not in the week")
        sat = [dict(MAILS[1], original_sent_at="2026-12-19T23:59:59+02:00")]
        stage.validate(self.plan(mails=sat), self.data)

    def test_duplicate_mail(self):
        self.bad(self.plan(mails=[MAILS[1], MAILS[1]]), "twice")

    def test_extension_rule(self):
        for ext in ("eml", "JPG", "a" * 11, "jp g", "פדף", "tar.gz"):
            a = {"type_group": "File", "name": f"File1From{NAME}.{ext}", "src": self.src("b2"), "size": 10}
            self.bad(self.plan(mails=[dict(MAILS[1], attachments=[a])]), "should be")
        for name in (f"File1From{NAME}", f"File1From{NAME}.abcdefghij", f"File1From{NAME}.7z",
                     f"File1From{NAME}.bin", f"File1From{NAME}.url.bin", f"File1From{NAME}.library-ms.bin"):
            a = {"type_group": "File", "name": name, "src": self.src("b2"), "size": 10}
            stage.validate(self.plan(mails=[dict(MAILS[1], attachments=[a])]), self.data)

    def test_windows_active_extensions_must_end_in_bin(self):
        # BRN-11: the plan must name them with .bin; the bare name is refused (the app and stage.py agree)
        for ext in sorted(stage.WINDOWS_ACTIVE):
            for name in (f"File1From{NAME}.{ext}", f"File1From{NAME}.{ext}.exe", f"File1From{NAME}.{ext}.bin.bin"):
                a = {"type_group": "File", "name": name, "src": self.src("b2"), "size": 10}
                self.bad(self.plan(mails=[dict(MAILS[1], attachments=[a])]), "should be")
            a = {"type_group": "File", "name": f"File1From{NAME}.{ext}.bin", "src": self.src("b2"), "size": 10}
            stage.validate(self.plan(mails=[dict(MAILS[1], attachments=[a])]), self.data)
        # .bin after an ordinary extension is no neutralizing, and is not allowed either
        a = {"type_group": "File", "name": f"File1From{NAME}.pdf.bin", "src": self.src("b2"), "size": 10}
        self.bad(self.plan(mails=[dict(MAILS[1], attachments=[a])]), "should be")

    def test_a_person_name_ending_in_a_windows_extension_needs_bin_too(self):
        # "Dan.exe" is a valid name; an attachment with no extension of its own would end in ".exe"
        person = "Dan.EXE"
        for good, bad in ((f"File1From{person}.bin", f"File1From{person}"), (f"File1From{person}.pdf", None)):
            a = {"type_group": "File", "name": good, "src": self.src("b2"), "size": 10}
            stage.validate(self.plan(mails=[dict(MAILS[1], attachments=[a])], person_name=person), self.data)
            if bad:
                b = {"type_group": "File", "name": bad, "src": self.src("b2"), "size": 10}
                self.bad(self.plan(mails=[dict(MAILS[1], attachments=[b])], person_name=person), "should be")

    def test_the_bin_name_is_the_one_on_the_txt_line(self):
        a = {"type_group": "File", "name": f"File1From{NAME}.url.bin", "src": self.src("b2"), "size": 10}
        mail = dict(MAILS[1], attachments=[a])
        self.assertIn(f"File1From{NAME}.url.bin".encode(), stage.render_text(NAME, [mail]))

    def plan_file(self, plan):
        d = self.data / "app" / "burn"
        d.mkdir(parents=True, exist_ok=True)
        d.chmod(0o700)   # as the app makes them: the operator's own (umask may be 002)
        f = d / f"{plan['plan_id']}.json"
        f.write_text(json.dumps(plan), encoding="utf-8")
        f.chmod(0o600)
        return f

    def test_data_dir_must_be_absolute(self):
        plan_path = self.plan_file(self.plan())
        plan_path.write_text(json.dumps(self.plan()), encoding="utf-8")
        env = dict(os.environ, MAIL_SENTINEL_DATA="relative/data")
        r = subprocess.run([sys.executable, str(STAGE), str(plan_path), str(self.work)], env=env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("absolute", r.stderr)

    def test_cli_plan_must_be_in_app_burn_under_its_id(self):
        env = dict(os.environ, MAIL_SENTINEL_DATA=str(self.data))
        good = self.plan_file(self.plan())
        for path in (Path(self.tmp.name) / good.name, good.with_name("20261221T101500Z-9.json")):
            path.write_bytes(good.read_bytes())
            r = subprocess.run([sys.executable, str(STAGE), str(path), str(self.work)], env=env,
                               capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 2, path)
            self.assertIn("app/burn/<plan_id>.json", r.stderr)

    def test_cli_plan_and_burn_dir_must_be_private(self):
        env = dict(os.environ, MAIL_SENTINEL_DATA=str(self.data))
        plan_path = self.plan_file(self.plan())
        for target, mode in ((plan_path, 0o666), (plan_path.parent, 0o777)):
            target.chmod(mode)
            r = subprocess.run([sys.executable, str(STAGE), str(plan_path), str(self.work)], env=env,
                               capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 2, oct(mode))
            self.assertIn("operator's own", r.stderr)
            target.chmod(0o700 if target.is_dir() else 0o600)

    def test_cli_exit_codes(self):
        env = dict(os.environ, MAIL_SENTINEL_DATA=str(self.data))
        plan_path = self.plan_file(self.plan(label="bad label"))
        r = subprocess.run([sys.executable, str(STAGE), str(plan_path), str(self.work)], env=env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("invalid plan", r.stderr)
        plan_path = self.plan_file(self.plan())
        r = subprocess.run([sys.executable, str(STAGE), str(plan_path), str(self.work)], env=env,
                           capture_output=True, text=True, check=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(r.stdout.strip().isdigit())


if __name__ == "__main__":
    unittest.main()
