//! Incident correlation (track C, PRD §12.3, INC-1..3).
//!
//! Mails with threat >= `inc_threat_min` from at least `inc_min_people` different people that belong to
//! the same area (AREA-2: its `area_hit` rows; AREA-2b: else `mail.profile_area_id`, the sender's area when the
//! mail was first ingested, so moving a person never changes a past incident) within
//! `inc_window_h` hours form one incident. Plain code over app.sqlite, no model call (INC-3).
//!
//! Time base (INC-1, PO 2026-12-21): the same as AREA-3, `area::received_at` (Gmail receive time with its
//! clamps; the send time clamped in fixture mode). The `Date:` header is for display only: a backdated or
//! far-future header changes neither the grouping nor the order. The window is measured from the
//! incident's first mail, with no chaining (`cluster`).
//!
//! Cost: `cluster` is linear after the sort; an ingest recomputes only the areas that got a new mail
//! (`recompute_touched`); the settings and area saves recompute everything (`recompute_all`). A profile save
//! needs no recompute: AREA-2b stores the sender's area on the mail when it first arrives.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use chrono::{DateTime, Duration, FixedOffset, Local};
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
    /// The `Date:` header as stored: display only (it is sender-controlled).
    pub sent_at: String,
    /// When the mail reached the central inbox (`area::received_at`), RFC 3339; what the window and the
    /// order use. Empty when no usable time exists.
    pub received_at: String,
    pub threat: i64,
    pub summary_he: Option<String>,
    /// The mail has an `important` row (the Important view lists it).
    pub important: bool,
    /// Its `important` row is handled (IMP-6). False for a mail that is not important: nothing to handle.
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
    /// Oldest first; at most the newest `MAX_CARD_MAILS`.
    pub mails: Vec<IncidentMail>,
    /// How many older member mails are not in `mails`.
    pub hidden_mails: i64,
    /// Every important member mail is handled (IMP-6); the card is then shown dimmed.
    pub all_handled: bool,
}

/// A mail that counts toward an incident in one area.
#[derive(Debug, Clone, PartialEq)]
pub struct Candidate {
    pub gmail_id: String,
    pub person: String,
    /// `area::received_at`: the window and the order.
    pub at: DateTime<FixedOffset>,
    pub threat: i64,
}

/// An instant as RFC 3339 in the operator's local time zone (the UI shows the digits as they are, like the
/// Inbox does): `received_at` is often UTC (Gmail's `internal_date`), and "10:00Z" would read two hours off.
fn local(d: DateTime<FixedOffset>) -> String {
    d.with_timezone(&Local).to_rfc3339()
}

/// Groups the candidates of ONE area (INC-1). Sorted by time first. Starting at the earliest mail not yet
/// used, takes every mail within `window` of it; that is an incident when it has at least `min_people`
/// different people, else the start moves on to the next mail (so a lone early mail never hides a later
/// pair). Returns the mails of each incident, oldest first.
pub fn cluster(mut c: Vec<Candidate>, window: Duration, min_people: usize) -> Vec<Vec<Candidate>> {
    c.sort_by(|a, b| a.at.cmp(&b.at).then_with(|| a.gmail_id.cmp(&b.gmail_id)));
    let mut out = Vec::new();
    // [i, j) is the window that starts at mail i: both ends only move forward (the start's end moves
    // later as the start does), and `people` counts the distinct people inside, so the loop is linear.
    let (mut i, mut j) = (0, 0);
    let mut people: HashMap<&str, usize> = HashMap::new();
    while i < c.len() {
        let end = c[i].at + window;
        while j < c.len() && c[j].at <= end {
            *people.entry(c[j].person.as_str()).or_insert(0) += 1;
            j += 1;
        }
        if people.len() >= min_people {
            out.push(c[i..j].to_vec());
            i = j; // the next window starts after this incident (no chaining)
            people.clear();
        } else {
            let gone = c[i].person.as_str();
            if let Some(n) = people.get_mut(gone) {
                *n -= 1;
                if *n == 0 {
                    people.remove(gone);
                }
            }
            i += 1;
        }
    }
    out
}

