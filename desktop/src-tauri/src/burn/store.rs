//! Reading what to burn from app.sqlite (spec docs/specs/track-C.md §5.1, §5.2).
//!
//! A mail is **burned** when it is on a disc whose status is `ok`. A `bad` disc never makes a mail
//! burned (BRN-7/8). The week is `mail.week_start`, the Sunday the VM computed from the original send
//! time in operator local time (BRN-2); it is never recomputed here.

use std::collections::HashSet;

use rusqlite::{params, Connection, OptionalExtension};

use super::plan::{plan_week, SrcAttachment, SrcMail, PAYLOAD_LIMIT};
use super::{DiscRow, WeekSummary};

/// Stands in for an unnamed person's name when only sizes are estimated (`list_weeks`). Burning an
/// unnamed person is refused by the planner (PER-3).
const ESTIMATE_NAME: &str = "XXXXXXXXXXXXXXXXXXXX";

const BURNED_SQL: &str = "EXISTS (SELECT 1 FROM disc_mail dm JOIN disc d ON d.id = dm.disc_id \
                          WHERE dm.mail_gmail_id = m.gmail_id AND d.status = 'ok')";

/// A mail to plan, with its week and whether it is already burned.
#[derive(Debug, Clone)]
pub struct WeekMail {
    pub mail: SrcMail,
    pub week_start: String,
    pub burned: bool,
}

/// `Ok(None)`: no such person. `Ok(Some(None))`: the person has no name yet.
pub fn person_name(conn: &Connection, email: &str) -> rusqlite::Result<Option<Option<String>>> {
    conn.query_row("SELECT name FROM person WHERE email = ?1", [email], |r| r.get::<_, Option<String>>(0))
        .optional()
}

/// The person's mails, all weeks or one, each with its attachments in idx order.
pub fn load_mails(conn: &Connection, email: &str, week_start: Option<&str>) -> Result<Vec<WeekMail>, String> {
    let sql = format!(
        "SELECT m.gmail_id, m.original_sent_at, m.headers_text, m.body_text, m.week_start, {BURNED_SQL} \
         FROM mail m WHERE m.person_email = ?1 AND (?2 IS NULL OR m.week_start = ?2)"
    );
    let mut stmt = conn.prepare(&sql).map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map(params![email, week_start], |r| {
            Ok(WeekMail {
                mail: SrcMail {
                    gmail_id: r.get(0)?,
                    original_sent_at: r.get(1)?,
                    headers_text: r.get(2)?,
                    body_text: r.get(3)?,
                    attachments: Vec::new(),
                },
                week_start: r.get(4)?,
                burned: r.get(5)?,
            })
        })
        .map_err(|e| e.to_string())?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(|e| e.to_string())?;

    let mut att = conn
        .prepare(
            "SELECT idx, original_name, mime_declared, mime_sniffed, type_group, size, path, sha256 \
             FROM attachment WHERE mail_gmail_id = ?1 ORDER BY idx",
        )
        .map_err(|e| e.to_string())?;
    let mut out = rows;
    for wm in &mut out {
        let list = att
            .query_map([&wm.mail.gmail_id], |r| {
                Ok((
                    r.get::<_, i64>(0)?,
                    r.get::<_, String>(1)?,
                    r.get::<_, Option<String>>(2)?,
                    r.get::<_, Option<String>>(3)?,
                    r.get::<_, String>(4)?,
                    r.get::<_, i64>(5)?,
                    r.get::<_, String>(6)?,
                    r.get::<_, String>(7)?,
                ))
            })
            .map_err(|e| e.to_string())?
            .collect::<rusqlite::Result<Vec<_>>>()
            .map_err(|e| e.to_string())?;
        for (idx, original_name, mime_declared, mime_sniffed, type_group, size, path, sha256) in list {
            let size = u64::try_from(size)
                .map_err(|_| format!("bad_attachment_size:{}:{idx}", wm.mail.gmail_id))?;
            wm.mail.attachments.push(SrcAttachment {
                idx,
                original_name,
                mime_declared,
                mime_sniffed,
                type_group,
                size,
                path,
                sha256,
            });
        }
    }
    Ok(out)
}

