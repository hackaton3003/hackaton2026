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
use crate::state::{e, AppState};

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

/// The text AREA-2 / IMP-2 compares: lower case, without niqqud and Hebrew cantillation,
/// Arabic harakat and tatweel, or other combining marks. Used here to reject aliases that
/// match nothing but would match everything once normalised to "", and to find aliases that
/// two areas share.
pub fn match_form(s: &str) -> String {
    s.chars()
        .filter(|c| {
            !matches!(c,
                '\u{0300}'..='\u{036F}' | '\u{0591}'..='\u{05BD}' | '\u{05BF}' | '\u{05C1}' | '\u{05C2}' | '\u{05C4}' | '\u{05C5}' | '\u{05C7}'
                | '\u{0610}'..='\u{061A}' | '\u{0640}' | '\u{064B}'..='\u{065F}' | '\u{0670}' | '\u{06D6}'..='\u{06DC}' | '\u{06DF}'..='\u{06E4}'
                | '\u{06E7}' | '\u{06E8}' | '\u{06EA}'..='\u{06ED}' | '\u{1AB0}'..='\u{1AFF}' | '\u{1DC0}'..='\u{1DFF}' | '\u{20D0}'..='\u{20FF}'
                | '\u{FE20}'..='\u{FE2F}')
        })
        .flat_map(char::to_lowercase)
        .collect::<String>()
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ")
}

