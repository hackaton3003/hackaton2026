// Run: node --experimental-strip-types --test src/features/burn/flow.test.mjs   (from desktop/)
import assert from "node:assert/strict";
import test from "node:test";
import { acceptsEvent, seriesNext, showsProgress } from "./flow.ts";

test("a first start stays on the form until start_burn answers", () => {
  assert.equal(showsProgress("starting", false), false, "no flash before the re-burn question or a refusal");
  assert.equal(showsProgress("confirm", false), false);
  assert.equal(showsProgress("refused", false), false);
  assert.equal(showsProgress("idle", false), false);
});

test("a retry or verify-again stays on the progress panel", () => {
  assert.equal(showsProgress("starting", true), true, "no flash back to the form");
  assert.equal(showsProgress("running", false), true);
  assert.equal(showsProgress("done", false), true);
  assert.equal(showsProgress("refused", true), false, "a refused retry shows the form and its error");
});

test("only a series of more than one disc counts as a series", () => {
  assert.equal(seriesNext({ disc_no: 1, discs_total: 1 }), undefined, "a failed single disc: not 'disc 1 of 1'");
  assert.equal(seriesNext(null), undefined);
  assert.equal(seriesNext(undefined), undefined);
  const two = { disc_no: 2, discs_total: 3 };
  assert.equal(seriesNext(two), two);
});

test("events of an abandoned start_burn are not shown as the next burn's", () => {
  const none = new Set();
  const base = { ignoredPlans: none, abandonedPending: 0 };
  assert.equal(acceptsEvent({ ...base, eventPlan: "p1", startedPlan: null }), true, "before the answer: taken");
  assert.equal(acceptsEvent({ ...base, eventPlan: "p2", startedPlan: "p1" }), false, "another plan after the answer");
  assert.equal(acceptsEvent({ ...base, eventPlan: "p1", startedPlan: "p1" }), true);
  // a call was abandoned and has not settled: nothing is taken before the new answer
  assert.equal(acceptsEvent({ ...base, abandonedPending: 1, eventPlan: "old", startedPlan: null }), false);
  // the new burn answered: its own events pass, the abandoned one's do not
  assert.equal(acceptsEvent({ ...base, abandonedPending: 1, eventPlan: "new", startedPlan: "new" }), true);
  assert.equal(acceptsEvent({ ...base, abandonedPending: 1, eventPlan: "old", startedPlan: "new" }), false);
  // the abandoned call settled with plan "old": it is dropped for good, whatever happens next
  const ignored = new Set(["old"]);
  assert.equal(acceptsEvent({ ignoredPlans: ignored, abandonedPending: 0, eventPlan: "old", startedPlan: null }), false);
  assert.equal(acceptsEvent({ ignoredPlans: ignored, abandonedPending: 0, eventPlan: "new", startedPlan: null }), true);
});
