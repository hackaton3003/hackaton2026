#!/usr/bin/env python3
"""Stage one disc of a burn plan: write MailsFrom<name>.txt and the xorriso path list (PRD §8, §8.1).

    stage.py PLAN.json WORKDIR

Called by host/burn.sh. Reads the plan that the desktop app's burn module wrote (docs/CONTRACT.md §7),
validates it, and writes:
  WORKDIR/root/MailsFrom<name>.txt   UTF-8 with BOM, CRLF line endings, mails in date order
  WORKDIR/graft.list                 one xorriso pathspec per line: <name on disc>=<file on disk>
  WORKDIR/label                      the disc label (already checked against ^[A-Za-z0-9_]{1,32}$)
  WORKDIR/device                     the burner device
It prints the payload size in bytes. Attachments are not copied: xorriso reads them from the run
folders, so a 4.5 GB week needs no second copy on disk. Nothing here parses mail: the headers and
body come pre-extracted from the VM (run.sqlite), and attachment bytes are never opened.

Plan file, version 1 (one plan = one disc; a split week is one plan per disc, BRN-6):
{
  "version": 1,
  "plan_id": "20261221T101500Z-1",
  "label": "NOA_W51",                      // BRN-3, exactly as the operator typed it
  "device": "/dev/sr0",
  "person_name": "נועה",                   // the name used in file names: sanitized, shortened if needed
  "mails": [                               // the mails on this disc, ascending original send time
    {"gmail_id": "18c...", "original_sent_at": "2026-12-13T09:41:00+02:00",   // operator local time
     "headers_text": "Delivered-To: ...\\r\\nReceived: ...", "body_text": "...",
     "attachments": [                      // MIME order; numbered per type across the whole disc
       {"src": "/var/lib/mail-sentinel/runs/<run>/attachments/<id>/0", "type_group": "Image",
        "name": "Image1Fromנועה.jpg", "size": 2048}]}
  ]
}
Name rules (the app's planner makes them, this script re-checks them):
  - sanitize = drop / \\ : * ? " < > | and every Unicode "C*" (control, format, surrogate, private,
    unassigned) character, then trim spaces and dots at both ends;
  - attachment names are <Type><n>From<name>.<ext> (or without .<ext>), n counting each type from 1
    in mail order across the disc;
  - every name is at most 103 UTF-16 units (Joliet with -joliet-long) and unique ignoring case
    (Windows and Joliet are case-insensitive).
Exit status: 0 = staged; 2 = the plan is invalid (message on stderr).
"""
import json
import os
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

PAYLOAD_LIMIT = 4_500_000_000          # BRN-1: about 4.5 GB of usable payload per DVD±R
JOLIET_MAX = 103                       # UTF-16 units per name with -joliet-long
LABEL_RE = re.compile(r"[A-Za-z0-9_]{1,32}")
DEVICE_RE = re.compile(r"/dev/[A-Za-z0-9_]+")
TYPES = ("Image", "Video", "PDF", "File")
COUNT_WORDS = {"Image": "pictures", "Video": "videos", "PDF": "PDFs", "File": "other files"}
FORBIDDEN = set('/\\:*?"<>|')
SEPARATOR = "=========="
BOM = b"\xef\xbb\xbf"


class PlanError(ValueError):
    pass


def sanitize(name: str) -> str:
    kept = "".join(c for c in name if c not in FORBIDDEN and not unicodedata.category(c).startswith("C"))
    return kept.strip(" .")


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def text_name(person_name: str) -> str:
    return f"MailsFrom{person_name}.txt"


def crlf(s: str) -> list[str]:
    """Split on any line ending (lone \\n, lone \\r, \\r\\n) so the file has CRLF only."""
    return s.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def count_line(groups: dict[str, int]) -> str:
    parts = [f"+ {groups[t]} {COUNT_WORDS[t]}" for t in TYPES if groups.get(t)]
    return " ".join(parts) if parts else "+ 0 files"


def mail_block(person_name: str, mail: dict) -> list[str]:
    sent = datetime.fromisoformat(mail["original_sent_at"])   # already operator local time (CONTRACT §4)
    atts = mail.get("attachments") or []
    groups: dict[str, int] = {}
    for a in atts:
        groups[a["type_group"]] = groups.get(a["type_group"], 0) + 1
    lines = [f"mail FROM: {person_name}", f"date and time: {sent:%d/%m/%Y %H:%M}", count_line(groups)]
    if atts:
        lines.append(", ".join(a["name"] for a in atts))
    lines += ["", "Details Gmail Added"]
    lines += crlf(mail["headers_text"].rstrip("\r\n"))
    lines += ["", "THE MAIL ITSELF"]
    lines += crlf(mail["body_text"].strip("\r\n"))
    lines.append(SEPARATOR)
    return lines