/// `list_weeks`: one row per week with mail from this person, newest first (spec §5.2).
pub fn week_summaries(conn: &Connection, email: &str) -> Result<Vec<WeekSummary>, String> {
    let name = person_name(conn, email).map_err(|e| e.to_string())?.ok_or("unknown_person")?;
    let name = name.filter(|n| !n.trim().is_empty());
    let mut weeks: std::collections::BTreeMap<String, Vec<WeekMail>> = Default::default();
    for wm in load_mails(conn, email, None)? {
        weeks.entry(wm.week_start.clone()).or_default().push(wm);
    }
    let mut out = Vec::with_capacity(weeks.len());
    for (week_start, mails) in weeks.into_iter().rev() {
        let mail_count = mails.len() as i64;
        let already_burned = mails.iter().filter(|m| m.burned).count() as i64;
        let everything: Vec<SrcMail> = mails.iter().map(|m| m.mail.clone()).collect();
        let unburned: Vec<SrcMail> = mails.into_iter().filter(|m| !m.burned).map(|m| m.mail).collect();
        let (mut unburned_bytes, mut discs_needed, mut plan_error) = (0i64, 0i64, None);
        if !unburned.is_empty() {
            match plan_week(Some(name.as_deref().unwrap_or(ESTIMATE_NAME)), unburned, PAYLOAD_LIMIT) {
                Ok(p) => {
                    unburned_bytes = p.discs.iter().map(|d| d.bytes as i64).sum();
                    discs_needed = p.discs.len() as i64;
                }
                Err(e) => plan_error = Some(e.to_string()),
            }
        }
        // What a whole-week re-burn (BRN-5) would take. The same plan as above when nothing is burned yet.
        let (all_bytes, all_discs, all_plan_error) = if already_burned == 0 {
            (unburned_bytes, discs_needed, plan_error.clone())
        } else {
            match plan_week(Some(name.as_deref().unwrap_or(ESTIMATE_NAME)), everything, PAYLOAD_LIMIT) {
                Ok(p) => (p.discs.iter().map(|d| d.bytes as i64).sum(), p.discs.len() as i64, None),
                Err(e) => (0, 0, Some(e.to_string())),
            }
        };
        out.push(WeekSummary {
            week_start,
            mail_count,
            unburned_count: mail_count - already_burned,
            already_burned,
            unburned_bytes,
            discs_needed,
            all_bytes,
            all_discs,
            plan_error,
            all_plan_error,
            next: None,
        });
    }
    Ok(out)
}

/// Which mails one burn takes (BRN-4/5).
#[derive(Debug, Clone, PartialEq)]
pub enum Choice {
    /// The week has no mail from this person.
    Empty,
    /// Everything in the week is already burned: the operator confirms once, then it is burned again.
    NeedsConfirm(usize),
    Mails(Vec<SrcMail>),
}

/// BRN-4: a burn takes the week's unburned mail. BRN-5: with `confirm` it takes the whole week again,
/// burned mail included; without it, a week that is entirely burned asks for that confirmation.
///
/// `done` is set while a whole-week re-burn is going on over several discs: the mails already put on
/// an ok disc since it started. The re-burn goes on with the rest, without asking again.
pub fn choose(all: Vec<WeekMail>, confirm: bool, done: Option<&HashSet<String>>) -> Choice {
    if all.is_empty() {
        return Choice::Empty;
    }
    if let Some(done) = done {
        let rest: Vec<SrcMail> =
            all.iter().filter(|m| !done.contains(&m.mail.gmail_id)).map(|m| m.mail.clone()).collect();
        if !rest.is_empty() {
            return Choice::Mails(rest);
        }
    }
    if confirm {
        return Choice::Mails(all.into_iter().map(|m| m.mail).collect());
    }
    let unburned: Vec<SrcMail> = all.iter().filter(|m| !m.burned).map(|m| m.mail.clone()).collect();
    if unburned.is_empty() {
        Choice::NeedsConfirm(all.len())
    } else {
        Choice::Mails(unburned)
    }
}

