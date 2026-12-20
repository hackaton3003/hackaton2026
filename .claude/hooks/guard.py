#!/usr/bin/env python3
"""PreToolUse guard for this repo.

Blocks (exit 2, reason on stderr, which Claude sees):
  - reading, searching, editing or shell-touching secret files
    (Gmail OAuth token, OAuth client secret, anything under a secrets/ dir, .env)
  - editing the synced third-party plugins by hand
    (plugins/superpowers/, plugins/ui-ux-pro-max/ except its plugin.json)
Everything else is allowed (exit 0).
"""
import json
import re
import sys
from pathlib import PurePath

SECRET_NAME = re.compile(
    r"(^|[/\\\s'\"=])("
    r"gmail-token[^/\\\s'\"]*\.json"
    r"|client_secret[^/\\\s'\"]*\.json"
    r"|\.env(\.[A-Za-z0-9_-]+)?"
    r")($|[/\\\s'\";|&)])"
)
SECRET_DIR = re.compile(r"(^|[/\\\s'\"=])secrets[/\\]")
VENDORED = ("plugins/superpowers/", "plugins/ui-ux-pro-max/")
VENDORED_ALLOWED = {"plugins/ui-ux-pro-max/.claude-plugin/plugin.json"}
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
PATH_TOOLS = EDIT_TOOLS | {"Read", "Grep", "Glob"}


def is_secret(text: str) -> bool:
    text = " " + text + " "
    if SECRET_NAME.search(text):
        # .env.example / .env.sample are templates, not secrets
        hits = [m.group(0) for m in SECRET_NAME.finditer(text)]
        if all(re.search(r"\.env\.(example|sample|template)", h) for h in hits):
            return bool(SECRET_DIR.search(text))
        return True
    return bool(SECRET_DIR.search(text))


def rel(path: str, root: str) -> str:
    p = PurePath(path)
    try:
        return p.relative_to(root).as_posix() if p.is_absolute() else p.as_posix()
    except ValueError:
        return p.as_posix()


def block(msg: str) -> None:
    print(msg, file=sys.stderr)
    sys.exit(2)


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    tool = data.get("tool_name", "")
    inp = data.get("tool_input") or {}
    root = data.get("cwd") or ""

    if tool in PATH_TOOLS:
        target = inp.get("file_path") or inp.get("notebook_path") or inp.get("path") or ""
        pattern = inp.get("pattern") or inp.get("glob") or ""
        for t in (target, pattern if tool == "Glob" else ""):
            if t and is_secret(t):
                block(f"Blocked by .claude/hooks/guard.py: '{t}' is a secret file (OAuth token, client secret, secrets/ or .env). "
                      "Don't read or change it; refer to it by path only. Ask the user if they need it changed.")
        if tool in EDIT_TOOLS and target:
            r = rel(target, root)
            if r.startswith(VENDORED) and r not in VENDORED_ALLOWED:
                block(f"Blocked by .claude/hooks/guard.py: {r} is synced from upstream by scripts/sync_upstream.sh and "
                      "would be overwritten. Change the sync script, or put team changes in plugins/team-skills/.")

    if tool == "Bash":
        cmd = inp.get("command", "")
        if is_secret(cmd):
            block("Blocked by .claude/hooks/guard.py: this command touches a secret file (OAuth token, client secret, "
                  "secrets/ or .env). Never print, copy, commit or upload secrets. If the user needs to run it, suggest "
                  "they run it themselves with the ! prefix.")

    sys.exit(0)


if __name__ == "__main__":
    main()
