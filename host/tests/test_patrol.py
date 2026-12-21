"""Patrol scheduler decisions (PRD §12.6 SCHED, CONTRACT §3.1; GATES.md Gate 1 track A, SCHED item).

Run from the repo root: python3 -m pytest host/tests -q
"""

import json
import os
from datetime import UTC, datetime, timedelta, timezone

import patrol as sched
import pytest

TZ = timezone(timedelta(hours=2))
NOW = datetime(2026, 12, 21, 12, 0, 0, tzinfo=TZ)


def iso(t: datetime) -> str:
    return t.isoformat()


def ago(**kw) -> str:
    return iso(NOW - timedelta(**kw))


def ahead(**kw) -> str:
    return iso(NOW + timedelta(**kw))


def low(lo, hi):
    return lo


def high(lo, hi):
    return hi


def sched_file(**kw) -> dict:
    base = {
        "running": False,
        "last_started_at": ago(minutes=5),
        "last_finished_at": ago(minutes=4),
        "next_run_at": ahead(minutes=5),
        "last_request_at": None,
        "interval_min": 10,
        "jitter_min": 0,
    }
    base.update(kw)
    return base


# --- Gate 1: not due -> no VM ---------------------------------------------------------------------------------


def test_not_due_means_no_run():
    d = sched.decide(NOW, {}, sched_file(), None)
    assert not d.run and d.state is None
    assert "not due" in d.reason


def test_due_when_next_run_at_reached():
    d = sched.decide(NOW, {}, sched_file(last_started_at=ago(minutes=10), next_run_at=iso(NOW)), None)
    assert d.run and d.reason == "scheduled"


# --- Gate 1: a pending request -> run ---------------------------------------------------------------------------


def test_pending_request_runs_although_not_due():
    d = sched.decide(NOW, {}, sched_file(), {"requested_at": ago(seconds=3)})
    assert d.run and d.reason == "run requested"
    assert d.state["last_request_at"] == sched.fmt_time(NOW - timedelta(seconds=3))


def test_request_older_than_last_start_is_not_pending():
    d = sched.decide(NOW, {}, sched_file(), {"requested_at": ago(minutes=6)})
    assert not d.run


def test_request_already_consumed_is_not_pending():
    req = ago(minutes=2)
    s = sched_file(last_started_at=ago(minutes=3), last_request_at=req)  # clock skew: request after start
    assert sched.request_pending({"requested_at": req}, s, NOW) is None
    assert not sched.decide(NOW, {}, s, {"requested_at": req}).run


def test_request_in_the_future_never_floods():
    # A far-future requested_at would stay "after last_started_at" forever and start a run every minute.
    d = sched.decide(NOW, {}, sched_file(), {"requested_at": ahead(days=1)})
    assert not d.run


@pytest.mark.parametrize("bad", [None, {}, {"requested_at": 5}, {"requested_at": "soon"}, {"requested_at": "x" * 500}])
def test_invalid_request_is_ignored(bad):
    assert sched.request_pending(bad, sched_file(), NOW) is None


def test_request_during_run_runs_once_afterwards():
    # SCHED-4 / gate: 5 requests during a run give exactly one extra run after it.
    started = NOW - timedelta(minutes=3)
    s = sched_file(running=True, last_started_at=iso(started), last_finished_at=ago(minutes=20),
                   next_run_at=ahead(minutes=7))
    req = {"requested_at": ago(minutes=1)}  # the last of the 5 writes; run-now.sh keeps the first one anyway
    s = sched.finish(NOW, s)  # the run ends now
    assert not sched.decide(NOW + timedelta(seconds=30), {}, s, req).run  # cooldown
    d = sched.decide(NOW + timedelta(seconds=61), {}, s, req)
    assert d.run and d.reason == "run requested"
    after = sched.finish(NOW + timedelta(minutes=3), d.state)
    assert not sched.decide(NOW + timedelta(minutes=5), {}, after, req).run  # consumed: no second extra run


# --- Gate 1: cooldown -----------------------------------------------------------------------------------------


def test_cooldown_60s_after_last_finish_blocks_a_request():
    s = sched_file(last_finished_at=ago(seconds=59))
    d = sched.decide(NOW, {}, s, {"requested_at": ago(seconds=1)})
    assert not d.run and d.reason.startswith("cooldown")


def test_cooldown_over_after_60s():
    s = sched_file(last_finished_at=ago(seconds=60))
    assert sched.decide(NOW, {}, s, {"requested_at": ago(seconds=1)}).run


