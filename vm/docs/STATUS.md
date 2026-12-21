# Track A status (flow 1 pipeline + flow 2 rules/analyze/host)

**As of 2026-12-21 ~12:00.** Update this file at the end of each session; replace it, don't append.
Worktrees: flow 1 = `~/Desktop/hackathon/hackaton2026` (`track-a-runout`), flow 2 = `~/Desktop/hackathon/hackaton2026-flow2` (`track-a-host-setup`).

## Branches (all stacked on e4faa56 = PR #5, **merged** as origin/main f3356f8; only PR #5 pushed)
| Flow | Branch | Tip | Base | Contains |
|---|---|---|---|---|
| 1 | `track-a-forensics` | 83dd4f0 | e4faa56 | attribution, htmltext + review fixes |
| 1 | `track-a-extract` | 2fe077a | forensics | attachments, worker + review fixes |
| 1 | `track-a-fetch` | c0608f8 | extract | Gmail + fixture sources |
| 1 | `track-a-runout` | 57f5803 + docs | fetch | **local merge f656a98 of flow 2 @ c18ff67**, writer, `main.run()`, review fixes + tests |
| 2 | `track-a-rules` | 7df660b | e4faa56 | normalize, match, config loaders + review fixes |
| 2 | `track-a-analyze` | 670c44d | rules | prompt, Ollama call, validation + review fixes (`deadline`, `BudgetExhausted`) |
| 2 | `track-a-host-setup` | 9e0f7b5 | analyze | `host/setup-host.sh`, `host/lib/common.sh` |
| 2 | `track-a-host-run` | – | – | **not started:** run-once, systemd, run-now, gmail-auth |

- Local `main` is behind: rebase onto `origin/main`. origin/main also has the real `vm/sty/features.py` (track D).
- **runout lacks 670c44d and 9e0f7b5.** Catch up either now (`git merge track-a-analyze`) or later (`git rebase --rebase-merges origin/main` once the rules and analyze PRs land, dropping f656a98). Either way `main.py` needs the changes in item 1 below.

## Checks (2026-12-21, system `python3` from `vm/`)
| Branch | pytest | ruff | Other |
|---|---|---|---|
| `track-a-runout` @ 57f5803 | 257 passed, 1 skipped (no `google.oauth2`), 6.3 s | clean | IN-2 grep: nothing |
| `track-a-host-setup` @ 9e0f7b5 | 152 passed, 0.47 s (flow 2's own: 149) | clean | `bash -n` ok on host scripts; nft ruleset `nft -c` in a netns (flow 2's run) |

`vm/.venv` has no `httpx`, so the suite can't run from it. Nothing has run on the demo PC yet.

## Reviews
| What | Reviews | State |
|---|---|---|
| forensics, extract | `/code-review` + security | fixed (83dd4f0, 2fe077a) |
| runout | security H2, L1, L2 + TZ | fixed 99a3ba9, tests 57f5803; `/code-review high` still to do |
| rules (2a) | `/code-review medium` (4), security (1 M + 2 L) | fixed (c31aacc, 7df660b) |
| analyze c18ff67 (2b) | `/code-review high` (6), security (2 H, 2 M, 2 L) | fixed in 670c44d |
| analyze 670c44d (2b re-review) | security: 1 H, 2 M, 3 L | **open**, see below |
| host-setup 9e0f7b5 (2c) | `/code-review high` (2 + 8 nits), security (1 H, 4 M, 3 L) | **open**, see below |

## Open items
**Integration (flow 1 `main.py` vs analyze @ 670c44d):**
1. Pass `deadline` (e.g. `t0 + 480`) and catch `BudgetExhausted` → `pending_analysis`. Today `main.py` imports only `AnalysisFailed` and `OllamaUnavailable`. An uncaught `BudgetExhausted` would fall into the poison-mail handler and store the mail as `failed`.
2. **Transient failures (MED):** read timeout or 5xx → `AnalysisFailed` → `failed` → `seen_ids`, never fetched again. A model-load failure would fail every mail for good. Decide between a transient pending state with an attempt count, or `OLLAMA_DOWN` after 2 such failures in a row. Needs both flows and the PO.
3. `run()` calls `create_db(OUT)` before its `try`: if that fails, there's no run_info and no DONE (from the 2a review).
4. Re-analysis after an error run: state.json isn't promoted, so mails analyzed before e.g. `OLLAMA_DOWN` are analyzed again next run, with a possible second warning or a STY baseline counted twice. Check with B/D.
5. Gmail discovery: `build()` passes no discovery URL, so the library should use its bundled static discovery (www.googleapis.com isn't allowlisted). Make it explicit with `static_discovery=True`, and confirm on the demo PC.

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
| now–13:00 (commit, no push) | `/code-review high` on fetch + runout, then security; integration items 1, 3, 5 | fix the 2b HIGH + LOWs; rebase host-setup; fix the 2c HIGH + non-PO MEDs; start 2d `track-a-host-run` |
| 13:00 | human review | human review |
| 13:00–15:00 | rebase on `origin/main`, push forensics → extract → fetch → runout | push rules → analyze → host-setup → host-run, each after `/code-review` + security |
| **15:00** | Gate 1 report (GATES.md track A) | |
| 16:00–17:00 | integration on the demo PC | |

**Gate 1 (track A):**
| Item | State |
|---|---|
| ruff + pytest < 10 s | done |
| pipeline over all fixtures | done (`test_gate1_all_fixtures`) |
| IN-4/404/IN-7/IN-9/IN-8 tests | done |
| IN-2 grep | done (use `--exclude-dir=.venv`) |
| prompt-builder tests | done |
| keyword hits 100% | done (`test_fixture_keyword_hits_match_expected`) |
| extraction limits | done |
| demo PC: setup-host twice, fixtures run-once in Kata, no egress | needs 2d |
| `mail-security-reviewer` clean | **not yet** (open items above) |
