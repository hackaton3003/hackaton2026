#!/usr/bin/env python3
"""Stage one disc of a burn plan: write MailsFrom<name>.txt and the xorriso path list (PRD §8, §8.1).

    stage.py PLAN.json WORKDIR

PLAN.json must be $DATA/app/burn/<plan_id>.json, its own plan_id. Called by host/burn.sh. Reads the plan that the desktop app's burn module wrote (docs/CONTRACT.md §7),
validates it, and writes:
  WORKDIR/root/MailsFrom<name>.txt   UTF-8 with BOM, CRLF line endings, mails in date order
  WORKDIR/att/<n>                    a private copy of each attachment, checked against its sha256
  WORKDIR/graft.list                 one xorriso pathspec per line: <name on disc>=<file on disk>
  WORKDIR/label                      the disc label (already checked against ^[A-Za-z0-9_]{1,16}$)
  WORKDIR/device                     the burner device
It prints the payload size in bytes. Each attachment is copied into the work dir while its sha256 is
computed, and the copy is what goes on the disc: what is checked is what is burned, so a file changed
in the run folder after analysis can't end up on a disc whose mails then count as burned (BRN-8). A
4.5 GB week needs 4.5 GB of free space for the copies. Nothing here parses mail: the headers and body
come pre-extracted from the VM (run.sqlite), and attachment bytes are only hashed and copied.

Plan file, version 1 (one plan = one disc; a split week is one plan per disc, BRN-6):
{
  "version": 1,
  "plan_id": "20261221T101500Z-1",
  "label": "NOA_W51",                      // BRN-3, exactly as the operator typed it
  "device": "/dev/sr0",                    // /dev/sr<n> only
  "week_start": "2026-12-13",              // the Sunday; every mail must be in this week (BRN-2)
  "person_name": "נועה",                   // the name used in file names: sanitized, shortened if needed
  "mails": [                               // the mails on this disc, ascending original send time
    {"gmail_id": "18c...", "original_sent_at": "2026-12-13T09:41:00+02:00",   // operator local time
     "headers_text": "Delivered-To: ...\\r\\nReceived: ...", "body_text": "...",
     "attachments": [                      // MIME order; numbered per type across the whole disc
       {"src": "/var/lib/mail-sentinel/runs/<run>/attachments/<id>/0", "type_group": "Image",
        "name": "Image1Fromנועה.jpg", "size": 2048, "sha256": "<64 hex, from run.sqlite>"}]}
  ]
}
Name rules (the app's planner makes them, this script re-checks them):
  - sanitize = drop / \\ : * ? " < > | ; and every Unicode "C*" (control, format, surrogate, private,
    unassigned) character, then trim spaces and dots at both ends;
  - attachment names are <Type><n>From<name>.<ext> (or without .<ext>), n counting each type from 1
    in mail order across the disc; <ext> is [a-z0-9]{1,10} and never eml (no .eml files, §8.1); an
    extension Windows acts on (BRN-11, WINDOWS_ACTIVE) must carry ".bin" after it, e.g. File3From<name>.url.bin;
  - every name is at most 103 UTF-16 units (Joliet with -joliet-long) and unique ignoring case
    (Windows and Joliet are case-insensitive).
Attachment sources: src must be exactly $DATA/runs/<run_id>/attachments/<gmail_id>/<idx> for the mail
it belongs to (CONTRACT §2), a regular file, with no symlink below runs/ and no control character. Its
size and sha256 must match the plan, i.e. what the VM recorded in run.sqlite.
Disc text: a header or body line that is exactly ========== or starts with "mail FROM:" gets one
leading space (BRN-10), so mail content can't fake a block. Lookalikes count too (PRD BRN-10): every
Default_Ignorable_Code_Point and U+2800 are ignored, so is every other Cf and Cc character (except
whitespace such as a tab), and so is leading or trailing Unicode whitespace;
"mail" and "FROM" may be separated by any whitespace, FROM may be followed by whitespace, the colon may
be ":" or the fullwidth "：". U+2028, U+2029 and U+0085 are line breaks (written as CRLF), and each line
is checked on its own. The line itself is otherwise unchanged.
Exit status: 0 = staged; 2 = the plan is invalid (message on stderr).
"""
import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path

