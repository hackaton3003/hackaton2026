//! Test helper for track D: an in-memory app.sqlite from B's migration (CONTRACT §6).
use rusqlite::Connection;

pub fn db() -> Connection {
    let c = Connection::open_in_memory().unwrap();
    crate::db::init(&c).unwrap(); // B's migration = CONTRACT §6 DDL, plus settings defaults
    c.execute("INSERT INTO run(run_id, ingested_at, source, result) VALUES ('r1','2026-12-21T10:00:00+02:00','fixtures','ok')", []).unwrap();
    c
}

pub fn person(c: &Connection, email: &str) {
    c.execute(
        "INSERT OR IGNORE INTO person(email, first_seen_at) VALUES (?1, '2026-12-01T00:00:00+02:00')",
        [email],
    )
    .unwrap();
}

/// Insert an analyzed mail with the given style features (JSON) and distress.
pub fn mail(c: &Connection, id: &str, email: &str, sent_at: &str, features: &str, distress: i64) {
    person(c, email);
    c.execute(
        "INSERT INTO mail(gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source, week_start,
           subject, raw_path, headers_text, body_text, analysis_state, style_features, ingested_at, profile_area_id)
         VALUES (?1,'r1',?2,'direct',?3,'header','2026-12-20','subj','/x','h','body','analyzed',?4,?5,
                 (SELECT current_area_id FROM person WHERE email = ?2))", // as B's ingest: area at arrival
        // Ingested now: fixture-mode receive times are clamped to the ingest time (AREA-3),
        // so a fixed date here would make time-window tests fail on later days.
        rusqlite::params![id, email, sent_at, features, chrono::Local::now().fixed_offset().to_rfc3339()],
    )
    .unwrap();
    c.execute(
        "INSERT INTO analysis VALUES (?1,'סיכום',1,'r',0,'r',?2,'סיבה',  'm','2026-12-21T10:00:00+02:00')",
        rusqlite::params![id, distress],
    )
    .unwrap();
}
