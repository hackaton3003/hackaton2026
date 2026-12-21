# Model evaluation (PRD AN-1, track C)

Runs on the **demo PC** (RTX 4060, Ollama) from 13:00. Compares `aya-expanse:8b` (default),
`qwen2.5:7b-instruct-q4_K_M` and `qwen3:8b` (thinking off) on the fixture mailbox. The PO picks the model.

## 1. Fixtures
```
python3 fixtures/generate_demo.py fixtures/demo
```

## 2. One set of fixture-mode runs per model
For each model, set `"model"` in the fixture config (`fixtures/demo/config/settings.json`), then trigger
fixture-mode runs with track A's `host/run-once.sh` (`MAIL_SOURCE=fixtures`) until a run reports
`pending_count = 0`. 81 mails don't fit one 9-minute run, so expect several runs per model (IN-7
carry-over). Note the run folders each model produced.

## 3. Score
```
python3 vm/tests/eval/score.py --json vm/tests/eval/last_results.json \
  aya=$DATA/runs/<r1>,$DATA/runs/<r2> qwen25=$DATA/runs/<r3>,... qwen3=$DATA/runs/<r5>,...
```
List each model's run folders oldest first. The report has one table row per model (precision, recall,
must-pass failures, distress failures, invalid output, language drift, seconds per mail, deterministic
checks), then the failing cases quoted exactly and Hebrew summary samples for a person to judge.
The exit status is non-zero if a deterministic check (person, week, attachment groups, keywords, areas)
isn't 100%.

STY flags are computed in the desktop app, so they're checked in Gate 2, not here.

## Tests
`python3 -m unittest discover -s vm/tests/eval` (fast, no model): the scorer against `run.sqlite` files
built from the frozen DDL in `docs/CONTRACT.md` §4.
