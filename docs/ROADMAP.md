# Mail Sentinel: Roadmap

Status: final for build day, **Monday 2026-12-21**, approved by the PO on 2026-12-20.
- `docs/PRD.md` is the spec, including the approved §12.
- `docs/CONTRACT.md` fixes every interface between tracks.
- `docs/prompts/` holds the four track prompts.
- `docs/GATES.md` holds the checks that prove the PRD baseline works before features are added.
- `docs/TONIGHT.md` lists what must happen before 09:30.

**Headline feature:** the writing-pattern and distress agent (PRD §12.4), built from kickoff.

## Team and machines
| Machine | Who / what |
|---|---|
| Coordinator PC | Track **D** (STY + vault, then AREA) **and the coordinator**: two Claude sessions in two checkouts (`hackaton2026` on `track-d-sty`, `hackaton2026-coord` on `main`). The coordinator merges, keeps the contract and answers the other tracks' questions. |
| PC 1 | Track **A** (VM + host) |
| PC 2 | Track **B** (desktop core), then **PUSH** |
| PC 3 | Track **C** (burn, fixtures, eval), then **INC** |
| Demo PC | Ubuntu 24.04, RTX 4060, DVD burner, **Claude Code installed** (for the `kata-ops` agent and fixes on the spot). Set up tonight with `host/bootstrap-demo.sh`; used for integration from 16:00 |

- **Each PC has its own Claude account**, so the sessions don't share usage limits.
- **Kata only:** there's no runc fallback. If Kata fails on the demo PC, the PO decides on the spot whether to pivot, and the PRD gets updated.

All four track sessions run Claude Code in **auto mode**:
- Each commits on its own branch (`track-a-vm`, `track-b-desktop`, `track-c-burn`, `track-d-sty`) and pushes only at checkpoints.
- None of them pushes to `main`.
- The coordinator **merges when everything is green**: the hook checks plus `mail-security-reviewer` and `/code-review` all come back clean. It then posts a summary to the PO. Anything flagged waits for the PO.

## Who builds what
| Track | Core work (PRD IDs) | Extra feature once the core passes |
|---|---|---|
| **A: VM + host** | IN-1..9, PER-1/2, AN-1..7 + AN-2b distress, IMP-2/3, PROF-3 operator context in the prompt, the run contract, `host/` setup (service user, mailnet, nftables allowlist, timer, `run-once.sh`, `gmail-auth.py`) | AREA-2 `match_areas()` in the VM |
| **B: Desktop core** | Skeleton with every command and UI slot (by 10:45), ingest (APP-5), Inbox and detail (APP-1), Important + banner, notification, sound (IMP-4..7, APP-2), people naming (PER-3/4), profile form (PROF-1/2), Rules + Settings (APP-4), writing the config files | **PUSH-1..4** (ntfy.sh, content-free) |
| **C: Burn, fixtures, eval** | Disc plan, disc text and names (§8.1), `host/burn.sh` (BRN-1..9), People + Burn flow (APP-3), fixtures for 5 workers with history + STY and injection cases, model eval (AN-1) | **INC-1..3** incident cards |
| **D: STY + vault** | `vm/sty/` features (STY-1), baselines and flags in the app plus the IMP-1b style trigger (STY-3/4), `<StyleTag>` and `<PersonStylePanel>`, Obsidian vault (VAULT-1..4) | **AREA-1..4** (+ AREA-2b profile fallback): area editor, areas view |