def render_text(person_name: str, mails: list[dict]) -> bytes:
    """MailsFrom<name>.txt for these mails (PRD §8.1). Mails must already be in date order."""
    lines: list[str] = []
    for m in mails:
        lines += mail_block(person_name, m)
    return BOM + ("\r\n".join(lines) + "\r\n").encode("utf-8")


def sort_key(mail: dict):
    return datetime.fromisoformat(mail["original_sent_at"]), mail["gmail_id"]


def validate(plan: dict, data_dir: Path, allow_any_device: bool = False) -> None:
    if plan.get("version") != 1:
        raise PlanError("unsupported plan version")
    if not LABEL_RE.fullmatch(plan.get("label") or ""):
        raise PlanError("label must match ^[A-Za-z0-9_]{1,32}$ (BRN-3)")
    device = plan.get("device") or ""
    if not allow_any_device and not DEVICE_RE.fullmatch(device):
        raise PlanError("device must be a /dev/ node")
    person = plan.get("person_name") or ""
    if not person or sanitize(person) != person:
        raise PlanError("person_name is empty or not sanitized (PER-3: unnamed people can't be burned)")
    mails = plan.get("mails") or []
    if not mails:
        raise PlanError("the plan has no mails")
    if [sort_key(m) for m in mails] != sorted(sort_key(m) for m in mails):
        raise PlanError("mails are not in ascending send time")
    names = {text_name(person).casefold()}
    originals = [text_name(person)]
    counters = dict.fromkeys(TYPES, 0)
    total = 0
    runs = (data_dir / "runs").resolve()
    for m in mails:
        datetime.fromisoformat(m["original_sent_at"])
        if not isinstance(m.get("headers_text"), str) or not isinstance(m.get("body_text"), str):
            raise PlanError(f"mail {m.get('gmail_id')}: headers_text and body_text are required")
        for a in m.get("attachments") or []:
            t, name = a.get("type_group"), a.get("name") or ""
            if t not in TYPES:
                raise PlanError(f"bad type_group {t!r}")
            counters[t] += 1
            stem = f"{t}{counters[t]}From{person}"
            if not (name == stem or (name.startswith(stem + ".") and len(name) > len(stem) + 1)):
                raise PlanError(f"attachment name {name!r} should be {stem}[.ext] (numbered across the disc)")
            if sanitize(name) != name:
                raise PlanError(f"attachment name {name!r} is not sanitized")
            if name.casefold() in names:
                raise PlanError(f"duplicate name on disc: {name!r}")
            names.add(name.casefold())
            originals.append(name)
            src = Path(a.get("src") or "").resolve()
            if not src.is_relative_to(runs) or not src.is_file():
                raise PlanError(f"attachment source must be a file under {runs}: {a.get('src')!r}")
            want = a.get("size")
            if not isinstance(want, int) or isinstance(want, bool) or want < 0:
                raise PlanError(f"attachment {name!r} needs an integer size from the planner")
            size = src.stat().st_size
            if size != want:
                raise PlanError(f"attachment size changed: {a.get('src')!r}")
            total += size
    for n in originals:
        if utf16_len(n) > JOLIET_MAX:
            raise PlanError(f"name longer than {JOLIET_MAX} UTF-16 units (Joliet): {n!r}")
    total += len(render_text(person, mails))   # MailsFrom<name>.txt is on the disc too (BRN-1)
    if total > PAYLOAD_LIMIT:
        raise PlanError("payload over 4.5 GB: the planner must split the week (BRN-6)")


def graft_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("=", "\\=")


def stage(plan: dict, work: Path, data_dir: Path, allow_any_device: bool = False) -> int:
    validate(plan, data_dir, allow_any_device)
    person = plan["person_name"]
    root = work / "root"
    root.mkdir(parents=True, exist_ok=True)
    txt = root / text_name(person)
    txt.write_bytes(render_text(person, plan["mails"]))
    pathspecs = [(txt.name, txt)]
    for m in plan["mails"]:
        pathspecs += [(a["name"], Path(a["src"]).resolve()) for a in m.get("attachments") or []]
    with open(work / "graft.list", "w", encoding="utf-8", newline="\n") as f:
        for dest, src in pathspecs:
            f.write(f"/{graft_escape(dest)}={graft_escape(str(src))}\n")
    (work / "label").write_text(plan["label"] + "\n", encoding="ascii")
    (work / "device").write_text(plan["device"] + "\n", encoding="utf-8")
    return sum(src.stat().st_size for _dest, src in pathspecs)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: stage.py PLAN.json WORKDIR", file=sys.stderr)
        return 2
    data_dir = Path(os.environ.get("MAIL_SENTINEL_DATA", "/var/lib/mail-sentinel"))
    allow_any_device = os.environ.get("MS_BURN_TEST") == "1"   # test seam for host/burn/tests only
    try:
        plan = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        print(stage(plan, Path(argv[2]), data_dir, allow_any_device))
    except (PlanError, KeyError, TypeError, ValueError, OSError) as e:
        print(f"invalid plan: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
