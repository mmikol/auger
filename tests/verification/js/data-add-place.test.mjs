// Where the whole add menu stands (add-place.js spotFor, agent page): beside the + in the room above the table at the
// bottom, then in the room down to the window's edge, and in the Vertical column anywhere under the view's bar.
import test from 'node:test';
import assert from 'node:assert/strict';

import { spotFor } from '../../../app/static/js/views/data/add-place.js';

// a 1100 x 760 window: the view's bar ends at 80 (menu from 84), the table at the bottom starts at 481
const ABOVE_TABLE = { top: 84, bottom: 473, left: 8, right: 1092 };
const WHOLE = { top: 84, bottom: 752, left: 8, right: 1092 };
const rooms = [ABOVE_TABLE, WHOLE];

test('a menu that fits above the table stands right under (or over) the band there', () => {
  const band = { top: 120, bottom: 140 };
  assert.deepEqual(spotFor({ band, x: 600, w: 1084, h: 300, rooms }), { side: 'bottom', left: 8, top: 144, height: 300 });
  const low = { top: 440, bottom: 460 };
  assert.deepEqual(spotFor({ band: low, x: 100, w: 400, h: 300, rooms }), { side: 'top', left: 100, top: 136, height: 300 });
});

test('a taller menu goes over the table, whole, before it would scroll', () => {
  const band = { top: 120, bottom: 140 };   // 329 px under it above the table, 608 px down to the window's edge
  assert.deepEqual(spotFor({ band, x: 8, w: 1084, h: 494, rooms }), { side: 'bottom', left: 8, top: 144, height: 494 });
});

test('the Vertical column: nothing but the + on its line, the menu may stand over it when beside it does not fit', () => {
  const plus = { top: 316, bottom: 336 };   // 228 px over it, 412 px under it down to the window's edge
  assert.equal(spotFor({ band: plus, x: 640, w: 1084, h: 494, rooms }), null);   // a row of nodes: never over it
  assert.deepEqual(spotFor({ band: plus, x: 640, w: 1084, h: 494, rooms, cover: true }), { side: 'over', left: 8, top: 258, height: 494 });
  // as near under the + as it fits: a short menu that fits beside it stays beside it
  assert.deepEqual(spotFor({ band: plus, x: 640, w: 400, h: 120, rooms, cover: true }), { side: 'bottom', left: 640, top: 340, height: 120 });
  // never under the view's bar, never past the window's edge
  const over = spotFor({ band: { top: 700, bottom: 720 }, x: 0, w: 1084, h: 600, rooms, cover: true });
  assert.deepEqual(over, { side: 'top', left: 8, top: 96, height: 600 });   // 612 px over the + down from the bar: beside it
  const spot = spotFor({ band: { top: 400, bottom: 420 }, x: 0, w: 1084, h: 600, rooms, cover: true });
  assert.deepEqual(spot, { side: 'over', left: 8, top: 152, height: 600 });   // 312 over, 328 under: over it, up to the window's edge
  assert.ok(spot.top >= WHOLE.top && spot.top + spot.height <= WHOLE.bottom);
  // taller than the whole room: none (the caller lets the list scroll)
  assert.equal(spotFor({ band: plus, x: 0, w: 1084, h: 700, rooms, cover: true }), null);
});
