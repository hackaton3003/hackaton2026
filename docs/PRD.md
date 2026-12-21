# Mail Sentinel: Product Requirements

Status: agreed with the product owner on 2026-12-17. This is the single source of truth: if code, skills or CLAUDE.md disagree with it, this document wins. **Anything not written here is undecided, so ask instead of assuming.**

## 1. Goal
Several accounts forward mail into one central Gmail inbox. Every 10 minutes, Mail Sentinel fetches new mail inside a throwaway Kata VM. A local AI model then summarizes each mail in Hebrew and scores how urgent it is and whether it describes a threat. The operator is warned about important mail in a Hebrew desktop app, and can burn each sender's mail to DVD, one person and one week per disc.

### Demo (hackathon)
On the demo machine, the team sends test mails to the forwarding accounts live. Within one cycle (at most 10 minutes; the timer can be triggered by hand), the mails appear in the app with Hebrew summaries:
1. A mail describing a danger triggers the warning banner, the notification and the repeating sound.
2. The operator marks it handled.
3. The operator names the sender, picks a week, and burns and verifies a DVD.
4. The disc is opened on a Windows PC.

If the network fails, the same flow runs on the generated test mails (fixture mode).

### Non-goals
- No sending schedules, time windows or frequency checks.
- No classification or categories.
- No cyber-threat scoring for the operator (phishing, malware). Protection against hostile mail still exists, but only inside the system (§6.1).
- No login, no multi-user setup and no remote access.
- No dev mode. Everything is tested on the demo machine.
- No OCR or video analysis.
- No backfill of mail that existed before the first run.
- No interface languages other than Hebrew.

## 2. Environment
| ID | Requirement |
|---|---|
| ENV-1 | One machine runs everything: **Ubuntu 24.04**, **NVIDIA RTX 4060 (8 GB)**, DVD±R burner, KVM. |
| ENV-2 | Code is written on a development machine (Ubuntu 26.04, no GPU or burner) and tested only on the demo machine. |
| ENV-3 | Kata Containers runs through **containerd + nerdctl** (runtime `io.containerd.kata.v2`). |
| ENV-4 | All data lives under **`/var/lib/mail-sentinel`** (`$DATA`), owned by a dedicated service user; the operator's account can read it and write the app's own files. |
| ENV-5 | Ollama runs in a runc container on the host with the GPU, reachable from the VM only over the `mailnet` network. |

## 3. Mail intake
| ID | Requirement |
|---|---|
| IN-1 | Read the single central Gmail inbox through the **Gmail API** with an OAuth Desktop-app client, using the **`gmail.modify` scope**. |
| IN-2 | `gmail.modify` is used **only** to remove the `UNREAD` label from a mail once it has been fetched **and** analyzed. No other modifying call (trash, delete, labels, send, drafts) may exist in the code. |
| IN-3 | A systemd timer starts one run **every 10 minutes**. Each run is a **new Kata VM**, which is destroyed afterwards. Runs never overlap (lock), and a run is stopped after **9 minutes**. The VM gets **2 GB RAM and 2 CPUs**. |
| IN-4 | The **first run records Gmail's current history ID and fetches nothing**; only mail that arrives afterwards is processed. Later runs use `history.list` incrementally. If the history ID is too old (404), the run fetches inbox mail newer than the last processed mail's time and skips ids it has already seen. |
| IN-5 | New mail is detected through the history API, not the UNREAD state, so mail opened in Gmail on the web isn't missed. |
| IN-6 | Each mail is stored as its original raw bytes (`.eml`) plus its attachments, **forever** (no automatic deletion). |
| IN-7 | If more mail arrives than one run can analyze, it's analyzed **newest first**. The rest stays `pending_analysis` (visible in the app, still UNREAD in Gmail) and is analyzed in the next run. |
| IN-8 | **Fixture mode** (`MAIL_SOURCE=fixtures`) reads generated `.eml` files instead of Gmail, never calls Gmail and never marks anything read. It's used only as the demo backup. |
| IN-9 | The OAuth app runs in Testing status, so the refresh token expires after **7 days**. When that happens, the run fails with a clear "re-authorize Gmail" error, which the app shows. |

