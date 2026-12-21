//! Gate 1 ingest tests: a run.sqlite built from the CONTRACT §4 DDL, in a temp dir, plus DONE.

use super::*;
use rusqlite::Connection;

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

    pub fn keyword(&self, id: &str, kw: &str) -> &Self {
        self.conn.execute("INSERT INTO keyword_hit VALUES (?1, ?2)", params![id, kw]).unwrap();
        self.conn.execute("INSERT INTO mail_trigger VALUES (?1, 'keyword', NULL, ?2, NULL)", params![id, kw]).unwrap();
        self
    }

    pub fn attachment(&self, id: &str, idx: i64, path: &str) -> &Self {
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

    let rb = RunBuilder::new(tmp.path(), "20261221T081000Z", "ok", None);
    rb.mail("p1", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00").analysis("p1", 9, 0, 0);
    let d2 = rb.done();
    let o2 = ingest_run_dir(&mut app, &d2).unwrap().unwrap();
    assert_eq!((o2.new, o2.new_important, o2.new_analyzed), (0, 1, 1));
    assert_eq!(count(&app, "SELECT count(*) FROM mail"), 1);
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
    let d = rb.done();
    assert_eq!(pending_run_dirs(&app, tmp.path()), vec![d.clone()]);
    let out = ingest_run_dir(&mut app, &d).unwrap().unwrap();
    assert_eq!(out.error.unwrap().code, "INVALID_RUN");
    assert_eq!(count(&app, "SELECT count(*) FROM mail"), 0);
    assert!(pending_run_dirs(&app, tmp.path()).is_empty(), "an invalid run is recorded, not retried");
}

#[test]
fn hostile_runs_are_rejected() {
    let tmp = tempfile::tempdir().unwrap();
    let mut app = app_db();

    // A symlinked attachment pointing at a host file.
    let rb = RunBuilder::new(tmp.path(), "20261221T110000Z", "ok", None);
    rb.mail("s1", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.attachment("s1", 0, "attachments/s1/0");
    std::fs::create_dir_all(rb.dir.join("attachments/s1")).unwrap();
    std::os::unix::fs::symlink("/etc/passwd", rb.dir.join("attachments/s1/0")).unwrap();
    let d = rb.done();
    assert_eq!(ingest_run_dir(&mut app, &d).unwrap().unwrap().error.unwrap().code, "INVALID_RUN");

    // An enum value outside the contract (the VM's CHECKs are not trusted).
    let rb = RunBuilder::new(tmp.path(), "20261221T111000Z", "ok", None);
    rb.mail("s2", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.conn.execute_batch("PRAGMA ignore_check_constraints = ON;").unwrap();
    rb.conn.execute("UPDATE mail SET attribution_method = '../x'", []).unwrap();
    let d = rb.done();
    assert_eq!(ingest_run_dir(&mut app, &d).unwrap().unwrap().error.unwrap().code, "INVALID_RUN");

    // A week_start that is not a Sunday (BRN-2).
    let rb = RunBuilder::new(tmp.path(), "20261221T112000Z", "ok", None);
    rb.mail("s3", "w@example.com", "analyzed", "2026-12-21T09:00:00+02:00");
    rb.conn.execute("UPDATE mail SET week_start = '2026-12-21'", []).unwrap();
    let d = rb.done();
    assert_eq!(ingest_run_dir(&mut app, &d).unwrap().unwrap().error.unwrap().code, "INVALID_RUN");

    assert_eq!(count(&app, "SELECT count(*) FROM mail"), 0);
    // The immutable open leaves no -wal/-shm files in the VM's run dir.
    assert!(!d.join("run.sqlite-wal").exists() && !d.join("run.sqlite-shm").exists());
}
