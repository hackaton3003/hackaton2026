#!/usr/bin/env python3
"""Check every skill's SKILL.md frontmatter. Exit 1 if any problem is found."""
import json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
errors = []

def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    if not m:
        return None
    fields = {}
    for line in m.group(1).splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    return fields

manifests = [ROOT / ".claude-plugin/marketplace.json", *sorted(ROOT.glob("plugins/*/.claude-plugin/plugin.json"))]
for f in manifests:
    try:
        json.loads(f.read_text())
    except Exception as e:
        errors.append(f"{f.relative_to(ROOT)}: invalid JSON ({e})")

skills = sorted((ROOT / "plugins").glob("*/skills/*/"))
for d in skills:
    md = d / "SKILL.md"
    rel = md.relative_to(ROOT)
    if not md.exists():
        errors.append(f"{rel}: missing"); continue
    fm = frontmatter(md.read_text())
    if fm is None:
        errors.append(f"{rel}: no '---' frontmatter block at top"); continue
    name, desc = fm.get("name", ""), fm.get("description", "")
    if not name:
        errors.append(f"{rel}: missing 'name'")
    elif name != d.name:
        errors.append(f"{rel}: name '{name}' must match folder '{d.name}'")
    elif not NAME_RE.match(name) or len(name) > 64:
        errors.append(f"{rel}: name must be kebab-case, max 64 chars")
    if not desc:
        errors.append(f"{rel}: missing 'description'")
    elif len(desc) > 1024:
        errors.append(f"{rel}: description over 1024 chars")

for e in errors:
    print("ERROR", e)
print(f"{len(skills)} skill(s) checked, {len(errors)} error(s).")
sys.exit(1 if errors else 0)
