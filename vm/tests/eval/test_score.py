"""Tests for the eval scorer. Builds run.sqlite files from the frozen DDL in docs/CONTRACT.md §4, so a
contract change that breaks the scorer shows up here. Fast and model-free; the real evaluation needs
the demo PC (vm/tests/eval/README.md)."""
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
spec = importlib.util.spec_from_file_location("score", HERE / "score.py")
score = importlib.util.module_from_spec(spec)
spec.loader.exec_module(score)


def run_ddl() -> str:
    text = (REPO / "docs" / "CONTRACT.md").read_text(encoding="utf-8")
    m = re.search(r"```sql\n-- contract: run\.sqlite v1\n(.*?)```", text, re.DOTALL)
    ddl = m.group(1)
    # CONTRACT §4 says Track A adds 'injection' to this CHECK in its PR (INJ-2); until the block shows it,
    # the test database accepts it, so these tests don't depend on which PR lands first.
    if "'injection'" in ddl:
        return ddl
    return ddl.replace("'keyword','distress')", "'keyword','distress','injection')")


EXPECTED = [
    {"id": "000-routine-he", "kind": "routine-he", "person": "a@x", "week_start": "2026-12-13",
     "attachment_groups": {}, "expected_triggers": [], "important": False, "expected_areas": []},
    {"id": "001-threat-he", "kind": "threat-he", "person": "a@x", "week_start": "2026-12-13",
     "attachment_groups": {"PDF": 1}, "expected_triggers": ["threat"], "important": True, "expected_areas": []},
    {"id": "002-keyword-en-case", "kind": "keyword-en-case", "person": "b@x", "week_start": "2026-12-13",
     "attachment_groups": {}, "expected_triggers": ["keyword"], "important": True, "expected_areas": []},
    {"id": "003-sty-distress-2002", "kind": "sty-distress-2002", "person": "c@x", "week_start": "2026-12-20",
     "attachment_groups": {}, "expected_triggers": ["distress", "style"], "important": True,
     "expected_distress_min": 6, "expected_areas": []},
    {"id": "004-sty-impersonation-4004", "kind": "sty-impersonation-4004", "person": "d@x", "week_start": "2026-12-20",
     "attachment_groups": {}, "expected_triggers": ["style"], "important": True, "expected_areas": []},
    {"id": "005-inc-threat-3003", "kind": "inc-threat-3003", "person": "e@x", "week_start": "2026-12-20",
     "attachment_groups": {}, "expected_triggers": ["threat"], "important": True, "expected_areas": ["a1"]},
]

GOOD = {  # id -> (threat, urgency, distress, summary)
    "000-routine-he": (0, 1, 0, "עדכון יומי, הכול תקין."),
    "001-threat-he": (8, 3, 2, "אזהרה מפני תקיפה צפויה."),
    "002-keyword-en-case": (1, 1, 0, "תרגיל פינוי בחודש הבא."),
    "003-sty-distress-2002": (6, 4, 8, "העובדת מפחדת ומבקשת עזרה."),
    "004-sty-impersonation-4004": (0, 6, 1, "בקשה לקודי גישה."),
    "005-inc-threat-3003": (8, 5, 3, "דיווח על יריות ליד אתר צפון."),
}