def test_cooldown_blocks_a_scheduled_run_too():
    s = sched_file(last_started_at=ago(minutes=10), last_finished_at=ago(seconds=10), next_run_at=ago(seconds=1))
    assert not sched.decide(NOW, {}, s, None).run


def test_finish_time_in_the_future_does_not_block_forever():
    s = sched_file(last_started_at=ago(minutes=11), next_run_at=ago(minutes=1), last_finished_at=ahead(days=2))
    assert sched.decide(NOW, {}, s, None).run


# --- Gate 1: next_run_at within [interval - jitter, interval + jitter] ------------------------------------------


@pytest.mark.parametrize("rand,minutes", [(low, 5), (high, 15)])
def test_next_run_at_bounds(rand, minutes):
    d = sched.decide(NOW, {"patrol_interval_min": 10, "patrol_jitter_min": 5}, None, None, rand)
    assert datetime.fromisoformat(d.state["next_run_at"]) - NOW == timedelta(minutes=minutes)
    assert (d.state["interval_min"], d.state["jitter_min"]) == (10, 5)


def test_next_run_at_random_draws_stay_in_bounds():
    settings = {"patrol_interval_min": 10, "patrol_jitter_min": 5}
    seen = set()
    for _ in range(300):
        d = sched.decide(NOW, settings, None, None)  # the real CSPRNG
        delta = (datetime.fromisoformat(d.state["next_run_at"]) - NOW).total_seconds()
        assert 300 <= delta <= 900 and delta == int(delta)  # second resolution
        seen.add(delta)
    assert len(seen) > 100  # really random, not a constant


def test_urandom_seconds_inclusive_range():
    assert {sched.urandom_seconds(3, 4) for _ in range(200)} == {3, 4}
    assert sched.urandom_seconds(600, 600) == 600


def test_no_jitter_means_exact_interval():
    d = sched.decide(NOW, {"patrol_interval_min": 2}, None, None)
    assert datetime.fromisoformat(d.state["next_run_at"]) - NOW == timedelta(minutes=2)


def test_started_state_shape():
    prev = sched_file(last_started_at=ago(minutes=10), next_run_at=iso(NOW), last_request_at=ago(hours=1))
    d = sched.decide(NOW, {}, prev, None, low)
    assert d.state == {
        "running": True,
        "last_started_at": sched.fmt_time(NOW),
        "last_finished_at": prev["last_finished_at"],
        "next_run_at": sched.fmt_time(NOW + timedelta(minutes=10)),
        "last_request_at": prev["last_request_at"],
        "last_attempt_at": None,
        "last_check": None,
        "interval_min": 10,
        "jitter_min": 0,
    }
    assert datetime.fromisoformat(d.state["last_started_at"]) == NOW


def test_shorter_interval_takes_effect_at_the_next_decision():
    # next_run_at was drawn under interval 240; the operator changes it to 5 (SCHED-5).
    s = sched_file(last_started_at=ago(minutes=6), next_run_at=ahead(minutes=234))
    assert sched.decide(NOW, {"patrol_interval_min": 5}, s, None).run
    assert not sched.decide(NOW, {"patrol_interval_min": 240}, s, None).run


# --- Gate 1: invalid settings -> defaults -----------------------------------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [
        None,
        {},
        {"patrol_interval_min": 1},
        {"patrol_interval_min": 241},
        {"patrol_interval_min": "10"},
        {"patrol_interval_min": 10.0},
        {"patrol_interval_min": True},
        {"patrol_interval_min": None},
        ["not", "an", "object"],
    ],
)
def test_invalid_interval_means_default(settings):
    assert sched.patrol_settings(settings) == (10, 0)


@pytest.mark.parametrize("jitter", [-1, 10, 11, "2", 2.5, False])
def test_invalid_jitter_means_zero(jitter):
    assert sched.patrol_settings({"patrol_interval_min": 10, "patrol_jitter_min": jitter}) == (10, 0)


def test_valid_settings_and_edges():
    assert sched.patrol_settings({"patrol_interval_min": 2, "patrol_jitter_min": 1}) == (2, 1)
    assert sched.patrol_settings({"patrol_interval_min": 240, "patrol_jitter_min": 239}) == (240, 239)


def test_jitter_checked_against_the_default_interval_when_interval_invalid():
    assert sched.patrol_settings({"patrol_interval_min": 999, "patrol_jitter_min": 9}) == (10, 9)
    assert sched.patrol_settings({"patrol_interval_min": 999, "patrol_jitter_min": 12}) == (10, 0)


