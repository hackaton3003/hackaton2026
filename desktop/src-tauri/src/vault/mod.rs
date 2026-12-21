//! VAULT-1..4 (CONTRACT §8): an Obsidian vault of derived data in `$DATA/vault/`.
//!
//! Safety rules (VAULT-2/3):
//! - Only derived data is selected from app.sqlite: scores, style statistics, dates, and
//!   the operator's own names, notes and area names. Subjects, bodies, attachment names,
//!   URLs and display-name hints are never even queried.
//! - The only mail-derived text is the model's `distress_reason_he`, and it goes only
//!   inside a fenced code block whose fence is longer than any backtick run inside it.
//! - Operator text is Markdown-escaped. File names are sanitized.
//! - `.obsidian/community-plugins.json` is `[]`; `.obsidian/plugins/` is never created.
//! - `$DATA/vault` is a stable real directory (the operator's, created by bootstrap; `$DATA`
//!   itself isn't writable by the app). Notes are built in `$DATA/vault/.staging-<n>/`, then
//!   each top-level entry (Index.md, People/, Areas/, Flags/) is renamed into place and the
//!   old one removed. `.obsidian/` stays in place. Errors are logged by the caller and never
//!   block ingest (VAULT-4).

use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::Mutex;
use std::fmt::Write as _;
use std::fs;
use std::path::{Path, PathBuf};

use chrono::{DateTime, Duration, FixedOffset, Local};
use rusqlite::Connection;
use tauri::State;

use crate::state::AppState;
use crate::sty::{self, SignalJson};

pub const MAX_FILE: usize = 80;
const RECENT_MAILS: usize = 20;

/// Sanitize to letters, digits, spaces and `._@-`, at most 80 chars, no leading dots.
pub fn sanitize_file(s: &str) -> String {
    let cleaned: String = s
        .chars()
        .map(|c| if c.is_alphanumeric() || matches!(c, ' ' | '.' | '_' | '@' | '-') { c } else { ' ' })
        .collect();
    let collapsed = cleaned.split_whitespace().collect::<Vec<_>>().join(" ");
    let trimmed = collapsed.trim_start_matches(['.', ' ']).trim_end_matches(['.', ' ']);
    let mut out: String = trimmed.chars().take(MAX_FILE).collect();
    out = out.trim_end_matches(['.', ' ']).to_string();
    if out.is_empty() { "unnamed".into() } else { out }
}

/// Escape operator-written text for Markdown and Obsidian (links, embeds, HTML, tags).
pub fn md_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for c in s.chars() {
        match c {
            '\\' | '`' | '*' | '_' | '[' | ']' | '(' | ')' | '#' | '!' | '|' | '~' | '=' | '$' | '%' | '^' | '{' | '}' | '+' | '-' | '.' | ':' => {
                out.push('\\');
                out.push(c);
            }
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '&' => out.push_str("&amp;"),
            '\r' => {}
            '\n' => out.push(' '),
            c if c.is_control() => {}
            c => out.push(c),
        }
    }
    out
}

/// A fenced code block that its content can't close.
pub fn code_block(content: &str) -> String {
    let mut longest = 0usize;
    let mut run = 0usize;
    for c in content.chars() {
        if c == '`' {
            run += 1;
            longest = longest.max(run);
        } else {
            run = 0;
        }
    }
    let fence = "`".repeat((longest + 1).max(3));
    let body: String = content.chars().filter(|c| *c == '\n' || !c.is_control()).collect();
    format!("{fence}text\n{}\n{fence}\n", body.trim_end_matches('\n'))
}

/// A YAML scalar that is always a plain quoted string (JSON is valid YAML).
fn yaml_str(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into())
}

/// Emails as they go into frontmatter and tables: only address characters.
fn safe_email(s: &str) -> String {
    s.chars().filter(|c| c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | '%' | '+' | '@' | '-')).take(254).collect()
}

