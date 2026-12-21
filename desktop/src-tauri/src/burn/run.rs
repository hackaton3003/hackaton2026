//! Running `host/burn.sh` (spec docs/specs/track-C.md §5.4, §5.5; CONTRACT §7).
//!
//! `Burner` is the one burn at a time (one burner): it plans a disc, writes the plan file, starts
//! `burn.sh` in its own process group with a clean environment, relays its PROGRESS lines, records the
//! disc when RESULT arrives, and cancels by SIGTERM to the group. Nothing here touches Tauri, so it is
//! tested with a stand-in script; `mod.rs` hands it the app's database and an event emitter.
//!
//! Mails count as burned only on an `ok` disc, i.e. after `burn.sh` verified the read-back (BRN-8). Every
//! other end is recorded as a `bad` disc with its reason, so the history shows every attempt (Q7), except
//! Lock order, for every function here and in mod.rs: the burner's `inner` first, then the database
//! (`start` reads the database while it holds `inner`). Nothing may take `inner` while it holds the
//! connection; `next_disc` therefore asks for the connection itself, after letting `inner` go.
//!
//! `reinsert_disc`: the disc was written but could not be read yet. That is not a bad disc, so no row is
//! written and the next `start_burn` for the same person, week and label runs `burn.sh` on the same plan
//! file, which then only verifies (host/burn.sh).

use std::collections::HashSet;
use std::io::{BufRead, BufReader};
use std::os::unix::fs::{DirBuilderExt, OpenOptionsExt, PermissionsExt};
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicU32, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::{Duration, Instant};

use chrono::{Datelike, NaiveDate, Utc, Weekday};
use regex::Regex;
use rusqlite::Connection;
use serde::Serialize;

use super::plan::{check_label, plan_week, PlanFile, DEVICE, PAYLOAD_LIMIT};
use super::{store, BurnStarted};

/// A whole-week session (disc numbering, a re-burn over several discs) is forgotten after this long.
const SESSION_TTL: Duration = Duration::from_secs(60 * 60);
const PHASES: [&str; 4] = ["staging", "iso", "burn", "verify"];

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ProgressEvent {
    /// The plan this event belongs to (CONTRACT §7): `BurnStarted.plan_id`.
    pub plan_id: String,
    pub phase: String,
    pub percent: u8,
}

#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct DoneEvent {
    pub plan_id: String,
    pub ok: bool,
    pub disc_id: Option<i64>,
    pub error: Option<String>,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    Progress(ProgressEvent),
    Done(DoneEvent),
}

/// What `burn.sh` printed (CONTRACT §7).
#[derive(Debug, Clone, PartialEq)]
pub enum Line {
    Progress(String, u8),
    Ok(String),
    Bad(String),
    Other,
}

/// Parses one stdout line. Anything that doesn't match exactly is `Other`: burn.sh's output is not
/// trusted blindly (it can carry xorriso text), only the strict forms count.
pub fn parse_line(line: &str) -> Line {
    let line = line.trim_end_matches(['\r', '\n']);
    let parts: Vec<&str> = line.split(' ').collect();
    match parts.as_slice() {
        ["PROGRESS", phase, pct] if PHASES.contains(phase) => match pct.parse::<u16>() {
            Ok(p) => Line::Progress((*phase).to_string(), p.min(100) as u8),
            Err(_) => Line::Other,
        },
        ["RESULT", "ok", sha] if sha.len() == 64 && sha.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f')) => {
            Line::Ok((*sha).to_string())
        }
        ["RESULT", "bad", reason]
            if (1..=40).contains(&reason.len()) && reason.bytes().all(|b| b.is_ascii_lowercase() || b == b'_') =>
        {
            Line::Bad((*reason).to_string())
        }
        _ => Line::Other,
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Outcome {
    /// Burned and read back identical: the ISO's sha256.
    Ok(String),
    /// Not burned or not verified: the reason from `burn.sh`, or `no_result`.
    Bad(String),
}

/// Starts `burn.sh` for one plan file: its own process group (cancel = SIGTERM to the group), a clean
/// environment (security review: an inherited PATH, BURN_ISO_ONLY or PYTHON* must never reach it), the
/// plan path as the only argument.
pub fn spawn(script: &Path, plan: &Path, data: &Path) -> std::io::Result<Child> {
    let home = std::env::var_os("HOME").unwrap_or_else(|| "/".into());
    Command::new("/bin/bash")
        .arg(script)
        .arg(plan)
        .env_clear()
        .env("PATH", "/usr/bin:/bin")
        .env("LC_ALL", "C.UTF-8")
        .env("HOME", home)
        .env("MAIL_SENTINEL_DATA", data)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .current_dir("/")
        .process_group(0)
        .spawn()
}

/// Reads the child's stdout to the end, relaying progress, and returns how it ended. Only a
/// `RESULT ok <sha>` followed by exit status 0 is a success; a missing RESULT is `no_result`.
/// `reap` collects the exit status. From the moment a child is reaped its process group id may be
/// reused, so whoever reaps must also stop `cancel` from signalling it, in one step (see `reap_clearing`).
pub fn pump(
    mut child: Child,
    mut on_progress: impl FnMut(&str, u8),
    reap: impl FnOnce(&mut Child) -> std::io::Result<std::process::ExitStatus>,
) -> Outcome {
    if let Some(err) = child.stderr.take() {
        // Tool output (xorriso, growisofs) goes to the log only; it can hold file names.
        std::thread::spawn(move || {
            let mut r = BufReader::new(err);
            let mut buf = Vec::new();
            while matches!(r.read_until(b'\n', &mut buf), Ok(n) if n > 0) {
                log::debug!("burn.sh: {:?}", String::from_utf8_lossy(&buf).trim_end());
                buf.clear();
            }
        });
    }
    let mut result: Option<Outcome> = None;
    if let Some(out) = child.stdout.take() {
        let mut r = BufReader::new(out);
        let mut buf = Vec::new();
        while matches!(r.read_until(b'\n', &mut buf), Ok(n) if n > 0) {
            match parse_line(&String::from_utf8_lossy(&buf)) {
                Line::Progress(phase, pct) => on_progress(&phase, pct),
                Line::Ok(sha) if result.is_none() => result = Some(Outcome::Ok(sha)),
                Line::Bad(reason) if result.is_none() => result = Some(Outcome::Bad(reason)),
                _ => {}
            }
            buf.clear();
        }
    }
    let status = reap(&mut child);
    match (result, status) {
        (Some(Outcome::Ok(sha)), Ok(s)) if s.success() => Outcome::Ok(sha),
        (Some(Outcome::Bad(reason)), _) => Outcome::Bad(reason),
        _ => Outcome::Bad("no_result".into()),
    }
}

/// Waits for the child with `try_wait`, and does the reaping and the dropping of the group id under the
/// same lock that `Burner::cancel` signals under: a cancel either signals a group that still exists, or
/// finds no group id at all.
fn reap_clearing(inner: &Mutex<Inner>, child: &mut Child) -> std::io::Result<std::process::ExitStatus> {
    loop {
        {
            let mut guard = lock(inner);
            let status = child.try_wait();
            if !matches!(status, Ok(None)) {
                if let Some(r) = guard.running.as_mut() {
                    r.pgid = None; // still "running" (start answers busy) while the result is recorded
                }
                return status.map(|s| s.expect("checked: not None"));
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(20));
    }
}

/// SIGTERM to burn.sh's process group (growisofs and the rest die with it). `/usr/bin/kill` instead of
/// a libc call keeps Cargo.toml (Track B's) as it is.
pub fn kill_group(pgid: u32) -> bool {
    Command::new("/usr/bin/kill")
        .args(["-TERM", "--"])
        .arg(format!("-{pgid}"))
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .map(|s| s.success())
        .unwrap_or(false)
}

/// Where the burn plans live: `$DATA/app/burn`, the operator's own (0700). `$DATA/app` is group-writable
/// for the service user, so burn.sh and stage.py refuse a plan dir or plan that anyone else could write.
pub fn burn_dir(data: &Path) -> std::io::Result<PathBuf> {
    use std::os::unix::fs::MetadataExt;
    let app = data.join("app");
    let dir = app.join("burn");
    std::fs::DirBuilder::new().recursive(true).mode(0o700).create(&dir)?;
    // The service user can write $DATA/app: neither it nor the burn dir may be a symlink it planted,
    // and both must be ours, before a plan (mail headers and bodies) is written there.
    let me = std::fs::metadata("/proc/self")?.uid(); // owned by this process's user
    for d in [&app, &dir] {
        let m = std::fs::symlink_metadata(d)?;
        if !m.is_dir() || m.uid() != me {
            return Err(std::io::Error::new(
                std::io::ErrorKind::PermissionDenied,
                format!("{} is not a directory of ours", d.display()),
            ));
        }
    }
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o700))?; // whatever the umask was
    Ok(dir)
}

