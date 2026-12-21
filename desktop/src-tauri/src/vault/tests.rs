use super::*;
use crate::sty::testutil::{db, mail, person};

const EVIL: &str = "בדיקה [[x]] ![](http://evil.example/a.png) <script>alert(1)</script> https://evil.example/p ``` [[y]]\n```\n#tag";

fn feats() -> String {
    let mut f: crate::sty::stats::Features = crate::sty::stats::FEATURE_KEYS.iter().map(|k| (k.to_string(), 0.0)).collect();
    f.insert("send_hour".into(), 10.0);
    serde_json::to_string(&f).unwrap()
}

/// Text of a Markdown file outside fenced code blocks (fence closes only with >= its length).
fn outside_code(md: &str) -> String {
    let mut out = String::new();
    let mut fence: Option<usize> = None;
    for line in md.lines() {
        let t = line.trim_start();
        let run = t.chars().take_while(|c| *c == '`').count();
        match fence {
            None if run >= 3 => fence = Some(run),
            Some(n) if run >= n && t[run..].trim().is_empty() => fence = None,
            None => {
                out.push_str(line);
                out.push('\n');
            }
            Some(_) => {}
        }
    }
    assert!(fence.is_none(), "unclosed fence in:\n{md}");
    out
}

fn setup() -> Connection {
    let c = db();
    c.execute_batch(
        "INSERT INTO area VALUES ('a1','אתר צפון'),('a2','../etc/passwd [[z]]');
         INSERT INTO area_alias VALUES ('a1','North Site');",
    )
    .unwrap();
    person(&c, "noa@x.com");
    c.execute(
        "UPDATE person SET name='נועה', current_area_id='a1', notes_he='כותבת ארוך [[link]] ![](http://n.example/i.png) <b>x</b>', display_name_hint='HINT_SECRET' WHERE email='noa@x.com'",
        [],
    )
    .unwrap();
    let now = Local::now();
    for i in 0..3 {
        let at = (now - Duration::hours(30 - i)).fixed_offset().to_rfc3339();
        mail(&c, &format!("m{i}"), "noa@x.com", &at, &feats(), 1);
    }
    let at = (now - Duration::hours(1)).fixed_offset().to_rfc3339();
    mail(&c, "evil", "noa@x.com", &at, &feats(), 8);
    c.execute_batch(&format!(
        "UPDATE mail SET subject='SUBJECT_SECRET http://subj.example', body_text='BODY_SECRET [[b]]', headers_text='HEADERS_SECRET';
         UPDATE analysis SET distress_reason_he={}, summary_he='SUMMARY_SECRET', threat=7 WHERE mail_gmail_id='evil';
         INSERT INTO attachment VALUES ('evil',0,'ATTACH_SECRET.pdf',NULL,NULL,'PDF',1,'h','/p','read');
         INSERT INTO important_trigger(mail_gmail_id,type,score,reason_he) VALUES ('evil','distress',8,'r');
         INSERT INTO style_flag VALUES ('evil','noa@x.com','[{{\"feature\":\"avg_sentence_len\",\"value\":4.1,\"mean\":17.3,\"std\":3.2,\"z\":-4.1}},{{\"feature\":\"distress\",\"value\":8}}]','t');
         INSERT INTO area_hit VALUES ('m0','a2','x');",
        yaml_str(EVIL).replace('"', "'").replace("\\n", "\n")
    ))
    .unwrap();
    // a person with a hostile address-derived file name and no name
    person(&c, "../../evil\"]]@x.com");
    c
}

fn build(c: &Connection) -> (tempfile::TempDir, PathBuf) {
    let d = tempfile::tempdir().unwrap();
    let v = d.path().join("vault");
    rebuild_into(c, &v).unwrap();
    (d, v)
}

fn all_files(root: &Path) -> Vec<(PathBuf, String)> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(d) = stack.pop() {
        for e in fs::read_dir(&d).unwrap() {
            let p = e.unwrap().path();
            if p.is_dir() {
                stack.push(p);
            } else {
                out.push((p.strip_prefix(root).unwrap().to_path_buf(), fs::read_to_string(&p).unwrap()));
            }
        }
    }
    out.sort();
    out
}

