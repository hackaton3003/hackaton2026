// Run: node --experimental-strip-types --test src/features/burn/label.test.mjs   (from desktop/)
import assert from "node:assert/strict";
import test from "node:test";
import { labelAfterPick, suggestLabel } from "./label.ts";

test("BRN-13: ISO week and ISO year of the Monday of the Sunday-to-Saturday week", () => {
  assert.equal(suggestLabel("2026-11-29"), "W49_2026"); // the PRD's example
  assert.equal(suggestLabel("2026-12-06"), "W50_2026");
  assert.equal(suggestLabel("2024-12-29"), "W01_2025"); // the Monday is in ISO week 1 of the next year
  assert.equal(suggestLabel("2027-01-03"), "W01_2027");
  assert.equal(suggestLabel("2020-12-27"), "W53_2020");
  assert.equal(suggestLabel("2025-12-28"), "W01_2026");
  assert.equal(suggestLabel("nope"), "");
});

test("every suggestion obeys BRN-3 (Latin letters, digits and _, at most 16)", () => {
  for (let i = 0; i < 300; i++) {
    const d = new Date(Date.UTC(2024, 0, 7 + 7 * i)).toISOString().slice(0, 10);
    assert.match(suggestLabel(d), /^[A-Za-z0-9_]{1,16}$/);
  }
});

// What PersonBurnPanel does when a week is picked: read the previous suggestion, move the ref on, and
// let the state updater (which React runs later) decide with the value read before.
function picker() {
  let label = "";
  let suggested = "";
  return {
    get label() {
      return label;
    },
    type(text) {
      label = text;
    },
    pick(week) {
      const previous = suggested;
      const next = suggestLabel(week);
      suggested = next;
      const updater = (cur) => labelAfterPick(cur, previous, next);
      label = updater(label); // React calls the updater after pick() has returned: `suggested` is already `next`
    },
  };
}

test("picking week A then week B gives B's label", () => {
  const p = picker();
  p.pick("2026-11-29");
  assert.equal(p.label, "W49_2026");
  p.pick("2026-12-06");
  assert.equal(p.label, "W50_2026", "the suggestion follows the week while it is not edited");
  p.pick("2026-11-29");
  assert.equal(p.label, "W49_2026");
});

test("a label the operator typed is kept when another week is picked", () => {
  const p = picker();
  p.pick("2026-11-29");
  p.type("NOA_W49");
  p.pick("2026-12-06");
  assert.equal(p.label, "NOA_W49");
  p.type("");
  p.pick("2026-12-13");
  assert.equal(p.label, "W51_2026", "an emptied field is suggested again");
});

test("the old bug: comparing with the ref after it moved keeps the old week's label", () => {
  let suggested = "";
  let label = "";
  const pickOld = (week) => {
    const next = suggestLabel(week);
    const updater = (cur) => (cur === "" || cur === suggested ? next : cur); // suggested is read late
    suggested = next;
    label = updater(label);
  };
  pickOld("2026-11-29");
  pickOld("2026-12-06");
  assert.equal(label, "W49_2026", "stuck on week A: this is what the fix prevents");
});
