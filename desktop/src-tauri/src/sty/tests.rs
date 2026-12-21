use super::*;
use super::testutil::{db, mail};

fn fj(pairs: &[(&str, f64)]) -> String {
    let mut f: Features = stats::FEATURE_KEYS.iter().map(|k| (k.to_string(), 0.0)).collect();
    f.insert("send_hour".into(), 10.0);
    for (k, v) in pairs {
        f.insert(k.to_string(), *v);
    }
    serde_json::to_string(&f).unwrap()
}

fn calm(i: usize) -> String {
    fj(&[("char_len", 300.0 + 7.0 * i as f64), ("avg_sentence_len", 15.0 + (i % 3) as f64), ("ratio_he", 1.0), ("has_greeting", 1.0), ("has_signoff", 1.0)])
}

fn odd() -> String {
    fj(&[("char_len", 90.0), ("avg_sentence_len", 5.0), ("ratio_he", 1.0)])
}

fn at(i: usize) -> String {
    format!("2026-12-{:02}T09:00:00+02:00", 1 + i)
}

fn seed(c: &Connection, email: &str, n: usize) -> Vec<String> {
    (0..n)
        .map(|i| {
            let id = format!("{email}-{i}");
            mail(c, &id, email, &at(i), &calm(i), 1);
            id
        })
        .collect()
}

fn count(c: &Connection, sql: &str) -> i64 {
    c.query_row(sql, [], |r| r.get(0)).unwrap()
}

