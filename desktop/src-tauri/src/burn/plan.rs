//! Disc planner (PRD §8, §8.1, BRN-1/2/4/6; spec docs/specs/track-C.md §5.3). Pure: no I/O.
//!
//! Takes one person's mails of one week (already chosen by the caller) and splits them into discs:
//! whole mails in send order, at most `limit` payload bytes per disc, attachments named
//! `<Type><n>From<name>[.<ext>]` with `n` counted per type from 1 on each disc.
//! `host/burn/stage.py` checks every rule again before anything is burned, so the two must agree;
//! a test runs stage.py on a plan from here.

use chrono::{DateTime, FixedOffset};
use serde::Serialize;

/// BRN-1: about 4.5 GB of usable payload per DVD±R. The same number as stage.py's PAYLOAD_LIMIT.
pub const PAYLOAD_LIMIT: u64 = 4_500_000_000;
/// UTF-16 units per name with `xorriso -joliet-long`. The same as stage.py's JOLIET_MAX.
pub const JOLIET_MAX: usize = 103;
pub const TYPES: [&str; 4] = ["Image", "Video", "PDF", "File"];
/// The burner (PRD §11 checklist).
pub const DEVICE: &str = "/dev/sr0";
/// BRN-3: at most 16 characters, the most Windows shows for a disc name (PO, 2026-12-21).
pub const LABEL_MAX: usize = 16;
/// The longest suffix a name can get: "Image"/"Video" (5) + up to 4 digits + "From" (4) + "." and an
/// extension of up to 10 (11) + ".bin" (4, BRN-11). The disc name is cut to fit beside it, the same for
/// every week and every disc, so the discs of a split week always match (B's names are at most 64
/// characters).
const NAME_SUFFIX_MAX: usize = 5 + 4 + 4 + 11 + 4;
pub const NAME_MAX_UNITS: usize = JOLIET_MAX - NAME_SUFFIX_MAX;
const BOM_BYTES: u64 = 3;
/// Fixed lines of one text block (from, date, count, "Details Gmail Added", "THE MAIL ITSELF",
/// separator, blank lines, their CRLFs): about 200 bytes, rounded up.
const BLOCK_OVERHEAD: u64 = 512;

/// One attachment as the app stores it (CONTRACT §6 `attachment`).
#[derive(Debug, Clone, PartialEq)]
pub struct SrcAttachment {
    pub idx: i64,
    pub original_name: String,
    pub mime_declared: Option<String>,
    pub mime_sniffed: Option<String>,
    pub type_group: String,
    pub size: u64,
    /// Absolute: `$DATA/runs/<run_id>/attachments/<gmail_id>/<idx>`.
    pub path: String,
    /// From run.sqlite: stage.py burns a copy only if its content still has this hash (BRN-8).
    pub sha256: String,
}

/// One mail as the app stores it (CONTRACT §6 `mail`), with its attachments.
#[derive(Debug, Clone, PartialEq)]
pub struct SrcMail {
    pub gmail_id: String,
    /// ISO 8601 with offset, operator local time (CONTRACT §4).
    pub original_sent_at: String,
    pub headers_text: String,
    pub body_text: String,
    pub attachments: Vec<SrcAttachment>,
}

/// Plan file attachment, stage.py v1 format.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct DiscAttachment {
    pub src: String,
    pub type_group: String,
    pub name: String,
    pub size: u64,
    pub sha256: String,
}

/// Plan file mail, stage.py v1 format.
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct DiscMail {
    pub gmail_id: String,
    pub original_sent_at: String,
    pub headers_text: String,
    pub body_text: String,
    pub attachments: Vec<DiscAttachment>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Disc {
    pub mails: Vec<DiscMail>,
    /// Upper bound of the payload: attachments plus the estimated MailsFrom<name>.txt.
    pub bytes: u64,
}

#[derive(Debug, Clone, PartialEq)]
pub struct WeekPlan {
    /// The name used on the disc: sanitized, shortened to fit Joliet. The same on every disc of the week.
    pub person_name: String,
    pub discs: Vec<Disc>,
}

/// The plan file `host/burn.sh` gets (one disc). Written by start_burn.
#[derive(Debug, Clone, Serialize)]
pub struct PlanFile<'a> {
    pub version: u32,
    pub plan_id: &'a str,
    pub label: &'a str,
    pub device: &'a str,
    /// The Sunday, `YYYY-MM-DD`: stage.py checks every mail is in this week (BRN-2).
    pub week_start: &'a str,
    pub person_name: &'a str,
    pub mails: &'a [DiscMail],
}