/// Mails with enough threat, once per area they belong to: AREA-2 (area_hit), else AREA-2b
/// (`mail.profile_area_id`, the sender's area at arrival). Only areas that exist (and, with `only`, only those); mails with no usable receive time
/// are left out and logged.
fn candidates(
    conn: &Connection,
    threat_min: i64,
    now: DateTime<Local>,
    only: Option<&BTreeSet<String>>,
) -> Result<BTreeMap<String, Vec<Candidate>>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT gmail_id, person_email, sent_raw, internal_date, ingested_at, threat, area_id FROM (
               SELECT m.gmail_id, m.person_email, m.original_sent_at AS sent_raw, m.internal_date, m.ingested_at,
                      an.threat, h.area_id
                 FROM mail m JOIN analysis an ON an.mail_gmail_id = m.gmail_id
                 JOIN area_hit h ON h.mail_gmail_id = m.gmail_id
                WHERE an.threat >= ?1
               UNION ALL
               SELECT m.gmail_id, m.person_email, m.original_sent_at, m.internal_date, m.ingested_at,
                      an.threat, m.profile_area_id
                 FROM mail m JOIN analysis an ON an.mail_gmail_id = m.gmail_id
                WHERE an.threat >= ?1 AND m.profile_area_id IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM area_hit h WHERE h.mail_gmail_id = m.gmail_id)
             ) WHERE area_id IN (SELECT id FROM area)",
        )
        .map_err(|e| e.to_string())?;
    let rows = stmt
        .query_map([threat_min], |r| {
            Ok((
                r.get::<_, String>(0)?,
                r.get::<_, String>(1)?,
                r.get::<_, String>(2)?,
                r.get::<_, Option<i64>>(3)?,
                r.get::<_, String>(4)?,
                r.get::<_, i64>(5)?,
                r.get::<_, String>(6)?,
            ))
        })
        .map_err(|e| e.to_string())?;
    let mut by_area: BTreeMap<String, Vec<Candidate>> = BTreeMap::new();
    for row in rows {
        let (gmail_id, person, sent_raw, internal, ingested, threat, area) = row.map_err(|e| e.to_string())?;
        if only.is_some_and(|o| !o.contains(&area)) {
            continue;
        }
        match crate::area::received_at(internal, &sent_raw, &ingested, now) {
            Some(at) => by_area.entry(area).or_default().push(Candidate { gmail_id, person, at, threat }),
            None => log::warn!("incident: mail {gmail_id} has no usable receive time, not counted"),
        }
    }
    Ok(by_area)
}

/// Recomputes every incident from the mail that is in the database (INC-1) and writes the result.
/// An incident keeps its id as long as it shares a mail with an earlier one in the same area, so the
/// ids the screen keys on stay put while a card grows.
pub fn recompute(conn: &Connection) -> Result<(), String> {
    recompute_at(conn, Local::now(), None)
}

