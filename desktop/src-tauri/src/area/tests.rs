use super::*;
use crate::sty::testutil::{db, mail, person};

fn a(id: &str, name: &str, aliases: &[&str]) -> Area {
    Area { id: id.into(), name: name.into(), aliases: aliases.iter().map(|s| s.to_string()).collect() }
}

/// The error starts with `code` (messages go on to name the alias and area).
#[track_caller]
fn assert_err<T: std::fmt::Debug>(r: Result<T, String>, code: &str, why: impl std::fmt::Display) {
    let e = r.unwrap_err();
    assert!(e.starts_with(code), "{e:?} is not {code:?}: {why}");
}

fn read_json(p: &Path) -> serde_json::Value {
    serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap()
}

#[test]
fn empty_list_and_new_ids() {
    let c = db();
    assert!(query_areas(&c).unwrap().is_empty());
    let got = save_areas_db(&c, &[a("", "אתר צפון", &["North Site", "الموقع الشمالي"]), a("", "נמל", &[])]).unwrap().areas;
    assert_eq!(got, vec![a("a1", "אתר צפון", &["אתר צפון", "North Site", "الموقع الشمالي"]), a("a2", "נמל", &["נמל"])]);
    assert_eq!(query_areas(&c).unwrap(), got);
}

#[test]
fn writes_areas_json_in_contract_shape() {
    let c = db();
    let dir = tempfile::tempdir().unwrap();
    save_areas(&c, &[a("", "אתר צפון", &["North Site"])], dir.path()).unwrap();
    assert_eq!(
        read_json(&dir.path().join("areas.json")),
        json!({"areas": [{"id": "a1", "name": "אתר צפון", "aliases": ["אתר צפון", "North Site"]}]})
    );
    // atomic: no temp file left
    let mut names: Vec<String> = std::fs::read_dir(dir.path()).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().into()).collect();
    names.sort();
    assert_eq!(names, vec!["areas.json", "people-context.json"]);
    // every id matches ^a[0-9]+$ (CONTRACT §3)
    save_areas(&c, &[a("a1", "אתר צפון", &[]), a("", "bb", &[])], dir.path()).unwrap();
    for e in read_json(&dir.path().join("areas.json"))["areas"].as_array().unwrap() {
        assert!(id_num(e["id"].as_str().unwrap()).is_some());
    }
}

#[test]
fn rename_and_alias_edit_keep_the_id() {
    let c = db();
    save_areas_db(&c, &[a("", "צפון", &["North"])]).unwrap();
    person(&c, "w@x");
    c.execute("UPDATE person SET current_area_id = 'a1'", []).unwrap();
    let got = save_areas_db(&c, &[a("a1", "אתר צפון", &["North Site"])]).unwrap();
    assert_eq!(got.areas, vec![a("a1", "אתר צפון", &["אתר צפון", "North Site"])]);
    assert_eq!(got.cleared_profiles, 0);
    let area: Option<String> = c.query_row("SELECT current_area_id FROM person", [], |r| r.get(0)).unwrap();
    assert_eq!(area.as_deref(), Some("a1"), "profile still points at the renamed area");
}

#[test]
fn swapping_two_names_does_not_collide() {
    let c = db();
    save_areas_db(&c, &[a("", "אלף", &[]), a("", "בית", &[])]).unwrap();
    let got = save_areas_db(&c, &[a("a1", "בית", &[]), a("a2", "אלף", &[])]).unwrap().areas;
    assert_eq!(got[0].name, "בית");
    assert_eq!(got[1].name, "אלף");
}

#[test]
fn removed_area_clears_profiles_and_rewrites_people_context() {
    let c = db();
    let dir = tempfile::tempdir().unwrap();
    save_areas(&c, &[a("", "צפון", &[]), a("", "דרום", &[])], dir.path()).unwrap();
    person(&c, "w@x");
    person(&c, "v@x");
    c.execute("UPDATE person SET current_area_id = 'a1', notes_he = 'נוסע הרבה' WHERE email = 'w@x'", []).unwrap();
    c.execute("UPDATE person SET current_area_id = 'a2' WHERE email = 'v@x'", []).unwrap();
    let got = save_areas(&c, &[a("a2", "דרום", &[])], dir.path()).unwrap();
    assert_eq!(got.len(), 1);
    assert_eq!(c.query_row("SELECT COUNT(*) FROM area_alias WHERE area_id = 'a1'", [], |r| r.get::<_, i64>(0)).unwrap(), 0);
    assert_eq!(
        read_json(&dir.path().join("people-context.json")),
        json!({"people": {"v@x": {"current_area_id": "a2"}, "w@x": {"notes_he": "נוסע הרבה"}}})
    );
}