/// The highest disc id so far (0 if none): the mark a burn session counts its discs from.
pub fn max_disc_id(conn: &Connection) -> Result<i64, String> {
    conn.query_row("SELECT COALESCE(MAX(id), 0) FROM disc", [], |r| r.get(0)).map_err(|e| e.to_string())
}

/// Mails this person's week put on an ok disc after `since` (a disc id).
pub fn burned_since(conn: &Connection, email: &str, week_start: &str, since: i64) -> Result<HashSet<String>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT dm.mail_gmail_id FROM disc_mail dm JOIN disc d ON d.id = dm.disc_id \
             WHERE d.person_email = ?1 AND d.week_start = ?2 AND d.status = 'ok' AND d.id > ?3",
        )
        .map_err(|e| e.to_string())?;
    let ids = stmt
        .query_map(params![email, week_start, since], |r| r.get::<_, String>(0))
        .map_err(|e| e.to_string())?
        .collect::<rusqlite::Result<HashSet<_>>>()
        .map_err(|e| e.to_string())?;
    Ok(ids)
}

/// How many ok discs this person's week got after `since`.
pub fn ok_discs_since(conn: &Connection, email: &str, week_start: &str, since: i64) -> Result<i64, String> {
    conn.query_row(
        "SELECT COUNT(*) FROM disc WHERE person_email = ?1 AND week_start = ?2 AND status = 'ok' AND id > ?3",
        params![email, week_start, since],
        |r| r.get(0),
    )
    .map_err(|e| e.to_string())
}

/// Records a finished burn in one transaction (BRN-7/8). `ok` needs the ISO's sha256 and makes the
/// mails burned; `bad` stores the reason, its mails stay unburned (a bad disc never counts). A failure
/// before anything was written is recorded too, so the history shows every attempt (Q7).
pub fn record_disc(
    conn: &mut Connection,
    email: &str,
    week_start: &str,
    label: &str,
    mail_ids: &[String],
    result: Result<&str, &str>,
) -> Result<i64, String> {
    let (status, sha, error) = match result {
        Ok(sha) => ("ok", Some(sha), None),
        Err(reason) => ("bad", None, Some(reason)),
    };
    let tx = conn.transaction().map_err(|e| e.to_string())?;
    tx.execute(
        "INSERT INTO disc (label, person_email, week_start, status, burned_at, iso_sha256, error) \
         VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7)",
        params![label, email, week_start, status, crate::db::now_iso(), sha, error],
    )
    .map_err(|e| e.to_string())?;
    let id = tx.last_insert_rowid();
    for m in mail_ids {
        tx.execute("INSERT OR IGNORE INTO disc_mail (disc_id, mail_gmail_id) VALUES (?1, ?2)", params![id, m])
            .map_err(|e| e.to_string())?;
    }
    tx.commit().map_err(|e| e.to_string())?;
    Ok(id)
}

/// `list_discs`: newest first (spec §5.6).
pub fn list_discs(conn: &Connection, email: &str) -> Result<Vec<DiscRow>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT d.id, d.label, d.week_start, d.status, d.burned_at, d.error, d.iso_sha256, \
                    (SELECT COUNT(*) FROM disc_mail dm WHERE dm.disc_id = d.id) \
             FROM disc d WHERE d.person_email = ?1 ORDER BY d.id DESC",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map([email], |r| {
            Ok(DiscRow {
                id: r.get(0)?,
                label: r.get(1)?,
                week_start: r.get(2)?,
                status: r.get(3)?,
                burned_at: r.get(4)?,
                error: r.get(5)?,
                iso_sha256: r.get(6)?,
                mail_count: r.get(7)?,
            })
        })
        .map_err(|e| e.to_string())?
        .collect::<rusqlite::Result<Vec<_>>>()
        .map_err(|e| e.to_string())?;
    Ok(rows)
}