/// Hebrew label for a feature (STY-4: signals, never personality words).
pub fn feature_he(f: &str) -> &'static str {
    match f {
        "char_len" => "אורך (תווים)",
        "word_count" => "מספר מילים",
        "avg_sentence_len" => "אורך משפט ממוצע (מילים)",
        "newline_rate" => "שבירות שורה",
        "ratio_he" => "חלק העברית",
        "ratio_ar" => "חלק הערבית",
        "ratio_en" => "חלק האנגלית",
        "punct_rate" => "סימני פיסוק",
        "exclaim_rate" => "סימני קריאה",
        "question_rate" => "סימני שאלה",
        "emoji_rate" => "אימוג'י",
        "upper_ratio" => "אותיות גדולות (לטינית)",
        "has_greeting" => "פתיחה בברכה",
        "has_signoff" => "חתימה",
        "send_hour" => "שעת שליחה",
        "distress" => "מצוקה",
        _ => "מאפיין",
    }
}

fn num(x: f64) -> String {
    if x.fract() == 0.0 && x.abs() < 1e9 { format!("{x:.0}") } else { format!("{x:.3}").trim_end_matches('0').to_string() }
}

#[derive(Debug, Clone)]
struct Person {
    email: String,
    name: Option<String>,
    area_id: Option<String>,
    notes: Option<String>,
    file: String,
}

#[derive(Debug, Clone)]
struct Area {
    id: String,
    name: String,
    file: String,
}

#[derive(Debug, Clone)]
struct MailRow {
    id: String,
    person: String,
    sent_raw: String,
    sent: Option<DateTime<FixedOffset>>,
    /// AREA-3 time base (area::received_at): area levels use this, never `sent`.
    received: Option<DateTime<FixedOffset>>,
    threat: Option<i64>,
    distress: Option<i64>,
    distress_reason: Option<String>,
    distress_trigger: bool,
    style_signals: Option<Vec<SignalJson>>,
    areas: Vec<String>, // area ids from area_hit
    /// AREA-2b fallback: the sender's area when the mail was first ingested (Migration 003).
    profile_area: Option<String>,
    /// INJ-4: family ids of `injection` triggers, from INJ_FAMILIES only (never matched text).
    injection: Vec<&'static str>,
}

/// INJ-1 families (CONTRACT: `keyword` = family id) and their fixed Hebrew names. The DB value
/// comes from the VM's run: only these ids are written, anything else becomes "other".
const INJ_FAMILIES: [(&str, &str); 5] = [
    ("override", "הוראה לעקוף או להתעלם מהכללים"),
    ("score", "הוראה לגבי ציונים או חשיבות"),
    ("role", "התחזות להוראות מערכת או לתפקיד"),
    ("fence", "סימוני גבול או הקשר מזויפים"),
    ("hidden", "טקסט מוסתר או תווי היפוך כיוון"),
];
const INJ_OTHER: (&str, &str) = ("other", "אחר");

fn inj_family(db_value: Option<&str>) -> &'static str {
    INJ_FAMILIES.iter().find(|(id, _)| Some(*id) == db_value).map_or(INJ_OTHER.0, |(id, _)| id)
}

fn inj_label(id: &str) -> &'static str {
    INJ_FAMILIES.iter().find(|(f, _)| *f == id).map_or(INJ_OTHER.1, |(_, he)| he)
}

#[derive(Debug, Default)]
pub struct Stats {
    pub people: usize,
    pub areas: usize,
    pub flags: usize,
}

/// A file name not yet in `used` (case-insensitive): `base`, else `base 2`, `base 3`, ...
/// The base is shortened so the whole name, suffix included, stays within MAX_FILE.
fn unique(base: String, used: &mut HashSet<String>) -> String {
    if used.insert(base.to_lowercase()) {
        return base;
    }
    for n in 2usize.. {
        let suffix = format!(" {n}");
        let keep = MAX_FILE.saturating_sub(suffix.chars().count());
        let stem: String = base.chars().take(keep).collect();
        let name = format!("{}{suffix}", stem.trim_end_matches(['.', ' ']));
        if used.insert(name.to_lowercase()) {
            return name;
        }
    }
    unreachable!()
}

