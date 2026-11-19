// Picked bars of a header's small chart when the chart is drawn again from a new profile (agent page). Pure; tests
// tests/verification/js/grid-bars.test.mjs.
//
//   carryPicked(picked, items) -> [index into items]   the new bars that hold what the picked old bars held:
//     a bar of a value (text, yes / no ...)   the new bar of the same value
//     "the rest" bar                          the new rest bar
//     a bar of a range [lo, hi)               every new range bar whose middle lies in a picked range, or that holds the
//                                             middle of a picked range (numbers, and dates / date-times as
//                                             "YYYY-MM-DD[ HH:MM:SS]")
//     a bar of one value (lo = hi)            the new bar that holds that value (the last bar holds its hi too)
//   Nothing found: [] (the pick is let go).
//
// Why: a bar picked right after the rows changed (Clear all of the preview filters) stood on the chart of the rows
// before; the new chart has other bars, and the pick used to go with the old ones (.build/defects-finish.md 11).

const same = (a, b) => a === b || (a !== null && b !== null && a !== undefined && b !== undefined && typeof a === typeof b && String(a) === String(b));

function numberOf(value) {
  if (typeof value === 'number') return value;
  if (typeof value !== 'string' || value === '') return NaN;
  const plain = Number(value);
  if (!Number.isNaN(plain)) return plain;
  return Date.parse(value.includes(' ') ? value.replace(' ', 'T') + 'Z' : `${value}T00:00:00Z`);
}

const isRange = (bar) => bar && bar.lo !== undefined && bar.hi !== undefined;

export function carryPicked(picked, items) {
  const was = (picked || []).filter(Boolean);
  const now = items || [];
  if (!was.length || !now.length) return [];
  const ranges = was.filter(isRange).map((bar) => [numberOf(bar.lo), numberOf(bar.hi)]).filter(([lo, hi]) => !Number.isNaN(lo) && !Number.isNaN(hi));
  const values = was.filter((bar) => bar.value !== undefined);
  const rest = was.some((bar) => bar.rest);
  const out = [];
  now.forEach((bar, i) => {
    if (bar.rest) {
      if (rest) out.push(i);
    } else if (isRange(bar)) {
      const lo = numberOf(bar.lo);
      const hi = numberOf(bar.hi);
      const mid = (lo + hi) / 2;
      const last = i === now.length - 1 || !isRange(now[i + 1]);
      // a picked bar of one value (lo = hi: few values, one bar each) goes to the new bar that holds that value
      const holds = (v) => (lo === hi ? v === lo : v >= lo && (v < hi || (last && v === hi)));
      // its middle lies in a picked range, or the middle of a picked range lies in it (a coarser new chart)
      if (ranges.some(([a, b]) => (a === b ? holds(a) : (mid >= a && mid < b) || holds((a + b) / 2)))) out.push(i);
    } else if (bar.value !== undefined && values.some((old) => same(old.value, bar.value))) {
      out.push(i);
    }
  });
  return out;
}
