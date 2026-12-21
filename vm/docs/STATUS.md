# Track A flow 1 (pipeline): status

**As of 2026-12-21 ~11:30, branch `track-a-runout` @ 57f5803.** Update this file at the end of each session; replace it, don't append.

## Branch stack (local; only PR #5 pushed)
| Branch | Tip | Contains | PR |
|---|---|---|---|
| `track-a-vm` | e4faa56 | skeleton: packages, stubs, schema, Containerfile | #5 **merged** (origin/main f3356f8) |
| `track-a-forensics` | 83dd4f0 | attribution, htmltext + review fixes | – |
| `track-a-extract` | 2fe077a | attachments, worker + review fixes | – |
| `track-a-fetch` | c0608f8 | Gmail + fixture sources | – |
| `track-a-runout` | 57f5803 | **local merge f656a98 of flow 2** (rules + analyze @ c18ff67), writer, `main.run()`, review fixes + tests | – |

- Each branch is stacked on the one above it. Local `main` is behind `origin/main`: rebase onto `origin/main`, not `main`.
- The flow 2 merge is temporary. Once their PRs land, drop it with `git rebase --rebase-merges origin/main`.
- `track-a-analyze` is now at **670c44d** (review fixes), newer than the c18ff67 merged here. Re-run the tests after the rebase.
- origin/main has the real `vm/sty/features.py` (track D); this stack still has the stub.

## Checks (2026-12-21)
| Check | Result |
|---|---|
| `python3 -m pytest -q` (in `vm/`) | 257 passed, 1 skipped (no `google.oauth2` on the dev PC), 6.3 s |
| `ruff check .` | clean |
| IN-2 grep (GATES Gate 1 A) | nothing found |
| `vm/.venv/bin/python -m pytest` | **fails: no `httpx`.** Use system `python3`, or reinstall `requirements.txt` into the venv |

## Reviews done
- forensics and extract: `/code-review` + `mail-security-reviewer`, with fixes in 83dd4f0 and 2fe077a.
- runout: security findings H2, L1 and L2 plus the TZ warning fixed in 99a3ba9, tests in 57f5803.

## Open items
1. **Attachment count per mail (security L3):** there's no cap (the MIME walk allows 1000 parts; extraction stops after 20 runs). The PRD is silent. **Ask the PO**, and put the answer in the PRD.
2. `/code-review high` on fetch + runout, then `mail-security-reviewer` again.
3. **Re-analysis after an error run:** the host doesn't promote state.json, so mails analyzed before e.g. OLLAMA_DOWN are fetched and analyzed again next run. The app upserts them, but a second warning or a STY baseline counted twice is possible. Check with track B/D, or ask the coordinator.
4. Gate 1 demo-PC items (setup-host.sh twice, a fixture run in Kata with DONE, no egress) depend on `track-a-host-setup`.

## Next steps
1. Push the stacked PRs (forensics, extract, fetch, runout) at 13:00/14:00, rebased on `origin/main`.
2. Post the Gate 1 report (GATES.md "Gate 1: track A") by **15:00**. Use `--exclude-dir=.venv` on the IN-2 grep.
3. After flow 2's PRs merge: rebase away f656a98 and re-run the full suite.
