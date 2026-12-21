import { AlertTriangle, Loader2, Play, Plus, Send, X } from "lucide-react";
import { encode } from "uqr";
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, errText } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ErrorState, LoadingState } from "@/components/ui/states";
import { AreaEditor } from "@/features/area";
import { useAsync } from "@/hooks/useAsync";
import { useAppStatus } from "@/hooks/useAppStatus";
import { cn, formatDateTime } from "@/lib/utils";
import { he, pushErrorText, runErrorText } from "@/strings.he";
import type { SchedulerStatus, Settings } from "@/types";

/** ok: true = success (green), false = failure (red), null = neutral progress (muted). */
type Msg = { ok: boolean | null; text: string } | null;

/** The live region stays mounted and only its text changes, so screen readers announce it. */
function StatusLine({ msg, id }: { msg: Msg; id?: string }) {
  return (
    <p id={id} role="status" className={cn("min-h-5 text-sm", msg?.ok === true ? "text-ok" : msg?.ok === false ? "text-threat" : "text-muted-foreground")}>
      {msg?.text}
    </p>
  );
}

function KeywordsCard() {
  const { data, error, loading, setData } = useAsync(() => api.getKeywords(), []);
  const [input, setInput] = useState("");
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);

  async function save(list: string[]) {
    setBusy(true);
    setMsg(null);
    try {
      setData(await api.setKeywords(list));
      setMsg({ ok: true, text: he.common.saved });
    } catch (e) {
      setMsg({ ok: false, text: `${he.errors.save}: ${errText(e)}` });
    } finally {
      setBusy(false);
    }
  }
  const list = data ?? [];
  const k = input.trim();

  return (
    <Card>
      <CardHeader>
        <CardTitle>{he.rules.keywords}</CardTitle>
        <CardDescription>{he.rules.keywordsHint}</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (k && !list.includes(k)) {
              void save([...list, k]).then(() => setInput(""));
            }
          }}
        >
          <Input dir="auto" value={input} onChange={(e) => setInput(e.target.value)} placeholder={he.rules.keywordPlaceholder} aria-label={he.rules.keywordPlaceholder} maxLength={100} />
          <Button type="submit" disabled={busy || !k || list.includes(k)}>
            <Plus aria-hidden />
            {he.common.add}
          </Button>
        </form>
        {loading && !data && <LoadingState label={he.common.loading} className="p-2" />}
        {error && <ErrorState message={`${he.errors.load}: ${error}`} />}
        {data && list.length === 0 && <p className="text-sm text-muted-foreground">{he.rules.noKeywords}</p>}
        <ul className="flex flex-wrap gap-2">
          {list.map((kw) => (
            <li key={kw}>
              <Badge variant="keyword" className="py-1 ps-3 pe-1 text-sm">
                <bdi>{kw}</bdi>
                <button
                  type="button"
                  onClick={() => void save(list.filter((x) => x !== kw))}
                  disabled={busy}
                  aria-label={he.rules.removeKeyword(kw)}
                  className="cursor-pointer rounded-full p-1 hover:bg-keyword/25"
                >
                  <X className="size-3.5" aria-hidden />
                </button>
              </Badge>
            </li>
          ))}
        </ul>
        <StatusLine msg={msg} />
      </CardContent>
    </Card>
  );
}

