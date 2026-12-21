//! Areas (track D, PRD §12.2, AREA-1..4).
//! AREA-1: `list_areas` / `set_areas` keep the `area` and `area_alias` tables and
//! `config/areas.json` (CONTRACT §3) in step. B's profile form calls `list_areas()` and reads
//! `id` and `name` from each entry.

use std::collections::{BTreeSet, HashSet};
use std::path::Path;

use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use serde_json::json;
use tauri::State;

use crate::configfiles;
use crate::paths;
use crate::state::AppState;

/// Same shape as one entry of config/areas.json (CONTRACT §3).
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct Area {
    /// `^a[0-9]+$`; empty for a new area (the app assigns the id).
    #[serde(default)]
    pub id: String,
    pub name: String,
    #[serde(default)]
    pub aliases: Vec<String>,
}

pub const MAX_NAME: usize = 100;
pub const MAX_ALIAS: usize = 100;
pub const MAX_ALIASES: usize = 30;
pub const MAX_AREAS: usize = 200;

/// Hebrew errors for the editor; the UI shows them as they are.
pub mod err {
    pub const EMPTY_NAME: &str = "לאזור חייב להיות שם";
    pub const LONG_NAME: &str = "שם האזור ארוך מדי (עד 100 תווים)";
    pub const LONG_ALIAS: &str = "כינוי ארוך מדי (עד 100 תווים)";
    pub const TOO_MANY_ALIASES: &str = "יותר מדי כינויים לאזור אחד (עד 30)";
    pub const TOO_MANY_AREAS: &str = "יותר מדי אזורים (עד 200)";
    pub const DUP_NAME: &str = "כבר יש אזור בשם הזה";
    pub const BAD_ID: &str = "מזהה אזור לא תקין";
    pub const DUP_ID: &str = "אותו אזור מופיע פעמיים";
    pub const HAS_INCIDENTS: &str = "אי אפשר למחוק אזור שיש לו אירועים";
    pub const EMPTY_ALIAS: &str = "כינוי חייב לכלול אותיות, לא רק ניקוד או סימנים";
    pub const SHARED_ALIAS: &str = "הכינוי הזה כבר שייך לאזור אחר";
    pub const SHORT_ALIAS: &str = "כינוי צריך לפחות 2 אותיות";
    pub const DB: &str = "שגיאה במסד הנתונים. השינוי לא נשמר.";
    pub const LOAD: &str = "שגיאה בקריאת האזורים ממסד הנתונים";
    pub const FILE: &str = "האזורים נשמרו, אבל קובץ ההגדרות למערכת לא נכתב. שמרו שוב.";
}

/// Area numbers stay below a billion: ids that the VM wrote into area hits are untrusted,
/// and a huge one must not push (or overflow) the next id.
const MAX_ID_DIGITS: usize = 9;

fn id_num(id: &str) -> Option<u64> {
    let digits = id.strip_prefix('a')?;
    if digits.is_empty() || digits.len() > MAX_ID_DIGITS || !digits.bytes().all(|b| b.is_ascii_digit()) {
        return None;
    }
    digits.parse().ok()
}

/// Unicode format (Cf) and other invisible characters that would make an alias look right but
/// never match the VM's normalised text (AREA-2): soft hyphen, combining grapheme joiner,
/// Arabic letter mark, Hangul fillers, Mongolian vowel separator, zero-width and bidi marks,
/// word joiner and invisible operators, BOM, interlinear annotation, tags.
fn is_invisible(c: char) -> bool {
    matches!(c,
        '\u{00AD}' | '\u{034F}' | '\u{061C}' | '\u{115F}' | '\u{1160}' | '\u{17B4}' | '\u{17B5}' | '\u{180B}'..='\u{180F}'
        | '\u{200B}'..='\u{200F}' | '\u{202A}'..='\u{202E}' | '\u{2060}'..='\u{206F}' | '\u{3164}' | '\u{FE00}'..='\u{FE0F}'
        | '\u{FEFF}' | '\u{FFA0}' | '\u{FFF0}'..='\u{FFFB}' | '\u{E0000}'..='\u{E007F}')
}

