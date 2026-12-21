# Track prompts: how to use them

At **09:50** on Monday 2026-12-21:
1. On each PC, `cd hackaton2026 && git pull` and run `scripts/setup-dev.sh` (it should be all ✓).
2. Start Claude Code in **auto mode** in the repo root.
3. Paste the whole contents of your track's file as the first message:

| PC | File | Branch |
|---|---|---|
| 1 | `track-A.md` (VM + host) | `track-a-vm` |
| 2 | `track-B.md` (desktop core + PUSH) | `track-b-desktop` |
| 3 | `track-C.md` (burn + fixtures + eval + INC) | `track-c-burn` |
| Coordinator PC | `track-D.md` (STY + vault + AREA), in `~/Desktop/hackaton2026` | `track-d-sty` |
| Coordinator PC, second session | `coordinator.md`, in `~/Desktop/hackaton2026-coord` | works on `main` |

## Rules for all tracks
- `docs/PRD.md` (with §12) is the spec. `docs/CONTRACT.md` is frozen; only the coordinator changes it.
- **Edit only the folders you own** (CONTRACT §1).
- **Questions go to the coordinator**, through the coder or `SendMessage` if the sessions can see each other. Don't guess.
- **Checkpoints:** skeleton PR at 11:00 (B's at 10:45), then a push about every hour, at 14:00, 15:00 and 16:00.
  - Before each push, run `/code-review`, plus `mail-security-reviewer` if you touched `vm/`, `host/` or `desktop/`.
  - Open a PR with `gh pr create --base main`.
  - Rebase on `main` when the coordinator asks.
- **Merges** go in the order A → B → C → D.
- **Break queue (11:30–13:00):** keep working, but commit locally and **don't push**. A person reviews it at 13:00.
- **Gate 1** (`docs/GATES.md`): when your core is done, and by 15:00 at the latest, stop, post the Gate 1 report and wait for the coordinator's go before your extra feature.
- **Freeze at 18:30.**
