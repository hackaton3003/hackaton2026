#!/usr/bin/env bash
# Copy third-party skills from their upstream repos into plugins/.
#
#   scripts/sync_upstream.sh              sync every upstream plugin
#   scripts/sync_upstream.sh superpowers  sync just one
#
# Each plugin's UPSTREAM.md records the repo and commit it came from.
# Review the result with `git diff` before committing: whatever you commit
# is what your team installs.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# sync <plugin> <repo-url> <src:dest>...
# src is a path in the upstream repo; dest is a path inside plugins/<plugin>/.
sync() {
  local plugin="$1" url="$2"; shift 2
  if [[ -n "${only:-}" && "$only" != "$plugin" ]]; then return; fi
  local dest="$root/plugins/$plugin" src="$work/$plugin"
  echo "== $plugin <- $url"
  git clone -q --depth 1 "$url" "$src"
  local commit; commit="$(git -C "$src" rev-parse HEAD)"
  for pair in "$@"; do
    local from="${pair%%:*}" to="${pair#*:}"
    mkdir -p "$(dirname "$dest/$to")"
    if [[ -d "$src/$from" ]]; then
      rsync -a --delete --exclude '__pycache__' --exclude '.DS_Store' "$src/$from/" "$dest/$to/"
    else
      cp "$src/$from" "$dest/$to"
    fi
  done
  cat > "$dest/UPSTREAM.md" <<EOF
# Upstream

Copied from $url at commit \`$commit\` on $(date -u +%Y-%m-%d) by \`scripts/sync_upstream.sh\`.
Don't edit these files by hand: the next sync overwrites them. Change \`scripts/sync_upstream.sh\` instead.
EOF
  echo "   commit $commit"
}

only="${1:-}"

sync superpowers https://github.com/obra/superpowers.git \
  skills:skills \
  hooks/hooks.json:hooks/hooks.json \
  hooks/run-hook.cmd:hooks/run-hook.cmd \
  hooks/session-start:hooks/session-start \
  .claude-plugin/plugin.json:.claude-plugin/plugin.json \
  LICENSE:LICENSE

# Upstream's plugin.json points "skills" at .claude/skills; here they live in
# skills/, the default, so plugins/ui-ux-pro-max/.claude-plugin/plugin.json is
# kept in this repo rather than copied.
sync ui-ux-pro-max https://github.com/nextlevelbuilder/ui-ux-pro-max-skill.git \
  .claude/skills:skills \
  LICENSE:LICENSE

echo "Done. Review with: git diff --stat plugins/"
