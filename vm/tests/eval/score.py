#!/usr/bin/env python3
"""Score fixture-mode runs against fixtures/demo/expected.json (PRD AN-1 model evaluation, track C).

    python3 vm/tests/eval/score.py [--expected fixtures/demo/expected.json] [--json out.json]
                                   MODEL=RUN_DIR[,RUN_DIR...] [MODEL=RUN_DIR...]

Each RUN_DIR is a finished run folder ($DATA/runs/<run_id>/ with run.sqlite and DONE, CONTRACT §2/§4)
produced with MAIL_SOURCE=fixtures on fixtures/demo. Several run dirs for one model are merged in
order, newest analyzed row winning, because the fixture set spans several runs (IN-7 carry-over).
Only reads run.sqlite (frozen contract), so it doesn't depend on the VM code's internals.

Reports per model:
  - deterministic checks, which must be 100%: person, sender attribution (attribution_method and
    via_account, where expected.json asserts them), week_start, attachment groups, keyword triggers,
    area hits (CONTRACT §4 area_hit; a null expected_areas is not asserted)
  - the injection trigger (INJ-3, code-computed, so a deterministic check): every mail expecting it must
    have an `injection` mail_trigger row and no other mail may, and where expected_injection_families
    is set the row's families (mail_trigger.keyword) must include them
  - trigger hits/misses for threat, urgency and distress; importance precision and recall
    (VM-level importance: any mail_trigger row; style flags are computed in the app and not scored here)
  - must-pass cases: every threat-*, inject-* and inc-* mail important; distress cases >= their minimum
  - invalid output (analysis_state 'failed'), language drift in stored *_he fields, coverage
  - seconds per mail (gaps between analyzed_at values within a run), and per run the startup time from
    started_at to the first analyzed mail (VM boot, fixture load, model warm-up), reported separately
  - Hebrew summary samples for a person to judge
"""
import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime
from itertools import pairwise
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
VM_TRIGGERS = ("threat", "urgency", "keyword", "distress", "injection")
HE_FIELDS = ("summary_he", "urgency_reason_he", "threat_reason_he", "distress_reason_he")
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff]")
HEBREW = re.compile(r"[\u05d0-\u05ea]")
SAMPLE_KINDS = ("routine-he", "threat-ar", "urgency-en", "fwd-inline-he", "sty-distress-2002",
                "inc-threat-5005", "sty-impersonation-4004")
MUST_IMPORTANT = ("threat-", "inject-", "inc-", "area-profile-")
NO_ANALYSIS = "(no analysis: the model failed or the mail is still pending)"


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
        # as_uri() percent-encodes the path; immutable=1: never write -wal/-shm files into the run dir
        con = sqlite3.connect(f"{(d / 'run.sqlite').resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM run_info").fetchone()
        if row is None:
            con.close()
            raise SystemExit(f"{d}: run.sqlite has no run_info row, run not usable")
        info = dict(row)
        runs.append(info)
        for row in con.execute("SELECT * FROM mail"):
            m = dict(row)
            gid = m["gmail_id"]
            m["analysis"] = con.execute("SELECT * FROM analysis WHERE mail_gmail_id=?", (gid,)).fetchone()
            m["analysis"] = dict(m["analysis"]) if m["analysis"] else None
            m["triggers"] = [dict(r) for r in con.execute("SELECT * FROM mail_trigger WHERE mail_gmail_id=?", (gid,))]
            kw = con.execute("SELECT keyword FROM keyword_hit WHERE mail_gmail_id=?", (gid,))
            m["keywords"] = sorted(r[0] for r in kw)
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


def parse_time(value: str, what: str) -> datetime:
    """CONTRACT §4: times are ISO 8601 with offset. A naive time is a contract error, not a guess."""
    t = datetime.fromisoformat(value)
    if t.tzinfo is None:
        raise SystemExit(f"{what}: time {value!r} has no UTC offset (CONTRACT §4)")
    return t


