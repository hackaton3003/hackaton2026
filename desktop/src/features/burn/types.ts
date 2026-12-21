// Track C (burn). Mirrors src-tauri/src/burn (spec docs/specs/track-C.md §5).

/** One week of one person's mail (spec §5.2). */
export interface WeekSummary {
  /** The Sunday, YYYY-MM-DD (BRN-2). */
  week_start: string;
  mail_count: number;
  unburned_count: number;
  already_burned: number;
  /** Upper bound of the unburned mails' payload: attachments plus the estimated .txt. */
  unburned_bytes: number;
  /** Discs the unburned mails need (BRN-6); 0 when everything is burned. */
  discs_needed: number;
  /** Payload and discs of the whole week, burned mail included: what a re-burn (BRN-5) takes. 0 if unknown. */
  all_bytes: number;
  all_discs: number;
  /** Set when the unburned mails can't be planned, e.g. "mail_too_large:<gmail_id>: ...". */
  plan_error: string | null;
  /** Set when the whole week can't be planned (a re-burn takes all of it). */
  all_plan_error: string | null;
  /** Set while the week is being burned over several discs: the next disc, as start_burn will number it. */
  next: NextDisc | null;
}

export interface NextDisc {
  disc_no: number;
  discs_total: number;
  mail_count: number;
  bytes: number;
}

/** What start_burn returns once burn.sh is running (spec §5.4). */
export interface BurnStarted {
  plan_id: string;
  /** 1-based: which disc of the week this is. */
  disc_no: number;
  discs_total: number;
  mail_count: number;
  bytes: number;
}

/** One burned disc, ok or bad (spec §5.6). */
export interface DiscRow {
  id: number;
  label: string;
  week_start: string;
  status: "ok" | "bad";
  burned_at: string;
  error: string | null;
  iso_sha256: string | null;
  mail_count: number;
}

export type BurnPhase = "staging" | "iso" | "burn" | "verify";
export const BURN_PHASES: readonly BurnPhase[] = ["staging", "iso", "burn", "verify"];

/** `plan_id` is `BurnStarted.plan_id` of the burn the event belongs to (CONTRACT §7). */
export interface BurnProgressEvent { plan_id: string; phase: BurnPhase; percent: number }
export interface BurnDoneEvent { plan_id: string; ok: boolean; disc_id: number | null; error: string | null }