#[derive(Debug, Clone, PartialEq)]
pub enum PlanError {
    /// PER-3: no name, or nothing left after sanitizing.
    Unnamed,
    NoMails,
    /// A single mail whose payload is over the limit: it can't be burned on any disc.
    MailTooLarge { gmail_id: String, bytes: u64 },
    BadTypeGroup { gmail_id: String, type_group: String },
    BadSentAt { gmail_id: String },
    /// BRN-3: the label must match `^[A-Za-z0-9_]{1,16}$`, used exactly as typed.
    BadLabel,
}

/// BRN-3, the same rule as stage.py's LABEL_RE. The UI shows the Hebrew text for `bad_label`.
pub fn check_label(label: &str) -> Result<(), PlanError> {
    let ok = (1..=LABEL_MAX).contains(&label.len()) && label.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'_');
    if ok { Ok(()) } else { Err(PlanError::BadLabel) }
}

impl std::fmt::Display for PlanError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            PlanError::Unnamed => write!(f, "unnamed: the person needs a name before burning (PER-3)"),
            PlanError::NoMails => write!(f, "no_mails: nothing to burn in this week"),
            PlanError::MailTooLarge { gmail_id, bytes } => {
                write!(f, "mail_too_large:{gmail_id}: {bytes} bytes doesn't fit on one disc")
            }
            PlanError::BadTypeGroup { gmail_id, type_group } => {
                write!(f, "bad_type_group:{gmail_id}: {type_group:?}")
            }
            PlanError::BadSentAt { gmail_id } => write!(f, "bad_sent_at:{gmail_id}"),
            PlanError::BadLabel => write!(f, "bad_label: Latin letters, digits and _, 1 to {LABEL_MAX} characters"),
        }
    }
}

// ---- names ------------------------------------------------------------------------------------

/// Unicode format characters (Cf). Rust has no general-category table in std, so the list is
/// written out (Unicode 15). Python's `unicodedata` in stage.py is the final check.
fn is_format(c: char) -> bool {
    matches!(c as u32,
        0x00AD | 0x0600..=0x0605 | 0x061C | 0x06DD | 0x070F | 0x0890..=0x0891 | 0x08E2 | 0x180E
        | 0x200B..=0x200F | 0x202A..=0x202E | 0x2060..=0x2064 | 0x2066..=0x206F | 0xFEFF
        | 0xFFF9..=0xFFFB | 0x110BD | 0x110CD | 0x13430..=0x1343F | 0x1BCA0..=0x1BCA3
        | 0x1D173..=0x1D17A | 0xE0001 | 0xE0020..=0xE007F)
}

/// Private use (Co) and noncharacters (part of Cn).
fn is_private_or_nonchar(c: char) -> bool {
    let u = c as u32;
    matches!(u, 0xE000..=0xF8FF | 0xF0000..=0xFFFFD | 0x100000..=0x10FFFD | 0xFDD0..=0xFDEF)
        || (u & 0xFFFE) == 0xFFFE
}

/// The stage.py rule: drop `/ \ : * ? " < > | ;` and control, format and private-use characters,
/// then trim spaces and dots at both ends. (Unassigned code points, the rest of Cn, aren't known
/// here; stage.py refuses them, which fails safe.)
pub fn sanitize(name: &str) -> String {
    let kept: String = name
        .chars()
        .filter(|&c| !"/\\:*?\"<>|;\u{2028}\u{2029}".contains(c) && !c.is_control() && !is_format(c) && !is_private_or_nonchar(c))
        .collect();
    kept.trim_matches([' ', '.']).to_string()
}

pub fn utf16_len(s: &str) -> usize {
    s.encode_utf16().count()
}

pub fn text_name(person_name: &str) -> String {
    format!("MailsFrom{person_name}.txt")
}

/// Cuts `name` to at most `max_units` UTF-16 units, at a code point boundary (a surrogate pair is
/// never split), then trims the spaces and dots that may now end it.
pub fn shorten(name: &str, max_units: usize) -> String {
    let mut out = String::new();
    let mut units = 0;
    for c in name.chars() {
        if units + c.len_utf16() > max_units {
            break;
        }
        units += c.len_utf16();
        out.push(c);
    }
    out.trim_end_matches([' ', '.']).to_string()
}

