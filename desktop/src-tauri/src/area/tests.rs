use super::*;
use crate::sty::testutil::{db, mail, person};

fn a(id: &str, name: &str, aliases: &[&str]) -> Area {
    Area { id: id.into(), name: name.into(), aliases: aliases.iter().map(|s| s.to_string()).collect() }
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
    save_areas(&c, &[a("a1", "אתר צפון", &[]), a("", "b", &[])], dir.path()).unwrap();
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
    save_areas_db(&c, &[a("", "א", &[]), a("", "ב", &[])]).unwrap();
    let got = save_areas_db(&c, &[a("a1", "ב", &[]), a("a2", "א", &[])]).unwrap().areas;
    assert_eq!(got[0].name, "ב");
    assert_eq!(got[1].name, "א");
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
    save_areas_db(&c, &[a("", "א", &[]), a("", "ב", &[])]).unwrap();
    save_areas_db(&c, &[a("a1", "א", &[])]).unwrap(); // a2 removed, nothing refers to it
    let got = save_areas_db(&c, &[a("a1", "א", &[]), a("", "ג", &[])]).unwrap().areas;
    assert_eq!(got[1].id, "a3", "a run still holding the old areas.json must not hit a new area");
    // an id seen only in area hits (a run that read an older list) counts too
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    c.execute("INSERT INTO area_hit VALUES ('m1', 'a9', 'x')", []).unwrap();
    let got = save_areas_db(&c, &[a("a1", "א", &[]), a("a3", "ג", &[]), a("", "ד", &[])]).unwrap().areas;
    assert_eq!(got[2].id, "a10");
}

#[test]
fn removing_an_area_removes_its_hits() {
    let c = db();
    save_areas_db(&c, &[a("", "א", &[]), a("", "ב", &[])]).unwrap();
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    c.execute("INSERT INTO area_hit VALUES ('m1', 'a1', 'א'), ('m1', 'a2', 'ב')", []).unwrap();
    save_areas_db(&c, &[a("a2", "ב", &[])]).unwrap();
    let left: Vec<String> = c.prepare("SELECT area_id FROM area_hit").unwrap().query_map([], |r| r.get(0)).unwrap().map(Result::unwrap).collect();
    assert_eq!(left, vec!["a2"]);
}

#[test]
fn an_alias_belongs_to_one_area_only() {
    let c = db();
    assert_eq!(save_areas_db(&c, &[a("", "נמל צפוני", &["נמל"]), a("", "נמל", &[])]).unwrap_err(), err::SHARED_ALIAS);
    assert_eq!(save_areas_db(&c, &[a("", "North", &["Port"]), a("", "South", &["port"])]).unwrap_err(), err::SHARED_ALIAS);
    // with niqqud it is still the same text for AREA-2
    assert_eq!(save_areas_db(&c, &[a("", "נמל", &[]), a("", "דרום", &["נָמָל"])]).unwrap_err(), err::SHARED_ALIAS);
    assert!(query_areas(&c).unwrap().is_empty());
}

#[test]
fn alias_of_only_marks_is_rejected() {
    let c = db();
    for bad in ["\u{0640}", "\u{05B4}", "\u{064E}\u{0640}", "\u{0301}"] {
        assert_eq!(save_areas_db(&c, &[a("", "צפון", &[bad])]).unwrap_err(), err::EMPTY_ALIAS, "{bad:?}");
    }
    assert_eq!(save_areas_db(&c, &[a("", "\u{05B4}\u{05B4}", &[])]).unwrap_err(), err::EMPTY_ALIAS);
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
    assert_eq!(save_areas_db(&c, &[]).unwrap_err(), err::HAS_INCIDENTS);
    assert_eq!(query_areas(&c).unwrap().len(), 1, "nothing changed");
}

#[test]
fn validation() {
    let c = db();
    assert_eq!(save_areas_db(&c, &[a("", "  ", &[])]).unwrap_err(), err::EMPTY_NAME);
    assert_eq!(save_areas_db(&c, &[a("", "צפון", &[]), a("", " צפון ", &[])]).unwrap_err(), err::DUP_NAME);
    assert_eq!(save_areas_db(&c, &[a("", "North", &[]), a("", "north", &[])]).unwrap_err(), err::DUP_NAME);
    assert_eq!(save_areas_db(&c, &[a("../x", "צפון", &[])]).unwrap_err(), err::BAD_ID);
    assert_eq!(save_areas_db(&c, &[a("a7", "צפון", &[])]).unwrap_err(), err::BAD_ID, "the app hands out ids");
    assert_eq!(save_areas_db(&c, &[a("", &"x".repeat(101), &[])]).unwrap_err(), err::LONG_NAME);
    assert_eq!(save_areas_db(&c, &[a("", "x", &[&"y".repeat(101)])]).unwrap_err(), err::LONG_ALIAS);
    let many: Vec<String> = (0..31).map(|i| format!("al{i}")).collect();
    let many: Vec<&str> = many.iter().map(String::as_str).collect();
    assert_eq!(save_areas_db(&c, &[a("", "x", &many)]).unwrap_err(), err::TOO_MANY_ALIASES);
    save_areas_db(&c, &[a("", "x", &[])]).unwrap();
    assert_eq!(save_areas_db(&c, &[a("a1", "x", &[]), a("a1", "y", &[])]).unwrap_err(), err::DUP_ID);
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
fn huge_ids_from_area_hits_are_ignored() {
    // area_hit rows come from the VM's run.sqlite: untrusted.
    let c = db();
    mail(&c, "m1", "w@x", "2026-12-01T09:00:00+02:00", "{}", 0);
    c.execute("INSERT INTO area_hit VALUES ('m1', 'a18446744073709551615', 'x')", []).unwrap();
    c.execute("INSERT INTO area_hit VALUES ('m1', 'a9999999999', 'x')", []).unwrap();
    let got = save_areas_db(&c, &[a("", "א", &[]), a("", "ב", &[])]).unwrap().areas;
    assert_eq!((got[0].id.as_str(), got[1].id.as_str()), ("a1", "a2"));
    // the largest valid number still can't wrap
    c.execute("INSERT INTO area_hit VALUES ('m1', 'a999999999', 'x')", []).unwrap();
    assert_eq!(save_areas_db(&c, &[a("a1", "א", &[]), a("a2", "ב", &[]), a("", "ג", &[])]).unwrap_err(), err::TOO_MANY_AREAS);
    assert_eq!(query_areas(&c).unwrap().len(), 2);
}

#[test]
fn invisible_format_characters_are_stripped() {
    let c = db();
    let got = save_areas_db(&c, &[a("", "צפון", &["\u{061C}الشمال", "No\u{00AD}rth", "S\u{2060}ite", "\u{E0041}x"])]).unwrap().areas;
    assert_eq!(got[0].aliases, vec!["צפון", "الشمال", "North", "Site", "x"]);
}
