// Which panel the burn flow shows, and whether a week is a series. Pure (no imports), so
// `node --experimental-strip-types --test src/features/burn/flow.test.mjs` can run it.

/** The progress panel is shown while running and when done, and while a retry or "verify again" starts.
 * A first start stays on the form until start_burn answers: it may ask the one re-burn question (BRN-5)
 * or refuse, and the progress panel must not flash before that. */
export function showsProgress(status: string, retrying: boolean): boolean {
  return status === "running" || status === "done" || (status === "starting" && retrying);
}

/** The backend's "next disc" only matters for a real series (more than one disc): after a failed single
 * disc the week is a plain week again ("burn", with "include burned"), not "disc 1 of 1". */
export function seriesNext<T extends { discs_total: number }>(next: T | null | undefined): T | undefined {
  return next && next.discs_total > 1 ? next : undefined;
}

/** Is this progress/done event of the burn the store shows? Events carry the plan id of their burn.
 *  - once start_burn has answered (`startedPlan`), only that plan's events count;
 *  - before the answer, events are taken (burn.sh may report first), unless an abandoned start_burn call
 *    has not settled yet: its events could be shown as this burn's, so none are taken until it settles;
 *  - the plans of abandoned calls that did settle are dropped for good. */
export function acceptsEvent(o: {
  eventPlan: string;
  startedPlan: string | null;
  ignoredPlans: ReadonlySet<string>;
  abandonedPending: number;
}): boolean {
  if (o.ignoredPlans.has(o.eventPlan)) return false;
  if (o.startedPlan !== null) return o.startedPlan === o.eventPlan;
  return o.abandonedPending === 0;
}
