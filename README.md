# hackaton2026 team skills

Shared [Claude skills](https://docs.claude.com/en/docs/claude-code/skills) for the team. The repo is a Claude Code plugin marketplace, so everyone installs once and gets new skills as they land.

## What's here

| Plugin | Skills | Source |
|---|---|---|
| `team-skills` | Our own: `pr-description`, plus the Mail Sentinel build skills `kata-nerdctl`, `gmail-api`, `mail-forensics`, `local-llm-agent`, `mail-injection-guard`, `optical-burn`, `tauri-desktop`, `demo-mail-fixtures` | this repo |
| `superpowers` | brainstorming, writing-plans, executing-plans, test-driven-development, systematic-debugging, requesting/receiving-code-review, using-git-worktrees, subagent-driven-development, verification-before-completion, writing-skills and more (15 total) | [obra/superpowers](https://github.com/obra/superpowers), MIT |
| `ui-ux-pro-max` | ui-ux-pro-max, design, design-system, brand, banner-design, slides, ui-styling | [nextlevelbuilder/ui-ux-pro-max-skill](https://github.com/nextlevelbuilder/ui-ux-pro-max-skill), MIT (`ui-styling` is Apache-2.0) |

## Install (Claude Code)

```
/plugin marketplace add hackaton3003/hackaton2026
/plugin install team-skills@hackaton2026
/plugin install superpowers@hackaton2026
/plugin install ui-ux-pro-max@hackaton2026
```

Install only the plugins you want. The repo is private, so each teammate needs read access on GitHub and working git credentials (`gh auth login` or an SSH key).

To pick up updates later, run `/plugin marketplace update hackaton2026`.

Things to know:
- **superpowers** adds a session-start hook that loads its `using-superpowers` skill into every session, which makes Claude reach for the other skills on its own. Its brainstorming skill can open a local browser page (served on 127.0.0.1 only) for visual mockups; that needs Node.js.
- **ui-ux-pro-max** scripts need Python 3. Logo, icon and corporate identity image generation in the `design` skill needs a `GEMINI_API_KEY` (or another provider's key, see `design/references/logo-design.md`); everything else works without one.

## Install (claude.ai / Claude desktop)

Run `scripts/package.sh` (or `scripts/package.sh <plugin>` for one plugin), then upload each `dist/<skill>.zip` under **Settings → Capabilities → Skills**. On a Team or Enterprise plan, an admin can add them for the whole organization.

The superpowers skills are built for Claude Code: they refer to each other by name and rely on its hook, so they work best installed as a plugin there.

## Add a skill

```
scripts/new_skill.sh my-skill-name     # creates plugins/team-skills/skills/my-skill-name/SKILL.md
# edit the description and steps
python3 scripts/validate.py            # checks frontmatter
```

Then open a pull request. CI runs the same validation.

Tips:
- The `description` is the only part Claude reads before deciding whether to use a skill, so say what it does **and** when to use it.
- Keep `SKILL.md` short. Put long references or scripts in files next to it and link them from the steps.
- Bump `version` in `plugins/team-skills/.claude-plugin/plugin.json` when you change skills.

## Update third-party skills

`superpowers` and `ui-ux-pro-max` are copies of their upstream repos, so the team only gets changes someone has reviewed. To update:

```
scripts/sync_upstream.sh               # or: scripts/sync_upstream.sh superpowers
git diff --stat plugins/               # review what changed
```

Each plugin's `UPSTREAM.md` records the commit it came from. Don't edit those plugins by hand; the next sync overwrites them. To add another upstream source, add a `sync` line to `scripts/sync_upstream.sh` and an entry to `.claude-plugin/marketplace.json`.

## Layout

```
.claude-plugin/marketplace.json          marketplace definition (lists the plugins)
plugins/team-skills/                     our skills
  .claude-plugin/plugin.json             plugin name and version
  skills/<skill-name>/SKILL.md           one folder per skill
plugins/superpowers/                     synced from obra/superpowers
plugins/ui-ux-pro-max/                   synced from nextlevelbuilder/ui-ux-pro-max-skill
templates/skill/SKILL.md                 template used by new_skill.sh
scripts/                                 new_skill.sh, validate.py, package.sh, sync_upstream.sh
```