#[test]
fn ids_are_never_reused() {
    let c = db();
    save_areas_db(&c, &[a("", "אלף", &[]), a("", "בית", &[])]).unwrap();
    save_areas_db(&c, &[a("a1", "אלף", &[])]).unwrap(); // a2 removed, nothing refers to it
    let got = save_areas_db(&c, &[a("a1", "אלף", &[]), a("", "גימל", &[])]).unwrap().areas;
    assert_eq!(got[1].id, "a3", "a run still holding the old areas.json must not hit a new area");
}

#[test]
fn removing_an_area_removes_its_hits() {
    let c = db();
    save_areas_db(&c, &[a("", "אלף", &[]), a("", "בית", &[])]).unwrap();
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    c.execute("INSERT INTO area_hit VALUES ('m1', 'a1', 'א'), ('m1', 'a2', 'ב')", []).unwrap();
    save_areas_db(&c, &[a("a2", "בית", &[])]).unwrap();
    let left: Vec<String> = c.prepare("SELECT area_id FROM area_hit").unwrap().query_map([], |r| r.get(0)).unwrap().map(Result::unwrap).collect();
    assert_eq!(left, vec!["a2"]);
}

#[test]
fn removing_an_area_clears_the_area_at_arrival() {
    // Migration 003: mail.profile_area_id references area(id); removing the area must not fail.
    let c = db();
    save_areas_db(&c, &[a("", "אלף", &[]), a("", "בית", &[])]).unwrap();
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    mail(&c, "m2", "w@x", "2026-12-01T10:00:00+02:00", "{}", 0);
    c.execute("UPDATE mail SET profile_area_id = CASE gmail_id WHEN 'm1' THEN 'a1' ELSE 'a2' END", []).unwrap();
    save_areas_db(&c, &[a("a2", "בית", &[])]).unwrap();
    let got: Vec<Option<String>> = c
        .prepare("SELECT profile_area_id FROM mail ORDER BY gmail_id")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect();
    assert_eq!(got, vec![None, Some("a2".to_string())]);
}

#[test]
fn an_alias_belongs_to_one_area_only() {
    let c = db();
    assert_err(save_areas_db(&c, &[a("", "נמל צפוני", &["נמל"]), a("", "נמל", &[])]), err::SHARED_ALIAS, "");
    assert_err(save_areas_db(&c, &[a("", "North", &["Port"]), a("", "South", &["port"])]), err::SHARED_ALIAS, "");
    // with niqqud it is still the same text for AREA-2
    assert_err(save_areas_db(&c, &[a("", "נמל", &[]), a("", "דרום", &["נָמָל"])]), err::SHARED_ALIAS, "");
    assert!(query_areas(&c).unwrap().is_empty());
}

#[test]
fn alias_of_only_marks_is_rejected() {
    let c = db();
    for bad in ["\u{0640}", "\u{05B4}", "\u{064E}\u{0640}", "\u{0301}", "\u{FE71}"] {
        assert_err(save_areas_db(&c, &[a("", "צפון", &[bad])]), err::EMPTY_ALIAS, "{bad:?}");
    }
    assert_err(save_areas_db(&c, &[a("", "\u{05B4}\u{05B4}", &[])]), err::EMPTY_ALIAS, "");
    assert_eq!(match_form("נָמָל ـ Port"), "נמל port");
}

#[test]
fn both_config_files_are_rewritten_on_every_save() {
    let c = db();
    let dir = tempfile::tempdir().unwrap();
    save_areas(&c, &[a("", "צפון", &[])], dir.path()).unwrap();
    std::fs::remove_file(dir.path().join("people-context.json")).unwrap();
    std::fs::remove_file(dir.path().join("areas.json")).unwrap();
    save_areas(&c, &[a("a1", "צפון", &[])], dir.path()).unwrap();
    assert_eq!(read_json(&dir.path().join("people-context.json")), json!({"people": {}}));
    assert!(dir.path().join("areas.json").exists());
}

