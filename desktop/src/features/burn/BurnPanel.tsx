// Track C: weeks + burn flow on the People detail (APP-3, BRN-1..8, PER-3; spec §6.1).
// The flow itself (starting, confirm, running, done) lives in store.ts, so it survives leaving the screen.
import { AlertTriangle, CheckCircle2, Disc3, Info, Loader2, RotateCcw, XCircle } from "lucide-react";
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { api } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { EmptyState, ErrorState, LoadingState } from "@/components/ui/states";
import { useAppStatus } from "@/hooks/useAppStatus";
import { useAsync } from "@/hooks/useAsync";
import { cn, formatBytes } from "@/lib/utils";
import { he } from "@/strings.he";
import { burnApi, LABEL_RE } from "./api";
import { badLabelChar, errorText, weekRange } from "./format";
import { showsProgress, seriesNext } from "./flow";
import { labelAfterPick, suggestLabel } from "./label";
import { burnStore, useBurnState, type BurnState } from "./store";
import { burnHe } from "./strings.he";
import { BURN_PHASES, type WeekSummary } from "./types";

const phaseIndex = (b: BurnState) => (b.phase ? BURN_PHASES.indexOf(b.phase) : 0);

/** Keyed by person, so nothing (label, selected week, loaded weeks) carries over to the next person. */
export function BurnPanel({ email }: { email: string }) {
  return <PersonBurnPanel key={email} email={email} />;
}

function PersonBurnPanel({ email }: { email: string }) {
  const { dataVersion, bump } = useAppStatus();
  const burn = useBurnState();
  const mine = burn.email === email;
  const people = useAsync(() => api.listPeople(), [dataVersion]);
  const weeks = useAsync(() => burnApi.listWeeks(email), [email, dataVersion]);
  const [selected, setSelected] = useState<string | null>(mine ? burn.week_start : null);
  const [label, setLabel] = useState(mine ? burn.label : "");
  const suggested = useRef<string>(""); // the last suggestion (BRN-13): replaced while the operator hasn't edited it
  const labelId = useId();

  // A finished burn changes which mails are burned: reload every screen once per burn.
  const seen = useRef(burn.finished);
  useEffect(() => {
    if (burn.finished !== seen.current) {
      seen.current = burn.finished;
      bump();
    }
  }, [burn.finished, bump]);

  const person = people.data?.find((p) => p.email === email);
  const named = !!person?.name?.trim();
  const active = burn.status === "starting" || burn.status === "running";
  // A retry or "verify again" starts from the progress panel and stays on it (no flash back to the form and
  // no lost focus). A first start stays on the form until start_burn answers: it may ask the one re-burn
  // question (BRN-5) or refuse, and the panel must not flash before that.
  const showProgress = mine && showsProgress(burn.status, burn.retrying);
  const busyElsewhere = !mine && (active || burn.status === "confirm");

  function closeResult() {
    burnStore.dismiss(); // the Close button unmounts: hand focus back to the label, not to <body>
    window.setTimeout(() => document.getElementById(labelId)?.focus(), 0);
  }

  function nextDisc() {
    burnStore.dismiss();
    const again = burn.week_start ? suggestLabel(burn.week_start) : "";
    suggested.current = again;
    setLabel(again); // the operator may edit it (BRN-13)
    window.setTimeout(() => document.getElementById(labelId)?.focus(), 0);
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Disc3 className="size-5" aria-hidden />
          {burnHe.title}
        </CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {people.error && <ErrorState message={`${he.errors.load}: ${errorText(people.error)}`} />}
        {people.data && !named && (
          <div role="note" className="flex flex-wrap items-center gap-2 rounded-md border border-urgency/40 bg-urgency/10 p-3 text-sm text-urgency">
            <AlertTriangle className="size-4 shrink-0" aria-hidden />
            <span>{burnHe.unnamed}</span>
            <Button
              size="sm"
              variant="outline"
              className="ms-auto"
              onClick={() => {
                const el = document.getElementById("person-name");
                el?.scrollIntoView({ block: "center" });
                el?.focus();
              }}
            >
              {burnHe.setName}
            </Button>
          </div>
        )}
        {busyElsewhere && (
          <p role="status" className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden />
            {burnHe.busyElsewhere} <bdi dir="ltr">{burn.email}</bdi>
            {burn.phase && <span>· {burnHe.phases[burn.phase]} <bdi>{burn.percent}%</bdi></span>}
          </p>
        )}

        {weeks.loading && !weeks.data ? (
          <LoadingState label={burnHe.loadingWeeks} />
        ) : weeks.error ? (
          <ErrorState message={`${he.errors.load}: ${errorText(weeks.error)}`} />
        ) : !weeks.data?.length ? (
          <EmptyState title={burnHe.noMail} className="p-4" />
        ) : (
          <WeekList
            weeks={weeks.data}
            selected={selected}
            locked={mine && burn.status !== "idle" && burn.status !== "refused"}
            onSelect={(w) => {
              setSelected(w);
              // the previous suggestion is read now: the updater below runs after the ref has moved on
              const previous = suggested.current;
              const next = suggestLabel(w);
              suggested.current = next;
              setLabel((cur) => labelAfterPick(cur, previous, next));
              if (mine && burn.status === "refused") burnStore.dismiss();
            }}
            detail={(w) =>
              showProgress ? (
                <BurnProgress burn={burn} onNext={nextDisc} onClose={closeResult} />
              ) : (
                <BurnForm
                  email={email}
                  week={w}
                  burn={burn}
                  named={named}
                  busyElsewhere={busyElsewhere}
                  label={label}
                  setLabel={setLabel}
                  labelId={labelId}
                />
              )
            }
          />
        )}
      </CardContent>
    </Card>
  );
}

