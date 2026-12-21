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
//! - The vault is built in a fresh generation dir and swapped in atomically: `$DATA/vault`
//!   is a symlink to `.vault-gen-<n>`, replaced with one rename(2). Errors are logged by the
//!   caller and never block ingest (VAULT-4).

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
    threat: Option<i64>,
    distress: Option<i64>,
    distress_reason: Option<String>,
    distress_trigger: bool,
    style_signals: Option<Vec<SignalJson>>,
    areas: Vec<String>, // area ids from area_hit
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

fn load(conn: &Connection) -> rusqlite::Result<(Vec<Person>, Vec<Area>, Vec<MailRow>)> {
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
    let mut st = conn.prepare("SELECT mail_gmail_id, area_id FROM area_hit ORDER BY area_id")?;
    for row in st.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))? {
        let (m, a) = row?;
        hits.entry(m).or_default().push(a);
    }
    // Derived columns only: never subject, body_text, headers_text, attachment names, display_name_hint.
    let mut st = conn.prepare(
        "SELECT m.gmail_id, m.person_email, m.original_sent_at, a.threat, a.distress, a.distress_reason_he,
                EXISTS(SELECT 1 FROM important_trigger t WHERE t.mail_gmail_id = m.gmail_id AND t.type = 'distress'),
                f.signals_json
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
                sent: DateTime::parse_from_rfc3339(&sent_raw).ok(),
                sent_raw,
                threat: r.get(3)?,
                distress: r.get(4)?,
                distress_reason: r.get(5)?,
                distress_trigger: r.get(6)?,
                style_signals: sig.map(|s| serde_json::from_str(&s).unwrap_or_default()),
                areas: Vec::new(),
            })
        })?
        .collect::<Result<_, _>>()?;
    for m in &mut mails {
        m.areas = hits.remove(&m.id).unwrap_or_default();
    }
    // Newest first, one total order: real instant (unparseable dates last), raw text, id.
    mails.sort_by_cached_key(|m| (std::cmp::Reverse((m.sent.map(|d| d.timestamp_micros()), m.sent_raw.clone())), m.id.clone()));
    Ok((people, areas, mails))
}

fn local_stamp(m: &MailRow, fmt: &str) -> String {
    m.sent.map(|d| d.with_timezone(&Local).format(fmt).to_string()).unwrap_or_else(|| "0000-00-00 0000".into())
}

