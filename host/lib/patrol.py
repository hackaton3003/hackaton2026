#!/usr/bin/env python3
"""Patrol scheduler decisions for host/run-once.sh and host/run-now.sh (PRD §12.6 SCHED-1..6, CONTRACT §3.1).

Stdlib only; run as `python3 -I patrol.py <command> --data $DATA`. The decision logic is the pure functions
`decide()`, `finish()` and `request_pending()`; the rest is file I/O. Commands:

  decide   exit 0 and print the scheduler.json to commit (JSON) if a run is due; exit 10 and print the reason if not.
           Writes nothing, so run-once.sh can still refuse to start (e.g. the firewall is missing).
  commit   write the scheduler.json read on stdin (atomically: temp file + rename).
  finish   write running: false and last_finished_at.
  request  write config/run-request.json unless a request already waits (host/run-now.sh, SCHED-3/4).
  promote  copy <out>/state.json to state/state.json after a run with DONE (CONTRACT §2).

All input files are untrusted shapes: a missing, unreadable or invalid file never crashes a decision. It means the
defaults (settings), "no scheduler.json yet" (run at once) or "no request".
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

DEFAULT_INTERVAL_MIN = 10  # SCHED-1
DEFAULT_JITTER_MIN = 0  # SCHED-2
INTERVAL_RANGE = (2, 240)  # SCHED-1, CONTRACT §3
COOLDOWN = timedelta(seconds=60)  # SCHED-4
FUTURE_SKEW = timedelta(minutes=5)  # a time further ahead than this is a broken clock or file, not a plan
MAX_JSON_BYTES = 64 * 1024  # settings, scheduler, request
MAX_STATE_BYTES = 8 * 1024 * 1024  # state.json (seen_ids ≤ 5000, D19)
EXIT_SKIP = 10
YEARS = (2000, 2100)  # outside this a timestamp is broken (and year 1 overflows on astimezone())
MAIL_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # CONTRACT §4 / D54
MAX_SEEN_IDS = 5000  # D19

RandSeconds = Callable[[int, int], int]  # uniform integer in [lo, hi], both inclusive


def urandom_seconds(lo: int, hi: int) -> int:
    """Uniform integer in [lo, hi] from the OS CSPRNG (/dev/urandom via getrandom)."""
    return lo + secrets.randbelow(hi - lo + 1)


# --- pure logic ---------------------------------------------------------------------------------------------


def _int(v: object) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def patrol_settings(settings: dict | None) -> tuple[int, int]:
    """(interval_min, jitter_min) from settings.json; each invalid or missing value means its default (SCHED-5)."""
    s = settings if isinstance(settings, dict) else {}
    interval = _int(s.get("patrol_interval_min"))
    if interval is None or not INTERVAL_RANGE[0] <= interval <= INTERVAL_RANGE[1]:
        interval = DEFAULT_INTERVAL_MIN
    jitter = _int(s.get("patrol_jitter_min"))
    if jitter is None or not 0 <= jitter <= interval - 1:
        jitter = DEFAULT_JITTER_MIN
    return interval, jitter


def parse_time(v: object, local_tz=None) -> datetime | None:
    """Aware datetime from an ISO-8601 string, or None. A time without an offset is host-local time."""
    if not isinstance(v, str) or len(v) > 64:
        return None
    try:
        t = datetime.fromisoformat(v.strip())
    except ValueError:
        return None
    if not YEARS[0] <= t.year <= YEARS[1]:
        return None
    return t if t.tzinfo is not None else t.replace(tzinfo=local_tz or datetime.now().astimezone().tzinfo)


def fmt_time(t: datetime) -> str:
    """Host-local ISO-8601 with offset, to the microsecond.

    Not cut to whole seconds: requested_at and last_started_at are compared, and a request made in the same second
    as a run's start would otherwise be dropped (or one the start consumed would look pending again).
    """
    return t.astimezone().isoformat(timespec="microseconds")


def _sane_past(t: datetime | None, now: datetime) -> datetime | None:
    """t, unless it lies more than FUTURE_SKEW ahead of now (clock moved back, or a hand-edited file)."""
    return t if t is not None and t <= now + FUTURE_SKEW else None


def request_pending(request: dict | None, sched: dict | None, now: datetime) -> datetime | None:
    """requested_at of a waiting request, or None (CONTRACT §3.1 step 3).

    Waiting = after last_started_at, after last_request_at (the request the last run already consumed) AND after
    last_attempt_at (a failed reachability check uses the request up, SCHED-7). The last two keep a request with
    a future timestamp from starting a run every minute (SCHED-4).
    """
    req = _sane_past(parse_time(request.get("requested_at")) if isinstance(request, dict) else None, now)
    if req is None:
        return None
    s = sched if isinstance(sched, dict) else {}
    for key in ("last_started_at", "last_request_at", "last_attempt_at"):
        t = parse_time(s.get(key))
        if t is not None and req <= t:
            return None
    return req


class Decision:
    def __init__(self, run: bool, reason: str, state: dict | None = None):
        self.run, self.reason, self.state = run, reason, state

    def __repr__(self) -> str:
        return f"Decision(run={self.run}, reason={self.reason!r})"


def decide(
    now: datetime,
    settings: dict | None,
    sched: dict | None,
    request: dict | None,
    rand_seconds: RandSeconds = urandom_seconds,
) -> Decision:
    """Whether a run starts now and, if so, the scheduler.json to commit (CONTRACT §3.1 steps 2-5).

    The lock is already held, so `running: true` in sched is stale (a crash) and is ignored. With no usable
    scheduler.json the run starts at once (first start after install; IN-4 still applies inside the VM).
    """
    interval, jitter = patrol_settings(settings)
    s = sched if isinstance(sched, dict) else None
    req = request_pending(request, s, now)
    stale = " (stale running flag ignored)" if s is not None and s.get("running") is True else ""

    if s is None:
        due, why = True, "first start (no scheduler.json)"
    else:
        started = parse_time(s.get("last_started_at"))
        nxt = parse_time(s.get("next_run_at"))
        # A failed reachability check (SCHED-7) counts like a start for the schedule: the next try comes an interval
        # later, not at the next tick (D113). One newer than a future last start means the clock moved back before it.
        attempt = _sane_past(parse_time(s.get("last_attempt_at")), now)
        if req is not None:
            due, why = True, "run requested"
        elif started is not None and started > now + FUTURE_SKEW and attempt is None:
            due, why = True, "last start lies in the future (clock moved back)"
        elif nxt is None:
            due, why = True, "no valid next_run_at"
        else:
            # A shorter interval takes effect at the next decision (SCHED-5): never wait longer than the current
            # settings allow after the last start or failed check. This also bounds a next_run_at left far ahead
            # by a clock jump.
            base = [t for t in (_sane_past(started, now), attempt) if t is not None]
            if base:
                nxt = min(nxt, max(base) + timedelta(minutes=interval + jitter))
            due, why = now >= nxt, ("scheduled" if now >= nxt else f"not due until {fmt_time(nxt)}")
        if due:
            finished = _sane_past(parse_time(s.get("last_finished_at")), now)
            if finished is not None and now < finished + COOLDOWN:
                return Decision(False, f"cooldown until {fmt_time(finished + COOLDOWN)} ({why}){stale}")
    if not due:
        return Decision(False, why + stale)

    delay = rand_seconds((interval - jitter) * 60, (interval + jitter) * 60)
    prev = s or {}
    state = {
        "running": True,
        "last_started_at": fmt_time(now),
        "last_finished_at": prev.get("last_finished_at") if parse_time(prev.get("last_finished_at")) else None,
        "next_run_at": fmt_time(now + timedelta(seconds=delay)),
        "last_request_at": fmt_time(req) if req is not None else (
            prev.get("last_request_at") if parse_time(prev.get("last_request_at")) else None),
        "last_attempt_at": prev.get("last_attempt_at") if parse_time(prev.get("last_attempt_at")) else None,
        "last_check": prev.get("last_check") if isinstance(prev.get("last_check"), dict) else None,
        "interval_min": interval,
        "jitter_min": jitter,
    }
    return Decision(True, why + stale, state)


CHECK_CODES = ("NET_DNS", "GMAIL_UNREACHABLE", "OLLAMA_DOWN", "MODEL_MISSING")  # SCHED-7, CONTRACT §3.1 4b


def check_failed(now: datetime, plan_state: dict, prev: dict | None, code: str) -> dict:
    """scheduler.json after a failed reachability check (CONTRACT §3.1 step 4b): no VM started, so the last
    run's times stay; last_attempt_at = now and the plan's last_request_at use up a waiting request (also one
    timestamped up to FUTURE_SKEW ahead, D110); next_run_at counted from now as usual."""
    if code not in CHECK_CODES:
        raise ValueError(f"unknown check code {code!r}")
    state = dict(prev) if isinstance(prev, dict) else {}
    at = fmt_time(now)
    state.update({
        "running": False,
        "next_run_at": plan_state["next_run_at"],
        "last_attempt_at": at,
        "last_request_at": plan_state.get("last_request_at") if parse_time(plan_state.get("last_request_at")) else (
            state.get("last_request_at") if parse_time(state.get("last_request_at")) else None),
        "last_check": {"ok": False, "code": code, "at": at},
        "interval_min": plan_state["interval_min"],
        "jitter_min": plan_state["jitter_min"],
    })
    return state


def model_present(tags: object, model: str) -> bool:
    """True if Ollama's /api/tags answer lists the model ("name" or "model"; a bare name means :latest)."""
    want = {model, model if ":" in model else f"{model}:latest"}
    models = tags.get("models") if isinstance(tags, dict) else None
    if not isinstance(models, list):
        return False
    return any(isinstance(m, dict) and (m.get("name") in want or m.get("model") in want) for m in models)