function WeekList({ weeks, selected, locked, onSelect, detail }: {
  weeks: WeekSummary[];
  selected: string | null;
  locked: boolean;
  onSelect: (w: string) => void;
  detail: (w: WeekSummary) => ReactNode;
}) {
  const base = useId();
  const panelId = `${base}-panel`;
  const open = weeks.find((w) => w.week_start === selected);
  // The form sits below the scrolling list: bring it into view when a week is picked.
  useEffect(() => {
    if (selected) document.getElementById(panelId)?.scrollIntoView({ block: "nearest" });
  }, [selected, panelId]);
  return (
    <div className="flex flex-col gap-3">
    <fieldset className="flex max-h-[32rem] flex-col gap-2 overflow-y-auto">
      <legend className="mb-1 text-sm font-semibold">{burnHe.weeksLegend}</legend>
      {weeks.map((w) => {
        const on = w.week_start === selected;
        const errId = `${base}-${w.week_start}-err`;
        return (
          <div key={w.week_start} className={cn("rounded-md border", on ? "border-primary bg-primary/5" : "border-input")}>
            <label
              className={cn(
                "flex cursor-pointer flex-wrap items-center gap-x-3 gap-y-1 rounded-md p-3 transition-colors duration-150 hover:bg-muted",
                "has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-ring",
                "has-[:disabled]:cursor-not-allowed has-[:disabled]:opacity-60 has-[:disabled]:hover:bg-transparent",
              )}
            >
              <input
                type="radio"
                name={`${base}-week`}
                className="size-4 accent-[var(--color-primary)]"
                checked={on}
                disabled={locked && !on}
                onChange={() => onSelect(w.week_start)}
                aria-describedby={w.plan_error ? errId : undefined}
                aria-controls={on ? panelId : undefined}
              />
              <bdi className="font-semibold tabular-nums">{weekRange(w.week_start)}</bdi>
              <span className="text-sm text-muted-foreground">{burnHe.mails(w.mail_count)}</span>
              {w.unburned_count > 0 ? (
                <>
                  <Badge variant="warn">{burnHe.unburned(w.unburned_count)}</Badge>
                  <bdi className="text-sm tabular-nums text-muted-foreground">{formatBytes(w.unburned_bytes)}</bdi>
                  {w.discs_needed > 1 && <Badge variant="outline">{burnHe.discs(w.discs_needed)}</Badge>}
                </>
              ) : (
                <Badge variant="ok">
                  <CheckCircle2 className="size-3" aria-hidden />
                  {burnHe.allBurned}
                </Badge>
              )}
              {w.plan_error && (
                <span id={errId} className="flex basis-full items-center gap-1 text-sm text-threat">
                  <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
                  {errorText(w.plan_error)}
                </span>
              )}
            </label>
          </div>
        );
      })}
    </fieldset>
    {/* outside the scrolling list, so the form and the progress never scroll away with the weeks */}
    {open && (
      // keyed: the form's own state (label check, "include burned") never carries over to another week
      <div key={open.week_start} id={panelId} className="rounded-md border border-primary bg-primary/5 p-3">
        {detail(open)}
      </div>
    )}
    </div>
  );
}