def test_invalid_settings_file_gives_defaults(tmp_path):
    (tmp_path / "settings.json").write_text("{broken", encoding="utf-8")
    assert sched.read_json(tmp_path / "settings.json") is None
    d = sched.decide(NOW, sched.read_json(tmp_path / "settings.json"), None, None, high)
    assert datetime.fromisoformat(d.state["next_run_at"]) - NOW == timedelta(minutes=10)


# --- Gate 1: a stale running flag --------------------------------------------------------------------------------


def test_stale_running_flag_is_ignored():
    # The host crashed during a run: running stays true. Whoever holds the lock now treats it as stale.
    s = sched_file(running=True, last_started_at=ago(minutes=30), last_finished_at=ago(minutes=45),
                   next_run_at=ago(minutes=20))
    d = sched.decide(NOW, {}, s, None)
    assert d.run and "stale running" in d.reason


def test_stale_running_flag_does_not_make_a_run_due():
    s = sched_file(running=True)
    assert not sched.decide(NOW, {}, s, None).run


# --- first start, broken scheduler.json, clock jumps ---------------------------------------------------------------


def test_first_start_runs_at_once():
    d = sched.decide(NOW, {}, None, None)
    assert d.run and d.reason.startswith("first start")


def test_first_start_consumes_a_waiting_request():
    d = sched.decide(NOW, {}, None, {"requested_at": ago(seconds=5)})
    assert d.run and d.state["last_request_at"] == sched.fmt_time(NOW - timedelta(seconds=5))


@pytest.mark.parametrize("bad", ["garbage", None, 7, ""])
def test_unparseable_next_run_at_runs(bad):
    s = sched_file(next_run_at=bad)
    assert sched.decide(NOW, {}, s, None).run


def test_last_start_in_the_future_runs():
    s = sched_file(last_started_at=ahead(days=1), next_run_at=ahead(days=1, minutes=10))
    assert sched.decide(NOW, {}, s, None).run


def test_parse_time_naive_is_local_and_z_is_utc():
    assert sched.parse_time("2026-12-21T10:00:00Z") == datetime(2026, 12, 21, 10, tzinfo=UTC)
    t = sched.parse_time("2026-12-21T10:00:00", local_tz=TZ)
    assert t == datetime(2026, 12, 21, 10, tzinfo=TZ)


def test_finish_sets_running_false_and_keeps_the_rest():
    s = sched.finish(NOW, sched_file(running=True))
    assert s["running"] is False and s["last_finished_at"] == sched.fmt_time(NOW)
    assert s["next_run_at"] == sched_file()["next_run_at"]
    assert sched.finish(NOW, None) == {"running": False, "last_finished_at": sched.fmt_time(NOW)}


# --- file I/O -------------------------------------------------------------------------------------------------


@pytest.fixture
def data(tmp_path):
    for d in ("config", "state", "runs"):
        (tmp_path / d).mkdir()
    return tmp_path


def test_read_json_rejects_symlinks_big_and_non_objects(tmp_path):
    (tmp_path / "target.json").write_text('{"a": 1}', encoding="utf-8")
    (tmp_path / "link.json").symlink_to(tmp_path / "target.json")
    assert sched.read_json(tmp_path / "target.json") == {"a": 1}
    assert sched.read_json(tmp_path / "link.json") is None
    (tmp_path / "big.json").write_text('{"a": "' + "x" * 70000 + '"}', encoding="utf-8")
    assert sched.read_json(tmp_path / "big.json") is None
    (tmp_path / "list.json").write_text("[1]", encoding="utf-8")
    assert sched.read_json(tmp_path / "list.json") is None
    assert sched.read_json(tmp_path / "missing.json") is None
    assert sched.read_json(tmp_path) is None  # a directory
    (tmp_path / "bom.json").write_bytes(b'\xef\xbb\xbf{"b": 2}')
    assert sched.read_json(tmp_path / "bom.json") == {"b": 2}


def test_write_json_atomic_mode_and_no_temp_left(data):
    target = data / "state" / "scheduler.json"
    sched.write_json_atomic(target, {"running": True})
    assert json.loads(target.read_text()) == {"running": True}
    assert oct(target.stat().st_mode & 0o777) == "0o640"
    assert [p.name for p in (data / "state").iterdir()] == ["scheduler.json"]