#[test]
fn no_flag_before_min_baseline_then_flag() {
    let c = db();
    let ids = seed(&c, "w@x", 4);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 8);
    flag_new(&c, &["odd1".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 0, "only 4 earlier mails");
    assert!(!person_style(&c, "w@x").unwrap().has_baseline || count(&c, "SELECT COUNT(*) FROM mail") >= 5);

    let c = db();
    let ids = seed(&c, "w@x", 5);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 8);
    flag_new(&c, &["odd1".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag WHERE mail_gmail_id='odd1'"), 1);
}

#[test]
fn flag_writes_trigger_and_important() {
    let c = db();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 8);
    flag_new(&c, &["odd1".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM important WHERE mail_gmail_id='odd1'"), 1);
    let (reason, sj): (String, String) = c
        .query_row("SELECT reason_he, signals_json FROM important_trigger WHERE mail_gmail_id='odd1' AND type='style'", [], |r| Ok((r.get(0)?, r.get(1)?)))
        .unwrap();
    assert_eq!(reason, STYLE_REASON_HE);
    let sig: Vec<SignalJson> = serde_json::from_str(&sj).unwrap();
    assert!(sig.iter().any(|s| s.feature == "has_greeting" && s.z.is_some()));
    assert!(sig.iter().any(|s| s.feature == "distress" && s.value == 8.0 && s.z.is_none()));
    // nothing flagged among the calm seeds
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 1);
    // idempotent: second call doesn't duplicate
    flag_new(&c, &["odd1".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM important_trigger WHERE type='style'"), 1);
}

#[test]
fn existing_important_row_is_kept() {
    let c = db();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 8);
    c.execute("INSERT INTO important VALUES ('odd1','2020-01-01T00:00:00+02:00','2020-01-02T00:00:00+02:00')", []).unwrap();
    flag_new(&c, &["odd1".into()]).unwrap();
    // Only that the row exists and isn't duplicated: resetting handled_at for a new trigger
    // type (IMP-5b) is B's ingest, so this test doesn't pin it either way.
    assert_eq!(count(&c, "SELECT COUNT(*) FROM important WHERE mail_gmail_id='odd1'"), 1);
}

#[test]
fn flagged_mails_left_out_of_baseline() {
    let c = db();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    // 3 odd mails in a row: each is flagged and none shifts the baseline
    for k in 0..3 {
        let id = format!("odd{k}");
        mail(&c, &id, "w@x", &at(10 + k), &odd(), 2);
        flag_new(&c, &[id]).unwrap();
    }
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 3);
    let p = person_style(&c, "w@x").unwrap();
    assert_eq!(p.baseline_n, 6);
    let g = p.features.iter().find(|f| f.feature == "has_greeting").unwrap();
    assert_eq!(g.mean, 1.0);
    assert_eq!(p.recent_flags.len(), 3);
    assert_eq!(p.recent_flags[0].mail_id, "odd2"); // newest first
}

#[test]
fn whole_run_in_one_call_uses_sent_order() {
    // first ingest contains seeds AND the odd mail; order is by sent time, not by id list
    let c = db();
    let mut ids = seed(&c, "w@x", 6);
    mail(&c, "aaa-odd", "w@x", &at(10), &odd(), 2);
    ids.insert(0, "aaa-odd".into());
    flag_new(&c, &ids).unwrap();
    let flagged: Vec<String> = c.prepare("SELECT mail_gmail_id FROM style_flag").unwrap().query_map([], |r| r.get(0)).unwrap().map(Result::unwrap).collect();
    assert_eq!(flagged, vec!["aaa-odd".to_string()]);
}

#[test]
fn sent_order_uses_real_instant_across_offsets() {
    let c = db();
    let ids = seed(&c, "w@x", 5);
    flag_new(&c, &ids).unwrap();
    // 2026-12-06T08:30+00:00 is 10:30+02:00: after the seeds
    mail(&c, "late", "w@x", "2026-12-06T08:30:00+00:00", &odd(), 2);
    flag_new(&c, &["late".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 1);
}

#[test]
fn settings_drive_thresholds() {
    let c = db();
    c.execute("INSERT OR REPLACE INTO settings VALUES ('sty_min_baseline','8')", []).unwrap();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 2);
    flag_new(&c, &["odd1".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 0);
    assert!(!person_style(&c, "w@x").unwrap().has_baseline);

    let c = db();
    c.execute("INSERT OR REPLACE INTO settings VALUES ('sty_min_features','9')", []).unwrap();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 2);
    flag_new(&c, &["odd1".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 0);
}

#[test]
fn garbage_settings_fall_back_to_defaults() {
    let c = db();
    c.execute_batch("INSERT OR REPLACE INTO settings VALUES ('sty_sigma','abc'),('sty_window','-3'),('sty_min_features','0');").unwrap();
    let t = thresholds(&c);
    assert_eq!(t.sigma, 2.0);
    assert_eq!(t.window, 30);
    assert_eq!(t.min_features, 1);
}

#[test]
fn bad_feature_json_is_ignored() {
    let c = db();
    let ids = seed(&c, "w@x", 6);
    mail(&c, "bad", "w@x", &at(10), "not json", 2);
    let mut all = ids.clone();
    all.push("bad".into());
    flag_new(&c, &all).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 0);
}

#[test]
fn pending_mail_is_skipped() {
    let c = db();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "p", "w@x", &at(10), &odd(), 2);
    c.execute("UPDATE mail SET analysis_state='pending_analysis' WHERE gmail_id='p'", []).unwrap();
    flag_new(&c, &["p".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 0);
}

#[test]
fn get_style_reports_flag_and_distress() {
    let c = db();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 8);
    c.execute("INSERT INTO important_trigger(mail_gmail_id,type,score,reason_he) VALUES ('odd1','distress',8,'סיבה')", []).unwrap();
    flag_new(&c, &["odd1".into()]).unwrap();
    let s = mail_style(&c, "odd1").unwrap();
    assert!(s.flagged && s.distress_triggered);
    assert_eq!(s.distress, Some(8));
    let calm = mail_style(&c, &ids[0]).unwrap();
    assert!(!calm.flagged && !calm.distress_triggered && calm.signals.is_empty());
    let none = mail_style(&c, "nope").unwrap();
    assert_eq!(none.distress, None);
}

#[test]
fn new_person_has_no_baseline() {
    let c = db();
    super::testutil::person(&c, "new@x");
    let p = person_style(&c, "new@x").unwrap();
    assert!(!p.has_baseline);
    assert_eq!(p.baseline_n, 0);
    assert!(p.features.is_empty() && p.recent_flags.is_empty());
}

#[test]
fn hook_signature_returns_string_error() {
    let c = rusqlite::Connection::open_in_memory().unwrap(); // no tables
    assert!(on_ingested(&c, &["x".into()]).is_err());
    let c = db();
    assert!(on_ingested(&c, &[]).is_ok());
}

#[test]
fn works_through_a_savepoint() {
    let mut c = db();
    let ids = seed(&c, "w@x", 6);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 8);
    let mut tx = c.transaction().unwrap();
    {
        let sp = tx.savepoint().unwrap();
        on_ingested(&sp, &["odd1".into()]).unwrap();
        sp.commit().unwrap();
    }
    tx.commit().unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM important WHERE mail_gmail_id='odd1'"), 1);
}

