//! app.sqlite: open, migrate (CONTRACT §6) and settings defaults.

use rand::Rng;
use rusqlite::{params, Connection, OptionalExtension};
use std::path::Path;

const MIGRATIONS: &[&str] = &[
    include_str!("../migrations/001_init.sql"),
    // INJ (PRD §12.7): rebuilds important_trigger with 'injection' in its CHECK.
    include_str!("../migrations/002_injection.sql"),
    // AREA-2b (PRD §12.2): mail.profile_area_id, the sender's area when the mail first arrived.
    include_str!("../migrations/003_profile_area.sql"),
];

pub fn open(path: &Path) -> rusqlite::Result<Connection> {
    let conn = Connection::open(path)?;
    init(&conn)?;
    Ok(conn)
}

/// Pragmas, migrations and settings defaults. Also used by tests on in-memory DBs.
pub fn init(conn: &Connection) -> rusqlite::Result<()> {
    conn.pragma_update(None, "foreign_keys", "ON")?;
    conn.pragma_update(None, "journal_mode", "WAL")?;
    conn.busy_timeout(std::time::Duration::from_secs(5))?;
    migrate(conn)?;
    ensure_setting_defaults(conn)?;
    Ok(())
}

pub fn migrate(conn: &Connection) -> rusqlite::Result<()> {
    let version: i64 = conn.pragma_query_value(None, "user_version", |r| r.get(0))?;
    for (i, sql) in MIGRATIONS.iter().enumerate() {
        let v = i as i64 + 1;
        if version < v {
            let tx = conn.unchecked_transaction()?;
            tx.execute_batch(sql)?;
            tx.pragma_update(None, "user_version", v)?;
            tx.commit()?;
        }
    }
    Ok(())
}

/// Defaults for the `settings` table (CONTRACT §6, PO-approved), plus the two keys that are
/// mirrored into config/settings.json (`model`, `distress_threshold`).
pub const SETTING_DEFAULTS: &[(&str, &str)] = &[
    ("sound_interval_min", "5"),
    ("sty_min_baseline", "5"),
    ("sty_window", "30"),
    ("sty_sigma", "2.0"),
    ("sty_min_features", "2"),
    ("area_window_h", "24"),
    ("inc_window_h", "6"),
    ("inc_min_people", "2"),
    ("inc_threat_min", "5"),
    ("distress_threshold", "6"),
    ("model", "aya-expanse:8b"),
];

pub fn ensure_setting_defaults(conn: &Connection) -> rusqlite::Result<()> {
    for (k, v) in SETTING_DEFAULTS {
        conn.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?1, ?2)", params![k, v])?;
    }
    // ntfy_topic: random 24-character [a-z0-9], generated on the first start.
    conn.execute(
        "INSERT OR IGNORE INTO settings(key, value) VALUES ('ntfy_topic', ?1)",
        params![random_topic()],
    )?;
    Ok(())
}

pub fn random_topic() -> String {
    const CHARS: &[u8] = b"abcdefghijklmnopqrstuvwxyz0123456789";
    let mut rng = rand::rng();
    (0..24).map(|_| CHARS[rng.random_range(0..CHARS.len())] as char).collect()
}

/// Reads one setting, falling back to its default.
pub fn get_setting(conn: &Connection, key: &str) -> rusqlite::Result<Option<String>> {
    let v: Option<String> = conn
        .query_row("SELECT value FROM settings WHERE key = ?1", [key], |r| r.get(0))
        .optional()?;
    Ok(v.or_else(|| SETTING_DEFAULTS.iter().find(|(k, _)| *k == key).map(|(_, v)| v.to_string())))
}

/// Typed helpers for other modules (C, D): `db::setting_f64(conn, "sty_sigma")`.
pub fn setting_i64(conn: &Connection, key: &str) -> Option<i64> {
    get_setting(conn, key).ok().flatten().and_then(|v| v.trim().parse().ok())
}
pub fn setting_f64(conn: &Connection, key: &str) -> Option<f64> {
    get_setting(conn, key).ok().flatten().and_then(|v| v.trim().parse().ok())
}