def finish(now: datetime, sched: dict | None) -> dict:
    """scheduler.json after a run: running false, last_finished_at now (CONTRACT §3.1 step 6)."""
    state = dict(sched) if isinstance(sched, dict) else {}
    state["running"] = False
    state["last_finished_at"] = fmt_time(now)
    return state


# --- file I/O -----------------------------------------------------------------------------------------------


def read_json(path: Path, max_bytes: int = MAX_JSON_BYTES) -> dict | None:
    """A JSON object from a regular file, or None if it's missing, a symlink, too big, unreadable or invalid."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not (st.st_mode & 0o170000 == 0o100000) or st.st_size > max_bytes:  # regular file only
            return None
        raw = os.read(fd, max_bytes + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > max_bytes:
        return None
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def write_json_atomic(path: Path, data: dict, mode: int = 0o640) -> None:
    """Write data to path atomically (temp file in the same dir + fsync + rename).

    The file gets the owner and group of its directory, so a root caller leaves files the service user and the
    operator's group can read (CONTRACT §2: state/ is the service user's, config/ the operator's).
    """
    d = path.parent
    st = os.stat(d)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=d)  # O_EXCL: never follows a planted name
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), mode)
            if os.geteuid() == 0:
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
            json.dump(data, f, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Paths:
    def __init__(self, data: Path):
        self.settings = data / "config" / "settings.json"
        self.request = data / "config" / "run-request.json"
        self.sched = data / "state" / "scheduler.json"
        self.state = data / "state" / "state.json"


def now_local() -> datetime:
    return datetime.now().astimezone()


def cmd_decide(p: Paths) -> int:
    d = decide(now_local(), read_json(p.settings), read_json(p.sched), read_json(p.request))
    if not d.run:
        print(d.reason)
        return EXIT_SKIP
    print(json.dumps({"reason": d.reason, "state": d.state}, ensure_ascii=False))
    return 0


def cmd_commit(p: Paths) -> int:
    plan = json.loads(sys.stdin.read(MAX_JSON_BYTES))
    state = plan["state"]
    if not isinstance(state, dict) or state.get("running") is not True:
        raise ValueError("commit expects the state printed by decide")
    state["last_check"] = {"ok": True, "code": None, "at": state["last_started_at"]}  # 4b passed (SCHED-7)
    write_json_atomic(p.sched, state)
    return 0


def cmd_check_failed(p: Paths, code: str) -> int:
    plan = json.loads(sys.stdin.read(MAX_JSON_BYTES))
    if not isinstance(plan.get("state"), dict):
        raise ValueError("check-failed expects the plan printed by decide")
    write_json_atomic(p.sched, check_failed(now_local(), plan["state"], read_json(p.sched), code))
    return 0


DEFAULT_MODEL = "aya-expanse:8b"  # vm/analyze/config.py (D37)


def cmd_model_ok(p: Paths) -> int:
    """stdin: Ollama's /api/tags JSON. Exit 0 if the settings.json model (or the default) is there, else 1."""
    try:
        tags = json.loads(sys.stdin.read(4 * 1024 * 1024))
    except ValueError:
        return 1
    settings = read_json(p.settings) or {}
    model = settings.get("model")
    model = model.strip() if isinstance(model, str) and model.strip() else DEFAULT_MODEL
    return 0 if model_present(tags, model) else 1