fn load(conn: &Connection, now: DateTime<Local>) -> rusqlite::Result<(Vec<Person>, Vec<Area>, Vec<MailRow>)> {
    let mut used = HashSet::new();
    let mut st = conn.prepare("SELECT email, name, current_area_id, notes_he FROM person ORDER BY email")?;
    let people: Vec<Person> = st
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?, r.get::<_, Option<String>>(2)?, r.get::<_, Option<String>>(3)?)))?
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .map(|(email, name, area_id, notes)| {
            let name = name.filter(|n| !n.trim().is_empty());
            let base = sanitize_file(name.as_deref().unwrap_or(&safe_email(&email)));
            Person { file: unique(base, &mut used), email, name, area_id, notes }
        })
        .collect();

    let mut used = HashSet::new();
    let mut st = conn.prepare("SELECT id, name FROM area ORDER BY name, id")?;
    let areas: Vec<Area> = st
        .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))?
        .collect::<Result<Vec<_>, _>>()?
        .into_iter()
        .map(|(id, name)| Area { file: unique(sanitize_file(&name), &mut used), id, name })
        .collect();

    let mut hits: HashMap<String, Vec<String>> = HashMap::new();
    // Only hits on areas that still exist (CONTRACT §6 area rule): a hit left by a run that
    // read an older areas.json must not keep the mail out of its sender's profile area.
    let mut st = conn.prepare("SELECT h.mail_gmail_id, h.area_id FROM area_hit h JOIN area a ON a.id = h.area_id ORDER BY h.area_id")?;
    for row in st.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))? {
        let (m, a) = row?;
        hits.entry(m).or_default().push(a);
    }
    // Derived columns only: never subject, body_text, headers_text, attachment names, display_name_hint.
    let mut st = conn.prepare(
        "SELECT m.gmail_id, m.person_email, m.original_sent_at, a.threat, a.distress, a.distress_reason_he,
                EXISTS(SELECT 1 FROM important_trigger t WHERE t.mail_gmail_id = m.gmail_id AND t.type = 'distress'),
                f.signals_json, m.internal_date, m.ingested_at,
                (SELECT x.id FROM area x WHERE x.id = m.profile_area_id)
         FROM mail m LEFT JOIN analysis a ON a.mail_gmail_id = m.gmail_id
         LEFT JOIN style_flag f ON f.mail_gmail_id = m.gmail_id",
    )?;
    let mut mails: Vec<MailRow> = st
        .query_map([], |r| {
            let sent_raw: String = r.get(2)?;
            let sig: Option<String> = r.get(7)?;
            Ok(MailRow {
                id: r.get(0)?,
                person: r.get(1)?,
                sent: sty::mail_instant(&sent_raw, r.get(8)?),
                received: crate::area::received_at(r.get(8)?, &sent_raw, &r.get::<_, String>(9)?, now),
                sent_raw,
                threat: r.get(3)?,
                distress: r.get(4)?,
                distress_reason: r.get(5)?,
                distress_trigger: r.get(6)?,
                style_signals: sig.map(|s| serde_json::from_str(&s).unwrap_or_default()),
                areas: Vec::new(),
                profile_area: r.get(10)?,
                injection: Vec::new(),
            })
        })?
        .collect::<Result<_, _>>()?;
    let mut inj: HashMap<String, Vec<&'static str>> = HashMap::new();
    let mut st = conn.prepare("SELECT mail_gmail_id, keyword FROM important_trigger WHERE type = 'injection'")?;
    for row in st.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?)))? {
        let (m, k) = row?;
        let f = inj_family(k.as_deref());
        let v = inj.entry(m).or_default();
        if !v.contains(&f) {
            v.push(f);
        }
    }
    for m in &mut mails {
        m.areas = hits.remove(&m.id).unwrap_or_default();
        m.injection = inj.remove(&m.id).unwrap_or_default();
        m.injection.sort_by_key(|f| INJ_FAMILIES.iter().position(|(id, _)| id == f).unwrap_or(usize::MAX));
    }
    // Newest first: the reverse of STY's order (sty::chrono_key), so undated mails come first.
    mails.sort_by_cached_key(|m| std::cmp::Reverse(sty::chrono_key(m.sent, &m.sent_raw, &m.id)));
    Ok((people, areas, mails))
}

