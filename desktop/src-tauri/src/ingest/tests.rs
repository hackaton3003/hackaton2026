//! Gate 1 ingest tests: a run.sqlite built from the CONTRACT §4 DDL, in a temp dir, plus DONE.

use super::*;
use rusqlite::Connection;
use std::collections::HashMap;

pub fn contract_run_ddl() -> String {
    let contract = include_str!("../../../../docs/CONTRACT.md");
    let rest = &contract[contract.find("## 4.").unwrap()..];
    let start = rest.find("```sql\n").unwrap() + "```sql\n".len();
    let end = rest[start..].find("```").unwrap();
    rest[start..start + end].to_string()
}

pub fn app_db() -> Connection {
    let c = Connection::open_in_memory().unwrap();
    crate::db::init(&c).unwrap();
    c
}

pub struct RunBuilder {
    pub dir: PathBuf,
    pub conn: Connection,
}

impl RunBuilder {
    pub fn new(root: &Path, run_id: &str, result: &str, error_code: Option<&str>) -> Self {
        let dir = root.join(run_id);
        std::fs::create_dir_all(dir.join("eml")).unwrap();
        let conn = Connection::open(dir.join("run.sqlite")).unwrap();
        conn.execute_batch(&contract_run_ddl()).unwrap();
        conn.execute(
            "INSERT INTO run_info(run_id, source, started_at, finished_at, result, error_code, error_message, model)
             VALUES (?1, 'fixtures', '2026-12-21T10:00:00+02:00', '2026-12-21T10:01:00+02:00', ?2, ?3, ?4, 'aya-expanse:8b')",
            params![run_id, result, error_code, error_code.map(|_| "token expired")],
        )
        .unwrap();
        Self { dir, conn }
    }

    pub fn mail(&self, id: &str, email: &str, state: &str, sent: &str) -> &Self {
        self.conn
            .execute("INSERT OR IGNORE INTO person(email, display_name_hint) VALUES (?1, 'Hint')", [email])
            .unwrap();
        self.conn
            .execute(
                "INSERT INTO mail(gmail_id, person_email, attribution_method, original_sent_at, date_source, week_start,
                     subject, raw_path, headers_text, body_text, analysis_state)
                 VALUES (?1, ?2, 'direct', ?3, 'header', '2026-12-20', 'נושא ' || ?1, 'eml/' || ?1 || '.eml',
                     'From: x', 'גוף המייל', ?4)",
                params![id, email, sent, state],
            )
            .unwrap();
        std::fs::write(self.dir.join(format!("eml/{id}.eml")), b"From: x\r\n\r\nbody").unwrap();
        self
    }

    pub fn analysis(&self, id: &str, threat: i64, urgency: i64, distress: i64) -> &Self {
        self.conn
            .execute(
                "INSERT INTO analysis VALUES (?1, 'סיכום', ?2, 'סיבה', ?3, 'סיבה', ?4, 'סיבה', 'aya-expanse:8b', 'now')",
                params![id, urgency, threat, distress],
            )
            .unwrap();
        if threat >= 5 {
            self.conn
                .execute("INSERT INTO mail_trigger VALUES (?1, 'threat', ?2, NULL, 'סכנה')", params![id, threat])
                .unwrap();
        }
        self
    }

    pub fn trigger(&self, id: &str, ty: &str, score: i64) -> &Self {
        self.conn.execute("INSERT INTO mail_trigger VALUES (?1, ?2, ?3, NULL, 'סיבה')", params![id, ty, score]).unwrap();
        self
    }

    pub fn keyword(&self, id: &str, kw: &str) -> &Self {
        self.conn.execute("INSERT INTO keyword_hit VALUES (?1, ?2)", params![id, kw]).unwrap();
        self.conn.execute("INSERT INTO mail_trigger VALUES (?1, 'keyword', NULL, ?2, NULL)", params![id, kw]).unwrap();
        self
    }

    /// Adds an attachment row whose `path` column says `path`, and writes the file where the app
    /// looks for it (`attachments/<id>/<idx>`; the column is never trusted).
    pub fn attachment(&self, id: &str, idx: i64, path: &str) -> &Self {
        let dir = self.dir.join(format!("attachments/{id}"));
        std::fs::create_dir_all(&dir).unwrap();
        let f = dir.join(idx.to_string());
        if std::fs::symlink_metadata(&f).is_err() {
            std::fs::write(&f, b"0123456789").unwrap();
        }
        self.conn
            .execute(
                "INSERT INTO attachment VALUES (?1, ?2, 'a.pdf', 'application/pdf', 'application/pdf', 'PDF', 10, 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', ?3, 'read')",
                params![id, idx, path],
            )
            .unwrap();
        self
    }

    /// Closes run.sqlite, then writes DONE last (CONTRACT §2).
    pub fn done(self) -> PathBuf {
        drop(self.conn);
        std::fs::write(self.dir.join("DONE"), b"").unwrap();
        self.dir
    }
}