#[test]
fn layout_and_no_plugins() {
    let c = setup();
    let (_d, v) = build(&c);
    assert_eq!(fs::read_to_string(v.join(".obsidian/community-plugins.json")).unwrap(), "[]");
    assert!(!v.join(".obsidian/plugins").exists());
    assert!(v.join("Index.md").exists());
    assert!(v.join("People/נועה.md").exists());
    assert!(v.join("Areas/אתר צפון.md").exists());
    let flags: Vec<_> = fs::read_dir(v.join("Flags")).unwrap().collect();
    assert_eq!(flags.len(), 1);
}

#[test]
fn mail_text_never_written_and_reason_only_in_code() {
    let c = setup();
    let (_d, v) = build(&c);
    let files = all_files(&v);
    for (path, content) in &files {
        for secret in ["SUBJECT_SECRET", "BODY_SECRET", "HEADERS_SECRET", "ATTACH_SECRET", "HINT_SECRET", "SUMMARY_SECRET", "subj.example"] {
            assert!(!content.contains(secret), "{secret} in {path:?}");
        }
        let outside = outside_code(content);
        for bad in ["[[x]]", "[[y]]", "![](", "<script", "http://", "https://", "evil.example", "[[link]]", "<b>", "#tag", "[[z]]"] {
            assert!(!outside.contains(bad), "{bad:?} outside code in {path:?}:\n{outside}");
        }
    }
    let flag = files.iter().find(|(p, _)| p.starts_with("Flags")).unwrap();
    assert!(flag.1.contains("<script>alert(1)</script>"), "reason kept, inside the code block");
    assert!(flag.1.contains("[[People/נועה]]"));
    assert!(flag.1.contains("[[Areas/אתר צפון]]"));
    assert!(flag.1.contains("8/10"));
    assert!(flag.1.contains("אורך משפט ממוצע"));
}

#[test]
fn file_names_sanitized() {
    let c = setup();
    let (_d, v) = build(&c);
    for (path, _) in all_files(&v) {
        assert!(path.components().count() <= 2, "{path:?}");
        let name = path.file_stem().unwrap().to_string_lossy().to_string();
        if path.starts_with(".obsidian") {
            continue;
        }
        assert!(name.chars().count() <= MAX_FILE, "{name}");
        assert!(name.chars().all(|ch| ch.is_alphanumeric() || " ._@-".contains(ch)), "{name}");
        assert!(!name.starts_with('.'));
    }
    assert_eq!(sanitize_file("../../etc/passwd"), "etc passwd");
    assert_eq!(sanitize_file("a/b\\c:d*e?f\"g<h>i|j[[k]]"), "a b c d e f g h i j k");
    assert_eq!(sanitize_file(""), "unnamed");
    assert_eq!(sanitize_file("..."), "unnamed");
    assert_eq!(sanitize_file(&"א".repeat(200)).chars().count(), 80);
}

#[test]
fn notes_escaped_and_person_note_shape() {
    let c = setup();
    let (_d, v) = build(&c);
    let p = fs::read_to_string(v.join("People/נועה.md")).unwrap();
    assert!(p.starts_with("---\ntype: person\nemail: \"noa@x.com\"\nname: \"נועה\"\ncurrent_area: \"אתר צפון\"\nbaseline_n: 0\n"));
    assert!(p.contains("## הקשר מהמפעיל\n\n> כותבת ארוך \\[\\[link\\]\\]"));
    assert!(p.contains("## בסיס כתיבה\n\nאין עדיין בסיס"));
    assert!(p.contains("## מיילים אחרונים"));
    assert!(p.contains("[[Flags/"));
    assert!(p.contains("אזור נוכחי: [[Areas/אתר צפון]]"));
}