fn local_stamp(m: &MailRow, fmt: &str) -> String {
    m.sent.map(|d| d.with_timezone(&Local).format(fmt).to_string()).unwrap_or_else(|| "0000-00-00 0000".into())
}

/// Render the whole vault in memory: relative path -> content.
fn render(conn: &Connection, now: DateTime<Local>) -> rusqlite::Result<(BTreeMap<PathBuf, String>, Stats)> {
    let (people, areas, mails) = load(conn, now)?;
    let window_h: i64 = sty::setting(conn, "area_window_h", 24i64).clamp(1, 24 * 365);
    let since = now - Duration::hours(window_h);
    let area_by_id: HashMap<&str, &Area> = areas.iter().map(|a| (a.id.as_str(), a)).collect();
    let person_by_email: HashMap<&str, &Person> = people.iter().map(|p| (p.email.as_str(), p)).collect();
    let mut files = BTreeMap::new();
    let mut stats = Stats { people: people.len(), areas: areas.len(), flags: 0 };

    // Flag notes: one per mail with a style flag, a distress trigger or an injection trigger.
    let mut flag_file: HashMap<&str, String> = HashMap::new();
    let mut used = HashSet::new();
    for m in mails.iter().rev() {
        if m.style_signals.is_none() && !m.distress_trigger && m.injection.is_empty() {
            continue;
        }
        let Some(p) = person_by_email.get(m.person.as_str()) else { continue };
        let base = sanitize_file(&format!("{} {}", local_stamp(m, "%Y-%m-%d %H%M"), p.file));
        let file = unique(base, &mut used);
        let mut s = String::new();
        let _ = writeln!(
            s,
            "---\ntype: flag\ndate: {}\nperson: {}\ndistress: {}\ninjection: [{}]\n---\n",
            yaml_str(&local_stamp(m, "%Y-%m-%d %H:%M")),
            yaml_str(&p.file),
            m.distress.map_or("null".into(), |d| d.to_string()),
            m.injection.join(", ")
        );
        let title = if m.style_signals.is_some() {
            "שינוי בדפוס כתיבה"
        } else if m.distress_trigger {
            "מצוקה"
        } else {
            "ניסיון הטעיה"
        };
        let _ = writeln!(s, "# {} {}\n", title, local_stamp(m, "%Y-%m-%d %H:%M"));
        let _ = writeln!(s, "- אדם: [[People/{}]]", p.file);
        let mail_areas: Vec<&Area> = if m.areas.is_empty() {
            p.area_id.as_deref().and_then(|a| area_by_id.get(a)).copied().into_iter().collect()
        } else {
            m.areas.iter().filter_map(|a| area_by_id.get(a.as_str()).copied()).collect()
        };
        for a in &mail_areas {
            let _ = writeln!(s, "- אזור: [[Areas/{}]]{}", a.file, if m.areas.is_empty() { " (מהפרופיל)" } else { "" });
        }
        if let Some(d) = m.distress {
            let _ = writeln!(s, "- מצוקה: {d}/10");
        }
        // INJ-4: only that the trigger fired and its family, never the matched text.
        for f in &m.injection {
            let _ = writeln!(s, "- ניסיון הטעיה: {}", inj_label(f));
        }
        if let Some(sig) = &m.style_signals {
            s.push_str("\n## אותות\n\n| מאפיין | ערך | ערך רגיל | z |\n|---|---|---|---|\n");
            for g in sig.iter().filter(|g| g.z.is_some()) {
                let _ = writeln!(s, "| {} | {} | {} | {} |", feature_he(&g.feature), num(g.value), g.mean.map_or("".into(), num), g.z.map_or("".into(), num));
            }
        }
        if let Some(r) = m.distress_reason.as_deref().filter(|r| !r.trim().is_empty()) {
            s.push_str("\n## נימוק המודל (מצוקה)\n\n");
            s.push_str(&code_block(r));
        }
        files.insert(PathBuf::from(format!("Flags/{file}.md")), s);
        flag_file.insert(m.id.as_str(), file);
        stats.flags += 1;
    }

    // Person notes.
    for p in &people {
        let base: Vec<(String, f64, f64, i64)> = conn
            .prepare("SELECT feature, mean, std, n FROM style_baseline WHERE person_email = ?1")?
            .query_map([&p.email], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?, r.get(3)?)))?
            .collect::<Result<_, _>>()?;
        let baseline_n = base.iter().map(|b| b.3).max().unwrap_or(0);
        let area = p.area_id.as_deref().and_then(|a| area_by_id.get(a));
        let mut s = String::new();
        let _ = writeln!(
            s,
            "---\ntype: person\nemail: {}\nname: {}\ncurrent_area: {}\nbaseline_n: {}\nupdated: {}\n---\n",
            yaml_str(&safe_email(&p.email)),
            p.name.as_deref().map_or("null".into(), |n| yaml_str(&sanitize_file(n))),
            area.map_or("null".into(), |a| yaml_str(&a.file)),
            baseline_n,
            yaml_str(&now.to_rfc3339_opts(chrono::SecondsFormat::Secs, false))
        );
        let _ = writeln!(s, "# {}\n", p.file);
        if let Some(a) = area {
            let _ = writeln!(s, "אזור נוכחי: [[Areas/{}]]\n", a.file);
        }
        if let Some(n) = p.notes.as_deref().filter(|n| !n.trim().is_empty()) {
            s.push_str("## הקשר מהמפעיל\n\n");
            for line in n.lines() {
                let _ = writeln!(s, "> {}", md_escape(line));
            }
            s.push('\n');
        }
        s.push_str("## בסיס כתיבה\n\n");
        if base.is_empty() {
            s.push_str("אין עדיין בסיס\n\n");
        } else {
            let mut base = base;
            base.sort_by_key(|b| sty::stats::FEATURE_KEYS.iter().position(|k| *k == b.0).unwrap_or(usize::MAX));
            s.push_str("| מאפיין | ממוצע | סטיית תקן |\n|---|---|---|\n");
            for (f, mean, std, _) in &base {
                let _ = writeln!(s, "| {} | {} | {} |", feature_he(f), num(*mean), num(*std));
            }
            s.push('\n');
        }
        s.push_str("## מיילים אחרונים\n\n| תאריך | מצוקה | אותות | ניסיון הטעיה | דגל |\n|---|---|---|---|---|\n");
        for m in mails.iter().filter(|m| m.person == p.email).take(RECENT_MAILS) {
            let signals = m
                .style_signals
                .as_ref()
                .map(|v| v.iter().filter(|g| g.z.is_some()).map(|g| feature_he(&g.feature)).collect::<Vec<_>>().join(", "))
                .unwrap_or_default();
            let link = flag_file.get(m.id.as_str()).map(|f| format!("[[Flags/{f}]]")).unwrap_or_default();
            let inj = m.injection.iter().map(|f| inj_label(f)).collect::<Vec<_>>().join(", ");
            let _ = writeln!(s, "| {} | {} | {} | {} | {} |", local_stamp(m, "%Y-%m-%d %H:%M"), m.distress.map_or("".into(), |d| format!("{d}/10")), signals, inj, link);
        }
        files.insert(PathBuf::from(format!("People/{}.md", p.file)), s);
    }

    // Area notes (AREA-2b membership: area hits, otherwise the sender's area when the mail
    // arrived; moving a person later doesn't change past levels).
    for a in &areas {
        let mut level = 0i64;
        let mut count = 0usize;
        let mut linked: Vec<&str> = Vec::new();
        for m in &mails {
            let from_mail = m.areas.iter().any(|x| *x == a.id);
            let from_profile = m.areas.is_empty() && m.profile_area.as_deref() == Some(a.id.as_str());
            if !(from_mail || from_profile) {
                continue;
            }
            if m.received.is_some_and(|d| d >= since) {
                count += 1;
                level = level.max(m.threat.unwrap_or(0));
            }
            if let Some(p) = person_by_email.get(m.person.as_str()) {
                if !linked.contains(&p.file.as_str()) {
                    linked.push(p.file.as_str());
                }
            }
        }
        for p in &people {
            if p.area_id.as_deref() == Some(a.id.as_str()) && !linked.contains(&p.file.as_str()) {
                linked.push(p.file.as_str());
            }
        }
        linked.sort();
        let mut s = String::new();
        let _ = writeln!(s, "---\ntype: area\nlevel: {level}\nmails: {count}\nwindow_h: {window_h}\n---\n");
        let _ = writeln!(s, "# {}\n\n- רמה ({window_h} שעות אחרונות): {level}/10\n- מיילים: {count}\n\n## אנשים\n", md_escape(&a.name));
        for p in linked {
            let _ = writeln!(s, "- [[People/{p}]]");
        }
        files.insert(PathBuf::from(format!("Areas/{}.md", a.file)), s);
    }

    let mut idx = String::new();
    let _ = writeln!(idx, "# Talos\n\nעודכן: {}\n\n## אנשים\n", now.format("%Y-%m-%d %H:%M"));
    for p in &people {
        let _ = writeln!(idx, "- [[People/{}]]", p.file);
    }
    idx.push_str("\n## אזורים\n\n");
    for a in &areas {
        let _ = writeln!(idx, "- [[Areas/{}]]", a.file);
    }
    files.insert(PathBuf::from("Index.md"), idx);
    Ok((files, stats))
}