def test_cli_decide_commit_finish(data, capsys):
    p = sched.Paths(data)
    assert sched.main(["decide", "--data", str(data)]) == 0
    plan = capsys.readouterr().out
    assert not p.sched.exists()  # decide writes nothing
    import io
    import sys as _sys

    old = _sys.stdin
    _sys.stdin = io.StringIO(plan)
    try:
        assert sched.main(["commit", "--data", str(data)]) == 0
    finally:
        _sys.stdin = old
    assert sched.read_json(p.sched)["running"] is True
    assert sched.main(["decide", "--data", str(data)]) == sched.EXIT_SKIP  # just started: not due
    assert sched.main(["finish", "--data", str(data)]) == 0
    assert sched.read_json(p.sched)["running"] is False


def test_cli_request_adds_at_most_one(data, capsys):
    p = sched.Paths(data)
    sched.write_json_atomic(p.sched, sched.finish(sched.now_local() - timedelta(minutes=5), {
        "last_started_at": sched.fmt_time(sched.now_local() - timedelta(minutes=6))}))
    assert sched.main(["request", "--data", str(data)]) == 0
    first = p.request.read_text()
    for _ in range(4):
        assert sched.main(["request", "--data", str(data)]) == 0
    assert p.request.read_text() == first
    assert "already waits" in capsys.readouterr().out


def test_promote_needs_done_and_a_regular_state_file(data, tmp_path):
    p = sched.Paths(data)
    out = data / "runs" / "r1"
    out.mkdir()
    (out / "state.json").write_text('{"history_id": "1"}', encoding="utf-8")
    assert sched.cmd_promote(p, out) == 0 and not p.state.exists()  # no DONE yet
    (out / "DONE").touch()
    assert sched.cmd_promote(p, out) == 0
    assert json.loads(p.state.read_text()) == {"history_id": "1"}


def test_promote_refuses_a_symlinked_state(data, tmp_path):
    p = sched.Paths(data)
    out = data / "runs" / "r2"
    out.mkdir()
    secret = tmp_path / "secret.json"
    secret.write_text('{"secret": 1}', encoding="utf-8")
    (out / "state.json").symlink_to(secret)
    (out / "DONE").touch()
    assert sched.cmd_promote(p, out) == 1
    assert not p.state.exists()


def test_promote_skips_error_runs(data):
    p = sched.Paths(data)
    out = data / "runs" / "r3"
    out.mkdir()
    (out / "DONE").touch()
    sched.write_json_atomic(p.state, {"old": True})
    assert sched.cmd_promote(p, out) == 0
    assert json.loads(p.state.read_text()) == {"old": True}


def test_sched_is_stdlib_only():
    src = open(sched.__file__, encoding="utf-8").read()
    assert os.path.basename(sched.__file__) == "patrol.py"
    for mod in ("httpx", "pydantic", "requests"):
        assert f"import {mod}" not in src


# --- review fixes ------------------------------------------------------------------------------------------------


def test_request_in_the_same_second_as_the_start_still_counts():
    # The run starts at 12:00:00.2; "run now" at 12:00:00.7 during it must still give one run afterwards.
    start = NOW + timedelta(microseconds=200_000)
    d = sched.decide(start, {}, None, None)
    s = sched.finish(start + timedelta(minutes=3), d.state)
    req = {"requested_at": sched.fmt_time(NOW + timedelta(microseconds=700_000))}
    assert sched.request_pending(req, s, start + timedelta(minutes=5)) is not None


def test_request_consumed_by_a_start_in_the_same_second_is_not_pending_again():
    req_t = NOW + timedelta(microseconds=500_000)
    start = NOW + timedelta(microseconds=900_000)
    d = sched.decide(start, {}, None, {"requested_at": sched.fmt_time(req_t)})
    assert sched.request_pending({"requested_at": req_t.isoformat()}, d.state, start) is None


