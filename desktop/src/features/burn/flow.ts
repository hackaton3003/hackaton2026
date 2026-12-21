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