#[derive(Debug)]
pub enum VaultError {
    Db(rusqlite::Error),
    Io(std::io::Error),
}
impl From<rusqlite::Error> for VaultError {
    fn from(e: rusqlite::Error) -> Self {
        Self::Db(e)
    }
}
impl From<std::io::Error> for VaultError {
    fn from(e: std::io::Error) -> Self {
        Self::Io(e)
    }
}
impl std::fmt::Display for VaultError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Db(e) => write!(f, "vault db: {e}"),
            Self::Io(e) => write!(f, "vault io: {e}"),
        }
    }
}

/// Owner rw, group r, nothing for others: what we write is never world-writable (or readable).
const DIR_MODE: u32 = 0o750;
const FILE_MODE: u32 = 0o640;
const STAGING_PREFIX: &str = ".staging-";
const OLD_PREFIX: &str = ".old-";
/// The top-level entries the app owns inside the vault. Anything else (e.g. the operator's
/// own notes, `.obsidian/` settings) is left alone.
const ENTRIES: [&str; 4] = ["Index.md", "People", "Areas", "Flags"];

fn set_mode(path: &Path, mode: u32) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    fs::set_permissions(path, fs::Permissions::from_mode(mode))
}

fn mkdir(path: &Path) -> std::io::Result<()> {
    fs::create_dir(path)?;
    set_mode(path, DIR_MODE)
}