#[test]
fn area_with_incidents_cannot_be_removed() {
    let c = db();
    save_areas_db(&c, &[a("", "צפון", &[])]).unwrap();
    c.execute("INSERT INTO incident VALUES (1, 'a1', 't', 't', 8, 2, 't')", []).unwrap();
    assert_err(save_areas_db(&c, &[]), err::HAS_INCIDENTS, "");
    assert_eq!(query_areas(&c).unwrap().len(), 1, "nothing changed");
}

#[test]
fn validation() {
    let c = db();
    assert_err(save_areas_db(&c, &[a("", "  ", &[])]), err::EMPTY_NAME, "");
    assert_err(save_areas_db(&c, &[a("", "צפון", &[]), a("", " צפון ", &[])]), err::DUP_NAME, "");
    assert_err(save_areas_db(&c, &[a("", "North", &[]), a("", "north", &[])]), err::DUP_NAME, "");
    assert_err(save_areas_db(&c, &[a("../x", "צפון", &[])]), err::BAD_ID, "");
    assert_err(save_areas_db(&c, &[a("a7", "צפון", &[])]), err::BAD_ID, "the app hands out ids");
    assert_err(save_areas_db(&c, &[a("", &"x".repeat(101), &[])]), err::LONG_NAME, "");
    assert_err(save_areas_db(&c, &[a("", "xx", &[&"y".repeat(101)])]), err::LONG_ALIAS, "");
    let many: Vec<String> = (0..31).map(|i| format!("al{i}")).collect();
    let many: Vec<&str> = many.iter().map(String::as_str).collect();
    assert_err(save_areas_db(&c, &[a("", "xx", &many)]), err::TOO_MANY_ALIASES, "");
    save_areas_db(&c, &[a("", "xx", &[])]).unwrap();
    assert_err(save_areas_db(&c, &[a("a1", "xx", &[]), a("a1", "yy", &[])]), err::DUP_ID, "");
    assert!(query_areas(&c).unwrap().len() == 1, "a failed save changes nothing");
}

#[test]
fn aliases_are_cleaned_and_deduplicated() {
    let c = db();
    let got = save_areas_db(&c, &[a("", "  North \n Site ", &["north site", "", "  ", "\u{202E}evil\u{202C}", "Port\u{200B}", "PORT"])]).unwrap().areas;
    assert_eq!(got[0].name, "North Site");
    assert_eq!(got[0].aliases, vec!["North Site", "evil", "Port"]);
}

#[test]
fn area_hit_ids_never_move_new_ids() {
    // area_hit rows come from the VM's run.sqlite: untrusted. A hostile run must not be able
    // to push the next id (or lock area creation at the limit).
    let c = db();
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    for id in ["a18446744073709551615", "a9999999999", "a999999999", "a50"] {
        c.execute("INSERT INTO area_hit VALUES ('m1', ?1, 'x')", [id]).unwrap();
    }
    let got = save_areas_db(&c, &[a("", "אלף", &[]), a("", "בית", &[])]).unwrap().areas;
    assert_eq!((got[0].id.as_str(), got[1].id.as_str()), ("a1", "a2"));
    let got = save_areas_db(&c, &[a("a1", "אלף", &[]), a("a2", "בית", &[]), a("", "גימל", &[])]).unwrap().areas;
    assert_eq!(got[2].id, "a3");
}

#[test]
fn the_id_limit_is_an_error_not_a_wrap() {
    let c = db();
    c.execute("INSERT OR REPLACE INTO settings VALUES ('area_last_id', '999999999')", []).unwrap();
    assert_err(save_areas_db(&c, &[a("", "אלף", &[])]), err::TOO_MANY_AREAS, "");
    assert!(query_areas(&c).unwrap().is_empty());
}