PAYLOAD_LIMIT = 4_500_000_000          # BRN-1: about 4.5 GB of usable payload per DVD±R
JOLIET_MAX = 103                       # UTF-16 units per name with -joliet-long
LABEL_RE = re.compile(r"[A-Za-z0-9_]{1,16}")
DEVICE_RE = re.compile(r"/dev/sr[0-9]{1,2}")              # optical drives only: never a disk (BRN-9)
PLAN_ID_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z-[0-9]{1,6}")  # the app's <UTC time>-<n>
SHA256_RE = re.compile(r"[0-9a-f]{64}")
EXT_RE = re.compile(r"[a-z0-9]{1,10}")                     # §8.1: the original extension, lower-cased
# BRN-11: extensions Windows acts on when a folder is browsed or a file clicked. The PRD's list, the same
# as plan.rs's (a test compares the two).
WINDOWS_ACTIVE = frozenset({
    "url", "lnk", "scf", "exe", "hta", "js", "vbs", "bat", "cmd", "ps1", "scr", "pif", "com", "msi", "jar",
    "wsf", "reg", "cpl", "library-ms", "search-ms", "website", "theme", "themepack", "vbe", "jse", "wsh",
    "msc", "chm", "diagcab", "inf", "xll",
})
# BRN-10: what is ignored when a line is checked. Unicode's Default_Ignorable_Code_Point (the ranges of
# DerivedCoreProperties.txt, which unicodedata does not expose) plus U+2800 (Braille blank).
DEFAULT_IGNORABLE = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
    (0x2800, 0x2800),
)
IGNORABLE_RE = re.compile("[" + "".join(f"\\U{a:08x}-\\U{b:08x}" for a, b in DEFAULT_IGNORABLE) + "]")
# Unicode White_Space (not Python's \s, which also takes \x1c-\x1f)
WS = "[\t\n\v\f\r \x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]"
WS_RE = re.compile(WS)
EDGE_WS_RE = re.compile(f"^{WS}+|{WS}+$")
BLOCK_START_RE = re.compile(f"mail{WS}+FROM{WS}*[:\uff1a]")   # BRN-10: "mail FROM:", "mail  FROM :", "mail FROM："
LINE_BREAK_RE = re.compile("\r\n|\r|\n|\u2028|\u2029|\u0085")
TYPES = ("Image", "Video", "PDF", "File")
COUNT_WORDS = {"Image": "pictures", "Video": "videos", "PDF": "PDFs", "File": "other files"}
FORBIDDEN = set('/\\:*?"<>|;')         # Windows-forbidden, plus ';' which Joliet forbids
SEPARATOR = "=========="
BLOCK_START = "mail FROM:"
RUN_ID_RE = re.compile(r"[0-9]{8}T[0-9]{6}Z")          # CONTRACT §2: UTC YYYYMMDDTHHMMSSZ
GMAIL_ID_RE = re.compile(r"[A-Za-z0-9_.-]{1,128}")    # the same pattern as the app's ingest (ingest.rs)
IDX_RE = re.compile(r"[0-9]{1,4}")
BOM = b"\xef\xbb\xbf"


class PlanError(ValueError):
    pass


def sanitize(name: str) -> str:
    # control, format, private-use and unassigned (C*), and the line and paragraph separators (Zl, Zp)
    kept = "".join(
        c for c in name
        if c not in FORBIDDEN and not unicodedata.category(c).startswith("C") and unicodedata.category(c) not in ("Zl", "Zp")
    )
    return kept.strip(" .")


