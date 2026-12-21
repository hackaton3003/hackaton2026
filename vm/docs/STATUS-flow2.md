# Track A flow 2 status (rules, analyze, host/)

**As of 2026-12-21 14:05.** Flow 2's own file: replace it each session, don't append. Flow 1 keeps `STATUS.md`.
Worktree: `~/Desktop/hackathon/hackaton2026-flow2`. Decisions: `DECISIONS.md` D34–D50, plus D100+ for new ones.

## Branches (stacked on origin/main 90a0849; nothing pushed yet)
| Branch | Tip | Contains |
|---|---|---|
| `track-a-rules` | 18b9a4c | normalize, keyword/area match, config loaders + review fixes |
| `track-a-analyze` | 300f718 | prompt, Ollama call, validation + review fixes; **PR #5 fix 7** (OperatorContext caps, clamp before validation) |
| `track-a-host-setup` | 9b3d15a | `setup-host.sh`, `lib/common.sh`, track A docs (flow 1's docs commit is included), D100 |
| `track-a-host-run` | this commit | **2d SCHED:** `lib/patrol.py`, `run-once.sh`, `run-now.sh`, `firewall-up.sh`, systemd units, containerd drop-in, setup-host install step, `host/tests/`, D101–D106 |

All four were rebased onto origin/main today (`git rebase --update-refs --onto origin/main e4faa56`). PR order: rules → analyze → host-setup → host-run.

## Checks (system `/usr/bin/python3`; the `python3` on PATH is a venv without httpx)
| What | Result |
|---|---|
| `vm/`: pytest, ruff | 209 passed in 0.5 s, clean |
| `host/tests` (from the repo root) | 90 passed in 4.8 s; `ruff check host/` clean |
| `bash -n host/*.sh`, `systemd-analyze verify` on the units | ok (no shellcheck on this PC) |
| IN-2 grep (`vm/`) | one hit: `sys.path.insert(` in track D's `tests/unit/test_sty_features.py`. It's a list insert, not Gmail, but the gate says "finds nothing". Narrow the pattern or ask D to change the line. |

## Reviews of this session
| What | Review | State |
|---|---|---|
| PR #5 fix 7 (300f718) | security: verified OK | done |
| SCHED 2d (0e69539..0da1e45) | `/code-review high`: 5 findings | 4 fixed in 0da1e45; 1 by design, see D103 |
| SCHED 2d | `mail-security-reviewer`: 0 HIGH, 1 MED, 11 LOW | MED + L1–L10 fixed in 0da1e45; L11 (path-unit trigger limit) documented in the unit |

The lock-file MED, the `DATA` mismatch and the timeout/promote race were each found by both reviews. A re-review of 0da1e45 hasn't been run yet.

## Open items
**For the coordinator / PO:**
1. **D103:** while a run is active, `run-now.sh` queues one request, as the GATES item expects ("5 calls during a run → exactly one extra run"), but the app refuses with "busy". PRD SCHED-4 can be read either way. Confirm, or the app and host should agree.
2. The app compares `requested_at > last_started_at`. The host also requires `> last_request_at` and ignores times more than 5 min in the future. B should use the same rule for `request_pending`, or a future timestamp shows "pending" forever.
3. Timestamps in `scheduler.json` carry microseconds (`2026-12-21T14:00:00.123456+02:00`). They're valid ISO-8601; B's parser must accept fractions.
4. B should write the config files 0640 (setgid `config/` gives the group, but not the read bit). Without that, the VM (service uid) can't read them.

**Still open from earlier reviews (not part of this task):**
- analyze 75b6584: **HIGH** quadratic `clean_mail_text` (until-stable loop + NFKC expansion after the cap); MED: the whole prompt isn't budgeted against `num_ctx`; LOW: the `[...]` cut token, some marker variants survive.
- host-setup: MED IPv6/spoofed sources not filtered, DNS to upstream resolvers (exfiltration tunnel), a VM can take `10.89.0.2` (use `--ip-range`). The PO items (shared Google IPs/SNI, the VM can reach all of Ollama's API) and the nits are unchanged.
- Done in this session: the 2c HIGH (no table after a reboot; run-once now fails closed, plus the boot firewall unit), "setup-host doesn't take run-once's flock", and "grep -q under pipefail" (nft_table_ok uses here-strings).

**Not yet built:** `host/gmail-auth.py` (part of 2d in the plan). `run-once.sh` only warns when the token is missing.

## Demo PC checklist (Gate 1 items that need the real host)
1. `sudo host/setup-host.sh --fixtures fixtures/demo` twice, with no errors. Check `systemctl status mailsentinel-firewall` and `nft list table inet mailsentinel`.
2. `echo MAIL_SOURCE=fixtures | sudo tee /etc/default/mail-sentinel`, then `sudo systemctl start mailvm.service`. Expect a run dir with `DONE`, and `scheduler.json` with `running: false`.
3. Inside the VM, `curl https://example.com` fails (fixture mode empties google4/dns4).
4. `sudo host/setup-host.sh --enable`. During a run, call `host/run-now.sh` 5 times. Expect exactly one extra run, ≥ 60 s after the first ends (`journalctl -u mailvm.service`).
5. Reboot. The table is back before containerd, and Ollama is up.