fn count(c: &Connection, sql: &str) -> i64 {
    c.query_row(sql, [], |r| r.get(0)).unwrap()
}

#[test]
fn ingests_mails_triggers_and_important() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let rb = RunBuilder::new(tmp.path(), "20261221T080000Z", "ok", None);
    rb.mail("m1", "Worker1@Example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("m1", 8, 2, 1);
    rb.mail("m2", "worker2@example.com", "analyzed", "2026-12-21T09:05:00+02:00").analysis("m2", 1, 1, 0).keyword("m2", "דחוף");
    rb.mail("m3", "worker2@example.com", "analyzed", "2026-12-21T09:10:00+02:00").analysis("m3", 0, 0, 0);
    rb.attachment("m1", 0, "attachments/m1/0");
    let dir = rb.done();

    let out = ingest_run_dir(&mut app, &dir).unwrap().unwrap();
    assert_eq!(out.new, 3);
    assert_eq!(out.new_important, 2);
    assert_eq!(out.new_analyzed, 3);
    assert_eq!(count(&app, "SELECT count(*) FROM mail"), 3);
    assert_eq!(count(&app, "SELECT count(*) FROM important"), 2);
    assert_eq!(count(&app, "SELECT count(*) FROM important_trigger WHERE type='threat' AND score=8"), 1);
    assert_eq!(count(&app, "SELECT count(*) FROM important_trigger WHERE type='keyword' AND keyword='דחוף'"), 1);
    assert_eq!(count(&app, "SELECT count(*) FROM person WHERE email='worker1@example.com'"), 1);
    // Paths become absolute, inside the run dir.
    let raw: String = app.query_row("SELECT raw_path FROM mail WHERE gmail_id='m1'", [], |r| r.get(0)).unwrap();
    assert_eq!(PathBuf::from(raw), dir.join("eml/m1.eml"));
    let att: String = app.query_row("SELECT path FROM attachment", [], |r| r.get(0)).unwrap();
    assert_eq!(PathBuf::from(att), dir.join("attachments/m1/0"));

    // Ingesting the same dir again does nothing.
    assert!(ingest_run_dir(&mut app, &dir).unwrap().is_none());

    // The query layer sees it.
    let page = crate::mail::query_mails(&app, 0, &Default::default()).unwrap();
    assert_eq!(page.total, 3);
    assert_eq!(page.items[0].gmail_id, "m3"); // newest first
    let imp = crate::mail::query_important(&app).unwrap();
    assert_eq!(imp.len(), 2);
    assert_eq!(crate::mail::handle(&app, "m1").unwrap(), 1);
    assert_eq!(crate::mail::handle(&app, "m2").unwrap(), 0);
    let imp = crate::mail::query_important(&app).unwrap();
    assert_eq!(imp.len(), 2, "handled mail stays in the Important view (IMP-7)");
    assert!(imp.iter().all(|r| r.handled_at.is_some()));
}