/// Render the whole vault in memory: relative path -> content.
fn render(conn: &Connection, now: DateTime<Local>) -> rusqlite::Result<(BTreeMap<PathBuf, String>, Stats)> {
    let (people, areas, mails) = load(conn)?;
    let window_h: i64 = sty::setting(conn, "area_window_h", 24i64).clamp(1, 24 * 365);
    let since = now - Duration::hours(window_h);
    let area_by_id: HashMap<&str, &Area> = areas.iter().map(|a| (a.id.as_str(), a)).collect();
    let person_by_email: HashMap<&str, &Person> = people.iter().map(|p| (p.email.as_str(), p)).collect();
    let mut files = BTreeMap::new();
    let mut stats = Stats { people: people.len(), areas: areas.len(), flags: 0 };

    // Flag notes: one per mail with a style flag or a distress trigger.
    let mut flag_file: HashMap<&str, String> = HashMap::new();
    let mut used = HashSet::new();
    for m in mails.iter().rev() {
        if m.style_signals.is_none() && !m.distress_trigger {
            continue;
        }
        let Some(p) = person_by_email.get(m.person.as_str()) else { continue };
        let base = sanitize_file(&format!("{} {}", local_stamp(m, "%Y-%m-%d %H%M"), p.file));
        let file = unique(base, &mut used);
        let mut s = String::new();
        let _ = writeln!(s, "---\ntype: flag\ndate: {}\nperson: {}\ndistress: {}\n---\n", yaml_str(&local_stamp(m, "%Y-%m-%d %H:%M")), yaml_str(&p.file), m.distress.map_or("null".into(), |d| d.to_string()));
        let _ = writeln!(s, "# {} {}\n", if m.style_signals.is_some() { "שינוי בדפוס כתיבה" } else { "מצוקה" }, local_stamp(m, "%Y-%m-%d %H:%M"));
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
        s.push_str("## מיילים אחרונים\n\n| תאריך | מצוקה | אותות | דגל |\n|---|---|---|---|\n");
        for m in mails.iter().filter(|m| m.person == p.email).take(RECENT_MAILS) {
            let signals = m
                .style_signals
                .as_ref()
                .map(|v| v.iter().filter(|g| g.z.is_some()).map(|g| feature_he(&g.feature)).collect::<Vec<_>>().join(", "))
                .unwrap_or_default();
            let link = flag_file.get(m.id.as_str()).map(|f| format!("[[Flags/{f}]]")).unwrap_or_default();
            let _ = writeln!(s, "| {} | {} | {} | {} |", local_stamp(m, "%Y-%m-%d %H:%M"), m.distress.map_or("".into(), |d| format!("{d}/10")), signals, link);
        }
        files.insert(PathBuf::from(format!("People/{}.md", p.file)), s);
    }

    // Area notes (AREA-2b membership: area hits, otherwise the sender's current area).
    for a in &areas {
        let mut level = 0i64;
        let mut count = 0usize;
        let mut linked: Vec<&str> = Vec::new();
        for m in &mails {
            let from_mail = m.areas.iter().any(|x| *x == a.id);
            let from_profile = m.areas.is_empty() && person_by_email.get(m.person.as_str()).and_then(|p| p.area_id.as_deref()) == Some(a.id.as_str());
            if !(from_mail || from_profile) {
                continue;
            }
            if m.sent.is_some_and(|d| d >= since) {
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
    let _ = writeln!(idx, "# Mail Sentinel\n\nעודכן: {}\n\n## אנשים\n", now.format("%Y-%m-%d %H:%M"));
    for p in &people {
        let _ = writeln!(idx, "- [[People/{}]]", p.file);
    }
    idx.push_str("\n## אזורים\n\n");
    for a in &areas {
        let _ = writeln!(idx, "- [[Areas/{}]]", a.file);
    }
    files.insert(PathBuf::from("Index.md"), idx);
    files.insert(PathBuf::from(".obsidian/community-plugins.json"), "[]".into());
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

const GEN_PREFIX: &str = ".vault-gen-";
/// Generations kept on disk: the live one and the one before it.
const KEEP_GENERATIONS: usize = 2;
/// Owner rw, group r, nothing for others: the vault is never world-writable (or readable).
const DIR_MODE: u32 = 0o750;
const FILE_MODE: u32 = 0o640;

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

/// Write `files` into a new generation dir next to `target`, then point `target` at it.
fn write_and_swap(files: &BTreeMap<PathBuf, String>, target: &Path) -> std::io::Result<()> {
    let parent = target.parent().ok_or_else(|| std::io::Error::other("vault path has no parent"))?;
    let base = target.file_name().ok_or_else(|| std::io::Error::other("vault path has no name"))?.to_string_lossy().to_string();
    fs::create_dir_all(parent)?;
    let gen_name = format!("{GEN_PREFIX}{}", stamp());
    let gen = parent.join(&gen_name);
    let link_tmp = parent.join(format!(".{base}-link-{}", stamp()));
    let result = (|| -> std::io::Result<()> {
        mkdir(&gen)?;
        for (rel, content) in files {
            let path = gen.join(rel);
            // Every relative path is ours (fixed folders + sanitized names): no `..`, no root.
            debug_assert!(rel.components().all(|c| matches!(c, std::path::Component::Normal(_))));
            let mut dir = gen.clone();
            for comp in rel.parent().into_iter().flat_map(|p| p.components()) {
                dir.push(comp);
                if !dir.exists() {
                    mkdir(&dir)?;
                }
            }
            fs::write(&path, content)?;
            set_mode(&path, FILE_MODE)?;
        }
        carry_obsidian_settings(target, &gen);
        std::os::unix::fs::symlink(&gen_name, &link_tmp)?;
        let meta = fs::symlink_metadata(target);
        if meta.as_ref().is_ok_and(|m| m.is_dir()) {
            // A real directory from an older layout: move it aside once (not atomic, one time only).
            let old = parent.join(format!(".{base}-old-{}", stamp()));
            fs::rename(target, &old)?;
            fs::rename(&link_tmp, target)?;
            let _ = fs::remove_dir_all(&old);
        } else {
            fs::rename(&link_tmp, target)?; // atomic replace of the symlink
        }
        Ok(())
    })();
    if result.is_err() {
        let _ = fs::remove_file(&link_tmp);
        let _ = fs::remove_dir_all(&gen);
        return result;
    }
    // Keep the generation the link points to now (ours, unless a racing writer swapped since).
    let current = fs::read_link(target).ok().map(|p| p.to_string_lossy().to_string());
    prune_generations(parent, &gen_name, current.as_deref());
    Ok(())
}

/// Carry the operator's Obsidian settings (workspace, graph, appearance) into the new
/// generation, so a rebuild doesn't reset them. Regular files only (no symlinks), never
/// `plugins/` or `community-plugins.json` (VAULT-3), at most 2 levels deep, best effort.
fn carry_obsidian_settings(target: &Path, gen: &Path) {
    fn copy_dir(src: &Path, dst: &Path, depth: usize) {
        let Ok(rd) = fs::read_dir(src) else { return };
        for entry in rd.flatten() {
            let name = entry.file_name();
            let name_s = name.to_string_lossy();
            if name_s == "plugins" || name_s == "community-plugins.json" {
                continue;
            }
            let Ok(ft) = entry.file_type() else { continue }; // lstat: symlinks are not followed
            let to = dst.join(&name);
            if ft.is_file() {
                if !to.exists() && fs::copy(entry.path(), &to).is_ok() {
                    let _ = set_mode(&to, FILE_MODE);
                }
            } else if ft.is_dir() && depth > 0 && (to.exists() || mkdir(&to).is_ok()) {
                copy_dir(&entry.path(), &to, depth - 1);
            }
        }
    }
    let Ok(meta) = fs::symlink_metadata(target) else { return };
    let old = if meta.file_type().is_symlink() {
        match fs::read_link(target) {
            Ok(l) if l.components().count() == 1 => target.with_file_name(l), // our own `.vault-gen-*`
            _ => return,
        }
    } else if meta.is_dir() {
        target.to_path_buf()
    } else {
        return;
    };
    let src = old.join(".obsidian");
    let dst = gen.join(".obsidian");
    if fs::symlink_metadata(&src).is_ok_and(|m| m.is_dir()) && (dst.exists() || mkdir(&dst).is_ok()) {
        copy_dir(&src, &dst, 2);
    }
}

/// Keep the newest `KEEP_GENERATIONS` generation dirs (the live one always), remove the rest,
/// including leftovers from a crash. Generation names sort by creation time.
fn prune_generations(parent: &Path, live: &str, current: Option<&str>) {
    let Ok(rd) = fs::read_dir(parent) else { return };
    let mut gens: Vec<(std::time::SystemTime, String)> = rd
        .flatten()
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().to_string();
            let meta = e.metadata().ok()?;
            (name.starts_with(GEN_PREFIX) && meta.is_dir() && name != live && Some(name.as_str()) != current).then(|| (meta.modified().unwrap_or(std::time::UNIX_EPOCH), name))
        })
        .collect();
    gens.sort();
    let keep_old = KEEP_GENERATIONS.saturating_sub(1);
    let drop_n = gens.len().saturating_sub(keep_old);
    for (_, name) in gens.into_iter().take(drop_n) {
        let _ = fs::remove_dir_all(parent.join(name));
    }
}

/// Build the vault into `target` (e.g. `$DATA/vault`). Returns what was written.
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
