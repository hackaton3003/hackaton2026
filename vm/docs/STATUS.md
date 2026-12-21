# Track A status (flow 1 pipeline + flow 2 rules/analyze/host)

**As of 2026-12-21 ~14:20.** Update this file at the end of each session; replace it, don't append.
Worktrees: flow 1 = `~/Desktop/hackathon/hackaton2026` (`track-a-runout`), flow 2 = `~/Desktop/hackathon/hackaton2026-flow2` (`track-a-host-setup`).

## PRs (flow 1, pushed ~14:20; stacked, merge in order)
| PR | Branch @ tip | Base |
|---|---|---|
| #9 forensics | `track-a-forensics` @ 5644c6e | main |
| #10 extract | `track-a-extract` @ 789c79d | forensics |
| #11 fetch | `track-a-fetch` @ e08160f | extract |
| #12 runout | `track-a-runout` (rebuilt: fetch + merge of flow 2's `track-a-analyze` @ 300f718 + runout commits; old tips in `backup/track-a-*-pre-push`) | fetch |
#12 shows flow 2's rules/analyze commits until their PRs merge first.

## New since main 92b063e (PO decisions 2b6fadf, bfea248), not built yet
- **INJ-1..4 (PRD §12.7):** `vm/rules/injection.py` `detect_injection()` (flow 2) and a fifth trigger `injection` (keyword = family id, score NULL) in `runout/writer.triggers()`; add `'injection'` to the `mail_trigger` CHECK in `runout/schema.py` **and** CONTRACT §4 in the same PR (flow 1).
- **SCHED-7:** reachability check in `run-once.sh` before any VM, `last_attempt_at`, `last_check` (flow 2).
- **SCHED-8:** in-VM timeouts: Gmail/OAuth requests ≤ 20 s with a 5 s connect timeout, each Ollama call ≤ 120 s (90 s today); a network failure ends the run with `GMAIL_UNREACHABLE` (fetch, flow 1) or `OLLAMA_DOWN`.

## Coordinator request (2026-12-21 ~13:30, blocks A's Gate 1)
PR #5 review fixes 1–7 + the SCHED host side (PRD §12.6, CONTRACT §3.1). **Split:** flow 1 does fixes 1–6 (done, below); flow 2 does fix 7 (`llm.py` caps + clamp before validation) and SCHED (part 2d `track-a-host-run`).
| Fix | Commit on `track-a-runout` | Decision |
|---|---|---|
| 1 run_info + DONE on every path; leftover run.sqlite | 2739f39 (earlier), f5231ea | D53 |
| 2 strict `MAIL_SOURCE` | f5231ea | D52 |
| 3 tzdata + TZ check at build | 540b7ac | D55 |
| 4 pypdf ≥ 6.21.4 (locked 7.4.2), defusedxml, hash lock | 540b7ac | D55 |
| 5 base pinned by digest, ignore file | 540b7ac, renamed to `.dockerignore` later | D55, D62 |
| 6 `foreign_keys=ON`, id rule `^[A-Za-z0-9_-]{1,64}$` | f5231ea | D54 |
| 7 operator-context caps, clamp before validation | flow 2: `track-a-analyze` 300f718 | D100 |
| SCHED host side | flow 2: `track-a-host-run` 0e69539 (`host/lib/patrol.py` + tests), 7e9b2f6 (run-once, run-now, systemd, firewall unit) | – |

## Branches (old stack on e4faa56 = PR #5, **merged** as origin/main f3356f8; only PR #5 pushed)
| Flow | Branch | Tip | Base | Contains |
|---|---|---|---|---|
| 1 | `track-a-forensics` | 83dd4f0 | e4faa56 | attribution, htmltext + review fixes |
| 1 | `track-a-extract` | 2fe077a | forensics | attachments, worker + review fixes |
| 1 | `track-a-fetch` | c0608f8 | extract | Gmail + fixture sources |
| 1 | `track-a-runout` | 540b7ac | **origin/main f70c9da** (rebased ~13:40, `--rebase-merges`; backup `backup/track-a-runout-pre-rebase`) | forensics → extract → fetch → runout + flow 2 rules/analyze (same code as their rebased `track-a-analyze` 75b6584), PR #5 fixes 1–6 |
| 2 | `track-a-rules` | 7df660b | e4faa56 | normalize, match, config loaders + review fixes |
| 2 | `track-a-analyze` | 670c44d | rules | prompt, Ollama call, validation + review fixes (`deadline`, `BudgetExhausted`) |
| 2 | `track-a-host-setup` | 9e0f7b5 | analyze | `host/setup-host.sh`, `host/lib/common.sh` |
| 2 | `track-a-host-run` | – | – | **not started:** run-once, systemd, run-now, gmail-auth |

