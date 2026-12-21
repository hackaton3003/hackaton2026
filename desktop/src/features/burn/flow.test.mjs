// Run: node --experimental-strip-types --test src/features/burn/flow.test.mjs   (from desktop/)
import assert from "node:assert/strict";
import test from "node:test";
import { seriesNext, showsProgress } from "./flow.ts";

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
