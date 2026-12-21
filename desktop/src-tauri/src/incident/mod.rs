//! Incident correlation (track C, PRD §12.3, INC-1..3).
//!
//! Mails with threat >= `inc_threat_min` from at least `inc_min_people` different people that belong to
//! the same area (AREA-2: its `area_hit` rows; AREA-2b: else the sender's profile area) within
//! `inc_window_h` hours form one incident. Plain code over app.sqlite, no model call (INC-3).
//!
//! "Within the window" is read as: every mail of an incident was sent within `inc_window_h` hours of the
//! incident's first mail (the PRD does not say whether the window slides along a chain; this is the
//! literal reading and the one place to change is `cluster`).

use std::collections::{BTreeMap, BTreeSet, HashMap};

use chrono::{DateTime, Duration, FixedOffset};
use rusqlite::{params, Connection};
use serde::{Deserialize, Serialize};
use tauri::State;

use crate::db::{now_iso, setting_i64};
use crate::state::AppState;

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct IncidentPerson {
    pub email: String,
    pub name: Option<String>,
}

/// One member mail of an incident (INC-2): who, when, how dangerous, and the Hebrew summary.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct IncidentMail {
    pub gmail_id: String,
    pub person_email: String,
    pub person_name: Option<String>,
    pub sent_at: String,
    pub threat: i64,
    pub summary_he: Option<String>,
    pub handled: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Incident {
    pub id: i64,
    pub area_id: String,
    pub area_name: String,
    pub started_at: String,
    pub ended_at: String,
    pub max_threat: i64,
    pub person_count: i64,
    pub people: Vec<IncidentPerson>,
    /// Oldest first.
    pub mails: Vec<IncidentMail>,
    /// Every member mail is handled (IMP-6); the card is then shown dimmed.
    pub all_handled: bool,
}

/// A mail that counts toward an incident in one area.
#[derive(Debug, Clone, PartialEq)]
pub struct Candidate {
    pub gmail_id: String,
    pub person: String,
    pub at: DateTime<FixedOffset>,
    pub sent_at: String,
    pub threat: i64,
}

/// Groups the candidates of ONE area (INC-1). Sorted by time first. Starting at the earliest mail not yet
/// used, takes every mail within `window` of it; that is an incident when it has at least `min_people`
/// different people, else the start moves on to the next mail (so a lone early mail never hides a later
/// pair). Returns the mails of each incident, oldest first.
pub fn cluster(mut c: Vec<Candidate>, window: Duration, min_people: usize) -> Vec<Vec<Candidate>> {
    c.sort_by(|a, b| a.at.cmp(&b.at).then_with(|| a.gmail_id.cmp(&b.gmail_id)));
    let mut out = Vec::new();
    let mut i = 0;
    while i < c.len() {
        let end = c[i].at + window;
        let j = (i..c.len()).take_while(|&k| c[k].at <= end).last().unwrap_or(i);
        let people: BTreeSet<&str> = c[i..=j].iter().map(|m| m.person.as_str()).collect();
        if people.len() >= min_people {
            out.push(c[i..=j].to_vec());
            i = j + 1;
        } else {
            i += 1;
        }
    }
    out
}