- `track-a-runout` is on origin/main and has the real `vm/sty/features.py` (track D). The forensics/extract/fetch branches are still on e4faa56; runout contains them. Flow 2 rebased its own branches at 13:43 (rules 18b9a4c, analyze 75b6584, host-setup c7d2ba7). When their PRs land, rebase again and git drops the duplicate patches.

## Checks (2026-12-21, system `python3` from `vm/`)
| Branch | pytest | ruff | Other |
|---|---|---|---|
| `track-a-runout` @ 540b7ac | 359 passed (incl. track D's 54 STY tests), 1 skipped (no `google.oauth2`), 8.0 s | clean | IN-2 grep: **one false positive**, `tests/unit/test_sty_features.py:11` `sys.path.insert(` (track D's file, on main): tell the coordinator, the grep should exclude it |
| `track-a-host-setup` @ 9e0f7b5 | 152 passed, 0.47 s (flow 2's own: 149) | clean | `bash -n` ok on host scripts; nft ruleset `nft -c` in a netns (flow 2's run) |

`vm/.venv` has no `httpx`, so the suite can't run from it. Nothing has run on the demo PC yet.

## Reviews
| What | Reviews | State |
|---|---|---|
| forensics, extract | `/code-review` + security | fixed (83dd4f0, 2fe077a) |
| runout | security H2, L1, L2 + TZ | fixed 99a3ba9, tests 57f5803; `/code-review high` still to do |
| runout + fetch + image @ 656e0a2 (after rebase) | `/code-review high` (8 + 1 nit), security (1 H, 1 M, 6 L) | code review all fixed (D56–D62); security H1, L3, L4, L5 fixed (same commit); M2 fixed (D63); **open:** L6, L7, L8 below |
| rules (2a) | `/code-review medium` (4), security (1 M + 2 L) | fixed (c31aacc, 7df660b) |
| analyze c18ff67 (2b) | `/code-review high` (6), security (2 H, 2 M, 2 L) | fixed in 670c44d |
| analyze 670c44d (2b re-review) | security: 1 H, 2 M, 3 L | **open**, see below |
| host-setup 9e0f7b5 (2c) | `/code-review high` (2 + 8 nits), security (1 H, 4 M, 3 L) | **open**, see below |

## Open items
**Integration (flow 1 `main.py` vs analyze @ 670c44d):**
1. ~~Pass `deadline`, catch `BudgetExhausted`~~ done (2739f39).
2. **Transient failures (MED):** read timeout or 5xx → `AnalysisFailed` → `failed` → `seen_ids`, never fetched again. A model-load failure would fail every mail for good. Decide between a transient pending state with an attempt count, or `OLLAMA_DOWN` after 2 such failures in a row. Needs both flows and the PO.
3. ~~`create_db` before the `try`~~ done (2739f39, D53).
4. Re-analysis after an error run: state.json isn't promoted, so mails analyzed before e.g. `OLLAMA_DOWN` are analyzed again next run, with a possible second warning or a STY baseline counted twice. Check with B/D.
5. Gmail discovery: `static_discovery=True` done (80e9521); confirm on the demo PC.

**Flow 1, security review of 656e0a2 (open):**
- ~~**MED M2:**~~ **fixed (D63)**; residual: no per-run extraction budget. Was: slow attachments can make every run hit `TIMEOUT` (`collect()` up to ~80 s per mail, runs until 510 s, host kills at 540 s), so state.json never advances. Fix: pass a run deadline into `collect()`/worker timeouts, start a mail only if worst-case extraction fits, plus a per-run extraction budget. Longer term: ask the coordinator whether a TIMEOUT run may promote progress (CONTRACT §2).
- LOW L6: carried-over ids have no attempt cap (a 5xx id costs ~17 s of retries every run), `pending_ids` is uncapped, and `merged_state` builds sets per element (quadratic after a flood).
- LOW L7: the extraction worker runs as the uid that writes `/out`; `RLIMIT_FSIZE=0` doesn't stop creating an empty `/out/DONE`. Fix: no write access to `/out` for the worker (Landlock, seccomp, or another uid). libmagic `from_buffer` runs in the main process without limits.
- LOW L8: apt `libmagic1`/`tzdata` aren't version-pinned; the lock command installs `pip-tools` unpinned.

