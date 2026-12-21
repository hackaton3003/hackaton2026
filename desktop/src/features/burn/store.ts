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
  /** Counts finished burns, so lists reload once per burn. */
  finished: number;
  /**
   * The discs of one week, numbered as the first one was: after disc 1 of 2 the next is "2 of 2", not
   * "1 of 1" (the week's list only counts what is left). Survives dismiss; ends with the last disc,
   * or when another person or week is burned.
   */
  series: { email: string; week_start: string; next_no: number; total: number } | null;
}

const IDLE: Omit<BurnState, "finished" | "series"> = {
  status: "idle", email: null, week_start: null, label: "", confirm_reburn: false, reburn_n: 0, error: null,
  started: null, phase: null, percent: 0, result: null,
};

let state: BurnState = { ...IDLE, finished: 0, series: null };
const subscribers = new Set<() => void>();
let listening = false;
// Each start() call gets a generation: answers to an older call are dropped. Events carry the plan_id
// of their burn (CONTRACT §7): once start_burn has answered, an event of another plan is dropped.
// Before that answer, events are taken while the call is in flight, and start_burn's refusal wins.
let generation = 0;
const mine = (planId: string) => state.started === null || state.started.plan_id === planId;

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
    const s = state.started;
    const more = e.ok && s !== null && s.disc_no < s.discs_total && state.email && state.week_start;
    set({
      status: "done",
      result: e,
      finished: state.finished + 1,
      series: more
        ? { email: state.email!, week_start: state.week_start!, next_no: s.disc_no + 1, total: s.discs_total }
        : e.ok ? null : state.series,
    });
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
  async start(email: string, week_start: string, label: string, confirm_reburn: boolean, verifyOnly = false) {
    if (active()) return;
    const gen = ++generation;
    const current = () => gen === generation && state.email === email && state.week_start === week_start;
    const series = state.series?.email === email && state.series.week_start === week_start ? state.series : null;
    // Verifying again: staging, ISO and burn are behind us, so they show as done from the start.
    set({ ...IDLE, status: "starting", email, week_start, label, confirm_reburn, series, ...(verifyOnly ? { phase: "verify" as const } : {}) });
    try {
      const s = await burnApi.startBurn(email, week_start, label, confirm_reburn);
      if (current()) set({ started: s, status: state.status === "starting" ? "running" : state.status });
    } catch (e) {
      if (!current()) return;
      const err = errText(e);
      const n = reburnCount(err);
      if (n !== null && !confirm_reburn) set({ status: "confirm", reburn_n: n });
      else set({ status: "refused", error: err });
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
