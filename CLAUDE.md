# CLAUDE.md

This repo has two jobs:
1. **Mail Sentinel**: a hackathon demo. A throwaway Kata VM fetches a central Gmail inbox every 10 minutes. A local LLM summarizes each mail in Hebrew and scores its urgency and threat. A Hebrew desktop app warns the operator about important mail and burns each person's mail to DVD, one person and one week per disc.
2. **The team's Claude skills marketplace** (`plugins/`), including the skills used to build Mail Sentinel.

**`docs/PRD.md` is the spec and wins over everything else, including this file and the skills.** Requirements have IDs (IN-, PER-, AN-, IMP-, APP-, BRN-, plus the approved §12 additions IMP-1b, AN-2b, DATA-, PUSH-, AREA-, INC-, STY-, PROF-, VAULT-); cite them in code reviews and commits. The disc format comes from the product owner's `formatExample.md` and is fully specified in PRD §8.1. **Don't guess:** anything the PRD doesn't say is undecided, so ask.

## Architecture
```
systemd timer (minutely tick) + path unit for "run now"; patrol interval ± jitter from Settings (PRD §12.6)
  └─ host/run-once.sh   (lock, 9-min timeout)
       └─ nerdctl run --runtime io.containerd.kata.v2  (ephemeral Kata VM, Python, 2 GB / 2 CPU)
            ├─ Gmail API (gmail.modify, used ONLY to remove UNREAD after analysis)
            ├─ attribution + attachment text extraction + writing-style features (inside the VM only)
            ├─ Ollama container on host (runc, RTX 4060) over restricted net "mailnet"
            └─ writes $DATA/runs/<run-id>/  (run.sqlite, eml/, attachments/, state.json, DONE)
Tauri desktop app (host, Hebrew RTL)          $DATA = /var/lib/mail-sentinel
  ├─ watches $DATA/runs/, ingests finished runs into $DATA/app/app.sqlite
  ├─ Inbox, Important view (banner, notification, repeating sound until handled, incidents), People + Burn + profile, Areas, Rules + Settings
  ├─ writing-pattern baselines + flags (STY), phone push via ntfy.sh (count only), Obsidian vault in $DATA/vault/
  └─ burn: named person → Sun–Sat week → disc label → ISO (MailsFrom<name>.txt + attachments) → DVD → verify
```

## Key decisions (summary; details in the PRD)
- **Important** if any of these is true: threat ≥ 5, urgency ≥ 7, a keyword match, distress ≥ 6, a writing-pattern flag (IMP-1b), or a detected manipulation attempt (INJ, computed in code). **Threat** means danger described in the content, not phishing. Gmail labels are ignored. There's **no classification and no schedules**.
- Output is Hebrew; mail can be in English, Hebrew or Arabic. The model is a 7–8B Q4 on the RTX 4060 (8 GB), chosen by evaluation.
- The operator names every person. Unnamed people can't be burned.
- The disc holds **no .eml files**, only `MailsFrom<name>.txt` (UTF-8 with BOM, CRLF) plus the attachments named `Image|Video|PDF|File<n>From<name>`.
- The first run fetches nothing old; only new mail. Mail is kept forever. There's no dev mode: test on the demo machine (Ubuntu 24.04).

## Repo layout
```
vm/          Python fetcher + analyzer (runs inside Kata). Container image: mailvm
host/        run-once.sh, systemd units, nerdctl network/firewall setup, Ollama container, burn.sh, gmail-auth.py
desktop/     Tauri 2 app (src-tauri/ Rust, src/ React)
fixtures/    generated demo mailboxes (see demo-mail-fixtures skill)
docs/        PRD, ROADMAP (build-day schedule), CONTRACT (frozen interfaces between tracks), TONIGHT (pre-build checklist), DEMO-MAILS (accounts, routing, writer styles, seed and demo texts), GATES (PRD-baseline checks before features), prompts/ (track prompts)
plugins/     skills marketplace: team-skills (ours), superpowers + ui-ux-pro-max (third-party, synced)
scripts/     marketplace tooling, setup-dev.sh (dev-PC setup)
```
`vm/`, `host/` and `desktop/` are created during the build. Already present: the `vm/sty/features.py` stub and `host/bootstrap-demo.sh`. Folder ownership per build track is in `docs/CONTRACT.md` §1.

