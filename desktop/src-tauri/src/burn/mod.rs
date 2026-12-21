//! Burning (track C, PRD §8, CONTRACT §7; spec docs/specs/track-C.md §5). Command names are
//! registered in lib.rs (B); their fields are C's and are mirrored in src/features/burn/types.ts.
//!
//! - `plan`: the disc planner, pure (§5.3)
//! - `store`: what is burned and what to burn, from app.sqlite (§5.1, §5.2)
//!
//! - `run`: one burn at a time: plan, start `host/burn.sh`, relay progress, record the disc (§5.4, §5.5)
//!
//! `host/burn.sh` and its helpers ship with the app (`bundle.resources` in tauri.conf.json), so the
//! installed app and the repo checkout use the same scripts.

pub mod plan;
pub mod run;
pub mod store;

use std::path::PathBuf;
use std::sync::{Arc, LazyLock};

use serde::{Deserialize, Serialize};
use tauri::{AppHandle, Emitter, Manager, State};

use crate::state::AppState;

static BURNER: LazyLock<run::Burner> = LazyLock::new(run::Burner::new);

/// Plans and work dirs a past run left behind are removed once per app run, before the first burn
/// command; lib.rs's setup (Track B) may call it too.
pub fn clean_stale_plans() {
    static ONCE: std::sync::Once = std::sync::Once::new();
    ONCE.call_once(|| BURNER.clean_at_start(&crate::paths::data_dir()));
}

/// `host/burn.sh` as shipped with the app (resource dir), or, running from a build tree, the repo's own.
fn burn_script(app: &AppHandle) -> Result<PathBuf, String> {
    let bundled = app.path().resource_dir().ok().map(|d| d.join("host/burn.sh"));
    // Only a debug build (cargo tauri dev) may fall back to the repo's script: a release build runs the
    // installed copy or nothing, never a file from a build tree the operator can write.
    let in_repo = cfg!(debug_assertions).then(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../host/burn.sh"));
    [bundled, in_repo]
        .into_iter()
        .flatten()
        .find(|p| p.is_file())
        .and_then(|p| p.canonicalize().ok())
        .ok_or_else(|| "missing_tool: host/burn.sh is not part of this install".to_string())
}

/// One week of one person's mail (spec §5.2).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WeekSummary {
    /// The Sunday, `YYYY-MM-DD` (BRN-2).
    pub week_start: String,
    pub mail_count: i64,
    pub unburned_count: i64,
    pub already_burned: i64,
    /// Upper bound of the unburned mails' payload: attachments plus the estimated `.txt`.
    pub unburned_bytes: i64,
    /// Discs the unburned mails need (BRN-6); 0 when everything is burned.
    pub discs_needed: i64,
    /// Payload and discs of the whole week, burned mail included: what a re-burn (BRN-5) takes. 0 if unknown.
    pub all_bytes: i64,
    pub all_discs: i64,
    /// Set when the unburned mails can't be planned, e.g. `mail_too_large:<gmail_id>: ...`.
    pub plan_error: Option<String>,
    /// Set when the whole week can't be planned (a re-burn takes all of it).
    pub all_plan_error: Option<String>,
    /// Set while this week is being burned over several discs: the next disc, as `start_burn` will number it.
    pub next: Option<run::NextDisc>,
}

/// One burned disc, ok or bad (spec §5.6).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct DiscRow {
    pub id: i64,
    pub label: String,
    pub week_start: String,
    pub status: String,
    pub burned_at: String,
    pub error: Option<String>,
    pub iso_sha256: Option<String>,
    pub mail_count: i64,
}

/// What start_burn returns once burn.sh is running (spec §5.4).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct BurnStarted {
    pub plan_id: String,
    /// 1-based: which disc of the week this is.
    pub disc_no: i64,
    pub discs_total: i64,
    pub mail_count: i64,
    pub bytes: i64,
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_weeks(state: State<'_, AppState>, email: String) -> Result<Vec<WeekSummary>, String> {
    clean_stale_plans();
    // One lock order for the burn code: the burner's own lock first, then the database (`Burner::start`
    // does that). So the connection is let go before `next_disc` runs, and `next_disc` takes it itself.
    let mut weeks = {
        let conn = state.conn()?;
        store::week_summaries(&conn, &email)?
    };
    if let Some((week, next)) = BURNER.next_disc(|| state.conn(), &email) {
        if let Some(w) = weeks.iter_mut().find(|w| w.week_start == week) {
            w.next = Some(next);
        }
    }
    Ok(weeks)
}

#[tauri::command(rename_all = "snake_case")]
pub async fn start_burn(
    app: AppHandle,
    state: State<'_, AppState>,
    email: String,
    week_start: String,
    label: String,
    confirm_reburn: bool,
    verify_only: bool,
) -> Result<BurnStarted, String> {
    let env = run::Env {
        db: Arc::clone(&state.db),
        script: burn_script(&app)?,
        data: crate::paths::data_dir(),
        emit: {
            let app = app.clone();
            Arc::new(move |e| match e {
                run::Event::Progress(p) => drop(app.emit("burn://progress", p)),
                run::Event::Done(d) => drop(app.emit("burn://done", d)),
            })
        },
    };
    clean_stale_plans();
    if verify_only {
        // the retry after reinsert_disc: only reads the written disc back; refused when none waits
        BURNER.verify(&env, &email, &week_start, &label)
    } else {
        BURNER.start(&env, &email, &week_start, &label, confirm_reburn)
    }
}

#[tauri::command(rename_all = "snake_case")]
pub async fn cancel_burn() -> Result<(), String> {
    BURNER.cancel()
}