/// Mails with enough threat, once per area they belong to: AREA-2 (area_hit), else AREA-2b (the sender's
/// profile area). Only areas that exist; mails whose send time can't be read are left out and logged.
fn candidates(conn: &Connection, threat_min: i64) -> Result<BTreeMap<String, Vec<Candidate>>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT gmail_id, person_email, sent_at, threat, area_id FROM (
               SELECT m.gmail_id, m.person_email, m.original_sent_at AS sent_at, an.threat, h.area_id
                 FROM mail m JOIN analysis an ON an.mail_gmail_id = m.gmail_id
                 JOIN area_hit h ON h.mail_gmail_id = m.gmail_id
                WHERE an.threat >= ?1
               UNION ALL
               SELECT m.gmail_id, m.person_email, m.original_sent_at, an.threat, p.current_area_id
                 FROM mail m JOIN analysis an ON an.mail_gmail_id = m.gmail_id
                 JOIN person p ON p.email = m.person_email
                WHERE an.threat >= ?1 AND p.current_area_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM area_hit h WHERE h.mail_gmail_id = m.gmail_id)
             ) WHERE area_id IN (SELECT id FROM area)",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map([threat_min], |r| {
            Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?, r.get::<_, String>(2)?, r.get::<_, i64>(3)?, r.get::<_, String>(4)?))
        })
        .map_err(|e| e.to_string())?;
    let mut by_area: BTreeMap<String, Vec<Candidate>> = BTreeMap::new();
    for row in rows {
        let (gmail_id, person, sent_at, threat, area) = row.map_err(|e| e.to_string())?;
        match DateTime::parse_from_rfc3339(&sent_at) {
            Ok(at) => by_area.entry(area).or_default().push(Candidate { gmail_id, person, at, sent_at, threat }),
            Err(e) => log::warn!("incident: mail {gmail_id} has an unreadable send time ({e}), not counted"),
        }
    }
    Ok(by_area)
}

/// Recomputes every incident from the mail that is in the database (INC-1) and writes the result.
/// An incident keeps its id as long as it shares a mail with an earlier one in the same area, so the
/// ids the screen keys on stay put while a card grows.
pub fn recompute(conn: &Connection) -> Result<(), String> {
    let threat_min = setting_i64(conn, "inc_threat_min").unwrap_or(5);
    let window = Duration::hours(setting_i64(conn, "inc_window_h").unwrap_or(6).clamp(1, 720));
    let min_people = usize::try_from(setting_i64(conn, "inc_min_people").unwrap_or(2).max(2)).unwrap_or(2);

    let mut found: Vec<(String, Vec<Candidate>)> = Vec::new();
    for (area, list) in candidates(conn, threat_min)? {
        for group in cluster(list, window, min_people) {
            found.push((area.clone(), group));
        }
    }

    // the incidents there are now, with their members
    let mut existing: BTreeMap<i64, (String, BTreeSet<String>)> = BTreeMap::new();
    {
        let mut stmt = conn
            .prepare("SELECT i.id, i.area_id, im.mail_gmail_id FROM incident i LEFT JOIN incident_mail im ON im.incident_id = i.id ORDER BY i.id")
            .map_err(|e| e.to_string())?;
        let rows = stmt
            .query_map([], |r| Ok((r.get::<_, i64>(0)?, r.get::<_, String>(1)?, r.get::<_, Option<String>>(2)?)))
            .map_err(|e| e.to_string())?;
        for row in rows {
            let (id, area, mail) = row.map_err(|e| e.to_string())?;
            let e = existing.entry(id).or_insert_with(|| (area, BTreeSet::new()));
            e.1.extend(mail);
        }
    }

    let now = now_iso();
    let mut kept: BTreeSet<i64> = BTreeSet::new();
    for (area, group) in &found {
        let ids: BTreeSet<&str> = group.iter().map(|m| m.gmail_id.as_str()).collect();
        let reuse = existing
            .iter()
            .find(|(id, (a, mails))| !kept.contains(id) && a == area && mails.iter().any(|m| ids.contains(m.as_str())))
            .map(|(id, _)| *id);
        let people = group.iter().map(|m| m.person.as_str()).collect::<BTreeSet<_>>().len() as i64;
        let max_threat = group.iter().map(|m| m.threat).max().unwrap_or(0);
        let (first, last) = (group.first().expect("a cluster has mails"), group.last().expect("a cluster has mails"));
        let id = match reuse {
            Some(id) => {
                conn.execute(
                    "UPDATE incident SET started_at=?2, ended_at=?3, max_threat=?4, person_count=?5, updated_at=?6 WHERE id=?1",
                    params![id, first.sent_at, last.sent_at, max_threat, people, now],
                )
                .map_err(|e| e.to_string())?;
                conn.execute("DELETE FROM incident_mail WHERE incident_id=?1", [id]).map_err(|e| e.to_string())?;
                id
            }
            None => {
                conn.execute(
                    "INSERT INTO incident(area_id, started_at, ended_at, max_threat, person_count, updated_at) VALUES (?1,?2,?3,?4,?5,?6)",
                    params![area, first.sent_at, last.sent_at, max_threat, people, now],
                )
                .map_err(|e| e.to_string())?;
                conn.last_insert_rowid()
            }
        };
        kept.insert(id);
        for m in group {
            conn.execute(
                "INSERT INTO incident_mail(incident_id, mail_gmail_id) VALUES (?1, ?2)",
                params![id, m.gmail_id],
            )
            .map_err(|e| e.to_string())?;
        }
    }
    for id in existing.keys().filter(|id| !kept.contains(id)) {
        conn.execute("DELETE FROM incident WHERE id=?1", [id]).map_err(|e| e.to_string())?; // members cascade
    }
    Ok(())
}