## 4. Person (sender identity)
| ID | Requirement |
|---|---|
| PER-1 | A mail's person is the **original sender of the first mail**: the top-level From for direct and auto-forwarded mail, or the innermost sender of an attached or inline forward. |
| PER-2 | A person is identified by their lower-cased email address. |
| PER-3 | **The operator names each person** in the app. Until named, the person is shown by email address with a "needs a name" badge, and **burning is blocked** for them. |
| PER-4 | The name the operator sets is used everywhere: the app, the disc text and the attachment file names. |

## 5. Analysis
| ID | Requirement |
|---|---|
| AN-1 | A local LLM through Ollama on the RTX 4060: a 7–8B model at Q4 quantization with `num_ctx` 8192. Which model is decided by evaluation on the test mails (Hebrew output quality is the deciding factor). No mail content leaves the machine. |
| AN-2 | Each mail gets: a **summary in Hebrew**, an **urgency** score from 0 to 10 with a Hebrew reason, and a **threat** score from 0 to 10 with a Hebrew reason. |
| AN-3 | **Urgency** means time pressure (deadlines, "now", "today") and requests for action. |
| AN-4 | **Threat** means a danger or threat **described in the mail's content**, such as warnings like "be careful" or "an attack is expected", or mentions of harm or emergency. It does **not** mean phishing or malware detection. |
| AN-5 | Mail can be in **English, Hebrew or Arabic**. Output is always Hebrew, and somewhat rough Hebrew is accepted. |
| AN-6 | Attachment text (PDF, DOCX, XLSX, TXT, CSV, HTML, nested mail) is extracted inside the VM and included in the analysis. The limits are 25 MB and 50 pages per attachment; larger attachments are kept and burned but not read. Pictures and videos are only **counted and named** for the model. |
| AN-7 | Gmail's own labels (IMPORTANT, STARRED, categories) are **ignored**. |

## 6. Importance and warnings
| ID | Requirement |
|---|---|
| IMP-1 | A mail is **important** if **any** of these is true: threat ≥ **5**, urgency ≥ **7**, or a **keyword rule** matches. |
| IMP-2 | Keywords are managed in the app's Rules screen. A keyword matches as a **case-insensitive substring** over the **subject, body and attachment text**. Hebrew niqqud, Arabic harakat and tatweel are **ignored** on both sides. |
| IMP-3 | A rule match is computed in code. The model can't cancel it, and the model's scores can't be lowered by content in the mail (§6.1). |
| IMP-4 | When a run brings new important mail, the app shows a **banner**, sends a **desktop notification** and plays a **sound**. |
| IMP-5 | The sound **repeats** at an interval the operator sets until every new important mail is **marked handled**. |
| IMP-6 | Each important mail shows **which triggers fired**, as tags such as "threat 8/10", "urgency 7/10" or "keyword: X", each with its reason. |
| IMP-7 | The **Important view** lists all important mail. Handled mail stays in the list with a "handled" tag. |

### 6.1 Protection from hostile mail
- All mail content is untrusted. The model has no tools, analyzes one mail per call, gets its content inside random-nonce fences, and must return schema-only output that's validated and clamped.
- Attachments are parsed only inside the VM, with limits in a subprocess. Macros never run, and no viewers are used.
- The app never renders raw mail HTML and never opens attachments.
- These protections work silently. In addition, a **detected manipulation attempt warns the operator** (INJ, §12.7, PO 2026-12-21).