/** True once a start has waited 20 s for start_burn's answer (a hung command). */
function useNoAnswer(starting: boolean): boolean {
  const [noAnswer, setNoAnswer] = useState(false);
  useEffect(() => {
    setNoAnswer(false);
    if (!starting) return;
    const t = window.setTimeout(() => setNoAnswer(true), 20_000);
    return () => window.clearTimeout(t);
  }, [starting]);
  return noAnswer;
}

/** The "no answer" notice with the way back (burnStore.abandon): on the form and on the progress panel. */
function NoAnswerNotice() {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-2 text-sm text-urgency">
      <AlertTriangle className="size-4 shrink-0" aria-hidden />
      <span>{burnHe.noAnswer}</span>
      <Button size="sm" variant="outline" onClick={() => burnStore.abandon()}>{burnHe.backToForm}</Button>
    </div>
  );
}

function BurnForm({ email, week, burn, named, busyElsewhere, label, setLabel, labelId: id }: {
  email: string;
  week: WeekSummary;
  burn: BurnState;
  named: boolean;
  busyElsewhere: boolean;
  label: string;
  setLabel: (s: string) => void;
  labelId: string;
}) {
  // B's Button and Input don't forward refs: focus moves by id.
  const focus = (suffix: string) => document.getElementById(`${id}-${suffix}`)?.focus();
  const mine = burn.email === email && burn.week_start === week.week_start;
  const confirming = mine && burn.status === "confirm";
  const starting = mine && burn.status === "starting";
  const [includeBurned, setIncludeBurned] = useState(false);
  const [askInclude, setAskInclude] = useState(false); // the BRN-5 question for the tick box
  // While a week is burned over several discs the backend knows the next one (numbering and size).
  // A series is only a series with more than one disc: after a failed single disc the week is a plain
  // week again (the form says "burn", not "disc 1 of 1", and "include burned" is offered).
  const next = seriesNext(week.next);
  const canInclude = week.already_burned > 0 && week.unburned_count > 0 && !next;
  const whole = !next && ((canInclude && includeBurned) || week.unburned_count === 0);
  // What this burn takes: the next disc of a running series, the whole week for a re-burn, else what is
  // not burned yet.
  const taking = next
    ? { mails: next.mail_count, bytes: next.bytes, discs: next.discs_total }
    : whole
      ? { mails: week.mail_count, bytes: week.all_bytes, discs: week.all_discs }
      : { mails: week.unburned_count, bytes: week.unburned_bytes, discs: week.discs_needed };
  const planError = whole ? week.all_plan_error : week.plan_error;
  const bad = label === "" ? null : badLabelChar(label);
  const valid = LABEL_RE.test(label);
  const asking = confirming || askInclude;

  useEffect(() => {
    if (asking) focus("yes");
  }, [asking]);
  // start_burn said no: the form is still here with what the operator set (label, "include burned"); the
  // focus goes back to the button that was pressed, next to the error.
  const refused = mine && burn.status === "refused";
  // start_burn never answers (a hung command): after a while the form says so and lets the operator go back
  const noAnswer = useNoAnswer(starting);
  useEffect(() => {
    // a refused "verify again" has its own button (the written disc still waits); else the Burn button
    if (refused) focus(burn.retrying && burn.verify_only ? "verify" : "submit");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refused]);

  function noReburn() {
    // Only this form's question: dismiss() would also wipe another person's finished result.
    if (askInclude) setAskInclude(false);
    else burnStore.dismiss();
    window.setTimeout(() => focus("submit"), 0);
  }
  function yesReburn() {
    setAskInclude(false);
    void burnStore.start(email, week.week_start, confirming ? burn.label : label, true);
  }

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        // PER-3, BRN-3: the disabled button is not the only guard (start_burn checks again in Rust).
        if (!valid || !named || busyElsewhere || planError) return;
        // Including burned mail is a re-burn: the one BRN-5 question comes first.
        if (canInclude && includeBurned) setAskInclude(true);
        else void burnStore.start(email, week.week_start, label, false);
      }}
    >
      <p className="flex flex-wrap items-center gap-x-2 text-sm text-muted-foreground">
        <bdi className="tabular-nums">{weekRange(week.week_start)}</bdi>
        <span aria-hidden>·</span>
        <span>{burnHe.mails(taking.mails)}</span>
        {taking.bytes > 0 && (
          <>
            <span aria-hidden>·</span>
            <bdi className="tabular-nums">{formatBytes(taking.bytes)}</bdi>
          </>
        )}
        {taking.discs > 1 && (
          <>
            <span aria-hidden>·</span>
            <span>{burnHe.discs(taking.discs)}</span>
          </>
        )}
      </p>

      {whole && week.all_plan_error && (
        <ErrorState message={`${burnHe.reburnPlanFailed}: ${errorText(week.all_plan_error)}`} />
      )}
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={id}>{burnHe.label}</Label>
        <Input
          id={id}
          dir="ltr"
          className="max-w-xs font-mono"
          value={label}
          maxLength={16}
          autoComplete="off"
          spellCheck={false}
          disabled={starting || asking}
          onChange={(e) => setLabel(e.target.value)}
          aria-invalid={bad !== null}
          aria-describedby={bad !== null ? `${id}-err ${id}-hint` : `${id}-hint`}
        />
        {bad !== null && (
          <p id={`${id}-err`} className="flex items-center gap-1 text-xs text-threat">
            <AlertTriangle className="size-3.5 shrink-0" aria-hidden />
            {burnHe.labelBadChar("")}
            <bdi className="font-mono">{bad === " " ? "␠" : bad}</bdi>
          </p>
        )}
        <p id={`${id}-hint`} className="text-xs text-muted-foreground">
          {burnHe.labelHint} <bdi className="font-mono">{burnHe.labelExample}</bdi> {burnHe.labelSuggested}
        </p>
      </div>
      {canInclude && (
        <div className="flex flex-col gap-0.5">
          <label className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              className="size-4 accent-[var(--color-primary)]"
              checked={includeBurned}
              disabled={starting || asking}
              onChange={(e) => setIncludeBurned(e.target.checked)}
            />
            {burnHe.includeBurned(week.already_burned)}
          </label>
          <span className="ps-6 text-xs text-muted-foreground">{burnHe.includeBurnedHint}</span>
        </div>
      )}
      <p className="text-sm text-muted-foreground">{burnHe.insertBlank}</p>

      {asking ? (
        <div
          role="alertdialog"
          aria-labelledby={`${id}-rb`}
          aria-describedby={`${id}-rbd`}
          className="flex flex-col gap-3 rounded-md border border-urgency/40 bg-urgency/10 p-3"
          onKeyDown={(e) => {
            if (e.key === "Escape") noReburn();
          }}
        >
          <p id={`${id}-rb`} className="text-sm font-semibold">
            {burnHe.reburnQuestion(week.already_burned)}
          </p>
          <p id={`${id}-rbd`} className="text-sm text-muted-foreground">{burnHe.reburnHint}</p>
          <div className="flex gap-2">
            <Button id={`${id}-yes`} onClick={yesReburn}>
              {burnHe.reburnYes}
            </Button>
            <Button variant="outline" onClick={noReburn}>{he.common.cancel}</Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            id={`${id}-submit`}
            type="submit"
            disabled={!named || !valid || busyElsewhere || starting || !!planError}
          >
            {starting ? <Loader2 className="animate-spin" aria-hidden /> : <Disc3 aria-hidden />}
            {starting
              ? burnHe.starting
              : next
                ? burnHe.burnDisc(next.disc_no, next.discs_total)
                : week.unburned_count === 0
                  ? taking.discs > 1 ? burnHe.burnDisc(1, taking.discs) : burnHe.reburn
                  : taking.discs > 1
                    ? burnHe.burnDisc(1, taking.discs)
                    : burnHe.burn}
          </Button>
          {busyElsewhere && <span className="text-sm text-muted-foreground">{burnHe.reasons.busy}</span>}
        </div>
      )}
      {starting && noAnswer && <NoAnswerNotice />}
      {mine && burn.status === "refused" && (
        <div className="flex flex-col gap-2">
          <ErrorState message={`${burnHe.startFailed}: ${errorText(burn.error)}`} />
          {burn.retrying && burn.verify_only && (
            // a refused "verify again": the written disc still waits, and its button is gone with the panel
            <div className="flex flex-wrap items-center gap-2 text-sm">
              <span>{burnHe.stillUnverified}</span>
              <Button
                id={`${id}-verify`}
                size="sm"
                onClick={() => void burnStore.start(email, week.week_start, burn.label, burn.confirm_reburn, true, true)}
              >
                <RotateCcw aria-hidden />
                {burnHe.verifyAgain}
              </Button>
            </div>
          )}
        </div>
      )}
    </form>
  );
}