#[test]
fn match_form_is_the_vms_normalize() {
    // NFKC + marks and format characters dropped + whitespace collapsed + casefold
    assert_eq!(match_form("ＰＯＲＴ"), "port");
    assert_eq!(match_form("Straße"), "strasse");
    assert_eq!(match_form("ΣΟΦΟΣ ς"), "σοφοσ σ");
    assert_eq!(match_form("ﬁeld"), "field");
    assert_eq!(match_form("נָמָל  \n ـ North"), "נמל north");
    assert_eq!(match_form("الشَّمال\u{061C}"), "الشمال");
    assert_eq!(match_form("ﺍﻟﺸﻤﺎﻝ"), "الشمال", "Arabic presentation forms");
    assert_eq!(match_form("ﹱ"), "", "presentation-form mark dropped before NFKC");
}

#[test]
fn aliases_need_two_letters() {
    let c = db();
    for bad in ["א", "x", "5", "12", "א-", "\u{0640}x"] {
        assert_err(save_areas_db(&c, &[a("", "צפון", &[bad])]), err::SHORT_ALIAS, "{bad:?}");
    }
    assert_err(save_areas_db(&c, &[a("", "א", &[])]), err::SHORT_ALIAS, "the name is an alias too");
    save_areas_db(&c, &[a("", "צפון", &["אב", "NE1", "الم"])]).unwrap();
}

#[test]
fn shared_aliases_compare_in_match_form() {
    let c = db();
    assert_err(save_areas_db(&c, &[a("", "Port", &[]), a("", "דרום", &["ＰＯＲＴ"])]), err::SHARED_ALIAS, "");
    assert_err(save_areas_db(&c, &[a("", "Strasse", &[]), a("", "דרום", &["STRAßE"])]), err::SHARED_ALIAS, "");
}

#[test]
fn db_errors_are_hebrew() {
    let c = db();
    c.execute_batch("DROP TABLE area_alias;").unwrap();
    assert_err(save_areas_db(&c, &[a("", "צפון", &[])]), err::DB, "");
    let dir = tempfile::tempdir().unwrap();
    let blocker = dir.path().join("config");
    std::fs::write(&blocker, "x").unwrap(); // config "dir" is a file: writes fail
    let c = db();
    assert_err(save_areas(&c, &[a("", "צפון", &[])], &blocker), err::FILE, "");
}

#[test]
fn invisible_format_characters_are_stripped() {
    let c = db();
    let got = save_areas_db(&c, &[a("", "צפון", &["\u{061C}الشمال", "No\u{00AD}rth", "S\u{2060}ite", "\u{E0041}xy"])]).unwrap().areas;
    assert_eq!(got[0].aliases, vec!["צפון", "الشمال", "North", "Site", "xy"]);
}

mod levels {
    use super::*;
    use chrono::{Duration, Local};

    fn ago(h: i64) -> String {
        (Local::now() - Duration::hours(h)).fixed_offset().to_rfc3339()
    }

    fn threat(c: &Connection, id: &str, t: i64) {
        c.execute("UPDATE analysis SET threat = ?2 WHERE mail_gmail_id = ?1", rusqlite::params![id, t]).unwrap();
    }

    /// a1 צפון, a2 דרום, a3 מזרח (empty). w@x lives in a1, v@x in a2.
    fn setup() -> Connection {
        let c = db();
        save_areas_db(&c, &[a("", "צפון", &[]), a("", "דרום", &[]), a("", "מזרח", &[])]).unwrap();
        for (id, who, h, t) in [("m1", "w@x", 1, 3), ("m2", "v@x", 2, 8), ("m3", "w@x", 3, 6), ("old", "v@x", 30, 10), ("prof", "w@x", 4, 7)] {
            mail(&c, id, who, &ago(h), "{}", 0);
            threat(&c, id, t);
        }
        c.execute_batch(
            "UPDATE person SET current_area_id = 'a1' WHERE email = 'w@x';
             UPDATE person SET current_area_id = 'a2' WHERE email = 'v@x';
             UPDATE mail SET profile_area_id = (SELECT current_area_id FROM person WHERE email = person_email);
             INSERT INTO area_hit VALUES ('m1','a2','דרום'), ('m2','a2','דרום'), ('m3','a1','צפון'), ('m3','a2','דרום'), ('old','a1','צפון');",
        )
        .unwrap();
        c
    }