/// `recompute` for the areas in `only` (None: all): their incidents are rebuilt, every other area's stay.
pub fn recompute_at(conn: &Connection, now: DateTime<Local>, only: Option<&BTreeSet<String>>) -> Result<(), String> {
    let threat_min = setting_i64(conn, "inc_threat_min").unwrap_or(5);
    let window = Duration::hours(setting_i64(conn, "inc_window_h").unwrap_or(6).clamp(1, 720));
    let min_people = usize::try_from(setting_i64(conn, "inc_min_people").unwrap_or(2).max(2)).unwrap_or(2);

    let mut found: Vec<(String, Vec<Candidate>)> = Vec::new();
    for (area, list) in candidates(conn, threat_min, now, only)? {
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
            if only.is_some_and(|o| !o.contains(&area)) {
                continue;
            }
            let e = existing.entry(id).or_insert_with(|| (area, BTreeSet::new()));
            e.1.extend(mail);
        }
    }

    let stamp = now_iso();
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
                    params![id, local(first.at), local(last.at), max_threat, people, stamp],
                )
                .map_err(|e| e.to_string())?;
                conn.execute("DELETE FROM incident_mail WHERE incident_id=?1", [id]).map_err(|e| e.to_string())?;
                id
            }
            None => {
                conn.execute(
                    "INSERT INTO incident(area_id, started_at, ended_at, max_threat, person_count, updated_at) VALUES (?1,?2,?3,?4,?5,?6)",
                    params![area, local(first.at), local(last.at), max_threat, people, stamp],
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
/// changes; it is logged and never blocks the ingest. `written` is every mail id this ingest wrote.
pub fn on_ingested(conn: &Connection, written: &HashSet<String>) -> Result<(), String> {
    recompute_touched(conn, Local::now(), written)
}

/// The ingest's recompute: only the areas of the mails this ingest wrote (a new mail, or a pending one
/// that is now analyzed: IN-7 keeps its first `ingested_at`, so the time can't tell), and the areas whose
/// incidents they were in (a mail that left its area must leave that incident too).
pub fn recompute_touched(conn: &Connection, now: DateTime<Local>, written: &HashSet<String>) -> Result<(), String> {
    if written.is_empty() {
        return Ok(());
    }
    let mut touched: BTreeSet<String> = BTreeSet::new();
    for sql in [
        "SELECT mail_gmail_id, area_id FROM area_hit",
        "SELECT gmail_id, profile_area_id FROM mail WHERE profile_area_id IS NOT NULL",
        "SELECT im.mail_gmail_id, i.area_id FROM incident_mail im JOIN incident i ON i.id = im.incident_id",
    ] {
        let mut stmt = conn.prepare(sql).map_err(|e| e.to_string())?;
        let rows = stmt
            .query_map([], |r| Ok((r.get::<_, String>(0)?, r.get::<_, String>(1)?)))
            .map_err(|e| e.to_string())?;
        for row in rows {
            let (mail, area) = row.map_err(|e| e.to_string())?;
            if written.contains(&mail) {
                touched.insert(area);
            }
        }
    }
    if touched.is_empty() {
        return Ok(());
    }
    recompute_at(conn, now, Some(&touched))
}

/// For the settings and area saves (INC-1: the thresholds, and which areas exist with which keywords):
/// rebuild every incident, outside any ingest, in ONE transaction: a reader never sees a half-rebuilt list
/// (an empty card), and the database is synced once instead of once per row. A failure is logged and
/// rolled back, never returned: the save that called it has already succeeded.
pub fn recompute_all(conn: &Connection) {
    let result = conn
        .unchecked_transaction()
        .map_err(|e| e.to_string())
        .and_then(|tx| recompute(&tx).and_then(|()| tx.commit().map_err(|e| e.to_string())));
    if let Err(err) = result {
        log::warn!("incident recompute after a save: {err}");
    }
}

/// What `list_incidents` returns at most, and how many mails one card lists (the newest; the rest are counted).
const MAX_INCIDENTS: i64 = 100;
const MAX_CARD_MAILS: usize = 50;

/// Every incident with its people and mails (INC-2). The ones with something still open come first (an
/// important member nobody has handled), newest first, then the handled ones; the cap is applied in SQL
/// in that order, so an old open incident is never pushed out by newer handled ones.
pub fn load_incidents(conn: &Connection) -> Result<Vec<Incident>, String> {
    let mut stmt = conn
        .prepare(
            "SELECT i.id, i.area_id, COALESCE(a.name, i.area_id), i.started_at, i.ended_at, i.max_threat, i.person_count
               FROM incident i LEFT JOIN area a ON a.id = i.area_id
              ORDER BY EXISTS (SELECT 1 FROM incident_mail im JOIN important imp ON imp.mail_gmail_id = im.mail_gmail_id
                                WHERE im.incident_id = i.id AND imp.handled_at IS NULL) DESC,
                       i.id DESC
              LIMIT ?1",
        )
        .map_err(|e| e.to_string())?;
    let mut out: Vec<Incident> = stmt
        .query_map([MAX_INCIDENTS], |r| {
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
                hidden_mails: 0,
                all_handled: false,
            })
        })
        .map_err(|e| e.to_string())?
        .collect::<Result<_, _>>()
        .map_err(|e| e.to_string())?;
    if out.is_empty() {
        return Ok(out);
    }

    // the ids are integers read from the table just above: formatting them in is safe
    let ids = out.iter().map(|i| i.id.to_string()).collect::<Vec<_>>().join(",");
    let mut members = conn
        .prepare(&format!(
            "SELECT im.incident_id, m.gmail_id, m.person_email, p.name, m.original_sent_at, an.threat, an.summary_he,
                    imp.mail_gmail_id IS NOT NULL, imp.handled_at IS NOT NULL, m.internal_date, m.ingested_at
               FROM incident_mail im JOIN mail m ON m.gmail_id = im.mail_gmail_id
               JOIN person p ON p.email = m.person_email
               LEFT JOIN analysis an ON an.mail_gmail_id = m.gmail_id
               LEFT JOIN important imp ON imp.mail_gmail_id = m.gmail_id
              WHERE im.incident_id IN ({ids})"
        ))
        .map_err(|e| e.to_string())?;
    let now = Local::now();
    let rows = members
        .query_map([], |r| {
            let sent_at: String = r.get(4)?;
            let received = crate::area::received_at(r.get(9)?, &sent_at, &r.get::<_, String>(10)?, now);
            Ok((
                r.get::<_, i64>(0)?,
                received,
                IncidentMail {
                    gmail_id: r.get(1)?,
                    person_email: r.get(2)?,
                    person_name: r.get::<_, Option<String>>(3)?.filter(|n| !n.trim().is_empty()),
                    sent_at,
                    received_at: received.map(local).unwrap_or_default(),
                    threat: r.get::<_, Option<i64>>(5)?.unwrap_or(0),
                    summary_he: r.get(6)?,
                    important: r.get(7)?,
                    handled: r.get(8)?,
                },
            ))
        })
        .map_err(|e| e.to_string())?;
    type Timed = (Option<DateTime<FixedOffset>>, IncidentMail); // receive time, for the order
    let mut by_incident: HashMap<i64, Vec<Timed>> = HashMap::new();
    for row in rows {
        let (id, at, mail) = row.map_err(|e| e.to_string())?;
        by_incident.entry(id).or_default().push((at, mail));
    }
    for inc in &mut out {
        // oldest first by receive time (an instant, not a string), then id
        let mut list = by_incident.remove(&inc.id).unwrap_or_default();
        list.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.gmail_id.cmp(&b.1.gmail_id)));
        let all: Vec<IncidentMail> = list.into_iter().map(|(_, m)| m).collect();
        let mut seen = BTreeSet::new();
        inc.people = all
            .iter()
            .filter(|m| seen.insert(m.person_email.clone()))
            .map(|m| IncidentPerson { email: m.person_email.clone(), name: m.person_name.clone() })
            .collect();
        // done when nothing important is left open; a mail that was never important has nothing to handle
        inc.all_handled = all.iter().all(|m| !m.important || m.handled);
        // a card lists the newest MAX_CARD_MAILS (still oldest first); the rest is only counted
        let hidden = all.len().saturating_sub(MAX_CARD_MAILS);
        inc.hidden_mails = i64::try_from(hidden).unwrap_or(i64::MAX);
        inc.mails = all.into_iter().skip(hidden).collect();
    }
    // open first, then the newest end (an instant: the stored strings can carry different offsets)
    let end = |i: &Incident| DateTime::parse_from_rfc3339(&i.ended_at).ok();
    out.sort_by(|a, b| a.all_handled.cmp(&b.all_handled).then_with(|| end(b).cmp(&end(a))).then(b.id.cmp(&a.id)));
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
            "INSERT INTO mail(gmail_id, run_id, person_email, attribution_method, original_sent_at, date_source, week_start, subject, raw_path, headers_text, body_text, analysis_state, ingested_at, profile_area_id)
             VALUES (?1,'r',?2,'direct',?3,'header','2026-12-20','s','p','','','analyzed','t',?4)",
            params![id, person, sent, area_profile],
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
    fn moving_a_person_does_not_change_a_past_incident() {
        // AREA-2b at arrival: the area is the one stored on the mail, not the sender's current one
        let c = db();
        mail(&c, "m1", "p1@x", Some("a1"), "2026-12-20T10:00:00+02:00", 8, None);
        mail(&c, "m2", "p2@x", Some("a1"), "2026-12-20T10:07:00+02:00", 8, None);
        recompute(&c).unwrap();
        let before = load_incidents(&c).unwrap();
        assert_eq!((before.len(), before[0].area_id.as_str()), (1, "a1"));
        c.execute("UPDATE person SET current_area_id='a2'", []).unwrap(); // both move to a2
        recompute(&c).unwrap();
        assert_eq!(load_incidents(&c).unwrap(), before, "the old incident stays in a1");
        // a mail that arrives after the move belongs to a2, alone: no new incident
        mail(&c, "m3", "p3@x", Some("a2"), "2026-12-20T10:10:00+02:00", 8, None);
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (1, 2));
        // a person with a profile area but a mail stored with none (arrived before any area): not counted
        c.execute("UPDATE mail SET profile_area_id=NULL WHERE gmail_id='m3'", []).unwrap();
        c.execute("UPDATE person SET current_area_id='a1' WHERE email='p3@x'", []).unwrap();
        recompute(&c).unwrap();
        assert_eq!(counts(&c), (1, 2));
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

    // ---- INC-1 time base (AREA-3), cost, handled ----

    fn received(c: &Connection, id: &str, internal_ms: i64, ingested: &str) {
        c.execute("UPDATE mail SET internal_date=?2, ingested_at=?3 WHERE gmail_id=?1", params![id, internal_ms, ingested]).unwrap();
    }
    fn ms(rfc: &str) -> i64 {
        DateTime::parse_from_rfc3339(rfc).unwrap().timestamp_millis()
    }
    fn at(rfc: &str) -> DateTime<Local> {
        DateTime::parse_from_rfc3339(rfc).unwrap().with_timezone(&Local)
    }

    #[test]
    fn a_backdated_or_far_future_date_header_does_not_change_the_grouping() {
        let now = at("2026-12-21T12:00:00+02:00");
        // received 10:00 and 10:07 (internal_date); the headers claim 2020, 2099 and a normal time
        let c = db();
        mail(&c, "m1", "p1@x", None, "2020-01-01T00:00:00+00:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2099-01-01T00:00:00+00:00", 8, Some("a1"));
        mail(&c, "m3", "p3@x", None, "2026-12-21T10:03:00+02:00", 8, Some("a1"));
        received(&c, "m1", ms("2026-12-21T10:00:00+02:00"), "2026-12-21T10:01:00+02:00");
        received(&c, "m2", ms("2026-12-21T10:07:00+02:00"), "2026-12-21T10:08:00+02:00");
        received(&c, "m3", ms("2026-12-21T10:03:00+02:00"), "2026-12-21T10:04:00+02:00");
        recompute_at(&c, now, None).unwrap();
        let inc = load_incidents(&c).unwrap();
        assert_eq!(inc.len(), 1);
        assert_eq!(inc[0].mails.iter().map(|m| m.gmail_id.as_str()).collect::<Vec<_>>(), ["m1", "m3", "m2"], "ordered by receive time");
        let same = |a: &str, b: &str| DateTime::parse_from_rfc3339(a).unwrap() == DateTime::parse_from_rfc3339(b).unwrap();
        assert!(same(&inc[0].started_at, "2026-12-21T10:00:00+02:00"), "{}", inc[0].started_at);
        assert!(same(&inc[0].ended_at, "2026-12-21T10:07:00+02:00"), "{}", inc[0].ended_at);
        assert_eq!(inc[0].mails[0].sent_at, "2020-01-01T00:00:00+00:00", "the header is kept for display");
    }

    #[test]
    fn a_header_that_places_two_mails_together_does_not_make_an_incident() {
        // received a day apart, but the headers say the same minute
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:01:00+02:00", 8, Some("a1"));
        received(&c, "m1", ms("2026-12-19T10:00:00+02:00"), "2026-12-19T10:01:00+02:00");
        received(&c, "m2", ms("2026-12-20T10:00:00+02:00"), "2026-12-20T10:01:00+02:00");
        recompute_at(&c, at("2026-12-21T12:00:00+02:00"), None).unwrap();
        assert_eq!(counts(&c), (0, 0));
    }

    #[test]
    fn a_receive_time_in_the_future_is_clamped_to_the_ingest() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        received(&c, "m1", ms("2099-01-01T00:00:00+00:00"), "2026-12-21T09:00:00+02:00");
        received(&c, "m2", ms("2026-12-21T09:30:00+02:00"), "2026-12-21T09:31:00+02:00");
        recompute_at(&c, at("2026-12-21T12:00:00+02:00"), None).unwrap();
        let inc = load_incidents(&c).unwrap();
        assert_eq!(inc.len(), 1, "m1 counts as received at its ingest, 09:00, not in 2099");
        assert_eq!(inc[0].started_at, "2026-12-21T09:00:00+02:00"); // clamped to the ingest: its offset is kept
    }

    #[test]
    fn incidents_are_ordered_by_the_instant_not_the_string() {
        // 12:00+05:00 is 07:00Z, earlier than 09:00+00:00 although "12" > "09" as text
        let c = db();
        mail(&c, "m1", "p1@x", None, "x", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "x", 8, Some("a1"));
        mail(&c, "m3", "p3@x", None, "x", 8, Some("a2"));
        mail(&c, "m4", "p4@x", None, "x", 8, Some("a2"));
        for (id, t) in [("m1", "2026-12-21T12:00:00+05:00"), ("m2", "2026-12-21T12:05:00+05:00"), ("m3", "2026-12-21T09:00:00+00:00"), ("m4", "2026-12-21T09:05:00+00:00")] {
            received(&c, id, ms(t), t);
        }
        recompute_at(&c, at("2026-12-21T20:00:00+00:00"), None).unwrap();
        let inc = load_incidents(&c).unwrap();
        assert_eq!(inc.iter().map(|i| i.area_id.as_str()).collect::<Vec<_>>(), ["a2", "a1"], "09:05Z is later than 07:05Z");
    }

    #[test]
    fn a_mail_that_is_not_important_is_not_marked_handled_but_does_not_keep_the_card_open() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:07:00+02:00", 8, Some("a1"));
        recompute(&c).unwrap();
        let inc = &load_incidents(&c).unwrap()[0];
        assert!(inc.all_handled, "nothing important: nothing to handle");
        assert!(inc.mails.iter().all(|m| !m.important && !m.handled), "and no mail claims to be handled");
        c.execute("INSERT INTO important(mail_gmail_id, first_triggered_at) VALUES ('m1','t')", []).unwrap();
        let inc = &load_incidents(&c).unwrap()[0];
        assert!(!inc.all_handled, "one is important and open");
        assert_eq!((inc.mails[0].important, inc.mails[0].handled, inc.mails[1].important, inc.mails[1].handled), (true, false, false, false));
        c.execute("UPDATE important SET handled_at='t'", []).unwrap();
        let inc = &load_incidents(&c).unwrap()[0];
        assert!(inc.all_handled);
        assert_eq!((inc.mails[0].handled, inc.mails[1].handled), (true, false), "only the one with handled_at");
    }

    #[test]
    fn an_old_open_incident_is_not_pushed_out_by_many_newer_handled_ones_and_a_card_caps_its_mails() {
        let c = db();
        // incident 1 (oldest id): open. Then MAX_INCIDENTS + 20 newer ones, all handled.
        let ins = |id: i64, area: &str| {
            c.execute(
                "INSERT INTO incident(id, area_id, started_at, ended_at, max_threat, person_count, updated_at) VALUES (?1,?2,'2026-12-20T10:00:00+02:00','2026-12-20T10:05:00+02:00',8,2,'t')",
                params![id, area],
            )
            .unwrap();
        };
        ins(1, "a1");
        for k in 2..(MAX_INCIDENTS + 22) {
            ins(k, "a2");
        }
        mail(&c, "open1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, None);
        c.execute("INSERT INTO important(mail_gmail_id, first_triggered_at) VALUES ('open1','t')", []).unwrap();
        c.execute("INSERT INTO incident_mail VALUES (1,'open1')", []).unwrap();
        let list = load_incidents(&c).unwrap();
        assert_eq!(list.len() as i64, MAX_INCIDENTS);
        assert_eq!(list[0].id, 1, "the open one is first, although it has the oldest id");
        assert!(!list[0].all_handled);
        // a card with 120 mails lists the newest 50 and counts the rest
        for k in 0..120 {
            let id = format!("big{k:03}");
            mail(&c, &id, &format!("q{}@x", k % 3), None, &format!("2026-12-20T11:{:02}:00+02:00", k % 60), 8, None);
            c.execute("INSERT INTO incident_mail VALUES (1,?1)", [&id]).unwrap();
            received(&c, &id, ms(&format!("2026-12-20T{:02}:{:02}:00+02:00", 11 + k / 60, k % 60)), "2026-12-21T09:00:00+02:00");
        }
        let card = &load_incidents(&c).unwrap()[0];
        assert_eq!((card.mails.len(), card.hidden_mails), (50, 121 - 50));
        assert_eq!(card.people.len(), 4, "the people come from all the mails, hidden ones too");
        assert_eq!(card.mails.last().unwrap().gmail_id, "big119", "the newest are kept");
    }

    #[test]
    fn an_ingest_recomputes_only_the_areas_of_the_mails_it_wrote() {
        let c = db();
        let now = at("2026-12-21T12:00:00+02:00");
        for (id, p, a, t) in [("m1", "p1@x", "a1", "10:00"), ("m2", "p2@x", "a1", "10:05"), ("m3", "p3@x", "a2", "10:00"), ("m4", "p4@x", "a2", "10:05")] {
            let tt = format!("2026-12-21T{t}:00+02:00");
            mail(&c, id, p, None, &tt, 8, Some(a));
            received(&c, id, ms(&tt), "2026-12-21T10:10:00+02:00");
        }
        let w = |ids: &[&str]| -> HashSet<String> { ids.iter().map(|s| s.to_string()).collect() };
        recompute_touched(&c, now, &w(&["m1", "m2", "m3", "m4"])).unwrap();
        assert_eq!(counts(&c), (2, 4));
        // an a2 incident is changed by hand: an ingest that only wrote an a1 mail must leave it alone
        c.execute("UPDATE incident SET max_threat=1", []).unwrap();
        mail(&c, "m5", "p5@x", None, "2026-12-21T10:30:00+02:00", 9, Some("a1"));
        received(&c, "m5", ms("2026-12-21T10:30:00+02:00"), "2026-12-21T10:31:00+02:00");
        recompute_touched(&c, now, &w(&["m5"])).unwrap();
        let by_area = |a: &str| -> (i64, i64) {
            c.query_row("SELECT max_threat, person_count FROM incident WHERE area_id=?1", [a], |r| Ok((r.get(0)?, r.get(1)?))).unwrap()
        };
        assert_eq!(by_area("a1"), (9, 3), "a1 got a mail: rebuilt");
        assert_eq!(by_area("a2"), (1, 2), "a2 got none: untouched");
        // an ingest that wrote nothing, or only mail with no area: nothing is rebuilt
        c.execute("UPDATE incident SET max_threat=0", []).unwrap();
        recompute_touched(&c, now, &w(&[])).unwrap();
        recompute_touched(&c, now, &w(&["nobody"])).unwrap();
        assert_eq!(by_area("a1").0, 0);
    }

    #[test]
    fn a_pending_mail_that_is_analyzed_later_joins_its_incident() {
        // IN-7 keeps a mail's FIRST ingested_at, so the analysis that arrives a run later has an old time:
        // the areas come from the ids the ingest wrote, not from a timestamp.
        let c = db();
        let now = at("2026-12-21T12:00:00+02:00");
        mail(&c, "m1", "p1@x", None, "2026-12-21T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-21T10:05:00+02:00", 8, Some("a1"));
        for (id, t) in [("m1", "2026-12-21T10:01:00+02:00"), ("m2", "2026-12-21T10:06:00+02:00")] {
            received(&c, id, ms(t), t);
        }
        c.execute("DELETE FROM analysis WHERE mail_gmail_id='m2'", []).unwrap(); // m2 is still pending
        recompute_touched(&c, now, &["m1".to_string(), "m2".to_string()].into_iter().collect()).unwrap();
        assert_eq!(counts(&c), (0, 0), "one analyzed mail is no incident");
        // the next run analyzes m2: its ingested_at stays 10:06, older than anything the last recompute wrote
        c.execute("INSERT INTO analysis VALUES ('m2','סיכום',1,'x',8,'x',0,'x','m','t')", []).unwrap();
        recompute_touched(&c, now, &["m2".to_string()].into_iter().collect()).unwrap();
        assert_eq!(counts(&c), (1, 2));
    }

    #[test]
    fn incident_times_are_in_local_time_not_utc() {
        // received 08:00Z: the Inbox shows the sender's local digits; the card must not read "08:00" in UTC
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-21T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-21T10:05:00+02:00", 8, Some("a1"));
        received(&c, "m1", ms("2026-12-21T08:00:00+00:00"), "2026-12-21T08:01:00+00:00");
        received(&c, "m2", ms("2026-12-21T08:05:00+00:00"), "2026-12-21T08:06:00+00:00");
        recompute_at(&c, at("2026-12-21T12:00:00+00:00"), None).unwrap();
        let inc = &load_incidents(&c).unwrap()[0];
        let local_digits = |utc: &str| DateTime::parse_from_rfc3339(utc).unwrap().with_timezone(&Local).format("%Y-%m-%dT%H:%M").to_string();
        assert!(inc.started_at.starts_with(&local_digits("2026-12-21T08:00:00+00:00")), "{}", inc.started_at);
        assert!(inc.ended_at.starts_with(&local_digits("2026-12-21T08:05:00+00:00")), "{}", inc.ended_at);
        assert!(inc.mails[0].received_at.starts_with(&local_digits("2026-12-21T08:00:00+00:00")), "{}", inc.mails[0].received_at);
    }

    #[test]
    fn a_failed_recompute_after_a_save_leaves_the_incidents_as_they_were() {
        let c = db();
        mail(&c, "m1", "p1@x", None, "2026-12-20T10:00:00+02:00", 8, Some("a1"));
        mail(&c, "m2", "p2@x", None, "2026-12-20T10:07:00+02:00", 8, Some("a1"));
        recompute(&c).unwrap();
        let stored = |c: &Connection| -> (i64, i64, i64) {
            c.query_row("SELECT id, max_threat, (SELECT COUNT(*) FROM incident_mail) FROM incident", [], |r| Ok((r.get(0)?, r.get(1)?, r.get(2)?))).unwrap()
        };
        let before = stored(&c);
        assert_eq!(before.1, 8);
        // make the rebuild fail half way: a trigger that refuses the first insert it sees
        c.execute_batch("CREATE TRIGGER boom BEFORE INSERT ON incident_mail BEGIN SELECT RAISE(ABORT, 'boom'); END;").unwrap();
        c.execute("UPDATE analysis SET threat=9", []).unwrap(); // the rebuild would change max_threat
        recompute_all(&c);
        c.execute_batch("DROP TRIGGER boom").unwrap();
        assert_eq!(stored(&c), before, "rolled back as one: no half-built, empty card");
        recompute_all(&c);
        assert_eq!(stored(&c), (before.0, 9, 2), "and it works when nothing fails");
    }

    #[test]
    fn a_long_list_is_grouped_in_linear_time() {
        // 20 000 mails of one person, then one of another at the end: the sliding window must not rescan
        let n = 20_000;
        let base = DateTime::parse_from_rfc3339("2026-12-01T00:00:00+00:00").unwrap();
        let mut v: Vec<Candidate> = (0..n)
            .map(|k| Candidate { gmail_id: format!("{k:06}"), person: "p1".into(), at: base + Duration::seconds(k), threat: 8 })
            .collect();
        v.push(Candidate { gmail_id: "zz".into(), person: "p2".into(), at: base + Duration::seconds(n), threat: 8 });
        let t = std::time::Instant::now();
        let g = cluster(v, Duration::hours(6), 2);
        assert!(t.elapsed() < std::time::Duration::from_secs(2), "{:?}", t.elapsed());
        assert_eq!(g.len(), 1);
        assert_eq!(g[0].len(), n as usize + 1, "all of it is inside 6 h of the first mail");
    }
}
