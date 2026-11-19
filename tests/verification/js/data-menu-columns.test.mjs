// The add menu's columns (views/data/menu-columns.js) and where it opens (views/data/add-place.js).
// Every expected split and position is worked out by hand in the comments.
import test from 'node:test';
import assert from 'node:assert/strict';
import { columnCount, splitGroups, splitItems } from '../../../app/static/js/views/data/menu-columns.js';
import { bandOf, placeMenu, LEAST } from '../../../app/static/js/views/data/add-place.js';

test('columns of at least 150 px with 8 px between, at most 5', () => {
  assert.equal(columnCount(844), 5);        // (844 + 8) / 158 = 5.39
  assert.equal(columnCount(780), 4);        // 788 / 158 = 4.99
  assert.equal(columnCount(358), 2);        // 366 / 158 = 2.3
  assert.equal(columnCount(100), 1);
  assert.equal(columnCount(0), 1);
  assert.equal(columnCount(5000), 5);
});

test('groups stay whole and in order; the tallest column is as short as it can be', () => {
  // sizes 4 3 5 2 6 in 2 columns: [4 3 5] = 12 | [2 6] = 8, or [4 3] = 7 | [5 2 6] = 13: the first, 12
  assert.deepEqual(splitGroups([4, 3, 5, 2, 6], 2), [[0, 3], [3, 5]]);
  // in 3 columns: [4 3] 7 | [5 2] 7 | [6] 6 -> tallest 7 (any split with a column of 4+3+... is taller)
  assert.deepEqual(splitGroups([4, 3, 5, 2, 6], 3), [[0, 2], [2, 4], [4, 5]]);
  // a large last group sits alone at the end; the small one before it never goes across two columns
  const split = splitGroups([3, 9, 5, 8, 4, 6, 7, 4, 6, 5, 4], 5);
  assert.equal(split.length, 5);
  assert.deepEqual(split[0][0], 0);
  assert.deepEqual(split[split.length - 1][1], 11);
  for (let i = 1; i < split.length; i++) assert.equal(split[i][0], split[i - 1][1]);   // consecutive, nothing left out
  // the tallest column equals the best over every way of cutting 11 groups into 5 runs (counted by brute force here)
  const sums = (cuts, sizes) => cuts.map(([a, b]) => sizes.slice(a, b).reduce((x, y) => x + y, 0));
  const sizes = [3, 9, 5, 8, 4, 6, 7, 4, 6, 5, 4];
  let best = Infinity;
  const walk = (start, left, tallest) => {
    if (left === 1) { best = Math.min(best, Math.max(tallest, sizes.slice(start).reduce((x, y) => x + y, 0))); return; }
    for (let end = start + 1; end <= sizes.length - left + 1; end++) walk(end, left - 1, Math.max(tallest, sizes.slice(start, end).reduce((x, y) => x + y, 0)));
  };
  walk(0, 5, 0);
  assert.equal(Math.max(...sums(split, sizes)), best);
  // fewer groups than columns: one each
  assert.deepEqual(splitGroups([2, 2], 5), [[0, 1], [1, 2]]);
  assert.deepEqual(splitGroups([], 5), []);
});

test('a flat list goes down column after column, the same length each', () => {
  assert.deepEqual(splitItems(7, 3), [[0, 3], [3, 6], [6, 7]]);
  assert.deepEqual(splitItems(2, 5), [[0, 1], [1, 2]]);
  assert.deepEqual(splitItems(0, 5), []);
});

test('the band of a + is the row of nodes on its line, where the menu will stand', () => {
  const plus = { left: 300, right: 320, top: 340, bottom: 360 };      // middle 350
  const boxes = [
    { left: 100, right: 290, top: 320, bottom: 380 },    // the node before it: in the row
    { left: 330, right: 520, top: 320, bottom: 380 },    // the node after it
    { left: 100, right: 290, top: 400, bottom: 460 },    // a node of the next row: not on the line
    { left: 2000, right: 2190, top: 300, bottom: 400 },  // on the line, but far right of the menu
  ];
  assert.deepEqual(bandOf(plus, boxes, 300, 1160), { top: 320, bottom: 380 });
  assert.deepEqual(bandOf(plus, boxes), { top: 300, bottom: 400 });   // no x range: every node on the line
  assert.deepEqual(bandOf(plus, []), { top: 340, bottom: 360 });
});

test('the menu goes under the row when it fits, else over it, else on the roomier side; never over the table', () => {
  const limits = { top: 8, bottom: 592, left: 8, right: 1432 };   // a 1440 x 900 window, the table at the bottom from y 600
  const band = { top: 310, bottom: 370 };
  // fits under: 592 - 374 = 218 >= 200
  assert.deepEqual(placeMenu({ band, x: 300, w: 860, h: 200, limits }), { side: 'bottom', left: 300, top: 374, height: 200 });
  // does not fit under (218) but over: 310 - 4 - 8 = 298 >= 250
  assert.deepEqual(placeMenu({ band, x: 300, w: 860, h: 250, limits }), { side: 'top', left: 300, top: 56, height: 250 });
  // fits neither: the roomier side, over (298 > 218), cut to its room
  assert.deepEqual(placeMenu({ band, x: 300, w: 860, h: 580, limits }), { side: 'top', left: 300, top: 8, height: 298 });
  // pushed left to stay inside the window: 1432 - 860 = 572
  assert.equal(placeMenu({ band, x: 900, w: 860, h: 200, limits }).left, 572);
  // neither side has LEAST px: null (the caller then stands it next to the + itself)
  assert.equal(LEAST, 160);
  assert.equal(placeMenu({ band: { top: 100, bottom: 500 }, x: 0, w: 300, h: 580, limits: { top: 8, bottom: 640, left: 8, right: 1092 } }), null);
  // 1100 x 700 with the table from y 467: under 459 - 307 = 152, over 243 - 4 - 8 = 231 -> over, 231 high
  assert.deepEqual(placeMenu({ band: { top: 243, bottom: 303 }, x: 400, w: 860, h: 580, limits: { top: 8, bottom: 459, left: 8, right: 1092 } }),
    { side: 'top', left: 232, top: 8, height: 231 });
});
