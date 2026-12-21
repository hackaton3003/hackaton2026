// Track C: typed wrappers around the burn commands and events (CONTRACT §7). Arguments are
// snake_case (commands use rename_all = "snake_case").
import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type { BurnDoneEvent, BurnProgressEvent, BurnStarted, DiscRow, WeekSummary } from "./types";

export const burnApi = {
  listWeeks: (email: string) => invoke<WeekSummary[]>("list_weeks", { email }),
  /** `verify_only`: the retry after reinsert_disc; the backend refuses it when no written disc waits. */
  startBurn: (email: string, week_start: string, label: string, confirm_reburn: boolean, verify_only = false) =>
    invoke<BurnStarted>("start_burn", { email, week_start, label, confirm_reburn, verify_only }),
  cancelBurn: () => invoke<void>("cancel_burn"),
  listDiscs: (email: string) => invoke<DiscRow[]>("list_discs", { email }),
};

export const burnEvents = {
  onProgress: (cb: (e: BurnProgressEvent) => void): Promise<UnlistenFn> =>
    listen<BurnProgressEvent>("burn://progress", (ev) => cb(ev.payload)),
  onDone: (cb: (e: BurnDoneEvent) => void): Promise<UnlistenFn> =>
    listen<BurnDoneEvent>("burn://done", (ev) => cb(ev.payload)),
};

/** BRN-3: Latin letters, digits and _, 1 to 16 characters (Windows shows at most 16). The same rule as start_burn and stage.py. */
export const LABEL_RE = /^[A-Za-z0-9_]{1,16}$/;

/** start_burn's answer when a re-burn needs the operator's one confirmation (BRN-5). */
export function reburnCount(err: string): number | null {
  const m = /^reburn_needs_confirm:(\d+)/.exec(err);
  return m ? Number(m[1]) : null;
}
