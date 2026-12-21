"""Slow pipeline tests: two full fixture runs each (IMP-1b distress threshold, IN-7 newest first + carry-over)."""

from __future__ import annotations

import json

from test_pipeline import fake_analysis, rows

import main


def test_distress_threshold_from_settings(env, tmp_path, monkeypatch, demo_dir):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / "settings.json").write_text(json.dumps({"distress_threshold": 8}))
    monkeypatch.setattr(main, "CONFIG", cfg)
    main.run()
    assert rows(env["out"], "SELECT count(*) FROM mail_trigger WHERE type='distress'") == [(0,)]  # 7 < 8
    (cfg / "settings.json").write_text(json.dumps({"distress_threshold": 7}))
    out2 = tmp_path / "out2"
    out2.mkdir()
    monkeypatch.setattr(main, "OUT", out2)
    main.run()
    n = rows(out2, "SELECT count(*) FROM mail_trigger WHERE type='distress' AND score=7")[0][0]
    assert n == 3  # the three threat-* fixtures


def test_budget_newest_first_rest_pending(env, monkeypatch, small_demo):
    t = [0.0]

    def analyze(mail, ctx, **kw):
        env["calls"].append(mail.gmail_id)
        t[0] += 100  # each analysis "takes" 100 s
        return fake_analysis("routine")

    monkeypatch.setattr(main, "analyze", analyze)
    main.run(clock=lambda: t[0])
    out = env["out"]
    stems = sorted((p.stem for p in (small_demo / "eml").glob("*.eml")), reverse=True)
    assert env["calls"] == stems[:4]  # 0,100,200,300 + 150 margin < 480; 400 + 150 is over
    states = dict(rows(out, "SELECT gmail_id, analysis_state FROM mail"))
    assert len(states) == len(stems)  # pending mails are still written (visible in the app)
    assert [m for m in stems if states[m] == "analyzed"] == stems[:4]
    assert rows(out, "SELECT count(*) FROM analysis") == [(4,)]
    state = json.loads((out / "state.json").read_text())
    assert state["pending_ids"] == stems[4:]
    assert rows(out, "SELECT pending_count FROM run_info") == [(len(stems) - 4,)]
    # keyword hits are code, so they exist for pending mail too (IMP-3)
    assert rows(out, "SELECT count(*) FROM keyword_hit")[0][0] > 0

    # next run: carried-over mails are fetched again and analyzed
    (env["tmp"] / "state").mkdir()
    (env["tmp"] / "state" / "state.json").write_text(json.dumps(state))
    out2 = env["tmp"] / "out2"
    out2.mkdir()
    monkeypatch.setattr(main, "OUT", out2)
    t[0] = 0
    env["calls"].clear()
    monkeypatch.setattr(main, "ANALYZE_DEADLINE_S", 1e9)
    monkeypatch.setattr(main, "WRITE_DEADLINE_S", 1e9)
    main.run(clock=lambda: t[0])
    assert env["calls"] == stems[4:]
    assert json.loads((out2 / "state.json").read_text())["pending_ids"] == []