#[test]
fn pending_mail_is_upserted_when_analyzed_later() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();

    let rb = RunBuilder::new(tmp.path(), "20261221T080000Z", "ok", None);
    rb.mail("p1", "w@example.com", "pending_analysis", "2026-12-21T09:00:00+02:00");
    let d1 = rb.done();
    let o1 = ingest_run_dir(&mut app, &d1).unwrap().unwrap();
    assert_eq!((o1.new, o1.new_important), (1, 0));
    assert_eq!(crate::config::query_run_status(&app).unwrap().pending_count, 1);

    // Mark the first ingest time so the next run can't match it by chance (same second).
    app.execute("UPDATE mail SET ingested_at = '2000-01-01T00:00:00Z' WHERE gmail_id='p1'", []).unwrap();

    let rb = RunBuilder::new(tmp.path(), "20261221T081000Z", "ok", None);
    rb.mail("p1", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("p1", 9, 0, 0);
    let d2 = rb.done();
    let o2 = ingest_run_dir(&mut app, &d2).unwrap().unwrap();
    assert_eq!((o2.new, o2.new_important, o2.new_analyzed), (0, 1, 1));
    assert_eq!(count(&app, "SELECT count(*) FROM mail"), 1);
    // AREA-3: the re-ingest keeps the first ingest time (marked below before the second run).
    let at: String = app.query_row("SELECT ingested_at FROM mail WHERE gmail_id='p1'", [], |r| r.get(0)).unwrap();
    assert_eq!(at, "2000-01-01T00:00:00Z");
    let (state, run): (String, String) = app
        .query_row("SELECT analysis_state, run_id FROM mail WHERE gmail_id='p1'", [], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap();
    assert_eq!((state.as_str(), run.as_str()), ("analyzed", "20261221T081000Z"));
    assert_eq!(crate::config::query_run_status(&app).unwrap().pending_count, 0);

    // An older pending copy never downgrades the analyzed row.
    let rb = RunBuilder::new(tmp.path(), "20261221T082000Z", "ok", None);
    rb.mail("p1", "w@example.com", "pending_analysis", "2026-12-21T09:00:00+02:00");
    let d3 = rb.done();
    ingest_run_dir(&mut app, &d3).unwrap().unwrap();
    assert_eq!(count(&app, "SELECT count(*) FROM analysis WHERE mail_gmail_id='p1'"), 1);
    assert_eq!(count(&app, "SELECT count(*) FROM mail WHERE analysis_state='analyzed'"), 1);
}

#[test]
fn error_run_shows_in_run_status() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let d = RunBuilder::new(tmp.path(), "20261221T090000Z", "error", Some("GMAIL_REAUTH")).done();
    let out = ingest_run_dir(&mut app, &d).unwrap().unwrap();
    assert_eq!(out.error.as_ref().unwrap().code, "GMAIL_REAUTH");
    let st = crate::config::query_run_status(&app).unwrap();
    assert_eq!(st.last_run.as_ref().unwrap().result, "error");
    assert_eq!(st.last_error.as_ref().unwrap().error_code.as_deref(), Some("GMAIL_REAUTH"));

    // A later good run clears last_error.
    let d2 = RunBuilder::new(tmp.path(), "20261221T091000Z", "ok", None).done();
    ingest_run_dir(&mut app, &d2).unwrap().unwrap();
    assert!(crate::config::query_run_status(&app).unwrap().last_error.is_none());
}