#[test]
fn unparseable_dates_do_not_panic() {
    let c = db();
    for (i, at) in ["2026-12-01T09:00:00+02:00", "garbage", "2026-12-02T07:00:00+00:00", "", "2026-12-03T09:00:00-05:00", "x", "2026-12-04T09:00:00+02:00"].iter().enumerate() {
        mail(&c, &format!("m{i}"), "w@x", at, &calm(i), 1);
    }
    let ids: Vec<String> = (0..7).map(|i| format!("m{i}")).collect();
    flag_new(&c, &ids).unwrap();
    assert!(person_style(&c, "w@x").unwrap().has_baseline);
}

#[test]
fn flagged_earlier_mail_still_counts_toward_min_baseline() {
    let c = db();
    let ids = seed(&c, "w@x", 5);
    flag_new(&c, &ids).unwrap();
    mail(&c, "odd1", "w@x", &at(10), &odd(), 2);
    flag_new(&c, &["odd1".into()]).unwrap();
    mail(&c, "odd2", "w@x", &at(11), &odd(), 2);
    flag_new(&c, &["odd2".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 2);
}

/// Gate 1 (IMP-1b): through B's real ingest, a style flag makes the mail important and
/// counts in `new_important`, which is what starts B's banner, sound and push.
#[test]
fn style_flag_through_b_ingest_counts_as_new_important() {
    use crate::ingest::tests::RunBuilder;
    let tmp = tempfile::tempdir().unwrap();
    let mut app = crate::ingest::tests::app_db();

    let rb = RunBuilder::new(tmp.path(), "20261221T080000Z", "ok", None);
    for i in 0..6 {
        let id = format!("s{i}");
        rb.mail(&id, "noa@example.com", "analyzed", &at(i)).analysis(&id, 0, 1, 1);
        rb.conn.execute("UPDATE mail SET style_features = ?1 WHERE gmail_id = ?2", rusqlite::params![calm(i), id]).unwrap();
    }
    let out = crate::ingest::ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!(out.new_important, 0, "calm seeds raise nothing");

    let rb = RunBuilder::new(tmp.path(), "20261221T090000Z", "ok", None);
    rb.mail("odd", "noa@example.com", "analyzed", &at(10)).analysis("odd", 0, 1, 2);
    rb.conn.execute("UPDATE mail SET style_features = ?1 WHERE gmail_id = 'odd'", [odd()]).unwrap();
    let out = crate::ingest::ingest_run_dir(&mut app, &rb.done()).unwrap().unwrap();
    assert_eq!(out.new_important, 1, "the style flag alone makes it important");
    assert_eq!(count(&app, "SELECT COUNT(*) FROM important_trigger WHERE mail_gmail_id='odd' AND type='style'"), 1);
    let imp = crate::mail::query_important(&app).unwrap();
    let row = imp.iter().find(|r| r.gmail_id == "odd").expect("in the Important view");
    let t = row.triggers.iter().find(|t| t.r#type == "style").expect("style trigger on the row");
    assert!(t.signals_json.as_deref().is_some_and(|s| s.contains("has_greeting")));
    assert!(person_style(&app, "noa@example.com").unwrap().has_baseline);
}

/// Gate 1/2 check on real features (ignored; needs run dirs built from docs/DEMO-MAILS.md with
/// vm/sty/features.py). STY_GATE1_RUNS = dir of run dirs, STY_GATE1_OUT = where to dump the
/// get_style / get_person_style / list_important JSON for the screenshot harness.
#[test]
#[ignore]
fn demo_mails_flags_and_dump() {
    let (Ok(runs), Ok(out)) = (std::env::var("STY_GATE1_RUNS"), std::env::var("STY_GATE1_OUT")) else { return };
    let mut app = crate::ingest::tests::app_db();
    let mut dirs: Vec<_> = std::fs::read_dir(&runs).unwrap().map(|e| e.unwrap().path()).collect();
    dirs.sort();
    for d in &dirs {
        crate::ingest::ingest_run_dir(&mut app, d).unwrap().expect("ingested");
    }
    let flagged: Vec<String> =
        app.prepare("SELECT mail_gmail_id FROM style_flag ORDER BY 1").unwrap().query_map([], |r| r.get(0)).unwrap().map(Result::unwrap).collect();
    println!("flagged: {flagged:?}");
    assert!(flagged.contains(&"demo-2002".to_string()), "distressed flagged");
    assert!(flagged.contains(&"demo-4004".to_string()), "impersonation flagged");
    assert!(!flagged.contains(&"demo-6006".to_string()), "normal not flagged");
    assert!(flagged.iter().all(|m| m.starts_with("demo-")), "no seed mail flagged");

    let out = std::path::PathBuf::from(out);
    std::fs::create_dir_all(&out).unwrap();
    let ids: Vec<String> = app.prepare("SELECT gmail_id FROM mail").unwrap().query_map([], |r| r.get(0)).unwrap().map(Result::unwrap).collect();
    let styles: serde_json::Map<String, serde_json::Value> =
        ids.iter().map(|id| (id.clone(), serde_json::to_value(mail_style(&app, id).unwrap()).unwrap())).collect();
    let people: Vec<String> = app.prepare("SELECT email FROM person").unwrap().query_map([], |r| r.get(0)).unwrap().map(Result::unwrap).collect();
    let persons: serde_json::Map<String, serde_json::Value> =
        people.iter().map(|p| (p.clone(), serde_json::to_value(person_style(&app, p).unwrap()).unwrap())).collect();
    let important = serde_json::to_value(crate::mail::query_important(&app).unwrap()).unwrap();
    let dump = serde_json::json!({ "get_style": styles, "get_person_style": persons, "list_important": important });
    std::fs::write(out.join("gate1.json"), serde_json::to_string_pretty(&dump).unwrap()).unwrap();
}

#[test]
fn malformed_date_header_still_flags() {
    // No usable date at all: the mail counts as the newest, so it is compared with the whole history.
    let c = db();
    let ids = seed(&c, "w@x", 5);
    flag_new(&c, &ids).unwrap();
    mail(&c, "bad", "w@x", "Mon, 32 Foo 2026 99:99", &odd(), 8);
    flag_new(&c, &["bad".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag WHERE mail_gmail_id='bad'"), 1);
    assert_eq!(count(&c, "SELECT COUNT(*) FROM important_trigger WHERE mail_gmail_id='bad' AND type='style'"), 1);
}

#[test]
fn malformed_date_header_falls_back_to_internal_date() {
    let c = db();
    let ids = seed(&c, "w@x", 5);
    flag_new(&c, &ids).unwrap();
    // internal_date = 2026-11-01: older than every seed, so there is no history before it
    mail(&c, "bad", "w@x", "garbage", &odd(), 8);
    c.execute("UPDATE mail SET internal_date = 1793520000000 WHERE gmail_id = 'bad'", []).unwrap();
    flag_new(&c, &["bad".into()]).unwrap();
    assert_eq!(count(&c, "SELECT COUNT(*) FROM style_flag"), 0, "placed by internal_date, not as newest");
    let order: Vec<String> = person_rows(&c, "w@x").unwrap().into_iter().map(|r| r.id).collect();
    assert_eq!(order.first().map(String::as_str), Some("bad"));
}

#[test]
fn recent_flags_sorted_by_instant_not_text() {
    let c = db();
    // 12 flags on consecutive days, plus two whose text order disagrees with their instants.
    for i in 0..12 {
        let id = format!("f{i:02}");
        mail(&c, &id, "w@x", &format!("2026-11-{:02}T09:00:00+02:00", 1 + i), &calm(i), 1);
        c.execute("INSERT INTO style_flag VALUES (?1, 'w@x', '[]', 'now')", [&id]).unwrap();
    }
    mail(&c, "utc", "w@x", "2026-12-10T01:00:00+00:00", &calm(0), 1); // 01:00Z, the newest
    mail(&c, "east", "w@x", "2026-12-10T02:00:00+05:00", &calm(0), 1); // 21:00Z the day before
    mail(&c, "undated", "w@x", "garbage", &calm(0), 1); // no date: counts as newest of all
    for id in ["utc", "east", "undated"] {
        c.execute("INSERT INTO style_flag VALUES (?1, 'w@x', '[]', 'now')", [id]).unwrap();
    }
    let got: Vec<String> = person_style(&c, "w@x").unwrap().recent_flags.into_iter().map(|f| f.mail_id).collect();
    assert_eq!(got.len(), 10);
    assert_eq!(&got[..4], ["undated", "utc", "east", "f11"]);
    assert_eq!(got[9], "f05", "3 special + f11..f05");
}