/// Writes the plan, 0600, failing if it exists.
fn write_plan(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    let mut f = std::fs::OpenOptions::new().write(true).create_new(true).mode(0o600).open(path)?;
    f.write_all(bytes)
}

/// Is a `burn.sh` still running on this plan? An app that crashed leaves its burn.sh running (it has its
/// own process group), and that burn.sh is still writing a disc from this plan and work dir. burn.sh holds
/// an flock on `<plan_id>.lock` next to the plan for as long as it (or a tool it started) runs, so the
/// answer is whether that lock is taken: nothing to guess from `/proc`, nothing another process, user or
/// path spelling can fake. No lock file, or one nobody holds, is "not in use".
pub fn plan_in_use(plan: &Path) -> bool {
    use std::os::fd::AsRawFd;
    let Ok(f) = std::fs::File::open(plan.with_extension("lock")) else { return false };
    // SAFETY: flock on a descriptor this function owns; a shared try-lock fails only while someone holds it exclusively.
    let got = unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_SH | libc::LOCK_NB) };
    got == -1 && std::io::Error::last_os_error().kind() == std::io::ErrorKind::WouldBlock
}

/// A plan of this folder that some burn.sh is still running.
pub fn running_plan(dir: &Path) -> Option<PathBuf> {
    let re = Regex::new(r"^[0-9]{8}T[0-9]{6}Z-[0-9]{1,6}\.json$").expect("static pattern");
    std::fs::read_dir(dir)
        .ok()?
        .flatten()
        .filter(|e| re.is_match(&e.file_name().to_string_lossy()))
        .map(|e| e.path())
        .find(|p| plan_in_use(p))
}

/// Removes plan files and work dirs a past run left behind (an app restart, a cancelled retry), except
/// the pair named by `keep` and any pair a burn.sh is still running on. Only names of the plan-id
/// form, never anything else in the folder.
pub fn clean_stale(dir: &Path, keep: Option<&Path>) {
    let re = Regex::new(r"^[0-9]{8}T[0-9]{6}Z-[0-9]{1,6}\.(json|d|lock)$").expect("static pattern");
    let keep_stem = keep.and_then(|p| p.file_stem()).map(|s| s.to_string_lossy().into_owned());
    let Ok(entries) = std::fs::read_dir(dir) else { return };
    for e in entries.flatten() {
        let name = e.file_name().to_string_lossy().into_owned();
        if !re.is_match(&name) || keep_stem.as_deref().is_some_and(|k| name.starts_with(&format!("{k}."))) {
            continue;
        }
        let stem = name.split('.').next().unwrap_or_default();
        if plan_in_use(&dir.join(format!("{stem}.json"))) {
            continue;
        }
        let p = e.path();
        match std::fs::symlink_metadata(&p) {
            Ok(m) if m.is_dir() => drop(std::fs::remove_dir_all(&p)),
            Ok(_) => drop(std::fs::remove_file(&p)),
            Err(_) => {}
        }
    }
}

/// Removes one plan file and its work dir.
fn remove_plan(plan: &Path) {
    drop(std::fs::remove_file(plan));
    if let Some(stem) = plan.file_stem() {
        drop(std::fs::remove_dir_all(plan.with_file_name(format!("{}.d", stem.to_string_lossy()))));
    }
}

static PLAN_COUNTER: AtomicU32 = AtomicU32::new(1);

/// `<UTC YYYYMMDDTHHMMSSZ>-<n>`, the form stage.py requires.
fn new_plan_id() -> String {
    format!("{}-{}", Utc::now().format("%Y%m%dT%H%M%SZ"), PLAN_COUNTER.fetch_add(1, Ordering::Relaxed) % 1_000_000)
}

/// A whole-week session: numbers the discs of a week and carries a whole-week re-burn across discs.
#[derive(Clone)]
struct Session {
    email: String,
    week_start: String,
    /// The highest disc id when the session began; discs after it belong to it.
    since: i64,
    reburn: bool,
    at: Instant,
}

/// A disc that was burned but not yet read back (`reinsert_disc`), waiting for the operator.
struct Pending {
    email: String,
    week_start: String,
    label: String,
    plan: PathBuf,
    mail_ids: Vec<String>,
    started: BurnStarted,
}

struct Running {
    /// `None` once burn.sh has been reaped: the id may be reused then, so cancel must not signal it.
    pgid: Option<u32>,
}

#[derive(Default)]
struct Inner {
    running: Option<Running>,
    pending: Option<Pending>,
    session: Option<Session>,
}

/// What `Burner` needs from the app.
#[derive(Clone)]
pub struct Env {
    pub db: Arc<Mutex<Connection>>,
    /// `host/burn.sh`, shipped with the app.
    pub script: PathBuf,
    pub data: PathBuf,
    pub emit: Arc<dyn Fn(Event) + Send + Sync>,
}

#[derive(Default)]
pub struct Burner {
    inner: Arc<Mutex<Inner>>,
}

fn lock(inner: &Mutex<Inner>) -> MutexGuard<'_, Inner> {
    inner.lock().unwrap_or_else(std::sync::PoisonError::into_inner)
}

fn db(env: &Env) -> Result<MutexGuard<'_, Connection>, String> {
    env.db.lock().map_err(|_| "database lock poisoned".to_string())
}

/// The session of this person's week, if one is going on and has not expired.
fn live_session(inner: &Inner, email: &str, week_start: &str) -> Option<Session> {
    inner
        .session
        .clone()
        .filter(|s| s.email == email && s.week_start == week_start && s.at.elapsed() < SESSION_TTL)
}

/// What the next disc of a week is, from the database and the week's session (BRN-4/5/6).
struct Prepared {
    plan: super::plan::WeekPlan,
    since: i64,
    reburn: bool,
    /// Ok discs of this session so far: the next disc is `ok_before + 1`.
    ok_before: i64,
}