#[cfg(test)]
pub(crate) mod tests {
    use super::*;

    pub(crate) fn db() -> Connection {
        let c = Connection::open_in_memory().unwrap();
        crate::db::init(&c).unwrap();
        c.execute_batch(
            "INSERT INTO run VALUES ('20261221T100000Z', 't', 'fixtures', 'ok', NULL, NULL, 0, 0);
             INSERT INTO person(email, name, first_seen_at) VALUES ('noa@example.com', 'נועה', 't');
             INSERT INTO person(email, name, first_seen_at) VALUES ('dan@example.com', NULL, 't');",
        )
        .unwrap();
        c
    }

    pub(crate) fn add_mail(c: &Connection, id: &str, email: &str, week: &str, sent: &str, atts: &[(&str, &str, i64)]) {
        c.execute(
            "INSERT INTO mail (gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source,
               week_start, subject, raw_path, headers_text, body_text, analysis_state, ingested_at)
             VALUES (?1, '20261221T100000Z', ?2, 'direct', ?3, 'header', ?4, 's', ?5, 'From: x', 'body', 'analyzed', 't')",
            params![id, email, sent, week, format!("/data/runs/20261221T100000Z/eml/{id}.eml")],
        )
        .unwrap();
        for (i, (name, t, size)) in atts.iter().enumerate() {
            c.execute(
                "INSERT INTO attachment VALUES (?1, ?2, ?3, NULL, NULL, ?4, ?5, 'x', ?6, 'read')",
                params![id, i as i64, name, t, size, format!("/data/runs/20261221T100000Z/attachments/{id}/{i}")],
            )
            .unwrap();
        }
    }

    pub(crate) fn add_disc(c: &Connection, email: &str, week: &str, status: &str, mails: &[&str]) -> i64 {
        c.execute(
            "INSERT INTO disc (label, person_email, week_start, status, burned_at) VALUES ('L', ?1, ?2, ?3, 't')",
            params![email, week, status],
        )
        .unwrap();
        let id = c.last_insert_rowid();
        for m in mails {
            c.execute("INSERT INTO disc_mail VALUES (?1, ?2)", params![id, m]).unwrap();
        }
        id
    }

    #[test]
    fn burned_means_on_an_ok_disc() {
        let c = db();
        for id in ["a", "b", "c"] {
            add_mail(&c, id, "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        }
        add_disc(&c, "noa@example.com", "2026-12-13", "ok", &["a"]);
        add_disc(&c, "noa@example.com", "2026-12-13", "bad", &["b"]); // BRN-7: still unburned
        let burned: Vec<(String, bool)> = load_mails(&c, "noa@example.com", Some("2026-12-13"))
            .unwrap()
            .into_iter()
            .map(|m| (m.mail.gmail_id, m.burned))
            .collect();
        assert_eq!(burned.len(), 3);
        assert!(burned.contains(&("a".into(), true)));
        assert!(burned.contains(&("b".into(), false)));
        assert!(burned.contains(&("c".into(), false)));
    }

    #[test]
    fn only_this_person_and_week() {
        let c = db();
        add_mail(&c, "n1", "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        add_mail(&c, "n2", "noa@example.com", "2026-12-06", "2026-12-07T10:00:00+02:00", &[]);
        add_mail(&c, "d1", "dan@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        let ids: Vec<String> =
            load_mails(&c, "noa@example.com", Some("2026-12-13")).unwrap().into_iter().map(|m| m.mail.gmail_id).collect();
        assert_eq!(ids, ["n1"]);
    }

    #[test]
    fn attachments_load_in_idx_order() {
        let c = db();
        add_mail(&c, "a", "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00",
                 &[("x.jpg", "Image", 10), ("y.pdf", "PDF", 20)]);
        let m = &load_mails(&c, "noa@example.com", None).unwrap()[0].mail;
        assert_eq!(m.attachments.iter().map(|a| (a.idx, a.size)).collect::<Vec<_>>(), [(0, 10), (1, 20)]);
        assert_eq!(m.attachments[1].path, "/data/runs/20261221T100000Z/attachments/a/1");
    }

    #[test]
    fn week_summaries_newest_first_with_counts() {
        let c = db();
        add_mail(&c, "a", "noa@example.com", "2026-12-06", "2026-12-07T10:00:00+02:00", &[("x.jpg", "Image", 1000)]);
        add_mail(&c, "b", "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[("x.jpg", "Image", 1000)]);
        add_mail(&c, "c", "noa@example.com", "2026-12-13", "2026-12-15T10:00:00+02:00", &[]);
        add_disc(&c, "noa@example.com", "2026-12-13", "ok", &["b"]);
        let w = week_summaries(&c, "noa@example.com").unwrap();
        assert_eq!(w.iter().map(|w| w.week_start.as_str()).collect::<Vec<_>>(), ["2026-12-13", "2026-12-06"]);
        assert_eq!((w[0].mail_count, w[0].already_burned, w[0].unburned_count, w[0].discs_needed), (2, 1, 1, 1));
        assert!(w[0].unburned_bytes > 0 && w[0].unburned_bytes < 1000, "only c, which has no attachment");
        assert!(w[1].unburned_bytes > 1000);
        assert_eq!(w[1].plan_error, None);
    }

    #[test]
    fn fully_burned_week_needs_no_disc() {
        let c = db();
        add_mail(&c, "a", "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        add_disc(&c, "noa@example.com", "2026-12-13", "ok", &["a"]);
        let w = &week_summaries(&c, "noa@example.com").unwrap()[0];
        assert_eq!((w.unburned_count, w.unburned_bytes, w.discs_needed), (0, 0, 0));
    }

    #[test]
    fn unnamed_person_still_gets_week_sizes() {
        let c = db();
        add_mail(&c, "d1", "dan@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[("v.mp4", "Video", 50)]);
        let w = &week_summaries(&c, "dan@example.com").unwrap()[0];
        assert_eq!((w.discs_needed, w.plan_error.clone()), (1, None));
    }

    #[test]
    fn too_large_mail_is_reported_on_the_week() {
        let c = db();
        add_mail(&c, "big", "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00",
                 &[("v.mp4", "Video", 5_000_000_000)]);
        let w = &week_summaries(&c, "noa@example.com").unwrap()[0];
        assert!(w.plan_error.as_deref().unwrap().starts_with("mail_too_large:big"));
    }

    #[test]
    fn unknown_person() {
        assert_eq!(week_summaries(&db(), "nobody@example.com").unwrap_err(), "unknown_person");
    }

    fn week_mail(id: &str, burned: bool) -> WeekMail {
        WeekMail {
            mail: SrcMail {
                gmail_id: id.into(),
                original_sent_at: "2026-12-14T10:00:00+02:00".into(),
                headers_text: "h".into(),
                body_text: "b".into(),
                attachments: vec![],
            },
            week_start: "2026-12-13".into(),
            burned,
        }
    }

    fn ids(c: &Choice) -> Vec<String> {
        match c {
            Choice::Mails(m) => m.iter().map(|m| m.gmail_id.clone()).collect(),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn choose_takes_only_unburned_mail() {
        let all = vec![week_mail("a", true), week_mail("b", false), week_mail("c", false)];
        assert_eq!(ids(&choose(all.clone(), false, None)), ["b", "c"]); // BRN-4
        assert_eq!(choose(vec![], false, None), Choice::Empty);
        // confirm: the whole week again, burned mail included (BRN-5)
        assert_eq!(ids(&choose(all, true, None)), ["a", "b", "c"]);
    }

    #[test]
    fn choose_asks_once_for_a_week_that_is_all_burned() {
        let all = vec![week_mail("a", true), week_mail("b", true)];
        assert_eq!(choose(all.clone(), false, None), Choice::NeedsConfirm(2));
        assert_eq!(ids(&choose(all, true, None)), ["a", "b"]);
    }

    #[test]
    fn a_reburn_goes_on_with_the_rest_without_asking_again() {
        let all = vec![week_mail("a", true), week_mail("b", true), week_mail("c", true)];
        let done: HashSet<String> = ["a".to_string()].into();
        assert_eq!(ids(&choose(all.clone(), false, Some(&done))), ["b", "c"]);
        let all_done: HashSet<String> = ["a", "b", "c"].map(String::from).into();
        assert_eq!(choose(all, false, Some(&all_done)), Choice::NeedsConfirm(3)); // the re-burn is over
    }

    #[test]
    fn record_disc_ok_burns_bad_does_not() {
        let mut c = db();
        for id in ["a", "b"] {
            add_mail(&c, id, "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        }
        let bad = record_disc(&mut c, "noa@example.com", "2026-12-13", "W51", &["a".into(), "b".into()], Err("burn_failed")).unwrap();
        let burned = |c: &Connection| {
            load_mails(c, "noa@example.com", Some("2026-12-13")).unwrap().iter().filter(|m| m.burned).count()
        };
        assert_eq!(burned(&c), 0, "BRN-7: a bad disc burns nothing");
        let ok = record_disc(&mut c, "noa@example.com", "2026-12-13", "W51", &["a".into()], Ok(&"f".repeat(64))).unwrap();
        assert_eq!(burned(&c), 1, "BRN-8: only the ok disc's mails");
        let rows = list_discs(&c, "noa@example.com").unwrap();
        assert_eq!(rows.iter().map(|r| r.id).collect::<Vec<_>>(), [ok, bad], "newest first");
        assert_eq!((rows[0].status.as_str(), rows[0].mail_count, rows[0].error.clone()), ("ok", 1, None));
        assert_eq!(rows[0].iso_sha256.as_deref(), Some("f".repeat(64).as_str()));
        assert_eq!((rows[1].status.as_str(), rows[1].mail_count, rows[1].error.as_deref()), ("bad", 2, Some("burn_failed")));
        assert!(list_discs(&c, "dan@example.com").unwrap().is_empty());
    }

    #[test]
    fn session_counts_ok_discs_and_burned_mails_since_a_mark() {
        let c = db();
        for id in ["a", "b", "c"] {
            add_mail(&c, id, "noa@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        }
        add_disc(&c, "noa@example.com", "2026-12-13", "ok", &["a"]); // before the session
        let mark = max_disc_id(&c).unwrap();
        assert_eq!(ok_discs_since(&c, "noa@example.com", "2026-12-13", mark).unwrap(), 0);
        add_disc(&c, "noa@example.com", "2026-12-13", "bad", &["b"]);
        add_disc(&c, "noa@example.com", "2026-12-13", "ok", &["b"]);
        add_disc(&c, "dan@example.com", "2026-12-13", "ok", &["c"]);
        assert_eq!(ok_discs_since(&c, "noa@example.com", "2026-12-13", mark).unwrap(), 1);
        let done = burned_since(&c, "noa@example.com", "2026-12-13", mark).unwrap();
        assert_eq!(done, ["b".to_string()].into());
        let empty = Connection::open_in_memory().unwrap();
        crate::db::init(&empty).unwrap();
        assert_eq!(max_disc_id(&empty).unwrap(), 0);
    }
}