/// Ingest hook, step 3 of CONTRACT §6 "Ingest order". Runs inside the ingest transaction
/// (`conn` is the transaction, under a savepoint). An `Err` rolls back only this hook's
/// changes; it is logged and never blocks the ingest.
pub fn on_ingested(conn: &Connection) -> Result<(), String> {
    recompute(conn)
}

/// Every incident with its people and mails (INC-2), newest first; the ones with something still
/// unhandled come before the handled ones.
pub fn load_incidents(conn: &Connection) -> Result<Vec<Incident>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT i.id, i.area_id, COALESCE(a.name, i.area_id), i.started_at, i.ended_at, i.max_threat, i.person_count
               FROM incident i LEFT JOIN area a ON a.id = i.area_id",
        )
        .map_err(|e| e.to_string())?;
    let mut out: Vec<Incident> = stmt
        .query_map([], |r| {
            Ok(Incident {
                id: r.get(0)?,
                area_id: r.get(1)?,
                area_name: r.get(2)?,
                started_at: r.get(3)?,
                ended_at: r.get(4)?,
                max_threat: r.get(5)?,
                person_count: r.get(6)?,
                people: Vec::new(),
                mails: Vec::new(),
                all_handled: false,
            })
        })
        .map_err(|e| e.to_string())?
        .collect::<Result<_, _>>()
        .map_err(|e| e.to_string())?;

    let mut members = conn
        .prepare(
            "SELECT im.incident_id, m.gmail_id, m.person_email, p.name, m.original_sent_at, an.threat, an.summary_he,
                    imp.handled_at IS NOT NULL
               FROM incident_mail im JOIN mail m ON m.gmail_id = im.mail_gmail_id
               JOIN person p ON p.email = m.person_email
               LEFT JOIN analysis an ON an.mail_gmail_id = m.gmail_id
               LEFT JOIN important imp ON imp.mail_gmail_id = m.gmail_id
              ORDER BY m.original_sent_at, m.gmail_id",
        )
        .map_err(|e| e.to_string())?;
    let mut by_incident: HashMap<i64, Vec<IncidentMail>> = HashMap::new();
    let rows = members
        .query_map([], |r| {
            Ok((
                r.get::<_, i64>(0)?,
                IncidentMail {
                    gmail_id: r.get(1)?,
                    person_email: r.get(2)?,
                    person_name: r.get::<_, Option<String>>(3)?.filter(|n| !n.trim().is_empty()),
                    sent_at: r.get(4)?,
                    threat: r.get::<_, Option<i64>>(5)?.unwrap_or(0),
                    summary_he: r.get(6)?,
                    handled: r.get(7)?,
                },
            ))
        })
        .map_err(|e| e.to_string())?;
    for row in rows {
        let (id, mail) = row.map_err(|e| e.to_string())?;
        by_incident.entry(id).or_default().push(mail);
    }
    for inc in &mut out {
        inc.mails = by_incident.remove(&inc.id).unwrap_or_default();
        let mut seen = BTreeSet::new();
        inc.people = inc
            .mails
            .iter()
            .filter(|m| seen.insert(m.person_email.clone()))
            .map(|m| IncidentPerson { email: m.person_email.clone(), name: m.person_name.clone() })
            .collect();
        inc.all_handled = !inc.mails.is_empty() && inc.mails.iter().all(|m| m.handled);
    }
    out.sort_by(|a, b| a.all_handled.cmp(&b.all_handled).then_with(|| b.ended_at.cmp(&a.ended_at)).then(b.id.cmp(&a.id)));
    Ok(out)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_incidents(state: State<'_, AppState>) -> Result<Vec<Incident>, String> {
    let conn = state.conn()?;
    load_incidents(&conn)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn cand(id: &str, person: &str, at: &str) -> Candidate {
        Candidate {
            gmail_id: id.into(),
            person: person.into(),
            at: DateTime::parse_from_rfc3339(at).unwrap(),
            sent_at: at.into(),
            threat: 8,
        }
    }
    const H6: fn() -> Duration = || Duration::hours(6);

    fn ids(groups: &[Vec<Candidate>]) -> Vec<Vec<&str>> {
        groups.iter().map(|g| g.iter().map(|m| m.gmail_id.as_str()).collect()).collect()
    }

    #[test]
    fn two_people_within_the_window_are_one_incident() {
        let g = cluster(vec![cand("a", "p1", "2026-12-20T10:00:00+02:00"), cand("b", "p2", "2026-12-20T10:07:00+02:00")], H6(), 2);
        assert_eq!(ids(&g), [["a", "b"]]);
    }

    #[test]
    fn one_person_alone_is_no_incident_however_many_mails() {
        let g = cluster(
            vec![cand("a", "p1", "2026-12-20T10:00:00+02:00"), cand("b", "p1", "2026-12-20T10:07:00+02:00"), cand("c", "p1", "2026-12-20T11:00:00+02:00")],
            H6(),
            2,
        );
        assert!(g.is_empty());
    }

    #[test]
    fn more_than_the_window_apart_is_no_incident() {
        // 6 h exactly is still inside; one minute more is not
        let inside = cluster(vec![cand("a", "p1", "2026-12-20T10:00:00+02:00"), cand("b", "p2", "2026-12-20T16:00:00+02:00")], H6(), 2);
        assert_eq!(ids(&inside), [["a", "b"]]);
        let outside = cluster(vec![cand("a", "p1", "2026-12-20T10:00:00+02:00"), cand("b", "p2", "2026-12-20T16:01:00+02:00")], H6(), 2);
        assert!(outside.is_empty());
    }

    #[test]
    fn a_lone_early_mail_does_not_hide_a_later_pair() {
        let g = cluster(
            vec![
                cand("a", "p1", "2026-12-20T08:00:00+02:00"),
                cand("b", "p1", "2026-12-20T13:00:00+02:00"),
                cand("c", "p2", "2026-12-20T15:00:00+02:00"),
            ],
            H6(),
            2,
        );
        assert_eq!(ids(&g), [["b", "c"]]);
    }

    #[test]
    fn the_window_is_measured_from_the_first_mail_not_chained() {
        // p1 at 0 h, p2 at 5 h, p3 at 10 h: {p1, p2} is an incident, p3 starts nothing alone
        let g = cluster(
            vec![cand("a", "p1", "2026-12-20T00:00:00+00:00"), cand("b", "p2", "2026-12-20T05:00:00+00:00"), cand("c", "p3", "2026-12-20T10:00:00+00:00")],
            H6(),
            2,
        );
        assert_eq!(ids(&g), [["a", "b"]]);
    }

    #[test]
    fn time_zones_are_compared_as_instants() {
        let g = cluster(vec![cand("a", "p1", "2026-12-20T10:00:00+02:00"), cand("b", "p2", "2026-12-20T08:30:00+00:00")], H6(), 2);
        assert_eq!(ids(&g), [["a", "b"]], "08:30Z is 10:30 in +02:00");
    }

    #[test]
    fn three_people_need_min_people_three_when_set_so() {
        let two = vec![cand("a", "p1", "2026-12-20T10:00:00+02:00"), cand("b", "p2", "2026-12-20T10:07:00+02:00")];
        assert!(cluster(two.clone(), H6(), 3).is_empty());
        let mut three = two;
        three.push(cand("c", "p3", "2026-12-20T10:30:00+02:00"));
        assert_eq!(ids(&cluster(three, H6(), 3)), [["a", "b", "c"]]);
    }

    // ---- against app.sqlite ----

    fn db() -> Connection {
        let c = Connection::open_in_memory().unwrap();
        crate::db::init(&c).unwrap();
        c.execute("INSERT INTO run(run_id, ingested_at, source, result) VALUES ('r','t','gmail','ok')", []).unwrap();
        c.execute("INSERT INTO area(id, name) VALUES ('a1','אתר צפון'), ('a2','אתר דרום')", []).unwrap();
        c
    }

    fn mail(c: &Connection, id: &str, person: &str, area_profile: Option<&str>, sent: &str, threat: i64, hit: Option<&str>) {
        c.execute(
            "INSERT OR IGNORE INTO person(email, name, current_area_id, first_seen_at) VALUES (?1, NULL, ?2, 't')",
            params![person, area_profile],
        )
        .unwrap();
        c.execute(
            "INSERT INTO mail(gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source, week_start, subject, raw_path, headers_text, body_text, analysis_state, ingested_at)
             VALUES (?1,'r',?2,'direct',?3,'header','2026-12-20','s','p','','','analyzed','t')",
            params![id, person, sent],
        )
        .unwrap();
        c.execute(
            "INSERT INTO analysis VALUES (?1,'סיכום',1,'x',?2,'x',0,'x','m','t')",
            params![id, threat],
        )
        .unwrap();
        if let Some(a) = hit {
            c.execute("INSERT INTO area_hit VALUES (?1,?2,'x')", params![id, a]).unwrap();
        }
    }

    fn counts(c: &Connection) -> (i64, i64) {
        (
            c.query_row("SELECT COUNT(*) FROM incident", [], |r| r.get(0)).unwrap(),
            c.query_row("SELECT COUNT(*) FROM incident_mail", [], |r| r.get(0)).unwrap(),
        )
    }

    #[test]
    fn mail_hits_and_profile_areas_make_one_incident() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1")); // names the area
        mail(&c, "m2", "p2@x", Some("a1"), "2026-12-20T10:07:00+02:00", 7, None); // from the profile (AREA-2b)
        recompute(&c).unwrap();
        let inc = load_incidents(&c).unwrap();
        assert_eq!(inc.len(), 1);
        assert_eq!((inc[0].area_name.as_str(), inc[0].max_threat, inc[0].person_count), ("אתר צפון", 8, 2));
        assert_eq!(inc[0].mails.iter().map(|m| m.gmail_id.as_str()).collect::<Vec<_>>(), ["m1", "m2"]);
        assert_eq!(inc[0].mails[0].summary_he.as_deref(), Some("סיכום"));
        assert_eq!(inc[0].started_at, "2026-12-20T10:00:00+02:00");
        assert_eq!(inc[0].ended_at, "2026-12-20T10:07:00+02:00");
    }

    #[test]
    fn a_profile_area_is_ignored_when_the_mail_names_another() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", Some("a1"), "2026-12-20T10:07:00+02:00", 8, Some("a2")); // names a2: a1 is not its area
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (0, 0));
    }

    #[test]
    fn low_threat_other_areas_and_unanalyzed_mail_do_not_count() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:05:00+02:00", 4, Some("a1")); // below 5
        mail(&c, "m3", "p3@x", None, "2026-12-20T10:06:00+02:00", 9, Some("a2")); // another area
        mail(&c, "m4", "p4@x", None, "2026-12-20T10:07:00+02:00", 9, None); // no area at all
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (0, 0));
        c.execute("INSERT INTO person(email, first_seen_at) VALUES ('p5@x','t')", []).unwrap();
        c.execute(
            "INSERT INTO mail(gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source, week_start, subject, raw_path, headers_text, body_text, analysis_state, ingested_at)
             VALUES ('m5','r','p5@x','direct','2026-12-20T10:08:00+02:00','header','2026-12-20','s','p','','','pending_analysis','t')",
            [],
        )
        .unwrap();
        c.execute("INSERT INTO area_hit VALUES ('m5','a1','x')", []).unwrap();
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (0, 0), "a mail with no analysis has no threat score yet");
    }

    #[test]
    fn the_settings_change_the_rule() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 6, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T18:00:00+02:00", 6, Some("a1")); // 8 h later
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (0, 0));
        c.execute("UPDATE settings SET value='12' WHERE key='inc_window_h'", []).unwrap();
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (1, 2));
        c.execute("UPDATE settings SET value='7' WHERE key='inc_threat_min'", []).unwrap();
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (0, 0), "threat 6 is below the new minimum, and the incident goes");
    }

    #[test]
    fn a_growing_incident_keeps_its_id_and_a_vanished_one_goes() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:07:00+02:00", 8, Some("a1"));
        recompute(&c).unwrap();
        let first = load_incidents(&c).unwrap()[0].id;
        mail(&c, "m3", "p3@x", None, "2026-12-20T11:00:00+02:00", 9, Some("a1"));
        recompute(&c).unwrap();
        recompute(&c).unwrap(); // idempotent
        let inc = load_incidents(&c).unwrap();
        assert_eq!((inc.len(), inc[0].id, inc[0].person_count, inc[0].max_threat), (1, first, 3, 9));
        assert_eq!(counts(&c), (1, 3));
        c.execute("UPDATE analysis SET threat=1 WHERE mail_gmail_id IN ('m2','m3')", []).unwrap();
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (0, 0));
    }

    #[test]
    fn two_separate_events_in_one_area_are_two_incidents() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T02:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T02:10:00+02:00", 8, Some("a1"));
        mail(&c, "m3", "p1@x", None, "2026-12-20T20:00:00+02:00", 8, Some("a1"));
        mail(&c, "m4", "p3@x", None, "2026-12-20T20:30:00+02:00", 8, Some("a1"));
        recompute(&c).unwrap();
        let inc = load_incidents(&c).unwrap();
        assert_eq!(inc.len(), 2);
        assert!(inc[0].ended_at > inc[1].ended_at, "newest first");
    }

    #[test]
    fn handled_state_and_names_come_with_the_card() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:07:00+02:00", 8, Some("a1"));
        c.execute("UPDATE person SET name='נועה' WHERE email='p1@x'", []).unwrap();
        for id in ["m1", "m2"] {
            c.execute("INSERT INTO important(mail_gmail_id, first_triggered_at) VALUES (?1,'t')", [id]).unwrap();
        }
        recompute(&c).unwrap();
        let inc = &load_incidents(&c).unwrap()[0];
        assert!(!inc.all_handled);
        assert_eq!(inc.people[0], IncidentPerson { email: "p1@x".into(), name: Some("נועה".into()) });
        c.execute("UPDATE important SET handled_at='t'", []).unwrap();
        assert!(load_incidents(&c).unwrap()[0].all_handled);
    }
}
