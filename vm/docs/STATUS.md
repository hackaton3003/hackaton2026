# Track A status (one session does all of track A since 2026-12-21 ~14:30)

**As of 2026-12-21 ~16:30.** Replace this file at the end of each session; don't append.
Worktrees: `~/Desktop/hackathon/hackaton2026` (`track-a-inj-sched8`: PR #12's head 9d8a17f + Gate 1 prep, new PR),
`~/Desktop/hackathon/hackaton2026-flow2` (`track-a-host-run`, PR #25, stacked on #12).

## PR #12 (`track-a-runout` → main): the whole VM pipeline
Held by the coordinator (PR #12 comment, 12:20Z) for 2 HIGH (AN-8), 1 MEDIUM (worker token access), 5 /code-review
items, 4 lows, plus INJ and SCHED-7/8. All done on `track-a-inj-sched8`, origin/main merged in (8fc9e14, not rebased:
the stack has merge commits; PR #12 is the only open track A PR).

| Coordinator item | Fix | Decision |
|---|---|---|
| HIGH 1 hidden alternative / inline text | `forensics/attribution.body_texts()`; rules get every alternative + innermost body | D67, D76 |
| HIGH 2 fake forward hides the note | whole parts in `body_texts` | D67 |
| MED 3 worker reads token / network | seccomp in the worker (`extract/sandbox.py`) | D73, D77 |
| 4 partial attachment text | sent to the model, `content_truncated` | D68 |
| 5 HTML past 1000 open elements | no practical stack cap | D69 → D75 |
| 6 deadline-cut retry → failed | `BudgetExhausted` (read/write timeouts only) | D70, D78 |
| 7 drift rejects Latin names | Latin neutral per field + joint check | D71 |
| 8 `write_minimal` on base64 | `forensics/fallback.py` | D72, D78 |
| low: libmagic in parent; killpg; NPROC | `sniff_all` in the worker; own session; NPROC 0 | D73 |
| low: `_MARKER` strips prose words | fence-position rule | D74 |
| low: unit tests ≥ 10 s | small box for pipeline tests | 08d79c7 |
| INJ-1..4 | `rules/injection.py`, `injection` trigger | D65, D79 |
| SCHED-8 | Gmail/OAuth 5 s/20 s, Ollama 120 s/10 s | D66, D108, D78 |
| SCHED-7 | host side, on `track-a-host-run` 25b761f | D109 (that branch) |

Reviews of this round: `/code-review high` (9) + `mail-security-reviewer` (1 H, 4 M, 5 L) on 41452ef..324471a,
fixed in 9f87388 (D75–D79); the security re-check of 9f87388 (2 M, 5 L) fixed in D80. Both re-check MEDIUMs
(fcntl signal to the parent, INJ missing a field's tail) are closed.

## Checks (system `/usr/bin/python3`, from `vm/`)
- `tests/unit`: 570 passed, 3 skipped, ~5.8 s (D115; it had crept to 9.2 s). ruff clean. IN-2 grep clean.
- `fixtures/demo` regenerated (92 mails, identical files). `test_gate1_all_fixtures`: every `inject-*` mail (12) gets
  an `injection` trigger and no other mail does (INJ-3).
- `host/tests` (flow2 worktree, from the repo root): 126 passed, ~11 s; ruff + `bash -n` clean.

## Open
- Host side is PR #25 (`track-a-host-run`); its status is `vm/docs/STATUS-flow2.md` on that branch (D114 last).
- Final `mail-security-reviewer` (D116): clean at MEDIUM+ on vm/ and host/. LOW 2 (token owner/mode check before
  the mount) waits for `host/gmail-auth.py`. Track C: ingest must refuse symlinks under `runs/`.
- Sandbox is a deny list (D77); an allow list needs each parser's syscalls measured on the demo PC.
- Sniff: one 5 s worker run per mail; a libmagic-slow
  attachment makes its siblings use the signature table.
- Earlier, unchanged: transient Ollama failures → `failed` for good (MED, needs the PO); re-analysis after an error
  run; L6 carried-over ids have no attempt cap; L8 apt packages not version-pinned.
- PO questions: attachment count cap per mail; should a failed analysis be Important; homoglyph folding for
  keywords; shared Google IPs (SNI); VM reach to all of Ollama's API.

## Demo PC checks (Gate 1)
1. Fixtures run in Kata: PDF/DOCX attachment text is `read`. If all are `error`, the guest kernel refused seccomp (D73).
2. setup-host twice, run-once in fixture mode, no egress from the VM; SCHED-7: stop Ollama → `OLLAMA_DOWN` with no VM.
