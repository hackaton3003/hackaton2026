#!/usr/bin/env python3
"""PostToolUse checks after Claude edits a file.

  vm/**/*.py                      ruff check <file>, then fast unit tests (vm/tests/unit) if present
  desktop/src/**/*.ts(x)          tsc --noEmit for the desktop project
  desktop/src-tauri/**/*.rs       cargo check
  plugins/**, .claude-plugin/**   scripts/validate.py
  .claude/hooks/*.py              py_compile the hook itself

A missing tool or project is skipped silently. On failure: exit 2 with the
output on stderr, which Claude sees and should fix. Success is quiet.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

TIMEOUT = 110  # stay under the hook timeout in settings.json


def run(cmd, cwd):
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return 0, ""  # don't block Claude on a slow check
    return p.returncode, (p.stdout + p.stderr).strip()


def main() -> None:
    try:
        data = json.load(sys.stdin)
    except Exception:
        sys.exit(0)
    inp = data.get("tool_input") or {}
    target = inp.get("file_path") or inp.get("notebook_path") or ""
    if not target:
        sys.exit(0)
    root = Path(data.get("cwd") or ".").resolve()
    path = Path(target)
    path = path if path.is_absolute() else root / path
    try:
        rel = path.resolve().relative_to(root).as_posix()
    except ValueError:
        sys.exit(0)

    checks = []
    if rel.startswith("vm/") and rel.endswith(".py"):
        if shutil.which("ruff"):
            checks.append((["ruff", "check", "--quiet", str(path)], root))
        unit = root / "vm" / "tests" / "unit"
        if unit.is_dir():
            checks.append(([sys.executable, "-m", "pytest", "-q", "-x", "--no-header", str(unit)], root / "vm"))
    elif rel.startswith("desktop/src/") and rel.endswith((".ts", ".tsx")):
        desk = root / "desktop"
        tsc = desk / "node_modules" / ".bin" / "tsc"
        if tsc.exists():
            checks.append(([str(tsc), "--noEmit", "-p", str(desk)], desk))
    elif rel.startswith("desktop/src-tauri/") and rel.endswith(".rs"):
        if shutil.which("cargo") and (root / "desktop" / "src-tauri" / "Cargo.toml").exists():
            checks.append((["cargo", "check", "--quiet", "--message-format", "short"], root / "desktop" / "src-tauri"))
    elif rel.startswith(("plugins/", ".claude-plugin/")):
        checks.append(([sys.executable, str(root / "scripts" / "validate.py")], root))
    elif rel.startswith(".claude/hooks/") and rel.endswith(".py"):
        checks.append(([sys.executable, "-m", "py_compile", str(path)], root))

    failures = []
    for cmd, cwd in checks:
        code, out = run(cmd, cwd)
        if code != 0:
            name = Path(cmd[0]).name if cmd[0] != sys.executable else " ".join(Path(c).name for c in cmd[1:3])
            failures.append(f"$ {name} ({rel})\n{out[-3000:]}")
    if failures:
        print("Post-edit checks failed. Fix these before moving on:\n\n" + "\n\n".join(failures), file=sys.stderr)
        sys.exit(2)
    sys.exit(0)


if __name__ == "__main__":
    main()