def cmd_finish(p: Paths) -> int:
    write_json_atomic(p.sched, finish(now_local(), read_json(p.sched)))
    return 0


def cmd_request(p: Paths) -> int:
    now = now_local()
    if request_pending(read_json(p.request), read_json(p.sched), now) is not None:
        print("a run request already waits; nothing added (SCHED-4)")
        return 0
    write_json_atomic(p.request, {"requested_at": fmt_time(now)})
    print("run requested")
    return 0


def valid_state(state: dict) -> bool:
    """True if state is the VM's state.json shape (fetch/source.py next_state), with nothing else in it.

    The VM is untrusted from the host's side: this keeps a compromised run from planting arbitrary data that the
    next run would parse.
    """
    if not set(state) <= {"history_id", "last_internal_date", "seen_ids", "pending_ids"}:
        return False
    h = state.get("history_id")
    if h is not None and not (
        (isinstance(h, str) and h.isdigit() and len(h) <= 32) or (_int(h) is not None and h >= 0)
    ):
        return False
    d = state.get("last_internal_date", 0)
    if _int(d) is None or d < 0:
        return False
    # pending_ids has no count cap: the VM keeps every unfetched id, and MAX_STATE_BYTES bounds the file.
    for key, cap in (("seen_ids", MAX_SEEN_IDS), ("pending_ids", None)):
        ids = state.get(key, [])
        if not isinstance(ids, list) or (cap is not None and len(ids) > cap):
            return False
        if not all(isinstance(i, str) and MAIL_ID.fullmatch(i) for i in ids):
            return False
    return True


