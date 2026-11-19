// Picked bars of a header chart carried over to the bars of a new profile (grid-bars.js, agent page): what the old bars
// held decides, never their places. Made-up bars: Polish cities, temperatures, dates and moments.
import test from 'node:test';
import assert from 'node:assert/strict';

import { carryPicked } from '../../../app/static/js/grid-bars.js';

test('a value bar goes to the new bar of the same value wherever it now stands; the rest to the rest', () => {
  const old = [{ value: 'Kraków', n: 9 }, { value: 'Łódź', n: 4 }, { n: 3, rest: true }];
  const now = [{ value: 'Gdańsk', n: 30 }, { value: 'Łódź', n: 21 }, { value: 'Kraków', n: 12 }, { n: 40, rest: true }];
  assert.deepEqual(carryPicked([old[0]], now), [2]);
  assert.deepEqual(carryPicked([old[0], old[1]], now), [1, 2]);
  assert.deepEqual(carryPicked([old[2]], now), [3]);
  assert.deepEqual(carryPicked([{ value: 'Poznań', n: 1 }], now), []);   // gone from the chart: let go
  assert.deepEqual(carryPicked([{ value: true, n: 2 }], [{ value: 'true', n: 1 }, { value: true, n: 5 }]), [1]);   // the type counts
  assert.deepEqual(carryPicked([{ value: 0, n: 2 }], [{ value: false, n: 1 }, { value: 0, n: 5 }]), [1]);
});

test('a range bar takes every new bar whose middle lies in it', () => {
  // the chart of the filtered rows had 10-wide bars; the whole table's chart has 5-wide bars from -10
  const picked = [{ lo: 20, hi: 30, n: 4 }];
  const now = [-10, -5, 0, 5, 10, 15, 20, 25, 30, 35].map((lo) => ({ lo, hi: lo + 5, n: 1 }));
  assert.deepEqual(carryPicked(picked, now), [6, 7]);   // 20-25 (middle 22.5) and 25-30 (27.5)
  assert.deepEqual(carryPicked([{ lo: 20, hi: 30 }, { lo: -10, hi: 0 }], now), [0, 1, 6, 7]);
  assert.deepEqual(carryPicked([{ lo: 100, hi: 200 }], now), []);
  // a coarser new chart (the rows of the whole table after Clear all): the bar that holds the picked range
  const coarse = [40, 60, 80, 100].map((lo) => ({ lo, hi: lo + 20 }));
  assert.deepEqual(carryPicked([{ lo: 60, hi: 70 }], coarse), [1]);
  assert.deepEqual(carryPicked([{ lo: 55, hi: 65 }], coarse), [1]);   // middle 60: the second bar's
  // a bar of one value (lo = hi) keeps the bar of that value, or goes to the new range that holds it
  assert.deepEqual(carryPicked([{ lo: 7, hi: 7 }], [{ lo: 7, hi: 7, n: 3 }, { lo: 8, hi: 8, n: 1 }]), [0]);
  const wide = [41, 57, 73, 89].map((lo) => ({ lo, hi: lo + 16 }));   // 41-57, 57-73, 73-89, 89-105
  assert.deepEqual(carryPicked([{ lo: 64, hi: 64 }], wide), [1]);
  assert.deepEqual(carryPicked([{ lo: 64, hi: 64 }, { lo: 120, hi: 120 }], wide), [1]);   // 120 is on no new bar
  assert.deepEqual(carryPicked([{ lo: 105, hi: 105 }], wide), [3]);   // the last bar holds its hi
  assert.deepEqual(carryPicked([{ lo: 57, hi: 57 }], wide), [1]);     // [lo, hi): 57 is the second bar's
  // decimals written as text in the profile
  assert.deepEqual(carryPicked([{ lo: '-1.5', hi: '0.5' }], [{ lo: '-2.5', hi: '-1.5' }, { lo: '-1.5', hi: '-0.5' }, { lo: '-0.5', hi: '0.5' }]), [1, 2]);
});

test('dates and moments are compared as moments', () => {
  const picked = [{ lo: '2026-03-01', hi: '2026-04-01', n: 31 }];
  const now = [{ lo: '2026-02-01', hi: '2026-02-15' }, { lo: '2026-02-15', hi: '2026-03-01' }, { lo: '2026-03-01', hi: '2026-03-15' },
    { lo: '2026-03-15', hi: '2026-04-01' }, { lo: '2026-04-01', hi: '2026-04-15' }];
  assert.deepEqual(carryPicked(picked, now), [2, 3]);
  const moments = [{ lo: '2026-03-08 00:00:00', hi: '2026-03-08 12:00:00' }, { lo: '2026-03-08 12:00:00', hi: '2026-03-09 00:00:00' }];
  assert.deepEqual(carryPicked([{ lo: '2026-03-08 06:00:00', hi: '2026-03-08 19:00:00' }], moments), [0, 1]);   // middles 06:00, 18:00
  assert.deepEqual(carryPicked([{ lo: '2026-03-08 06:00:00', hi: '2026-03-08 18:00:00' }], moments), [0, 1]);   // middle 12:00 is the second's
  assert.deepEqual(carryPicked([{ lo: '2026-03-08 10:00:00', hi: '2026-03-08 11:00:00' }], moments), [0]);   // inside the first, coarser bar
  assert.deepEqual(carryPicked([{ lo: '2026-03-09 10:00:00', hi: '2026-03-09 11:00:00' }], moments), []);
});

test('nothing picked, no new bars, or a chart of another kind: nothing carried', () => {
  assert.deepEqual(carryPicked([], [{ value: 'a' }]), []);
  assert.deepEqual(carryPicked([{ value: 'a' }], []), []);
  assert.deepEqual(carryPicked([{ value: 'a' }], [{ lo: 1, hi: 2 }]), []);
  assert.deepEqual(carryPicked([{ lo: 1, hi: 2 }], [{ value: 1.5 }]), []);
  assert.deepEqual(carryPicked([undefined, null], [{ value: 'a' }]), []);
});
