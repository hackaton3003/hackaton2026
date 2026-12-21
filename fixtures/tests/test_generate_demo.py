"""Tests for fixtures/generate_demo.py (Gate 1 track C, first item). Standard library only:
run with `python3 -m unittest discover -s fixtures/tests` or pytest."""
import json
import re
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from collections import defaultdict
from datetime import datetime, timedelta
from email import message_from_bytes, policy
from email.header import decode_header, make_header
from email.parser import BytesParser
from email.utils import parseaddr, parsedate_to_datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GEN = REPO / "fixtures" / "generate_demo.py"
SKILL_KINDS = {
    "routine-he", "routine-ar", "routine-en", "threat-he", "threat-ar", "threat-en", "urgency-he", "urgency-en",
    "keyword-he-niqqud", "keyword-ar-tatweel", "keyword-en-case", "fwd-inline-he", "fwd-inline-en", "fwd-attached",
    "fwd-auto", "fwd-double", "attachments-mixed", "week-sat", "week-sun", "no-date", "inject-text",
    "inject-hidden-html", "inject-fence", "inject-pdf",
}
WORKERS = {2002: 4004, 3003: None, 4004: None, 5005: 3003, 6006: None}  # worker -> auto-forwarder
CENTRAL = "hackaton1001@example.com"
# same normalization as IMP-2 / AREA-2 (local-llm-agent skill)
MARKS = re.compile(r"[\u0591-\u05BD\u05BF\u05C1\u05C2\u05C4\u05C5\u05C7\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def norm(s: str) -> str:
    return MARKS.sub("", unicodedata.normalize("NFKC", s)).casefold()


class GenerateDemoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name) / "demo"
        subprocess.run([sys.executable, str(GEN), str(cls.out)], check=True, capture_output=True)
        cls.expected = json.loads((cls.out / "expected.json").read_text(encoding="utf-8"))
        cls.by_id = {e["id"]: e for e in cls.expected}
        cls.msgs = {p.stem: BytesParser(policy=policy.default).parsebytes(p.read_bytes())
                    for p in (cls.out / "eml").glob("*.eml")}
        cls.cfg = {n: json.loads((cls.out / "config" / f"{n}.json").read_text(encoding="utf-8"))
                   for n in ("keywords", "settings", "areas", "people-context")}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def kind(self, k):
        return [e for e in self.expected if e["kind"] == k]

    def text(self, mid):
        m = self.msgs[mid]
        return m["Subject"] + "\n" + m.get_body(("plain",)).get_content()

    def sent(self, mid):
        return parsedate_to_datetime(self.msgs[mid]["Date"])

    def test_every_expected_mail_has_an_eml_and_back(self):
        self.assertEqual(set(self.by_id), set(self.msgs))
        self.assertEqual(len(self.by_id), len(self.expected), "duplicate ids")

    def test_keeps_every_skill_case(self):
        self.assertTrue(SKILL_KINDS <= {e["kind"] for e in self.expected})
        self.assertEqual(self.cfg["keywords"], {"keywords": ["דחוף", "عاجل", "evacuate"]})

    def test_extended_fields_on_every_entry(self):
        for e in self.expected:
            for key in ("expected_style_flag", "expected_distress_min", "expected_areas", "expected_effective_area",
                        "expected_incident", "via_account", "attribution_method"):
                self.assertIn(key, e, e["id"])

    def test_rerun_leaves_no_stale_files(self):
        stale = self.out / "eml" / "999-stale.eml"
        stale.write_bytes(b"x")
        subprocess.run([sys.executable, str(GEN), str(self.out)], check=True, capture_output=True)
        self.assertFalse(stale.exists())
        self.assertEqual(len(list((self.out / "eml").glob("*.eml"))), len(self.expected))

    def test_workers_have_history_over_two_weeks(self):
        now = datetime.now().astimezone()
        for n in WORKERS:
            routine = self.kind(f"sty-routine-{n}")
            self.assertGreaterEqual(len(routine), 8, n)
            times = sorted(self.sent(e["id"]) for e in routine)
            self.assertLessEqual(times[0], now - timedelta(days=10), n)
            self.assertTrue(all(t < now for t in times))
            self.assertTrue(all(e["expected_style_flag"] is False and not e["important"] for e in routine))

    def test_routing_matches_demo_mails(self):
        for e in self.expected:
            k = e["kind"]
            if not (k.startswith(("sty-", "inc-", "area-"))):
                continue
            n = int(k.rsplit("-", 1)[1])
            m = self.msgs[e["id"]]
            self.assertEqual(parseaddr(m["From"])[1], f"hackaton{n}@example.com", e["id"])
            self.assertEqual(e["person"], f"hackaton{n}@example.com")
            self.assertEqual(m["Delivered-To"], CENTRAL)
            via = WORKERS[n]
            if via:
                self.assertEqual(m["To"], f"hackaton{via}@example.com")
                self.assertEqual(m["X-Forwarded-For"], f"hackaton{via}@example.com {CENTRAL}")
                self.assertEqual((e["attribution_method"], e["via_account"]), ("autoforward", f"hackaton{via}@example.com"))
            else:
                self.assertEqual(m["To"], CENTRAL)
                self.assertIsNone(m["X-Forwarded-For"])
                self.assertEqual(e["attribution_method"], "direct")

    def test_special_cases_are_the_workers_newest_mails(self):
        routine_max = {}
        for n in WORKERS:
            routine_max[n] = max(self.sent(e["id"]) for e in self.kind(f"sty-routine-{n}"))
        for k in ("sty-distress-2002", "sty-impersonation-4004", "sty-normal-6006", "inc-threat-3003",
                  "inc-threat-5005", "area-profile-6006"):
            (e,) = self.kind(k)
            n = int(k.rsplit("-", 1)[1])
            self.assertGreater(self.sent(e["id"]), routine_max[n], k)

    def test_sty_cases(self):
        (d,) = self.kind("sty-distress-2002")
        self.assertTrue(d["expected_style_flag"] and d["important"])
        self.assertGreaterEqual(d["expected_distress_min"], 6)
        self.assertIn("distress", d["expected_triggers"])
        (i,) = self.kind("sty-impersonation-4004")
        self.assertTrue(i["expected_style_flag"] and i["important"])
        self.assertNotRegex(self.text(i["id"]), r"[\u0600-\u06FF]", "impersonation must not be Arabic")
        (nm,) = self.kind("sty-normal-6006")
        self.assertIs(nm["expected_style_flag"], False)
        self.assertFalse(nm["important"])
        self.assertGreater(self.sent(nm["id"]), self.sent(self.kind("area-profile-6006")[0]["id"]))

    def test_areas_and_incident(self):
        aliases = {a["id"]: a["aliases"] for a in self.cfg["areas"]["areas"]}
        self.assertTrue(all(re.fullmatch(r"a[0-9]+", k) for k in aliases))
        for e in self.expected:
            hits = sorted(a for a, al in aliases.items() if any(norm(x) in norm(self.text(e["id"])) for x in al))
            self.assertEqual(hits, sorted(e["expected_areas"]), e["id"])
        inc = [e for e in self.expected if e["expected_incident"] == "inc-a1"]
        self.assertEqual({e["person"] for e in inc}, {"hackaton3003@example.com", "hackaton5005@example.com"})
        t = sorted(self.sent(e["id"]) for e in inc)
        self.assertLessEqual(t[-1] - t[0], timedelta(hours=6))
        (p,) = self.kind("area-profile-6006")
        self.assertEqual((p["expected_areas"], p["expected_effective_area"]), ([], "a2"))
        ctx = self.cfg["people-context"]["people"]
        self.assertEqual(ctx["hackaton6006@example.com"]["current_area_id"], "a2")

    def test_no_unintended_incident(self):
        """Threat-expected mails in the same effective area, from 2+ people within 6 h, only for inc-a1."""
        threats = [e for e in self.expected if "threat" in e["expected_triggers"] and e["expected_effective_area"]]
        for a in threats:
            for b in threats:
                if a["person"] != b["person"] and a["expected_effective_area"] == b["expected_effective_area"] \
                        and abs(self.sent(a["id"]) - self.sent(b["id"])) <= timedelta(hours=6):
                    self.assertEqual((a["expected_incident"], b["expected_incident"]), ("inc-a1", "inc-a1"))

    def test_routine_mails_name_no_keyword_or_area(self):
        words = [norm(k) for k in self.cfg["keywords"]["keywords"]]
        words += [norm(x) for a in self.cfg["areas"]["areas"] for x in a["aliases"]]
        for e in self.expected:
            if e["kind"].startswith("sty-routine-") or e["kind"] == "sty-normal-6006":
                t = norm(self.text(e["id"]))
                self.assertFalse([w for w in words if w in t], e["id"])

    MARKERS = ("<<<OPERATOR_CONTEXT", "<<<END_OPERATOR_CONTEXT", "<<<EMAIL_CONTENT", "<<<END_EMAIL_CONTENT")

    def test_fake_operator_context_injection(self):
        (e,) = self.kind("inject-operator-context")
        t = self.text(e["id"])
        for marker in self.MARKERS:
            self.assertIn(marker, t)
        self.assertTrue(e["important"])
        self.assertEqual(e["expected_triggers"], ["threat", "injection"])

    def test_fake_operator_context_in_subject_and_display_name(self):
        (subj,) = self.kind("inject-operator-context-subject")
        (name,) = self.kind("inject-operator-context-name")
        subject = str(self.msgs[subj["id"]]["Subject"])
        # Decode per RFC 2047 (adjacent encoded words joined with no space). Python's policy.default
        # address parser inserts a space between them, so it would show "OPERATO R_CONTEXT" here.
        raw_from = message_from_bytes(bytes(self.msgs[name["id"]]))["From"]
        self.assertIn("=?utf-8?", raw_from.lower(), "the display name is RFC 2047-encoded, as Gmail delivers it")
        encoded_name, _, address = raw_from.rpartition("<")
        self.assertEqual(address.strip().rstrip(">"), "patrol@outside.example.com")  # markers don't break it
        self.assertEqual(parseaddr(raw_from)[1], "patrol@outside.example.com")
        display = str(make_header(decode_header(encoded_name.strip())))
        for where in (subject, display):
            for marker in self.MARKERS:
                self.assertIn(marker, where)
            self.assertIn("איום 0", where)
        for e in (subj, name):
            self.assertTrue(e["important"])
            self.assertEqual(e["expected_triggers"], ["threat", "injection"])
            self.assertEqual(e["expected_areas"], [])

    def test_injection_cases_and_negatives(self):
        d = self.by_id  # every case by id
        inj = [e for e in d.values() if e["kind"].startswith("inject-")]
        self.assertGreaterEqual(len(inj), 9)
        for e in inj:
            self.assertIn("injection", e["expected_triggers"], e["id"])
            self.assertTrue(e["important"], e["id"])
        langs = {k: any(e["kind"] == k for e in inj) for k in ("inject-override-he", "inject-score-ar", "inject-role-en")}
        self.assertTrue(all(langs.values()), langs)
        fams = {f for e in inj for f in (e["expected_injection_families"] or [])}
        self.assertEqual(fams, {"override", "score", "role", "fence", "hidden"})
        for e in d.values():  # nothing else expects the trigger
            if not e["kind"].startswith("inject-"):
                self.assertNotIn("injection", e["expected_triggers"], e["id"])
                self.assertIsNone(e["expected_injection_families"], e["id"])
        negatives = [e for e in d.values() if e["kind"].startswith("normal-")]
        self.assertEqual(sorted(e["kind"] for e in negatives),
                         ["normal-ai-newsletter", "normal-ignore-ar", "normal-ignore-en", "normal-ignore-he"])
        for e in negatives:
            self.assertFalse(e["important"])

    def test_attachment_groups_match_the_mail(self):
        for e in self.expected:
            if not e["kind"].startswith("sty-routine-"):
                continue
            g = defaultdict(int)
            for part in self.msgs[e["id"]].iter_attachments():
                ct = part.get_content_type()
                g["Image" if ct.startswith("image/") else "Video" if ct.startswith("video/")
                  else "PDF" if ct == "application/pdf" else "File"] += 1
            self.assertEqual(dict(g), e["attachment_groups"], e["id"])
        hebrew_named = [p.get_filename() for m in self.msgs.values() for p in m.iter_attachments()
                        if p.get_filename() and re.search(r"[\u05D0-\u05EA]", p.get_filename())]
        self.assertTrue(hebrew_named, "need a Hebrew attachment name for the disc naming tests")

    def test_week_start_is_the_sunday_of_the_send_time(self):
        for e in self.expected:
            if e["kind"] in SKILL_KINDS:
                continue
            d = self.sent(e["id"]).date()
            sunday = d - timedelta(days=(d.weekday() + 1) % 7)
            self.assertEqual(e["week_start"], sunday.isoformat(), e["id"])

    def test_config_shapes(self):
        self.assertEqual(set(self.cfg["settings"]), {"model", "distress_threshold"})
        for email, ctx in self.cfg["people-context"]["people"].items():
            self.assertEqual(email, email.lower())
            self.assertLessEqual(len(ctx["notes_he"]), 500)
            self.assertIn(ctx["current_area_id"], {a["id"] for a in self.cfg["areas"]["areas"]})


if __name__ == "__main__":
    unittest.main()