/// Collapse whitespace and drop control, zero-width and bidi-override characters (they would
/// let an alias look different from what it matches).
fn clean_text(s: &str) -> String {
    let kept: String = s
        .chars()
        .map(|c| if c.is_control() { ' ' } else { c })
        .filter(|c| !is_invisible(*c))
        .collect();
    kept.split_whitespace().collect::<Vec<_>>().join(" ")
}

/// Arabic presentation-form marks that NFKC turns into space + mark: dropped before NFKC,
/// as the VM does.
fn pre_nfkc_drop(c: char) -> bool {
    use unicode_normalization::UnicodeNormalization;
    ('\u{FE70}'..='\u{FE7F}').contains(&c) && std::iter::once(c).nfkc().next() == Some(' ')
}

/// Dropped after NFKC, as in the VM: every nonspacing or enclosing mark and format character
/// (Mn, Me, Cf), the skill's Hebrew and Arabic marks and tatweel, and Hangul fillers.
fn match_drop(c: char) -> bool {
    use unicode_properties::{GeneralCategory, UnicodeGeneralCategory};
    matches!(c.general_category(), GeneralCategory::NonspacingMark | GeneralCategory::EnclosingMark | GeneralCategory::Format)
        || matches!(c, '\u{0591}'..='\u{05BD}' | '\u{05BF}' | '\u{05C1}' | '\u{05C2}' | '\u{05C4}' | '\u{05C5}' | '\u{05C7}'
            | '\u{0610}'..='\u{061A}' | '\u{064B}'..='\u{065F}' | '\u{0670}' | '\u{06D6}'..='\u{06ED}' | '\u{0640}'
            | '\u{115F}' | '\u{1160}' | '\u{3164}' | '\u{FFA0}')
}

mod pyunicode;

/// Python's `str.casefold()`: `lower()` plus the full case foldings that differ from it
/// (generated from Python, see pyunicode.rs).
fn casefold(c: char, out: &mut String) {
    match pyunicode::CASEFOLD_EXTRA.binary_search_by_key(&c, |(k, _)| *k) {
        Ok(i) => out.push_str(pyunicode::CASEFOLD_EXTRA[i].1),
        Err(_) => out.extend(c.to_lowercase()),
    }
}

fn py_space(c: char) -> bool {
    pyunicode::PY_SPACE.binary_search(&c).is_ok()
}

/// The text AREA-2 / IMP-2 compares, the same as the VM's `rules.match.normalize()`: NFKC
/// (Arabic presentation marks dropped first), marks and format characters dropped, each run of
/// whitespace (as Python's `\s`) made one space, casefold. Checked against vectors generated
/// from the VM's code (match_vectors.json). Used to reject aliases with fewer than 2 letters and
/// to find aliases that two areas share.
pub fn match_form(s: &str) -> String {
    use unicode_normalization::UnicodeNormalization;
    let mut out = String::with_capacity(s.len());
    let mut in_space = false;
    for c in s.chars().filter(|c| !pre_nfkc_drop(*c)).nfkc().filter(|c| !match_drop(*c)) {
        if py_space(c) {
            if !in_space {
                out.push(' ');
            }
            in_space = true;
        } else {
            in_space = false;
            casefold(c, &mut out);
        }
    }
    out
}

pub const MIN_ALIAS_LETTERS: usize = 2;

/// An error that names what it is about, so the operator can find it in the list.
fn about(msg: &str, alias: &str, area: &str) -> String {
    if same_text(alias, area) {
        format!("{msg}: {area}")
    } else {
        format!("{msg}: {alias} ({area})")
    }
}

fn same_text(a: &str, b: &str) -> bool {
    a.to_lowercase() == b.to_lowercase()
}

