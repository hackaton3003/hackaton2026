#!/usr/bin/env bash
# Create a new skill from the template: scripts/new_skill.sh my-skill-name
set -euo pipefail
name="${1:?usage: scripts/new_skill.sh <kebab-case-name>}"
if ! [[ "$name" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]]; then
  echo "error: name must be lowercase kebab-case (e.g. release-notes)" >&2; exit 1
fi
root="$(cd "$(dirname "$0")/.." && pwd)"
dest="$root/plugins/team-skills/skills/$name"
[[ -e "$dest" ]] && { echo "error: $dest already exists" >&2; exit 1; }
mkdir -p "$dest"
title="$(echo "$name" | sed -E 's/-/ /g; s/^(.)/\U\1/')"
sed -e "s/SKILL_NAME/$name/" -e "s/SKILL_TITLE/$title/" "$root/templates/skill/SKILL.md" > "$dest/SKILL.md"
echo "Created $dest/SKILL.md, now edit its description and steps."