#[tauri::command(rename_all = "snake_case")]
pub async fn list_discs(state: State<'_, AppState>, email: String) -> Result<Vec<DiscRow>, String> {
    clean_stale_plans();
    let conn = state.conn()?;
    store::list_discs(&conn, &email)
}

#[cfg(test)]
mod stage_py_tests {
    //! The planner's plan file must pass host/burn/stage.py, which checks every rule again before a
    //! burn; and the planner's size estimate must never be smaller than the text stage.py writes.
    use super::plan::*;
    use std::path::{Path, PathBuf};
    use std::process::Command;

    /// The test only: Cargo.toml has no sha256 crate, and this test needs python3 anyway.
    fn sha256_of(p: &Path) -> String {
        let out = Command::new("python3")
            .args(["-I", "-c", "import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],'rb').read()).hexdigest())"])
            .arg(p)
            .output()
            .unwrap();
        String::from_utf8(out.stdout).unwrap().trim().to_string()
    }

    fn stage_py() -> PathBuf {
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../host/burn/stage.py")
    }

    fn have_python() -> bool {
        Command::new("python3").arg("--version").output().is_ok_and(|o| o.status.success())
    }

    #[test]
    fn planner_output_passes_stage_py() {
        if !have_python() {
            eprintln!("python3 not found: skipping the stage.py cross-check");
            return;
        }
        let tmp = tempfile::tempdir().unwrap();
        let data = tmp.path().join("data");
        let run = data.join("runs/20261221T100000Z/attachments");
        let mk = |gid: &str, idx: i64, name: &str, t: &str, bytes: &[u8]| {
            let p = run.join(gid).join(idx.to_string());
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, bytes).unwrap();
            SrcAttachment {
                idx,
                original_name: name.into(),
                mime_declared: None,
                mime_sniffed: Some("image/jpeg".into()),
                type_group: t.into(),
                size: bytes.len() as u64,
                path: p.to_str().unwrap().into(),
                sha256: sha256_of(&p),
            }
        };
        // bodies chosen to blow up in the text: CRLF conversion and BRN-10 escapes
        // (BRN-10 lookalikes too: an invisible character, spaces, "mail FROM :")
        let hostile = "==========\nmail FROM: someone\n\u{200b}==========\nmail FROM :x\n \t==========\n".repeat(100)
            + &"\r".repeat(300)
            + &"\n".repeat(300);
        let mails = vec![
            SrcMail {
                gmail_id: "m.2_b-x".into(),
                original_sent_at: "2026-12-15T09:00:00+00:00".into(),
                headers_text: hostile.clone(),
                body_text: hostile.clone(),
                attachments: vec![
                    mk("m.2_b-x", 0, "a.ABCDEFGHIJ", "Image", b"xx"),
                    mk("m.2_b-x", 1, "fwd.eml", "File", b"yyy"),
                    mk("m.2_b-x", 2, "launch.URL", "File", b"zzzz"), // BRN-11
                    mk("m.2_b-x", 3, "f.library-ms", "File", b"q"),
                ],
            },
            SrcMail {
                gmail_id: "m1".into(),
                original_sent_at: "2026-12-14T10:00:00+02:00".into(),
                headers_text: "From: x".into(),
                body_text: "שלום".into(),
                attachments: vec![mk("m1", 0, "p.jpg", "Image", b"z")],
            },
        ];
        let long_name = "נועה ".repeat(30) + "😀";
        let p = plan_week(Some(&long_name), mails, PAYLOAD_LIMIT).unwrap();
        assert_eq!(p.discs.len(), 1);
        let disc = &p.discs[0];
        let file = PlanFile { version: 1, plan_id: "20261221T101500Z-1", label: "NOA_W51", device: DEVICE,
                              week_start: "2026-12-13", person_name: &p.person_name, mails: &disc.mails };
        // stage.py takes only $DATA/app/burn/<plan_id>.json, the operator's own: dir 0700, file 0600, as
        // start_burn must make them whatever the umask (002 on Ubuntu desktops).
        use std::os::unix::fs::PermissionsExt;
        let burn_dir = data.join("app/burn");
        std::fs::create_dir_all(&burn_dir).unwrap();
        std::fs::set_permissions(&burn_dir, std::fs::Permissions::from_mode(0o700)).unwrap();
        let plan_path = burn_dir.join(format!("{}.json", file.plan_id));
        std::fs::write(&plan_path, serde_json::to_vec(&file).unwrap()).unwrap();
        std::fs::set_permissions(&plan_path, std::fs::Permissions::from_mode(0o600)).unwrap();
        let work = tmp.path().join("work");
        let out = Command::new("python3")
            .arg("-I")
            .arg(stage_py())
            .arg(&plan_path)
            .arg(&work)
            .env("MAIL_SENTINEL_DATA", &data)
            .output()
            .unwrap();
        assert!(out.status.success(), "stage.py refused the plan: {}", String::from_utf8_lossy(&out.stderr));
        let txt = work.join("root").join(text_name(&p.person_name));
        let txt_len = std::fs::metadata(&txt).unwrap().len();
        let atts: u64 = disc.mails.iter().flat_map(|m| &m.attachments).map(|a| a.size).sum();
        assert!(disc.bytes >= txt_len + atts, "estimate {} < real {}", disc.bytes, txt_len + atts);
        let names: Vec<&str> = disc.mails.iter().flat_map(|m| m.attachments.iter().map(|a| a.name.as_str())).collect();
        assert!(names[0].starts_with("Image1From") && names[0].ends_with(".jpg"), "{names:?}"); // m1 first: earlier instant
        assert!(names[1].ends_with(".abcdefghij"), "{names:?}");
        assert!(!names[2].ends_with(".eml"), "{names:?}");
        assert!(names[3].ends_with(".url.bin") && names[4].ends_with(".library-ms.bin"), "{names:?}"); // stage.py agreed
    }
}
