"""host/run-once.sh end to end with stub nerdctl/nft/id/install/getent on PATH (CONTRACT §3.1, IN-3, IN-8, ENV-5).

No root, Kata or network needed: the stubs record their arguments. Checks that every "no" decision starts no VM,
the firewall fails closed, and the VM gets the right flags and mounts.
"""

import json
import os
import subprocess
import textwrap
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

HOST = Path(__file__).resolve().parents[1]

STUBS = {
    # nerdctl run: record argv, then act like the VM: write state.json (ok runs only) and DONE last into /out.
    "nerdctl": r"""
        echo "$*" >> "$STUB_LOG/nerdctl"
        [[ $1 == run ]] || exit 0
        prev=""; out=""
        for a in "$@"; do
          [[ $prev == -v && $a == *:/out:rw ]] && out=${a%%:/out:rw}
          prev=$a
        done
        [[ -n ${STUB_VM_STATE:-} ]] && printf '%s' "$STUB_VM_STATE" > "$out/state.json"
        [[ -n ${STUB_VM_NO_DONE:-} ]] || : > "$out/DONE"
        [[ -z ${STUB_VM_NOISE:-} ]] || head -c 200000 /dev/zero | tr '\0' x
        exit "${STUB_VM_RC:-0}"
    """,
    # nft list chain: a loaded allowlist unless STUB_NO_TABLE; everything else succeeds.
    "nft": r"""
        echo "$*" >> "$STUB_LOG/nft"
        if [[ $1 == list ]]; then
          [[ -z ${STUB_NO_TABLE:-} ]] || exit 1
          printf 'table inet mailsentinel {\n\tchain x {\n'
          printf '\t\tip saddr 10.89.0.0/24 counter packets 0 bytes 0 drop\n\t}\n}\n'
        fi
        exit 0
    """,
    "id": r"""
        case "$1" in -u|-g) echo "$(command -p id "$1")" ;; *) command -p id "$@" ;; esac
    """,
    "chown": r"""exit 0""",
    "getent": r"""
        case "$2" in
          oauth2.googleapis.com) echo "142.250.1.1 STREAM $2" ;;
          gmail.googleapis.com) echo "142.250.1.2 STREAM $2" ;;
        esac
    """,
    "timedatectl": r"""echo Asia/Jerusalem""",
}


