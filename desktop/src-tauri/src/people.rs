//! People (PER-3, PER-4) and the worker profile (PROF-1, PROF-2).

use regex::Regex;
use rusqlite::{params, Connection, OptionalExtension};
use serde::Serialize;
use std::sync::LazyLock;
use tauri::State;

use crate::state::{e, AppState};

pub const NOTES_MAX: usize = 500;
pub const NAME_MAX: usize = 64;
static AREA_ID: LazyLock<Regex> = LazyLock::new(|| Regex::new(r"^a[0-9]+$").unwrap());

#[derive(Debug, Serialize)]
pub struct PersonRow {
    pub email: String,
    pub name: Option<String>,
    pub display_name_hint: Option<String>,
    pub current_area_id: Option<String>,
    pub notes_he: Option<String>,
    pub first_seen_at: String,
    pub mail_count: i64,
    pub last_mail_at: Option<String>,
}

pub fn query_people(conn: &Connection) -> rusqlite::Result<Vec<PersonRow>> {
    conn.prepare(
        "SELECT p.email, p.name, p.display_name_hint, p.current_area_id, p.notes_he, p.first_seen_at,
                (SELECT count(*) FROM mail m WHERE m.person_email = p.email),
                (SELECT max(original_sent_at) FROM mail m WHERE m.person_email = p.email)
         FROM person p
         ORDER BY (p.name IS NULL) DESC, coalesce(p.name, p.email)",
    )?
    .query_map([], |r| {
        Ok(PersonRow {
            email: r.get(0)?,
            name: r.get(1)?,
            display_name_hint: r.get(2)?,
            current_area_id: r.get(3)?,
            notes_he: r.get(4)?,
            first_seen_at: r.get(5)?,
            mail_count: r.get(6)?,
            last_mail_at: r.get(7)?,
        })
    })?
    .collect()
}

/// Validates an operator-set name. `None`/empty clears it (the person needs a name again).
pub fn validate_name(name: Option<&str>) -> Result<Option<String>, String> {
    let Some(n) = name.map(str::trim).filter(|n| !n.is_empty()) else { return Ok(None) };
    if n.chars().count() > NAME_MAX {
        return Err(format!("name longer than {NAME_MAX} characters"));
    }
    if n.chars().any(|c| c.is_control() || is_format_char(c) || "/\\:*?\"<>|".contains(c)) {
        return Err("name contains a forbidden character".into());
    }
    if n.starts_with('.') {
        return Err("name may not start with a dot".into());
    }
    Ok(Some(n.to_string()))
}

/// Invisible format characters (bidi overrides and isolates, zero-width, BOM, soft hyphen,
/// Arabic letter mark). The name ends up in disc file names, so they are refused.
pub fn is_format_char(c: char) -> bool {
    matches!(
        c as u32,
        0x00AD
            | 0x034F // combining grapheme joiner
            | 0x061C
            | 0x180E
            | 0x200B..=0x200F
            | 0x202A..=0x202E
            | 0x2060..=0x2069
            | 0xFE00..=0xFE0F // variation selectors
            | 0xFEFF
            | 0xE0000..=0xE007F // tag characters
    )
}

fn person_exists(conn: &Connection, email: &str) -> rusqlite::Result<bool> {
    Ok(conn.query_row("SELECT 1 FROM person WHERE email = ?1", [email], |_| Ok(())).optional()?.is_some())
}

pub fn set_name(conn: &Connection, email: &str, name: Option<&str>) -> Result<(), String> {
    let name = validate_name(name)?;
    let email = email.to_lowercase();
    if !person_exists(conn, &email).map_err(e)? {
        return Err("unknown person".into());
    }
    conn.execute("UPDATE person SET name = ?2 WHERE email = ?1", params![email, name]).map_err(e)?;
    Ok(())
}

pub fn set_profile(conn: &Connection, email: &str, area: Option<&str>, notes: Option<&str>) -> Result<(), String> {
    let email = email.to_lowercase();
    if !person_exists(conn, &email).map_err(e)? {
        return Err("unknown person".into());
    }
    let area = area.map(str::trim).filter(|a| !a.is_empty());
    if let Some(a) = area {
        if !AREA_ID.is_match(a) {
            return Err("invalid area id".into());
        }
        let known = conn.query_row("SELECT 1 FROM area WHERE id = ?1", [a], |_| Ok(())).optional().map_err(e)?;
        if known.is_none() {
            return Err("unknown area".into());
        }
    }
    let notes = notes.map(str::trim).filter(|n| !n.is_empty());
    if let Some(n) = notes {
        if n.chars().count() > NOTES_MAX {
            return Err(format!("notes longer than {NOTES_MAX} characters"));
        }
    }
    conn.execute(
        "UPDATE person SET current_area_id = ?2, notes_he = ?3 WHERE email = ?1",
        params![email, area, notes],
    )
    .map_err(e)?;
    Ok(())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_people(state: State<'_, AppState>) -> Result<Vec<PersonRow>, String> {
    query_people(&*state.conn()?).map_err(e)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_person_name(state: State<'_, AppState>, email: String, name: Option<String>) -> Result<(), String> {
    set_name(&*state.conn()?, &email, name.as_deref())
}

#[tauri::command(rename_all = "snake_case")]
pub async fn set_person_profile(
    state: State<'_, AppState>,
    email: String,
    current_area_id: Option<String>,
    notes_he: Option<String>,
) -> Result<(), String> {
    let conn = state.conn()?;
    set_profile(&conn, &email, current_area_id.as_deref(), notes_he.as_deref())?;
    crate::incident::recompute_all(&conn); // INC-1: who is in which area
    crate::configfiles::write_people_context(&conn)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn db() -> Connection {
        let c = Connection::open_in_memory().unwrap();
        crate::db::init(&c).unwrap();
        c.execute_batch(
            "INSERT INTO area VALUES ('a1','צפון');
             INSERT INTO person(email, first_seen_at) VALUES ('w@example.com','t');",
        )
        .unwrap();
        c
    }

    #[test]
    fn naming_rules() {
        let c = db();
        set_name(&c, "W@example.com", Some(" דנה ")).unwrap();
        assert_eq!(query_people(&c).unwrap()[0].name.as_deref(), Some("דנה"));
        assert!(set_name(&c, "w@example.com", Some("a/b")).is_err());
        assert!(set_name(&c, "w@example.com", Some("abc\u{202E}fdp.exe")).is_err());
        assert!(set_name(&c, "w@example.com", Some("..")).is_err());
        assert!(set_name(&c, "nobody@example.com", Some("x")).is_err());
        set_name(&c, "w@example.com", Some("  ")).unwrap();
        assert_eq!(query_people(&c).unwrap()[0].name, None);
    }

    #[test]
    fn profile_rules() {
        let c = db();
        set_profile(&c, "w@example.com", Some("a1"), Some("נוסע הרבה")).unwrap();
        assert!(set_profile(&c, "w@example.com", Some("a9"), None).is_err());
        assert!(set_profile(&c, "w@example.com", Some("x1"), None).is_err());
        let long: String = "א".repeat(501);
        assert!(set_profile(&c, "w@example.com", None, Some(&long)).is_err());
        let ok: String = "א".repeat(500);
        set_profile(&c, "w@example.com", None, Some(&ok)).unwrap();
    }
}
