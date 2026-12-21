"""host/burn.sh end to end with stand-in xorriso and growisofs on PATH, and a regular file as the "drive".

Proves the output protocol (PROGRESS / RESULT lines), the verify step and the bad-disc path (BRN-7/8)
without a burner. The real tools are exercised on the demo PC (docs/GATES.md, Gate 1 track C).
"""
import hashlib
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

BURN_SH = Path(__file__).resolve().parents[2] / "burn.sh"

FAKE_XORRISO = textwrap.dedent("""\
    #!/usr/bin/env bash
    # stand-in: "-as mkisofs ... -path-list L -o ISO" writes the listed files into ISO; "-outdev D -toc" reports media
    if [[ $1 == -outdev ]]; then
      [[ ${FAKE_NOT_BLANK:-0} == 1 ]] && echo "Media status : is written , is closed" || echo "Media status : is blank"
      exit 0
    fi
    [[ ${FAKE_ISO_FAIL:-0} == 1 ]] && { echo "xorriso : FAILURE : boom" >&2; exit 5; }
    [[ -n ${FAKE_ARGS:-} ]] && printf '%s\\n' "$@" > "$FAKE_ARGS"
    out=""; list=""
    while (( $# )); do case $1 in -o) out=$2; shift;; -path-list) list=$2; shift;; esac; shift; done
    echo "$*" > /dev/null
    echo "xorriso : UPDATE :  50.00% done" >&2
    : > "$out"
    while IFS= read -r spec; do src=${spec#*=}; printf '%s\\n' "${spec%%=*}" >> "$out"; cat -- "$src" >> "$out"; done < "$list"
    echo "xorriso : UPDATE : 100.00% done" >&2
    """)

FAKE_GROWISOFS = textwrap.dedent("""\
    #!/usr/bin/env bash
    # stand-in: "-dvd-compat -Z DEV=ISO" copies ISO to DEV; FAKE_CORRUPT=1 flips the first byte
    spec=$3; dev=${spec%%=*}; iso=${spec#*=}
    printf '   1048576/4700372992 ( 10.4%%) @1.0x, remaining 9:59 RBU 100.0%% UBU  10.0%%\\r'
    printf '   2097152/4700372992 ( 55.0%%) @1.0x, remaining 4:59 RBU 100.0%% UBU  55.0%%\\n'
    cp -- "$iso" "$dev"
    if [[ ${FAKE_CORRUPT:-0} == 1 ]]; then printf 'X' | dd of="$dev" bs=1 count=1 conv=notrunc 2>/dev/null; fi
    exit 0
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
        self.data = t / "data"
        runs = self.data / "runs" / "20261221T100000Z" / "attachments" / "m1"
        runs.mkdir(parents=True)
        (runs / "0").write_bytes(b"\xff\xd8 jpeg bytes")
        self.device = t / "drive.bin"
        burn = self.data / "app" / "burn"
        burn.mkdir(parents=True)
        self.plan_path = burn / "p1.json"
        self.plan_path.write_text(json.dumps({
            "version": 1, "plan_id": "p1", "label": "NOA_W51", "device": str(self.device), "person_name": "נועה",
            "mails": [{"gmail_id": "m1", "original_sent_at": "2026-12-13T09:41:00+02:00",
                       "headers_text": "From: x", "body_text": "hello",
                       "attachments": [{"type_group": "Image", "name": "Image1Fromנועה.jpg", "src": str(runs / "0"), "size": (runs / "0").stat().st_size}]}],
        }, ensure_ascii=False), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def run_burn(self, **env):
        e = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", MAIL_SENTINEL_DATA=str(self.data),
                 MS_BURN_TEST="1", **env)
        r = subprocess.run(["bash", str(BURN_SH), str(self.plan_path)], env=e, capture_output=True, text=True,
                           timeout=60, check=False)
        return r, r.stdout.splitlines()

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
        self.assertFalse((self.plan_path.parent / "p1.d").exists(), "work dir must be cleaned up")
        self.assertIn("MailsFromנועה.txt".encode(), self.device.read_bytes())

    def test_iso_keeps_hebrew_and_emoji_names_for_windows(self):
        args = Path(self.tmp.name) / "xorriso.args"
        r, _ = self.run_burn(BURN_ISO_ONLY="1", FAKE_ARGS=str(args))
        self.assertEqual(r.returncode, 0, r.stderr)
        got = args.read_text().split("\n")
        for flag in ("-R", "-J", "-joliet-long", "-joliet-utf16", "-iso-level"):
            self.assertIn(flag, got)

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
        r = subprocess.run(["bash", str(BURN_SH), str(self.plan_path.parent)], capture_output=True, text=True,
                           check=False)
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