def utf16_len(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def text_name(person_name: str) -> str:
    return f"MailsFrom{person_name}.txt"


def crlf(s: str) -> list[str]:
    """Split on any line ending (lone \\n, lone \\r, \\r\\n, U+2028, U+2029, U+0085) so the file has CRLF only."""
    return LINE_BREAK_RE.split(s)


def fakes_a_block(line: str) -> bool:
    """BRN-10: would this line pass for a block boundary? Default-ignorable characters and U+2800 don't
    count, nor does whitespace at either end; see BLOCK_START_RE for the "mail FROM:" forms."""
    key = IGNORABLE_RE.sub("", line)
    # every other format (Cf) and control (Cc) character is ignored too (U+FFF9..FFFB, \x1c, \x00, ...),
    # except those that are Unicode whitespace (\t, \v, \f): "mail\tFROM:" is still the block start
    key = "".join(c for c in key if unicodedata.category(c) not in ("Cf", "Cc") or WS_RE.match(c))
    key = EDGE_WS_RE.sub("", key)
    return key == SEPARATOR or BLOCK_START_RE.match(key) is not None


def escape_content(lines: list[str]) -> list[str]:
    """BRN-10: a header or body line that could fake a block boundary gets one leading space."""
    return [" " + ln if fakes_a_block(ln) else ln for ln in lines]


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
    lines += escape_content(crlf(mail["headers_text"].rstrip("\r\n")))
    lines += ["", "THE MAIL ITSELF"]
    lines += escape_content(crlf(mail["body_text"].strip("\r\n")))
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


def has_control(s: str) -> bool:
    return any(unicodedata.category(c).startswith("C") for c in s)


def attachment_source(raw: object, gmail_id: str, runs: Path) -> tuple[Path, tuple[int, int, int]]:
    """Check an attachment's src and return (path, (st_dev, st_ino, st_size)).

    src must be exactly $DATA/runs/<run_id>/attachments/<gmail_id>/<idx> (CONTRACT §2) for this mail, with
    no control characters (a newline would add a line to graft.list) and no symlink anywhere below runs/,
    so a plan can't point at eml/*.eml, run.sqlite, the Gmail token or any other file.
    """
    if not isinstance(raw, str) or not raw or has_control(raw):
        raise PlanError(f"attachment src is empty or has control characters: {raw!r}")
    src = Path(raw)
    parts = src.parts
    if (not src.is_absolute() or len(parts) < 5 or parts[-3] != "attachments"
            or not RUN_ID_RE.fullmatch(parts[-4]) or parts[-2] != gmail_id or not IDX_RE.fullmatch(parts[-1])):
        raise PlanError(f"attachment src must be runs/<run_id>/attachments/{gmail_id}/<idx>: {raw!r}")
    if Path(*parts[:-4]).resolve() != runs:
        raise PlanError(f"attachment src must be under {runs}: {raw!r}")
    real = runs.joinpath(*parts[-4:])
    if real.resolve() != real:  # a symlinked run, attachments, mail folder or file
        raise PlanError(f"attachment src must not go through a symlink: {raw!r}")
    try:
        before = os.lstat(real)
    except OSError as e:
        raise PlanError(f"attachment src can't be read: {raw!r}") from e
    if not stat.S_ISREG(before.st_mode):  # checked before opening: a FIFO would block open() forever
        raise PlanError(f"attachment src is not a regular file: {raw!r}")
    try:  # O_NONBLOCK: if it was swapped for a FIFO since lstat, open() still returns at once
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as e:
        raise PlanError(f"attachment src can't be opened: {raw!r}") from e
    try:
        st = os.fstat(fd)
    finally:
        os.close(fd)
    ident = (st.st_dev, st.st_ino, st.st_size)
    if not stat.S_ISREG(st.st_mode) or ident != (before.st_dev, before.st_ino, before.st_size):
        raise PlanError(f"attachment src changed while it was checked: {raw!r}")
    return real, ident


def check_device(device: object) -> None:
    """/dev/sr<n> only (BRN-9). There is no test switch: host/burn/tests run copies with a stand-in verify."""
    if not isinstance(device, str) or not DEVICE_RE.fullmatch(device):
        raise PlanError("device must be /dev/sr<n>")


def week_of(sent: datetime) -> date:
    """The Sunday that starts the week of this local send time (BRN-2)."""
    day = sent.date()
    return day - timedelta(days=(day.weekday() + 1) % 7)


def validate(plan: dict, data_dir: Path) -> list[tuple[str, Path, tuple, str]]:
    """Check the plan; return the disc's attachments as (name on disc, path, (dev, ino, size), sha256)."""
    if plan.get("version") != 1:
        raise PlanError("unsupported plan version")
    if not LABEL_RE.fullmatch(plan.get("label") or ""):
        raise PlanError("label must match ^[A-Za-z0-9_]{1,16}$ (BRN-3)")
    if not isinstance(plan.get("plan_id"), str) or not PLAN_ID_RE.fullmatch(plan["plan_id"]):
        raise PlanError("plan_id must be <YYYYMMDDTHHMMSSZ>-<n>")
    check_device(plan.get("device"))
    try:
        week = date.fromisoformat(plan.get("week_start") or "")
    except (TypeError, ValueError) as e:
        raise PlanError("week_start must be YYYY-MM-DD") from e
    if week.weekday() != 6:
        raise PlanError("week_start must be a Sunday (BRN-2)")
    person = plan.get("person_name") or ""
    if not person or not isinstance(person, str) or sanitize(person) != person:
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
    files: list[tuple[str, Path, tuple, str]] = []
    runs = (data_dir / "runs").resolve()
    seen: set[str] = set()
    for m in mails:
        if week_of(datetime.fromisoformat(m["original_sent_at"])) != week:
            raise PlanError(f"mail {m.get('gmail_id')!r} is not in the week of {week} (BRN-2)")
        gid = m.get("gmail_id")
        if not isinstance(gid, str) or not GMAIL_ID_RE.fullmatch(gid) or gid in (".", ".."):
            raise PlanError(f"bad gmail_id {gid!r}")
        if gid in seen:
            raise PlanError(f"mail {gid!r} is twice in the plan")
        seen.add(gid)
        if not isinstance(m.get("headers_text"), str) or not isinstance(m.get("body_text"), str):
            raise PlanError(f"mail {m.get('gmail_id')}: headers_text and body_text are required")
        for a in m.get("attachments") or []:
            t, name = a.get("type_group"), a.get("name") or ""
            if t not in TYPES:
                raise PlanError(f"bad type_group {t!r}")
            counters[t] += 1
            stem = f"{t}{counters[t]}From{person}"
            ext = name[len(stem) + 1:] if name.startswith(stem + ".") else None
            plain = ext is not None and EXT_RE.fullmatch(ext) and ext != "eml" and ext not in WINDOWS_ACTIVE
            neutral = ext is not None and ext.endswith(".bin") and ext[:-4] in WINDOWS_ACTIVE   # BRN-11
            # no extension of its own, but the person's name may end in one ("Dan.exe"): then .bin as well
            tail_active = "." in stem and stem.rsplit(".", 1)[1].lower() in WINDOWS_ACTIVE
            bare = (name == stem and not tail_active) or (tail_active and name == stem + ".bin")
            if not (bare or plain or neutral):
                raise PlanError(f"attachment name {name!r} should be {stem}[.ext] (numbered across the disc; "
                                f"ext [a-z0-9]{{1,10}}, not eml; Windows-active extensions end in .bin)")
            if sanitize(name) != name or has_control(name):
                raise PlanError(f"attachment name {name!r} is not sanitized")
            if name.casefold() in names:
                raise PlanError(f"duplicate name on disc: {name!r}")
            names.add(name.casefold())
            originals.append(name)
            want = a.get("size")
            if not isinstance(want, int) or isinstance(want, bool) or want < 0:
                raise PlanError(f"attachment {name!r} needs an integer size from the planner")
            src, ident = attachment_source(a.get("src"), gid, runs)
            if ident[2] != want:
                raise PlanError(f"attachment size changed: {a.get('src')!r}")
            sha = a.get("sha256")
            if not isinstance(sha, str) or not SHA256_RE.fullmatch(sha):
                raise PlanError(f"attachment {name!r} needs its sha256 from run.sqlite (64 lower-case hex)")
            files.append((name, src, ident, sha))
            total += want
    for n in originals:
        if utf16_len(n) > JOLIET_MAX:
            raise PlanError(f"name longer than {JOLIET_MAX} UTF-16 units (Joliet): {n!r}")
    total += len(render_text(person, mails))   # MailsFrom<name>.txt is on the disc too (BRN-1)
    if total > PAYLOAD_LIMIT:
        raise PlanError("payload over 4.5 GB: the planner must split the week (BRN-6)")
    return files


def graft_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("=", "\\=")


def copy_checked(src: Path, ident: tuple, want_sha: str, dest: Path) -> None:
    """Copy the file validate() checked into dest, and require its size and sha256 to match the plan.

    The copy, not the run-folder file, goes on the disc, so the bytes checked here are the bytes burned
    and read back (BRN-8). The source is opened without following symlinks and must still be the same
    regular file (device, inode) that validate() saw.
    """
    try:
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_NOCTTY)
    except OSError as e:
        raise PlanError(f"attachment can't be opened: {str(src)!r}") from e
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or (st.st_dev, st.st_ino) != ident[:2]:
            raise PlanError(f"attachment changed after validation: {str(src)!r}")
        h, n = hashlib.sha256(), 0
        with open(dest, "xb") as out:
            while chunk := f.read(1 << 20):
                h.update(chunk)
                out.write(chunk)
                n += len(chunk)
    if n != ident[2] or h.hexdigest() != want_sha:
        dest.unlink()
        raise PlanError(f"attachment content differs from run.sqlite (size or sha256): {str(src)!r}")