/// Validate and normalise the editor's list. The name is always one of the aliases (as in the
/// CONTRACT §3 example), so a mail that names the area by its name matches (AREA-2).
///
/// `saved` is the list as stored now. The alias rules added after the first areas were saved
/// (at least 2 letters, one area per alias) apply only to aliases that are new or changed:
/// rows saved earlier never block a save. Errors name the alias and area they are about.
pub fn clean_areas(list: &[Area], saved: &[Area]) -> Result<Vec<Area>, String> {
    if list.len() > MAX_AREAS {
        return Err(err::TOO_MANY_AREAS.into());
    }
    let known: HashSet<(&str, &str)> = saved.iter().flat_map(|a| a.aliases.iter().map(move |x| (a.id.as_str(), x.as_str()))).collect();
    let mut out: Vec<Area> = Vec::with_capacity(list.len());
    let mut names = HashSet::new();
    let mut ids = HashSet::new();
    // match form -> (index of the area that has it, whether it is new): one alias text belongs
    // to one area only, or a mail naming it would count in both (AREA-3, INC-1).
    let mut owner: std::collections::HashMap<String, (usize, bool)> = std::collections::HashMap::new();
    for a in list {
        let id = a.id.trim().to_string();
        if !id.is_empty() {
            if id_num(&id).is_none() {
                return Err(err::BAD_ID.into());
            }
            if !ids.insert(id.clone()) {
                return Err(err::DUP_ID.into());
            }
        }
        let name = clean_text(&a.name);
        if name.is_empty() {
            return Err(err::EMPTY_NAME.into());
        }
        if name.chars().count() > MAX_NAME {
            return Err(about(err::LONG_NAME, &name, &name));
        }
        if !names.insert(name.to_lowercase()) {
            return Err(about(err::DUP_NAME, &name, &name));
        }
        let me = out.len();
        let mut aliases = Vec::new();
        for al in std::iter::once(&name).chain(a.aliases.iter()) {
            let al = clean_text(al);
            if al.is_empty() {
                continue;
            }
            if al.chars().count() > MAX_ALIAS {
                return Err(about(err::LONG_ALIAS, &al, &name));
            }
            let is_new = !known.contains(&(id.as_str(), al.as_str()));
            // match_form is an exact copy of the VM's normalize(), which keeps edge spaces
            // ("ـ Port" -> " port"). The checks use the trimmed key: every mail containing
            // " port" also contains "port", so the two would double count, and spaces aren't letters.
            let key = match_form(&al).trim().to_string();
            if is_new && key.is_empty() {
                return Err(about(err::EMPTY_ALIAS, &al, &name));
            }
            if is_new && key.chars().filter(|c| c.is_alphabetic()).count() < MIN_ALIAS_LETTERS {
                return Err(about(err::SHORT_ALIAS, &al, &name));
            }
            match owner.get(&key) {
                Some(&(o, _)) if o == me => {} // same text twice in one area: keep the first
                Some(&(o, other_new)) if is_new || other_new => {
                    return Err(about(err::SHARED_ALIAS, &al, &out.get(o).map_or(name.clone(), |x: &Area| x.name.clone())));
                }
                Some(_) => aliases.push(al), // both saved earlier: left as they were
                None => {
                    owner.insert(key, (me, is_new));
                    aliases.push(al);
                }
            }
        }
        if aliases.len() > MAX_ALIASES {
            return Err(about(err::TOO_MANY_ALIASES, &name, &name));
        }
        out.push(Area { id, name, aliases });
    }
    Ok(out)
}

/// All areas, ordered by id number, aliases in the order they were saved.
pub fn query_areas(c: &Connection) -> rusqlite::Result<Vec<Area>> {
    let mut areas: Vec<Area> = c
        .prepare("SELECT id, name FROM area")?
        .query_map([], |r| Ok(Area { id: r.get(0)?, name: r.get(1)?, aliases: Vec::new() }))?
        .collect::<Result<_, _>>()?;
    areas.sort_by_key(|a| (id_num(&a.id).unwrap_or(u64::MAX), a.id.clone()));
    let mut st = c.prepare("SELECT alias FROM area_alias WHERE area_id = ?1 ORDER BY rowid")?;
    for a in &mut areas {
        a.aliases = st.query_map([&a.id], |r| r.get(0))?.collect::<Result<_, _>>()?;
    }
    Ok(areas)
}

/// D's own row in `settings`: the highest area number ever handed out. Ids are never reused,
/// so a run still in flight with an older areas.json can't put its hits on a new area.
const LAST_ID_KEY: &str = "area_last_id";

/// Highest area number ever handed out: the stored mark, and any id in `area` or `incident`
/// (both only hold ids the app created). Area hits are not counted: they come from the VM,
/// and a hostile run could otherwise push the next id to the limit and lock area creation.
/// The views ignore hits on areas that don't exist, and a new area's planted hits are
/// deleted when it is created.
fn max_used_id(c: &Connection) -> rusqlite::Result<u64> {
    let mut max = crate::db::get_setting(c, LAST_ID_KEY)?.and_then(|v| v.parse::<u64>().ok()).unwrap_or(0);
    for sql in ["SELECT id FROM area", "SELECT DISTINCT area_id FROM incident"] {
        let ids: Vec<String> = c.prepare(sql)?.query_map([], |r| r.get(0))?.collect::<Result<_, _>>()?;
        max = ids.iter().filter_map(|i| id_num(i)).fold(max, u64::max);
    }
    Ok(max)
}

