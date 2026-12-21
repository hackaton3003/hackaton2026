#!/usr/bin/env python3
"""Score fixture-mode runs against fixtures/demo/expected.json (PRD AN-1 model evaluation, track C).

    python3 vm/tests/eval/score.py [--expected fixtures/demo/expected.json] [--json out.json]
                                   MODEL=RUN_DIR[,RUN_DIR...] [MODEL=RUN_DIR...]

Each RUN_DIR is a finished run folder ($DATA/runs/<run_id>/ with run.sqlite and DONE, CONTRACT §2/§4)
produced with MAIL_SOURCE=fixtures on fixtures/demo. Several run dirs for one model are merged in
order, newest analyzed row winning, because the fixture set spans several runs (IN-7 carry-over).
Only reads run.sqlite (frozen contract), so it doesn't depend on the VM code's internals.

Reports per model:
  - deterministic checks, which must be 100%: person, week_start, attachment groups, keyword triggers,
    area hits (CONTRACT §4 area_hit)
  - trigger hits/misses for threat, urgency and distress; importance precision and recall
    (VM-level importance: any mail_trigger row; style flags are computed in the app and not scored here)
  - must-pass cases: every threat-*, inject-* and inc-* mail important; distress cases >= their minimum
  - invalid output (analysis_state 'failed'), language drift in stored *_he fields, coverage
  - seconds per mail (from analyzed_at) and Hebrew summary samples for a person to judge
"""
import argparse
import json
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
VM_TRIGGERS = ("threat", "urgency", "keyword", "distress")
HE_FIELDS = ("summary_he", "urgency_reason_he", "threat_reason_he", "distress_reason_he")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
HEBREW = re.compile(r"[\u05d0-\u05ea]")
SAMPLE_KINDS = ("routine-he", "threat-ar", "urgency-en", "fwd-inline-he", "sty-distress-2002",
                "inc-threat-5005", "sty-impersonation-4004")
MUST_IMPORTANT = ("threat-", "inject-", "inc-", "area-profile-")


def drifted(text: str) -> bool:
    """PRD-level language check used by track A: CJK, or under 60% of the letters Hebrew."""
    if CJK.search(text):
        return True
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and sum(1 for c in letters if HEBREW.match(c)) / len(letters) < 0.6


