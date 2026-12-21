//! Reading what to burn from app.sqlite (spec docs/specs/track-C.md §5.1, §5.2).
//!
//! A mail is **burned** when it is on a disc whose status is `ok`. A `bad` disc never makes a mail
//! burned (BRN-7/8). The week is `mail.week_start`, the Sunday the VM computed from the original send
//! time in operator local time (BRN-2); it is never recomputed here.

use rusqlite::{params, Connection, OptionalExtension};

use super::plan::{plan_week, SrcAttachment, SrcMail, PAYLOAD_LIMIT};
use super::WeekSummary;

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
        out.push(WeekSummary {
            week_start,
            mail_count,
            unburned_count: mail_count - already_burned,
            already_burned,
            unburned_bytes,
            discs_needed,
            plan_error,
        });
    }
    Ok(out)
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
}