#[test]
fn area_level_uses_window_and_profile_fallback() {
    let c = setup();
    let (_d, v) = build(&c);
    let a = fs::read_to_string(v.join("Areas/אתר צפון.md")).unwrap();
    // evil (threat 7, 1 h ago, no area hit -> profile area a1) is in the window; m1/m2 are 29-28 h old
    assert!(a.contains("level: 7\nmails: 1\n"), "{a}");
    assert!(a.contains("[[People/נועה]]"));
}

#[test]
fn rebuild_is_idempotent_and_swaps() {
    let c = setup();
    let d = tempfile::tempdir().unwrap();
    let v = d.path().join("vault");
    rebuild_into(&c, &v).unwrap();
    fs::write(v.join("People/stale.md"), "old").unwrap();
    let first = all_files(&v);
    rebuild_into(&c, &v).unwrap();
    assert!(!v.join("People/stale.md").exists(), "old tree replaced");
    let second = all_files(&v);
    let strip = |f: Vec<(PathBuf, String)>| f.into_iter().map(|(p, s)| (p, s.lines().filter(|l| !l.starts_with("updated:") && !l.starts_with("עודכן:")).collect::<Vec<_>>().join("\n"))).filter(|(p, _)| !p.ends_with("stale.md")).collect::<Vec<_>>();
    assert_eq!(strip(first), strip(second));
    assert!(fs::symlink_metadata(&v).unwrap().file_type().is_symlink(), "vault is a symlink to a generation");
    let gens = |dir: &Path| {
        let mut g: Vec<String> = fs::read_dir(dir).unwrap().map(|e| e.unwrap().file_name().to_string_lossy().to_string()).filter(|n| n != "vault").collect();
        g.sort();
        g
    };
    assert_eq!(gens(d.path()).len(), 2, "live + previous generation kept");
    for _ in 0..3 {
        rebuild_into(&c, &v).unwrap();
    }
    let g = gens(d.path());
    assert_eq!(g.len(), 2, "{g:?}");
    assert!(g.iter().all(|n| n.starts_with(GEN_PREFIX)), "no temp links left: {g:?}");
    let live = fs::read_link(&v).unwrap().to_string_lossy().to_string();
    assert!(g.contains(&live));
}

#[test]
fn failing_write_does_not_panic_or_block() {
    let c = setup();
    let d = tempfile::tempdir().unwrap();
    let blocker = d.path().join("file");
    fs::write(&blocker, "x").unwrap();
    let target = blocker.join("vault"); // parent is a file
    assert!(rebuild_into(&c, &target).is_err());
    // broken db: missing tables
    let empty = Connection::open_in_memory().unwrap();
    assert!(rebuild_into(&empty, &d.path().join("v2")).is_err());
    assert!(!d.path().join("v2").exists());
}

#[test]
fn code_block_cannot_be_closed_by_content() {
    let b = code_block("a\n````\n[[x]]");
    assert!(b.starts_with("`````text\n"));
    assert_eq!(outside_code(&b), "");
    assert_eq!(outside_code(&code_block("plain")), "");
}

#[test]
fn duplicate_names_get_unique_files() {
    let c = db();
    person(&c, "a@x");
    person(&c, "b@x");
    c.execute_batch("UPDATE person SET name='Dan'").unwrap();
    let (_d, v) = build(&c);
    assert!(v.join("People/Dan.md").exists());
    assert!(v.join("People/Dan 2.md").exists());
}

#[test]
fn replaces_an_old_real_directory_once() {
    let c = setup();
    let d = tempfile::tempdir().unwrap();
    let v = d.path().join("vault");
    fs::create_dir_all(v.join("People")).unwrap();
    fs::write(v.join("People/old.md"), "x").unwrap();
    rebuild_into(&c, &v).unwrap();
    assert!(fs::symlink_metadata(&v).unwrap().file_type().is_symlink());
    assert!(!v.join("People/old.md").exists());
    assert!(v.join("Index.md").exists());
}

#[test]
fn rebuild_uses_data_dir_and_returns_string_error() {
    let c = rusqlite::Connection::open_in_memory().unwrap();
    assert!(rebuild(&c).is_err()); // no tables: an error string, no panic
}