@pytest.fixture
def env(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in STUBS.items():
        f = bin_dir / name
        f.write_text("#!/usr/bin/env bash\n" + textwrap.dedent(body).strip() + "\n", encoding="utf-8")
        f.chmod(0o755)
    data = tmp_path / "data"
    for d in ("config", "state", "runs", "fixtures/eml"):
        (data / d).mkdir(parents=True)
    log = tmp_path / "log"
    log.mkdir()
    e = {k: v for k, v in os.environ.items() if k not in ("MAIL_SOURCE", "TZ")}
    e.update(PATH=f"{bin_dir}:{os.environ['PATH']}", DATA=str(data), LOCK_FILE=str(tmp_path / "run.lock"),
             STUB_LOG=str(log))
    return {"env": e, "data": data, "log": log, "tmp": tmp_path}


def run_once(env, **extra):
    e = dict(env["env"], **extra)
    return subprocess.run([str(HOST / "run-once.sh")], env=e, capture_output=True, text=True, timeout=30)


def nerdctl_runs(env) -> list[str]:
    f = env["log"] / "nerdctl"
    return [line for line in f.read_text().splitlines() if line.startswith("run ")] if f.exists() else []


def scheduler(env) -> dict | None:
    f = env["data"] / "state" / "scheduler.json"
    return json.loads(f.read_text()) if f.exists() else None


def write_scheduler(env, **kw):
    now = datetime.now().astimezone()
    s = {"running": False, "last_started_at": (now - timedelta(minutes=2)).isoformat(),
         "last_finished_at": (now - timedelta(minutes=1, seconds=30)).isoformat(),
         "next_run_at": (now + timedelta(minutes=8)).isoformat(), "interval_min": 10, "jitter_min": 0}
    s.update(kw)
    (env["data"] / "state" / "scheduler.json").write_text(json.dumps(s), encoding="utf-8")
    return s


def test_not_due_starts_no_vm(env):
    before = write_scheduler(env)
    r = run_once(env)
    assert r.returncode == 0, r.stderr
    assert "no run: not due" in r.stderr
    assert nerdctl_runs(env) == []
    assert scheduler(env) == before  # untouched


def test_lock_held_exits_0_without_a_vm(env):
    lock = env["tmp"] / "run.lock"
    holder = subprocess.Popen(["flock", str(lock), "sleep", "5"])
    try:
        for _ in range(50):
            if subprocess.run(["flock", "-n", str(lock), "true"]).returncode:
                break
            time.sleep(0.05)
        r = run_once(env)
    finally:
        holder.kill()
        holder.wait()
    assert r.returncode == 0 and "lock held" in r.stderr
    assert nerdctl_runs(env) == []


def test_missing_firewall_fails_closed(env):
    r = run_once(env, STUB_NO_TABLE="1", MAIL_SOURCE="fixtures")
    assert r.returncode != 0 and "fail closed" in r.stderr
    assert nerdctl_runs(env) == []
    assert scheduler(env) is None  # nothing committed: the next tick tries again


def test_fixture_run_flags_mounts_and_scheduler(env):
    r = run_once(env, MAIL_SOURCE="fixtures", STUB_VM_STATE='{"history_id": "7"}')
    assert r.returncode == 0, r.stderr
    (cmd,) = nerdctl_runs(env)
    data = env["data"]
    for part in ("--runtime io.containerd.kata.v2", "--network mailnet", "--memory 2g --cpus 2", "--read-only",
                 "--pull never", "--cap-drop ALL", "--security-opt no-new-privileges",
                 "--add-host ollama:10.89.0.2", f"-v {data}/config:/config:ro", f"-v {data}/state:/state:ro",
                 f"-v {data}/fixtures:/fixtures:ro", "-e MAIL_SOURCE=fixtures", "-e TZ=Asia/Jerusalem",
                 "-e OLLAMA_URL=http://ollama:11434", "mailvm:latest"):
        assert part in cmd, part
    assert "/secrets/" not in cmd  # fixture mode never gets the token (IN-8)
    assert "googleapis" not in cmd
    (run_dir,) = (data / "runs").iterdir()
    assert f"-v {run_dir}:/out:rw" in cmd and f"-e RUN_ID={run_dir.name}" in cmd
    s = scheduler(env)
    assert s["running"] is False and s["last_finished_at"] and s["last_started_at"]
    assert json.loads((data / "state" / "state.json").read_text()) == {"history_id": "7"}  # promoted after DONE
    assert any(line.startswith("rm -f mailvm-") for line in (env["log"] / "nerdctl").read_text().splitlines())
    # an immediate second start is not due (and would be in cooldown anyway)
    r2 = run_once(env, MAIL_SOURCE="fixtures")
    assert r2.returncode == 0 and len(nerdctl_runs(env)) == 1


def test_gmail_mode_without_mail_source_mounts_the_token_and_pins_google(env):
    secrets_dir = env["data"] / "secrets"
    secrets_dir.mkdir()
    (secrets_dir / "gmail-token.json").write_text("{}", encoding="utf-8")
    r = run_once(env)
    assert r.returncode == 0, r.stderr
    (cmd,) = nerdctl_runs(env)
    assert "MAIL_SOURCE" not in cmd  # unset stays unset
    assert f"-v {secrets_dir}/gmail-token.json:/secrets/gmail-token.json:ro" in cmd
    assert "--add-host=oauth2.googleapis.com:142.250.1.1" in cmd
    assert "--add-host=gmail.googleapis.com:142.250.1.2" in cmd
    assert "/fixtures" not in cmd


def test_invalid_mail_source_is_passed_through_without_the_token(env):
    secrets_dir = env["data"] / "secrets"
    secrets_dir.mkdir()
    (secrets_dir / "gmail-token.json").write_text("{}", encoding="utf-8")
    r = run_once(env, MAIL_SOURCE="Fixtures ")
    assert r.returncode == 0, r.stderr
    (cmd,) = nerdctl_runs(env)
    assert "-e MAIL_SOURCE=Fixtures " in cmd  # the VM records an INTERNAL error run
    assert "/secrets/" not in cmd and "/fixtures" not in cmd


def test_failed_vm_still_clears_running_and_promotes_nothing(env):
    r = run_once(env, MAIL_SOURCE="fixtures", STUB_VM_RC="124", STUB_VM_NO_DONE="1", STUB_VM_STATE='{"x": 1}')
    assert r.returncode == 124
    assert scheduler(env)["running"] is False
    assert not (env["data"] / "state" / "state.json").exists()  # no DONE, no promotion
    assert "timeout" in r.stderr


def test_pending_request_runs_now(env):
    write_scheduler(env)
    now = datetime.now().astimezone()
    (env["data"] / "config" / "run-request.json").write_text(
        json.dumps({"requested_at": now.isoformat()}), encoding="utf-8")
    r = run_once(env, MAIL_SOURCE="fixtures")
    assert r.returncode == 0, r.stderr
    assert "run requested" in r.stderr and len(nerdctl_runs(env)) == 1


def test_run_now_script_writes_one_request(env):
    write_scheduler(env)
    e = dict(env["env"])
    for _ in range(5):
        r = subprocess.run([str(HOST / "run-now.sh")], env=e, capture_output=True, text=True, timeout=10)
        assert r.returncode == 0, r.stderr
    req = json.loads((env["data"] / "config" / "run-request.json").read_text())
    assert datetime.fromisoformat(req["requested_at"]).tzinfo is not None


def test_fixture_run_empties_the_google_and_dns_sets(env):
    # nft -f - reads the transaction on stdin; record it.
    stub = env["tmp"] / "bin" / "nft"
    stub.write_text(stub.read_text().replace(
        'echo "$*" >> "$STUB_LOG/nft"', 'echo "$*" >> "$STUB_LOG/nft"; [[ $1 == -f ]] && cat >> "$STUB_LOG/nft-tx"'))
    assert run_once(env, MAIL_SOURCE="fixtures").returncode == 0
    tx = (env["log"] / "nft-tx").read_text()
    for s in ("pull4", "google4", "dns4"):
        assert f"flush set inet mailsentinel {s}" in tx


def test_gmail_run_empties_pull4(env):
    stub = env["tmp"] / "bin" / "nft"
    stub.write_text(stub.read_text().replace(
        'echo "$*" >> "$STUB_LOG/nft"', 'echo "$*" >> "$STUB_LOG/nft"; [[ $1 == -f ]] && cat >> "$STUB_LOG/nft-tx"'))
    assert run_once(env).returncode == 0
    tx = (env["log"] / "nft-tx").read_text()
    assert "flush set inet mailsentinel pull4" in tx


def test_existing_run_dir_is_never_reused(env):
    # A clock moved back can repeat a run_id; the earlier run must survive. Fake `date -u` to a fixed id.
    stub = env["tmp"] / "bin" / "date"
    stub.write_text('#!/usr/bin/env bash\n[[ $1 == -u ]] && { echo 20261221T100000Z; exit 0; }\n'
                    'exec /usr/bin/date "$@"\n')
    stub.chmod(0o755)
    old = env["data"] / "runs" / "20261221T100000Z"
    old.mkdir()
    (old / "DONE").touch()
    r = run_once(env, MAIL_SOURCE="fixtures")
    assert r.returncode != 0 and "already exists" in r.stderr
    assert nerdctl_runs(env) == [] and (old / "DONE").exists()
    assert scheduler(env)["running"] is False  # the start was committed, and finished by the EXIT trap


def test_vm_output_is_capped_in_the_journal(env):
    r = run_once(env, MAIL_SOURCE="fixtures", STUB_VM_NOISE="1")
    assert r.returncode == 0, r.stderr[-500:]
    assert r.stderr.count("x") <= 65536 + 200
    assert scheduler(env)["running"] is False


def test_setup_host_takes_the_lock_through_open_lock():
    # Re-review M1: setup-host must create the lock root-only like run-once, never with a bare exec 9>.
    src = (HOST / "setup-host.sh").read_text()
    assert "open_lock" in src and "exec 9>" not in src
    common = (HOST / "lib" / "common.sh").read_text()
    assert "umask 077" in common and "/run/lock" not in common.replace("in the world-writable /run/lock", "")


def test_gmail_run_empties_google_and_dns_at_the_end(env):
    stub = env["tmp"] / "bin" / "nft"
    stub.write_text(stub.read_text().replace(
        'echo "$*" >> "$STUB_LOG/nft"', 'echo "$*" >> "$STUB_LOG/nft"; [[ $1 == -f ]] && cat >> "$STUB_LOG/nft-tx"'))
    assert run_once(env).returncode == 0
    tx = (env["log"] / "nft-tx").read_text()
    assert tx.rstrip().endswith("flush set inet mailsentinel dns4")  # the last transaction, after the VM
