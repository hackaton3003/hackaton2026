#!/usr/bin/env bash
# Zip each skill into dist/<name>.zip for uploading in claude.ai
# (Settings > Capabilities > Skills, or the org admin skill settings).
#   scripts/package.sh                all plugins
#   scripts/package.sh ui-ux-pro-max  one plugin
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
python3 "$root/scripts/validate.py"
rm -rf "$root/dist" && mkdir -p "$root/dist"
for d in "$root"/plugins/${1:-*}/skills/*/; do
  name="$(basename "$d")"
  (cd "$(dirname "$d")" && zip -qr "$root/dist/$name.zip" "$name")
  echo "dist/$name.zip"
done