    #[test]
    fn level_is_max_threat_in_window_with_counts_and_people() {
        let c = setup();
        let lv = query_levels(&c, Local::now()).unwrap();
        let by = |id: &str| lv.iter().find(|l| l.id == id).unwrap().clone();
        // a2: m1 (3), m2 (8), m3 (6) by hits; 2 people
        assert_eq!((by("a2").level, by("a2").mail_count, by("a2").people_count), (8, 3, 2));
        // a1: m3 (6) by hit, prof (7) by w@x's profile; "old" (10) is outside 24 h
        assert_eq!((by("a1").level, by("a1").mail_count, by("a1").people_count), (7, 2, 1));
        assert_eq!((by("a3").level, by("a3").mail_count), (0, 0));
        let order: Vec<&str> = lv.iter().map(|l| l.id.as_str()).collect();
        assert_eq!(order, ["a2", "a1", "a3"], "sorted by level");
        assert!(lv.iter().all(|l| l.window_h == 24));
    }

    #[test]
    fn window_is_a_setting() {
        let c = setup();
        c.execute("INSERT OR REPLACE INTO settings VALUES ('area_window_h', '48')", []).unwrap();
        let lv = query_levels(&c, Local::now()).unwrap();
        let a1 = lv.iter().find(|l| l.id == "a1").unwrap();
        assert_eq!((a1.level, a1.mail_count, a1.window_h), (10, 3, 48));
    }

    #[test]
    fn a_mail_with_hits_does_not_also_count_for_the_profile_area() {
        let c = setup();
        let mails = query_area_mails(&c, "a1", Local::now()).unwrap();
        let ids: Vec<&str> = mails.iter().map(|m| m.gmail_id.as_str()).collect();
        assert_eq!(ids, ["m3", "prof", "old"], "m1 names a2, so it is not in w@x's profile area; newest first");
        assert_eq!(mails[0].source, "mail");
        assert_eq!(mails[1].source, "profile");
        assert!(mails[1].in_window && !mails[2].in_window);
    }

    #[test]
    fn hits_on_removed_or_unknown_areas_fall_back_to_profile() {
        let c = setup();
        mail(&c, "ghost", "w@x", &ago(1), "{}", 0);
        threat(&c, "ghost", 9);
        c.execute("INSERT INTO area_hit VALUES ('ghost','a77','x')", []).unwrap();
        let mails = query_area_mails(&c, "a1", Local::now()).unwrap();
        let g = mails.iter().find(|m| m.gmail_id == "ghost").expect("counted in the profile area");
        assert_eq!(g.source, "profile");
        assert_eq!(query_levels(&c, Local::now()).unwrap()[0].id, "a1", "level 9 now");
    }

    #[test]
    fn hits_planted_before_an_area_exists_do_not_count() {
        let c = setup();
        mail(&c, "planted", "v@x", &ago(1), "{}", 0);
        threat(&c, "planted", 10);
        c.execute("INSERT INTO area_hit VALUES ('planted','a4','x'), ('planted','a5','x')", []).unwrap();
        let mut list = query_areas(&c).unwrap();
        list.push(a("", "מערב", &[]));
        let got = save_areas_db(&c, &list).unwrap().areas;
        assert_eq!(got[3].id, "a4");
        assert!(query_area_mails(&c, "a4", Local::now()).unwrap().is_empty());
        assert_eq!(query_levels(&c, Local::now()).unwrap().iter().find(|l| l.id == "a4").unwrap().level, 0);
    }

    #[test]
    fn threat_is_clamped() {
        let c = setup();
        threat(&c, "m2", 99);
        assert_eq!(query_area_mails(&c, "a2", Local::now()).unwrap().iter().find(|m| m.gmail_id == "m2").unwrap().threat, Some(10));
    }

    fn set_internal(c: &Connection, id: &str, hours_ago: i64) {
        let ms = (Local::now() - Duration::hours(hours_ago)).timestamp_millis();
        c.execute("UPDATE mail SET internal_date = ?2 WHERE gmail_id = ?1", rusqlite::params![id, ms]).unwrap();
    }