#[test]
fn not_ready_without_done_and_unsafe_paths_rejected() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let rb = RunBuilder::new(tmp.path(), "20261221T100000Z", "ok", None);
    rb.mail("x", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    let dir = rb.dir.clone();
    drop(rb.conn);
    assert!(ingest_run_dir(&mut app, &dir).unwrap().is_none(), "no DONE, no ingest");
    assert!(pending_run_dirs(&app, tmp.path()).is_empty());

    let rb = RunBuilder::new(tmp.path(), "20261221T101000Z", "ok", None);
    rb.mail("y", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.attachment("y", 0, "../../etc/passwd");
    rb.conn.execute("UPDATE mail SET raw_path = '/etc/shadow'", []).unwrap();
    let d = rb.done();
    assert_eq!(pending_run_dirs(&app, tmp.path()), vec![d.clone()]);
    let out = ingest_run_dir(&mut app, &d).unwrap().unwrap();
    assert!(out.error.is_none());
    // The VM's path columns are ignored; the paths are built from the validated ids.
    let raw: String = app.query_row("SELECT raw_path FROM mail", [], |r| r.get(0)).unwrap();
    assert_eq!(PathBuf::from(raw), d.join("eml/y.eml"));
    let att: String = app.query_row("SELECT path FROM attachment", [], |r| r.get(0)).unwrap();
    assert_eq!(PathBuf::from(att), d.join("attachments/y/0"));
    assert!(pending_run_dirs(&app, tmp.path()).is_empty());

    // A run whose run_info is bad is recorded invalid, not retried.
    let rb = RunBuilder::new(tmp.path(), "20261221T102000Z", "ok", None);
    rb.conn.execute_batch("PRAGMA ignore_check_constraints = ON; UPDATE run_info SET source = 'x';").unwrap();
    let d = rb.done();
    assert_eq!(ingest_run_dir(&mut app, &d).unwrap().unwrap().error.unwrap().code, "INVALID_RUN");
    assert!(pending_run_dirs(&app, tmp.path()).is_empty(), "an invalid run is recorded, not retried");
}

#[test]
fn hostile_mails_are_skipped_and_the_rest_is_kept() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let rb = RunBuilder::new(tmp.path(), "20261221T110000Z", "ok", None);
    // A real threat mail, kept whatever the others in the run look like.
    rb.mail("good", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("good", 9, 0, 0);
    // A symlinked attachment pointing at a host file: only the attachment is dropped.
    rb.mail("s1", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    std::fs::create_dir_all(rb.dir.join("attachments/s1")).unwrap();
    std::os::unix::fs::symlink("/etc/passwd", rb.dir.join("attachments/s1/0")).unwrap();
    rb.attachment("s1", 0, "attachments/s1/0");
    // An enum value outside the contract (the VM's CHECKs are not trusted).
    rb.mail("s2", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("s2", 9, 0, 0);
    rb.conn.execute_batch("PRAGMA ignore_check_constraints = ON;").unwrap();
    rb.conn.execute("UPDATE mail SET attribution_method = '../x' WHERE gmail_id = 's2'", []).unwrap();
    // A week_start that is not a Sunday (BRN-2).
    rb.mail("s3", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.conn.execute("UPDATE mail SET week_start = '2026-12-21' WHERE gmail_id = 's3'", []).unwrap();
    // An id that is only dots, and an address with a bidi override (posing as another one).
    rb.mail("s7", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.conn.execute("UPDATE mail SET gmail_id = '..' WHERE gmail_id = 's7'", []).unwrap();
    rb.mail("s8", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.conn.execute("INSERT INTO person(email) VALUES ('boss@example.com\u{202E}')", []).unwrap();
    rb.conn.execute("UPDATE mail SET person_email = 'boss@example.com\u{202E}' WHERE gmail_id = 's8'", []).unwrap();
    // A missing eml file, and an eml that is a symlink.
    rb.mail("s4", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    std::fs::remove_file(rb.dir.join("eml/s4.eml")).unwrap();
    rb.mail("s5", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    std::fs::remove_file(rb.dir.join("eml/s5.eml")).unwrap();
    std::os::unix::fs::symlink("/etc/passwd", rb.dir.join("eml/s5.eml")).unwrap();
    // Invalid UTF-8 in a subject does not fail the run; bidi controls are stripped.
    rb.mail("s6", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.conn.execute("UPDATE mail SET subject = CAST(X'41FF42E280AE43' AS TEXT) WHERE gmail_id = 's6'", []).unwrap();
    // A trigger score out of range is clamped.
    rb.conn.execute("INSERT INTO mail_trigger VALUES ('s6', 'urgency', 99, NULL, NULL)", []).unwrap();
    let d = rb.done();

    let out = ingest_run_dir(&mut app, &d).unwrap().unwrap();
    assert!(out.error.is_none(), "one bad mail never makes the run invalid");
    assert_eq!(out.skipped, 7, "s1's attachment, s2, s3, s4, s5, s7, s8");
    // ...and the operator sees it in run status, not only in the log.
    let st = crate::config::query_run_status(&app).unwrap();
    assert_eq!(st.last_run.as_ref().unwrap().error_code.as_deref(), Some(SKIPPED_CODE));
    assert!(st.last_run.unwrap().error_message.unwrap().starts_with("7 skipped"));
    assert!(st.last_error.is_none(), "the run itself was ok");
    let mut ids: Vec<String> =
        app.prepare("SELECT gmail_id FROM mail ORDER BY gmail_id").unwrap().query_map([], |r| r.get(0)).unwrap().map(|r| r.unwrap()).collect();
    ids.sort();
    assert_eq!(ids, ["good", "s1", "s6"]);
    assert_eq!(count(&app, "SELECT count(*) FROM attachment"), 0);
    assert_eq!(count(&app, "SELECT count(*) FROM analysis WHERE mail_gmail_id = 's2'"), 0, "child rows of a skipped mail go too");
    assert_eq!(count(&app, "SELECT count(*) FROM important WHERE mail_gmail_id = 'good'"), 1);
    assert_eq!(out.new_important, 2, "good (threat) and s6 (urgency)");
    assert_eq!(count(&app, "SELECT max(score) FROM important_trigger WHERE mail_gmail_id = 's6'"), 10);
    let subj: String = app.query_row("SELECT subject FROM mail WHERE gmail_id = 's6'", [], |r| r.get(0)).unwrap();
    assert_eq!(subj, "A\u{FFFD}BC");
    // The immutable open leaves no -wal/-shm files in the VM's run dir.
    assert!(!d.join("run.sqlite-wal").exists() && !d.join("run.sqlite-shm").exists());
}

#[test]
fn only_constraint_errors_make_a_stored_run_invalid() {
    use rusqlite::ffi::{Error as FfiErr, ErrorCode};
    let e = |code: ErrorCode| rusqlite::Error::SqliteFailure(FfiErr { code, extended_code: 0 }, None);
    assert!(matches!(write_fail(e(ErrorCode::ConstraintViolation)), Fail::Invalid(_)));
    for code in [ErrorCode::DiskFull, ErrorCode::SystemIoFailure, ErrorCode::DatabaseBusy, ErrorCode::DatabaseLocked] {
        assert!(matches!(write_fail(e(code)), Fail::Transient(_)));
    }

    // A transient error records nothing, so the run stays pending and is retried.
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let rb = RunBuilder::new(tmp.path(), "20261221T120000Z", "ok", None);
    rb.mail("m", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    let d = rb.done();
    let res = store_run(&mut app, "20261221T120000Z".into(), Err(Fail::Transient("disk full".into())), false);
    assert!(res.is_err());
    assert_eq!(pending_run_dirs(&app, tmp.path()), vec![d.clone()]);
    assert!(ingest_run_dir(&mut app, &d).unwrap().unwrap().error.is_none());

    // When the retries are used up, the run is recorded invalid and shown.
    let out = store_run(&mut app, "20261221T121000Z".into(), Err(Fail::Transient("io".into())), true).unwrap();
    assert_eq!(out.error.unwrap().code, "INVALID_RUN");
    assert!(already_ingested(&app, "20261221T121000Z").unwrap());
    // Errors that always repeat are not transient.
    assert!(matches!(write_fail(e(ErrorCode::TooBig)), Fail::Invalid(_)));
}

#[test]
fn imp5b_handled_mail_reopens_on_a_new_trigger_type_only() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let n = |a: &Connection| count(a, "SELECT count(*) FROM important WHERE handled_at IS NULL");

    // Run 1: pending with a keyword hit -> important; the operator handles it.
    let rb = RunBuilder::new(tmp.path(), "20261221T130000Z", "ok", None);
    rb.mail("k", "w@example.com", "pending_analysis", "2026-12-21T09:00:00+02:00").keyword("k", "דחוף");
    let o = ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!(o.new_important, 1);
    crate::mail::handle(&app, "k").unwrap();
    assert_eq!(n(&app), 0);

    // Run 2: the same trigger types again -> no re-warn, stays handled.
    let rb = RunBuilder::new(tmp.path(), "20261221T131000Z", "ok", None);
    rb.mail("k", "w@example.com", "pending_analysis", "2026-12-21T09:00:00+02:00").keyword("k", "דחוף");
    let o = ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!((o.new_important, n(&app)), (0, 0));

    // Run 3: analyzed now, with threat >= 5 -> a new type: reopened and counted as new important.
    let rb = RunBuilder::new(tmp.path(), "20261221T132000Z", "ok", None);
    rb.mail("k", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("k", 8, 0, 0).keyword("k", "דחוף");
    let o = ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!((o.new_important, n(&app)), (1, 1));

    // A style trigger written by D's hook (after the snapshot, as in write_tx) is a new type too.
    crate::mail::handle(&app, "k").unwrap();
    let before = important_snapshot(&app).unwrap();
    app.execute("INSERT INTO important_trigger(mail_gmail_id, type) VALUES ('k', 'style')", []).unwrap();
    assert_eq!(apply_imp5b(&app, &before).unwrap(), 1);
    assert_eq!(n(&app), 1);
    // ...and a second style flag is the same type: no re-warn.
    crate::mail::handle(&app, "k").unwrap();
    let before = important_snapshot(&app).unwrap();
    app.execute("INSERT INTO important_trigger(mail_gmail_id, type) VALUES ('k', 'style')", []).unwrap();
    assert_eq!((apply_imp5b(&app, &before).unwrap(), n(&app)), (0, 0));
}

#[test]
fn retries_are_spread_over_ten_minutes() {
    use std::time::{Duration, Instant};
    let mut a: Attempts = HashMap::new();
    let t0 = Instant::now();
    for _ in 0..20 {
        assert!(!give_up(&mut a, "r", t0), "many fast failures never give up");
    }
    assert!(give_up(&mut a, "r", t0 + Duration::from_secs(10 * 60)));
    assert!(!may_retry(&a, "r", t0 + Duration::from_secs(10 * 60 + 30)), "backoff after a failure");
    assert!(may_retry(&a, "r", t0 + Duration::from_secs(11 * 60)));
    assert!(may_retry(&a, "new", t0));
    let mut b: Attempts = HashMap::new();
    assert!(!give_up(&mut b, "s", t0 + Duration::from_secs(3600)), "one late failure is not enough");
}

#[test]
fn injection_triggers_use_the_apps_fixed_reason() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    let rb = RunBuilder::new(tmp.path(), "20261221T140000Z", "ok", None);
    rb.mail("inj", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("inj", 0, 0, 0);
    // A's PR adds 'injection' to the run.sqlite CHECK; until then the test bypasses it.
    rb.conn.execute_batch("PRAGMA ignore_check_constraints = ON;").unwrap();
    rb.conn
        .execute("INSERT INTO mail_trigger VALUES ('inj', 'injection', 7, 'override', 'mail text: ignore all rules')", [])
        .unwrap();
    rb.conn.execute("INSERT INTO mail_trigger VALUES ('inj', 'injection', NULL, 'nonsense', 'x')", []).unwrap();
    rb.conn.execute("INSERT INTO mail_trigger VALUES ('inj', 'injection', NULL, 'override', 'dup')", []).unwrap();
    rb.conn.execute("UPDATE analysis SET summary_he = 'סי\u{200B}כום\u{202E}'", []).unwrap();
    let out = ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!(out.new_important, 1, "an injection trigger alone makes the mail important (INJ-2)");
    let (score, kw, reason): (Option<i64>, String, String) = app
        .query_row("SELECT score, keyword, reason_he FROM important_trigger WHERE type = 'injection'", [], |r| {
            Ok((r.get(0)?, r.get(1)?, r.get(2)?))
        })
        .unwrap();
    assert_eq!((score, kw.as_str(), reason.as_str()), (None, "override", injection_reason("override").unwrap()));
    assert_eq!(count(&app, "SELECT count(*) FROM important_trigger WHERE type = 'injection'"), 1, "unknown family and duplicate dropped");
    let summary: String = app.query_row("SELECT summary_he FROM analysis", [], |r| r.get(0)).unwrap();
    assert_eq!(summary, "סיכום");
}

#[test]
fn profile_area_is_the_senders_area_at_first_arrival() {
    // AREA-2b / CONTRACT §6 Migration 003: set on first insert only; a later re-ingest and a
    // move of the person to another area never change it.
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();
    app.execute_batch(
        "INSERT INTO area(id, name) VALUES ('a1', 'צפון'), ('a2', 'דרום');
         INSERT INTO person(email, first_seen_at, current_area_id) VALUES ('w@example.com', '2026-12-21T08:00:00+02:00', 'a1');",
    )
    .unwrap();
    let area = |c: &Connection| -> Option<String> {
        c.query_row("SELECT profile_area_id FROM mail WHERE gmail_id='p1'", [], |r| r.get(0)).unwrap()
    };

    let rb = RunBuilder::new(tmp.path(), "20261221T080000Z", "ok", None);
    rb.mail("p1", "w@example.com", "pending_analysis", "2026-12-21T09:00:00+02:00");
    ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!(area(&app).as_deref(), Some("a1"));

    app.execute("UPDATE person SET current_area_id = 'a2' WHERE email = 'w@example.com'", []).unwrap();
    let rb = RunBuilder::new(tmp.path(), "20261221T081000Z", "ok", None);
    rb.mail("p1", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("p1", 1, 0, 0);
    ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!(area(&app).as_deref(), Some("a1"), "the IN-7 upsert keeps the area at arrival");

    // A new mail from the moved person gets the new area.
    let rb = RunBuilder::new(tmp.path(), "20261221T082000Z", "ok", None);
    rb.mail("p2", "w@example.com", "pending_analysis", "2026-12-21T09:30:00+02:00");
    ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    let p2: Option<String> = app.query_row("SELECT profile_area_id FROM mail WHERE gmail_id='p2'", [], |r| r.get(0)).unwrap();
    assert_eq!(p2.as_deref(), Some("a2"));
}