/// Ingest (CONTRACT §6 step 1, B's code calls this): store a VM area hit only if its area
/// exists now, its number is not above the `area_last_id` mark, and its alias is one of the
/// area's current aliases. Hits on other ids can't
/// come from a match against the areas.json the app wrote, so a hostile run could otherwise
/// plant them for areas created later. Returns whether the hit was stored.
pub fn insert_hit(tx: &Connection, mail: &str, area_id: &str, alias: &str) -> rusqlite::Result<bool> {
    let mark = crate::db::get_setting(tx, LAST_ID_KEY)?.and_then(|v| v.parse::<u64>().ok());
    let in_range = match (id_num(area_id), mark) {
        (Some(n), Some(m)) => n <= m,
        (Some(_), None) => true, // areas saved before the mark existed: existence decides
        (None, _) => false,
    };
    if !in_range {
        return Ok(false);
    }
    let n = tx.execute(
        // The alias must be one the area has now: the VM reports the alias it matched from the
        // areas.json the app wrote, so anything else (or any other text) is not a real match.
        "INSERT OR IGNORE INTO area_hit(mail_gmail_id, area_id, alias)
         SELECT ?1, ?2, ?3 WHERE EXISTS (SELECT 1 FROM area_alias WHERE area_id = ?2 AND alias = ?3)",
        params![mail, area_id, alias],
    )?;
    Ok(n > 0)
}

/// What `save_areas_db` did.
#[derive(Debug, Default, PartialEq, Eq)]
pub struct Saved {
    pub areas: Vec<Area>,
    /// People whose current area was removed (now NULL).
    pub cleared_profiles: usize,
}

/// Replace the area list in one transaction. Existing ids keep their identity (so profiles,
/// area hits and incidents keep pointing at them); new entries get fresh ids.
pub fn save_areas_db(conn: &Connection, list: &[Area]) -> Result<Saved, String> {
    let saved = query_areas(conn).map_err(|err| {
        log::error!("areas: {err}");
        err::DB.to_string()
    })?;
    let list = clean_areas(list, &saved)?;
    let db = |err: rusqlite::Error| {
        log::error!("areas: {err}");
        err::DB.to_string()
    };
    let tx = conn.unchecked_transaction().map_err(db)?;
    let existing: BTreeSet<String> =
        tx.prepare("SELECT id FROM area").map_err(db)?.query_map([], |r| r.get(0)).map_err(db)?.collect::<Result<_, _>>().map_err(db)?;
    // An id the editor sends must be one we have: the app alone hands out ids.
    if list.iter().any(|a| !a.id.is_empty() && !existing.contains(&a.id)) {
        return Err(err::BAD_ID.into());
    }
    let keep: BTreeSet<String> = list.iter().filter(|a| !a.id.is_empty()).map(|a| a.id.clone()).collect();
    let removed: Vec<&String> = existing.difference(&keep).collect();
    for id in &removed {
        let incidents: i64 = tx.query_row("SELECT COUNT(*) FROM incident WHERE area_id = ?1", [id], |r| r.get(0)).map_err(db)?;
        if incidents > 0 {
            return Err(err::HAS_INCIDENTS.into());
        }
    }
    let mut next = max_used_id(&tx).map_err(db)?;
    let mut cleared = 0;
    for id in &removed {
        cleared += tx.execute("UPDATE person SET current_area_id = NULL WHERE current_area_id = ?1", [id]).map_err(db)?;
        // The mails that named it now fall back to their sender's area (AREA-2b), and
        // incidents can't be grouped on an area that is gone (incident.area_id is a FK).
        tx.execute("DELETE FROM area_hit WHERE area_id = ?1", [id]).map_err(db)?;
        // mail.profile_area_id is a FK with no ON DELETE (Migration 003): those mails no
        // longer have an area.
        tx.execute("UPDATE mail SET profile_area_id = NULL WHERE profile_area_id = ?1", [id]).map_err(db)?;
        // mail.profile_area_id (Migration 003) is a FK too: the area at arrival of a removed
        // area is cleared like its hits, else the DELETE below fails with a FOREIGN KEY error.
        tx.execute("UPDATE mail SET profile_area_id = NULL WHERE profile_area_id = ?1", [id]).map_err(db)?;
        tx.execute("DELETE FROM area WHERE id = ?1", [id]).map_err(db)?; // aliases cascade
    }
    // Names are UNIQUE: park the kept ones first, so swapping two names doesn't collide.
    for id in &keep {
        tx.execute("UPDATE area SET name = char(1) || id WHERE id = ?1", [id]).map_err(db)?;
    }
    for mut a in list {
        if a.id.is_empty() {
            next = next.checked_add(1).filter(|n| *n < 10u64.pow(MAX_ID_DIGITS as u32)).ok_or_else(|| err::TOO_MANY_AREAS.to_string())?;
            a.id = format!("a{next}");
            tx.execute("INSERT INTO area(id, name) VALUES (?1, ?2)", params![a.id, a.name]).map_err(db)?;
            // Hits on this id can't come from a VM match (no areas.json ever listed it): a
            // hostile run may have planted them ahead of time. A new area starts with none.
            tx.execute("DELETE FROM area_hit WHERE area_id = ?1", [&a.id]).map_err(db)?;
        } else {
            tx.execute("UPDATE area SET name = ?2 WHERE id = ?1", params![a.id, a.name]).map_err(db)?;
            tx.execute("DELETE FROM area_alias WHERE area_id = ?1", [&a.id]).map_err(db)?;
        }
        for al in &a.aliases {
            tx.execute("INSERT INTO area_alias(area_id, alias) VALUES (?1, ?2)", params![a.id, al]).map_err(db)?;
        }
    }
    tx.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?1, ?2)", params![LAST_ID_KEY, next.to_string()]).map_err(db)?;
    tx.commit().map_err(db)?;
    Ok(Saved { areas: query_areas(conn).map_err(db)?, cleared_profiles: cleared })
}

