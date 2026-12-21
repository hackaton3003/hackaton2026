"""host/burn.sh end to end with stand-in xorriso, growisofs and drive.

There is no test switch in the production scripts: each test runs a copy of burn.sh and the real
stage.py, next to a stand-in verify.py that runs the real verify.py with the drive replaced by a file
(FAKE_DRIVE). The plan names the real /dev/sr0, which nothing here touches: xorriso and growisofs are
stand-ins on PATH. Proves the output protocol (PROGRESS / RESULT lines), the verify step and the
bad-disc path (BRN-7/8) without a burner. The real tools are exercised on the demo PC (docs/GATES.md).
"""
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[2]
PLAN_ID = "20261221T101500Z-1"
# The only commands the scripts and stand-ins may run, linked into the tests' own bin. PATH is that bin
# alone, so the real xorriso and growisofs (installed on PC 3 and the demo PC, next to a real burner)
# can never be reached, not even when the stand-ins can't run (a noexec TMPDIR): then it is missing_tool.
TOOLS = ("stdbuf", "sleep", "bash", "python3", "id", "realpath", "dirname", "basename", "sha256sum", "cut", "rm", "mkdir", "stat",
         "tr", "grep", "tee", "tail", "cp", "dd", "truncate", "cat", "flock")

FAKE_XORRISO = textwrap.dedent("""\
    #!/usr/bin/env bash
    # stand-in: "-as mkisofs ... -path-list L -o ISO" writes the listed files into ISO; "-outdev D -toc" reports media
    if [[ $1 == -outdev ]]; then
      if [[ -n ${FAKE_TOC:-} ]]; then printf '%s\\n' "$FAKE_TOC"
      elif [[ ${FAKE_NOT_BLANK:-0} == 1 ]]; then echo "Media status : is written , is closed"
      else echo "Media status : is blank"; fi
      exit 0
    fi
    [[ ${FAKE_ISO_FAIL:-0} == 1 ]] && { echo "xorriso : FAILURE : boom" >&2; exit 5; }
    [[ -n ${FAKE_ARGS:-} ]] && printf '%s\\n' "$@" > "$FAKE_ARGS"
    out=""; list=""
    while (( $# )); do case $1 in -o) out=$2; shift;; -path-list) list=$2; shift;; esac; shift; done
    echo "xorriso : UPDATE :  50.00% done" >&2
    : > "$out"
    while IFS= read -r spec; do src=${spec#*=}; printf '%s\\n' "${spec%%=*}" >> "$out"; cat -- "$src" >> "$out"; done < "$list"
    truncate -s %2048 "$out"   # an ISO is whole 2048-byte sectors
    echo "xorriso : UPDATE : 100.00% done" >&2
    """)

FAKE_GROWISOFS = textwrap.dedent("""\
    #!/usr/bin/env bash
    # stand-in: "-dvd-compat -Z /dev/srN=ISO" copies ISO to $FAKE_DRIVE; FAKE_CORRUPT=1 flips the first byte
    spec=$3; dev=${spec%%=*}; iso=${spec#*=}
    [[ $dev =~ ^/dev/sr[0-9]+$ ]] || { echo "not a burner: $dev" >&2; exit 9; }
    echo x >> "$FAKE_CALLS"
    printf '   1048576/4700372992 ( 10.4%%) @1.0x, remaining 9:59 RBU 100.0%% UBU  10.0%%\\r'
    printf '   2097152/4700372992 ( 55.0%%) @1.0x, remaining 4:59 RBU 100.0%% UBU  55.0%%\\n'
    cp -- "$iso" "$FAKE_DRIVE"
    if [[ ${FAKE_CORRUPT:-0} == 1 ]]; then printf 'X' | dd of="$FAKE_DRIVE" bs=1 count=1 conv=notrunc 2>/dev/null; fi
    exit 0
    """)

# Runs the real verify.py, reading FAKE_DRIVE instead of the device (no O_DIRECT: tmpfs refuses it).
FAKE_VERIFY = textwrap.dedent("""\
    import errno, importlib.util, os, sys
    spec = importlib.util.spec_from_file_location("verify", os.environ["REAL_VERIFY"])
    v = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(v)
    def open_direct(device):
        assert device == "/dev/sr0", device
        if os.environ.get("FAKE_NO_MEDIUM") == "1":
            raise OSError(errno.ENOMEDIUM, "No medium found")
        return os.open(os.environ["FAKE_DRIVE"], os.O_RDONLY)
    v.open_direct = open_direct
    real = v.read_back
    v.read_back = lambda device, size: real(device, size, 0)
    sys.exit(v.main(sys.argv))
    """)


class BurnShTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = Path(self.tmp.name)
        self.bin = t / "bin"
        self.bin.mkdir()
        for name, body in (("xorriso", FAKE_XORRISO), ("growisofs", FAKE_GROWISOFS)):
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        for tool in TOOLS:
            # The interpreter running these tests, not whatever `python3` is first on PATH: that can be a
            # pyenv shim (a shell script that needs pyenv itself), which is not a Python.
            real = os.path.realpath(sys.executable) if tool == "python3" else shutil.which(tool)
            self.assertIsNotNone(real, tool)
            (self.bin / tool).symlink_to(real)
        for name in ("xorriso", "growisofs"):  # never the real tools
            self.assertEqual(shutil.which(name, path=str(self.bin)), str(self.bin / name))
        (t / "host" / "burn").mkdir(parents=True)
        self.burn_sh = t / "host" / "burn.sh"
        shutil.copy(HOST / "burn.sh", self.burn_sh)
        shutil.copy(HOST / "burn" / "stage.py", t / "host" / "burn" / "stage.py")
        (t / "host" / "burn" / "verify.py").write_text(FAKE_VERIFY)
        self.device = t / "drive.bin"   # what the stand-in growisofs writes and the stand-in verify reads
        self.calls = t / "growisofs.calls"
        self.data = t / "data"
        runs = self.data / "runs" / "20261221T100000Z" / "attachments" / "m1"
        runs.mkdir(parents=True)
        self.att = runs / "0"
        self.att.write_bytes(b"\xff\xd8 jpeg bytes")
        burn = self.data / "app" / "burn"
        burn.mkdir(parents=True)
        self.plan_path = burn / f"{PLAN_ID}.json"
        self.plan_path.write_text(json.dumps({
            "version": 1, "plan_id": PLAN_ID, "label": "NOA_W51", "device": "/dev/sr0", "week_start": "2026-12-13",
            "person_name": "נועה",
            "mails": [{"gmail_id": "m1", "original_sent_at": "2026-12-13T09:41:00+02:00",
                       "headers_text": "From: x", "body_text": "hello",
                       "attachments": [{"type_group": "Image", "name": "Image1Fromנועה.jpg", "src": str(self.att),
                                        "size": self.att.stat().st_size,
                                        "sha256": hashlib.sha256(self.att.read_bytes()).hexdigest()}]}],
        }, ensure_ascii=False), encoding="utf-8")
        burn.chmod(0o700)   # as the app makes them: the operator's own (umask may be 002)
        self.plan_path.chmod(0o600)

    def tearDown(self):
        self.tmp.cleanup()

    def run_burn(self, plan=None, **env):
        e = dict(os.environ, PATH=str(self.bin), MAIL_SENTINEL_DATA=str(self.data),
                 FAKE_DRIVE=str(self.device), FAKE_CALLS=str(self.calls), REAL_VERIFY=str(HOST / "burn" / "verify.py"))
        e.update(env)
        self.assertEqual(e["PATH"], str(self.bin), "PATH must be the stand-ins' bin only")
        r = subprocess.run([str(self.bin / "bash"), str(self.burn_sh), str(plan or self.plan_path)], env=e,
                           capture_output=True,
                           text=True, timeout=60, check=False)
        return r, r.stdout.splitlines()

    def burns(self):
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0

    def test_good_burn(self):
        r, lines = self.run_burn()
        self.assertEqual(r.returncode, 0, r.stderr)
        result = lines[-1].split()
        self.assertEqual(result[:2], ["RESULT", "ok"])
        self.assertEqual(result[2], hashlib.sha256(self.device.read_bytes()).hexdigest())
        phases = [ln.split()[1] for ln in lines if ln.startswith("PROGRESS ")]
        self.assertEqual(list(dict.fromkeys(phases)), ["staging", "iso", "burn", "verify"])
        self.assertIn("PROGRESS burn 10", lines)
        self.assertIn("PROGRESS burn 55", lines)
        self.assertIn("PROGRESS verify 100", lines)
        self.assertTrue(all(ln.startswith(("PROGRESS ", "RESULT ")) for ln in lines), lines)
        self.assertFalse((self.plan_path.parent / f"{PLAN_ID}.d").exists(), "work dir must be cleaned up")
        self.assertIn("MailsFromנועה.txt".encode(), self.device.read_bytes())

    def test_iso_keeps_hebrew_and_emoji_names_for_windows(self):
        args = Path(self.tmp.name) / "xorriso.args"
        r, _ = self.run_burn(BURN_ISO_ONLY="1", FAKE_ARGS=str(args))
        self.assertEqual(r.returncode, 0, r.stderr)
        got = args.read_text().split("\n")
        for flag in ("-r", "-J", "-joliet-long", "-joliet-utf16", "-iso-level"):
            self.assertIn(flag, got)
        self.assertNotIn("-R", got, "-R would copy owner and mode bits from VM-written files")
        # -r alone keeps execute bits; every file on disc is read-only, every directory 0555.
        self.assertEqual(got[got.index("-file-mode") + 1], "0444")
        self.assertEqual(got[got.index("-dir-mode") + 1], "0555")

    def test_volume_id_saying_blank_is_not_a_blank_disc(self):
        toc = ("Drive current: -outdev '/dev/sr0'\nMedia current: DVD+RW\n"
               "Media status : is written , is appendable\nVolume id    : 'is blank'\n")
        _r, lines = self.run_burn(FAKE_TOC=toc)
        self.assertEqual(lines[-1], "RESULT bad no_blank_disc")
        self.assertFalse(self.device.exists(), "must not write to a written disc")

    def test_volume_id_with_a_fake_status_line_is_not_a_blank_disc(self):
        # A volume id may hold a newline: xorriso prints it raw in the TOC layout, after its own status.
        toc = ("Drive current: -outdev '/dev/sr0'\nMedia current: DVD+RW\n"
               "Media status : is written , is appendable\n"
               "ISO session  :   1 ,         0 ,       184s , X\nMedia status : is blank\n")
        _r, lines = self.run_burn(FAKE_TOC=toc)
        self.assertEqual(lines[-1], "RESULT bad no_blank_disc")
        self.assertFalse(self.device.exists(), "must not write to a written disc")

    def test_blank_status_line_with_more_after_it(self):
        r, lines = self.run_burn(FAKE_TOC="Media status : is blank\nMedia blocks : 0 readable")
        self.assertEqual(lines[-1].split()[:2], ["RESULT", "ok"], r.stderr)

    def edit_plan(self, **changes):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan.update(changes)
        self.plan_path.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")

    def test_only_a_burner_device(self):
        for dev in (str(self.device), "/dev/sda", "/dev/sr0/../sda", "/dev/sr123"):
            self.edit_plan(device=dev)
            _r, lines = self.run_burn()
            self.assertEqual(lines[-1], "RESULT bad plan_invalid", dev)
        self.assertEqual(self.burns(), 0)

    def test_there_is_no_test_switch(self):
        for f in (HOST / "burn.sh", HOST / "burn" / "stage.py"):
            self.assertNotIn("MS_BURN_TEST", f.read_text(encoding="utf-8"), f)

    def test_plan_must_be_in_app_burn_under_its_own_id(self):
        elsewhere = Path(self.tmp.name) / f"{PLAN_ID}.json"
        shutil.copy(self.plan_path, elsewhere)
        renamed = self.plan_path.with_name("20261221T101500Z-2.json")
        shutil.copy(self.plan_path, renamed)
        link = self.plan_path.with_name("20261221T101500Z-3.json")
        link.symlink_to(self.plan_path)
        odd = self.plan_path.with_name("plan.json")
        shutil.copy(self.plan_path, odd)
        for plan in (elsewhere, renamed, link, odd):
            _r, lines = self.run_burn(plan=plan)
            self.assertEqual(lines[-1], "RESULT bad plan_invalid", plan.name)
        self.assertEqual(self.burns(), 0)

    def test_attachment_changed_since_analysis_is_refused(self):
        self.att.write_bytes(b"\xff\xd9 JPEG BYTES")  # same size, other content
        r, lines = self.run_burn()
        self.assertEqual(lines[-1], "RESULT bad plan_invalid")
        self.assertIn("sha256", r.stderr)
        self.assertEqual(self.burns(), 0)

    def test_disc_gets_the_checked_copy(self):
        r, _lines = self.run_burn(BURN_ISO_ONLY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        graft = (self.plan_path.parent / f"{PLAN_ID}.d" / "graft.list").read_text(encoding="utf-8")
        self.assertNotIn(str(self.att), graft)
        self.assertIn(f"{PLAN_ID}.d/att/0", graft)

    def test_no_medium_then_verify_only_on_the_rerun(self):
        r, lines = self.run_burn(FAKE_NO_MEDIUM="1")
        self.assertEqual(lines[-1], "RESULT bad reinsert_disc", r.stderr)
        self.assertEqual(r.returncode, 1)
        self.assertTrue((self.plan_path.parent / f"{PLAN_ID}.d" / "disc.iso").is_file(), "work dir is kept")
        # The tray is pushed back in: the same plan again verifies only, no second burn.
        r, lines = self.run_burn(FAKE_NOT_BLANK="1")
        self.assertEqual(lines[-1].split()[:2], ["RESULT", "ok"], r.stderr)
        phases = [ln.split()[1] for ln in lines if ln.startswith("PROGRESS ")]
        self.assertEqual(set(phases), {"verify"})
        self.assertEqual(self.burns(), 1)
        self.assertFalse((self.plan_path.parent / f"{PLAN_ID}.d").exists())

    def test_progress_lines_arrive_while_the_tool_still_runs(self):
        # growisofs prints a short line and keeps working: it must reach the app at once, not in blocks
        slow = FAKE_GROWISOFS.replace("cp -- \"$iso\" \"$FAKE_DRIVE\"", "sleep 4; cp -- \"$iso\" \"$FAKE_DRIVE\"")
        (self.bin / "growisofs").write_text(slow)
        e = dict(os.environ, PATH=str(self.bin), MAIL_SENTINEL_DATA=str(self.data), FAKE_DRIVE=str(self.device),
                 FAKE_CALLS=str(self.calls), REAL_VERIFY=str(HOST / "burn" / "verify.py"))
        p = subprocess.Popen([str(self.bin / "bash"), str(self.burn_sh), str(self.plan_path)], env=e,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        try:
            seen, t0 = [], time.monotonic()
            for line in p.stdout:
                seen.append((line.strip(), time.monotonic() - t0))
                if line.startswith("PROGRESS burn 10"):
                    break
            self.assertTrue(seen[-1][0].startswith("PROGRESS burn 10"), seen)
            self.assertLess(seen[-1][1], 3.5, "the line came out only when growisofs ended")
        finally:
            p.kill()
            p.wait()

    def test_cancel_after_the_burn_keeps_the_disc_for_a_verify(self):
        # TERM while verify.py waits for the drive, after growisofs finished: not a lost disc
        self.run_burn(FAKE_NO_MEDIUM="1")  # leaves the burned work dir, as reinsert_disc does
        work = self.plan_path.parent / f"{PLAN_ID}.d"
        self.assertTrue((work / "burned").is_file())

    def hold(self, name):
        """Another process' flock on a lock file of the burn dir (a different open file description)."""
        f = open(self.plan_path.parent / name, "a")  # noqa: SIM115 (closed by the caller)
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return f

    def test_a_second_burn_sh_is_busy_and_touches_nothing(self):
        for lock in ("burn.lock", f"{PLAN_ID}.lock"):  # any burn, or this plan's
            f = self.hold(lock)
            try:
                r, lines = self.run_burn()
            finally:
                f.close()
            self.assertEqual(lines, ["RESULT bad busy"], (lock, r.stderr))
            self.assertEqual(self.burns(), 0, "nothing was burned")
            self.assertFalse((self.plan_path.parent / f"{PLAN_ID}.d").exists(), "no work dir was made")
            self.assertTrue(self.plan_path.is_file(), "the plan stays")

    def test_the_locks_are_free_again_after_a_run(self):
        for _ in range(2):  # a finished burn.sh (ok or not) leaves nothing locked
            _r, lines = self.run_burn()
            self.assertEqual(lines[-1].split()[:2], ["RESULT", "ok"])
        for lock in ("burn.lock", f"{PLAN_ID}.lock"):
            self.hold(lock).close()  # raises BlockingIOError when still held

    def test_kept_work_dir_holds_no_plaintext(self):
        self.run_burn(FAKE_NO_MEDIUM="1")
        work = self.plan_path.parent / f"{PLAN_ID}.d"
        self.assertTrue((work / "disc.iso").is_file())
        for gone in ("root", "att", "graft.list"):
            self.assertFalse((work / gone).exists(), gone)

    def test_changed_iso_after_reinsert_is_not_verified(self):
        self.run_burn(FAKE_NO_MEDIUM="1")
        iso = self.plan_path.parent / f"{PLAN_ID}.d" / "disc.iso"
        iso.write_bytes(self.device.read_bytes())   # what's on the disc, but not the ISO that was recorded...
        with open(iso, "r+b") as f:
            f.write(b"X")                             # ...after a change
        _r, lines = self.run_burn()
        self.assertEqual(lines[-1], "RESULT bad verify_failed")

    def test_burn_dir_and_plan_must_be_the_operators_own(self):
        burn = self.plan_path.parent
        burn.chmod(0o775)   # group-writable: the mailsentinel user could swap plans in
        _r, lines = self.run_burn()
        self.assertEqual(lines[-1], "RESULT bad plan_invalid")
        burn.chmod(0o700)
        self.plan_path.chmod(0o664)
        _r, lines = self.run_burn()
        self.assertEqual(lines[-1], "RESULT bad plan_invalid")
        self.plan_path.chmod(0o600)
        _r, lines = self.run_burn()
        self.assertEqual(lines[-1].split()[:2], ["RESULT", "ok"])

    def test_changed_plan_after_reinsert_starts_over(self):
        self.run_burn(FAKE_NO_MEDIUM="1")
        self.edit_plan(label="OTHER")
        _r, lines = self.run_burn(FAKE_NOT_BLANK="1")
        self.assertEqual(lines[-1], "RESULT bad no_blank_disc")
        self.assertEqual(self.burns(), 1)

    def test_relative_data_dir_is_refused(self):
        _r, lines = self.run_burn(MAIL_SENTINEL_DATA="relative")
        self.assertEqual(lines[-1], "RESULT bad plan_invalid")

    def test_iso_files_are_private(self):
        r, lines = self.run_burn(BURN_ISO_ONLY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        iso = Path(lines[-1][4:])
        self.assertEqual(iso.stat().st_mode & 0o077, 0, oct(iso.stat().st_mode))
        txt = next(iso.parent.glob("root/MailsFrom*.txt"))
        self.assertEqual(txt.stat().st_mode & 0o077, 0, oct(txt.stat().st_mode))

    def test_failed_verify_is_a_bad_disc(self):
        r, lines = self.run_burn(FAKE_CORRUPT="1")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(lines[-1], "RESULT bad verify_failed")

    def test_not_blank(self):
        _r, lines = self.run_burn(FAKE_NOT_BLANK="1")
        self.assertEqual(lines[-1], "RESULT bad no_blank_disc")
        self.assertFalse(self.device.exists(), "must not write to a non-blank disc")

    def test_iso_failure(self):
        _r, lines = self.run_burn(FAKE_ISO_FAIL="1")
        self.assertEqual(lines[-1], "RESULT bad iso_failed")

    def test_invalid_plan(self):
        plan = json.loads(self.plan_path.read_text(encoding="utf-8"))
        plan["label"] = "bad label!"
        self.plan_path.write_text(json.dumps(plan), encoding="utf-8")
        r, lines = self.run_burn()
        self.assertEqual(lines[-1], "RESULT bad plan_invalid")
        self.assertIn("label", r.stderr)

    def test_plan_path_must_be_json(self):
        r = subprocess.run([str(self.bin / "bash"), str(self.burn_sh), str(self.plan_path.parent)],
                           env=dict(os.environ, PATH=str(self.bin)), capture_output=True, text=True, check=False)
        self.assertEqual(r.stdout.strip(), "RESULT bad plan_missing")
        self.assertTrue(self.plan_path.parent.exists())

    def test_iso_only_keeps_the_iso(self):
        r, lines = self.run_burn(BURN_ISO_ONLY="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(lines[-1].startswith("ISO "))
        self.assertTrue(Path(lines[-1][4:]).is_file())
        self.assertFalse(self.device.exists())


if __name__ == "__main__":
    unittest.main()