// ---- extensions -------------------------------------------------------------------------------

/// MIME type -> extension, for attachments whose own extension is missing or not kept.
const MIME_EXT: &[(&str, &str)] = &[
    ("image/jpeg", "jpg"),
    ("image/png", "png"),
    ("image/gif", "gif"),
    ("video/mp4", "mp4"),
    ("video/quicktime", "mov"),
    ("application/pdf", "pdf"),
    ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
    ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "pptx"),
    ("application/zip", "zip"),
    ("text/plain", "txt"),
];

/// BRN-11: extensions Windows acts on when a folder is browsed or a file is clicked (the PRD's list).
/// An attachment with one of them keeps its name with `.bin` appended. The same list as stage.py's.
pub const WINDOWS_ACTIVE: [&str; 31] = [
    "url", "lnk", "scf", "exe", "hta", "js", "vbs", "bat", "cmd", "ps1", "scr", "pif", "com", "msi", "jar",
    "wsf", "reg", "cpl", "library-ms", "search-ms", "website", "theme", "themepack", "vbe", "jse", "wsh",
    "msc", "chm", "diagcab", "inf", "xll",
];

pub fn is_windows_active(e: &str) -> bool {
    WINDOWS_ACTIVE.contains(&e)
}

fn ok_ext(e: &str) -> bool {
    (1..=10).contains(&e.len()) && e.bytes().all(|b| b.is_ascii_lowercase() || b.is_ascii_digit()) && e != "eml"
}

/// The original extension, lower-cased, if it is `[a-z0-9]{1,10}` and not `eml` (§8.1: no .eml
/// files on the disc); otherwise one from the sniffed, then the declared MIME type; otherwise none.
pub fn extension(a: &SrcAttachment) -> Option<String> {
    if let Some((_, e)) = a.original_name.rsplit_once('.') {
        let e = e.to_lowercase();
        if ok_ext(&e) || is_windows_active(&e) {
            return Some(e);
        }
    }
    for mime in [&a.mime_sniffed, &a.mime_declared].into_iter().flatten() {
        let m = mime.split(';').next().unwrap_or("").trim().to_ascii_lowercase();
        if let Some((_, e)) = MIME_EXT.iter().find(|(k, _)| *k == m) {
            return Some((*e).to_string());
        }
    }
    None
}

// ---- sizes ------------------------------------------------------------------------------------

/// An upper bound of one mail's block in MailsFrom<name>.txt. Content lines become CRLF and some
/// get a BRN-10 space, which at worst about doubles the text; 3x leaves room, so stage.py never
/// refuses a plan for its size.
fn text_estimate(person_name: &str, m: &SrcMail, att_names: &[String]) -> u64 {
    let content = (m.headers_text.len() + m.body_text.len()) as u64;
    let names: u64 = att_names.iter().map(|n| n.len() as u64 + 2).sum();
    3 * content + BLOCK_OVERHEAD + person_name.len() as u64 + names
}

// ---- the plan ---------------------------------------------------------------------------------

/// Plans one week for one person. `mails` are the mails to burn (the caller picks unburned or all,
/// BRN-4/5); they are sorted here by send instant, then gmail_id.
pub fn plan_week(person_name: Option<&str>, mut mails: Vec<SrcMail>, limit: u64) -> Result<WeekPlan, PlanError> {
    let name = sanitize(person_name.unwrap_or(""));
    if name.is_empty() {
        return Err(PlanError::Unnamed);
    }
    if mails.is_empty() {
        return Err(PlanError::NoMails);
    }
    let mut keyed = Vec::with_capacity(mails.len());
    for m in mails.drain(..) {
        let t: DateTime<FixedOffset> = DateTime::parse_from_rfc3339(&m.original_sent_at)
            .map_err(|_| PlanError::BadSentAt { gmail_id: m.gmail_id.clone() })?;
        let mut m = m;
        m.attachments.sort_by_key(|a| a.idx);
        for a in &m.attachments {
            if !TYPES.contains(&a.type_group.as_str()) {
                return Err(PlanError::BadTypeGroup { gmail_id: m.gmail_id.clone(), type_group: a.type_group.clone() });
            }
        }
        keyed.push((t, m));
    }
    keyed.sort_by(|(ta, a), (tb, b)| ta.cmp(tb).then_with(|| a.gmail_id.cmp(&b.gmail_id)));
    let mails: Vec<SrcMail> = keyed.into_iter().map(|(_, m)| m).collect();

    let name = shorten(&name, NAME_MAX_UNITS);
    if name.is_empty() {
        return Err(PlanError::Unnamed);
    }

    let mut discs: Vec<Disc> = Vec::new();
    let mut cur: Vec<&SrcMail> = Vec::new();
    let mut cur_bytes = BOM_BYTES;
    for m in &mails {
        // Names here only size the text block; the final numbering is per disc, below.
        let est_names: Vec<String> = m.attachments.iter().map(|a| attachment_name(a, 9_999, &name)).collect();
        let bytes = text_estimate(&name, m, &est_names) + m.attachments.iter().map(|a| a.size).sum::<u64>();
        if BOM_BYTES + bytes > limit {
            return Err(PlanError::MailTooLarge { gmail_id: m.gmail_id.clone(), bytes });
        }
        if cur_bytes + bytes > limit {
            discs.push(build_disc(&name, &cur, cur_bytes));
            cur.clear();
            cur_bytes = BOM_BYTES;
        }
        cur.push(m);
        cur_bytes += bytes;
    }
    discs.push(build_disc(&name, &cur, cur_bytes));
    Ok(WeekPlan { person_name: name, discs })
}