#[test]
fn nothing_world_writable() {
    use std::os::unix::fs::PermissionsExt;
    let c = setup();
    let (_d, v) = build(&c);
    let root = fs::canonicalize(&v).unwrap();
    let mut stack = vec![root.clone()];
    let mut seen = 0;
    while let Some(p) = stack.pop() {
        let mode = fs::metadata(&p).unwrap().permissions().mode();
        assert_eq!(mode & 0o002, 0, "{p:?} is world-writable ({mode:o})");
        assert_eq!(mode & 0o007, 0, "{p:?} is open to others ({mode:o})");
        seen += 1;
        if p.is_dir() {
            stack.extend(fs::read_dir(&p).unwrap().map(|e| e.unwrap().path()));
        }
    }
    assert!(seen > 5);
}

#[test]
fn unique_names_never_collide() {
    let mut used = HashSet::new();
    let a = unique("Dana".into(), &mut used);
    let b = unique("Dana".into(), &mut used);
    let c = unique("Dana 2".into(), &mut used); // an operator-named "Dana 2" after the suffixed one
    let d = unique("dana".into(), &mut used);
    let all = [a, b, c, d];
    let set: HashSet<String> = all.iter().map(|s| s.to_lowercase()).collect();
    assert_eq!(set.len(), 4, "{all:?}");
    let long = "א".repeat(MAX_FILE);
    let mut used = HashSet::new();
    let names: Vec<String> = (0..1001).map(|_| unique(long.clone(), &mut used)).collect();
    assert!(names.iter().all(|n| n.chars().count() <= MAX_FILE));
    assert_eq!(names.iter().map(|n| n.to_lowercase()).collect::<HashSet<_>>().len(), 1001);
}

#[test]
fn same_minute_flags_get_separate_notes() {
    let c = setup();
    let now = Local::now();
    let at = (now - Duration::minutes(5)).fixed_offset().to_rfc3339();
    for id in ["f1", "f2", "f3"] {
        mail(&c, id, "noa@x.com", &at, &feats(), 7);
        c.execute("INSERT INTO important_trigger(mail_gmail_id,type,score,reason_he) VALUES (?1,'distress',7,'r')", [id]).unwrap();
    }
    // two with an unparseable date share the fallback stamp
    for id in ["g1", "g2"] {
        mail(&c, id, "noa@x.com", "not a date", &feats(), 7);
        c.execute("INSERT INTO important_trigger(mail_gmail_id,type,score,reason_he) VALUES (?1,'distress',7,'r')", [id]).unwrap();
    }
    let (_d, v) = build(&c);
    assert_eq!(fs::read_dir(v.join("Flags")).unwrap().count(), 1 + 3 + 2);
}

#[test]
fn obsidian_settings_carried_but_never_plugins() {
    let c = setup();
    let d = tempfile::tempdir().unwrap();
    let v = d.path().join("vault");
    rebuild_into(&c, &v).unwrap();
    fs::write(v.join(".obsidian/workspace.json"), "{\"w\":1}").unwrap();
    fs::write(v.join(".obsidian/community-plugins.json"), "[\"evil\"]").unwrap();
    fs::create_dir_all(v.join(".obsidian/plugins/evil")).unwrap();
    fs::write(v.join(".obsidian/plugins/evil/main.js"), "x").unwrap();
    std::os::unix::fs::symlink("/etc/passwd", v.join(".obsidian/link.json")).unwrap();
    rebuild_into(&c, &v).unwrap();
    assert_eq!(fs::read_to_string(v.join(".obsidian/workspace.json")).unwrap(), "{\"w\":1}");
    assert_eq!(fs::read_to_string(v.join(".obsidian/community-plugins.json")).unwrap(), "[]");
    assert!(!v.join(".obsidian/plugins").exists());
    assert!(fs::symlink_metadata(v.join(".obsidian/link.json")).is_err(), "symlinks are not carried");
}