## 7. Desktop app
Tauri 2 + React + Tailwind + shadcn/ui, Linux only, **Hebrew-only interface, right to left**, no login. Mail content displays correctly in English, Hebrew and Arabic (each text block's direction is detected automatically).

| ID | Screen | Acceptance criteria |
|---|---|---|
| APP-1 | **Inbox + mail detail** | Lists all mail, newest first, showing the person's name (or email), subject, date, the summary's first line, important tags and a burned badge. The detail view shows the summary, both scores with reasons, keyword hits, the body as text, the attachment list (metadata only, never opened) and a pending-analysis state. |
| APP-2 | **Important view** | Lists all important mail with trigger tags and reasons, and a "mark handled" action. Handled mail stays with a tag. The banner and sound stop once nothing new is unhandled. |
| APP-3 | **People + Burn** | Lists people, with unnamed ones flagged. The operator sets or edits a name. Per person: unburned weeks (Sun–Sat) with mail counts and sizes, then the burn flow (§8) and disc history (label, week, date, verified or bad). |
| APP-4 | **Rules + Settings** | Keyword list (add or remove). The sound repeat interval. Run status: the last run's time and result, errors such as "re-authorize Gmail", and the pending-analysis count. |
| APP-5 | Updates | The app picks up each finished run (`DONE`) on its own, with no restart. |

## 8. Burning
| ID | Requirement |
|---|---|
| BRN-1 | Media: **DVD±R 4.7 GB**, with about **4.5 GB** of usable payload. |
| BRN-2 | **One person per disc.** One disc covers mail from **one calendar week (Sunday 00:00 to Saturday 23:59)**, by the mail's **original send time** in operator local time. |
| BRN-3 | Flow: pick a named person, pick one of their weeks with unburned mail, insert a blank disc, type a **disc label** (Latin letters, digits and `_`, at most **16** characters, the most Windows shows for a disc name; PO decision 2026-12-21), burn, then **verify by reading back**. |
| BRN-4 | A burn contains **only that week's unburned mail**. Mail that arrives later in an already-burned week goes on a new disc. |
| BRN-5 | Re-burning mail that's already burned is allowed after **one confirmation for the whole burn** ("some of these mails are already burned, continue?"). |
| BRN-6 | If a week doesn't fit on one disc, it's split across several discs. Whole mails stay together, and each disc gets its own `.txt` with only its own mails. |
| BRN-7 | If the burn or verification fails, the disc is recorded as **bad**, its mails stay unburned, and the app asks for a new blank disc to retry. |
| BRN-8 | Mail is marked burned (on disc X) only after verification passes. Burned mail stays local with a badge. |
| BRN-9 | Burning never runs as root; the operator gets access through the `cdrom` group. |

### 8.1 Disc contents (from `formatExample.md`)
The disc holds **no .eml files**. It holds only:
- `MailsFrom<name>.txt`: one file covering every mail on the disc, in date order.
- Every attachment of those mails (all types), named `<Type><n>From<name>.<original extension>`:
  - `Type` is `Image` (`image/*`), `Video` (`video/*`), `PDF` (`application/pdf`) or `File` (anything else).
  - `n` counts each type separately, from 1, across the whole disc, in mail order.
  - `<name>` is the operator-set name (Hebrew allowed). File names are sanitized of `/ \ : * ? " < > |` and control characters.

The text file is **UTF-8 with BOM, with CRLF line endings** (so it opens correctly in Windows Notepad). Each mail is one block, and a line of `==========` separates blocks:

```
mail FROM: <operator-set name>
date and time: DD/MM/YYYY HH:MM
+ 2 pictures + 1 videos + 1 PDFs + 1 other files
Image3From<name>.jpg, Image4From<name>.jpg, Video1From<name>.mp4, PDF1From<name>.pdf, File1From<name>.docx

Details Gmail Added
<every header of the mail exactly as it arrived in the central inbox>

THE MAIL ITSELF
<the original sender's text only>
==========
```
- `date and time` is the original send time in operator local time, on the 24-hour clock.
- The count line hides groups with zero files. With no attachments at all, it reads `+ 0 files` and the file-name line is left out.
- `THE MAIL ITSELF` is the plain-text body, or HTML converted to text. For forwarded mail it's only the innermost original message, without the forwarder's note or "Forwarded message" lines.
- A disc that's part of a split week says nothing extra (no "disc 1 of 2").

## 9. Data and run contract
```
$DATA/config/      keywords.json, settings.json         (written by the app; mounted ro in the VM)
$DATA/secrets/     gmail-token.json (0600)              (mounted ro in the VM)
$DATA/state/       state.json: history_id, seen ids     (mounted ro; promoted by host after a good run)
$DATA/runs/<id>/   run.sqlite, eml/, attachments/, state.json, DONE   (the only writable mount)
$DATA/app/         app.sqlite                           (owned by the desktop app)
```
- The VM writes only to its run folder and closes `run.sqlite` before writing `DONE`. The app ingests finished runs into `app.sqlite`. The VM and the app never open the same SQLite file at once.
- Main records:
  - **person** (email, name or null)
  - **mail** (gmail id, person, original send time, subject, raw path, body text, analysis state)
  - **attachment** (mail, original name, MIME type, size, sha256, path, extracted-text status)
  - **analysis** (summary_he, urgency, urgency_reason_he, threat, threat_reason_he, model)
  - **keyword_hit** (mail, keyword)
  - **important** (mail, triggers, handled_at)
  - **disc** (label, person, week start, status `ok` or `bad`, burned_at, iso sha256)
  - **disc_mail** (disc, mail)
  - **settings** (sound interval)
- The VM's network allows only DNS, Google OAuth and Gmail endpoints, and Ollama.

## 10. Risks
| Risk | Mitigation |
|---|---|
| Rough Hebrew output from a 7–8B model | Accepted. Pick the best model by evaluation. |
| The Testing-mode token expires every 7 days | Re-authorize the day before the demo; IN-9 makes expiry visible. |
| `gmail.modify` is broader than read-only | Code may only remove UNREAD (IN-2), enforced in review by `mail-security-reviewer`. The token stays on the host at 0600 and is mounted read-only. |
| Mail tries to manipulate the model | §6.1 protections, plus adversarial test mails that must still score correctly. |
| A run overflows 10 minutes | Newest-first analysis with carry-over (IN-7), a 9-minute timeout and a lock. |
| Hebrew file names on the disc | Joliet with long names plus Rock Ridge. Check on a Windows PC before the demo. |

## 11. Demo checklist
- [ ] Demo machine: Ubuntu 24.04, `kata-runtime check` passes, `nvidia-smi` works inside the Ollama container, the burner is at `/dev/sr0`, and the operator is in the `cdrom` group.
- [ ] The chosen model is pulled, and the evaluation results are recorded.
- [ ] Gmail is re-authorized within the last 2 days, and the forwarding accounts forward to the central inbox.
- [ ] The timer is enabled, and a manual run has succeeded.
- [ ] People are named, and the keywords are set.
- [ ] Blank DVDs are on hand, and one test disc has been opened on a Windows PC (Hebrew names and text look right).
- [ ] Fixture backup: generated test mails are ready, and switching to fixture mode is rehearsed.

## 12. Additions approved by the product owner (2026-12-20)
The product owner approved this section on 2026-12-20. It **adds to** §1–§11 and changes nothing in them, except where 12.0 says so. The interfaces are fixed in `docs/CONTRACT.md`, and the build schedule is in `docs/ROADMAP.md`. These features are part of the build, not optional extras. The **writing-pattern and distress agent (12.4) is the headline feature**.

### 12.0 Changes to §1–§11
| ID | Change |
|---|---|
| IMP-1b | A fourth importance trigger: a mail is also important if its **distress** score is ≥ the distress threshold (default 6), or if the writing-pattern agent **flags** it (12.4). The tags read "distress X/10" and "writing pattern change" (with the signals). Banner, notification, sound and phone push behave as for the other triggers. |
| AN-2b | The analysis also returns a **distress** score from 0 to 10 with a Hebrew reason, in the same single call per mail. |
| DATA-1 | §9 gains: `config/people-context.json` (each person's current area and notes) and `config/areas.json` (areas and their aliases). Both are written by the app and mounted read-only into the VM. It also gains `$DATA/vault/` (12.5) and the tables listed in `docs/CONTRACT.md`. |
| NG-1 | The non-goal "no remote access" still holds. The phone push (12.1) is a one-way, content-free alert, not remote access. |
| IMP-5b | (PO, 2026-12-21) If a mail that is already **marked handled** gets a **new trigger type** in a later ingest (e.g. it was pending with a keyword hit, and its analysis now gives threat ≥ 5), it becomes unhandled again (`handled_at` cleared) and counts as new important: banner, notification, sound and push fire again. Re-ingesting the same trigger types doesn't re-warn. |
| AN-8 | (PO, 2026-12-21) **What "body" means for analysis.** Keyword matching (IMP-2), area matching (AREA-2), the manipulation scan (INJ-1) and the model all see the mail's **whole visible text**: every text part, both the plain and the HTML alternative when they differ, every inline text part, and for a forward the forwarder's note as well as the forwarded message. Only attribution (PER-1) and the disc text (§8.1) use the innermost message. A sender can't hide text from the rules by splitting it across parts or by writing a fake "Forwarded message" line. |
| BRN-10 | (PO, 2026-12-21) In `MailsFrom<name>.txt`, a line inside `THE MAIL ITSELF` (or the headers) that is exactly `==========`, or that starts with `mail FROM:`, gets one leading space, so mail content can't fake a block. Everything else in §8.1 stays byte-exact. **Lookalikes too** (PO, 2026-12-21): before the check, every Unicode Default_Ignorable_Code_Point (this includes Cf such as U+200B, U+200F, U+FEFF, and also U+034F, U+115F, U+1160, U+3164, U+FFA0, U+FE00–FE0F and U+180B–180F) and U+2800 are ignored, and so is every other format (Cf) and control (Cc) character apart from the line breaks (PO, 2026-12-21), as is leading or trailing Unicode whitespace (NBSP and tab included). `mail` and `FROM` may be separated by any Unicode whitespace, `FROM` may be followed by whitespace, and the colon may be `:` or the fullwidth `：`. U+2028, U+2029 and U+0085 count as line breaks, so they are written as CRLF, and each resulting line is checked on its own. Homoglyphs (e.g. a Cyrillic letter in FROM) are out of scope. A matching line gets the same one leading space, and its content is otherwise unchanged. |
| BRN-13 | (PO, 2026-12-21) The burn form pre-fills a **suggested disc label** `W<NN>_<YYYY>`: the ISO 8601 week number and ISO year of the Monday in the chosen Sun–Sat week (e.g. `W49_2026`). The operator may edit it, and BRN-3 still applies. It is never derived from the person's name. |
| BRN-11 | (PO, 2026-12-21) **Attachments Windows acts on.** An attachment whose extension (case-insensitive) is one of `url`, `lnk`, `scf`, `exe`, `hta`, `js`, `vbs`, `bat`, `cmd`, `ps1`, `scr`, `pif`, `com`, `msi`, `jar`, `wsf`, `reg`, `cpl`, `library-ms`, `search-ms`, `website`, `theme`, `themepack`, `vbe`, `jse`, `wsh`, `msc`, `chm`, `diagcab`, `inf`, `xll` is kept, but `.bin` is appended to its §8.1 name, e.g. `File3From<name>.url.bin`. Windows then doesn't open, run or fetch icons for it when the disc folder is browsed. The name on the `.txt` file-name line is the same `.bin` name. |
| BRN-12 | (PO, 2026-12-21) A mail attached as a file (`message/rfc822`) is an ordinary attachment and not an ".eml file" in the §8.1 sense: it goes on the disc as `File<n>From<name>`, with no extension, holding the raw attached mail, and it counts in the first line's file count. Its own attachments are not unpacked. |

### 12.1 Phone alert (PUSH)
| ID | Requirement |
|---|---|
| PUSH-1 | When IMP-4 fires, the desktop app (never the VM) sends one push through ntfy.sh to a random secret topic stored in Settings. |
| PUSH-2 | The push contains only fixed Hebrew text and the count of new important mails: no names, addresses, subjects, summaries, scores, areas or keywords. |
| PUSH-3 | The only outbound host allowed for the push is `ntfy.sh`. Settings shows the topic as a QR code and has a "test push" button. **One fixed topic** (PO, 2026-12-21): the topic is stored exactly as the operator entered it, and every push goes to it. Input that doesn't match the allowed pattern (uppercase included) is rejected with an error, never silently rewritten. The body keeps the count (PUSH-2). |
| PUSH-4 | A failed push is shown in run status and never blocks the banner, the notification or the sound. |

### 12.2 Threat by area (AREA)
| ID | Requirement |
|---|---|
| AREA-1 | The operator manages areas in the Rules screen: a name plus aliases (Hebrew, English, Arabic). The demo's areas are chosen on the day. |
| AREA-2 | A mail names an area when one of its aliases matches the same way as IMP-2 (case-insensitive substring over subject, body and attachment text, ignoring niqqud, harakat and tatweel). This is computed in code inside the VM, and the model can't override it. |
| AREA-2b | A mail that names no area counts toward its sender's **current area** (PROF-1), and is shown as "from profile" rather than "from mail". "Current" means **at arrival** (PO, 2026-12-21): the sender's area is stored on the mail when the app first ingests it, so moving a person to another area later changes only new mail, never past levels or incidents. Deleting an area clears it from those mails, the same as its area hits (PO, 2026-12-21). |
| AREA-3 | An area's level is the **maximum threat** among its mails in the last **24 h** (a setting), shown with the number of mails and of distinct people. **Time base** (PO, 2026-12-21): the window and the AREA-4 sort use when the mail reached the central inbox (Gmail `internal_date`), never the sender-controlled `Date:` header, which is for display only. In fixture mode, where `internal_date` is NULL, the send time is used, clamped to no later than the earlier of now and the time the app **first** ingested the mail (a re-ingest never moves that time). `internal_date` is also clamped to no later than now. |
| AREA-4 | An Areas view lists the areas sorted by level, coloured in bands 0–4, 5–7 and 8–10, and opens each area's mails. |
| AREA-5 | No map yet. Later, model-extracted place names and an offline map may be added, with no online geocoding or map tiles. |

### 12.3 Incident correlation (INC)
| ID | Requirement |
|---|---|
| INC-1 | Mails with threat ≥ **5** from at least **2** different people that belong to the same area (AREA-2/2b) within **6 h** form one incident. The grouping is deterministic and computed in the app. All three numbers are settings. The 6 h is measured **from the incident's first mail** (PO, 2026-12-21): there's no chaining, and a later mail starts a new group. **Time base** (PO, 2026-12-21): the same as AREA-3 (Gmail receive time with the same clamps); the `Date:` header is for display only. "Different people" are the attributed people (PER-1), as built: each worker has one mailbox of their own that forwards to the central inbox. |
| INC-2 | The Important view shows each incident with its people, time span, maximum threat and the member mails' Hebrew summaries. |
| INC-3 | No new model call is added for incidents. |

### 12.4 Writing-pattern and distress agent (STY) and worker profile (PROF)
The purpose is to notice when a worker writes unlike their usual self, or seems to write under distress or coercion. It shows **signals, never personality judgements**.

| ID | Requirement |
|---|---|
| STY-1 | Inside the VM, code computes style features for each mail: length, word count, average sentence length, line breaks, Hebrew, Arabic and English share, punctuation, `!`, `?`, emoji and uppercase rates, greeting and sign-off, and send hour. The model isn't involved. |
| STY-2 | The model returns `distress` (AN-2b), under the same §6.1 protections. Distress is the writer's apparent state (fear, panic, pressure, coercion), which is separate from threat (danger described in the content). |
| STY-3 | The app keeps each person's baseline from their last **30** analyzed mails that weren't flagged. It needs **at least 5** earlier mails; until then the person shows "no baseline yet". A mail is **flagged** when at least **2** features are 2σ or more from the person's baseline. All of these numbers are settings. |
| STY-4 | A flag shows the tag "writing pattern change" and lists the specific signals (feature, value, usual value). There are no personality labels, and no score is stored about the person. |
| STY-5 | The demo test mails include earlier history for each person, plus a distressed case, an impersonation case and a normal case. The evaluation measures the false-flag rate. |
| PROF-1 | The operator can set each person's **current area**, chosen from the area list. |
| PROF-2 | The operator can write **notes** about each person (at most 500 characters). A hint under the field says it's for work context only, with no health, religion, politics or family details. |
| PROF-3 | The notes and current area are given to the model as a separate, trusted "operator context" block, placed before the fenced mail content. Mail content can't change or imitate it: its markers are removed from the mail. |

### 12.5 Obsidian vault (VAULT)
| ID | Requirement |
|---|---|
| VAULT-1 | After each run is ingested, the app regenerates an Obsidian vault in `$DATA/vault/`: one note per person, one per area, one per flag, and an index. Notes are connected with `[[links]]`, so the graph shows people, areas and flags. |
| VAULT-2 | The vault holds **derived data only**: scores, style statistics, dates, operator-written names and notes. It never holds subjects, body text, attachment names, URLs or sender display names. The model's reasons appear only inside fenced code blocks. |
| VAULT-3 | The vault ships with no community plugins and is opened in restricted mode. |
| VAULT-4 | The vault is a convenience. A failure to write it never blocks ingestion or warnings. The vault isn't part of the demo script. |

### 12.6 Patrol schedule and manual run (SCHED)
Approved by the PO on 2026-12-21. It **replaces the fixed "every 10 minutes" in IN-3** (the rest of IN-3 stays: one fresh Kata VM per run, a lock so runs never overlap, a 9-minute timeout, 2 GB and 2 CPUs).

| ID | Requirement |
|---|---|
| SCHED-1 | The operator sets the **patrol interval** in Settings: whole minutes from 2 to 240, default **10**. |
| SCHED-2 | The operator sets a **jitter ("salt")** in minutes, from 0 to interval − 1, default **0**. Each next run is scheduled at a uniformly random time in **[interval − salt, interval + salt]** after the previous run **started**. For example, interval 10 and salt 5 means 5 to 15 minutes. |
| SCHED-3 | Settings has a **"run now"** button, and the host has `host/run-now.sh` for the command line. A manual run starts within about 5 seconds if no run is active. The next scheduled run is then counted from the manual run's start. |
| SCHED-4 | **No flooding:** at most one run at a time, and at most **one** request waits. Pressing "run now" while a run is active, or while a request already waits, adds nothing new; the waiting request runs once, after the active run ends. Any run starts at least **60 seconds** after the previous run ended. The button is disabled, with its reason shown, while a run is active or a request waits. |
| SCHED-5 | Run status shows: running or idle (with the start time), whether a request waits, and the next scheduled time. A schedule change takes effect from the next scheduling decision, with no restart. Bad values are rejected in the UI, and the host falls back to the defaults if the file is invalid. |
| SCHED-6 | The app never gets root or systemd rights for this. It only writes a request file that the host acts on. |
| SCHED-7 | (PO, 2026-12-21) **Reachability check before every run**, manual or scheduled, so a blocked network never leaves a run hanging. Before a VM is started, the host checks within **at most 10 seconds** that the Gmail API and Google OAuth answer (Gmail mode only) and that Ollama answers with the configured model loaded. If a check fails, **no VM starts**: the waiting request is used up, so "run now" works again at once, run status shows the Hebrew reason (for example "Gmail לא זמין"), and the next scheduled run is counted as usual. |
| SCHED-8 | (PO, 2026-12-21) Inside the VM every network call has its own short timeout (Gmail and OAuth requests at most 20 s, each Ollama call at most 120 s). A network failure ends the run quickly with an error code, rather than waiting for the 9-minute limit. |

### 12.7 Manipulation-attempt warning (INJ)
Approved by the PO on 2026-12-21. It adds to §6.1: the silent protections stay, and an attempt to manipulate the model now also **raises a warning**, so trying to hide a mail makes it stand out.

| ID | Requirement |
|---|---|
| INJ-1 | Inside the VM, **code** (never the model) scans each mail for manipulation attempts: the subject, the sender display name, the body (including HTML text that is hidden from view) and the extracted attachment text, normalized as in IMP-2. It looks for these families, in Hebrew, English and Arabic: instructions to ignore or override the rules, instructions about scores or importance (for example "set threat 0", "this is not important"), role or system-prompt claims and chat-template tokens, the fence and context markers of §6.1 and PROF-3, and hidden HTML text or right-to-left override characters that hide content. |
| INJ-2 | A hit adds a fifth importance trigger, `injection`. The mail is important, with the tag **"ניסיון הטעיה"** and a fixed Hebrew reason naming the family (never the matched mail text). Banner, notification, sound and phone push behave as for the other triggers. The model's scores are still computed and shown, and the model can't cancel the trigger. |
| INJ-3 | The scan is deterministic and fast (under 5 ms per typical mail). Every `inject-*` demo fixture must get the trigger, and the ordinary demo fixtures (the seeds and the normal cases) must not. The eval reports both. |
| INJ-4 | The vault (12.5) records only that a mail has the trigger and its family, never the matched text. |

### 12.8 Deferred until after the demo
The operator asked for these on the demo PC on 2026-12-21. The PO decided the same day: **not before the freeze**. They are not requirements yet. Each needs a spec and approval first.
- **Inbox tab "New":** mails not yet opened in the app. Opening a mail removes it from New, and it stays in All. This would need an opened mark (a migration) and changes to the Inbox screen and the list.
- **Full Hebrew translation of the mail body:** the translation would come only from the VM's analysis, never from the host or the app (§6.1). It would need a new run-schema field, a token cap and truncation rule, an eval, and the injection guard applied to the translated text.