**Flow 2, analyze 670c44d re-review:**
- **HIGH:** cleaning is still quadratic: the until-stable loop removes one nesting level per pass, and NFKC expands U+FDFA 18× after the char cap (25 s at depth 900). Fix: one pass that replaces each match with a placeholder like `[x]`; NFKC + translate per part, then cap, then strip markers.
- MED: the whole prompt isn't budgeted (metadata + context sit outside the 6000 bytes; worst case ~13.3 KB + 1200 predicted tokens vs 8192). Fix: content budget = num_ctx − num_predict − system − ctx − meta − margin; cap names in bytes.
- LOW: the cut token `\n[...]\n` lets a marker re-join across the cut (use `[cut]`, or clean again after the cut). Some markers survive (a combining mark inside the word, Cyrillic look-alikes, precomposed accents, `‹›` runs).

**Flow 2, host-setup 9e0f7b5:**
- **HIGH:** the nft table isn't persisted; after a reboot mailnet **fails open**, and `nft_refresh_sets` returns 1 for "table missing" the same as for "offline". Fix: a `mailsentinel-firewall.service` oneshot before containerd/mailvm, and run-once fails closed.
- MED: IPv6 and spoofed sources aren't filtered (key on the bridge iifname, drop ipv6, drop `saddr != SUBNET`). DNS to upstream resolvers is an exfiltration tunnel (allow DNS only to `OLLAMA_IP`). A VM can take `10.89.0.2` (`--ip-range 10.89.0.128/25`).
- MED, PO decision: shared Google front-end IPs allow SNI exfiltration (SNI proxy or accept the risk); the VM reaches all of Ollama's API, e.g. `/api/create` (a `/api/chat`-only proxy or a digest check).
- Nits: Ollama egress through the subnet accept rules; setup-host doesn't take run-once's flock; Ollama's `--dns` is fixed at creation; setgid `config/` doesn't make files group-readable (default ACL, or B writes 0640); a stale bootstrap can revert perms to 0755; `grep -q` under pipefail; no br_netfilter; a host-local upstream DNS is dropped; `resolve4` accepts private IPs; chown/chmod follow symlinks; `app/`, `vault/` should be 0700.

**Questions for the product owner:**
1. Attachment count cap per mail (security L3): the PRD is silent.
2. Should a mail whose analysis failed count as Important, or at least show in the Important view?
3. Should keyword matching fold homoglyphs?
4. Accept the shared Google IP risk, or build an SNI proxy?
5. Accept that the VM can reach all of Ollama's API, or add a `/api/chat`-only proxy or a model digest check?

## Next steps
| When | Flow 1 | Flow 2 |
|---|---|---|
| ✓ by 13:55 | integration items 1, 3, 5; PR #5 fixes 1–6; rebase on origin/main | – |
| 13:55–15:00 | `/code-review high` + `mail-security-reviewer` on runout (fixes included), then push forensics → extract → fetch → runout | fix 7 + SCHED (`track-a-host-run`); push rules → analyze → host-setup → host-run, each after `/code-review` + security |
| **15:00** | Gate 1 report (GATES.md track A) | |
| 16:00–17:00 | integration on the demo PC | |

**Gate 1 (track A):**
| Item | State |
|---|---|
| ruff + pytest < 10 s | done: 382 unit tests in 6.0 s; 10 slow tests moved to `tests/eval/` (3.8 s) on 2026-12-21 14:40 |
| pipeline over all fixtures | done (`test_gate1_all_fixtures`) |
| IN-4/404/IN-7/IN-9/IN-8 tests | done |
| IN-2 grep | done (use `--exclude-dir=.venv`) |
| prompt-builder tests | done |
| keyword hits 100% | done (`test_fixture_keyword_hits_match_expected`) |
| extraction limits | done |
| demo PC: setup-host twice, fixtures run-once in Kata, no egress | needs 2d |
| `mail-security-reviewer` clean | **not yet** (open items above) |