def stage(plan: dict, work: Path, data_dir: Path) -> int:
    files = validate(plan, data_dir)
    person = plan["person_name"]
    root = work / "root"
    root.mkdir(parents=True, exist_ok=True)
    att = work / "att"
    att.mkdir(exist_ok=True)
    txt = root / text_name(person)
    txt.write_bytes(render_text(person, plan["mails"]))
    pathspecs = [(txt.name, txt)]
    for i, (name, src, ident, sha) in enumerate(files):
        copy_checked(src, ident, sha, att / str(i))
        pathspecs.append((name, att / str(i)))
    for dest, src in pathspecs:  # validate() already refused these; the graft list is line-based
        if "\n" in dest or "\n" in str(src) or "\r" in dest or "\r" in str(src):
            raise PlanError(f"line break in a path: {dest!r}")
    with open(work / "graft.list", "w", encoding="utf-8", newline="\n") as f:
        f.writelines(f"/{graft_escape(dest)}={graft_escape(str(src))}\n" for dest, src in pathspecs)
    (work / "label").write_text(plan["label"] + "\n", encoding="ascii")
    (work / "device").write_text(plan["device"] + "\n", encoding="utf-8")
    return txt.stat().st_size + sum(ident[2] for _name, _src, ident, _sha in files)


def private(st: os.stat_result) -> bool:
    """Ours, with no group or other write bit: $DATA/app is group-writable for the mailsentinel user."""
    return st.st_uid == os.getuid() and not st.st_mode & 0o022