/// Validate and normalise the editor's list. The name is always one of the aliases (as in the
/// CONTRACT §3 example), so a mail that names the area by its name matches (AREA-2).
pub fn clean_areas(list: &[Area]) -> Result<Vec<Area>, String> {
    if list.len() > MAX_AREAS {
        return Err(err::TOO_MANY_AREAS.into());
    }
    let mut out = Vec::with_capacity(list.len());
    let mut names = HashSet::new();
    let mut ids = HashSet::new();
    // match form -> index of the area that has it: one alias text belongs to one area only,
    // or a mail naming it would count in both (AREA-3, INC-1).
    let mut owner: std::collections::HashMap<String, usize> = std::collections::HashMap::new();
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
            return Err(err::LONG_NAME.into());
        }
        if !names.insert(name.to_lowercase()) {
            return Err(err::DUP_NAME.into());
        }
        let me = out.len();
        let mut aliases = Vec::new();
        for al in std::iter::once(&name).chain(a.aliases.iter()) {
            let al = clean_text(al);
            if al.is_empty() {
                continue;
            }
            if al.chars().count() > MAX_ALIAS {
                return Err(err::LONG_ALIAS.into());
            }
            let key = match_form(&al);
            if key.is_empty() {
                return Err(err::EMPTY_ALIAS.into());
            }
            match owner.get(&key) {
                Some(&o) if o != me => return Err(err::SHARED_ALIAS.into()),
                Some(_) => {} // same text twice in one area: keep the first
                None => {
                    owner.insert(key, me);
                    aliases.push(al);
                }
            }
        }
        if aliases.len() > MAX_ALIASES {
            return Err(err::TOO_MANY_ALIASES.into());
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

/// Highest area number ever used: the stored mark, and any id still in area, area hits or
/// incidents (area hits come from the VM and are untrusted: only `a` + up to 9 digits counts).
fn max_used_id(c: &Connection) -> rusqlite::Result<u64> {
    let mut max = crate::db::get_setting(c, LAST_ID_KEY)?.and_then(|v| v.parse::<u64>().ok()).unwrap_or(0);
    for sql in ["SELECT id FROM area", "SELECT DISTINCT area_id FROM area_hit", "SELECT DISTINCT area_id FROM incident"] {
        let ids: Vec<String> = c.prepare(sql)?.query_map([], |r| r.get(0))?.collect::<Result<_, _>>()?;
        max = ids.iter().filter_map(|i| id_num(i)).fold(max, u64::max);
    }
    Ok(max)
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
    let list = clean_areas(list)?;
    let tx = conn.unchecked_transaction().map_err(e)?;
    let existing: BTreeSet<String> =
        tx.prepare("SELECT id FROM area").map_err(e)?.query_map([], |r| r.get(0)).map_err(e)?.collect::<Result<_, _>>().map_err(e)?;
    // An id the editor sends must be one we have: the app alone hands out ids.
    if list.iter().any(|a| !a.id.is_empty() && !existing.contains(&a.id)) {
        return Err(err::BAD_ID.into());
    }
    let keep: BTreeSet<String> = list.iter().filter(|a| !a.id.is_empty()).map(|a| a.id.clone()).collect();
    let removed: Vec<&String> = existing.difference(&keep).collect();
    for id in &removed {
        let incidents: i64 = tx.query_row("SELECT COUNT(*) FROM incident WHERE area_id = ?1", [id], |r| r.get(0)).map_err(e)?;
        if incidents > 0 {
            return Err(err::HAS_INCIDENTS.into());
        }
    }
    let mut next = max_used_id(&tx).map_err(e)?;
    let mut cleared = 0;
    for id in &removed {
        cleared += tx.execute("UPDATE person SET current_area_id = NULL WHERE current_area_id = ?1", [id]).map_err(e)?;
        // The mails that named it now fall back to their sender's area (AREA-2b), and
        // incidents can't be grouped on an area that is gone (incident.area_id is a FK).
        tx.execute("DELETE FROM area_hit WHERE area_id = ?1", [id]).map_err(e)?;
        tx.execute("DELETE FROM area WHERE id = ?1", [id]).map_err(e)?; // aliases cascade
    }
    // Names are UNIQUE: park the kept ones first, so swapping two names doesn't collide.
    for id in &keep {
        tx.execute("UPDATE area SET name = char(1) || id WHERE id = ?1", [id]).map_err(e)?;
    }
    for mut a in list {
        if a.id.is_empty() {
            next = next.checked_add(1).filter(|n| *n < 10u64.pow(MAX_ID_DIGITS as u32)).ok_or_else(|| err::TOO_MANY_AREAS.to_string())?;
            a.id = format!("a{next}");
            tx.execute("INSERT INTO area(id, name) VALUES (?1, ?2)", params![a.id, a.name]).map_err(e)?;
        } else {
            tx.execute("UPDATE area SET name = ?2 WHERE id = ?1", params![a.id, a.name]).map_err(e)?;
            tx.execute("DELETE FROM area_alias WHERE area_id = ?1", [&a.id]).map_err(e)?;
        }
        for al in &a.aliases {
            tx.execute("INSERT INTO area_alias(area_id, alias) VALUES (?1, ?2)", params![a.id, al]).map_err(e)?;
        }
    }
    tx.execute("INSERT OR REPLACE INTO settings(key, value) VALUES (?1, ?2)", params![LAST_ID_KEY, next.to_string()]).map_err(e)?;
    tx.commit().map_err(e)?;
    Ok(Saved { areas: query_areas(conn).map_err(e)?, cleared_profiles: cleared })
}

pub fn areas_value(conn: &Connection) -> rusqlite::Result<serde_json::Value> {
    Ok(json!({ "areas": query_areas(conn)? }))
}

/// Write `areas.json` from the tables, atomically (temp file + rename).
pub fn write_areas_json(conn: &Connection, config_dir: &Path) -> Result<(), String> {
    let v = areas_value(conn).map_err(e)?;
    configfiles::write_json_atomic(&config_dir.join("areas.json"), &v).map_err(|err| format!("areas.json: {err}"))
}

/// DB first, then the files the VM reads. If a file write fails, the DB is already saved and
/// the error says which file; the next save writes both again.
pub fn save_areas(conn: &Connection, list: &[Area], config_dir: &Path) -> Result<Vec<Area>, String> {
    let saved = save_areas_db(conn, list)?;
    // Both files on every save, so a failed write is repaired by the next save. People first:
    // a profile must never point at an area that areas.json no longer lists (a removed id
    // still listed for a moment is harmless).
    let v = configfiles::people_context_value(conn).map_err(e)?;
    configfiles::write_json_atomic(&config_dir.join("people-context.json"), &v).map_err(|err| format!("people-context.json: {err}"))?;
    write_areas_json(conn, config_dir)?;
    Ok(saved.areas)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_areas(state: State<'_, AppState>) -> Result<Vec<Area>, String> {
    query_areas(&*state.conn()?).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_areas(state: State<'_, AppState>, list: Vec<Area>) -> Result<Vec<Area>, String> {
    let conn = state.conn()?;
    let areas = save_areas(&conn, &list, &paths::config_dir())?;
    // Area notes and names in the vault follow the change (VAULT-4: logged, never an error here).
    if let Err(err) = crate::vault::rebuild(&conn) {
        log::warn!("vault after area change: {err}");
    }
    Ok(areas)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn area_levels(state: State<'_, AppState>) -> Result<serde_json::Value, String> {
    let _ = state;
    Err("not implemented".into())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn area_mails(state: State<'_, AppState>, area_id: String) -> Result<serde_json::Value, String> {
    let _ = (state, area_id);
    Err("not implemented".into())
}

#[cfg(test)]
mod tests;