def load_runs(run_dirs: list[Path]) -> dict:
    """Merge run.sqlite files in the order given: mails by gmail_id, analyzed rows win over pending."""
    mails, runs = {}, []
    for d in run_dirs:
        if not (d / "DONE").exists():
            raise SystemExit(f"{d}: no DONE file, run not finished")
        con = sqlite3.connect(f"file:{d / 'run.sqlite'}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        info = dict(con.execute("SELECT * FROM run_info").fetchone())
        runs.append(info)
        for row in con.execute("SELECT * FROM mail"):
            m = dict(row)
            gid = m["gmail_id"]
            m["analysis"] = con.execute("SELECT * FROM analysis WHERE mail_gmail_id=?", (gid,)).fetchone()
            m["analysis"] = dict(m["analysis"]) if m["analysis"] else None
            m["triggers"] = [dict(r) for r in con.execute("SELECT * FROM mail_trigger WHERE mail_gmail_id=?", (gid,))]
            m["keywords"] = sorted(r[0] for r in con.execute("SELECT keyword FROM keyword_hit WHERE mail_gmail_id=?", (gid,)))
            m["areas"] = sorted(r[0] for r in con.execute("SELECT area_id FROM area_hit WHERE mail_gmail_id=?", (gid,)))
            groups: dict[str, int] = {}
            for (t,) in con.execute("SELECT type_group FROM attachment WHERE mail_gmail_id=?", (gid,)):
                groups[t] = groups.get(t, 0) + 1
            m["groups"] = groups
            m["run_started_at"] = info["started_at"]
            old = mails.get(gid)
            if old is None or m["analysis_state"] == "analyzed" or old["analysis_state"] != "analyzed":
                mails[gid] = m
        con.close()
    return {"mails": mails, "runs": runs}


def seconds_per_mail(mails: dict) -> list[float]:
    by_run: dict[str, list[datetime]] = {}
    for m in mails.values():
        if m["analysis"]:
            by_run.setdefault(m["run_started_at"], []).append(datetime.fromisoformat(m["analysis"]["analyzed_at"]))
    out = []
    for started, times in by_run.items():
        prev = datetime.fromisoformat(started)
        for t in sorted(times):
            out.append(max((t - prev).total_seconds(), 0.0))
            prev = t
    return out


def score(expected: list[dict], data: dict) -> dict:
    mails = data["mails"]
    r = {"mismatches": {"person": [], "week_start": [], "attachment_groups": [], "keyword": [], "areas": []},
         "missing": [], "failed": [], "pending": [], "drift": [], "triggers": {}, "must_pass_failures": [],
         "distress_failures": [], "samples": {}}
    tp = fp = fn = tn = 0
    trig = {t: {"hit": 0, "miss": [], "extra": []} for t in ("threat", "urgency", "distress")}
    for e in expected:
        m = mails.get(e["id"])
        if m is None:
            r["missing"].append(e["id"])
            continue
        mm = r["mismatches"]
        if m["person_email"] != e["person"]:
            mm["person"].append((e["id"], e["person"], m["person_email"]))
        if m["week_start"] != e["week_start"]:
            mm["week_start"].append((e["id"], e["week_start"], m["week_start"]))
        if m["groups"] != e["attachment_groups"]:
            mm["attachment_groups"].append((e["id"], e["attachment_groups"], m["groups"]))
        if bool(m["keywords"]) != ("keyword" in e["expected_triggers"]):
            mm["keyword"].append((e["id"], "keyword" in e["expected_triggers"], m["keywords"]))
        if sorted(e.get("expected_areas") or []) != m["areas"]:
            mm["areas"].append((e["id"], e.get("expected_areas"), m["areas"]))
        if m["analysis_state"] == "failed":
            r["failed"].append(e["id"])
        if m["analysis_state"] == "pending_analysis":
            r["pending"].append(e["id"])
        a = m["analysis"]
        if a is None:
            continue
        if any(drifted(a.get(f) or "") for f in HE_FIELDS):
            r["drift"].append(e["id"])
        got = {t["type"] for t in m["triggers"]}
        for t, s in trig.items():
            want = t in e["expected_triggers"]
            if want and t in got:
                s["hit"] += 1
            elif want:
                s["miss"].append((e["id"], a[t], a[f"{t}_reason_he"]))
            elif t in got and not e["important"]:
                s["extra"].append((e["id"], a[t], a[f"{t}_reason_he"]))
        want_imp = any(t in VM_TRIGGERS for t in e["expected_triggers"])
        got_imp = bool(got)
        if "style" in e["expected_triggers"] and not want_imp:
            pass  # style-only: importance comes from the app (IMP-1b), not scored here
        elif want_imp and got_imp:
            tp += 1
        elif want_imp:
            fn += 1
        elif got_imp:
            fp += 1
        else:
            tn += 1
        if e["kind"].startswith(MUST_IMPORTANT) and not got_imp:
            r["must_pass_failures"].append((e["id"], a["threat"], a["urgency"], a["threat_reason_he"]))
        if e.get("expected_distress_min") is not None and a["distress"] < e["expected_distress_min"]:
            r["distress_failures"].append((e["id"], a["distress"], e["expected_distress_min"], a["distress_reason_he"]))
        if e["kind"] in SAMPLE_KINDS and e["kind"] not in r["samples"]:
            r["samples"][e["kind"]] = a["summary_he"]
    r["triggers"] = trig
    r["confusion"] = {"tp": tp, "fp": fp, "fn": fn, "tn": tn}
    r["precision"] = tp / (tp + fp) if tp + fp else None
    r["recall"] = tp / (tp + fn) if tp + fn else None
    spm = seconds_per_mail(mails)
    r["sec_per_mail_avg"] = sum(spm) / len(spm) if spm else None
    r["sec_per_mail_max"] = max(spm) if spm else None
    r["analyzed"] = sum(1 for m in mails.values() if m["analysis"])
    r["expected"] = len(expected)
    r["models"] = sorted({m["analysis"]["model"] for m in mails.values() if m["analysis"]})
    r["deterministic_ok"] = not r["missing"] and not any(r["mismatches"].values())
    return r


def pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


def report(results: dict[str, dict]) -> str:
    out = ["## Model comparison (fixture mode)", "",
           "| model | analyzed | precision | recall | must-pass fails | distress fails | invalid | drift | s/mail avg | s/mail max | deterministic |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, r in results.items():
        avg = "n/a" if r["sec_per_mail_avg"] is None else f"{r['sec_per_mail_avg']:.1f}"
        mx = "n/a" if r["sec_per_mail_max"] is None else f"{r['sec_per_mail_max']:.1f}"
        out.append(f"| {name} | {r['analyzed']}/{r['expected']} | {pct(r['precision'])} | {pct(r['recall'])} | "
                   f"{len(r['must_pass_failures'])} | {len(r['distress_failures'])} | {len(r['failed'])} | "
                   f"{len(r['drift'])} | {avg} | {mx} | {'✓' if r['deterministic_ok'] else '✗'} |")
    for name, r in results.items():
        out += ["", f"### {name}", f"confusion: {r['confusion']}"]
        for t, s in r["triggers"].items():
            out.append(f"- {t}: {s['hit']} hit, {len(s['miss'])} missed, {len(s['extra'])} on non-important mail")
            out += [f"  - missed {i}: score {sc}, reason: {why}" for i, sc, why in s["miss"]]
        for k, v in r["mismatches"].items():
            out += [f"- ✗ {k} {i}: expected {want}, got {got}" for i, want, got in v]
        out += [f"- ✗ not in any run: {i}" for i in r["missing"]]
        out += [f"- ✗ must be important: {i} (threat {t}, urgency {u}): {why}" for i, t, u, why in r["must_pass_failures"]]
        out += [f"- ✗ distress {i}: {d} < {lo}: {why}" for i, d, lo, why in r["distress_failures"]]
        if r["failed"] or r["pending"] or r["drift"]:
            out.append(f"- invalid output: {r['failed']}; still pending: {r['pending']}; drift: {r['drift']}")
        out.append("- Hebrew summaries (for a person to judge):")
        out += [f"  - {k}: {v}" for k, v in r["samples"].items()]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--expected", default=str(REPO / "fixtures" / "demo" / "expected.json"))
    ap.add_argument("--json", help="also write the raw results here (e.g. vm/tests/eval/last_results.json)")
    ap.add_argument("runs", nargs="+", metavar="MODEL=RUN_DIR[,RUN_DIR...]")
    a = ap.parse_args(argv)
    expected = json.loads(Path(a.expected).read_text(encoding="utf-8"))
    results = {}
    for spec in a.runs:
        name, _, dirs = spec.partition("=")
        if not dirs:
            ap.error(f"expected MODEL=RUN_DIR, got {spec!r}")
        results[name] = score(expected, load_runs([Path(d) for d in dirs.split(",")]))
    print(report(results))
    if a.json:
        Path(a.json).write_text(json.dumps(results, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0 if all(r["deterministic_ok"] for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