fn stamp() -> String {
    format!("{}-{}", std::process::id(), Local::now().timestamp_nanos_opt().unwrap_or(0))
}

fn is_real_dir(p: &Path) -> bool {
    fs::symlink_metadata(p).is_ok_and(|m| m.file_type().is_dir())
}

/// A real directory (not a link) owned by the user running the app that neither group nor
/// others can write: only we (or root) can change its entries.
fn private_dir(m: &fs::Metadata) -> bool {
    use std::os::unix::fs::{MetadataExt, PermissionsExt};
    m.file_type().is_dir() && m.permissions().mode() & 0o022 == 0 && Some(m.uid()) == effective_uid()
}

/// Our effective uid: Linux gives /proc/self the process's euid (std has no geteuid).
fn effective_uid() -> Option<u32> {
    use std::os::unix::fs::MetadataExt;
    fs::metadata("/proc/self").ok().map(|m| m.uid())
}

fn remove_any(p: &Path) {
    match fs::symlink_metadata(p) {
        Ok(m) if m.file_type().is_dir() => {
            let _ = fs::remove_dir_all(p);
        }
        Ok(_) => {
            let _ = fs::remove_file(p);
        }
        Err(_) => {}
    }
}

/// VAULT-3: `.obsidian/community-plugins.json` = `[]`, written atomically in place. The rest of
/// `.obsidian/` (the operator's workspace and graph settings) is kept; `plugins/` is never created.
fn ensure_obsidian(target: &Path) -> std::io::Result<()> {
    let dir = target.join(".obsidian");
    match fs::symlink_metadata(&dir) {
        Ok(m) if m.file_type().is_dir() => {}
        Ok(_) => return Err(std::io::Error::other(".obsidian is not a directory")),
        Err(_) => mkdir(&dir)?,
    }
    let tmp = dir.join(format!(".community-plugins.json.{}", stamp()));
    fs::write(&tmp, "[]")?;
    set_mode(&tmp, FILE_MODE)?;
    fs::rename(&tmp, dir.join("community-plugins.json")).inspect_err(|_| remove_any(&tmp))
}