pub fn areas_value(conn: &Connection) -> rusqlite::Result<serde_json::Value> {
    Ok(json!({ "areas": query_areas(conn)? }))
}

/// Write `areas.json` from the tables, atomically (temp file + rename).
pub fn write_areas_json(conn: &Connection, config_dir: &Path) -> Result<(), String> {
    let v = areas_value(conn).map_err(file_err("areas.json"))?;
    configfiles::write_json_atomic(&config_dir.join("areas.json"), &v).map_err(file_err("areas.json"))
}

/// The DB is already saved when a config file can't be written: say so in Hebrew, log the cause.
fn file_err<E: std::fmt::Display>(name: &'static str) -> impl Fn(E) -> String {
    move |err| {
        log::error!("{name}: {err}");
        err::FILE.to_string()
    }
}

/// DB first, then the files the VM reads. If a file write fails, the DB is already saved and
/// the error says which file; the next save writes both again.
pub fn save_areas(conn: &Connection, list: &[Area], config_dir: &Path) -> Result<Vec<Area>, String> {
    let saved = save_areas_db(conn, list)?;
    write_config_files(conn, config_dir)?;
    Ok(saved.areas)
}

/// Both files on every save, so a failed write is repaired by the next save. People first:
/// a profile must never point at an area that areas.json no longer lists (a removed id still
/// listed for a moment is harmless).
pub fn write_config_files(conn: &Connection, config_dir: &Path) -> Result<(), String> {
    let v = configfiles::people_context_value(conn).map_err(file_err("people-context.json"))?;
    configfiles::write_json_atomic(&config_dir.join("people-context.json"), &v).map_err(file_err("people-context.json"))?;
    write_areas_json(conn, config_dir)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_areas(state: State<'_, AppState>) -> Result<Vec<Area>, String> {
    query_areas(&*state.conn()?).map_err(|err| {
        log::error!("list_areas: {err}");
        err::LOAD.to_string()
    })
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_areas(state: State<'_, AppState>, list: Vec<Area>) -> Result<Vec<Area>, String> {
    let conn = state.conn()?;
    let saved = save_areas_db(&conn, &list)?;
    // The DB is committed: the vault follows it even if a config file write fails
    // (VAULT-4: its own errors are logged, never returned).
    let files = write_config_files(&conn, &paths::config_dir());
    if let Err(err) = crate::vault::rebuild(&conn) {
        log::warn!("vault after area change: {err}");
    }
    files.map(|()| saved.areas)
}

/// AREA-3: one area's level, over the last `area_window_h` hours.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct AreaLevel {
    pub id: String,
    pub name: String,
    /// Max threat (0-10) among the area's mails in the window; 0 if none.
    pub level: i64,
    pub mail_count: i64,
    pub people_count: i64,
    pub window_h: i64,
}

/// One mail of an area (AREA-4), newest first.
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct AreaMail {
    pub gmail_id: String,
    pub person_email: String,
    pub person_name: Option<String>,
    pub subject: String,
    pub summary_he: Option<String>,
    pub original_sent_at: String,
    pub threat: Option<i64>,
    /// "mail" (an alias was named) or "profile" (AREA-2b: the sender's area when it arrived).
    pub source: &'static str,
    pub in_window: bool,
}

pub const AREA_MAILS_LIMIT: usize = 200;

/// AREA-3 time base (PO, PRD §12.2): when the mail reached the central inbox (Gmail
/// `internal_date`), never the sender-controlled `Date:` header. In fixture mode, where
/// `internal_date` is NULL, the send time is used, clamped to no later than now. "Now" is taken
/// as the earlier of the current time and the mail's ingest time: clamping to the current time
/// alone would make a future-dated mail look brand new on every evaluation, so it would never
/// leave the window. `None` if no time is usable.
// PRD AREA-3 clamps internal_date to "no later than now". It is clamped to the earlier of now
// and the first ingest time here, which also meets that and keeps a future value from a
// compromised run from pinning an area (the same reason as the fixture-mode clamp).
pub fn received_at(
    internal_ms: Option<i64>,
    sent_raw: &str,
    ingested_raw: &str,
    now: chrono::DateTime<chrono::Local>,
) -> Option<chrono::DateTime<chrono::FixedOffset>> {
    let now = now.fixed_offset();
    let cap = chrono::DateTime::parse_from_rfc3339(ingested_raw).map_or(now, |i| i.min(now));
    match internal_ms {
        // internal_date comes through the run, which is untrusted: never later than the ingest.
        Some(ms) => chrono::DateTime::from_timestamp_millis(ms).map(|d| d.fixed_offset().min(cap)),
        None => chrono::DateTime::parse_from_rfc3339(sent_raw).ok().map(|d| d.min(cap)),
    }
}

/// Newest first by receive time; mails with no usable time last; then id.
fn received_order(at: Option<chrono::DateTime<chrono::FixedOffset>>, id: &str) -> (bool, std::cmp::Reverse<i64>, String) {
    (at.is_none(), std::cmp::Reverse(at.map_or(0, |d| d.timestamp_micros())), id.to_string())
}

struct Member {
    gmail_id: String,
    person_email: String,
    person_name: Option<String>,
    subject: String,
    summary_he: Option<String>,
    /// The `Date:` header as stored: display only.
    sent_raw: String,
    /// `received_at`: the window and the order.
    at: Option<chrono::DateTime<chrono::FixedOffset>>,
    threat: Option<i64>,
    /// (area id, source) per CONTRACT §6 area rule; hits on areas that no longer exist are ignored.
    areas: Vec<(String, &'static str)>,
}

fn members(c: &Connection, now: chrono::DateTime<chrono::Local>) -> rusqlite::Result<Vec<Member>> {
    let mut hits: std::collections::HashMap<String, Vec<String>> = std::collections::HashMap::new();
    let mut st = c.prepare("SELECT h.mail_gmail_id, h.area_id FROM area_hit h JOIN area a ON a.id = h.area_id")?;
    for row in st.query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))? {
        let (m, a) = row?;
        hits.entry(m).or_default().push(a);
    }
    let mut st = c.prepare(
        "SELECT m.gmail_id, m.person_email, p.name, m.subject, a.summary_he, m.original_sent_at, m.internal_date, a.threat,
                (SELECT x.id FROM area x WHERE x.id = m.profile_area_id), m.ingested_at
         FROM mail m JOIN person p ON p.email = m.person_email LEFT JOIN analysis a ON a.mail_gmail_id = m.gmail_id",
    )?;
    let rows = st.query_map([], |r| {
        let sent_raw: String = r.get(5)?;
        let ingested: String = r.get(9)?;
        let at = received_at(r.get(6)?, &sent_raw, &ingested, now);
        let profile_area: Option<String> = r.get(8)?;
        Ok((
            Member {
                gmail_id: r.get(0)?,
                person_email: r.get(1)?,
                person_name: r.get(2)?,
                subject: r.get(3)?,
                summary_he: r.get(4)?,
                sent_raw,
                at,
                threat: r.get::<_, Option<i64>>(7)?.map(|v| v.clamp(0, 10)), // run data: untrusted
                areas: Vec::new(),
            },
            profile_area,
        ))
    })?;
    let mut out = Vec::new();
    for row in rows {
        let (mut m, profile_area) = row?;
        m.areas = match hits.remove(&m.gmail_id) {
            Some(h) => h.into_iter().map(|a| (a, "mail")).collect(),
            None => profile_area.into_iter().map(|a| (a, "profile")).collect(),
        };
        if !m.areas.is_empty() {
            out.push(m);
        }
    }
    out.sort_by_cached_key(|m| received_order(m.at, &m.gmail_id));
    Ok(out)
}

