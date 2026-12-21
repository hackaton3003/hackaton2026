// BRN-13: the suggested disc label. Pure (no imports), so `node --experimental-strip-types --test
// src/features/burn/label.test.mjs` can run it.

/**
 * BRN-13: the suggested disc label W<NN>_<YYYY>: ISO 8601 week number and ISO year of the Monday in the
 * Sunday-to-Saturday week that starts on `sunday` (YYYY-MM-DD). Never derived from the person's name.
 */
export function suggestLabel(sunday: string): string {
  const [y, m, d] = sunday.split("-").map(Number);
  if (!y || !m || !d) return "";
  const thursdayOf = (t: Date) => {
    const x = new Date(t);
    x.setUTCDate(x.getUTCDate() - ((x.getUTCDay() + 6) % 7) + 3);
    return x;
  };
  const thursday = thursdayOf(new Date(Date.UTC(y, m - 1, d + 1))); // the Monday's week
  const isoYear = thursday.getUTCFullYear();
  const firstThursday = thursdayOf(new Date(Date.UTC(isoYear, 0, 4))); // week 1 holds January 4th
  const week = 1 + Math.round((thursday.getTime() - firstThursday.getTime()) / (7 * 86_400_000));
  return `W${String(week).padStart(2, "0")}_${isoYear}`;
}

/**
 * What the label field holds after the operator picks another week: the new week's suggestion when the
 * field is empty or still holds the previous suggestion (never edited), else what the operator typed.
 * `previous` is the suggestion made for the week picked before, read BEFORE it is replaced: the state
 * updater that calls this runs later, when a ref may already hold the new suggestion.
 */
export function labelAfterPick(current: string, previous: string, next: string): string {
  return current === "" || current === previous ? next : current;
}