def plan_file_ok(plan_path: Path, data_dir: Path) -> bool:
    """$DATA/app/burn/<name>.json, a regular file, not a symlink, and it and the burn dir are ours only."""
    burn = data_dir / "app" / "burn"
    try:
        st, dst = os.lstat(plan_path), os.lstat(burn)
    except OSError:
        return False
    return (stat.S_ISREG(st.st_mode) and stat.S_ISDIR(dst.st_mode) and private(st) and private(dst)
            and plan_path.suffix == ".json" and plan_path.parent.resolve() == burn.resolve())


def plan_location_ok(plan_path: Path, plan: dict, data_dir: Path) -> bool:
    """The plan is $DATA/app/burn/<its plan_id>.json (plan_file_ok), named after its own plan_id."""
    return plan_file_ok(plan_path, data_dir) and plan_path.name == f"{plan.get('plan_id')}.json"


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: stage.py PLAN.json WORKDIR", file=sys.stderr)
        return 2
    data_dir = Path(os.environ.get("MAIL_SENTINEL_DATA") or "/var/lib/mail-sentinel")
    if not data_dir.is_absolute():
        print("invalid plan: MAIL_SENTINEL_DATA must be an absolute path", file=sys.stderr)
        return 2
    try:
        plan_path = Path(argv[1])
        if not plan_file_ok(plan_path, data_dir):  # before reading it
            raise PlanError("the plan must be $DATA/app/burn/<plan_id>.json, the operator's own")
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        if not isinstance(plan, dict) or not plan_location_ok(plan_path, plan, data_dir):
            raise PlanError("the plan must be $DATA/app/burn/<plan_id>.json, the operator's own")
        print(stage(plan, Path(argv[2]), data_dir))
    except (PlanError, KeyError, TypeError, ValueError, OSError) as e:
        print(f"invalid plan: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