fn window_h(c: &Connection) -> i64 {
    crate::sty::setting(c, "area_window_h", 24i64).clamp(1, 24 * 365)
}

/// AREA-3/4: every area with its level, mail count and distinct people in the window, sorted
/// by level (highest first), then mail count, then name.
pub fn query_levels(c: &Connection, now: chrono::DateTime<chrono::Local>) -> rusqlite::Result<Vec<AreaLevel>> {
    let wh = window_h(c);
    let since = now - chrono::Duration::hours(wh);
    let mails = members(c, now)?;
    let mut levels: Vec<AreaLevel> = query_areas(c)?
        .into_iter()
        .map(|a| {
            let mut people = HashSet::new();
            let (mut level, mut count) = (0i64, 0i64);
            for m in mails.iter().filter(|m| m.at.is_some_and(|d| d >= since) && m.areas.iter().any(|(id, _)| *id == a.id)) {
                count += 1;
                level = level.max(m.threat.unwrap_or(0));
                people.insert(m.person_email.as_str());
            }
            AreaLevel { id: a.id, name: a.name, level, mail_count: count, people_count: people.len() as i64, window_h: wh }
        })
        .collect();
    levels.sort_by(|x, y| y.level.cmp(&x.level).then(y.mail_count.cmp(&x.mail_count)).then(x.name.cmp(&y.name)));
    Ok(levels)
}