def cmd_promote(p: Paths, out: Path) -> int:
    """Promote <out>/state.json (written by the VM only for result 'ok') after DONE. Never follows a symlink."""
    done = out / "DONE"
    if not (done.is_file() and not done.is_symlink()):
        print("no DONE: state not promoted")
        return 0
    if not (out / "state.json").exists() and not (out / "state.json").is_symlink():
        print("no state.json (error run): state not promoted")
        return 0
    state = read_json(out / "state.json", MAX_STATE_BYTES)
    if state is None or not valid_state(state):
        print("state.json is not a regular file with the expected shape: not promoted", file=sys.stderr)
        return 1
    write_json_atomic(p.state, state)
    print("state promoted")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("command", choices=["decide", "commit", "finish", "request", "promote", "check-failed",
                                        "model-ok"])
    ap.add_argument("--data", type=Path, default=Path(os.environ.get("DATA", "/var/lib/mail-sentinel")))
    ap.add_argument("--out", type=Path, help="run dir (promote)")
    ap.add_argument("--code", choices=CHECK_CODES, help="failed check (check-failed)")
    a = ap.parse_args(argv)
    p = Paths(a.data)
    if a.command == "promote":
        if a.out is None:
            ap.error("promote needs --out")
        return cmd_promote(p, a.out)
    if a.command == "check-failed":
        if a.code is None:
            ap.error("check-failed needs --code")
        return cmd_check_failed(p, a.code)
    if a.command == "model-ok":
        return cmd_model_ok(p)
    return {"decide": cmd_decide, "commit": cmd_commit, "finish": cmd_finish, "request": cmd_request}[a.command](p)


if __name__ == "__main__":
    sys.exit(main())