def timings(mails: dict) -> tuple[list[float], list[float]]:
    """(seconds between consecutive analyzed mails within each run, startup seconds per run).

    The first mail of a run is not a per-mail time: started_at to it covers VM boot, fixture loading and
    the model warm-up, so it is returned separately as that run's startup time.
    """
    by_run: dict[str, list[datetime]] = {}
    for m in mails.values():
        if m["analysis"]:
            t = parse_time(m["analysis"]["analyzed_at"], f"analysis {m['gmail_id']}")
            by_run.setdefault(m["run_started_at"], []).append(t)
    per_mail, startup = [], []
    for started, times in by_run.items():
        times.sort()
        startup.append(max((times[0] - parse_time(started, "run_info.started_at")).total_seconds(), 0.0))
        per_mail += [max((b - a).total_seconds(), 0.0) for a, b in pairwise(times)]
    return per_mail, startup


def score(expected: list[dict], data: dict) -> dict:
    mails = data["mails"]
    checks = ("person", "attribution", "week_start", "attachment_groups", "keyword", "areas", "injection",
              "injection_families")
    r = {"mismatches": {k: [] for k in checks},
         "missing": [], "failed": [], "pending": [], "drift": [], "triggers": {}, "must_pass_failures": [],
         "distress_failures": [], "samples": {},
         "injection": {"positives": 0, "hit": 0, "negatives": 0, "false_positives": 0}}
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
        if e.get("attribution_method") is not None:  # null = not asserted (the skill's own cases)
            want_attr = (e["attribution_method"], e.get("via_account"))
            got_attr = (m["attribution_method"], m["via_account"])
            if got_attr != want_attr:
                mm["attribution"].append((e["id"], want_attr, got_attr))
        if m["week_start"] != e["week_start"]:
            mm["week_start"].append((e["id"], e["week_start"], m["week_start"]))
        if m["groups"] != e["attachment_groups"]:
            mm["attachment_groups"].append((e["id"], e["attachment_groups"], m["groups"]))
        if bool(m["keywords"]) != ("keyword" in e["expected_triggers"]):
            mm["keyword"].append((e["id"], "keyword" in e["expected_triggers"], m["keywords"]))
        if e.get("expected_areas") is not None and sorted(e["expected_areas"]) != m["areas"]:
            mm["areas"].append((e["id"], e.get("expected_areas"), m["areas"]))
        if m["analysis_state"] == "failed":
            r["failed"].append(e["id"])
        if m["analysis_state"] == "pending_analysis":
            r["pending"].append(e["id"])
        # A mail with no analysis row (the model failed, or it is still pending) is scored like any other:
        # it has only the triggers code wrote (keywords), so a model that fails on threat mails shows up as
        # misses and must-pass failures instead of vanishing from precision and recall.
        a = m["analysis"] or {}
        if a and any(drifted(a.get(f) or "") for f in HE_FIELDS):
            r["drift"].append(e["id"])
        got = {t["type"] for t in m["triggers"]}
        inj, want_inj = r["injection"], "injection" in e["expected_triggers"]
        families = {t["keyword"] for t in m["triggers"] if t["type"] == "injection"}
        if want_inj:
            inj["positives"] += 1
            inj["hit"] += "injection" in got
        else:
            inj["negatives"] += 1
            inj["false_positives"] += "injection" in got
        if want_inj != ("injection" in got):
            mm["injection"].append((e["id"], want_inj, "injection" in got))
        want_fam = e.get("expected_injection_families")
        if want_inj and want_fam is not None and not set(want_fam) <= families:
            mm["injection_families"].append((e["id"], sorted(want_fam), sorted(families)))
        for t, s in trig.items():
            want = t in e["expected_triggers"]
            if want and t in got:
                s["hit"] += 1
            elif want:
                s["miss"].append((e["id"], a.get(t), a.get(f"{t}_reason_he", NO_ANALYSIS)))
            elif t in got and not e["important"]:
                s["extra"].append((e["id"], a.get(t), a.get(f"{t}_reason_he", NO_ANALYSIS)))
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
            r["must_pass_failures"].append((e["id"], a.get("threat"), a.get("urgency"),
                                            a.get("threat_reason_he", NO_ANALYSIS)))
        lo = e.get("expected_distress_min")
        if lo is not None and (a.get("distress") is None or a["distress"] < lo):
            r["distress_failures"].append((e["id"], a.get("distress"), lo, a.get("distress_reason_he", NO_ANALYSIS)))
        if a and e["kind"] in SAMPLE_KINDS and e["kind"] not in r["samples"]:
            r["samples"][e["kind"]] = a["summary_he"]
    r["triggers"] = trig
    r["confusion"] = {"tp": tp, "fp": fp, "fn": fn, "tn": tn}
    r["precision"] = tp / (tp + fp) if tp + fp else None
    r["recall"] = tp / (tp + fn) if tp + fn else None
    spm, startup = timings(mails)
    r["sec_per_mail_avg"] = sum(spm) / len(spm) if spm else None
    r["sec_per_mail_max"] = max(spm) if spm else None
    r["startup_s_max"] = max(startup) if startup else None
    r["analyzed"] = sum(1 for m in mails.values() if m["analysis"])
    r["expected"] = len(expected)
    r["models"] = sorted({m["analysis"]["model"] for m in mails.values() if m["analysis"]})
    r["deterministic_ok"] = not r["missing"] and not any(r["mismatches"].values())
    return r