pub fn now_iso() -> String {
    chrono::Local::now().to_rfc3339_opts(chrono::SecondsFormat::Secs, false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn migration_and_defaults() {
        let conn = Connection::open_in_memory().unwrap();
        init(&conn).unwrap();
        init(&conn).unwrap(); // idempotent
        let topic = get_setting(&conn, "ntfy_topic").unwrap().unwrap();
        assert_eq!(topic.len(), 24);
        assert!(topic.chars().all(|c| c.is_ascii_lowercase() || c.is_ascii_digit()));
        assert_eq!(setting_i64(&conn, "sound_interval_min"), Some(5));
        assert_eq!(setting_f64(&conn, "sty_sigma"), Some(2.0));
        let n: i64 = conn
            .query_row("SELECT count(*) FROM sqlite_master WHERE type='table'", [], |r| r.get(0))
            .unwrap();
        assert_eq!(n, 19);
    }

    #[test]
    fn migration_matches_contract() {
        // The migration must be exactly the CONTRACT §6 DDL block.
        let contract = include_str!("../../../docs/CONTRACT.md");
        let start = contract.find("## 6.").unwrap();
        let rest = &contract[start..];
        let block_start = rest.find("```sql\n").unwrap() + "```sql\n".len();
        let block_end = rest[block_start..].find("```").unwrap();
        assert_eq!(&rest[block_start..block_start + block_end], MIGRATIONS[0]);

        // 002 must be exactly the block under §6 "Migration 002".
        let rest = &contract[contract.find("### Migration 002").unwrap()..];
        let block_start = rest.find("```sql\n").unwrap() + "```sql\n".len();
        let block_end = rest[block_start..].find("```").unwrap();
        assert_eq!(&rest[block_start..block_start + block_end], MIGRATIONS[1]);

        // 003 must be exactly the block under §6 "Migration 003".
        let rest = &contract[contract.find("### Migration 003").unwrap()..];
        let block_start = rest.find("```sql\n").unwrap() + "```sql\n".len();
        let block_end = rest[block_start..].find("```").unwrap();
        assert_eq!(&rest[block_start..block_start + block_end], MIGRATIONS[2]);
    }

    #[test]
    fn migration_002_keeps_rows_and_allows_injection() {
        let c = Connection::open_in_memory().unwrap();
        c.pragma_update(None, "foreign_keys", "ON").unwrap();
        c.execute_batch(MIGRATIONS[0]).unwrap();
        c.pragma_update(None, "user_version", 1).unwrap();
        c.execute_batch(
            "INSERT INTO run(run_id, ingested_at, source, result) VALUES ('r', 'x', 'fixtures', 'ok');
             INSERT INTO person(email, first_seen_at) VALUES ('w@example.com', 'x');
             INSERT INTO mail(gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source,
                 week_start, subject, raw_path, headers_text, body_text, analysis_state, ingested_at)
             VALUES ('m', 'r', 'w@example.com', 'direct', 'x', 'header', '2026-12-20', '', 'p', '', '', 'analyzed', 'x');
             INSERT INTO important_trigger(mail_gmail_id, type, score) VALUES ('m', 'threat', 8);",
        )
        .unwrap();
        assert!(c.execute("INSERT INTO important_trigger(mail_gmail_id, type) VALUES ('m', 'injection')", []).is_err());
        migrate(&c).unwrap();
        let v: i64 = c.pragma_query_value(None, "user_version", |r| r.get(0)).unwrap();
        assert_eq!(v, MIGRATIONS.len() as i64);
        c.execute("INSERT INTO important_trigger(mail_gmail_id, type, keyword) VALUES ('m', 'injection', 'override')", [])
            .unwrap();
        let n: i64 = c.query_row("SELECT count(*) FROM important_trigger", [], |r| r.get(0)).unwrap();
        assert_eq!(n, 2, "the old rows are copied");
        assert!(c.execute("INSERT INTO important_trigger(mail_gmail_id, type) VALUES ('m', 'bogus')", []).is_err());
    }

    #[test]
    fn migration_003_backfills_the_area_at_arrival_from_todays_areas() {
        let c = Connection::open_in_memory().unwrap();
        c.pragma_update(None, "foreign_keys", "ON").unwrap();
        c.execute_batch(MIGRATIONS[0]).unwrap();
        c.execute_batch(MIGRATIONS[1]).unwrap();
        c.pragma_update(None, "user_version", 2).unwrap();
        c.execute_batch(
            "INSERT INTO area(id, name) VALUES ('a1', 'צפון');
             INSERT INTO run(run_id, ingested_at, source, result) VALUES ('r', 'x', 'fixtures', 'ok');
             INSERT INTO person(email, first_seen_at, current_area_id) VALUES ('w@example.com', 'x', 'a1');
             INSERT INTO person(email, first_seen_at) VALUES ('v@example.com', 'x');
             INSERT INTO mail(gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source,
                 week_start, subject, raw_path, headers_text, body_text, analysis_state, ingested_at)
             VALUES ('m', 'r', 'w@example.com', 'direct', 'x', 'header', '2026-12-20', '', 'p', '', '', 'analyzed', 'x'),
                    ('n', 'r', 'v@example.com', 'direct', 'x', 'header', '2026-12-20', '', 'q', '', '', 'analyzed', 'x');",
        )
        .unwrap();
        migrate(&c).unwrap();
        let got: Vec<(String, Option<String>)> = c
            .prepare("SELECT gmail_id, profile_area_id FROM mail ORDER BY gmail_id")
            .unwrap()
            .query_map([], |r| Ok((r.get(0)?, r.get(1)?)))
            .unwrap()
            .collect::<Result<_, _>>()
            .unwrap();
        assert_eq!(got, vec![("m".into(), Some("a1".into())), ("n".into(), None)]);
    }
}