## Schedule (Monday 2026-12-21)
| Time | What |
|---|---|
| 09:30–09:50 | On each PC: `git clone` or `git pull`, then `scripts/setup-dev.sh`. On the demo PC: `host/bootstrap-demo.sh` (should already be ✓ from tonight). |
| **09:50** | **Go**: paste `docs/prompts/track-X.md` into Claude Code on each PC. The coordinator session starts on PC 1 with `docs/prompts/coordinator.md`. |
| 10:45 | **B's skeleton PR** is merged right away. C and D then start their desktop modules on top of it (until then they work in `vm/`, `host/` and `fixtures/`). |
| 11:00–11:30 | Skeleton PRs from A, C and D. They're merged in the order A → B → C → D, then everyone rebases. |
| 11:30–13:00 | Break. Sessions work through their **break queue** (unit-tested work, committed but not pushed). |
| 13:00 | People review what the break queue produced, then push. |
| 13:00–16:00 | Build. Merges at 14:00, 15:00 and 16:00. Model eval runs on the demo PC (C). |
| by 15:00 | **Gate 1 per track** (`docs/GATES.md`): each track proves its PRD baseline and waits for the coordinator's go before its extra feature. No pass by 15:00 means no extra feature. |
| **16:00 checkpoint** | A track whose core isn't merged stops its extra feature and helps. |
| 16:00–17:00 | **Gate 2**: the whole system on the demo PC in **fixture mode**, running the PRD demo steps, plus the STY flags from fixture history. If it fails, every track stops its extra feature and fixes the PRD flow. |
| **17:00** | **First live Gmail run**. It only records the history ID (IN-4). |
| 17:05–17:45 | **Seeding**: each of the 5 workers (2002–6006) sends the **6 seed mails** in `docs/DEMO-MAILS.md`, by the routing given there (central inbox = **1001**). Runs are triggered by hand, and IN-7 carries over the extra mail. The operator names every person, sets their current area and notes, and enters the areas and keywords. |
| 17:45–18:30 | **Gate 3**: live: a real DVD burned, verified and opened on Windows, plus one live rehearsal. Finish the extra features. |
| **18:30** | **Freeze.** `mail-security-reviewer` on everything, `eval-runner`, `ui-reviewer`, then the checklist below. |
| 19:00–19:30 | Two rehearsals, one of them in fixture mode. |
| **19:45** | **Demo.** |

## Demo script (19:45)
The exact texts and routing are in `docs/DEMO-MAILS.md`.
1. **Distressed worker:** a seeded worker who normally writes calm, long mails sends a short, rushed, fearful one. Banner, sound and the phone push fire, with the tags "distress 8/10" and "writing pattern change" and their signals.
2. **Someone else writing as a worker:** a mail from a worker's address in a clearly different style or language. "Writing pattern change" fires, with the signals listed.
3. **Normal mail stays quiet:** a typical mail from a seeded worker raises no flag.
4. **Incident:** threat mails from 2 workers about the same area. An incident card appears, and the area's level rises.
5. **PRD flow:** mark handled, name the sender, pick the week, burn and verify the DVD, open it on Windows.

Backup: the same script in fixture mode (`MAIL_SOURCE=fixtures`). Its fixtures include seeded history, so steps 1–4 work offline too.

## Models
| Purpose | Model | Notes |
|---|---|---|
| All analysis: Hebrew summary, urgency, threat, distress (one call per mail) | **Default `aya-expanse:8b`**. It was the only clean, correct Hebrew in the 2026-12-20 smoke test: qwen2.5 mixed in other languages, and qwen3 used a wrong word. The 13:00–16:00 eval confirms it against `qwen2.5:7b-instruct-q4_K_M` and `qwen3:8b` (thinking off), and the PO picks. | Pulled tonight by `host/bootstrap-demo.sh`, about 15 GB. Fits the 4060 with `num_ctx` 8192. |
| Hebrew-quality reference (optional) | DictaLM 2.0 instruct GGUF | Pulled only with `PULL_DICTALM=1` |
| Writing features, keyword and area matching, incidents, attribution, burning | none, plain code | — |
| Building the system | Claude Code on each PC (default model) plus the repo's agents | Nothing to download |

There's no OCR, video, speech or embedding model (PRD non-goals).

## Checklist before the demo (PRD §11 plus these)
- [ ] All PRD §11 items.
- [ ] Each of the 5 workers has at least 5 analyzed seed mails, and `<PersonStylePanel>` shows a baseline.
- [ ] Each worker is named and has a current area and notes. Areas and keywords are entered.
- [ ] The ntfy app on the demo phone is subscribed to the topic, and the test push arrived.
- [ ] The vault is generated, with no community plugins (not shown in the demo).
- [ ] Fixture backup rehearsed, including the STY flags.

## After the hackathon
- **AREA v2:** the model extracts place names, which catches places that have no alias. Add an offline map (bundled GeoJSON, no online tiles or geocoding).
- **INC v2:** a combined Hebrew incident brief, produced by the model inside the VM under §6.1.
- **STY v2:** reply-latency and thread features, and operator feedback on flags ("normal for this person").