fn attachment_name(a: &SrcAttachment, n: usize, person_name: &str) -> String {
    match extension(a) {
        // BRN-11: kept, but Windows must not open, run or fetch icons for it: ".bin" after the extension
        Some(e) if is_windows_active(&e) => format!("{}{n}From{person_name}.{e}.bin", a.type_group),
        Some(e) => format!("{}{n}From{person_name}.{e}", a.type_group),
        // no extension of its own: the name must not end in one Windows acts on either ("Dan.exe")
        None if person_name.rsplit_once('.').is_some_and(|(_, last)| is_windows_active(&last.to_lowercase())) => {
            format!("{}{n}From{person_name}.bin", a.type_group)
        }
        None => format!("{}{n}From{person_name}", a.type_group),
    }
}

/// One disc: `n` counts each type from 1 in mail order, attachments in idx order (§8.1).
fn build_disc(person_name: &str, mails: &[&SrcMail], bytes: u64) -> Disc {
    let mut counters = [0usize; 4];
    let mails = mails
        .iter()
        .map(|m| DiscMail {
            gmail_id: m.gmail_id.clone(),
            original_sent_at: m.original_sent_at.clone(),
            headers_text: m.headers_text.clone(),
            body_text: m.body_text.clone(),
            attachments: m
                .attachments
                .iter()
                .map(|a| {
                    let t = TYPES.iter().position(|t| *t == a.type_group).unwrap();
                    counters[t] += 1;
                    DiscAttachment {
                        src: a.path.clone(),
                        type_group: a.type_group.clone(),
                        name: attachment_name(a, counters[t], person_name),
                        size: a.size,
                        sha256: a.sha256.clone(),
                    }
                })
                .collect(),
        })
        .collect();
    Disc { mails, bytes }
}

#[cfg(test)]
mod tests {
    use super::*;

    pub(crate) fn att(idx: i64, name: &str, t: &str, size: u64) -> SrcAttachment {
        SrcAttachment {
            idx,
            original_name: name.into(),
            mime_declared: None,
            mime_sniffed: None,
            type_group: t.into(),
            size,
            path: format!("/data/runs/20261221T100000Z/attachments/g/{idx}"),
            sha256: format!("{idx:064x}"),
        }
    }

    pub(crate) fn mail(id: &str, at: &str, atts: Vec<SrcAttachment>) -> SrcMail {
        SrcMail {
            gmail_id: id.into(),
            original_sent_at: at.into(),
            headers_text: "From: x".into(),
            body_text: "hello".into(),
            attachments: atts,
        }
    }

    fn names(d: &Disc) -> Vec<String> {
        d.mails.iter().flat_map(|m| m.attachments.iter().map(|a| a.name.clone())).collect()
    }