fn prepare(
    conn: &Connection,
    session: Option<&Session>,
    email: &str,
    week_start: &str,
    confirm_reburn: bool,
) -> Result<Prepared, String> {
    let name = match store::person_name(conn, email).map_err(|e| e.to_string())? {
        None => return Err("unknown_person".into()),
        Some(name) => name,
    };
    let all = store::load_mails(conn, email, Some(week_start))?;
    // The week's session: disc numbering, and a whole-week re-burn across discs.
    let done: Option<HashSet<String>> = match session {
        Some(s) if s.reburn => Some(store::burned_since(conn, email, week_start, s.since)?),
        _ => None,
    };
    let mails = match store::choose(all, confirm_reburn, done.as_ref()) {
        store::Choice::Empty => return Err("unknown_week: no mail in this week".into()),
        store::Choice::NeedsConfirm(n) => return Err(format!("reburn_needs_confirm:{n}")),
        store::Choice::Mails(m) => m,
    };
    // A re-burn is going on when this call continues one, or starts one (BRN-5).
    let continuing = done.as_ref().is_some_and(|d| mails.iter().any(|m| !d.contains(&m.gmail_id)))
        && session.is_some_and(|s| s.reburn);
    let (since, reburn) = match session {
        Some(s) if continuing || (!confirm_reburn && !s.reburn) => (s.since, s.reburn),
        _ => (store::max_disc_id(conn)?, confirm_reburn),
    };
    let plan = plan_week(name.as_deref(), mails, PAYLOAD_LIMIT).map_err(|e| e.to_string())?;
    let ok_before = store::ok_discs_since(conn, email, week_start, since)?;
    Ok(Prepared { plan, since, reburn, ok_before })
}

/// The next disc of a week that is being burned over several discs: the numbering and size the form
/// shows before the operator starts it (the same ones `start_burn` will answer).
#[derive(Debug, Clone, PartialEq, Serialize, serde::Deserialize)]
pub struct NextDisc {
    pub disc_no: i64,
    pub discs_total: i64,
    pub mail_count: i64,
    pub bytes: i64,
}

impl Burner {
    pub fn new() -> Self {
        Self::default()
    }

    /// App start: removes the plans and work dirs of earlier runs. Nothing runs or waits for a retry yet,
    /// but this is checked, so a late call can't delete a live burn's files.
    pub fn clean_at_start(&self, data: &Path) {
        let inner = lock(&self.inner);
        if inner.running.is_none() && inner.pending.is_none() {
            if let Ok(dir) = burn_dir(data) {
                clean_stale(&dir, None);
            }
        }
    }