#[cfg(test)]
thread_local! {
    /// Test hook: make the swap fail just before this entry is moved into place.
    pub(crate) static FAIL_SWAP_AT: std::cell::Cell<Option<&'static str>> = const { std::cell::Cell::new(None) };
}

/// Clean up after a crash. A `.old-*` dir holds entries that were moved aside: any whose
/// name is missing from the vault is put back first (the swap died between the two renames).
///
/// The restore renames by path (std has no renameat). That is safe because it only runs when
/// both the vault dir and the `.old-*` dir are real dirs owned by the user running the app and
/// not writable by group or others: then only that same user could swap a path between the
/// check and the rename. Otherwise leftovers are only deleted (`remove_dir_all` doesn't follow
/// symlinks) and the next rebuild writes fresh entries.
fn recover_leftovers(target: &Path) {
    let Ok(rd) = fs::read_dir(target) else { return };
    let owner = fs::symlink_metadata(target).ok().filter(private_dir).map(|m| {
        use std::os::unix::fs::MetadataExt;
        m.uid()
    });
    for e in rd.flatten() {
        let n = e.file_name().to_string_lossy().to_string();
        let restorable = owner.is_some_and(|uid| {
            use std::os::unix::fs::MetadataExt;
            fs::symlink_metadata(e.path()).is_ok_and(|m| private_dir(&m) && m.uid() == uid)
        });
        if n.starts_with(OLD_PREFIX) && restorable {
            for name in ENTRIES {
                let (aside, dst) = (e.path().join(name), target.join(name));
                if fs::symlink_metadata(&aside).is_ok() && fs::symlink_metadata(&dst).is_err() {
                    let _ = fs::rename(&aside, &dst);
                }
            }
        }
        if n.starts_with(STAGING_PREFIX) || n.starts_with(OLD_PREFIX) {
            remove_any(&e.path());
        }
    }
}

/// One entry of the swap: whether the previous entry was put aside in `old`, and whether the
/// new one is in place, so a failure can be undone.
struct Moved {
    name: &'static str,
    aside: bool,
    installed: bool,
}

/// Undo a partial swap, newest first: remove what we installed, put the old entry back.
/// Returns false if something could not be restored (then `old` must be kept).
fn roll_back(moved: &[Moved], target: &Path, old: &Path) -> bool {
    let mut ok = true;
    for m in moved.iter().rev() {
        let dst = target.join(m.name);
        if m.aside {
            // rename replaces a file atomically; a dir we installed has to go first.
            if m.installed && is_real_dir(&dst) {
                remove_any(&dst);
            }
            ok &= fs::rename(old.join(m.name), &dst).is_ok();
        } else if m.installed {
            remove_any(&dst);
        }
    }
    ok
}

