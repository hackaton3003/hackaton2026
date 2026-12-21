//! Config files the app writes for the VM (CONTRACT §3), always atomically (temp file + rename).
//! B writes keywords.json, settings.json and people-context.json. D writes areas.json and can
//! use `write_json_atomic` for it.

use rusqlite::Connection;
use serde_json::{json, Map, Value};
use std::io::Write;
use std::path::Path;

use crate::paths;

/// Writes `value` to `path` atomically. The temp file has a random name, is created with
/// `create_new` + `O_NOFOLLOW` (an existing file or a planted symlink is never written through)
/// and mode 0640, then fsynced and renamed. The file gets the config dir's group (`mailsentinel`
/// on the demo PC, whose member the operator is), so the host's service user can read it; if
/// that chgrp fails the write fails, rather than leave a file the host cannot read.
pub fn write_json_atomic(path: &Path, value: &Value) -> std::io::Result<()> {
    use rand::Rng;
    use std::os::unix::fs::OpenOptionsExt;
    let dir = path.parent().ok_or_else(|| std::io::Error::other("no parent dir"))?;
    std::fs::create_dir_all(dir)?;
    let name = path.file_name().and_then(|n| n.to_str()).unwrap_or("config");
    let suffix: String = rand::rng().sample_iter(rand::distr::Alphanumeric).take(12).map(char::from).collect();
    let tmp = dir.join(format!(".{name}.tmp-{suffix}"));
    let res = (|| {
        let mut f = std::fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o640)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&tmp)?;
        use std::os::unix::fs::MetadataExt;
        let gid = std::fs::metadata(dir)?.gid();
        std::os::unix::fs::fchown(&f, None, Some(gid))?;
        let mut bytes = serde_json::to_vec_pretty(value)?;
        bytes.push(b'\n');
        f.write_all(&bytes)?;
        f.sync_all()?;
        std::fs::rename(&tmp, path)
    })();
    if res.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    res
}

pub fn keywords_value(conn: &Connection) -> rusqlite::Result<Value> {
    let list: Vec<String> = conn
        .prepare("SELECT keyword FROM keyword ORDER BY keyword")?
        .query_map([], |r| r.get(0))?
        .collect::<rusqlite::Result<_>>()?;
    Ok(json!({ "keywords": list }))
}

/// settings.json. The patrol values (SCHED-1/2) live only in this file, because the host reads
/// them; `patrol` is the pair to write, by default the one already in the file.
pub fn settings_value_with(conn: &Connection, patrol: (i64, i64)) -> rusqlite::Result<Value> {
    let model = crate::db::get_setting(conn, "model")?.unwrap_or_default();
    let distress = crate::db::setting_i64(conn, "distress_threshold").unwrap_or(6);
    Ok(json!({
        "model": model,
        "distress_threshold": distress,
        "patrol_interval_min": patrol.0,
        "patrol_jitter_min": patrol.1,
    }))
}

pub fn settings_value(conn: &Connection) -> rusqlite::Result<Value> {
    settings_value_with(conn, crate::scheduler::patrol_from_file(&paths::config_dir()))
}

/// Only people with a current area or notes appear; empty fields are left out.
pub fn people_context_value(conn: &Connection) -> rusqlite::Result<Value> {
    let mut people = Map::new();
    let mut st = conn.prepare(
        "SELECT email, current_area_id, notes_he FROM person
         WHERE current_area_id IS NOT NULL OR (notes_he IS NOT NULL AND notes_he != '')
         ORDER BY email",
    )?;
    let rows = st.query_map([], |r| {
        Ok((r.get::<_, String>(0)?, r.get::<_, Option<String>>(1)?, r.get::<_, Option<String>>(2)?))
    })?;
    for row in rows {
        let (email, area, notes) = row?;
        let mut entry = Map::new();
        if let Some(a) = area {
            entry.insert("current_area_id".into(), Value::String(a));
        }
        if let Some(n) = notes.filter(|n| !n.is_empty()) {
            entry.insert("notes_he".into(), Value::String(n));
        }
        people.insert(email.to_lowercase(), Value::Object(entry));
    }
    Ok(json!({ "people": people }))
}

fn write(name: &str, v: rusqlite::Result<Value>) -> Result<(), String> {
    let v = v.map_err(|e| e.to_string())?;
    write_json_atomic(&paths::config_dir().join(name), &v).map_err(|e| format!("{name}: {e}"))
}

pub fn write_keywords(conn: &Connection) -> Result<(), String> {
    write("keywords.json", keywords_value(conn))
}
pub fn write_settings(conn: &Connection) -> Result<(), String> {
    write("settings.json", settings_value(conn))
}
pub fn write_settings_with(conn: &Connection, patrol: (i64, i64)) -> Result<(), String> {
    write("settings.json", settings_value_with(conn, patrol))
}
pub fn write_people_context(conn: &Connection) -> Result<(), String> {
    write("people-context.json", people_context_value(conn))
}

/// At startup: write any of B's files that is missing, so the VM sees the app's state.
pub fn write_missing(conn: &Connection) {
    let dir = paths::config_dir();
    let jobs: [(&str, fn(&Connection) -> Result<(), String>); 3] = [
        ("keywords.json", write_keywords),
        ("settings.json", write_settings),
        ("people-context.json", write_people_context),
    ];
    for (name, f) in jobs {
        if !dir.join(name).exists() {
            if let Err(err) = f(conn) {
                log::warn!("config: {err}");
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn atomic_write_and_shapes() {
        let dir = tempfile::tempdir().unwrap();
        let p = dir.path().join("config").join("keywords.json");
        let conn = Connection::open_in_memory().unwrap();
        crate::db::init(&conn).unwrap();
        conn.execute_batch("INSERT INTO keyword VALUES ('דחוף'),('عاجل'),('evacuate');").unwrap();
        write_json_atomic(&p, &keywords_value(&conn).unwrap()).unwrap();
        let back: Value = serde_json::from_str(&std::fs::read_to_string(&p).unwrap()).unwrap();
        assert_eq!(back, json!({"keywords": ["evacuate", "דחוף", "عاجل"]}));
        // No temp file left behind.
        assert_eq!(std::fs::read_dir(p.parent().unwrap()).unwrap().count(), 1);
        use std::os::unix::fs::PermissionsExt;
        assert_eq!(std::fs::metadata(&p).unwrap().permissions().mode() & 0o777 & !0o022, 0o640 & !0o022);
        use std::os::unix::fs::MetadataExt;
        assert_eq!(std::fs::metadata(&p).unwrap().gid(), std::fs::metadata(p.parent().unwrap()).unwrap().gid());

        assert_eq!(settings_value_with(&conn, (10, 0)).unwrap(), json!({"model": "aya-expanse:8b", "distress_threshold": 6, "patrol_interval_min": 10, "patrol_jitter_min": 0}));

        conn.execute_batch(
            "INSERT INTO area VALUES ('a1','אתר צפון');
             INSERT INTO person(email, first_seen_at, current_area_id, notes_he) VALUES ('worker1@example.com','x','a1','כותב קצר');
             INSERT INTO person(email, first_seen_at) VALUES ('worker2@example.com','x');",
        )
        .unwrap();
        assert_eq!(
            people_context_value(&conn).unwrap(),
            json!({"people": {"worker1@example.com": {"current_area_id": "a1", "notes_he": "כותב קצר"}}})
        );
    }
}
