# Track A host status (`track-a-host-run`, PR #25)

**As of 2026-12-21 ~16:20.** Replace this file each session, don't append. One session does all of track A;
`STATUS.md` (main tree) covers PR #12. Worktree: `~/Desktop/hackathon/hackaton2026-flow2`.

## Branch
`track-a-host-run` → PR #25, stacked on `track-a-runout` (PR #12). Retarget it to main once #12 is merged.
It holds `setup-host.sh`, `lib/common.sh`, `lib/patrol.py`, `run-once.sh`, `run-now.sh`, `firewall-up.sh`, the
systemd units, `host/tests/`, and decisions D47–D50 and D100–D114.

## Checks (from the repo root, system `/usr/bin/python3`)
| What | Result |
|---|---|
| `python3 -m pytest host/tests -q` | 126 passed, ~11 s (`test_firewall.py` loads the real ruleset in `unshare -rn`) |
| `ruff check host/`, `bash -n host/run-once.sh` | clean |

## Reviews
| What | Review | State |
|---|---|---|
| SCHED 2d (patrol, run-once, units) | `/code-review high` + `mail-security-reviewer`, then a re-review | fixed (0da1e45, 75c001d) |
| SCHED-7, 25b761f | `mail-security-reviewer`: 0 HIGH/MED, 3 LOW + 1 note | all fixed in D110 |
| SCHED-7 + hardening + D111/D112 (25b761f^..f9d0768) | `/code-review high`: 1 important (outage retried every tick) | fixed, D113 |
| 10a4122 + 37d19aa | `mail-security-reviewer`: 0 HIGH/MED, 4 LOW; agrees with D112 | LOW 1–3 fixed (D113, D102 note); LOW 4 noted in D111 |
| D113, 5e07a2e | `/code-review high`: 1 nit (fallback left IPv6 open) | fixed, D114 |

## Open (needed for Gate 1: "mail-security-reviewer clean on host/")
1. ~~MED: IPv6 and spoofed sources~~: fixed by D111 (rules keyed on the bridge from the CNI config), reviewed.
2. ~~MED: DNS to upstream resolvers~~: fixed by D111 (the VM gets no DNS; dns4 is for a pulling Ollama only), reviewed.
3. ~~MED: a VM can take 10.89.0.2~~: closed by the D112 mitigation (SCHED-7 check + no extra rights on .2), no
   `--ip-range` (it would most likely block Ollama's static IP). Decided by the user on 2026-12-21.

**Not built:** `host/gmail-auth.py`, which Gate 3 needs. It's on hold until the coordinator says "Gate 1 passed: go".
For now `run-once.sh` only warns when the token is missing.

**For the coordinator / PO:** D103 (run-now during a run queues one request, but the app says "busy"); B's
`request_pending` should use the host rule; `scheduler.json` timestamps carry microseconds; B writes config files 0640.
PO: shared Google IPs/SNI; the VM can reach all of Ollama's API.

## Demo PC checklist (Gate 1)
1. `sudo host/setup-host.sh --fixtures fixtures/demo` twice, with no errors. `nft list table inet mailsentinel` names the
   same bridge as `ip -br link` shows for 10.89.0.1 (D111).
2. `MAIL_SOURCE=fixtures`, then `systemctl start mailvm.service` → a run dir with `DONE`, and `running: false`.
3. Inside the VM, `curl https://example.com` fails.
4. During a run, 5× `host/run-now.sh` → exactly one extra run.
5. Gmail hosts blocked in nft → "run now" gives `GMAIL_UNREACHABLE` in ≤ 10 s with no VM. Stop Ollama → `OLLAMA_DOWN`.
6. Reboot: the table is back before containerd.