    #[test]
    fn window_and_order_use_internal_date_not_the_date_header() {
        let c = setup();
        // Date header says 1 h ago, Gmail received it 30 h ago: out of the window.
        set_internal(&c, "m2", 30);
        // Date header says 30 h ago (backdated), Gmail received it 1 h ago: in the window.
        set_internal(&c, "old", 1);
        let lv = query_levels(&c, Local::now()).unwrap();
        let a2 = lv.iter().find(|l| l.id == "a2").unwrap();
        assert_eq!((a2.level, a2.mail_count), (6, 2), "m2 (8) no longer counts");
        let a1 = lv.iter().find(|l| l.id == "a1").unwrap();
        assert_eq!(a1.level, 10, "the backdated threat is not hidden");
        let ids: Vec<String> = query_area_mails(&c, "a1", Local::now()).unwrap().into_iter().map(|m| m.gmail_id).collect();
        assert_eq!(ids[0], "old", "newest by receive time");
    }

    #[test]
    fn a_future_date_header_cannot_pin_an_area() {
        let c = setup();
        // Fixture mode (no internal_date): Date header 1 year ahead, ingested 30 h ago.
        let future = (Local::now() + Duration::days(365)).fixed_offset().to_rfc3339();
        c.execute("UPDATE mail SET original_sent_at = ?1, ingested_at = ?2 WHERE gmail_id = 'm2'", rusqlite::params![future, ago(30)]).unwrap();
        let a2 = query_levels(&c, Local::now()).unwrap().into_iter().find(|l| l.id == "a2").unwrap();
        assert_eq!((a2.level, a2.mail_count), (6, 2), "clamped to its ingest time, so out of the window");
        // ...and with an ingest time of now it counts, but only as "now", never later.
        c.execute("UPDATE mail SET ingested_at = ?1 WHERE gmail_id = 'm2'", [Local::now().fixed_offset().to_rfc3339()]).unwrap();
        let ids: Vec<String> = query_area_mails(&c, "a2", Local::now()).unwrap().into_iter().map(|m| m.gmail_id).collect();
        assert_eq!(ids[0], "m2");
        assert_eq!(query_levels(&c, Local::now() + Duration::hours(25)).unwrap().into_iter().find(|l| l.id == "a2").unwrap().mail_count, 0, "it ages out");
    }

    #[test]
    fn a_future_internal_date_is_clamped_to_the_ingest_time() {
        let c = setup();
        let ms = (Local::now() + Duration::days(365)).timestamp_millis();
        c.execute("UPDATE mail SET internal_date = ?1, ingested_at = ?2 WHERE gmail_id = 'm2'", rusqlite::params![ms, ago(30)]).unwrap();
        let a2 = query_levels(&c, Local::now()).unwrap().into_iter().find(|l| l.id == "a2").unwrap();
        assert_eq!((a2.level, a2.mail_count), (6, 2), "untrusted internal_date can't pin the area");
    }

    #[test]
    fn moving_a_person_does_not_change_past_levels() {
        let c = setup();
        let before = query_levels(&c, Local::now()).unwrap();
        c.execute("UPDATE person SET current_area_id = 'a3' WHERE email = 'w@x'", []).unwrap();
        assert_eq!(query_levels(&c, Local::now()).unwrap(), before, "AREA-2b: the area at arrival");
        let ids: Vec<String> = query_area_mails(&c, "a1", Local::now()).unwrap().into_iter().map(|m| m.gmail_id).collect();
        assert!(ids.contains(&"prof".to_string()), "prof arrived while w@x was in a1");
    }

    #[test]
    fn removing_an_area_clears_the_arrival_area_of_its_mails() {
        let c = setup();
        let keep: Vec<Area> = query_areas(&c).unwrap().into_iter().filter(|x| x.id != "a1").collect();
        save_areas_db(&c, &keep).expect("profile_area_id must not block the removal (FK)");
        let n: i64 = c.query_row("SELECT COUNT(*) FROM mail WHERE profile_area_id = 'a1'", [], |r| r.get(0)).unwrap();
        assert_eq!(n, 0);
    }

    #[test]
    fn unknown_area_has_no_mails() {
        let c = setup();
        assert!(query_area_mails(&c, "a99", Local::now()).unwrap().is_empty());
        assert!(query_area_mails(&c, "' OR 1=1 --", Local::now()).unwrap().is_empty());
    }
}