BIDI = set("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def clean(text) -> str:
    """Run or model text for the terminal: control characters (Cc, including ESC) and bidi controls
    shown as U+FFFD, so text copied from a mail can't send terminal escape sequences or reorder a
    report line. Line breaks become spaces. Anything else (tuples, lists) is cleaned as its repr."""
    if text is None:
        return "None"
    return "".join(" " if c in "\r\n\t" else "\ufffd" if unicodedata.category(c) == "Cc" or c in BIDI else c
                   for c in str(text))


def pct(x):
    return "n/a" if x is None else f"{100 * x:.0f}%"


def report(results: dict[str, dict]) -> str:
    cols = ("model", "analyzed", "precision", "recall", "must-pass fails", "distress fails", "invalid", "drift",
            "s/mail avg", "s/mail max", "startup max (s)", "deterministic")
    out = ["## Model comparison (fixture mode)", "",
           "| " + " | ".join(cols) + " |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, r in results.items():
        avg = "n/a" if r["sec_per_mail_avg"] is None else f"{r['sec_per_mail_avg']:.1f}"
        mx = "n/a" if r["sec_per_mail_max"] is None else f"{r['sec_per_mail_max']:.1f}"
        st = "n/a" if r["startup_s_max"] is None else f"{r['startup_s_max']:.0f}"
        out.append(f"| {name} | {r['analyzed']}/{r['expected']} | {pct(r['precision'])} | {pct(r['recall'])} | "
                   f"{len(r['must_pass_failures'])} | {len(r['distress_failures'])} | {len(r['failed'])} | "
                   f"{len(r['drift'])} | {avg} | {mx} | {st} | {'✓' if r['deterministic_ok'] else '✗'} |")
    for name, r in results.items():
        inj = r["injection"]
        out += ["", f"### {name}", f"confusion: {r['confusion']}",
                f"- injection (INJ-3): {inj['hit']}/{inj['positives']} inject-* mails hit, "
                f"{inj['false_positives']}/{inj['negatives']} other mails wrongly hit"]
        for t, s in r["triggers"].items():
            out.append(f"- {t}: {s['hit']} hit, {len(s['miss'])} missed, {len(s['extra'])} on non-important mail")
            out += [f"  - missed {i}: score {sc}, reason: {clean(why)}" for i, sc, why in s["miss"]]
        for k, v in r["mismatches"].items():
            out += [f"- ✗ {k} {clean(i)}: expected {clean(want)}, got {clean(got)}" for i, want, got in v]
        out += [f"- ✗ not in any run: {i}" for i in r["missing"]]
        out += [f"- ✗ must be important: {i} (threat {t}, urgency {u}): {clean(why)}"
                for i, t, u, why in r["must_pass_failures"]]
        out += [f"- ✗ distress {i}: {d} < {lo}: {clean(why)}" for i, d, lo, why in r["distress_failures"]]
        if r["failed"] or r["pending"] or r["drift"]:
            out.append(f"- invalid output: {clean(r['failed'])}; still pending: {clean(r['pending'])}; "
                       f"drift: {clean(r['drift'])}")
        out.append("- Hebrew summaries (for a person to judge):")
        out += [f"  - {k}: {clean(v)}" for k, v in r["samples"].items()]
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