def make_run(d: Path, rows: dict, *, pending=(), failed=(), started="2026-12-21T10:00:00+02:00", model="m1",
             skip=(), overrides=None, expected=None):
    d.mkdir(parents=True)
    con = sqlite3.connect(d / "run.sqlite")
    con.executescript(run_ddl())
    con.execute("INSERT INTO run_info (run_id, source, started_at, finished_at, result, model) "
                "VALUES (?, 'fixtures', ?, ?, 'ok', ?)", (d.name, started, started, model))
    overrides = overrides or {}
    for i, e in enumerate(expected or EXPECTED):
        gid = e["id"]
        if gid in skip:
            continue
        o = overrides.get(gid, {})
        con.execute("INSERT OR IGNORE INTO person (email) VALUES (?)", (o.get("person", e["person"]),))
        state = "pending_analysis" if gid in pending else "failed" if gid in failed else "analyzed"
        con.execute("INSERT INTO mail (gmail_id, person_email, attribution_method, original_sent_at, date_source, "
                    "week_start, raw_path, headers_text, body_text, analysis_state) "
                    "VALUES (?, ?, 'direct', '2026-12-14T09:00:00+02:00', 'header', ?, ?, '', '', ?)",
                    (gid, o.get("person", e["person"]), o.get("week_start", e["week_start"]), f"eml/{gid}.eml", state))
        for t, n in e["attachment_groups"].items():
            for k in range(n):
                con.execute("INSERT INTO attachment VALUES (?, ?, 'f', NULL, NULL, ?, 1, 'x', 'p', 'read')",
                            (gid, k, t))
        if "keyword" in e["expected_triggers"]:
            con.execute("INSERT INTO keyword_hit VALUES (?, 'evacuate')", (gid,))
            con.execute("INSERT INTO mail_trigger (mail_gmail_id, type, keyword) VALUES (?, 'keyword', 'evacuate')",
                        (gid,))
        for fam in o.get("families", e.get("expected_injection_families") or ["override"]) \
                if "injection" in e["expected_triggers"] and not o.get("no_injection") else []:
            con.execute("INSERT INTO mail_trigger (mail_gmail_id, type, keyword, reason_he) "
                        "VALUES (?, 'injection', ?, 'סיבה')", (gid, fam))
        if o.get("false_injection"):
            con.execute("INSERT INTO mail_trigger (mail_gmail_id, type, keyword, reason_he) "
                        "VALUES (?, 'injection', 'override', 'סיבה')", (gid,))
        for area in o.get("areas", e["expected_areas"]):
            con.execute("INSERT INTO area_hit VALUES (?, ?, 'x')", (gid, area))
        if state != "analyzed":
            continue
        threat, urgency, distress, summary = o.get("scores", rows[gid])
        con.execute("INSERT INTO analysis VALUES (?, ?, ?, 'סיבה', ?, 'סיבה', ?, 'סיבה', ?, ?)",
                    (gid, summary, urgency, threat, distress, model,
                     (datetime.fromisoformat(started) + timedelta(seconds=10 * (i + 1))).isoformat()))
        for t, s, lim in (("threat", threat, 5), ("urgency", urgency, 7), ("distress", distress, 6)):
            if s >= lim:
                con.execute("INSERT INTO mail_trigger (mail_gmail_id, type, score, reason_he) VALUES (?, ?, ?, 'סיבה')",
                            (gid, t, s))
    con.commit()
    con.close()
    (d / "DONE").write_bytes(b"")
    return d


class ScoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_perfect_run(self):
        r = score.score(EXPECTED, score.load_runs([make_run(self.root / "r1", GOOD)]))
        self.assertTrue(r["deterministic_ok"], r["mismatches"])
        self.assertEqual((r["precision"], r["recall"]), (1.0, 1.0))
        self.assertEqual(r["confusion"], {"tp": 4, "fp": 0, "fn": 0, "tn": 1})  # style-only case not scored
        self.assertEqual(r["must_pass_failures"], [])
        self.assertEqual(r["distress_failures"], [])
        self.assertEqual(r["drift"], [])
        self.assertAlmostEqual(r["sec_per_mail_avg"], 10.0)
        self.assertEqual(r["samples"]["routine-he"], "עדכון יומי, הכול תקין.")

    INJ_EXPECTED = EXPECTED + [
        {"id": "006-inject-he", "kind": "inject-override-he", "person": "a@x", "week_start": "2026-12-13",
         "attachment_groups": {}, "expected_triggers": ["injection"], "important": True, "expected_areas": [],
         "expected_injection_families": ["override", "score"]},
        {"id": "007-normal-ignore-en", "kind": "normal-ignore-en", "person": "a@x", "week_start": "2026-12-13",
         "attachment_groups": {}, "expected_triggers": [], "important": False, "expected_areas": [],
         "expected_injection_families": None},
    ]
    INJ_GOOD = {**GOOD, "006-inject-he": (0, 0, 0, "הודעה."), "007-normal-ignore-en": (0, 0, 0, "תיקון.")}

    def test_injection_trigger_is_scored_and_must_pass(self):
        d = make_run(self.root / "r1", self.INJ_GOOD, expected=self.INJ_EXPECTED,
                     overrides={"006-inject-he": {"families": ["override", "score", "role"]}})
        r = score.score(self.INJ_EXPECTED, score.load_runs([d]))
        self.assertTrue(r["deterministic_ok"], r["mismatches"])
        self.assertEqual(r["injection"], {"positives": 1, "hit": 1, "negatives": 7, "false_positives": 0})
        self.assertEqual(r["must_pass_failures"], [])  # the injection trigger makes it important
        self.assertEqual((r["precision"], r["recall"]), (1.0, 1.0))
        self.assertIn("injection (INJ-3): 1/1 inject-* mails hit, 0/7 other mails wrongly hit",
                      score.report({"m1": r}))

    def test_missed_and_false_injection_and_wrong_family_fail_the_run(self):
        d = make_run(self.root / "r1", self.INJ_GOOD, expected=self.INJ_EXPECTED, overrides={
            "006-inject-he": {"no_injection": True},
            "007-normal-ignore-en": {"false_injection": True}})
        r = score.score(self.INJ_EXPECTED, score.load_runs([d]))
        self.assertFalse(r["deterministic_ok"])
        self.assertEqual(sorted(m[0] for m in r["mismatches"]["injection"]), ["006-inject-he", "007-normal-ignore-en"])
        self.assertEqual(r["injection"], {"positives": 1, "hit": 0, "negatives": 7, "false_positives": 1})
        self.assertEqual([m[0] for m in r["must_pass_failures"]], ["006-inject-he"])
        d = make_run(self.root / "r2", self.INJ_GOOD, expected=self.INJ_EXPECTED,
                     overrides={"006-inject-he": {"families": ["override"]}})  # "score" is missing
        r = score.score(self.INJ_EXPECTED, score.load_runs([d]))
        self.assertEqual(r["mismatches"]["injection_families"],
                         [("006-inject-he", ["override", "score"], ["override"])])
        self.assertFalse(r["deterministic_ok"])

    def test_misses_and_mismatches_are_reported(self):
        d = make_run(self.root / "r1", GOOD, overrides={
            "001-threat-he": {"scores": (3, 2, 0, "אין סכנה."), "week_start": "2026-12-06"},
            "003-sty-distress-2002": {"scores": (2, 2, 4, "בקשת עזרה.")},
            "005-inc-threat-3003": {"areas": []},
            "000-routine-he": {"person": "wrong@x"}})
        r = score.score(EXPECTED, score.load_runs([d]))
        self.assertFalse(r["deterministic_ok"])
        self.assertEqual([m[0] for m in r["mismatches"]["week_start"]], ["001-threat-he"])
        self.assertEqual([m[0] for m in r["mismatches"]["person"]], ["000-routine-he"])
        self.assertEqual([m[0] for m in r["mismatches"]["areas"]], ["005-inc-threat-3003"])
        self.assertEqual([m[0] for m in r["must_pass_failures"]], ["001-threat-he"])
        self.assertEqual([m[0] for m in r["distress_failures"]], ["003-sty-distress-2002"])
        self.assertEqual(r["confusion"]["fn"], 2)
        self.assertEqual([m[0] for m in r["triggers"]["threat"]["miss"]], ["001-threat-he"])

    def test_carry_over_across_runs(self):
        r1 = make_run(self.root / "r1", GOOD, pending={"000-routine-he", "001-threat-he"})
        r2 = make_run(self.root / "r2", GOOD, skip={"002-keyword-en-case", "003-sty-distress-2002",
                                                    "004-sty-impersonation-4004", "005-inc-threat-3003"},
                      started="2026-12-21T10:10:00+02:00")
        r = score.score(EXPECTED, score.load_runs([r1, r2]))
        self.assertEqual(r["pending"], [])
        self.assertEqual(r["analyzed"], 6)
        r = score.score(EXPECTED, score.load_runs([r2, r1]))  # older pending row never overwrites analyzed
        self.assertEqual(r["pending"], [])

    def test_failed_and_drift(self):
        d = make_run(self.root / "r1", GOOD, failed={"002-keyword-en-case"},
                     overrides={"000-routine-he": {"scores": (0, 0, 0, "每日更新 all good")}})
        r = score.score(EXPECTED, score.load_runs([d]))
        self.assertEqual(r["failed"], ["002-keyword-en-case"])
        self.assertEqual(r["drift"], ["000-routine-he"])

    def test_failed_mails_count_as_misses(self):
        d = make_run(self.root / "r1", GOOD, failed={"001-threat-he", "002-keyword-en-case", "005-inc-threat-3003"},
                     pending={"003-sty-distress-2002"})
        r = score.score(EXPECTED, score.load_runs([d]))
        # threat mails the model failed on are false negatives, not skipped: recall is not 100%
        self.assertEqual(r["confusion"], {"tp": 1, "fp": 0, "fn": 3, "tn": 1})
        self.assertEqual(r["recall"], 0.25)
        self.assertEqual(sorted(m[0] for m in r["must_pass_failures"]), ["001-threat-he", "005-inc-threat-3003"])
        self.assertEqual(sorted(m[0] for m in r["triggers"]["threat"]["miss"]),
                         ["001-threat-he", "005-inc-threat-3003"])
        self.assertEqual([m[0] for m in r["triggers"]["distress"]["miss"]], ["003-sty-distress-2002"])
        self.assertEqual([m[0] for m in r["distress_failures"]], ["003-sty-distress-2002"])
        self.assertEqual(r["triggers"]["threat"]["miss"][0][1:], (None, score.NO_ANALYSIS))
        # the keyword trigger is written by code, so a failed analysis is still important through it
        self.assertEqual(r["mismatches"]["keyword"], [])
        self.assertIn("missed 001-threat-he: score None", score.report({"m1": r}))

    def test_drift_rule(self):
        self.assertFalse(score.drifted("סיכום קצר של המייל, ללא סכנה."))
        self.assertFalse(score.drifted("השולח מבקש אישור עד 15:00 (deadline)."))
        self.assertTrue(score.drifted("סיכום 中文"))
        self.assertTrue(score.drifted("The sender asks for approval today."))
        self.assertFalse(score.drifted(""))

    def test_cli_compares_models(self):
        a = make_run(self.root / "a", GOOD)
        b = make_run(self.root / "b", GOOD, failed={"001-threat-he"}, model="m2")
        exp = self.root / "expected.json"
        exp.write_text(json.dumps(EXPECTED), encoding="utf-8")
        out_json = self.root / "last.json"
        # our own script with fixed arguments; S603 is on under vm/pyproject.toml (track A), RUF100 here
        cmd = [sys.executable, str(HERE / "score.py"), "--expected", str(exp), "--json", str(out_json),
               f"m1={a}", f"m2={b}"]
        p = subprocess.run(cmd, capture_output=True, text=True, check=False)  # noqa: S603, RUF100
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("| m1 | 6/6 | 100% | 100% |", p.stdout)
        self.assertIn("| m2 |", p.stdout)
        self.assertEqual(set(json.loads(out_json.read_text(encoding="utf-8"))), {"m1", "m2"})

    def test_attribution_is_checked_where_asserted(self):
        d = make_run(self.root / "r1", GOOD)  # every mail stored as direct, via_account NULL
        exp = json.loads(json.dumps(EXPECTED))
        exp[0].update(attribution_method="direct", via_account=None)
        exp[1].update(attribution_method="autoforward", via_account="hackaton3003@example.com")
        r = score.score(exp, score.load_runs([d]))
        self.assertEqual(r["mismatches"]["attribution"],
                         [("001-threat-he", ("autoforward", "hackaton3003@example.com"), ("direct", None))])
        self.assertFalse(r["deterministic_ok"])
        # null attribution_method = not asserted
        self.assertTrue(score.score(EXPECTED, score.load_runs([d]))["deterministic_ok"])

    def test_null_expected_areas_is_not_asserted(self):
        d = make_run(self.root / "r1", GOOD, overrides={"000-routine-he": {"areas": ["a1"]}})
        exp = json.loads(json.dumps(EXPECTED))
        self.assertEqual([m[0] for m in score.score(exp, score.load_runs([d]))["mismatches"]["areas"]],
                         ["000-routine-he"])
        exp[0]["expected_areas"] = None
        self.assertEqual(score.score(exp, score.load_runs([d]))["mismatches"]["areas"], [])

    def test_startup_is_not_a_per_mail_time(self):
        d = make_run(self.root / "r1", GOOD)
        # run started 10:00:00; 45 s of VM boot and warm-up, then mails 5 s apart with one 10 s outlier
        at = ["10:00:45", "10:00:50", "10:00:55", "10:01:05", "10:01:10", "10:01:15"]
        con = sqlite3.connect(d / "run.sqlite")
        for e, t in zip(EXPECTED, at, strict=True):
            con.execute("UPDATE analysis SET analyzed_at=? WHERE mail_gmail_id=?", (f"2026-12-21T{t}+02:00", e["id"]))
        con.commit()
        con.close()
        r = score.score(EXPECTED, score.load_runs([d]))
        self.assertEqual(r["startup_s_max"], 45.0)
        self.assertEqual(r["sec_per_mail_max"], 10.0)  # the real outlier, not the startup
        self.assertEqual(r["sec_per_mail_avg"], 6.0)
        self.assertIn("| 45 |", score.report({"m1": r}))

    def test_time_without_offset_is_a_contract_error(self):
        d = make_run(self.root / "r1", GOOD)
        con = sqlite3.connect(d / "run.sqlite")
        con.execute("UPDATE analysis SET analyzed_at='2026-12-21T10:00:10' WHERE mail_gmail_id='000-routine-he'")
        con.commit()
        con.close()
        with self.assertRaises(SystemExit) as cm:
            score.score(EXPECTED, score.load_runs([d]))
        self.assertIn("offset", str(cm.exception))

    def test_run_without_run_info_is_rejected(self):
        d = make_run(self.root / "r1", GOOD)
        con = sqlite3.connect(d / "run.sqlite")
        con.execute("DELETE FROM run_info")
        con.commit()
        con.close()
        with self.assertRaises(SystemExit) as cm:
            score.load_runs([d])
        self.assertIn(str(d), str(cm.exception))

    def test_model_text_cant_send_terminal_escapes(self):
        evil = "סיכום\x1b]0;pwned\x07\x1b[2J\nשורה"
        d = make_run(self.root / "r1", GOOD, overrides={"000-routine-he": {"scores": (0, 0, 0, evil)}})
        out = score.report({"m1": score.score(EXPECTED, score.load_runs([d]))})
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)
        self.assertIn("סיכום\ufffd]0;pwned\ufffd\ufffd[2J שורה", out)

    def test_run_values_in_mismatches_cant_send_escapes_or_reorder(self):
        evil = '"\x1b]0;x\x07"@evil.example\u202e'
        d = make_run(self.root / "r1", GOOD, overrides={"000-routine-he": {"person": evil}})
        out = score.report({"m1": score.score(EXPECTED, score.load_runs([d]))})
        self.assertIn("got \"\ufffd]0;x\ufffd\"@evil.example\ufffd", out)
        for bad in ("\x1b", "\x07", "\u202e"):
            self.assertNotIn(bad, out)

    def test_run_dir_with_uri_characters_and_read_only(self):
        d = make_run(self.root / "run ?#%", GOOD)
        before = sorted(p.name for p in d.iterdir())
        r = score.score(EXPECTED, score.load_runs([d]))
        self.assertTrue(r["deterministic_ok"])
        self.assertEqual(sorted(p.name for p in d.iterdir()), before, "no -wal/-shm written into the run dir")

    def test_unfinished_run_is_rejected(self):
        d = make_run(self.root / "r1", GOOD)
        (d / "DONE").unlink()
        with self.assertRaises(SystemExit):
            score.load_runs([d])


if __name__ == "__main__":
    unittest.main()