    #[test]
    fn numbering_per_type_across_the_disc_in_mail_and_idx_order() {
        let mails = vec![
            // given out of order: sorting is by send instant
            mail("b", "2026-12-15T10:00:00+02:00", vec![att(1, "x.PNG", "Image", 1), att(0, "y.pdf", "PDF", 1)]),
            mail("a", "2026-12-14T10:00:00+02:00", vec![att(0, "a.jpg", "Image", 1), att(1, "b.docx", "File", 1)]),
            mail("c", "2026-12-16T10:00:00+02:00", vec![att(0, "c.jpg", "Image", 1), att(1, "d", "File", 1)]),
        ];
        let p = plan_week(Some("נועה"), mails, PAYLOAD_LIMIT).unwrap();
        assert_eq!(p.discs.len(), 1);
        let d = &p.discs[0];
        assert_eq!(d.mails.iter().map(|m| m.gmail_id.as_str()).collect::<Vec<_>>(), ["a", "b", "c"]);
        assert_eq!(
            names(d),
            [
                "Image1Fromנועה.jpg", "File1Fromנועה.docx", // mail a
                "PDF1Fromנועה.pdf", "Image2Fromנועה.png",   // mail b: idx 0 then 1, extension lower-cased
                "Image3Fromנועה.jpg", "File2Fromנועה",      // mail c: no extension
            ]
        );
    }

    #[test]
    fn windows_active_extensions_get_bin_appended() {
        let mails = vec![mail(
            "a",
            "2026-12-14T10:00:00+02:00",
            vec![
                att(0, "evil.URL", "File", 1),
                att(1, "setup.exe", "File", 1),
                att(2, "folder.library-ms", "File", 1),
                att(3, "x.search-ms", "File", 1),
                att(4, "already.bin", "File", 1),
                att(5, "note.pdf", "PDF", 1),
                att(6, "run.ps1.txt", "File", 1), // the last extension counts: txt
                att(7, "doc.js.", "File", 1),     // nothing after the last dot: no extension
            ],
        )];
        let p = plan_week(Some("Dan"), mails, PAYLOAD_LIMIT).unwrap();
        assert_eq!(
            names(&p.discs[0]),
            [
                "File1FromDan.url.bin", "File2FromDan.exe.bin", "File3FromDan.library-ms.bin",
                "File4FromDan.search-ms.bin", "File5FromDan.bin", "PDF1FromDan.pdf", "File6FromDan.txt",
                "File7FromDan",
            ]
        );
        for e in WINDOWS_ACTIVE {
            assert!(is_windows_active(e), "{e}");
        }
        assert_eq!(WINDOWS_ACTIVE.len(), 31, "the PRD's list (BRN-11)");
        assert!(!is_windows_active("pdf") && !is_windows_active("bin") && !is_windows_active("URL"));
    }

    #[test]
    fn a_person_name_ending_in_a_windows_extension_gets_bin_too() {
        let mails = vec![mail("a", "2026-12-14T10:00:00+02:00", vec![att(0, "noext", "File", 1), att(1, "x.pdf", "PDF", 1)])];
        let p = plan_week(Some("Dan.EXE"), mails, PAYLOAD_LIMIT).unwrap();
        assert_eq!(names(&p.discs[0]), ["File1FromDan.EXE.bin", "PDF1FromDan.EXE.pdf"]);
    }

    #[test]
    fn the_longest_names_still_fit_joliet() {
        let long = "ש".repeat(NAME_MAX_UNITS);
        let name = sanitize(&long);
        let a = att(0, &format!("x.{}", "library-ms"), "Image", 1);
        let n = attachment_name(&a, 9999, &name);
        assert!(n.encode_utf16().count() <= JOLIET_MAX, "{} units", n.encode_utf16().count());
        let b = att(1, "x.abcdefghij", "Video", 1);
        assert!(attachment_name(&b, 9999, &name).encode_utf16().count() <= JOLIET_MAX);
    }

    #[test]
    fn sort_is_by_instant_not_text() {
        // 09:30+00:00 is later than 10:00+02:00 (08:00 UTC), although its text sorts first
        let mails = vec![
            mail("late", "2026-12-14T09:30:00+00:00", vec![]),
            mail("early", "2026-12-14T10:00:00+02:00", vec![]),
        ];
        let p = plan_week(Some("Dan"), mails, PAYLOAD_LIMIT).unwrap();
        assert_eq!(p.discs[0].mails[0].gmail_id, "early");
    }