## Security rules (always)
- Use the Gmail scope `gmail.modify`, and the **only** modifying call allowed is removing the `UNREAD` label after a mail is analyzed (PRD IN-2). Never trash, delete, label, send or draft. Keep the token on the host at mode 0600, mounted read-only into the VM.
- All mail content, including headers, display names, filenames and attachment text, is **untrusted**. Parse attachments only inside the VM, never on the host or in the app. Never execute macros or open attachments in viewers.
- The analysis LLM gets **no tools**, one mail per call and schema-only output. Keyword matches are computed in code and can't be overridden by the LLM.
- The app renders mail as text or sanitized HTML without scripts or remote content, and never opens attachments.
- Never run the app as root. The operator gets burner access through the `cdrom`/`optical` group.
- The operator context (a person's current area and notes, PROF-3) goes to the model in its own trusted block before the nonce-fenced mail. Strip all fence and context markers from mail content.
- The Obsidian vault (`$DATA/vault/`) holds derived data only: never subjects, bodies, attachment names, URLs or display names. Model reasons go only inside fenced code blocks, and the vault has no community plugins (VAULT-2/3).
- The phone push (ntfy.sh) carries a count only, never mail content (PUSH-2).

## Which skill for which part
| Working on | Skill |
|---|---|
| Kata VM, nerdctl, network allowlist, systemd timer | `team-skills:kata-nerdctl` |
| Gmail OAuth, sync, mark-as-read, quota | `team-skills:gmail-api` |
| Original sender, forward chains, send time and week, attachment extraction | `team-skills:mail-forensics` |
| Ollama, model choice, Hebrew prompts, urgency/threat scores, keywords | `team-skills:local-llm-agent` |
| Anything that passes mail text to the model | `team-skills:mail-injection-guard` |
| Disc text format, ISO, DVD burning, verification | `team-skills:optical-burn` |
| Tauri app, Hebrew RTL, IPC, warnings, burn flow | `team-skills:tauri-desktop` |
| Test data, offline demo, eval | `team-skills:demo-mail-fixtures` |
| Visual design of screens | `ui-ux-pro-max` plugin |
| Planning, TDD, debugging workflow | `superpowers` plugin |

## Agents (`.claude/agents/`)
They report findings; none of them edits files or changes the system.
| Agent | When to use |
|---|---|
| `mail-security-reviewer` | Before merging any change in `vm/`, `host/` or `desktop/` |
| `eval-runner` | After changes to prompts, the model, scores, keywords, attribution or parsing |
| `kata-ops` | A VM run failed, no new mail appears, or a run is slow or overlapping (read-only diagnosis) |
| `ui-reviewer` | After building or changing a desktop screen |

## Hooks (`.claude/settings.json`, `.claude/hooks/`)
- **`guard.py` (before tool use):** blocks reading, searching, editing or shell commands that touch secrets: `gmail-token*.json`, `client_secret*.json`, `secrets/`, `.env` (`.env.example` is allowed). It also blocks hand edits to `plugins/superpowers/` and `plugins/ui-ux-pro-max/`. If a legitimate command is blocked because it mentions one of these names, have the user run it with `!`.
- **`check.py` (after edits):** runs these checks after each edit, and skips any whose tool or project isn't there yet:
  - `ruff` and `vm/tests/unit` for `vm/*.py`
  - `tsc --noEmit` for `desktop/src`
  - `cargo check` for `desktop/src-tauri`
  - `scripts/validate.py` for `plugins/`

  A failure is reported to Claude to fix.
- Keep `vm/tests/unit` fast (a few seconds), because it runs after every Python edit. Slow tests go in `vm/tests/eval`.

## Workflow
1. Plan: use the `superpowers:writing-plans` skill to split `docs/PRD.md` into tasks per part.
2. Build the first version on this development machine (Ubuntu 26.04, no GPU or burner). Later fixes happen on branches shared by the team.
3. Write unit tests that run anywhere. Run the real system (Kata, GPU, burner, Gmail) only on the demo machine (Ubuntu 24.04, RTX 4060). There's no dev mode; fixture mode exists only as the demo backup.
4. Before each merge, run `mail-security-reviewer` and `/code-review`. Also run `eval-runner` if analysis changed, and `ui-reviewer` if screens changed.

## Commands
Marketplace:
- New skill: `scripts/new_skill.sh <name>`
- Validate: `python3 scripts/validate.py` (runs in CI) and `claude plugin validate .`
- Sync third-party skills: `scripts/sync_upstream.sh [plugin]`, then review `git diff`. Don't hand-edit `plugins/superpowers/` or `plugins/ui-ux-pro-max/` (except `plugins/ui-ux-pro-max/.claude-plugin/plugin.json`).
- Zip for claude.ai: `scripts/package.sh [plugin]`
- When team skills change, bump `version` in `plugins/team-skills/.claude-plugin/plugin.json`.

Mail Sentinel:
- Demo fixtures: `python3 plugins/team-skills/skills/demo-mail-fixtures/generate.py fixtures/demo`
- Build, run and test commands: added as each part is built.

## Open items
None. Everything is settled in `docs/PRD.md`, including the §12 additions the product owner approved on 2026-12-20. New questions go to the product owner, and the answers go into the PRD.