    /// The week of this person that is being burned over several discs, and what its next disc is.
    /// None when no such session is going on (it ended, expired, or the week is done).
    ///
    /// LOCK ORDER (one for the whole module): `inner` first, then the database. `start` holds `inner` while
    /// it reads the database, so a caller must never hold the connection while it takes `inner`. This reads
    /// the session under `inner`, lets go of it, and only then asks `db` for the connection: pass a closure
    /// that locks it (`|| state.conn()`), not a guard you already hold.
    pub fn next_disc<'a>(
        &self,
        db: impl FnOnce() -> Result<MutexGuard<'a, Connection>, String>,
        email: &str,
    ) -> Option<(String, NextDisc)> {
        let session = {
            let inner = lock(&self.inner);
            inner.session.clone().filter(|s| s.email == email && s.at.elapsed() < SESSION_TTL)?
        }; // `inner` is released here
        let conn = db().ok()?;
        let p = prepare(&conn, Some(&session), email, &session.week_start, false).ok()?;
        let disc = p.plan.discs.first()?;
        Some((
            session.week_start,
            NextDisc {
                disc_no: p.ok_before + 1,
                discs_total: p.ok_before + p.plan.discs.len() as i64,
                mail_count: disc.mails.len() as i64,
                bytes: i64::try_from(disc.bytes).unwrap_or(i64::MAX),
            },
        ))
    }

    /// The retry after `reinsert_disc`: runs the kept plan again, which only reads the written disc back.
    /// Refused (`nothing_pending`) when no such disc waits, or it is another person, week or label's.
    pub fn verify(&self, env: &Env, email: &str, week_start: &str, label: &str) -> Result<BurnStarted, String> {
        check_label(label).map_err(|e| e.to_string())?;
        let mut inner = lock(&self.inner);
        if inner.running.is_some() {
            return Err("busy: another burn is running".into());
        }
        let waits = inner
            .pending
            .as_ref()
            .is_some_and(|p| p.email == email && p.week_start == week_start && p.label == label && p.plan.is_file());
        if !waits {
            return Err("nothing_pending: no written disc waits to be verified".into());
        }
        let p = inner.pending.take().expect("checked just above");
        let (plan, mail_ids, started) = (p.plan.clone(), p.mail_ids.clone(), p.started.clone());
        self.launch(env, &mut inner, plan, email, week_start, label, mail_ids, started, Some(p))
    }

    /// The operator asked for one disc of this person's week (spec §5.4). Returns as soon as `burn.sh`
    /// runs; progress and the result come as events.
    pub fn start(
        &self,
        env: &Env,
        email: &str,
        week_start: &str,
        label: &str,
        confirm_reburn: bool,
    ) -> Result<BurnStarted, String> {
        check_label(label).map_err(|e| e.to_string())?; // BRN-3
        let week = NaiveDate::parse_from_str(week_start, "%Y-%m-%d")
            .ok()
            .filter(|d| d.weekday() == Weekday::Sun && d.format("%Y-%m-%d").to_string() == week_start)
            .ok_or("bad_week: week_start must be a Sunday, YYYY-MM-DD (BRN-2)")?;
        let _ = week;

        let mut inner = lock(&self.inner);
        if inner.running.is_some() {
            return Err("busy: another burn is running".into());
        }
        let dir = burn_dir(&env.data).map_err(|e| format!("workdir: {e}"))?;
        if running_plan(&dir).is_some() {
            // a burn.sh of an earlier app instance still owns the burner
            return Err("busy: another burn.sh is still running".into());
        }

        // The written disc that waits for its read-back (reinsert_disc) is kept until this start has a plan
        // and is about to run: a start that fails first (a re-burn to confirm, an unknown week) must not
        // cost the operator the disc.
        let waiting = inner.pending.as_ref().map(|p| p.plan.clone());
        clean_stale(&dir, waiting.as_deref());

        let (started, plan_path, mail_ids) = {
            let conn = db(env)?;
            // cloned, not taken: an error below must not lose the session (disc numbering, a confirmed re-burn)
            let session = live_session(&inner, email, week_start);
            let Prepared { plan, since, reburn, ok_before } =
                prepare(&conn, session.as_ref(), email, week_start, confirm_reburn)?;
            let disc = &plan.discs[0];
            let started = BurnStarted {
                plan_id: new_plan_id(),
                disc_no: ok_before + 1,
                discs_total: ok_before + plan.discs.len() as i64,
                mail_count: disc.mails.len() as i64,
                bytes: i64::try_from(disc.bytes).unwrap_or(i64::MAX),
            };
            let file = PlanFile {
                version: 1,
                plan_id: &started.plan_id,
                label,
                device: DEVICE,
                week_start,
                person_name: &plan.person_name,
                mails: &disc.mails,
            };
            let path = dir.join(format!("{}.json", started.plan_id));
            let bytes = serde_json::to_vec(&file).map_err(|e| e.to_string())?;
            write_plan(&path, &bytes).map_err(|e| format!("workdir: {e}"))?;
            let mail_ids = disc.mails.iter().map(|m| m.gmail_id.clone()).collect::<Vec<_>>();
            inner.session = Some(Session { email: email.into(), week_start: week_start.into(), since, reburn, at: Instant::now() });
            (started, path, mail_ids)
        };
        // A normal start burns a new disc: the waiting disc is let go, and only `verify` ever reads it back.
        if let Some(p) = inner.pending.take() {
            remove_plan(&p.plan);
        }
        self.launch(env, &mut inner, plan_path, email, week_start, label, mail_ids, started, None)
    }

    #[allow(clippy::too_many_arguments)]
    fn launch(
        &self,
        env: &Env,
        inner: &mut Inner,
        plan: PathBuf,
        email: &str,
        week_start: &str,
        label: &str,
        mail_ids: Vec<String>,
        started: BurnStarted,
        _was_pending: Option<Pending>,
    ) -> Result<BurnStarted, String> {
        let child = match spawn(&env.script, &plan, &env.data) {
            Ok(c) => c,
            Err(e) => {
                remove_plan(&plan);
                return Err(format!("missing_tool: can't start burn.sh: {e}"));
            }
        };
        inner.running = Some(Running { pgid: Some(child.id()) });

        let (env, shared) = (env.clone(), Arc::clone(&self.inner));
        let (email, week_start, label) = (email.to_string(), week_start.to_string(), label.to_string());
        let started_for_pending = started.clone();
        let plan_id = started.plan_id.clone();
        std::thread::spawn(move || {
            let emit = Arc::clone(&env.emit);
            let outcome = pump(
                child,
                |phase, pct| {
                    emit(Event::Progress(ProgressEvent {
                        plan_id: plan_id.clone(),
                        phase: phase.to_string(),
                        percent: pct,
                    }));
                },
                |c| reap_clearing(&shared, c),
            );
            let reinsert = outcome == Outcome::Bad("reinsert_disc".into());
            // Record first (BRN-8), then free the burner, then tell the UI: a retry that the UI starts
            // from the done event must find the burner free.
            let (disc_id, error) = if reinsert {
                (None, Some("reinsert_disc".to_string()))
            } else {
                let result = match &outcome {
                    Outcome::Ok(sha) => Ok(sha.as_str()),
                    Outcome::Bad(reason) => Err(reason.as_str()),
                };
                let recorded = env
                    .db
                    .lock()
                    .map_err(|_| "database lock poisoned".to_string())
                    .and_then(|mut conn| store::record_disc(&mut conn, &email, &week_start, &label, &mail_ids, result));
                match (&outcome, recorded) {
                    (Outcome::Ok(_), Ok(id)) => (Some(id), None),
                    (Outcome::Ok(_), Err(e)) => {
                        log::error!("burn: the disc is ok but recording it failed: {e}");
                        (None, Some("record_failed".to_string()))
                    }
                    (Outcome::Bad(reason), Ok(id)) => (Some(id), Some(reason.clone())),
                    (Outcome::Bad(reason), Err(e)) => {
                        log::error!("burn: recording the bad disc failed: {e}");
                        (None, Some(reason.clone()))
                    }
                }
            };
            {
                let mut inner = lock(&shared);
                inner.running = None;
                if reinsert {
                    inner.pending = Some(Pending {
                        email: email.clone(),
                        week_start: week_start.clone(),
                        label: label.clone(),
                        plan: plan.clone(),
                        mail_ids: mail_ids.clone(),
                        started: started_for_pending,
                    });
                } else {
                    remove_plan(&plan);
                }
            }
            emit(Event::Done(DoneEvent {
                plan_id,
                ok: matches!(outcome, Outcome::Ok(_)) && error.is_none(),
                disc_id,
                error,
            }));
        });
        Ok(started)
    }

    /// SIGTERM to the running burn's process group; `burn.sh` answers `RESULT bad cancelled`. With nothing
    /// running, it lets go of a written disc that waits for its read-back (the operator closed that
    /// notice): its plan is deleted and `verify` has nothing to run. Neither is an error.
    pub fn cancel(&self) -> Result<(), String> {
        // Signal under the lock, so the group can't be reaped (and its id reused) in between.
        let mut inner = lock(&self.inner);
        if inner.running.is_none() {
            if let Some(p) = inner.pending.take() {
                remove_plan(&p.plan);
            }
        }
        if let Some(pgid) = inner.running.as_ref().and_then(|r| r.pgid) {
            if !kill_group(pgid) {
                return Err("cancel_failed: could not signal burn.sh".into());
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::burn::store::tests::{add_mail, db as test_db};
    use std::sync::mpsc;

    fn sha(c: char) -> String {
        c.to_string().repeat(64)
    }

    #[test]
    fn parse_line_accepts_only_the_exact_forms() {
        assert_eq!(parse_line("PROGRESS burn 55\n"), Line::Progress("burn".into(), 55));
        assert_eq!(parse_line("PROGRESS verify 100"), Line::Progress("verify".into(), 100));
        assert_eq!(parse_line("PROGRESS iso 250"), Line::Progress("iso".into(), 100));
        assert_eq!(parse_line(&format!("RESULT ok {}", sha('a'))), Line::Ok(sha('a')));
        assert_eq!(parse_line("RESULT bad no_blank_disc"), Line::Bad("no_blank_disc".into()));
        for junk in [
            "PROGRESS other 5", "PROGRESS burn x", "PROGRESS burn -1", "PROGRESS  burn 5", "progress burn 5",
            "RESULT ok abc", "RESULT ok AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            "RESULT bad", "RESULT bad two words", "RESULT bad Bad", "RESULT bad x\u{202e}y", "RESULT maybe x", "",
            "xorriso : UPDATE : 50.00% done",
        ] {
            assert_eq!(parse_line(junk), Line::Other, "{junk:?}");
        }
    }

    /// A stand-in burn.sh that holds the plan's flock, as the real one does, for 30 s (exec: no child keeps the lock after a kill).
    fn locking_script(dir: &Path, plan: &Path) -> PathBuf {
        let lock = plan.with_extension("lock");
        script(dir, &format!("exec 9>>'{}'; flock 9; exec sleep 30", lock.display()))
    }

    fn script(dir: &Path, body: &str) -> PathBuf {
        let p = dir.join("burn.sh");
        std::fs::write(&p, format!("#!/bin/bash\n{body}\n")).unwrap();
        p
    }

    fn run(body: &str) -> (Outcome, Vec<(String, u8)>) {
        let tmp = tempfile::tempdir().unwrap();
        let s = script(tmp.path(), body);
        let child = spawn(&s, Path::new("/nonexistent/plan.json"), tmp.path()).unwrap();
        let mut seen = vec![];
        let out = pump(child, |p, n| seen.push((p.to_string(), n)), |c| c.wait());
        (out, seen)
    }

    #[test]
    fn pump_relays_progress_and_takes_the_result() {
        let (out, seen) = run(&format!(
            "echo PROGRESS staging 0; echo noise; echo PROGRESS burn 40; echo 'RESULT ok {}'",
            sha('b')
        ));
        assert_eq!(out, Outcome::Ok(sha('b')));
        assert_eq!(seen, [("staging".to_string(), 0), ("burn".to_string(), 40)]);
    }

    #[test]
    fn pump_outcomes() {
        assert_eq!(run("echo 'RESULT bad burn_failed'; exit 1").0, Outcome::Bad("burn_failed".into()));
        assert_eq!(run("echo 'RESULT bad reinsert_disc'; exit 1").0, Outcome::Bad("reinsert_disc".into()));
        // no RESULT line, or an exit that contradicts it, is never a success
        assert_eq!(run("echo PROGRESS burn 3").0, Outcome::Bad("no_result".into()));
        assert_eq!(run(&format!("echo 'RESULT ok {}'; exit 3", sha('c'))).0, Outcome::Bad("no_result".into()));
        // the first RESULT counts
        assert_eq!(run(&format!("echo 'RESULT bad a'; echo 'RESULT ok {}'", sha('d'))).0, Outcome::Bad("a".into()));
    }

    #[test]
    fn burn_sh_gets_a_clean_environment() {
        let tmp = tempfile::tempdir().unwrap();
        let out = tmp.path().join("env.txt");
        let s = script(tmp.path(), &format!("env > '{}'\necho 'RESULT bad x'", out.display()));
        pump(spawn(&s, Path::new("/p.json"), tmp.path()).unwrap(), |_, _| {}, |c| c.wait());
        let env = std::fs::read_to_string(out).unwrap();
        let keys: HashSet<&str> = env.lines().filter_map(|l| l.split('=').next()).collect();
        // bash adds PWD, SHLVL and _ itself; nothing of the app's environment gets through
        let allowed: HashSet<&str> =
            ["PATH", "LC_ALL", "HOME", "MAIL_SENTINEL_DATA", "PWD", "SHLVL", "_", "OLDPWD"].into();
        assert!(keys.is_subset(&allowed), "unexpected: {:?}", keys.difference(&allowed).collect::<Vec<_>>());
        assert!(env.contains("PATH=/usr/bin:/bin\n"));
        assert!(env.contains(&format!("MAIL_SENTINEL_DATA={}\n", tmp.path().display())));
    }

    #[test]
    fn cancel_signals_the_whole_group() {
        let tmp = tempfile::tempdir().unwrap();
        let s = script(tmp.path(), "trap 'echo \"RESULT bad cancelled\"; exit 1' TERM\nsleep 30 &\nwait");
        let child = spawn(&s, Path::new("/p.json"), tmp.path()).unwrap();
        let pgid = child.id();
        let t = std::thread::spawn(move || pump(child, |_, _| {}, |c| c.wait()));
        std::thread::sleep(Duration::from_millis(300));
        let started = Instant::now();
        assert!(kill_group(pgid));
        assert_eq!(t.join().unwrap(), Outcome::Bad("cancelled".into()));
        assert!(started.elapsed() < Duration::from_secs(10));
    }

    // ---- the whole start_burn core, with a stand-in burn.sh ----

    struct Rig {
        tmp: tempfile::TempDir,
        env: Env,
        events: mpsc::Receiver<Event>,
        burner: Burner,
    }

    /// Two mails for noa in week 2026-12-13, each with an attachment on disk. `body` is the stand-in
    /// burn.sh; it gets the plan path as $1.
    fn rig(body: &str) -> Rig {
        let tmp = tempfile::tempdir().unwrap();
        let data = tmp.path().join("data");
        let conn = test_db();
        for (id, sent) in [("m1", "2026-12-14T10:00:00+02:00"), ("m2", "2026-12-15T10:00:00+02:00")] {
            let p = data.join(format!("runs/20261221T100000Z/attachments/{id}/0"));
            std::fs::create_dir_all(p.parent().unwrap()).unwrap();
            std::fs::write(&p, b"xx").unwrap();
            add_mail(&conn, id, "noa@example.com", "2026-12-13", sent, &[("a.jpg", "Image", 2)]);
            conn.execute(
                "UPDATE attachment SET path = ?1, sha256 = ?2 WHERE mail_gmail_id = ?3",
                rusqlite::params![p.to_str().unwrap(), "0".repeat(64), id],
            )
            .unwrap();
        }
        let script = script(tmp.path(), body);
        let (tx, rx) = mpsc::channel();
        let tx = Mutex::new(tx);
        let env = Env {
            db: Arc::new(Mutex::new(conn)),
            script,
            data,
            emit: Arc::new(move |e| drop(tx.lock().unwrap().send(e))),
        };
        Rig { tmp, env, events: rx, burner: Burner::new() }
    }

    fn done(r: &Rig) -> DoneEvent {
        loop {
            match r.events.recv_timeout(Duration::from_secs(20)).expect("no done event") {
                Event::Done(d) => return d,
                Event::Progress(_) => {}
            }
        }
    }

    fn burned(r: &Rig) -> usize {
        let conn = r.env.db.lock().unwrap();
        store::load_mails(&conn, "noa@example.com", Some("2026-12-13")).unwrap().iter().filter(|m| m.burned).count()
    }

    fn ok_script() -> String {
        format!("echo PROGRESS staging 0; echo PROGRESS burn 50; echo 'RESULT ok {}'", sha('e'))
    }

    #[test]
    fn events_carry_the_plan_id_of_their_burn() {
        let r = rig(&ok_script());
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "NOA_W51", false).unwrap();
        let mut progress = 0;
        loop {
            match r.events.recv_timeout(Duration::from_secs(20)).expect("no done event") {
                Event::Progress(p) => {
                    assert_eq!(p.plan_id, s.plan_id);
                    progress += 1;
                }
                Event::Done(d) => {
                    assert_eq!(d.plan_id, s.plan_id);
                    break;
                }
            }
        }
        assert!(progress >= 1, "the stand-in script reports progress");
    }

    #[test]
    fn a_good_burn_burns_the_mails_and_cleans_up() {
        let r = rig(&ok_script());
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "NOA_W51", false).unwrap();
        assert_eq!((s.disc_no, s.discs_total, s.mail_count), (1, 1, 2));
        let d = done(&r);
        assert!(d.ok && d.error.is_none(), "{d:?}");
        assert_eq!(burned(&r), 2, "BRN-8");
        let conn = r.env.db.lock().unwrap();
        let discs = store::list_discs(&conn, "noa@example.com").unwrap();
        assert_eq!((discs.len(), discs[0].status.as_str(), discs[0].label.as_str()), (1, "ok", "NOA_W51"));
        let burn = r.env.data.join("app/burn");
        assert_eq!(std::fs::read_dir(burn).unwrap().count(), 0, "the plan is deleted after the result");
    }

    #[test]
    fn the_plan_file_is_private_and_burn_sh_gets_it() {
        // the stand-in checks the plan: the operator's own dir (0700), file 0600, named by its plan_id
        let r = rig(&format!(
            "[ \"$(stat -c %a \"$(dirname \"$1\")\")\" = 700 ] && [ \"$(stat -c %a \"$1\")\" = 600 ] && \
             grep -q '\"label\":\"NOA_W51\"' \"$1\" && grep -q '\"device\":\"/dev/sr0\"' \"$1\" && \
             grep -q '\"sha256\"' \"$1\" || {{ echo 'RESULT bad plan_invalid'; exit 1; }}\n{}",
            ok_script()
        ));
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "NOA_W51", false).unwrap();
        let d = done(&r);
        assert!(d.ok, "{d:?}");
    }

    #[test]
    fn every_failure_is_a_bad_disc_with_its_reason_and_burns_nothing() {
        for (body, reason) in [
            ("echo 'RESULT bad no_blank_disc'; exit 1", "no_blank_disc"),
            ("echo 'RESULT bad verify_failed'; exit 1", "verify_failed"),
            ("echo PROGRESS burn 9", "no_result"),
        ] {
            let r = rig(body);
            r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W51", false).unwrap();
            let d = done(&r);
            assert!(!d.ok, "{body}");
            assert_eq!(d.error.as_deref(), Some(reason));
            assert!(d.disc_id.is_some());
            assert_eq!(burned(&r), 0, "BRN-7: {reason}");
            let conn = r.env.db.lock().unwrap();
            let discs = store::list_discs(&conn, "noa@example.com").unwrap();
            assert_eq!((discs[0].status.as_str(), discs[0].error.as_deref()), ("bad", Some(reason)));
            assert_eq!(discs[0].mail_count, 2);
        }
    }

    #[test]
    fn requests_are_checked_before_anything_runs() {
        let r = rig(&ok_script());
        let go = |email: &str, week: &str, label: &str, confirm: bool| {
            r.burner.start(&r.env, email, week, label, confirm).unwrap_err()
        };
        for label in ["", "abcdefghij0123456", "NOA W51", "נועה", "x-y"] {
            assert!(go("noa@example.com", "2026-12-13", label, false).starts_with("bad_label"), "{label:?}");
        }
        for week in ["2026-12-14", "2026-12-13x", "13/12/2026", "", "2026-02-30"] {
            assert!(go("noa@example.com", week, "W", false).starts_with("bad_week"), "{week:?}");
        }
        assert_eq!(go("nobody@example.com", "2026-12-13", "W", false), "unknown_person");
        assert!(go("dan@example.com", "2026-12-13", "W", false).starts_with("unknown_week"));
        {
            let conn = r.env.db.lock().unwrap();
            add_mail(&conn, "d1", "dan@example.com", "2026-12-13", "2026-12-14T10:00:00+02:00", &[]);
        }
        assert!(go("dan@example.com", "2026-12-13", "W", false).starts_with("unnamed"), "PER-3");
        assert!(r.events.try_recv().is_err(), "nothing ran");
        assert!(std::fs::read_dir(r.env.data.join("app/burn")).map(|d| d.count()).unwrap_or(0) == 0);
    }

    #[test]
    fn one_burn_at_a_time() {
        let r = rig("sleep 1; echo 'RESULT bad x'; exit 1");
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        let e = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W2", false).unwrap_err();
        assert!(e.starts_with("busy"), "{e}");
        done(&r);
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W2", false).unwrap(); // free again
        done(&r);
    }

    #[test]
    fn cancel_ends_the_burn_as_a_bad_disc() {
        let r = rig("trap 'echo \"RESULT bad cancelled\"; exit 1' TERM\necho PROGRESS burn 1\nsleep 30 &\nwait");
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        loop {
            if matches!(r.events.recv_timeout(Duration::from_secs(10)).unwrap(), Event::Progress(_)) {
                break;
            }
        }
        r.burner.cancel().unwrap();
        let d = done(&r);
        assert_eq!((d.ok, d.error.as_deref()), (false, Some("cancelled")));
        assert_eq!(burned(&r), 0);
        r.burner.cancel().unwrap(); // nothing running: not an error
    }

    #[test]
    fn reburn_needs_one_confirmation_and_burns_the_week_again() {
        let r = rig(&ok_script());
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W1", false).unwrap();
        assert!(done(&r).ok);
        // everything is burned now (BRN-4): burning again asks once (BRN-5)
        let e = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W2", false).unwrap_err();
        assert_eq!(e, "reburn_needs_confirm:2");
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W2", true).unwrap();
        assert_eq!((s.disc_no, s.mail_count), (1, 2));
        assert!(done(&r).ok);
        assert_eq!(store::list_discs(&r.env.db.lock().unwrap(), "noa@example.com").unwrap().len(), 2);
    }

    #[test]
    fn partly_burned_week_takes_the_rest_or_everything_with_confirmation() {
        let r = rig(&ok_script());
        {
            let mut conn = r.env.db.lock().unwrap();
            store::record_disc(&mut conn, "noa@example.com", "2026-12-13", "OLD", &["m1".into()], Ok(&sha('1'))).unwrap();
        }
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        assert_eq!(s.mail_count, 1, "BRN-4: only the unburned mail");
        done(&r);
        let r = rig(&ok_script());
        {
            let mut conn = r.env.db.lock().unwrap();
            store::record_disc(&mut conn, "noa@example.com", "2026-12-13", "OLD", &["m1".into()], Ok(&sha('1'))).unwrap();
        }
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", true).unwrap();
        assert_eq!(s.mail_count, 2, "BRN-5: burned mail again, with the confirmation");
        done(&r);
    }

    #[test]
    fn reinsert_disc_is_not_a_bad_disc_and_the_same_plan_is_run_again() {
        // first run: the disc is written but not readable; second run (same plan file): verified
        let flag = "flag";
        let r = rig(&format!(
            "if [ -e \"$(dirname \"$1\")/{flag}\" ]; then echo 'RESULT ok {}'; exit 0; fi\n\
             touch \"$(dirname \"$1\")/{flag}\"; echo 'RESULT bad reinsert_disc'; exit 1",
            sha('f')
        ));
        let first = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        let d = done(&r);
        assert_eq!((d.ok, d.error.as_deref(), d.disc_id), (false, Some("reinsert_disc"), None));
        assert_eq!(burned(&r), 0);
        assert!(store::list_discs(&r.env.db.lock().unwrap(), "noa@example.com").unwrap().is_empty(), "no disc row yet");
        let plans: Vec<_> = std::fs::read_dir(r.env.data.join("app/burn")).unwrap().flatten().collect();
        assert_eq!(plans.len(), 2, "plan + flag kept");
        // the operator pushes the tray in and verifies again: same person, week and label
        let again = r.burner.verify(&r.env, "noa@example.com", "2026-12-13", "W").unwrap();
        assert_eq!(again.plan_id, first.plan_id, "the same plan");
        let d = done(&r);
        assert!(d.ok, "{d:?}");
        assert_eq!(burned(&r), 2);
        let left: Vec<String> = std::fs::read_dir(r.env.data.join("app/burn"))
            .unwrap()
            .flatten()
            .map(|e| e.file_name().to_string_lossy().into_owned())
            .collect();
        assert_eq!(left, [flag], "only the stand-in's own marker is left: the plan is deleted");
    }

    #[test]
    fn verify_needs_a_waiting_disc_and_a_normal_start_never_verifies() {
        let flag = "flag";
        let r = rig(&format!(
            "if [ -e \"$(dirname \"$1\")/{flag}\" ]; then echo 'RESULT ok {}'; exit 0; fi\n\
             touch \"$(dirname \"$1\")/{flag}\"; echo 'RESULT bad reinsert_disc'; exit 1",
            sha('f')
        ));
        let e = r.burner.verify(&r.env, "noa@example.com", "2026-12-13", "W").unwrap_err();
        assert!(e.starts_with("nothing_pending"), "{e}");
        let first = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        done(&r);
        // another label or week is not the waiting disc, and the disc keeps waiting
        assert!(r.burner.verify(&r.env, "noa@example.com", "2026-12-13", "X").unwrap_err().starts_with("nothing_pending"));
        // the same request as a normal start burns a NEW disc: another plan, the old one is gone
        let again = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        assert_ne!(again.plan_id, first.plan_id);
        assert!(!r.env.data.join(format!("app/burn/{}.json", first.plan_id)).exists());
        done(&r);
        assert!(r.burner.verify(&r.env, "noa@example.com", "2026-12-13", "W").unwrap_err().starts_with("nothing_pending"));
    }

    #[test]
    fn a_start_that_fails_before_it_runs_keeps_the_waiting_disc() {
        let r = rig("echo 'RESULT bad reinsert_disc'; exit 1");
        let first = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        done(&r);
        // a week with no mail: refused before anything runs
        assert!(r.burner.start(&r.env, "noa@example.com", "2026-01-04", "W", false).unwrap_err().starts_with("unknown_week"));
        let kept = r.env.data.join(format!("app/burn/{}.json", first.plan_id));
        assert!(kept.exists(), "the waiting plan survived the failed start");
        let again = r.burner.verify(&r.env, "noa@example.com", "2026-12-13", "W").unwrap();
        assert_eq!(again.plan_id, first.plan_id);
    }

    #[test]
    fn only_a_held_lock_counts_as_using_a_plan() {
        use std::os::fd::AsRawFd;
        let tmp = tempfile::tempdir().unwrap();
        let plan = tmp.path().join("20261221T101500Z-1.json");
        std::fs::write(&plan, "{}").unwrap();
        assert!(!plan_in_use(&plan), "no lock file");
        let mut tail = Command::new("/usr/bin/tail").args(["-f"]).arg(&plan).spawn().unwrap();
        assert!(!plan_in_use(&plan), "tail -f on the plan is not a burn");
        tail.kill().unwrap();
        tail.wait().unwrap();
        // a command line that looks like a burn.sh on the plan proves nothing without the lock
        let mut fake = Command::new("/bin/bash").args(["-c", "sleep 30", "burn.sh"]).arg(&plan).spawn().unwrap();
        assert!(!plan_in_use(&plan), "a look-alike command line without the lock");
        fake.kill().unwrap();
        fake.wait().unwrap();
        let f = std::fs::OpenOptions::new().create(true).append(true).open(plan.with_extension("lock")).unwrap();
        assert!(!plan_in_use(&plan), "a lock file nobody holds");
        assert_eq!(unsafe { libc::flock(f.as_raw_fd(), libc::LOCK_EX | libc::LOCK_NB) }, 0);
        assert!(plan_in_use(&plan), "held");
        drop(f);
        assert!(!plan_in_use(&plan), "released with the descriptor (a killed burn.sh releases it the same way)");
    }

    #[test]
    fn stale_lock_files_go_with_their_plan_but_a_held_one_stays() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = burn_dir(tmp.path()).unwrap();
        for stem in ["20261221T090000Z-1", "20261221T101500Z-2"] {
            std::fs::write(dir.join(format!("{stem}.json")), "{}").unwrap();
            std::fs::write(dir.join(format!("{stem}.lock")), "").unwrap();
        }
        std::fs::write(dir.join("burn.lock"), "").unwrap(); // the global lock: not a plan's file
        let held = dir.join("20261221T101500Z-2.json");
        let s = locking_script(tmp.path(), &held);
        let mut child = spawn(&s, &held, tmp.path()).unwrap();
        wait_until_in_use(&held);
        clean_stale(&dir, None);
        assert!(!dir.join("20261221T090000Z-1.lock").exists() && !dir.join("20261221T090000Z-1.json").exists());
        assert!(dir.join("20261221T101500Z-2.lock").exists() && held.exists(), "still burning");
        assert!(dir.join("burn.lock").exists());
        child.kill().unwrap();
        child.wait().unwrap();
    }

    #[test]
    fn list_weeks_and_start_at_the_same_time_do_not_deadlock() {
        // `start` holds `inner` and then the database; `list_weeks` reads the session under `inner`, lets go,
        // and only then takes the database (CONTRACT: one lock order). A week that never starts keeps both
        // paths cheap; each path runs many times on its own thread.
        let r = rig(&ok_script());
        let (burner, env) = (Arc::new(Burner::new()), r.env.clone()); // the rig's receiver can't be shared
        {
            // a live session, so next_disc really goes through both locks
            let mut inner = lock(&burner.inner);
            inner.session = Some(Session {
                email: "noa@example.com".into(),
                week_start: "2026-12-13".into(),
                since: 0,
                reburn: false,
                at: Instant::now(),
            });
        }
        // Deterministic part: when next_disc asks for the connection, the burner's lock is already free.
        // (With it held, a start holding the lock and waiting for the connection would deadlock with it.)
        let asked = std::cell::Cell::new(false);
        let got = burner.next_disc(
            || {
                asked.set(true);
                assert!(burner.inner.try_lock().is_ok(), "next_disc took the connection while holding `inner`");
                db(&env)
            },
            "noa@example.com",
        );
        assert!(asked.get(), "the session was read, then the connection asked for");
        let _ = got;
        let (tx, rx) = mpsc::channel();
        let mut workers = Vec::new();
        for kind in 0..2 {
            let (burner, env, tx) = (Arc::clone(&burner), env.clone(), tx.clone());
            workers.push(std::thread::spawn(move || {
                for _ in 0..300 {
                    if kind == 0 {
                        // the list reload: what list_weeks does
                        let _ = burner.next_disc(|| db(&env), "noa@example.com");
                        drop(db(&env)); // week_summaries holds only the connection
                    } else {
                        // pressing Burn on a week with no mail: refused after reading the database under `inner`
                        let e = burner.start(&env, "noa@example.com", "2026-01-04", "W", false).unwrap_err();
                        assert!(e.starts_with("unknown_week"), "{e}");
                    }
                }
                tx.send(kind).unwrap();
            }));
        }
        drop(tx);
        for _ in 0..2 {
            rx.recv_timeout(Duration::from_secs(30)).expect("deadlock: list_weeks and start_burn blocked each other");
        }
        for w in workers {
            w.join().unwrap();
        }
    }

    #[test]
    fn closing_the_notice_lets_the_waiting_disc_go() {
        let r = rig("echo 'RESULT bad reinsert_disc'; exit 1");
        let first = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        done(&r);
        let kept = r.env.data.join(format!("app/burn/{}.json", first.plan_id));
        assert!(kept.exists());
        r.burner.cancel().unwrap(); // cancel_burn with nothing running
        assert!(!kept.exists());
        assert!(r.burner.verify(&r.env, "noa@example.com", "2026-12-13", "W").unwrap_err().starts_with("nothing_pending"));
    }

    #[test]
    fn another_request_after_reinsert_drops_the_kept_plan() {
        let r = rig("echo 'RESULT bad reinsert_disc'; exit 1");
        let first = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        done(&r);
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "OTHER", false).unwrap(); // another label
        let kept = r.env.data.join(format!("app/burn/{}.json", first.plan_id));
        assert!(!kept.exists());
        done(&r);
    }

    #[test]
    fn the_week_reports_its_next_disc_from_the_session() {
        let r = rig(&ok_script());
        {
            let conn = r.env.db.lock().unwrap();
            conn.execute("UPDATE attachment SET size = 3000000000", []).unwrap();
            add_mail(&conn, "m3", "noa@example.com", "2026-12-13", "2026-12-16T10:00:00+02:00", &[("b.jpg", "Image", 3_000_000_000)]);
        }
        let next = |r: &Rig| r.burner.next_disc(|| db(&r.env), "noa@example.com");
        assert_eq!(next(&r), None, "no session yet");
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "D1", false).unwrap();
        assert!(done(&r).ok);
        let (week, n) = next(&r).expect("disc 1 is done, two to go");
        assert_eq!((week.as_str(), n.disc_no, n.discs_total, n.mail_count), ("2026-12-13", 2, 3, 1));
        assert!(n.bytes > 0);
        // a stale session is not reported
        lock(&r.burner.inner).session.as_mut().unwrap().at = Instant::now() - SESSION_TTL - Duration::from_secs(1);
        assert_eq!(next(&r), None);
    }

    #[test]
    fn discs_of_a_split_week_are_numbered_and_a_reburn_goes_on_without_asking() {
        let r = rig(&ok_script());
        // a week that needs two discs: three mails of 3 GB each
        {
            let conn = r.env.db.lock().unwrap();
            conn.execute("UPDATE attachment SET size = 3000000000", []).unwrap();
            add_mail(&conn, "m3", "noa@example.com", "2026-12-13", "2026-12-16T10:00:00+02:00", &[("b.jpg", "Image", 3_000_000_000)]);
        }
        // the third mail's file isn't needed: the stand-in burn.sh doesn't read it, and the planner only needs sizes
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "D1", false).unwrap();
        assert_eq!((s.disc_no, s.discs_total, s.mail_count), (1, 3, 1));
        assert!(done(&r).ok);
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "D2", false).unwrap();
        assert_eq!((s.disc_no, s.discs_total), (2, 3), "numbered across the week");
        assert!(done(&r).ok);
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "D3", false).unwrap();
        assert_eq!((s.disc_no, s.discs_total), (3, 3));
        assert!(done(&r).ok);
        // everything burned: a whole-week re-burn, with one confirmation, over three discs
        assert!(r.burner.start(&r.env, "noa@example.com", "2026-12-13", "R1", false).unwrap_err().starts_with("reburn_needs_confirm"));
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "R1", true).unwrap();
        assert_eq!((s.disc_no, s.discs_total, s.mail_count), (1, 3, 1));
        assert!(done(&r).ok);
        let s = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "R2", false).unwrap(); // no second question
        assert_eq!((s.disc_no, s.discs_total), (2, 3));
        assert!(done(&r).ok);
        let _ = r.tmp.path();
    }

    #[test]
    fn stale_plans_are_cleaned_but_only_plan_shaped_names() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = burn_dir(tmp.path()).unwrap();
        assert_eq!(std::fs::metadata(&dir).unwrap().permissions().mode() & 0o777, 0o700);
        for n in ["20261221T101500Z-1.json", "20261221T101500Z-2.json", "keepme.txt", "plan.json"] {
            std::fs::write(dir.join(n), "x").unwrap();
        }
        std::fs::create_dir(dir.join("20261221T101500Z-2.d")).unwrap();
        clean_stale(&dir, Some(&dir.join("20261221T101500Z-1.json")));
        let mut left: Vec<String> =
            std::fs::read_dir(&dir).unwrap().flatten().map(|e| e.file_name().to_string_lossy().into_owned()).collect();
        left.sort();
        assert_eq!(left, ["20261221T101500Z-1.json", "keepme.txt", "plan.json"]);
    }

    #[test]
    fn a_planted_symlink_for_the_burn_dir_is_refused() {
        let tmp = tempfile::tempdir().unwrap();
        let elsewhere = tmp.path().join("elsewhere");
        std::fs::create_dir(&elsewhere).unwrap();
        let data = tmp.path().join("data");
        std::fs::create_dir_all(data.join("app")).unwrap();
        std::os::unix::fs::symlink(&elsewhere, data.join("app/burn")).unwrap();
        let e = burn_dir(&data).unwrap_err();
        assert_eq!(e.kind(), std::io::ErrorKind::PermissionDenied);
        assert_eq!(std::fs::read_dir(&elsewhere).unwrap().count(), 0);
        assert_ne!(std::fs::metadata(&elsewhere).unwrap().permissions().mode() & 0o777, 0o700, "not chmod-ed");
    }

    #[test]
    fn cancel_after_the_child_was_reaped_signals_nothing() {
        let r = rig("echo 'RESULT bad x'; exit 1");
        r.burner.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap();
        done(&r);
        assert!(r.burner.cancel().is_ok());
        let b = Burner::new();
        lock(&b.inner).running = Some(Running { pgid: None }); // reaped, result being recorded
        assert!(b.cancel().is_ok(), "no signal is sent to a stale group id");
        let e = b.start(&r.env, "noa@example.com", "2026-12-13", "W", false).unwrap_err();
        assert!(e.starts_with("busy"), "still busy while recording");
    }

    #[test]
    fn reaping_drops_the_group_id_in_the_same_step() {
        let tmp = tempfile::tempdir().unwrap();
        let s = script(tmp.path(), "echo 'RESULT bad x'; exit 1");
        let inner = Arc::new(Mutex::new(Inner::default()));
        let child = spawn(&s, Path::new("/p.json"), tmp.path()).unwrap();
        lock(&inner).running = Some(Running { pgid: Some(child.id()) });
        let shared = Arc::clone(&inner);
        let out = pump(child, |_, _| {}, move |c| reap_clearing(&shared, c));
        assert_eq!(out, Outcome::Bad("x".into()));
        let g = lock(&inner);
        assert!(g.running.is_some(), "still running (busy) until the caller records the result");
        assert_eq!(g.running.as_ref().unwrap().pgid, None, "but nothing can be signalled any more");
    }

    #[test]
    fn app_start_removes_old_plans_unless_a_burn_is_live() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = burn_dir(tmp.path()).unwrap();
        let old = dir.join("20261221T101500Z-1.json");
        std::fs::write(&old, "{}").unwrap();
        std::fs::create_dir(dir.join("20261221T101500Z-1.d")).unwrap();
        let b = Burner::new();
        lock(&b.inner).running = Some(Running { pgid: None });
        b.clean_at_start(tmp.path());
        assert!(old.exists(), "a live burn's files stay");
        lock(&b.inner).running = None;
        b.clean_at_start(tmp.path());
        assert!(!old.exists() && !dir.join("20261221T101500Z-1.d").exists());
    }

    /// The stand-in burn.sh takes its lock a moment after it starts (and between fork and exec a child still
    /// shows its parent's command line): wait for the lock before asserting.
    fn wait_until_in_use(plan: &Path) {
        let t = Instant::now();
        while !plan_in_use(plan) {
            assert!(t.elapsed() < Duration::from_secs(10), "the stand-in burn.sh never took its lock");
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    #[test]
    fn a_plan_a_burn_sh_still_runs_on_is_left_alone() {
        let tmp = tempfile::tempdir().unwrap();
        let dir = burn_dir(tmp.path()).unwrap();
        let plan = dir.join("20261221T101500Z-1.json");
        std::fs::write(&plan, "{}").unwrap();
        std::fs::create_dir(dir.join("20261221T101500Z-1.d")).unwrap();
        let old = dir.join("20261221T090000Z-1.json"); // an earlier one nobody runs
        std::fs::write(&old, "{}").unwrap();
        let s = locking_script(tmp.path(), &plan);
        let mut child = spawn(&s, &plan, tmp.path()).unwrap(); // bash <script> <plan>, as burn.sh is
        wait_until_in_use(&plan);
        assert!(plan_in_use(&plan) && !plan_in_use(&old));
        assert_eq!(running_plan(&dir), Some(plan.clone()));
        clean_stale(&dir, None);
        assert!(plan.exists() && dir.join("20261221T101500Z-1.d").exists(), "a running burn keeps its files");
        assert!(!old.exists(), "the stale one goes");
        let b = Burner::new();
        b.clean_at_start(tmp.path());
        assert!(plan.exists());
        child.kill().unwrap();
        child.wait().unwrap();
        assert!(!plan_in_use(&plan) && running_plan(&dir).is_none());
        clean_stale(&dir, None);
        assert!(!plan.exists());
    }

    #[test]
    fn start_is_busy_while_an_earlier_instances_burn_sh_runs() {
        let r = rig(&ok_script());
        let dir = burn_dir(&r.env.data).unwrap();
        let plan = dir.join("20261221T101500Z-1.json");
        std::fs::write(&plan, "{}").unwrap();
        let s = locking_script(r.tmp.path(), &plan);
        let mut child = spawn(&s, &plan, r.tmp.path()).unwrap();
        wait_until_in_use(&plan);
        let e = r.burner.start(&r.env, "noa@example.com", "2026-12-13", "NOA_W51", false).unwrap_err();
        assert!(e.starts_with("busy"), "{e}");
        child.kill().unwrap();
        child.wait().unwrap();
    }
}