    #[test]
    fn split_keeps_whole_mails_and_restarts_numbering() {
        let big = 1_000_000;
        let mails: Vec<SrcMail> = (0..5)
            .map(|i| mail(&format!("m{i}"), &format!("2026-12-1{}T10:00:00+02:00", 3 + i), vec![
                att(0, "p.jpg", "Image", big),
                att(1, "q.jpg", "Image", big),
            ]))
            .collect();
        // room for two mails (2 MB + text each) per disc, not three
        let limit = 2 * (2 * big + 2_000) + 100;
        let p = plan_week(Some("Dan"), mails, limit).unwrap();
        let per_disc: Vec<Vec<&str>> =
            p.discs.iter().map(|d| d.mails.iter().map(|m| m.gmail_id.as_str()).collect()).collect();
        assert_eq!(per_disc, [vec!["m0", "m1"], vec!["m2", "m3"], vec!["m4"]]);
        for d in &p.discs {
            assert!(d.bytes <= limit);
            assert_eq!(names(d)[0], "Image1FromDan.jpg", "each disc numbers from 1");
        }
        assert_eq!(names(&p.discs[0]), ["Image1FromDan.jpg", "Image2FromDan.jpg", "Image3FromDan.jpg", "Image4FromDan.jpg"]);
    }

