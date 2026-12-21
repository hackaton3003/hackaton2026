// Track C: the one burn flow, shared by every BurnPanel (one burner, BRN-3). It lives outside React,
// so a burn keeps its state when the operator leaves the People screen and comes back, and Retry
// works from what the store holds, not from a component's local state.
//
//   idle -> starting -> running -> done
//              |  \-> confirm (BRN-5: start_burn asked for the one re-burn confirmation)
//              \----> refused (start_burn said no; nothing runs)
import { useSyncExternalStore } from "react";
import { errText } from "@/api";
import { burnApi, burnEvents, reburnCount } from "./api";
import { acceptsEvent } from "./flow";
import type { BurnDoneEvent, BurnPhase, BurnStarted } from "./types";

export type BurnStatus = "idle" | "starting" | "confirm" | "refused" | "running" | "done";

export interface BurnState {
  status: BurnStatus;
  email: string | null;
  week_start: string | null;
  label: string;
  confirm_reburn: boolean;
  /** status "confirm": how many of the mails are already burned. */
  reburn_n: number;
  /** status "refused": start_burn's error. */
  error: string | null;
  started: BurnStarted | null;
  phase: BurnPhase | null;
  percent: number;
  result: BurnDoneEvent | null;
  /** The start was "verify again" (the disc is already written). */
  verify_only: boolean;
  /** The start came from the progress panel (Retry, verify again): it stays on the panel, not the form. */
  retrying: boolean;
  /** Counts finished burns, so lists reload once per burn. */
  finished: number;
}

const IDLE: Omit<BurnState, "finished"> = {
  status: "idle", email: null, week_start: null, label: "", confirm_reburn: false, reburn_n: 0, error: null,
  started: null, phase: null, percent: 0, result: null, retrying: false, verify_only: false,
};

let state: BurnState = { ...IDLE, finished: 0 };
const subscribers = new Set<() => void>();
let listening = false;
// Each start() call gets a generation: answers to an older call are dropped. Events carry the plan_id
// of their burn (CONTRACT §7): once start_burn has answered, an event of another plan is dropped.
// Before that answer, events are taken while the call is in flight, and start_burn's refusal wins.
let generation = 0;
// start_burn calls the operator gave up waiting for (abandon): until one settles its events can't be told
// from the next burn's, so none are taken before the new answer; once it settles its plan is ignored.
let inflight: Promise<unknown> | null = null;
let abandonedPending = 0;
const ignoredPlans = new Set<string>();
const mine = (planId: string) =>
  acceptsEvent({ eventPlan: planId, startedPlan: state.started?.plan_id ?? null, ignoredPlans, abandonedPending });

function set(next: Partial<BurnState>) {
  state = { ...state, ...next };
  subscribers.forEach((f) => f());
}

const active = () => state.status === "starting" || state.status === "running";

function listenOnce() {
  if (listening) return;
  listening = true;
  // burn.sh may report before start_burn's answer arrives, so "starting" takes events too.
  void burnEvents.onProgress((e) => {
    if (active() && mine(e.plan_id)) set({ status: "running", phase: e.phase, percent: Math.max(0, Math.min(100, Math.round(e.percent))) });
  });
  void burnEvents.onDone((e) => {
    if (!active() || !mine(e.plan_id)) return;
    set({ status: "done", result: e, finished: state.finished + 1 });
  });
}

export const burnStore = {
  get: () => state,
  subscribe(f: () => void) {
    listenOnce();
    subscribers.add(f);
    return () => {
      subscribers.delete(f);
    };
  },
  /** `verifyOnly`: the retry after reinsert_disc, which only reads the written disc back. */
  async start(email: string, week_start: string, label: string, confirm_reburn: boolean, verifyOnly = false, retrying = false) {
    if (active()) return;
    const gen = ++generation;
    const current = () => gen === generation && state.email === email && state.week_start === week_start;
    // Verifying again: staging, ISO and burn are behind us, so they show as done from the start.
    set({ ...IDLE, status: "starting", email, week_start, label, confirm_reburn, retrying, verify_only: verifyOnly, ...(verifyOnly ? { phase: "verify" as const } : {}) });
    try {
      const call = burnApi.startBurn(email, week_start, label, confirm_reburn, verifyOnly);
      inflight = call;
      const s = await call;
      if (current()) set({ started: s, status: state.status === "starting" ? "running" : state.status });
    } catch (e) {
      if (!current()) return;
      const err = errText(e);
      const n = reburnCount(err);
      if (n !== null && !confirm_reburn) set({ status: "confirm", reburn_n: n });
      else set({ status: "refused", error: err });
    }
  },
  /** `start_burn` has not answered for a long time: give up waiting and go back to the form. Anything the
   * backend still does is reported by its events, which a new start() then takes again. */
  abandon() {
    if (state.status === "starting") {
      generation++;
      if (inflight) {
        abandonedPending++;
        void inflight
          .then((s) => ignoredPlans.add((s as { plan_id: string }).plan_id))
          .catch(() => undefined)
          .finally(() => {
            abandonedPending--;
          });
      }
      set({ ...IDLE });
    }
  },
  /** Back to idle: the operator closed the result, or said no to the re-burn question. */
  dismiss() {
    if (!active()) {
      generation++;
      set({ ...IDLE });
    }
  },
};

export function useBurnState(): BurnState {
  return useSyncExternalStore(burnStore.subscribe, burnStore.get);
}