function BurnProgress({ burn, onNext, onClose }: { burn: BurnState; onNext: () => void; onClose: () => void }) {
  const [cancelling, setCancelling] = useState(false);
  const [askCancel, setAskCancel] = useState(false);
  const [cancelError, setCancelError] = useState<string | null>(null);
  const resultRef = useRef<HTMLParagraphElement>(null);
  const stepsRef = useRef<HTMLOListElement>(null);
  const starting = burn.status === "starting";
  const noAnswer = useNoAnswer(starting);
  const current = phaseIndex(burn);
  const done = burn.status === "done";
  const ok = done && burn.result?.ok === true;
  const err = burn.result?.error ?? null;
  // burn.sh prints "burn 0" before its blank-disc check, so no_blank_disc never wrote anything.
  const wrote = current >= BURN_PHASES.indexOf("burn") && err !== "no_blank_disc";
  const more = burn.started ? burn.started.disc_no < burn.started.discs_total : false;

  useEffect(() => {
    if (done) resultRef.current?.focus();
  }, [done]);
  // A retry replaces the result (and the button that was pressed): focus moves to the steps, not <body>.
  useEffect(() => {
    if (starting) stepsRef.current?.focus();
  }, [starting]);

  async function cancel() {
    setAskCancel(false);
    setCancelling(true);
    setCancelError(null);
    try {
      await burnApi.cancelBurn();
    } catch (e) {
      setCancelError(errorText(String(e)));
      setCancelling(false);
    }
  }

  // Close on the "disc not verified yet" notice: the backend lets the waiting disc go, so a later burn of
  // the same week starts a new disc and never silently verifies the old one.
  const onCloseWaiting = async () => {
    setCancelError(null);
    try {
      await burnApi.cancelBurn();
      onClose();
    } catch (e) {
      // not released: the notice stays, so the operator isn't told the disc is gone when it is not
      setCancelError(errorText(String(e)));
    }
  };

  const retry = (verifyOnly = false) => {
    if (burn.email && burn.week_start) {
      void burnStore.start(burn.email, burn.week_start, burn.label, burn.confirm_reburn, verifyOnly, true);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      {burn.started && burn.started.discs_total > 1 && (
        <p className="text-sm font-semibold">{burnHe.burnDisc(burn.started.disc_no, burn.started.discs_total)}</p>
      )}
      <span role="status" className="sr-only">
        {!done && burn.phase ? burnHe.phaseOf(current + 1, BURN_PHASES.length, burnHe.phases[burn.phase]) : ""}
      </span>
      <ol ref={stepsRef} tabIndex={-1} aria-label={burnHe.stepsLabel} className="flex flex-col gap-2 outline-none">
        {BURN_PHASES.map((p, i) => {
          const finished = ok || i < current;
          const activeStep = !done && i === current;
          const failedStep = done && !ok && i === current;
          return (
            <li key={p} className="flex flex-col gap-1">
              <div className="flex items-center gap-2 text-sm">
                {finished ? (
                  <CheckCircle2 className="size-4 text-ok" aria-hidden />
                ) : activeStep ? (
                  <Loader2 className="size-4 animate-spin text-primary" aria-hidden />
                ) : failedStep ? (
                  <XCircle className="size-4 text-threat" aria-hidden />
                ) : (
                  <span className="size-4 rounded-full border border-border" aria-hidden />
                )}
                <span className={cn(activeStep ? "font-semibold" : "text-muted-foreground")}>{burnHe.phases[p]}</span>
                {activeStep && <bdi className="ms-auto text-xs tabular-nums text-muted-foreground">{burn.percent}%</bdi>}
              </div>
              {activeStep && (
                <div
                  role="progressbar"
                  aria-label={burnHe.phases[p]}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  aria-valuenow={burn.percent}
                  aria-valuetext={`${burn.percent}%`}
                  className="h-1.5 overflow-hidden rounded-full bg-muted"
                >
                  <div className="h-full bg-primary transition-[width] duration-300" style={{ width: `${burn.percent}%` }} />
                </div>
              )}
            </li>
          );
        })}
      </ol>

      {!done && (
        <div className="flex flex-col gap-2">
          {askCancel ? (
            <div role="alertdialog" aria-labelledby="burn-cancel-q" className="flex flex-col gap-2 rounded-md border border-threat/40 bg-threat/10 p-3"
              onKeyDown={(e) => e.key === "Escape" && setAskCancel(false)}>
              <p id="burn-cancel-q" className="text-sm font-semibold">{burnHe.cancelRuins}</p>
              <div className="flex gap-2">
                <Button size="sm" variant="destructive" onClick={() => void cancel()}>{burnHe.cancelYes}</Button>
                <Button size="sm" variant="outline" autoFocus onClick={() => setAskCancel(false)}>{burnHe.keepBurning}</Button>
              </div>
            </div>
          ) : (
            <div className="flex items-center gap-3">
              <span className="text-sm text-muted-foreground">{burnHe.burning}</span>
              <Button
                size="sm"
                variant="outline"
                className="ms-auto border-threat/40 text-threat"
                disabled={cancelling || starting}
                onClick={() => (burn.phase === "burn" ? setAskCancel(true) : void cancel())}
              >
                {cancelling ? burnHe.cancelling : burnHe.cancelBurn}
              </Button>
            </div>
          )}
          {cancelError && <ErrorState message={cancelError} />}
          {starting && noAnswer && <NoAnswerNotice />}
        </div>
      )}

      {ok && (
        <div className="flex flex-col gap-2">
          <p ref={resultRef} tabIndex={-1} className="flex items-center gap-2 text-sm font-semibold text-ok outline-none">
            <CheckCircle2 className="size-4" aria-hidden />
            {burnHe.okDone}
          </p>
          {more && <p className="text-sm">{burnHe.nextDisc}</p>}
          <div className="flex gap-2">
            {more && burn.started && (
              <Button size="sm" onClick={onNext}>
                <Disc3 aria-hidden />
                {burnHe.nextDiscButton(burn.started.disc_no + 1, burn.started.discs_total)}
              </Button>
            )}
            <Button size="sm" variant="outline" onClick={onClose}>{burnHe.close}</Button>
          </div>
        </div>
      )}

      {done && err === "reinsert_disc" && (
        <div role="status" className="flex flex-col gap-2 rounded-md border border-urgency/40 bg-urgency/10 p-3">
          <p ref={resultRef} tabIndex={-1} className="flex items-center gap-2 text-sm font-semibold text-urgency outline-none">
            <AlertTriangle className="size-4" aria-hidden />
            {burnHe.reinsertTitle}
          </p>
          <p className="text-sm">{burnHe.reinsertHint}</p>
          <p id="burn-close-note" className="text-sm text-muted-foreground">{burnHe.closeUnverifiedNote}</p>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => retry(true)}>
              <RotateCcw aria-hidden />
              {burnHe.verifyAgain}
            </Button>
            <Button
              size="sm"
              variant="outline"
              aria-describedby="burn-close-note"
              onClick={() => void onCloseWaiting()}
            >
              {burnHe.closeUnverified}
            </Button>
          </div>
          {cancelError && <ErrorState message={cancelError} />}
        </div>
      )}

      {done && !ok && err === "cancelled" && !wrote && (
        <div className="flex flex-col gap-2">
          <p ref={resultRef} tabIndex={-1} className="flex items-center gap-2 text-sm font-semibold outline-none">
            <Info className="size-4" aria-hidden />
            {burnHe.cancelled}
          </p>
          <Button size="sm" variant="outline" className="self-start" onClick={onClose}>{burnHe.close}</Button>
        </div>
      )}

      {done && !ok && err !== "reinsert_disc" && !(err === "cancelled" && !wrote) && (
        <div role="alert" className="flex flex-col gap-2">
          <p ref={resultRef} tabIndex={-1} className="text-sm font-semibold text-threat outline-none">
            {burnHe.failed}: {errorText(err)}
          </p>
          <p className="text-sm text-muted-foreground">
            {err === "no_blank_disc" ? burnHe.noBlankHint : wrote ? burnHe.failedNote : burnHe.notWritten}
          </p>
          <div className="flex gap-2">
            <Button size="sm" onClick={() => retry()}>
              <RotateCcw aria-hidden />
              {wrote ? burnHe.retry : burnHe.retrySameDisc}
            </Button>
            <Button size="sm" variant="outline" onClick={onClose}>{burnHe.close}</Button>
          </div>
        </div>
      )}
    </div>
  );
}