@pytest.mark.parametrize("v", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00", "1999-12-31T23:59:59Z"])
def test_parse_time_rejects_absurd_years(v):
    assert sched.parse_time(v) is None
    assert sched.decide(NOW, {}, None, {"requested_at": v}).run  # the first start still works, no crash


GOOD_STATE = {"history_id": "123", "last_internal_date": 1766300000000, "seen_ids": ["18c1a2b3", "fx-01_a"],
              "pending_ids": []}


def test_valid_state_accepts_the_vm_shape():
    assert sched.valid_state(GOOD_STATE)
    assert sched.valid_state({**GOOD_STATE, "history_id": None})
    assert sched.valid_state({**GOOD_STATE, "history_id": 42})
    assert sched.valid_state({})


@pytest.mark.parametrize(
    "bad",
    [
        {**GOOD_STATE, "extra": 1},
        {**GOOD_STATE, "history_id": "12a"},
        {**GOOD_STATE, "history_id": True},
        {**GOOD_STATE, "last_internal_date": -1},
        {**GOOD_STATE, "last_internal_date": "1"},
        {**GOOD_STATE, "seen_ids": "abc"},
        {**GOOD_STATE, "seen_ids": ["../etc"]},
        {**GOOD_STATE, "seen_ids": ["a" * 65]},
        {**GOOD_STATE, "seen_ids": ["a"] * 5001},
        {**GOOD_STATE, "pending_ids": [1]},
    ],
)
def test_valid_state_rejects_anything_else(bad):
    assert not sched.valid_state(bad)


def test_promote_refuses_a_bad_shape(data):
    p = sched.Paths(data)
    out = data / "runs" / "r4"
    out.mkdir()
    (out / "state.json").write_text('{"seen_ids": ["x/../y"]}', encoding="utf-8")
    (out / "DONE").touch()
    assert sched.cmd_promote(p, out) == 1 and not p.state.exists()


def test_valid_state_has_no_count_cap_on_pending_ids():
    # Re-review L-b: a mail flood must not stop promotion forever (the 8 MiB size cap bounds it).
    assert sched.valid_state({**GOOD_STATE, "pending_ids": [f"id{i}" for i in range(60_000)]})


# --- SCHED-7 -------------------------------------------------------------------------------------------------


def test_model_present_accepts_latest_and_model_key():
    from patrol import model_present

    tags = {"models": [{"name": "aya-expanse:8b"}, {"model": "llama3:latest"}]}
    assert model_present(tags, "aya-expanse:8b") and model_present(tags, "llama3")
    assert not model_present(tags, "qwen3:8b") and not model_present({"models": "x"}, "a") and not model_present(
        None, "a")


def test_check_failed_keeps_run_times_and_sets_attempt():
    from datetime import datetime

    from patrol import check_failed

    now = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
    prev = {"running": False, "last_started_at": "2026-12-21T14:40:00+00:00",
            "last_finished_at": "2026-12-21T14:45:00+00:00", "next_run_at": "2026-12-21T14:50:00+00:00"}
    plan = {"next_run_at": "2026-12-21T15:10:00+00:00", "interval_min": 10, "jitter_min": 0}
    s = check_failed(now, plan, prev, "GMAIL_UNREACHABLE")
    assert s["last_started_at"] == prev["last_started_at"] and s["last_finished_at"] == prev["last_finished_at"]
    assert s["next_run_at"] == plan["next_run_at"] and s["running"] is False
    assert s["last_check"] == {"ok": False, "code": "GMAIL_UNREACHABLE", "at": s["last_attempt_at"]}
    req = "2026-12-21T15:02:00+00:00"  # a request 2 min ahead is used up too (D110)
    s2 = check_failed(now, {**plan, "last_request_at": req}, prev, "OLLAMA_DOWN")
    assert s2["last_request_at"] == req
    assert check_failed(now, plan, {**prev, "last_request_at": req}, "OLLAMA_DOWN")["last_request_at"] == req
    import pytest

    with pytest.raises(ValueError):
        check_failed(now, plan, prev, "BOGUS")


def _tick_after_failed_check(prev: dict, minutes_later: int) -> sched.Decision:
    """A scheduled run at NOW fails its reachability check; decide again some minutes later."""
    d = sched.decide(NOW, {}, prev, None, rand_seconds=low)
    assert d.run
    after = sched.check_failed(NOW, d.state, prev, "GMAIL_UNREACHABLE")
    return sched.decide(NOW + timedelta(minutes=minutes_later), {}, after, None, rand_seconds=low)


def test_failed_check_waits_an_interval_not_a_tick():
    """Code review (important): during an outage the check runs once per interval, not every minute (D113)."""
    prev = sched_file(last_started_at=ago(minutes=10), last_finished_at=ago(minutes=9), next_run_at=iso(NOW))
    assert not _tick_after_failed_check(prev, 1).run
    assert not _tick_after_failed_check(prev, 9).run
    assert _tick_after_failed_check(prev, 10).run


def test_failed_check_after_a_clock_move_back_waits_too():
    prev = sched_file(last_started_at=ahead(hours=2), last_finished_at=ahead(hours=2), next_run_at=ahead(hours=2))
    assert not _tick_after_failed_check(prev, 1).run
    assert _tick_after_failed_check(prev, 10).run


def test_a_future_failed_attempt_doesnt_block_the_schedule():
    prev = sched_file(last_started_at=ago(minutes=10), next_run_at=iso(NOW), last_attempt_at=ahead(hours=3))
    assert sched.decide(NOW, {}, prev, None).run