    #[test]
    fn a_mail_over_the_limit_is_named() {
        let mails = vec![mail("ok", "2026-12-14T10:00:00+02:00", vec![]),
                         mail("huge", "2026-12-15T10:00:00+02:00", vec![att(0, "v.mp4", "Video", 5_000_000_000)])];
        match plan_week(Some("Dan"), mails, PAYLOAD_LIMIT) {
            Err(PlanError::MailTooLarge { gmail_id, .. }) => assert_eq!(gmail_id, "huge"),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn exactly_at_the_limit_fits() {
        let m = mail("a", "2026-12-14T10:00:00+02:00", vec![att(0, "f.bin", "File", 1000)]);
        let est = BOM_BYTES + text_estimate("Dan", &m, &["File9999FromDan.bin".into()]) + 1000;
        assert_eq!(plan_week(Some("Dan"), vec![m.clone()], est).unwrap().discs.len(), 1);
        assert!(matches!(plan_week(Some("Dan"), vec![m], est - 1), Err(PlanError::MailTooLarge { .. })));
    }

    #[test]
    fn unnamed_and_empty() {
        let m = || vec![mail("a", "2026-12-14T10:00:00+02:00", vec![])];
        assert_eq!(plan_week(None, m(), PAYLOAD_LIMIT), Err(PlanError::Unnamed));
        assert_eq!(plan_week(Some("  "), m(), PAYLOAD_LIMIT), Err(PlanError::Unnamed));
        assert_eq!(plan_week(Some("..//??"), m(), PAYLOAD_LIMIT), Err(PlanError::Unnamed));
        assert_eq!(plan_week(Some("Dan"), vec![], PAYLOAD_LIMIT), Err(PlanError::NoMails));
    }

    #[test]
    fn bad_type_group_and_time() {
        let m = mail("a", "2026-12-14T10:00:00+02:00", vec![att(0, "x", "Audio", 1)]);
        assert!(matches!(plan_week(Some("Dan"), vec![m], PAYLOAD_LIMIT), Err(PlanError::BadTypeGroup { .. })));
        let m = mail("a", "2026-12-14 10:00", vec![]);
        assert!(matches!(plan_week(Some("Dan"), vec![m], PAYLOAD_LIMIT), Err(PlanError::BadSentAt { .. })));
    }

    #[test]
    fn sanitize_matches_stage_py() {
        assert_eq!(sanitize("a/b\\c:d*e?f\"g<h>i|j;k"), "abcdefghijk");
        assert_eq!(sanitize("x\u{0}y\u{1f}z\u{7f}"), "xyz");
        assert_eq!(sanitize("\u{202e}evil\u{200f}"), "evil");
        assert_eq!(sanitize("  .נועה כהן.. "), "נועה כהן");
        assert_eq!(sanitize("a\u{e000}b\u{fffe}c"), "abc");
        assert_eq!(sanitize("..."), "");
        assert_eq!(sanitize("a\u{2028}b\u{2029}c\u{85}d"), "abcd"); // Zl, Zp (and NEL, a control)
    }

    #[test]
    fn name_is_shortened_to_the_joliet_limit_without_splitting_a_surrogate() {
        let long = "א".repeat(120);
        let mails = vec![mail("a", "2026-12-14T10:00:00+02:00", vec![att(0, "f.abcdefghij", "Image", 1)])];
        let p = plan_week(Some(&long), mails, PAYLOAD_LIMIT).unwrap();
        assert_eq!(utf16_len(&p.person_name), NAME_MAX_UNITS);
        // the worst name: 4-digit counter and the longest extension with BRN-11's ".bin" after it
        let worst = format!("Image9999From{}.library-ms.bin", p.person_name);
        assert_eq!(utf16_len(&worst), JOLIET_MAX);
        for n in names(&p.discs[0]).iter().chain([&text_name(&p.person_name)]) {
            assert!(utf16_len(n) <= JOLIET_MAX, "{n}");
        }
        // a 64-character name (B's maximum) is never cut
        let max_b = "ש".repeat(64);
        let mails = vec![mail("a", "2026-12-14T10:00:00+02:00", vec![])];
        assert_eq!(plan_week(Some(&max_b), mails, PAYLOAD_LIMIT).unwrap().person_name, max_b);
        // emoji are 2 UTF-16 units: cutting at an odd limit must not keep half of one
        assert_eq!(shorten(&"😀".repeat(10), 5), "😀😀");
        assert_eq!(shorten("ab. c", 4), "ab"); // trailing dot and space trimmed after the cut
    }

    #[test]
    fn short_names_are_kept_and_shared_by_every_disc() {
        let mails: Vec<SrcMail> = (0..3)
            .map(|i| mail(&format!("m{i}"), &format!("2026-12-1{}T10:00:00+02:00", 3 + i), vec![att(0, "p.jpg", "Image", 1_000)]))
            .collect();
        let p = plan_week(Some("נועה"), mails, 3_000).unwrap();
        assert_eq!(p.person_name, "נועה");
        assert!(p.discs.len() > 1);
    }

    #[test]
    fn extensions() {
        let mut a = att(0, "Report.PDF", "PDF", 1);
        assert_eq!(extension(&a).as_deref(), Some("pdf"));
        a.original_name = "fwd.eml".into(); // never .eml on the disc (§8.1)
        assert_eq!(extension(&a), None);
        a.mime_sniffed = Some("message/rfc822".into());
        assert_eq!(extension(&a), None);
        a.original_name = "photo.jpeg?x=1".into(); // not [a-z0-9]{1,10}: fall back to the MIME type
        a.mime_sniffed = Some("image/jpeg".into());
        assert_eq!(extension(&a).as_deref(), Some("jpg"));
        a.original_name = "noext".into();
        a.mime_sniffed = None;
        a.mime_declared = Some("Application/PDF; name=x".into());
        assert_eq!(extension(&a).as_deref(), Some("pdf"));
        a.original_name = "a.verylongextension".into();
        a.mime_declared = None;
        assert_eq!(extension(&a), None);
        a.original_name = "שם.פדף".into(); // non-Latin extension
        assert_eq!(extension(&a), None);
    }

    #[test]
    fn plan_file_json_matches_stage_py_v1() {
        let p = plan_week(Some("Dan"), vec![mail("a", "2026-12-14T10:00:00+02:00", vec![att(0, "x.jpg", "Image", 7)])],
                          PAYLOAD_LIMIT).unwrap();
        let f = PlanFile { version: 1, plan_id: "20261221T101500Z-1", label: "DAN_W51", device: DEVICE,
                           week_start: "2026-12-13", person_name: &p.person_name, mails: &p.discs[0].mails };
        let v: serde_json::Value = serde_json::to_value(&f).unwrap();
        assert_eq!(v["version"], 1);
        assert_eq!(v["device"], "/dev/sr0");
        assert_eq!(v["week_start"], "2026-12-13");
        assert_eq!(v["mails"][0]["attachments"][0],
                   serde_json::json!({"src": "/data/runs/20261221T100000Z/attachments/g/0", "type_group": "Image",
                                      "name": "Image1FromDan.jpg", "size": 7, "sha256": format!("{:064x}", 0)}));
    }

    #[test]
    fn label_rule_is_brn3() {
        for ok in ["A", "NOA_W51", "abcdefghij012345"] {
            assert_eq!(check_label(ok), Ok(()), "{ok}");
        }
        for bad in ["", "abcdefghij0123456", "NOA W51", "נועה", "x-y", "x.y", "x\n", "é"] {
            assert_eq!(check_label(bad), Err(PlanError::BadLabel), "{bad:?}");
        }
        assert!(PlanError::BadLabel.to_string().starts_with("bad_label:"));
    }
}