/// AREA-4: the area's mails, newest first, at most AREA_MAILS_LIMIT, each marked "mail" or
/// "profile" and whether it counts toward the current level.
pub fn query_area_mails(c: &Connection, area_id: &str, now: chrono::DateTime<chrono::Local>) -> rusqlite::Result<Vec<AreaMail>> {
    let since = now - chrono::Duration::hours(window_h(c));
    Ok(members(c, now)?
        .into_iter()
        .filter_map(|m| {
            let source = m.areas.iter().find(|(id, _)| id == area_id)?.1;
            Some(AreaMail {
                in_window: m.at.is_some_and(|d| d >= since),
                gmail_id: m.gmail_id,
                person_email: m.person_email,
                person_name: m.person_name,
                subject: m.subject,
                summary_he: m.summary_he,
                original_sent_at: m.sent_raw,
                threat: m.threat,
                source,
            })
        })
        .take(AREA_MAILS_LIMIT)
        .collect())
}

fn load_err(err: rusqlite::Error) -> String {
    log::error!("areas: {err}");
    err::LOAD.to_string()
}

#[tauri::command(rename_all = "snake_case")]
pub async fn area_levels(state: State<'_, AppState>) -> Result<Vec<AreaLevel>, String> {
    query_levels(&*state.conn()?, chrono::Local::now()).map_err(load_err)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn area_mails(state: State<'_, AppState>, area_id: String) -> Result<Vec<AreaMail>, String> {
    query_area_mails(&*state.conn()?, &area_id, chrono::Local::now()).map_err(load_err)
}

#[cfg(test)]
mod tests;