/// Write `files` (paths relative to the vault) into `target`, which must be an existing
/// real directory: build in a staging dir inside it, then move each top-level entry in.
/// All or nothing: if any entry can't be moved, the ones already swapped are put back, and the
/// previous entries in `.old-*` are deleted only after the whole swap succeeded.
fn write_and_swap(files: &BTreeMap<PathBuf, String>, target: &Path) -> std::io::Result<()> {
    if !is_real_dir(target) {
        return Err(std::io::Error::other(format!("vault dir {} is missing or not a directory", target.display())));
    }
    recover_leftovers(target);
    // VAULT-3 before anything else: if plugins can't be pinned off, don't swap in new notes.
    ensure_obsidian(target)?;
    let st = stamp();
    let staging = target.join(format!("{STAGING_PREFIX}{st}"));
    let old = target.join(format!("{OLD_PREFIX}{st}"));
    let built = (|| -> std::io::Result<()> {
        mkdir(&staging)?;
        for name in ENTRIES.iter().filter(|n| !n.ends_with(".md")) {
            mkdir(&staging.join(name))?;
        }
        for (rel, content) in files {
            // Every relative path is ours: a fixed top-level entry plus a sanitized name.
            let top = rel.components().next().and_then(|c| c.as_os_str().to_str()).unwrap_or("");
            if !ENTRIES.contains(&top) || !rel.components().all(|c| matches!(c, std::path::Component::Normal(_))) {
                return Err(std::io::Error::other(format!("unexpected vault path {}", rel.display())));
            }
            let path = staging.join(rel);
            fs::write(&path, content)?;
            set_mode(&path, FILE_MODE)?;
        }
        mkdir(&old)
    })();
    if let Err(e) = built {
        remove_any(&staging);
        remove_any(&old);
        return Err(e);
    }
    let mut moved: Vec<Moved> = Vec::new();
    let swapped = (|| -> std::io::Result<()> {
        for name in ENTRIES {
            let new = staging.join(name);
            let dst = target.join(name);
            if !new.exists() {
                continue;
            }
            let exists = fs::symlink_metadata(&dst).is_ok();
            let is_file = name.ends_with(".md") && exists && !is_real_dir(&dst);
            if is_file {
                // Keep a second link to the old file, so the rename below stays an atomic replace.
                fs::hard_link(&dst, old.join(name))?;
            } else if exists {
                fs::rename(&dst, old.join(name))?; // move the old dir (or a planted link) aside
            }
            moved.push(Moved { name, aside: exists, installed: false });
            #[cfg(test)]
            if FAIL_SWAP_AT.with(|f| f.get()) == Some(name) {
                return Err(std::io::Error::other("injected swap failure"));
            }
            fs::rename(&new, &dst)?;
            moved.last_mut().expect("just pushed").installed = true;
        }
        Ok(())
    })();
    remove_any(&staging);
    match swapped {
        Ok(()) => {
            remove_any(&old);
            Ok(())
        }
        Err(e) => {
            if roll_back(&moved, target, &old) {
                remove_any(&old);
            } else {
                log::error!("vault swap failed and could not be fully undone; old entries kept in {}", old.display());
            }
            Err(e)
        }
    }
}

/// One rebuild at a time: render, write and swap happen under this lock, so a manual
/// rebuild can't swap in older data after an ingest rebuild, or prune a dir being written.
static VAULT_LOCK: Mutex<()> = Mutex::new(());

fn vault_lock() -> std::sync::MutexGuard<'static, ()> {
    VAULT_LOCK.lock().unwrap_or_else(|p| p.into_inner())
}

/// Lock order is always the DB first, then the vault lock (ingest calls `rebuild` while it
/// holds the DB), so the two can't deadlock.
pub fn rebuild_into(conn: &Connection, target: &Path) -> Result<Stats, VaultError> {
    let _guard = vault_lock();
    let (files, stats) = render(conn, Local::now())?;
    write_and_swap(&files, target)?;
    Ok(stats)
}

/// Called by B after each ingest commits (CONTRACT §6 step 5). B logs an `Err`; it never
/// blocks ingest or warnings (VAULT-4).
pub fn rebuild(conn: &Connection) -> Result<(), String> {
    let s = rebuild_into(conn, &crate::paths::vault_dir()).map_err(|e| e.to_string())?;
    log::info!("vault rebuilt: {} people, {} areas, {} flags", s.people, s.areas, s.flags);
    Ok(())
}

/// The DB lock is held only while rendering; the vault lock covers render, write and swap.
#[tauri::command(rename_all = "snake_case")]
pub async fn rebuild_vault(state: State<'_, AppState>) -> Result<(), String> {
    let c = state.conn()?;
    let _guard = vault_lock(); // DB, then vault: same order as ingest
    let (files, _) = render(&c, Local::now()).map_err(|e| VaultError::from(e).to_string())?;
    drop(c); // the DB is free again; the vault lock keeps a newer rebuild waiting until we swap
    write_and_swap(&files, &crate::paths::vault_dir()).map_err(|e| VaultError::from(e).to_string())
}

#[cfg(test)]
mod tests;