#[test]
fn rows_saved_under_old_rules_never_block_a_save() {
    let c = db();
    // Written before the 2-letter and one-area-per-alias rules existed.
    c.execute_batch(
        "INSERT INTO area VALUES ('a1','צפון'),('a2','דרום');
         INSERT INTO area_alias VALUES ('a1','צפון'),('a1','N'),('a1','נמל'),('a2','דרום'),('a2','נמל');",
    )
    .unwrap();
    let mut list = query_areas(&c).unwrap();
    list.push(a("", "מערב", &["West"]));
    let got = save_areas_db(&c, &list).unwrap().areas;
    assert_eq!(got[0].aliases, vec!["צפון", "N", "נמל"], "old aliases kept as they were");
    assert_eq!(got[1].aliases, vec!["דרום", "נמל"]);
    // ...but a new alias still follows the rules, and the error names it and its area.
    let mut list = got.clone();
    list[2].aliases.push("W".into());
    let e = save_areas_db(&c, &list).unwrap_err();
    assert_eq!(e, format!("{}: W (מערב)", err::SHORT_ALIAS));
    let mut list = got;
    list[2].aliases.push("נמל".into());
    let e = save_areas_db(&c, &list).unwrap_err();
    assert_eq!(e, format!("{}: נמל (צפון)", err::SHARED_ALIAS));
}

#[test]
fn ingest_keeps_only_hits_on_existing_areas_within_the_mark() {
    let c = db();
    save_areas_db(&c, &[a("", "צפון", &[]), a("", "דרום", &[])]).unwrap();
    save_areas_db(&c, &[a("a1", "צפון", &[])]).unwrap(); // a2 removed; mark stays 2
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    assert!(!insert_hit(&c, "m1", "a1", "<script>not an alias</script>").unwrap(), "alias must be the area's");
    assert!(insert_hit(&c, "m1", "a1", "צפון").unwrap());
    assert!(!insert_hit(&c, "m1", "a2", "דרום").unwrap(), "removed area");
    assert!(!insert_hit(&c, "m1", "a3", "x").unwrap(), "above the mark: not created yet");
    assert!(!insert_hit(&c, "m1", "a99999999999", "x").unwrap());
    assert!(!insert_hit(&c, "m1", "../x", "x").unwrap());
    // a3 created later starts without the planted hit
    let got = save_areas_db(&c, &[a("a1", "צפון", &[]), a("", "מערב", &[])]).unwrap().areas;
    assert_eq!(got[1].id, "a3");
    let n: i64 = c.query_row("SELECT COUNT(*) FROM area_hit", [], |r| r.get(0)).unwrap();
    assert_eq!(n, 1);
}

#[test]
fn match_form_equals_the_vms_normalize_on_generated_vectors() {
    // Generated by scripts/gen_area_vectors.py from the VM's rules.match.normalize().
    let v: serde_json::Value = serde_json::from_str(include_str!("match_vectors.json")).unwrap();
    let vectors = v["vectors"].as_array().unwrap();
    assert!(vectors.len() > 4000);
    let bad: Vec<String> = vectors
        .iter()
        .filter_map(|p| {
            let (inp, want) = (p[0].as_str().unwrap(), p[1].as_str().unwrap());
            let got = match_form(inp);
            (got != want).then(|| format!("{:?} {:?}: app {:?}, VM {:?}", inp, inp.chars().map(|c| format!("U+{:04X}", c as u32)).collect::<Vec<_>>(), got, want))
        })
        .collect();
    assert!(bad.is_empty(), "{} of {} differ:\n{}", bad.len(), vectors.len(), bad.iter().take(40).cloned().collect::<Vec<_>>().join("\n"));
}

#[test]
fn edge_spaces_from_dropped_marks_do_not_slip_past_the_checks() {
    let c = db();
    assert_eq!(match_form("ـ Port"), " port", "an exact copy of the VM's normalize()");
    assert_err(save_areas_db(&c, &[a("", "Port", &[]), a("", "דרום", &["ـ Port"])]), err::SHARED_ALIAS, "tatweel + space");
    assert_err(save_areas_db(&c, &[a("", "צפון", &["ـ P"])]), err::SHORT_ALIAS, "one letter after trimming");
}