function NumberField({ id, label, value, onChange, step = 1, min, max, errorId }: { id: string; label: string; value: string; onChange: (v: string) => void; step?: number; min?: number; max?: number; errorId?: string }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input id={id} type="number" dir="ltr" className={cn("w-32 text-end", errorId && "border-threat")} value={value} step={step} min={min} max={max} aria-invalid={!!errorId} aria-describedby={errorId} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

/** A card that edits some keys of the `settings` table and saves them together. */
function SettingsCard({ title, description, keys, settings, onSaved, validate, onDirty, children }: {
  title: string;
  description?: string;
  /** `max` may depend on the draft (e.g. the jitter's max follows the interval being edited). */
  keys: { key: string; label: string; step?: number; min?: number; max?: number | ((draft: Settings) => number); text?: boolean; maxLength?: number; exact?: boolean }[];
  settings: Settings;
  onSaved: (s: Settings) => void;
  /** Returns a Hebrew error for the draft (and the key it is about), or null when it can be saved. */
  validate?: (draft: Settings) => { key: string; text: string } | null;
  /** Told whenever the draft starts or stops differing from the saved settings. */
  onDirty?: (dirty: boolean) => void;
  children?: ReactNode;
}) {
  const [draft, setDraft] = useState<Settings>({});
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    setDraft(Object.fromEntries(keys.map(({ key }) => [key, settings[key] ?? ""])));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [settings]);
  const dirty = keys.some(({ key }) => (draft[key] ?? "") !== (settings[key] ?? ""));
  const invalid = dirty && validate ? validate(draft) : null;
  const errId = `err-${keys[0]?.key}`;
  useEffect(() => onDirty?.(dirty), [dirty, onDirty]);

  async function save() {
    setBusy(true);
    setMsg(null);
    try {
      // Trimmed here as Rust does, so the UI's copy matches what is stored.
      const changed = Object.fromEntries(
        // `exact` keys (the ntfy topic, PUSH-3) are saved exactly as typed, never rewritten.
        keys
          .map(({ key, exact }) => [key, exact ? (draft[key] ?? "") : (draft[key] ?? "").trim()] as const)
          .filter(([key, v]) => v !== settings[key]),
      );
      await api.setSettings(changed);
      onSaved({ ...settings, ...changed });
      setDraft((d) => ({ ...d, ...changed }));
      setMsg({ ok: true, text: he.common.saved });
    } catch (e) {
      const t = errText(e);
      setMsg({ ok: false, text: `${he.errors.save}: ${t.startsWith("invalid value for") ? he.errors.invalidValue : t}` });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {description && <CardDescription>{description}</CardDescription>}
      </CardHeader>
      <CardContent>
        {/* noValidate: our own Hebrew checks (and Rust's) decide, not the webview's bubbles. */}
        <form
          noValidate
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault();
            void save();
          }}
        >
          <div className="flex flex-wrap gap-4">
            {keys.map((k) =>
              k.text ? (
                <div key={k.key} className="flex flex-col gap-1.5">
                  <Label htmlFor={`s-${k.key}`}>{k.label}</Label>
                  <Input
                    id={`s-${k.key}`}
                    dir="ltr"
                    className={cn("w-72", invalid?.key === k.key && "border-threat")}
                    aria-invalid={invalid?.key === k.key}
                    aria-describedby={invalid?.key === k.key ? errId : undefined}
                    spellCheck={false}
                    autoComplete="off"
                    autoCapitalize="off"
                    maxLength={k.maxLength}
                    value={draft[k.key] ?? ""}
                    onChange={(e) => setDraft({ ...draft, [k.key]: e.target.value })}
                  />
                </div>
              ) : (
                <NumberField key={k.key} id={`s-${k.key}`} label={k.label} value={draft[k.key] ?? ""} step={k.step} min={k.min} max={typeof k.max === "function" ? k.max(draft) : k.max} errorId={invalid?.key === k.key ? errId : undefined} onChange={(v) => setDraft({ ...draft, [k.key]: v })} />
              ),
            )}
          </div>
          {children}
          {validate && (
            <p id={errId} aria-live="polite" className="min-h-5 text-sm text-threat">
              {invalid?.text}
            </p>
          )}
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={busy || !dirty || !!invalid}>
              {he.common.save}
            </Button>
            <StatusLine msg={msg} />
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

const isInt = (v: string | undefined) => v !== undefined && /^\s*\d+\s*$/.test(v);

/** SCHED-1/2: interval 2–240, jitter 0 to interval − 1 (checked again in Rust). */
export function patrolError(d: Settings): { key: string; text: string } | null {
  const i = Number(d.patrol_interval_min);
  if (!isInt(d.patrol_interval_min) || i < 2 || i > 240) return { key: "patrol_interval_min", text: he.rules.patrolIntervalInvalid };
  const j = Number(d.patrol_jitter_min);
  if (!isInt(d.patrol_jitter_min) || j < 0 || j >= i) return { key: "patrol_jitter_min", text: he.rules.patrolJitterInvalid(i - 1) };
  return null;
}

/** SCHED-3/4: "run now", disabled with its reason while a run is active or a request waits. */
function RunNowButton() {
  const { status, refresh } = useAppStatus();
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const sch = status?.scheduler;
  // Clear "starting in a few seconds" once the host has acted on the request: it started a
  // run, tried and failed its check (SCHED-7), or the request is no longer pending.
  const pending = sch?.request_pending;
  useEffect(() => {
    if (pending === false) setMsg((m) => (m?.ok ? null : m));
  }, [pending]);
  useEffect(() => {
    setMsg((m) => (m?.ok ? null : m));
  }, [sch?.last_attempt_at, sch?.last_started_at, sch?.running]);
  const failed = failedCheck(sch);
  const reason = !sch
    ? he.common.loading
    : sch.running
      ? he.rules.runNowBusyRunning
      : sch.request_pending && !msg?.ok
        ? he.rules.runNowBusyPending
        : null;

  const unavailable = busy || !sch || sch.running || sch.request_pending;
  async function run() {
    if (unavailable) return; // aria-disabled keeps the button focusable, so guard here
    setBusy(true);
    setMsg(null);
    try {
      await api.requestRun();
      setMsg({ ok: true, text: he.rules.runNowRequested });
    } catch (e) {
      const t = errText(e);
      setMsg({ ok: false, text: t === "busy" ? he.rules.runNowBusy : `${he.rules.runNowFailed}: ${t}` });
    } finally {
      setBusy(false);
      void refresh();
    }
  }

  return (
    <div className="flex flex-col items-end gap-1">
      {/* aria-disabled, not disabled: the button stays focusable, so its reason is read out. */}
      <Button
        type="button"
        variant="secondary"
        onClick={() => void run()}
        aria-disabled={unavailable}
        aria-describedby={cn("run-now-reason", failed && !msg && !sch?.running && "run-now-check", sch?.request_stale && !msg && "run-now-stale")}
        className="aria-disabled:pointer-events-none aria-disabled:opacity-50"
      >
        {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Play aria-hidden />}
        {he.rules.runNow}
      </Button>
      <p id="run-now-reason" role="status" className={cn("text-sm", msg ? (msg.ok ? "text-ok" : "text-threat") : "text-muted-foreground")}>
        {msg?.text ?? reason}
      </p>
      {sch?.request_stale && !msg && (
        <p id="run-now-stale" className="flex items-center gap-1.5 text-sm text-urgency">
          <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
          {he.rules.requestStale}
        </p>
      )}
      {failed && !msg && !sch?.running && (
        <p id="run-now-check" className="flex items-center gap-1.5 text-sm text-urgency">
          <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
          {he.rules.checkFailed}: {runErrorText(failed.code)}
        </p>
      )}
    </div>
  );
}

/** SCHED-7: a failed reachability check that is newer than the last run started. */
function failedCheck(sch: SchedulerStatus | undefined): { code: string | null; at: string | null } | null {
  const c = sch?.last_check;
  if (!c || c.ok) return null;
  const at = c.at ? Date.parse(c.at) : NaN;
  const started = sch?.last_started_at ? Date.parse(sch.last_started_at) : NaN;
  if (Number.isFinite(started) && !(at > started)) return null;
  return { code: c.code, at: c.at };
}

/** The host's next run time is more than 2 minutes in the past and nothing runs: the timer stalled. */
function isOverdue(next: string | null, running: boolean): boolean {
  if (!next || running) return false;
  const t = Date.parse(next);
  return Number.isFinite(t) && Date.now() - t > 120_000;
}

function RunStatusCard() {
  const { status } = useAppStatus();
  if (!status) return <LoadingState label={he.common.loading} />;
  const r = status.last_run;
  return (
    <Card>
      <CardHeader className="flex-row flex-wrap items-start justify-between gap-4">
        <CardTitle>{he.rules.runStatus}</CardTitle>
        <RunNowButton />
      </CardHeader>
      <CardContent>
        {!r ? (
          <p className="text-sm text-muted-foreground">{he.rules.noRuns}</p>
        ) : (
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
            <dt className="text-muted-foreground">{he.rules.lastRun}</dt>
            <dd>
              <bdi>{formatDateTime(r.ingested_at)}</bdi> <span className="text-muted-foreground">({he.rules.source[r.source] ?? r.source})</span>
            </dd>
            <dt className="text-muted-foreground">{he.rules.result}</dt>
            <dd className="flex flex-wrap items-center gap-2">
              {r.result === "ok" ? <Badge variant="ok">{he.rules.resultOk}</Badge> : <Badge variant="threat">{he.rules.resultError}</Badge>}
              {r.result === "error" && <span>{runErrorText(r.error_code)}</span>}
              {r.first_run && <span className="text-muted-foreground">{he.rules.firstRun}</span>}
              {r.result === "ok" && r.error_code === "SKIPPED_MAILS" && <Badge variant="warn">{runErrorText(r.error_code)}</Badge>}
            </dd>
          </dl>
        )}
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          <dt className="text-muted-foreground">{he.rules.schedState}</dt>
          <dd>
            {status.scheduler.running ? (
              <Badge variant="keyword">
                <Loader2 className="size-3 animate-spin" aria-hidden />
                {status.scheduler.last_started_at ? (
                  <>
                    {he.rules.schedRunning} <bdi>{formatDateTime(status.scheduler.last_started_at)}</bdi>
                  </>
                ) : (
                  he.rules.schedRunningNoTime
                )}
              </Badge>
            ) : (
              <Badge variant="outline">{he.rules.schedIdle}</Badge>
            )}
          </dd>
          <dt className="text-muted-foreground">{he.rules.schedRequest}</dt>
          <dd>
            {status.scheduler.request_pending ? (
              <Badge variant="warn">{he.rules.schedRequestWaiting}</Badge>
            ) : status.scheduler.request_stale ? (
              <Badge variant="warn">
                <AlertTriangle className="size-3" aria-hidden />
                {he.rules.requestStale}
              </Badge>
            ) : (
              he.rules.schedRequestNone
            )}
          </dd>
          <dt className="text-muted-foreground">{he.rules.nextRun}</dt>
          <dd className="flex flex-wrap items-center gap-2">
            {status.scheduler.next_run_at ? <bdi>{formatDateTime(status.scheduler.next_run_at)}</bdi> : he.rules.nextRunUnknown}
            {(status.scheduler.stale_running || isOverdue(status.scheduler.next_run_at, status.scheduler.running)) && (
              <Badge variant="warn">
                <AlertTriangle className="size-3" aria-hidden />
                {he.rules.schedOverdue}
              </Badge>
            )}
          </dd>
          {failedCheck(status.scheduler) && (
            <>
              <dt className="text-muted-foreground">{he.rules.checkFailed}</dt>
              <dd>
                <Badge variant="warn">
                  <AlertTriangle className="size-3" aria-hidden />
                  {runErrorText(failedCheck(status.scheduler)?.code)}
                </Badge>
                {failedCheck(status.scheduler)?.at && (
                  <span className="ms-2 text-muted-foreground">
                    <bdi>{formatDateTime(failedCheck(status.scheduler)!.at!)}</bdi>
                  </span>
                )}
              </dd>
            </>
          )}
          <dt className="text-muted-foreground">{he.rules.pendingCount}</dt>
          <dd className="tabular-nums">{status.pending_count}</dd>
          <dt className="text-muted-foreground">{he.rules.unhandled}</dt>
          <dd className="tabular-nums">{status.unhandled_important}</dd>
          <dt className="text-muted-foreground">{he.rules.lastPush}</dt>
          <dd className="flex flex-wrap items-center gap-2">
            {!status.last_push ? (
              <span className="text-muted-foreground">{he.rules.lastPushNone}</span>
            ) : (
              <>
                {status.last_push.ok ? <Badge variant="ok">{he.rules.lastPushOk}</Badge> : <Badge variant="threat">{he.rules.lastPushFailed}</Badge>}
                <bdi className="text-muted-foreground">{formatDateTime(status.last_push.at)}</bdi>
                {!status.last_push.ok && <span>{pushErrorText(status.last_push.error)}</span>}
              </>
            )}
          </dd>
          <dt className="text-muted-foreground">{he.rules.runsTotal}</dt>
          <dd className="tabular-nums">{status.runs_total}</dd>
          <dt className="text-muted-foreground">{he.rules.dataDir}</dt>
          <dd dir="ltr" className="text-start">
            {status.data_dir}
          </dd>
        </dl>
        {status.last_error && status.last_error.error_message && (
          <ErrorState className="mt-3" message={`${runErrorText(status.last_error.error_code)}`} />
        )}
      </CardContent>
    </Card>
  );
}

const TOPIC_RE = /^[a-z0-9_-]{16,64}$/;

/** QR code drawn locally as SVG from uqr's module matrix: no remote service, no HTML strings.
 *  Always dark on white whatever the theme (cameras need it), with the 4-module quiet zone. */
function TopicQr({ text }: { text: string }) {
  const path = useMemo(() => {
    const { data, size } = encode(text, { border: 4 });
    let d = "";
    data.forEach((row, y) => row.forEach((on, x) => on && (d += `M${x} ${y}h1v1h-1z`)));
    return { d, size };
  }, [text]);
  // Whole device pixels per module (about 176 px wide), so no module is blurred or uneven.
  const px = path.size * Math.max(2, Math.floor(176 / path.size));
  return (
    <svg
      role="img"
      aria-label={he.rules.pushQrAlt}
      viewBox={`0 0 ${path.size} ${path.size}`}
      width={px}
      height={px}
      className="rounded-md"
      shapeRendering="crispEdges"
    >
      <rect width={path.size} height={path.size} className="fill-white" />
      <path d={path.d} className="fill-black" />
    </svg>
  );
}

/** PUSH-3: the ntfy topic (editable, so an existing phone subscription can be reused), its QR
 *  code made locally (no remote service), and a test push. Test and QR use the SAVED topic,
 *  so while the field holds unsaved changes the test is unavailable and the QR is marked stale. */
function PushCard({ settings, onSaved }: { settings: Settings; onSaved: (s: Settings) => void }) {
  const { refresh } = useAppStatus();
  const saved = settings.ntfy_topic ?? "";
  const valid = TOPIC_RE.test(saved);
  const [msg, setMsg] = useState<Msg>(null);
  const [busy, setBusy] = useState(false);
  const [dirty, setDirty] = useState(false);
  useEffect(() => setMsg(null), [saved]);
  const reason = busy ? null : !valid ? he.rules.pushTestNeedsTopic : dirty ? he.rules.pushTestNeedsSave : null;
  const unavailable = busy || reason !== null;

  async function test() {
    if (unavailable) return; // aria-disabled keeps the button focusable, so guard here
    setBusy(true);
    setMsg({ ok: null, text: he.rules.pushTestSending });
    try {
      const r = await api.pushTest();
      setMsg(r.ok ? { ok: true, text: he.rules.pushTestOk } : { ok: false, text: `${he.rules.pushTestFailed}: ${pushErrorText(r.error)}` });
    } catch {
      setMsg({ ok: false, text: `${he.rules.pushTestFailed}: ${pushErrorText("other")}` });
    } finally {
      setBusy(false);
      void refresh();
    }
  }

  return (
    <SettingsCard
      title={he.rules.push}
      description={he.rules.pushHint}
      settings={settings}
      onSaved={onSaved}
      onDirty={setDirty}
      validate={(d) => (TOPIC_RE.test(d.ntfy_topic ?? "") ? null : { key: "ntfy_topic", text: he.rules.pushTopicInvalid })}
      keys={[{ key: "ntfy_topic", label: he.rules.pushTopic, text: true, maxLength: 64, exact: true }]}
    >
      <div className="flex flex-wrap items-start gap-6">
        <div className="flex min-w-60 flex-1 flex-col gap-2">
          <div className="flex flex-wrap items-center gap-3">
            {/* aria-disabled, not disabled: the button stays focusable, so its reason is read out. */}
            <Button
              type="button"
              variant="outline"
              aria-disabled={unavailable}
              aria-describedby="push-test-reason"
              className="aria-disabled:pointer-events-none aria-disabled:opacity-50"
              onClick={() => void test()}
            >
              {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Send aria-hidden />}
              {he.rules.pushTest}
            </Button>
            <StatusLine id="push-test-status" msg={msg} />
          </div>
          <p id="push-test-reason" className="text-sm text-muted-foreground">
            {reason ?? he.rules.pushTestNotRecorded}
          </p>
        </div>
        {/* Hidden, not faded, while the field holds an unsaved topic: a scan must never
            subscribe the phone to a topic other than the one pushes go to (PUSH-3). */}
        {valid && !dirty && (
          <figure className="flex flex-col items-center gap-2">
            <TopicQr text={`https://ntfy.sh/${saved}`} />
            <figcaption className="max-w-44 text-center text-xs text-muted-foreground">{he.rules.pushQr}</figcaption>
          </figure>
        )}
        {valid && dirty && <p className="max-w-44 text-sm text-muted-foreground">{he.rules.pushQrStale}</p>}
      </div>
    </SettingsCard>
  );
}

/** Rules + Settings (APP-4). */
export function RulesScreen() {
  const settings = useAsync(() => api.getSettings(), []);
  const s = settings.data;
  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto flex max-w-5xl flex-col gap-4 p-5">
        <h1 className="text-xl font-bold">{he.rules.title}</h1>
        <RunStatusCard />
        <KeywordsCard />
        <section aria-label={he.rules.areas}>
          <AreaEditor />
        </section>
        {settings.error && <ErrorState message={`${he.errors.load}: ${settings.error}`} />}
        {s && (
          <>
            <SettingsCard
              title={he.rules.patrol}
              description={he.rules.patrolHint}
              settings={s}
              onSaved={settings.setData}
              validate={patrolError}
              keys={[
                { key: "patrol_interval_min", label: he.rules.patrolInterval, min: 2, max: 240 },
                { key: "patrol_jitter_min", label: he.rules.patrolJitter, min: 0, max: (d) => Math.max(0, (Number(d.patrol_interval_min) || 10) - 1) },
              ]}
            />
            <PushCard settings={s} onSaved={settings.setData} />
            <SettingsCard title={he.rules.sound} description={he.rules.soundHint} settings={s} onSaved={settings.setData} keys={[{ key: "sound_interval_min", label: he.rules.soundInterval, min: 1, max: 120 }]} />
            <SettingsCard
              title={he.rules.analysis}
              settings={s}
              onSaved={settings.setData}
              keys={[
                { key: "distress_threshold", label: he.rules.distressThreshold, min: 0, max: 10 },
                { key: "model", label: he.rules.model, text: true },
              ]}
            />
            <SettingsCard
              title={he.rules.thresholds}
              description={he.rules.thresholdsHint}
              settings={s}
              onSaved={settings.setData}
              keys={[
                { key: "sty_min_baseline", label: he.rules.settingLabels.sty_min_baseline, min: 1 },
                { key: "sty_window", label: he.rules.settingLabels.sty_window, min: 2 },
                { key: "sty_sigma", label: he.rules.settingLabels.sty_sigma, step: 0.1, min: 0.5, max: 10 },
                { key: "sty_min_features", label: he.rules.settingLabels.sty_min_features, min: 1, max: 15 },
                { key: "area_window_h", label: he.rules.settingLabels.area_window_h, min: 1 },
                { key: "inc_window_h", label: he.rules.settingLabels.inc_window_h, min: 1 },
                { key: "inc_min_people", label: he.rules.settingLabels.inc_min_people, min: 2 },
                { key: "inc_threat_min", label: he.rules.settingLabels.inc_threat_min, min: 0, max: 10 },
              ]}
            />
          </>
        )}
      </div>
    </div>
  );
}
